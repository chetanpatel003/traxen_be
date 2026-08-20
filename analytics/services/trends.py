"""Time-series aggregation: monthly income/expense/savings, rolling averages,
and month-over-month growth. On-demand ORM (TruncMonth + GROUP BY), no rollups.
"""
from __future__ import annotations

from datetime import timedelta

from dateutil.relativedelta import relativedelta
from django.db.models import Sum
from django.db.models.functions import TruncMonth

from .transfers import AnalyticsScope
from .util import ZERO, money, pct_change, to_decimal


def _month_key(dt):
    return f"{dt.year:04d}-{dt.month:02d}"


def monthly_series(user, start, end):
    """Ordered monthly [{month, income, expense, savings}] with zero-filled gaps.

    Amounts are Decimals (callers serialize as needed). Expense is net of refunds.
    """
    scope = AnalyticsScope(user, start, end)

    def by_month(qs):
        rows = qs.annotate(m=TruncMonth('date')).values('m').annotate(t=Sum('amount'))
        return {_month_key(r['m']): (r['t'] or ZERO) for r in rows if r['m'] is not None}

    income_map = by_month(scope.income_qs)
    expense_map = by_month(scope.expense_qs)
    refund_map = by_month(scope.refund_qs)

    series = []
    cursor = start.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    last = end.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    while cursor <= last:
        key = _month_key(cursor)
        income = income_map.get(key, ZERO)
        gross_expense = expense_map.get(key, ZERO)
        net_expense = gross_expense - refund_map.get(key, ZERO)
        if net_expense < 0:
            net_expense = ZERO
        series.append({
            'month': key,
            'income': income,
            'expense': net_expense,
            'savings': income - net_expense,
        })
        cursor += relativedelta(months=1)
    return series


def _avg_daily_expense(user, end, days):
    scope = AnalyticsScope(user, end - timedelta(days=days), end)
    return scope.expense_total() / days


def build_trends(user, resolved):
    series = monthly_series(user, resolved.start, resolved.end)

    monthly_growth = []
    for prev, curr in zip(series, series[1:]):
        monthly_growth.append({
            'month': curr['month'],
            'growth': pct_change(curr['savings'], prev['savings']),
        })

    # Spending trend: last 90 days vs the preceding 90 days.
    recent_90 = AnalyticsScope(user, resolved.end - timedelta(days=90), resolved.end).expense_total()
    prior_90 = AnalyticsScope(
        user, resolved.end - timedelta(days=180), resolved.end - timedelta(days=90)
    ).expense_total()

    return {
        'monthly': [
            {
                'month': m['month'],
                'income': money(m['income']),
                'expense': money(m['expense']),
                'savings': money(m['savings']),
            }
            for m in series
        ],
        'rolling_avg': {
            '7d': money(_avg_daily_expense(user, resolved.end, 7)),
            '30d': money(_avg_daily_expense(user, resolved.end, 30)),
            '90d': money(_avg_daily_expense(user, resolved.end, 90)),
        },
        'spending_trend_pct': pct_change(recent_90, prior_90),
        'monthly_growth': monthly_growth,
    }
