"""
Budget progress — derived, never stored.

Spend for a budget/item is computed live from ``Transaction`` rows (expense, in the
budget's period, matched by category), so SMS-parsed AND manually-added expenses both
update budget progress automatically without a duplicated stored total. This mirrors
the analytics app's on-demand philosophy.

Public API:
    default_end_date(period, start_date) -> date
    period_bounds(budget)                -> (start_dt, end_dt, start_date, end_date)
    compute_progress(budget, now=None)   -> dict (budget totals + status + items_by_id)
"""
from datetime import datetime, time, timedelta
from decimal import Decimal

from dateutil.relativedelta import relativedelta
from django.db.models import Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

ZERO = Decimal('0.00')
CENTS = Decimal('0.01')

# Status model (spec §4/§5): compare how much has been SPENT with how much of the
# PERIOD has passed — ₹20,000 on day 5 means something very different from day 29.
PACE_ON_TRACK = 1.15             # usage% / elapsed% at or below this = On Track
ITEM_GREEN_MAX = 0.75            # item usage <= 75% = green (spec §11)

STATUS_LABELS = {
    'not_started': 'Not Started',   # grey — period hasn't begun
    'on_track': 'On Track',         # green
    'at_risk': 'At Risk',           # yellow — spending faster than the clock
    'over_budget': 'Over Budget',   # red
    'completed': 'Completed',       # period ended within plan
}


def default_end_date(period, start_date):
    """Inclusive end date for a period that starts on ``start_date``."""
    if period == 'weekly':
        return start_date + timedelta(days=6)
    if period == 'yearly':
        return start_date + relativedelta(years=1) - timedelta(days=1)
    return start_date + relativedelta(months=1) - timedelta(days=1)  # monthly default


def period_bounds(budget):
    """Timezone-aware [start, end] datetimes covering the (inclusive) budget period."""
    start_date = budget.start_date
    end_date = budget.end_date or default_end_date(budget.period, start_date)
    tz = timezone.get_current_timezone()
    start_dt = timezone.make_aware(datetime.combine(start_date, time.min), tz)
    end_dt = timezone.make_aware(datetime.combine(end_date, time.max), tz)
    return start_dt, end_dt, start_date, end_date


def _q(v):
    return (v or ZERO).quantize(CENTS)


def _pct(spent, planned):
    if planned and planned > 0:
        return round(float(spent) / float(planned) * 100, 1)
    return 0.0


def _elapsed_fraction(now, start_dt, end_dt):
    """How much of the period has passed, 0..1 (0 before it starts, 1 after it ends)."""
    total = (end_dt - start_dt).total_seconds()
    if total <= 0:
        return 1.0
    return max(0.0, min(1.0, (now - start_dt).total_seconds() / total))


def _item_status(spent, planned, elapsed_frac=None):
    """Per-item status (spec §11): <=75% green, <=100% yellow, >100% red — plus an
    early-period pace nudge so "most of the budget used on day 3" reads as a warning."""
    if planned <= 0:
        return 'not_started'
    if spent > planned:
        return 'over_budget'
    if spent <= 0:
        return 'not_started'
    usage = float(spent) / float(planned)
    if usage > ITEM_GREEN_MAX:
        return 'at_risk'
    # Spending far ahead of the clock early in the period is also a warning.
    if elapsed_frac is not None and elapsed_frac > 0 and usage > 0:
        if usage / max(elapsed_frac, 0.01) > PACE_ON_TRACK and usage >= 0.40:
            return 'at_risk'
    return 'on_track'


def _budget_status(spent, planned, now, start_dt, end_dt):
    """Budget status (spec §5): pace-aware, never a judgement on absolute amount."""
    if now < start_dt:
        return 'not_started'                     # future budget — grey
    if planned <= 0:
        return 'not_started'
    if spent > planned:
        return 'over_budget'                     # red, even after the period ends
    if now > end_dt:
        return 'completed'                       # ended within plan
    elapsed_frac = _elapsed_fraction(now, start_dt, end_dt)
    usage = float(spent) / float(planned)
    if elapsed_frac <= 0:
        return 'on_track'
    return 'on_track' if (usage / elapsed_frac) <= PACE_ON_TRACK else 'at_risk'


def compute_progress(budget, now=None):
    """Return a dict of derived budget + per-item progress. No DB writes."""
    now = now or timezone.now()
    start_dt, end_dt, start_date, end_date = period_bounds(budget)

    items = list(budget.items.select_related('category').all())

    # One aggregate query: expense spend grouped by category within the period.
    # Transfers and refunds excluded (refunds not netted into budget spend in V1 —
    # documented gap, consistent with the analytics app).
    #
    # Spend is the user's SHARE, not the full ticket. Paying 5000 for a dinner split four
    # ways costs the user 1250, and budgeting the whole 5000 against them would blow a
    # budget on money their friends owe back. `user_share_amount` is set when a transaction
    # is split and NULL otherwise, so Coalesce falls through to the full amount for the
    # ordinary un-split case.
    from transaction.models import Transaction
    rows = (
        Transaction.objects
        .filter(
            user_id=budget.user_id,
            transaction_type='expense',
            is_transfer=False,
            is_refund=False,
            date__gte=start_dt,
            date__lte=end_dt,
        )
        .values('category_id')
        .annotate(t=Sum(Coalesce('user_share_amount', 'amount')))
    )
    spent_by_cat = {r['category_id']: (r['t'] or ZERO) for r in rows}

    # Multiple allocations may share a category (e.g. several EMIs). Spend is tracked
    # at the CATEGORY level (counted once), then distributed across that category's
    # allocations in proportion to their planned amounts — so per-item numbers stay
    # sensible AND the budget total never double-counts a category's spend.
    from collections import defaultdict
    cat_allocated = defaultdict(lambda: ZERO)
    for it in items:
        if it.category_id:
            cat_allocated[it.category_id] += (it.planned_amount or ZERO)

    elapsed_frac = _elapsed_fraction(now, start_dt, end_dt)

    items_by_id = {}
    total_planned = ZERO
    for it in items:
        planned = it.planned_amount or ZERO
        total_planned += planned
        cat_alloc = cat_allocated.get(it.category_id, ZERO)
        cat_spent = spent_by_cat.get(it.category_id, ZERO) if it.category_id else ZERO
        item_spent = (cat_spent * planned / cat_alloc) if cat_alloc > 0 else ZERO
        st = _item_status(item_spent, planned, elapsed_frac)
        items_by_id[it.id] = {
            'category_id': it.category_id,
            'spent': _q(item_spent),
            'remaining': _q(planned - item_spent),
            'over_amount': _q(max(ZERO, item_spent - planned)),
            'percentage_used': _pct(item_spent, planned),
            'status': st,
            'status_label': STATUS_LABELS[st],
        }

    # Category-level rollup (allocations sharing a category summed; spend counted once).
    by_category = {}
    for cat_id, alloc in cat_allocated.items():
        spent = spent_by_cat.get(cat_id, ZERO)
        st = _item_status(spent, alloc, elapsed_frac)
        by_category[cat_id] = {
            'category_id': cat_id,
            'allocated': _q(alloc),
            'spent': _q(spent),
            'remaining': _q(alloc - spent),
            'over_amount': _q(max(ZERO, spent - alloc)),
            'percentage_used': _pct(spent, alloc),
            'status': st,
            'status_label': STATUS_LABELS[st],
        }

    # Total spend = each distinct budgeted category's spend, counted once.
    total_spent = sum((spent_by_cat.get(cat_id, ZERO) for cat_id in cat_allocated), ZERO)

    # Legacy budgets with no allocations (single-category cap or overall plan).
    if not items:
        total_planned = budget.amount or ZERO
        total_spent = (
            spent_by_cat.get(budget.category_id, ZERO) if budget.category_id
            else sum(spent_by_cat.values(), ZERO)
        )

    remaining = total_planned - total_spent
    status = _budget_status(total_spent, total_planned, now, start_dt, end_dt)
    carried = budget.carried_over_amount or ZERO

    today = now.date()
    days_total = (end_date - start_date).days + 1
    is_future = today < start_date
    is_completed = today > end_date
    # Never negative (spec §29): a future budget reports days UNTIL it starts.
    days_until_start = max(0, (start_date - today).days) if is_future else 0
    days_left = 0 if is_completed else (days_total if is_future
                                        else max(0, (end_date - today).days + 1))

    if is_future:
        time_label = f"Starts in {days_until_start} day{'s' if days_until_start != 1 else ''}"
    elif is_completed:
        time_label = 'Completed'
    else:
        time_label = f"{days_left} day{'s' if days_left != 1 else ''} left"

    return {
        'total_planned': _q(total_planned),
        'total_spent': _q(total_spent),
        'remaining': _q(remaining),
        'over_amount': _q(max(ZERO, total_spent - total_planned)),
        'percentage_used': _pct(total_spent, total_planned),
        'status': status,
        'status_label': STATUS_LABELS[status],
        'available_amount': _q(total_planned + carried),
        'carried_over_amount': _q(carried),
        'days_left': days_left,
        'days_total': days_total,
        'days_until_start': days_until_start,
        'is_future': is_future,
        'is_completed': is_completed,
        'time_label': time_label,
        'start_date': start_date.isoformat(),
        'end_date': end_date.isoformat(),
        'items_by_id': items_by_id,
        'by_category': by_category,
    }
