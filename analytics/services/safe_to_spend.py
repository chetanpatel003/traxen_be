"""
Safe to Spend (forward / horizon) — spec §5–7.

"What can I safely spend between now and the end of this horizon without risking the
plan?" — only meaningful forward, so it reads the forecast horizon. Subtraction chain:

    available − remainingEssentials − remainingBudgetCommitments
              − committedGoalContributions − safetyBuffer  (floored at 0)

Lump sum scales with horizon length (more essentials/budget fall inside 3-months than
This-Month); the daily figure stays comparable. A fully-past selection returns a
"not applicable" state rather than a number (spec §5).
"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.db.models import Sum

from .transfers import AnalyticsScope
from .util import ZERO

CENTS = Decimal('0.01')


def _current_balance(user):
    from account.models import Account
    return Account.objects.filter(user=user).aggregate(t=Sum('current_balance'))['t'] or ZERO


def _remaining_budget_commitments(user, today, horizon_end):
    from transaction.models import Budget
    from transaction.budget_utils import compute_progress, period_bounds
    total = ZERO
    for b in Budget.objects.filter(user=user, is_active=True).prefetch_related('items'):
        b_start, b_end, _, _ = period_bounds(b)
        if b_end < today or b_start > horizon_end:
            continue
        remaining = compute_progress(b)['remaining']
        if remaining > ZERO:
            total += remaining
    return total


def _remaining_essentials(user, today, horizon_end):
    """Estimate essential commitments due in the horizon. Traxen has no forward bill
    schedule, so this is the recent essential-recurring burn scaled to the horizon
    (need-tagged OR recurring expenses). Best-effort / labeled estimated."""
    from transaction.models import Transaction
    from django.db.models import Q
    recent = Transaction.objects.filter(
        Q(need_or_want='need') | Q(is_recurring=True),
        user=user, transaction_type='expense', is_transfer=False, is_refund=False,
        date__gte=today - timedelta(days=30), date__lte=today,
    ).aggregate(t=Sum('amount'))['t'] or ZERO
    horizon_months = max(1.0, (horizon_end - today).days / 30.0)
    return recent * Decimal(str(round(horizon_months, 2)))


def compute(user, horizon, *, today):
    """Safe to Spend for a resolved forecast horizon (spec §5)."""
    # Fully-past selection -> not a safe-to-spend question.
    if not horizon.get('isForecastable', True):
        return {
            'total': None, 'daily': None, 'status': None,
            'committedAmount': None, 'safetyBuffer': None,
            'changeVsComparisonWindow': None, 'horizonDays': horizon['daysTotal'],
            'dataAvailability': 'not-applicable-past-range',
            'message': 'Safe to spend applies to current or future periods',
        }

    days_remaining = max(1, horizon['daysRemaining'])
    horizon_end = horizon['endDate']

    available = _current_balance(user)
    essentials = _remaining_essentials(user, today, horizon_end)
    budget_commitments = _remaining_budget_commitments(user, today, horizon_end)
    goal_commitments = ZERO  # no forward-scheduled goal contributions model in Traxen yet

    # Safety buffer: 10% of expected remaining income (fallback 10% of budget commitments).
    lookback = min(horizon['daysTotal'], 180)
    inc_scope = AnalyticsScope(user, today - timedelta(days=lookback), today)
    inc_daily = inc_scope.income_total() / Decimal(max(1, lookback))
    expected_remaining_income = inc_daily * Decimal(days_remaining)
    if expected_remaining_income > ZERO:
        safety_buffer = expected_remaining_income * Decimal('0.10')
    else:
        safety_buffer = budget_commitments * Decimal('0.10')

    committed = essentials + budget_commitments + goal_commitments + safety_buffer
    safe = available - committed
    if safe < ZERO:
        safe = ZERO
    daily = safe / Decimal(days_remaining)

    # Status bands vs available money.
    if available > ZERO:
        pct = float(safe / available)
    else:
        pct = 0.0
    if committed > available:
        status = 'red'
    elif pct >= 0.40:
        status = 'green'
    elif pct >= 0.20:
        status = 'yellow'
    elif pct >= 0.05:
        status = 'orange'
    else:
        status = 'red'

    return {
        'total': str(safe.quantize(CENTS)),
        'daily': str(daily.quantize(CENTS)),
        'status': status,
        'committedAmount': str(committed.quantize(CENTS)),
        'safetyBuffer': str(safety_buffer.quantize(CENTS)),
        'changeVsComparisonWindow': None,
        'horizonDays': horizon['daysTotal'],
        'dataAvailability': 'estimated',
        'breakdown': {
            'available': str(available.quantize(CENTS)),
            'essentials': str(essentials.quantize(CENTS)),
            'budgetCommitments': str(budget_commitments.quantize(CENTS)),
            'goalCommitments': str(goal_commitments.quantize(CENTS)),
            'safetyBuffer': str(safety_buffer.quantize(CENTS)),
        },
    }
