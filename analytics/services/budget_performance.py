"""
Budget Performance (backward / trailing) — spec §3 (v2) / §4 (v1).

"How well did I execute the budget I created for the selected window?" — distinct
from Financial Health (overall condition). Budgets overlapping the trailing window
are matched and pro-rated by overlap days, then scored:

    Category Adherence 40% (weighted by budgeted amount)
  + Total Budget Adherence 30%
  + Budget Coverage 15%
  + Consistency 15%

Multi-month trailing windows aggregate multiple monthly budgets end-to-end (sum,
never average against a single month). No budget in the window => a "No budget yet"
empty state, never 0/100.
"""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from django.db.models import Sum
from django.db.models.functions import Coalesce

from .transfers import AnalyticsScope
from .util import ZERO

CENTS = Decimal('0.01')

WEIGHTS = {'category': 40.0, 'total': 30.0, 'coverage': 15.0, 'consistency': 15.0}


def _clamp01(x):
    return max(0.0, min(1.0, x))


def _adherence(spend, budget):
    """1.0 when at/under budget, decaying as overspend grows (0 at 2x budget)."""
    if budget <= 0:
        return 1.0 if spend <= 0 else 0.0
    overspend = float(max(ZERO, spend - budget)) / float(budget)
    return _clamp01(1.0 - overspend)


def _status(score):
    if score >= 90:
        return 'Excellent'
    if score >= 80:
        return 'On Track'
    if score >= 70:
        return 'Fair'
    if score >= 50:
        return 'Needs Attention'
    return 'Off Track'


def _prorated_budget_by_category(user, win_start, win_end):
    """Sum of every applicable budget's allocations, pro-rated by overlap days,
    grouped by category id. Returns (by_category: {cat_id: Decimal}, total: Decimal)."""
    from transaction.models import Budget
    from transaction.budget_utils import period_bounds

    by_cat = defaultdict(lambda: ZERO)
    total = ZERO
    budgets = (
        Budget.objects.filter(user=user)
        .prefetch_related('items')
        .select_related('category')
    )
    for b in budgets:
        b_start, b_end, _, _ = period_bounds(b)
        overlap_start = max(win_start, b_start)
        overlap_end = min(win_end, b_end)
        overlap_days = (overlap_end - overlap_start).days + 1
        if overlap_days <= 0:
            continue
        budget_days = max(1, (b_end - b_start).days + 1)
        factor = Decimal(min(overlap_days, budget_days)) / Decimal(budget_days)

        items = list(b.items.all())
        if items:
            for it in items:
                if not it.category_id:
                    continue
                amt = (it.planned_amount or ZERO) * factor
                by_cat[it.category_id] += amt
                total += amt
        elif b.category_id:  # legacy single-category cap
            amt = (b.amount or ZERO) * factor
            by_cat[b.category_id] += amt
            total += amt
    return by_cat, total


def _net_spend_by_category(scope):
    # Budget spend is the user's SHARE, matching transaction.budget_utils.compute_progress.
    # This card and the Budgets screen answer the same question, so they must count the
    # same money — otherwise a split transaction makes the two disagree.
    # `user_share_amount` is NULL unless a transaction was split, so Coalesce falls through
    # to the full amount in the ordinary case.
    share = Coalesce('user_share_amount', 'amount')
    gross = {r['category_id']: (r['t'] or ZERO)
             for r in scope.expense_qs.values('category_id').annotate(t=Sum(share))}
    refunds = {r['category_id']: (r['t'] or ZERO)
               for r in scope.refund_qs.values('category_id').annotate(t=Sum(share))}
    out = {}
    for cat_id, g in gross.items():
        net = g - refunds.get(cat_id, ZERO)
        out[cat_id] = net if net > ZERO else ZERO
    return out


def _score(user, start, end):
    """Return the scored payload for one window, or None if no budget applies."""
    budget_by_cat, total_budget = _prorated_budget_by_category(user, start, end)
    if total_budget <= 0:
        return None

    scope = AnalyticsScope(user, start, end)
    spend_by_cat = _net_spend_by_category(scope)
    total_spend = scope.expense_total()

    # Category adherence (40%), weighted by budgeted amount.
    weighted_sum = 0.0
    on_track = 0
    for cat_id, budget in budget_by_cat.items():
        spend = spend_by_cat.get(cat_id, ZERO)
        adh = _adherence(spend, budget)
        weighted_sum += adh * float(budget)
        if spend <= budget:
            on_track += 1
    category_component = (weighted_sum / float(total_budget)) if total_budget > 0 else 0.0

    # Total budget adherence (30%).
    total_component = _adherence(total_spend, total_budget)

    # Coverage (15%): share of spending that lands in budgeted categories.
    budgeted_spend = sum((spend_by_cat.get(c, ZERO) for c in budget_by_cat), ZERO)
    coverage_component = float(budgeted_spend / total_spend) if total_spend > 0 else 1.0
    coverage_component = _clamp01(coverage_component)

    # Consistency (15%): fraction of budgeted categories kept on track.
    n_cats = len(budget_by_cat)
    consistency_component = (on_track / n_cats) if n_cats else 1.0

    score = round(
        category_component * WEIGHTS['category']
        + total_component * WEIGHTS['total']
        + coverage_component * WEIGHTS['coverage']
        + consistency_component * WEIGHTS['consistency']
    )
    score = max(0, min(100, score))

    return {
        'score': score,
        'status': _status(score),
        'totalBudget': str(total_budget.quantize(CENTS)),
        'actualSpend': str(total_spend.quantize(CENTS)),
        'remainingBudget': str((total_budget - total_spend).quantize(CENTS)),
        'categoriesOnTrack': on_track,
        'totalCategories': n_cats,
    }


def compute(user, trailing_window):
    """Budget Performance for a resolved trailing window (spec §3)."""
    result = _score(user, trailing_window['startDate'], trailing_window['endDate'])
    if result is None:
        return {
            'available': False,
            'emptyState': 'No budget yet',
            'emptyHint': 'Create a budget to start tracking performance.',
        }

    # Comparison vs the preceding equal-length window (disabled for All Time).
    change = None
    ps, pe = trailing_window.get('previousStartDate'), trailing_window.get('previousEndDate')
    if ps is not None and pe is not None:
        prev = _score(user, ps, pe)
        if prev is not None:
            change = result['score'] - prev['score']

    result['available'] = True
    result['changeVsPrevious'] = change
    return result
