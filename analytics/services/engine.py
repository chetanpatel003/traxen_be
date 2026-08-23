"""
Traxen Analytics Engine v3 — the SIMPLE-TRUTH model.

Four tiles (Financial Health, Budget Performance, Money Forecast, Safe to Spend),
grounded ONLY in Income + Expenditure + Goals + Budget. Deliberately excluded (spec
§18, §24, §26): emergency fund, safety buffer, needs-vs-wants, income/expense
stability, model weights, arbitrary confidence percentages, net worth, benchmarks.

Rules that shape everything here:
  * No invented reality — missing data is reported unavailable, never a misleading 0.
  * No double-counting — a budget (a limit) is never subtracted on top of the actual
    expense it caps. Budgeted categories reserve their REMAINING budget; discretionary
    (non-budgeted) spending is projected from the pace. The two never overlap.
  * Goals are forward commitments only when a real remaining commitment exists (an
    active goal with a future deadline). Completed goals never reduce forward tiles.

One central `calculate(user, period_key, ...)` returns all four tiles; each carries a
value, a green/yellow/red state, a one-line human insight, and the raw numbers.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta
from decimal import Decimal

from dateutil.relativedelta import relativedelta
from django.db.models import Sum
from django.utils import timezone

from .transfers import AnalyticsScope
from .budget_performance import _prorated_budget_by_category, _net_spend_by_category
from .util import ZERO

CENTS = Decimal('0.01')
FORECAST_DAYS = 30

# Incoming range keys / labels -> canonical period.
PERIOD_MAP = {
    'this_week': 'this_week', '7d': 'this_week',
    'this_month': 'this_month', '30d': 'this_month',
    'past_3_months': 'past_3_months', '90d': 'past_3_months', '3m': 'past_3_months',
    'past_6_months': 'past_6_months', '6m': 'past_6_months',
    'all_time': 'all_time', '1y': 'all_time',
    'last_month': 'last_month', 'previous_month': 'last_month',
    'this_year': 'this_year', 'ytd': 'this_year',
    'custom': 'custom', 'custom_range': 'custom',
}


def _q(v):
    return (v or ZERO).quantize(CENTS)


def _f(v):
    return float(v or 0)


def _aware(d, end=False):
    return timezone.make_aware(datetime.combine(d, time.max if end else time.min))


# ------------------------------------------------------------------ period engine
def _resolve_period(user, key, start_date, end_date, today):
    canon = PERIOD_MAP.get((key or 'this_month').lower().replace(' ', '_'), 'this_month')
    tdate = today.date()

    if canon == 'this_week':
        monday = tdate - timedelta(days=tdate.weekday())
        start, end = _aware(monday), today
        days_total, days_elapsed = 7, tdate.weekday() + 1
        prev_end = _aware(monday - timedelta(days=1), end=True)
        prev_start = _aware(monday - timedelta(days=7))
        is_current, label = True, 'this week'
    elif canon == 'this_month':
        mstart = tdate.replace(day=1)
        days_total = ((mstart + relativedelta(months=1)) - timedelta(days=1)).day
        start, end = _aware(mstart), today
        days_elapsed = tdate.day
        pms = mstart - relativedelta(months=1)
        prev_start = _aware(pms)
        prev_end = _aware(mstart - timedelta(days=1), end=True)
        is_current, label = True, 'this month'
    elif canon == 'last_month':
        # A COMPLETED month — the window ends on that month's last day, not today, so the
        # numbers stop moving once the month is over.
        mstart = (tdate.replace(day=1) - relativedelta(months=1))
        mend = tdate.replace(day=1) - timedelta(days=1)
        start, end = _aware(mstart), _aware(mend, end=True)
        days_total = days_elapsed = mend.day
        pms = mstart - relativedelta(months=1)
        prev_start = _aware(pms)
        prev_end = _aware(mstart - timedelta(days=1), end=True)
        is_current, label = False, 'last month'
    elif canon == 'this_year':
        ystart = tdate.replace(month=1, day=1)
        start, end = _aware(ystart), today
        days_total = days_elapsed = (tdate - ystart).days + 1
        prev_start = _aware(ystart - relativedelta(years=1))
        prev_end = _aware(ystart - timedelta(days=1), end=True)
        is_current, label = True, 'this year'
    elif canon in ('past_3_months', 'past_6_months'):
        n = 90 if canon == 'past_3_months' else 180
        start, end = today - timedelta(days=n), today
        days_total = n
        days_elapsed = n
        prev_start, prev_end = today - timedelta(days=2 * n), start
        is_current = False
        label = 'over the past 3 months' if canon == 'past_3_months' else 'over the past 6 months'
    elif canon == 'all_time':
        from .date_ranges import _earliest_transaction_date
        earliest = _earliest_transaction_date(user)
        start = earliest or (today - relativedelta(years=1))
        end = today
        days_total = max(1, (end - start).days + 1)
        days_elapsed = days_total
        prev_start = prev_end = None
        is_current, label = False, 'across your recorded history'
    else:  # custom
        start = _aware(start_date) if start_date else today - timedelta(days=30)
        end = _aware(end_date, end=True) if end_date else today
        days_total = max(1, (end - start).days + 1)
        days_elapsed = days_total
        dur = end - start
        prev_end, prev_start = start, start - dur
        is_current = end.date() >= tdate
        label = 'during your selected period'

    # Days remaining in the CURRENT calendar period the forward tiles act on.
    if canon == 'this_week':
        remaining = 7 - (tdate.weekday() + 1)
    elif canon == 'this_month':
        remaining = days_total - tdate.day
    else:
        # Forward tiles for trailing periods act on the current month.
        mend = (tdate.replace(day=1) + relativedelta(months=1)) - timedelta(days=1)
        remaining = (mend - tdate).days
    return {
        'key': canon, 'start': start, 'end': end, 'label': label,
        'prev_start': prev_start, 'prev_end': prev_end,
        'days_total': days_total, 'days_elapsed': max(1, days_elapsed),
        'days_remaining': max(0, remaining), 'is_current': is_current,
    }


# ------------------------------------------------------------------ shared inputs
def _current_balance(user):
    from account.models import Account
    return Account.objects.filter(user=user).aggregate(t=Sum('current_balance'))['t'] or ZERO


def _active_goals(user):
    from account.goal_models import Goal
    goals = list(Goal.objects.filter(user=user, status='active'))
    total_target = sum((g.target_amount or ZERO for g in goals), ZERO)
    total_contrib = sum((g.current_amount or ZERO for g in goals), ZERO)
    return goals, total_target, total_contrib


def _monthly_goal_commitment(user, today):
    """Forward goal commitment per 30 days — ONLY for active goals with a FUTURE
    deadline (remaining / months-left). No deadline => no assumed commitment (spec §35)."""
    from account.goal_models import Goal
    total = ZERO
    for g in Goal.objects.filter(user=user, status='active'):
        target_date = getattr(g, 'target_date', None)
        remaining = (g.target_amount or ZERO) - (g.current_amount or ZERO)
        if target_date and remaining > ZERO and target_date > today:
            months_left = max(1, (target_date.year - today.year) * 12 + (target_date.month - today.month))
            total += remaining / Decimal(months_left)
    return total


def _budget_breakdown(user, period):
    """Per-category prorated budget vs actual spend over the analytics period."""
    by_cat_budget, total_budget = _prorated_budget_by_category(user, period['start'], period['end'])
    if total_budget <= 0:
        return None
    scope = AnalyticsScope(user, period['start'], period['end'])
    spend_by_cat = _net_spend_by_category(scope)
    from transaction.models import Category
    names = {c.id: c.name for c in Category.objects.filter(id__in=list(by_cat_budget.keys()))}

    cats, total_actual, total_overspend = [], ZERO, ZERO
    for cat_id, budget in by_cat_budget.items():
        actual = spend_by_cat.get(cat_id, ZERO)
        total_actual += actual
        total_overspend += max(ZERO, actual - budget)
        pct = round(_f(actual) / _f(budget) * 100) if budget > 0 else 0
        cats.append({
            'category_id': cat_id, 'name': names.get(cat_id, 'Category'),
            'budget': _q(budget), 'actual': _q(actual),
            'remaining': _q(budget - actual), 'percent_used': pct,
            'status': 'over' if actual > budget else ('at' if actual == budget else 'under'),
        })
    cats.sort(key=lambda c: _f(c['actual']) - _f(c['budget']), reverse=True)
    # Spend that lands in NON-budgeted categories (discretionary) over the period.
    budgeted_ids = set(by_cat_budget.keys())
    discretionary = sum((v for k, v in spend_by_cat.items() if k not in budgeted_ids), ZERO)
    return {
        'categories': cats,
        'total_budget': total_budget, 'total_actual': total_actual,
        'total_overspend': total_overspend, 'discretionary_spend': discretionary,
    }


# ------------------------------------------------------------------ Tile 1: Financial Health
def _cashflow_score(savings_rate):
    r = savings_rate
    if r >= 0.30: return 40.0
    if r >= 0.20: return 34.0
    if r >= 0.10: return 27.0
    if r >= 0.00: return 18.0
    if r >= -0.10: return 8.0
    return 0.0


def _spending_score(expense_ratio):
    r = expense_ratio
    if r <= 0.50: return 25.0
    if r <= 0.65: return 21.0
    if r <= 0.75: return 17.0
    if r <= 0.90: return 11.0
    if r <= 1.00: return 5.0
    return 0.0


def _budget_score(overspend_ratio):
    r = overspend_ratio
    if r <= 0.0: return 20.0
    if r <= 0.05: return 18.0
    if r <= 0.10: return 15.0
    if r <= 0.20: return 10.0
    if r <= 0.30: return 5.0
    return 0.0


def _goal_score(progress):
    p = progress
    if p >= 1.0: return 15.0
    if p >= 0.75: return 13.0
    if p >= 0.50: return 10.0
    if p >= 0.25: return 7.0
    if p > 0.0: return 3.0
    return 0.0


def _health_status(score):
    if score >= 80: return 'Strong'
    if score >= 60: return 'Healthy'
    if score >= 40: return 'Needs attention'
    if score >= 20: return 'At risk'
    return 'Critical'


def _financial_health(income, expense, budget_bd, total_target, total_contrib, period):
    if income <= 0:
        return {
            'available': False, 'reason': 'no_income',
            'message': 'Not enough income data',
            'insight': 'Add income transactions to understand your financial health.',
            'state': None,
        }
    # Income has to be materially related to the spending for a RATE to mean anything.
    # A month funded by transfers or savings can leave a few hundred rupees of recorded
    # income against six figures of spending, which yields a arithmetically-correct but
    # useless "-36916%". Saying so is more honest than printing the number.
    if _f(expense) > 0 and _f(income) < _f(expense) * 0.05:
        return {
            'available': False, 'reason': 'insufficient_income',
            'message': 'Not enough income data',
            'insight': ('Your spending this period was funded from transfers or savings '
                        'rather than recorded income, so a health score would be misleading.'),
            'state': None,
        }

    savings_rate = _f(income - expense) / _f(income)
    expense_ratio = _f(expense) / _f(income)
    cash = _cashflow_score(savings_rate)
    spend = _spending_score(expense_ratio)

    earned = cash + spend
    denom = 65.0
    has_budget = budget_bd is not None
    has_goals = total_target > 0
    if has_budget:
        overspend_ratio = _f(budget_bd['total_overspend']) / _f(budget_bd['total_budget'])
        earned += _budget_score(overspend_ratio); denom += 20.0
    if has_goals:
        progress = min(1.0, _f(total_contrib) / _f(total_target))
        earned += _goal_score(progress); denom += 15.0

    score = max(0, min(100, round(earned / denom * 100)))
    net = income - expense
    status = _health_status(score)

    # State reflects reality, not just the score (spec §42).
    over_budget = has_budget and budget_bd['total_actual'] > budget_bd['total_budget']
    if net < 0:
        state = 'red'
    elif over_budget or expense_ratio > 0.90:
        state = 'yellow'
    else:
        state = 'green'

    # One-line insight: lead with the most important truth (spec §29).
    if net < 0:
        insight = f"You spent ₹{_q(-net)} more than you earned {period['label']}."
    elif over_budget:
        insight = (f"You earned more than you spent, but you're ₹{_q(budget_bd['total_actual'] - budget_bd['total_budget'])} "
                   f"over budget.")
    else:
        insight = f"You kept ₹{_q(net)} of ₹{_q(income)} income {period['label']}."

    return {
        'available': True, 'score': score, 'status': status, 'state': state,
        'income': str(_q(income)), 'expenses': str(_q(expense)), 'saved': str(_q(net)),
        # Clamped for display: beyond -100% the exact figure tells the user
        # nothing they don't already know from the insight line.
        'savings_rate': max(-100, min(100, round(savings_rate * 100))),
        'insight': insight,
    }


# ------------------------------------------------------------------ Tile 2: Budget Performance
def _budget_performance(budget_bd, period):
    if budget_bd is None:
        return {'available': False, 'message': 'No budget yet',
                'cta': 'Create a budget', 'state': None,
                'insight': 'Create a budget to start tracking performance.'}

    tb, ta = budget_bd['total_budget'], budget_bd['total_actual']
    util = round(_f(ta) / _f(tb) * 100) if tb > 0 else 0
    remaining = tb - ta

    if util > 100:
        state, status = 'red', 'Over budget'
    elif util >= 90:
        state, status = 'yellow', 'Near budget'
    else:
        state, status = 'green', 'Under budget'

    # Pace for incomplete current periods (spec §31).
    pace = None
    if period['is_current'] and period['days_total'] > 0:
        elapsed_budget = tb * Decimal(period['days_elapsed']) / Decimal(period['days_total'])
        pv = ta - elapsed_budget
        if pv > 0:
            pace = f"You're ₹{_q(pv)} ahead of your budget pace."
        elif pv < 0:
            pace = f"You're ₹{_q(-pv)} below your budget pace."
        else:
            pace = "You're exactly on budget pace."

    if util > 100:
        top = budget_bd['categories'][0] if budget_bd['categories'] else None
        insight = f"You're ₹{_q(ta - tb)} over budget."
        if top and top['status'] == 'over':
            insight += f" {top['name']} is the biggest contributor."
    elif util >= 90:
        insight = f"You're close to your budget limit. ₹{_q(remaining)} remains."
    else:
        insight = f"You're under budget. ₹{_q(remaining)} remains from your ₹{_q(tb)} plan."

    return {
        'available': True, 'utilization': util, 'status': status, 'state': state,
        'total_budget': str(_q(tb)), 'total_spent': str(_q(ta)),
        'remaining': str(_q(remaining)),
        'categories': [{**c, 'budget': str(c['budget']), 'actual': str(c['actual']),
                        'remaining': str(c['remaining'])} for c in budget_bd['categories']],
        'pace': pace, 'insight': insight,
    }


# ------------------------------------------------------------------ Tile 3: Money Forecast
def _complete_months(period_days):
    return period_days / 30.0


def _forecast_confidence(months_history):
    if months_history >= 6: return 'high'
    if months_history >= 3: return 'medium'
    if months_history >= 1: return 'low'
    return 'insufficient'


def _money_forecast(user, period, income, expense, monthly_goal_commit, current_balance):
    months_history = _complete_months(period['days_total'])
    if income <= 0 and expense <= 0:
        return {'available': False, 'message': 'Need more income/expense history',
                'insight': 'Add more transactions to see a reliable forecast.', 'state': None}

    avg_daily_income = income / Decimal(period['days_total'])
    avg_daily_expense = expense / Decimal(period['days_total'])
    projected_income = avg_daily_income * FORECAST_DAYS
    projected_expense = avg_daily_expense * FORECAST_DAYS

    # No budget-reserve term here: projected_expense already reflects the spending pace,
    # so adding remaining budget would double-count (spec §1.2/§6.3). Goal commitments
    # are additional (a transfer, not everyday spend).
    projected_balance = current_balance + projected_income - projected_expense - monthly_goal_commit
    delta = projected_balance - current_balance

    if projected_balance < 0:
        state = 'red'
        insight = (f"At your current pattern, your projected balance falls below ₹0 within 30 days "
                   f"(a shortfall of ₹{_q(-projected_balance)}).")
    elif delta > 0:
        state = 'green'
        insight = (f"Your balance is projected to rise by about ₹{_q(delta)} over the next 30 days if your "
                   f"recent income and spending continue.")
    else:
        state = 'yellow'
        insight = ("Your balance is projected to stay positive but flat — recent spending is absorbing most "
                   "of your income.")

    conf = _forecast_confidence(months_history)
    return {
        'available': True, 'projected_balance': str(_q(projected_balance)),
        'horizon_days': FORECAST_DAYS, 'state': state, 'confidence': conf,
        'starting_balance': str(_q(current_balance)),
        'expected_income': str(_q(projected_income)),
        'expected_spending': str(_q(projected_expense)),
        'goal_commitments': str(_q(monthly_goal_commit)),
        'insight': insight,
        'basis': f"Based on your {period['label']} activity.",
    }


# ------------------------------------------------------------------ Tile 4: Safe to Spend
def _remaining_budget_reserve(user, today):
    """Remaining budget commitment = full remaining across active budgets over their
    OWN periods (budget − actual-spent-so-far), floored at 0. This is the forward
    commitment, NOT the analytics-window-prorated figure (spec §7.4)."""
    from transaction.models import Budget
    from transaction.budget_utils import compute_progress, period_bounds
    total = ZERO
    for b in Budget.objects.filter(user=user, is_active=True).prefetch_related('items'):
        _, b_end, _, _ = period_bounds(b)
        if b_end < today:
            continue
        rem = compute_progress(b)['remaining']
        if rem > ZERO:
            total += rem
    return total


def _safe_to_spend(user, period, income, expense, budget_bd, monthly_goal_commit, current_balance, today):
    days_remaining = period['days_remaining']
    if days_remaining <= 0:
        days_remaining = 1

    total_days = period['days_total']
    avg_daily_income = income / Decimal(total_days)

    # Budgeted categories reserve their REMAINING budget; discretionary (non-budgeted)
    # spend is projected from pace. The two never overlap => no double-count (spec §7.4).
    budget_reserve = _remaining_budget_reserve(user, today)
    if budget_bd is not None:
        discretionary_daily = budget_bd['discretionary_spend'] / Decimal(total_days)
    else:
        discretionary_daily = expense / Decimal(total_days)

    expected_remaining_income = avg_daily_income * Decimal(days_remaining)
    expected_remaining_expenses = discretionary_daily * Decimal(days_remaining)
    goal_remaining = monthly_goal_commit * Decimal(days_remaining) / Decimal(30)

    if income <= 0 and current_balance <= 0:
        return {'available': False, 'message': 'Not available',
                'insight': 'Add income or balance data to see what you can safely spend.', 'state': None}

    raw = (current_balance + expected_remaining_income - expected_remaining_expenses
           - goal_remaining - budget_reserve)
    safe = raw if raw > ZERO else ZERO
    daily = safe / Decimal(days_remaining)

    if raw < 0:
        state = 'red'
        insight = (f"You're overcommitted by ₹{_q(-raw)}. Your known commitments are greater than the money "
                   f"available for them.")
    elif safe <= (discretionary_daily * Decimal(7)):
        state = 'yellow'
        insight = f"You have ₹{_q(safe)} available, so your remaining spending room is limited."
    else:
        state = 'green'
        insight = (f"You have ₹{_q(safe)} available after your known commitments — about ₹{_q(daily)} per day "
                   f"for the remaining {days_remaining} days.")

    return {
        'available': True, 'safe_to_spend': str(_q(safe)), 'daily': str(_q(daily)),
        'shortfall': str(_q(-raw)) if raw < 0 else None, 'state': state,
        'breakdown': {
            'available_now': str(_q(current_balance)),
            'expected_income': str(_q(expected_remaining_income)),
            'expected_spending': str(_q(expected_remaining_expenses)),
            'goal_commitments': str(_q(goal_remaining)),
            'budget_commitments': str(_q(budget_reserve)),
        },
        'days_remaining': days_remaining, 'insight': insight,
    }


# ------------------------------------------------------------------ central entry
def calculate(user, period_key='this_month', start_date=None, end_date=None, today=None):
    today = today or timezone.now()
    period = _resolve_period(user, period_key, start_date, end_date, today)

    scope = AnalyticsScope(user, period['start'], period['end'])
    income = scope.income_total()
    expense = scope.expense_total()

    budget_bd = _budget_breakdown(user, period)
    _, total_target, total_contrib = _active_goals(user)
    balance = _current_balance(user)
    goal_commit = _monthly_goal_commitment(user, today)

    return {
        'period': {
            'key': period['key'], 'label': period['label'],
            'start_date': period['start'].date().isoformat(),
            'end_date': period['end'].date().isoformat(),
            'days_total': period['days_total'], 'days_remaining': period['days_remaining'],
            'is_current': period['is_current'],
        },
        'financialHealth': _financial_health(income, expense, budget_bd, total_target, total_contrib, period),
        'budgetPerformance': _budget_performance(budget_bd, period),
        'moneyForecast': _money_forecast(user, period, income, expense, goal_commit, balance),
        'safeToSpend': _safe_to_spend(user, period, income, expense, budget_bd, goal_commit, balance, today),
    }
