"""Financial Health Score (0-100).

Canonical weights are the Master Specification's 7 components. Sub-formulas are
reconciled from the Design Memo and Calculation-Logic docs.

A component with no data source for this user (no budgets set, no emergency-fund
target, too few months to measure stability) is marked available=False and
DROPPED; the remaining components' weights are renormalized to 100 so the score
stays honest rather than fabricated.
"""
from __future__ import annotations

from decimal import Decimal

from django.db.models import Sum

from .transfers import AnalyticsScope
from .trends import monthly_series
from .util import ZERO, coefficient_of_variation, safe_div

# key -> (label, max weight)
WEIGHTS = [
    ('savings_rate', 'Savings Rate', 30),
    ('emergency_fund', 'Emergency Fund', 20),
    ('budget_adherence', 'Budget Adherence', 15),
    ('goal_progress', 'Goal Progress', 15),
    ('needs_vs_wants', 'Needs vs Wants', 10),
    ('income_stability', 'Income Stability', 5),
    ('expense_stability', 'Expense Stability', 5),
]


def _savings_rate_component(scope, weight):
    income = scope.income_total()
    expense = scope.expense_total()
    if income == 0 and expense == 0:
        return None, False  # nothing to measure
    net = income - expense
    rate = float(safe_div(net, income) * 100) if income > 0 else 0.0
    if rate >= 30:
        earned = weight
    elif rate >= 20:
        earned = weight * (25 / 30)
    elif rate >= 10:
        earned = weight * (15 / 30)
    elif rate >= 0:
        earned = weight * (5 / 30)
    else:
        earned = 0.0
    return round(earned, 2), True


def _emergency_fund_component(user, weight):
    profile = getattr(user, 'profile', None)
    target = getattr(profile, 'emergency_fund_target', None) if profile else None
    if not target or target <= 0:
        return None, False
    current = getattr(profile, 'emergency_fund_current', ZERO) or ZERO
    ratio = min(Decimal('1'), safe_div(current, target))
    return round(float(ratio) * weight, 2), True


_PERIOD_DAYS = {'weekly': 7, 'monthly': 30, 'yearly': 365}


def _budget_adherence_component(user, scope, weight):
    from transaction.models import Budget
    budgets = list(Budget.objects.filter(user=user, is_active=True).select_related('category'))
    if not budgets:
        return None, False

    # Prorate each budget to the length of the analysis window so a monthly
    # budget compared over, say, a 1-year range isn't spuriously "overspent".
    window_days = max(1, (scope.end - scope.start).days + 1)

    adherences = []
    for b in budgets:
        qs = scope.expense_qs
        if b.category_id is not None:
            qs = qs.filter(category_id=b.category_id)
        spend = qs.aggregate(t=Sum('amount'))['t'] or ZERO
        period_days = _PERIOD_DAYS.get(b.period, 30)
        effective_budget = b.amount * Decimal(window_days) / Decimal(period_days)
        if effective_budget <= 0:
            continue
        overspend_ratio = float(safe_div(max(ZERO, spend - effective_budget), effective_budget))
        adherences.append(max(0.0, min(1.0, 1 - overspend_ratio)))

    if not adherences:
        return None, False
    return round((sum(adherences) / len(adherences)) * weight, 2), True


def _goal_progress_component(user, weight):
    from account.goal_models import Goal
    goals = list(Goal.objects.filter(user=user, status='active'))
    if not goals:
        return None, False
    avg_fraction = sum(g.progress_percentage for g in goals) / len(goals) / 100.0
    return round(avg_fraction * weight, 2), True


def _needs_wants_component(scope, weight):
    needs = scope.expense_qs.filter(need_or_want='need').aggregate(t=Sum('amount'))['t'] or ZERO
    wants = scope.expense_qs.filter(need_or_want='want').aggregate(t=Sum('amount'))['t'] or ZERO
    total = needs + wants
    if total == 0:
        return None, False
    needs_share = float(safe_div(needs, total) * 100)
    if 50 <= needs_share <= 70:
        earned = weight
    elif needs_share < 50:
        earned = weight * (needs_share / 50.0)
    else:  # > 70
        earned = weight * max(0.0, (100 - needs_share) / 30.0)
    return round(earned, 2), True


def _stability_component(series, field, weight):
    # Only measure months with actual activity; zero-filled pre-history months
    # would otherwise inflate the coefficient of variation and unfairly penalise
    # a user whose real income/expense has been steady.
    values = [m[field] for m in series if m[field] > 0]
    cv = coefficient_of_variation(values)
    if cv is None:
        return None, False
    earned = max(0.0, min(1.0, 1 - cv)) * weight
    return round(earned, 2), True


def _status(score):
    if score >= 80:
        return 'Excellent'
    if score >= 65:
        return 'Good'
    if score >= 50:
        return 'Fair'
    if score >= 35:
        return 'At Risk'
    return 'Critical'


def build_health(user, resolved):
    scope = AnalyticsScope(user, resolved.start, resolved.end)
    series = monthly_series(user, resolved.start, resolved.end)

    weight = {k: w for k, _, w in WEIGHTS}
    results = {
        'savings_rate': _savings_rate_component(scope, weight['savings_rate']),
        'emergency_fund': _emergency_fund_component(user, weight['emergency_fund']),
        'budget_adherence': _budget_adherence_component(user, scope, weight['budget_adherence']),
        'goal_progress': _goal_progress_component(user, weight['goal_progress']),
        'needs_vs_wants': _needs_wants_component(scope, weight['needs_vs_wants']),
        'income_stability': _stability_component(series, 'income', weight['income_stability']),
        'expense_stability': _stability_component(series, 'expense', weight['expense_stability']),
    }

    components = []
    earned_sum = 0.0
    available_weight = 0
    for key, label, max_w in WEIGHTS:
        earned, available = results[key]
        components.append({
            'key': key,
            'label': label,
            'score': round(earned, 2) if available else 0.0,
            'max': max_w,
            'available': available,
        })
        if available:
            earned_sum += earned
            available_weight += max_w

    if available_weight == 0:
        score = 0
    else:
        score = round(earned_sum / available_weight * 100)
    score = max(0, min(100, score))

    return {
        'score': score,
        'status': _status(score),
        'max': 100,
        'components': components,
    }


def health_score_value(user, resolved) -> int:
    """Just the integer score (used by the overview endpoint)."""
    return build_health(user, resolved)['score']
