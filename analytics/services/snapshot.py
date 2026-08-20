"""Financial Snapshot (overview endpoint).

Income / expense / net savings / savings rate / cash flow for the window, plus
current total balance and period-over-period comparison. Replaces the ad-hoc
client-side math in the web FinancialSnapshot component.
"""
from __future__ import annotations

from django.db.models import Sum

from account.models import Account
from .transfers import AnalyticsScope
from .date_ranges import range_payload
from .health import health_score_value
from .util import ZERO, money, safe_div


def _savings_rate(income, net_savings):
    """Savings rate %, 0 when income is 0 (Master Spec §4)."""
    if income and income > 0:
        return round(float(safe_div(net_savings, income) * 100), 2)
    return 0.0


def _totals(scope):
    income = scope.income_total()
    expense = scope.expense_total()
    return income, expense, income - expense


def build_overview(user, resolved):
    scope = AnalyticsScope(user, resolved.start, resolved.end)
    income, expense, net = _totals(scope)
    rate = _savings_rate(income, net)

    # Balance is a current snapshot, not range-scoped.
    total_balance = (
        Account.objects.filter(user=user, is_active=True)
        .aggregate(t=Sum('current_balance'))['t'] or ZERO
    )

    comparison = None
    if resolved.has_comparison:
        prev = AnalyticsScope(user, resolved.prev_start, resolved.prev_end)
        p_income, p_expense, p_net = _totals(prev)
        from .util import pct_change
        comparison = {
            'income_change': pct_change(income, p_income),
            'expense_change': pct_change(expense, p_expense),
            'savings_change': pct_change(net, p_net),
            'savings_rate_change': round(rate - _savings_rate(p_income, p_net), 2),
        }

    return {
        'range': range_payload(resolved),
        'total_balance': money(total_balance),
        'income': money(income),
        'expense': money(expense),
        'net_savings': money(net),
        'savings_rate': rate,
        'cash_flow': money(net),
        'health_score': health_score_value(user, resolved),
        'comparison': comparison,
    }
