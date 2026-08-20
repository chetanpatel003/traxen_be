"""Goals & Projections.

Per-goal progress, required monthly saving, projected completion date, and a
weighted achievement probability (Master Spec §6):
    0.4 progress + 0.3 contribution consistency + 0.2 affordability + 0.1 history
Plus a short cash-flow forecast from recent average monthly savings.
"""
from __future__ import annotations

import math
from datetime import timedelta
from decimal import Decimal

from dateutil.relativedelta import relativedelta
from django.db.models import Sum
from django.utils import timezone

from account.goal_models import Goal, GoalContribution
from .trends import monthly_series
from .util import ZERO, money, safe_div


def _months_remaining(goal, now):
    if not goal.target_date or goal.target_date <= now:
        return 1
    days = (goal.target_date - now).days
    return max(1, round(days / 30))


def _avg_monthly_contribution(goal, now):
    six_months_ago = now - relativedelta(months=6)
    total = (
        GoalContribution.objects.filter(goal=goal, contribution_date__gte=six_months_ago)
        .aggregate(t=Sum('amount'))['t'] or ZERO
    )
    return total / 6


def _contribution_consistency(goal, now):
    six_months_ago = now - relativedelta(months=6)
    months_with_contrib = set()
    for dt in GoalContribution.objects.filter(
        goal=goal, contribution_date__gte=six_months_ago
    ).values_list('contribution_date', flat=True):
        months_with_contrib.add((dt.year, dt.month))
    return len(months_with_contrib) / 6.0


def _status(probability):
    if probability >= 90:
        return 'On Track'
    if probability >= 70:
        return 'Needs Focus'
    if probability >= 50:
        return 'At Risk'
    return 'Unlikely'


def build_goals(user, resolved):
    now = timezone.now()
    goals = list(Goal.objects.filter(user=user, status__in=['active', 'paused']))

    all_goals = Goal.objects.filter(user=user)
    total_goals = all_goals.count()
    completed_goals = all_goals.filter(status='completed').count()
    historical = (completed_goals / total_goals) if total_goals else 0.5

    # Average monthly savings over the last 6 months (for affordability + forecast).
    recent_series = monthly_series(user, now - relativedelta(months=6), now)
    savings_values = [m['savings'] for m in recent_series] or [ZERO]
    avg_monthly_savings = sum(savings_values, ZERO) / len(savings_values)

    on_track = needs_focus = at_risk = 0
    goal_payloads = []

    for g in goals:
        remaining = g.remaining_amount
        months_left = _months_remaining(g, now)
        required_monthly = remaining / months_left if months_left else remaining
        avg_contrib = _avg_monthly_contribution(g, now)

        if remaining <= 0:
            projected_completion = now.date().isoformat()
        elif avg_contrib > 0:
            months_needed = math.ceil(float(safe_div(remaining, avg_contrib)))
            projected_completion = (now + relativedelta(months=months_needed)).date().isoformat()
        else:
            projected_completion = None

        progress_frac = g.progress_percentage / 100.0
        consistency = _contribution_consistency(g, now)
        if required_monthly <= 0:
            affordability = 1.0
        elif avg_monthly_savings > 0:
            affordability = min(1.0, float(safe_div(avg_monthly_savings, required_monthly)))
        else:
            affordability = 0.0

        probability = round(
            (0.4 * progress_frac + 0.3 * consistency + 0.2 * affordability + 0.1 * historical) * 100
        )
        probability = max(0, min(100, probability))
        status = _status(probability)

        if probability >= 90:
            on_track += 1
        elif probability >= 70:
            needs_focus += 1
        else:
            at_risk += 1

        goal_payloads.append({
            'id': g.id,
            'name': g.name,
            'icon': g.icon,
            'current': money(g.current_amount),
            'target': money(g.target_amount),
            'progress': round(g.progress_percentage, 1),
            'remaining': money(remaining),
            'required_monthly': money(required_monthly),
            'projected_completion_date': projected_completion,
            'probability': probability,
            'status': status,
        })

    forecast = [
        {'month': f"{(now + relativedelta(months=i)).year:04d}-{(now + relativedelta(months=i)).month:02d}",
         'savings': money(avg_monthly_savings)}
        for i in range(1, 4)
    ]

    return {
        'goals': goal_payloads,
        'summary': {'on_track': on_track, 'needs_focus': needs_focus, 'at_risk': at_risk},
        'forecast': forecast,
    }
