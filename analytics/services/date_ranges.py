"""Date-range resolution for analytics endpoints.

Single source of truth for turning a ``range`` query param (plus optional
custom start/end dates) into a concrete window and its immediately-preceding
equal-duration window for period-over-period comparisons.

All datetimes are timezone-aware (project runs USE_TZ=True, TIME_ZONE='UTC').
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Optional

from dateutil.relativedelta import relativedelta
from django.utils import timezone


class InvalidDateRange(ValueError):
    """Raised for an unknown range key or malformed custom dates."""


# Canonical range keys the resolver understands.
SUPPORTED = {'today', '7d', '30d', 'this_month', 'last_month', 'this_year',
             '90d', '6m', '1y', 'all_time', 'custom'}

# UI dropdown labels (lowercased, spaces -> underscores) mapped to canonical keys.
# NOTE: three resolvers exist — this one, engine.PERIOD_MAP and periods.SELECTION_MAP.
# They must recognise the same UI keys or a period silently falls back to a different
# window in one surface than another. Keep new keys in step across all three.
ALIASES = {
    'this_week': '7d',
    'past_3_months': '90d',
    '3m': '90d',
    'past_6_months': '6m',
    'previous_month': 'last_month',
    'ytd': 'this_year',
    'custom_range': 'custom',
}

DEFAULT_RANGE = 'this_month'


@dataclass
class ResolvedRange:
    key: str
    start: datetime
    end: datetime
    prev_start: Optional[datetime]
    prev_end: Optional[datetime]

    @property
    def has_comparison(self) -> bool:
        return self.prev_start is not None and self.prev_end is not None

    @property
    def days(self) -> int:
        return max(1, (self.end - self.start).days + 1)


def _normalize(range_key: Optional[str]) -> str:
    if not range_key:
        return DEFAULT_RANGE
    key = range_key.strip().lower().replace(' ', '_')
    key = ALIASES.get(key, key)
    if key not in SUPPORTED:
        raise InvalidDateRange(
            f"Unsupported range '{range_key}'. Use one of: "
            f"today, 7d, 30d, this_month, 90d, 6m, 1y, all_time, custom."
        )
    return key


def _parse_custom(start_date: Optional[str], end_date: Optional[str]):
    if not start_date or not end_date:
        raise InvalidDateRange("range=custom requires both start_date and end_date (YYYY-MM-DD).")
    try:
        start_d = datetime.strptime(start_date, '%Y-%m-%d').date()
        end_d = datetime.strptime(end_date, '%Y-%m-%d').date()
    except ValueError:
        raise InvalidDateRange("start_date/end_date must be ISO dates (YYYY-MM-DD).")
    if start_d > end_d:
        raise InvalidDateRange("start_date must not be after end_date.")
    start = timezone.make_aware(datetime.combine(start_d, time.min))
    end = timezone.make_aware(datetime.combine(end_d, time.max))
    return start, end


def _earliest_transaction_date(user):
    from transaction.models import Transaction
    earliest = (
        Transaction.objects.filter(user=user)
        .order_by('date')
        .values_list('date', flat=True)
        .first()
    )
    return earliest


def resolve(user, range_key=None, start_date=None, end_date=None) -> ResolvedRange:
    """Resolve the requested range into a ResolvedRange for ``user``."""
    now = timezone.now()
    key = _normalize(range_key)

    if key == 'custom':
        start, end = _parse_custom(start_date, end_date)
    elif key == 'today':
        start, end = now.replace(hour=0, minute=0, second=0, microsecond=0), now
    elif key == '7d':
        start, end = now - timedelta(days=7), now
    elif key == '30d':
        start, end = now - timedelta(days=30), now
    elif key == 'this_month':
        start, end = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0), now
    elif key == 'last_month':
        # A COMPLETED month: ends on that month's last day, not today.
        this_month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        start = this_month_start - relativedelta(months=1)
        end = this_month_start - timedelta(microseconds=1)
    elif key == 'this_year':
        start = now.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
        end = now
    elif key == '90d':
        start, end = now - timedelta(days=90), now
    elif key == '6m':
        start, end = now - relativedelta(months=6), now
    elif key == '1y':
        start, end = now - relativedelta(years=1), now
    else:  # all_time
        start = _earliest_transaction_date(user) or (now - relativedelta(years=1))
        end = now

    if key == 'all_time':
        prev_start = prev_end = None
    else:
        duration = end - start
        prev_end = start
        prev_start = start - duration

    return ResolvedRange(key=key, start=start, end=end, prev_start=prev_start, prev_end=prev_end)


def range_payload(rr: ResolvedRange) -> dict:
    """Compact JSON description of the resolved window for API responses."""
    return {
        'key': rr.key,
        'start_date': rr.start.date().isoformat(),
        'end_date': rr.end.date().isoformat(),
    }
