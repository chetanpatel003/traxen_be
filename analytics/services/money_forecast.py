"""
Money Forecast (forward / horizon) — spec §4.

"Based on my behavior, where will I be N days from today?" Three-component weighted
projection (velocity 50% / historical 30% / committed 20%), with the velocity weight
redistributed when the horizon has zero elapsed days (spec §4.2). Median/winsorized
inputs damp outliers. Confidence falls as the horizon lengthens.

For a fully-elapsed past selection (`isForecastable = False`) this never projects —
it reconstructs the historical end balance by rolling the current balance back over
everything that happened after that period (spec §4.4), and labels it "reconstructed".
"""
from __future__ import annotations

import statistics
from datetime import timedelta
from decimal import Decimal

from django.db.models import Sum
from django.db.models.functions import TruncDate

from .transfers import AnalyticsScope
from .periods import redistribute_weights
from .util import ZERO

CENTS = Decimal('0.01')
WEIGHTS = {'velocity': 0.50, 'historical': 0.30, 'committed': 0.20}
HIST_LOOKBACK_CAP = 180


def _current_balance(user):
    from account.models import Account
    total = Account.objects.filter(user=user).aggregate(t=Sum('current_balance'))['t']
    return total or ZERO


def _daily_spend_series(user, start, end):
    """List of per-calendar-day expense totals over [start, end], zeros filled."""
    if end < start:
        return []
    scope = AnalyticsScope(user, start, end)
    rows = scope.expense_qs.annotate(d=TruncDate('date')).values('d').annotate(t=Sum('amount'))
    by_day = {r['d']: float(r['t'] or 0) for r in rows}
    series, cur, last = [], start.date(), end.date()
    while cur <= last:
        series.append(by_day.get(cur, 0.0))
        cur += timedelta(days=1)
    return series


def _winsorize(values, pct=0.90):
    if not values:
        return values
    ordered = sorted(values)
    cap = ordered[min(len(ordered) - 1, int(len(ordered) * pct))]
    return [min(v, cap) for v in values]


def _committed_remaining(user, today, horizon_end):
    """Known committed spend inside the horizon: remaining budget + a recurring-expense
    estimate (Traxen has no forward bill schedule, so recurring is estimated from the
    last 30 days of is_recurring expenses, scaled to the horizon)."""
    from transaction.models import Budget, Transaction
    from transaction.budget_utils import compute_progress, period_bounds

    committed = ZERO
    for b in Budget.objects.filter(user=user, is_active=True).prefetch_related('items'):
        b_start, b_end, _, _ = period_bounds(b)
        if b_end < today or b_start > horizon_end:
            continue
        prog = compute_progress(b)
        remaining = prog['remaining']
        if remaining > ZERO:
            committed += remaining

    # Recurring estimate: monthly recurring burn * (horizon months), best-effort.
    recent = Transaction.objects.filter(
        user=user, transaction_type='expense', is_recurring=True, is_transfer=False,
        is_refund=False, date__gte=today - timedelta(days=30), date__lte=today,
    ).aggregate(t=Sum('amount'))['t'] or ZERO
    horizon_months = max(1, (horizon_end - today).days / 30.0)
    committed += recent * Decimal(str(round(horizon_months, 2)))
    return committed


def _confidence(days_elapsed, days_total, months_history, txn_count, cv, has_income):
    score = 0.0
    score += 25.0 * (days_elapsed / days_total if days_total else 0)
    score += min(25.0, months_history * 5.0)
    score += min(20.0, txn_count * 2.0)
    score += 15.0 * (1.0 - min(1.0, cv))
    score += 15.0 * (1.0 if has_income else 0.3)
    band = 'high' if score >= 75 else ('medium' if score >= 45 else 'low')
    return band, round(score)


def compute(user, horizon, *, today, comparison=True):
    """Money Forecast for a resolved forecast horizon (spec §4)."""
    # ---- Non-forecastable (completed past window): reconstruct, never project. ----
    if not horizon.get('isForecastable', True):
        current = _current_balance(user)
        after = AnalyticsScope(user, horizon['endDate'] + timedelta(seconds=1), today)
        net_after = after.income_total() - after.expense_total()
        reconstructed = current - net_after
        return {
            'value': str(reconstructed.quantize(CENTS)),
            'label': 'Actual month-end balance',
            'actualOrEstimated': 'reconstructed',
            'confidence': None,
            'changeVsComparisonWindow': None,
            'comparisonLabel': None,
            'horizonDays': horizon['daysTotal'],
            'weightsUsed': None,
        }

    days_elapsed = horizon['daysElapsed']
    days_remaining = horizon['daysRemaining']
    anchor = horizon['velocityAnchor']

    # Component 1 — velocity (median daily spend since the anchor), only if elapsed>0.
    velocity = None
    txn_count = 0
    if days_elapsed > 0:
        series = _daily_spend_series(user, anchor, today)
        if series:
            velocity = statistics.median(series)
        txn_count = AnalyticsScope(user, anchor, today).expense_qs.count()

    # Component 2 — winsorized historical daily average (lookback scales with horizon).
    lookback = min(horizon['daysTotal'], HIST_LOOKBACK_CAP)
    hist_series = _daily_spend_series(user, today - timedelta(days=lookback), today)
    historical = (sum(_winsorize(hist_series)) / len(hist_series)) if hist_series else 0.0
    months_history = len(hist_series) / 30.0
    cv = 0.0
    if hist_series and statistics.mean(hist_series) > 0 and len(hist_series) > 1:
        cv = statistics.pstdev(hist_series) / statistics.mean(hist_series)

    # Component 3 — committed spend inside the horizon.
    committed = float(_committed_remaining(user, today, horizon['endDate']))

    # Weights, reallocated when velocity is unavailable (zero elapsed days).
    available = {'velocity': velocity is not None, 'historical': True, 'committed': True}
    w = redistribute_weights(WEIGHTS, available)

    forecast_remaining_spend = (
        w['velocity'] * (velocity or 0.0) * days_remaining
        + w['historical'] * historical * days_remaining
        + w['committed'] * committed
    )

    # Expected remaining income from recent income rate.
    inc_lookback = AnalyticsScope(user, today - timedelta(days=lookback), today)
    inc_daily = float(inc_lookback.income_total()) / max(1, lookback)
    expected_remaining_income = inc_daily * days_remaining
    has_income = inc_lookback.income_total() > ZERO

    current = _current_balance(user)
    forecast_end_balance = float(current) + expected_remaining_income - forecast_remaining_spend

    band, _score = _confidence(days_elapsed, horizon['daysTotal'], months_history,
                               txn_count, cv, has_income)

    # Comparison: "vs last N days" (forecast vs a completed actual), never vs a forecast.
    change = None
    comparison_label = None
    if comparison and horizon.get('comparisonWindowStart') and horizon.get('comparisonWindowEnd'):
        cmp_scope = AnalyticsScope(user, horizon['comparisonWindowStart'], horizon['comparisonWindowEnd'])
        cmp_net = float(cmp_scope.income_total() - cmp_scope.expense_total())
        change = round(forecast_end_balance - (float(current) + cmp_net), 2)
        comparison_label = (f"vs {horizon['type'] == 'thisMonth' and 'last month' or f'last {horizon['daysTotal']} days'}")

    label = {
        'thisMonth': 'Estimated balance at month-end',
        'threeMonths': 'Estimated balance 90 days from now',
        'sixMonths': 'Estimated balance 6 months from now',
        'allTime': 'Estimated balance 1 year from now',
    }.get(horizon['type'], f"Estimated balance {horizon['daysTotal']} days from now")

    return {
        'value': str(Decimal(str(round(forecast_end_balance, 2))).quantize(CENTS)),
        'label': label,
        'actualOrEstimated': 'forecast',
        'confidence': band,
        'changeVsComparisonWindow': change,
        'comparisonLabel': comparison_label,
        'horizonDays': horizon['daysTotal'],
        'weightsUsed': {'velocity': round(w['velocity'], 3),
                        'historical': round(w['historical'], 3),
                        'committed': round(w['committed'], 3)},
    }
