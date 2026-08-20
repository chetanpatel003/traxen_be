"""Spending Intelligence + Peak Spending Times.

Category / merchant / needs-vs-wants breakdowns and a weekday x daypart heatmap.
`total_expense` here is GROSS (sum of category rows) so the category donut sums to
100%; the overview endpoint reports the refund-netted expense.
"""
from __future__ import annotations

from django.db.models import Count, Max, Sum

from transaction.models import Transaction

from .merchant_classifier import PLATFORM, classify
from .transfers import AnalyticsScope
from .util import ZERO, money, pct, safe_div

DAYPARTS = ('morning', 'afternoon', 'evening', 'night')
WEEKDAYS = ('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun')


def _daypart(hour: int) -> str:
    if 6 <= hour < 12:
        return 'morning'
    if 12 <= hour < 17:
        return 'afternoon'
    if 17 <= hour < 21:
        return 'evening'
    return 'night'


def _categories(expense_qs, total):
    rows = (
        expense_qs.values('category__name')
        .annotate(amount=Sum('amount'))
        .order_by('-amount')
    )
    out = []
    for r in rows:
        amt = r['amount'] or ZERO
        out.append({
            'name': r['category__name'] or 'Uncategorized',
            'amount': money(amt),
            'percentage': pct(safe_div(amt, total) * 100) if total else 0.0,
        })
    return out


def _crowd_counts(merchant_ids, raw_names):
    """Distinct users (across ALL users) who transacted with each payee — the
    crowd signal: a payee seen across many users is structurally a business."""
    counts = {}
    if merchant_ids:
        for r in (Transaction.objects.filter(merchant_id__in=merchant_ids)
                  .values('merchant_id').annotate(u=Count('user', distinct=True))):
            counts[('m', r['merchant_id'])] = r['u']
    if raw_names:
        for r in (Transaction.objects.filter(merchant__isnull=True, merchant_raw__in=raw_names)
                  .values('merchant_raw').annotate(u=Count('user', distinct=True))):
            counts[('r', r['merchant_raw'])] = r['u']
    return counts


def _merchants(expense_qs, total):
    """Top *platforms* (merchants/businesses) — P2P transfers to individuals are
    classified out via merchant_classifier so they don't show as 'top platforms'."""
    named = (
        expense_qs.filter(merchant__isnull=False)
        .values('merchant_id', 'merchant__display_name', 'merchant__name', 'merchant__is_verified')
        .annotate(amount=Sum('amount'))
    )
    raw = (
        expense_qs.filter(merchant__isnull=True)
        .exclude(merchant_raw='')
        .values('merchant_raw')
        .annotate(amount=Sum('amount'))
    )

    candidates = {}
    for r in named:
        name = r['merchant__display_name'] or r['merchant__name'] or 'Unknown'
        key = ('m', r['merchant_id'])
        c = candidates.setdefault(key, {
            'name': name, 'amount': ZERO, 'merchant_id': r['merchant_id'],
            'is_verified': bool(r['merchant__is_verified']), 'raw_name': None,
        })
        c['amount'] += (r['amount'] or ZERO)
    for r in raw:
        name = r['merchant_raw']
        key = ('r', name)
        c = candidates.setdefault(key, {
            'name': name, 'amount': ZERO, 'merchant_id': None,
            'is_verified': False, 'raw_name': name,
        })
        c['amount'] += (r['amount'] or ZERO)

    crowd = _crowd_counts(
        [c['merchant_id'] for c in candidates.values() if c['merchant_id']],
        [c['raw_name'] for c in candidates.values() if c['raw_name']],
    )

    # Classify each payee; keep only PLATFORM (merchant/business).
    platforms = []
    for key, c in candidates.items():
        res = classify(c['name'], is_verified=c['is_verified'], crowd_count=crowd.get(key))
        if res.type == PLATFORM:
            platforms.append((c['name'], c['amount'], res))

    platforms.sort(key=lambda t: t[1], reverse=True)
    ordered = [(name, amt) for name, amt, _ in platforms]
    merchants = [
        {
            'name': name,
            'amount': money(amt),
            'percentage': pct(safe_div(amt, total) * 100) if total else 0.0,
            'type': res.type,
            'confidence': res.confidence,
            'reason': res.reason,
        }
        for name, amt, res in platforms[:10]
    ]
    return merchants, ordered


def _concentration(ordered, total):
    top_n = min(7, len(ordered))
    top_sum = sum((amt for _, amt in ordered[:top_n]), ZERO)
    return {
        'top_n': top_n,
        'share_pct': pct(safe_div(top_sum, total) * 100) if total else 0.0,
    }


def _peak_times(expense_qs):
    grid = {d: {p: 0 for p in DAYPARTS} for d in WEEKDAYS}
    for dt in expense_qs.values_list('date', flat=True):
        if dt is None:
            continue
        day = WEEKDAYS[dt.weekday()]
        grid[day][_daypart(dt.hour)] += 1
    return [{'day': d, **grid[d]} for d in WEEKDAYS]


def build_spending(user, resolved):
    scope = AnalyticsScope(user, resolved.start, resolved.end)
    expense_qs = scope.expense_qs
    gross_total = scope.gross_expense_total()

    categories = _categories(expense_qs, gross_total)
    merchants, ordered = _merchants(expense_qs, gross_total)

    needs = expense_qs.filter(need_or_want='need').aggregate(t=Sum('amount'))['t'] or ZERO
    wants = expense_qs.filter(need_or_want='want').aggregate(t=Sum('amount'))['t'] or ZERO
    nw_total = needs + wants

    txn_count = expense_qs.count()
    largest_purchase = expense_qs.aggregate(m=Max('amount'))['m'] or ZERO

    return {
        'range': {'key': resolved.key,
                  'start_date': resolved.start.date().isoformat(),
                  'end_date': resolved.end.date().isoformat()},
        'total_expense': money(gross_total),
        'categories': categories,
        'needs_wants': {
            'needs': money(needs),
            'wants': money(wants),
            'needs_ratio': pct(safe_div(needs, nw_total) * 100) if nw_total else 0.0,
            'wants_ratio': pct(safe_div(wants, nw_total) * 100) if nw_total else 0.0,
        },
        'top_merchants': merchants,
        'top_merchants_concentration': _concentration(ordered, gross_total),
        'averages': {
            'daily_spend': money(safe_div(gross_total, resolved.days)),
            'per_transaction': money(safe_div(gross_total, txn_count)) if txn_count else money(ZERO),
        },
        'largest': {
            'category': categories[0]['name'] if categories else None,
            'merchant': merchants[0]['name'] if merchants else None,
            'purchase': money(largest_purchase),
        },
        'peak_times': _peak_times(expense_qs),
    }
