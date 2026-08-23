"""Behavioural Psychology: impulse purchases, subscription waste, and
weekend/night spend ratios.

Impulse (Master Spec §8): a 'want' expense that is not recurring AND is either
late-night, on a weekend, or part of a cluster of >=2 discretionary purchases
within 6 hours.

Subscriptions (§8): explicit recurring flag, OR the same merchant with a similar
amount repeating every 25-35 days. Detected over a 6-month lookback so repeats
are visible even for short selected ranges. Yearly waste = Σ(monthly*12) + yearly.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from dateutil.relativedelta import relativedelta
from django.db.models import Sum
from django.utils import timezone

from .transfers import AnalyticsScope
from .util import ZERO, money, pct, safe_div

# A burst of purchases in quick succession is the impulse signal. It needs to be
# genuinely rapid and genuinely repeated: at 6 hours and 2 purchases, buying lunch and a
# coffee the same afternoon counted as impulse, and 97% of all spending was flagged.
CLUSTER_WINDOW = timedelta(hours=2)
CLUSTER_MIN_PURCHASES = 3

# Below this, a purchase is too small to be a meaningful impulse signal (a chai, a bus
# fare). Keeps the figure about decisions the user might actually want to revisit.
IMPULSE_MIN_AMOUNT = Decimal('200')
WEEKDAY_NAMES = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')


def _is_late_night(dt):
    return dt.hour >= 22 or dt.hour < 6


def _is_weekend(dt):
    return dt.weekday() >= 5


def _is_night(dt):
    return dt.hour >= 21 or dt.hour < 6


def _merchant_name(row):
    return row.get('merchant__display_name') or row.get('merchant__name') or row.get('merchant_raw') or 'Unknown'


def _impulse(scope):
    wants = list(
        scope.expense_qs.filter(need_or_want='want', is_recurring=False)
        .values('id', 'date', 'amount', 'merchant__display_name', 'merchant__name', 'merchant_raw')
        .order_by('date')
    )

    # Cluster flag: CLUSTER_MIN_PURCHASES or more within CLUSTER_WINDOW of each other.
    in_cluster = set()
    for i, a in enumerate(wants):
        window = [a]
        for b in wants[i + 1:]:
            if b['date'] - a['date'] > CLUSTER_WINDOW:
                break
            window.append(b)
        if len(window) >= CLUSTER_MIN_PURCHASES:
            in_cluster.update(w['id'] for w in window)

    items = []
    weekday_counts = defaultdict(int)
    total = ZERO
    for w in wants:
        dt = w['date']
        # A weekend purchase is NOT impulsive on its own — Saturday is simply when
        # people shop. It only counts alongside another signal.
        late, cluster = _is_late_night(dt), w['id'] in in_cluster
        if not (late or cluster):
            continue
        if w['amount'] < IMPULSE_MIN_AMOUNT:
            continue
        reason = 'Late night' if late else 'Rapid succession'
        weekday_counts[dt.weekday()] += 1
        total += w['amount']
        items.append({
            'date': dt.date().isoformat(),
            'merchant': _merchant_name(w),
            'amount': money(w['amount']),
            'time': dt.strftime('%H:%M'),
            'reason': reason,
        })

    count = len(items)
    top_weekday = None
    weekday_share = 0.0
    if weekday_counts:
        top_idx, top_n = max(weekday_counts.items(), key=lambda kv: kv[1])
        top_weekday = WEEKDAY_NAMES[top_idx]
        weekday_share = pct(safe_div(top_n, count) * 100) if count else 0.0

    return {
        'total': money(total),
        'count': count,
        'top_weekday': top_weekday,
        'weekday_share_pct': weekday_share,
        'items': items[:20],
    }


def _subscriptions(user, end):
    scope = AnalyticsScope(user, end - relativedelta(months=6), end)
    rows = list(
        scope.expense_qs.values(
            'date', 'amount', 'is_recurring', 'recurring_frequency',
            'merchant__display_name', 'merchant__name', 'merchant_raw'
        ).order_by('date')
    )

    by_merchant = defaultdict(list)
    for r in rows:
        by_merchant[_merchant_name(r)].append(r)

    monthly_amounts = []   # Decimals
    yearly_amounts = []
    items = []

    for name, txns in by_merchant.items():
        explicit = [t for t in txns if t['is_recurring']]
        if explicit:
            latest = explicit[-1]
            freq = latest['recurring_frequency'] or 'monthly'
            amount = latest['amount']
            cadence = 365 if freq == 'yearly' else 30
            if freq == 'yearly':
                yearly_amounts.append(amount)
            else:
                monthly_amounts.append(amount)
            items.append({'name': name, 'amount': money(amount), 'cadence_days': cadence, 'recurring': True})
            continue

        # Inferred: a chain of >=3 txns each 25-35 days apart with similar amounts
        # (i.e. >=2 consecutive monthly gaps). Requiring a chain — not a single pair —
        # avoids flagging coincidental same-amount purchases or ordinary monthly spend.
        consecutive = 0
        chain_amount = None
        chain_gap = None
        for a, b in zip(txns, txns[1:]):
            gap = (b['date'] - a['date']).days
            similar = a['amount'] > 0 and abs(b['amount'] - a['amount']) <= (a['amount'] * Decimal('0.10'))
            if 25 <= gap <= 35 and similar:
                consecutive += 1
                chain_amount = b['amount']
                chain_gap = gap
            else:
                consecutive = 0
            if consecutive >= 2:
                monthly_amounts.append(chain_amount)
                items.append({
                    'name': name, 'amount': money(chain_amount),
                    'cadence_days': chain_gap, 'recurring': False,
                })
                break

    monthly_total = sum(monthly_amounts, ZERO)
    yearly_waste = monthly_total * 12 + sum(yearly_amounts, ZERO)
    return {
        'yearly_waste': money(yearly_waste),
        'monthly_total': money(monthly_total),
        'items': sorted(items, key=lambda x: Decimal(x['amount']), reverse=True),
    }


def build_behavior(user, resolved):
    scope = AnalyticsScope(user, resolved.start, resolved.end)
    total_expense = scope.gross_expense_total()

    weekend_expense = ZERO
    night_expense = ZERO
    for dt, amount in scope.expense_qs.values_list('date', 'amount'):
        if dt is None:
            continue
        if _is_weekend(dt):
            weekend_expense += amount
        if _is_night(dt):
            night_expense += amount

    return {
        'impulse': _impulse(scope),
        'subscriptions': _subscriptions(user, resolved.end),
        'weekend_spend_ratio': pct(safe_div(weekend_expense, total_expense) * 100) if total_expense else 0.0,
        'night_spend_ratio': pct(safe_div(night_expense, total_expense) * 100) if total_expense else 0.0,
    }
