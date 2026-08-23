"""
Analytics v2 — dual period resolution (Rolling Horizon Engine).

The SAME dropdown selection is read two ways (see spec §0):

  * BACKWARD  `resolve_trailing_window`  -> Financial Health, Budget Performance
              ("how did I do over a window ending today?")
  * FORWARD   `resolve_forecast_horizon` -> Money Forecast, Safe to Spend
              ("where will I be N days from today / what can I spend next N days?")

>>> LOAD-BEARING REDEFINITION (spec §7): "All Time" means different things per
    direction. Backward tiles read it as *all history up to today*. Forward tiles
    read it as *the next 365 days* — NOT "forecast forever", NOT "no forecast".
    Do not "fix" this into consistency.

Both resolvers are pure functions of (selection, today) — `today` is injected so
tests control it; never call timezone.now() inside these.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta

from dateutil.relativedelta import relativedelta
from django.utils import timezone

# Flat day counts (not calendar arithmetic) — matches the literal spec and keeps
# backward/forward windows symmetric. Named + tunable, per spec §1.1.
HORIZON_DAYS = {'threeMonths': 90, 'sixMonths': 180, 'allTime': 365}

# Incoming range/label -> canonical selection.
SELECTION_MAP = {
    'this_month': 'thisMonth', 'thismonth': 'thisMonth',
    '90d': 'threeMonths', '3m': 'threeMonths', 'three_months': 'threeMonths', 'past_3_months': 'threeMonths',
    '6m': 'sixMonths', 'six_months': 'sixMonths',
    '1y': 'allTime', 'all_time': 'allTime', 'alltime': 'allTime',
    'last_month': 'lastMonth', 'lastmonth': 'lastMonth', 'previous_month': 'lastMonth',
    'this_year': 'thisYear', 'thisyear': 'thisYear', 'ytd': 'thisYear',
    'specific_month': 'specificMonth',
    'custom': 'customRange', 'custom_range': 'customRange',
}


def normalize_selection(range_key):
    if not range_key:
        return 'thisMonth'
    return SELECTION_MAP.get(str(range_key).strip().lower().replace(' ', '_'), 'thisMonth')


def _aware(d, end=False):
    return timezone.make_aware(datetime.combine(d, time.max if end else time.min))


def _month_bounds(d):
    start = d.replace(day=1)
    end = (start + relativedelta(months=1)) - timedelta(days=1)
    return start, end


def resolve_trailing_window(selection, today, *, start_date=None, end_date=None,
                            month=None, inception=None):
    """Backward window ending today (or at a completed period's end). See spec §1.2."""
    tdate = today.date()

    if selection == 'thisMonth':
        mstart, _ = _month_bounds(tdate)
        start, end = _aware(mstart), today
        pms, _ = _month_bounds(mstart - relativedelta(months=1))
        prev_start, prev_end = _aware(pms), _aware(mstart - timedelta(days=1), end=True)
        is_current = True
    elif selection == 'threeMonths':
        start, end = today - timedelta(days=90), today
        prev_start, prev_end = today - timedelta(days=180), start
        is_current = True
    elif selection == 'sixMonths':
        start, end = today - timedelta(days=180), today
        prev_start, prev_end = today - timedelta(days=360), start
        is_current = True
    elif selection == 'allTime':
        start = inception or (today - relativedelta(years=1))
        end = today
        prev_start = prev_end = None          # no "before all time" — comparison disabled
        is_current = True
    elif selection == 'lastMonth':
        # A COMPLETED month: the window ends at that month's last day, not today, so the
        # figures stop changing once the month is over.
        mstart, mend = _month_bounds(tdate - relativedelta(months=1))
        start, end = _aware(mstart), _aware(mend, end=True)
        pms, pme = _month_bounds(mstart - relativedelta(months=1))
        prev_start, prev_end = _aware(pms), _aware(pme, end=True)
        is_current = False
    elif selection == 'thisYear':
        ystart = tdate.replace(month=1, day=1)
        start, end = _aware(ystart), today
        prev_start = _aware(ystart - relativedelta(years=1))
        prev_end = _aware(ystart - timedelta(days=1), end=True)
        is_current = True
    elif selection == 'specificMonth':
        mstart, mend = _month_bounds(month)
        is_current = (mstart.year == tdate.year and mstart.month == tdate.month)
        start = _aware(mstart)
        end = today if is_current else _aware(mend, end=True)
        pms, pme = _month_bounds(mstart - relativedelta(months=1))
        prev_start, prev_end = _aware(pms), _aware(pme, end=True)
    else:  # customRange
        start, end = _aware(start_date), _aware(end_date, end=True)
        duration = end - start
        prev_end, prev_start = start, start - duration
        is_current = end.date() >= tdate

    days_total = max(1, (end - start).days + 1)
    reach = min(end, today)
    days_elapsed = max(0, (reach - start).days + 1) if reach >= start else 0
    days_elapsed = min(days_elapsed, days_total)
    return {
        'startDate': start, 'endDate': end, 'type': selection,
        'previousStartDate': prev_start, 'previousEndDate': prev_end,
        'isCurrent': is_current, 'daysTotal': days_total,
        'daysElapsed': days_elapsed, 'daysRemaining': max(0, days_total - days_elapsed),
    }


def resolve_forecast_horizon(selection, today, *, start_date=None, end_date=None, month=None):
    """Forward horizon from today. See spec §1.3. `isForecastable=False` => the
    selection is a fully-elapsed past window; caller uses the actual/reconstructed
    fallback instead of projecting (§4.4)."""
    tdate = today.date()
    is_forecastable = True
    # velocityAnchor = where "spend so far in the horizon" is measured from. For This
    # Month it's the calendar-month start (so we have month-to-date velocity, the v1
    # anchor behavior); for rolling horizons it's today (zero elapsed -> reweight).
    velocity_anchor = today

    if selection == 'thisMonth':
        mstart, mend = _month_bounds(tdate)
        start, end = today, _aware(mend, end=True)
        velocity_anchor = _aware(mstart)
    elif selection == 'threeMonths':
        start, end = today, today + timedelta(days=HORIZON_DAYS['threeMonths'])
    elif selection == 'sixMonths':
        start, end = today, today + timedelta(days=HORIZON_DAYS['sixMonths'])
    elif selection == 'allTime':
        # NOT all-history — the next 365 days (spec §7).
        start, end = today, today + timedelta(days=HORIZON_DAYS['allTime'])
    elif selection == 'lastMonth':
        # A finished month cannot be forecast — the caller falls back to what actually
        # happened rather than projecting a past window (spec §4.4).
        is_forecastable = False
        mstart, mend = _month_bounds(tdate - relativedelta(months=1))
        start, end = _aware(mstart), _aware(mend, end=True)
    elif selection == 'thisYear':
        # Forward to the end of the calendar year.
        yend = tdate.replace(month=12, day=31)
        start, end = today, _aware(yend, end=True)
        velocity_anchor = _aware(tdate.replace(month=1, day=1))
    elif selection == 'specificMonth':
        mstart, mend = _month_bounds(month)
        if mstart.year == tdate.year and mstart.month == tdate.month:
            start, end, velocity_anchor = today, _aware(mend, end=True), _aware(mstart)
        else:
            is_forecastable = False
            start, end = _aware(mstart), _aware(mend, end=True)
    else:  # customRange
        rs, re = _aware(start_date), _aware(end_date, end=True)
        if re > today:
            start, end = max(today, rs), re
        else:
            is_forecastable, start, end = False, rs, re

    days_total = max(1, (end - start).days + 1)
    days_elapsed = max(0, (today - velocity_anchor).days) if today > velocity_anchor else 0
    days_remaining = max(0, (end - today).days) if end > today else 0
    horizon_len = timedelta(days=days_total)
    return {
        'startDate': start, 'endDate': end, 'type': selection,
        'velocityAnchor': velocity_anchor,
        'daysTotal': days_total, 'daysElapsed': days_elapsed, 'daysRemaining': days_remaining,
        'isForecastable': is_forecastable,
        # forecast vs a completed actual: "vs last N days" (spec §1.4)
        'comparisonWindowStart': start - horizon_len, 'comparisonWindowEnd': start,
    }


def redistribute_weights(weights: dict, available: dict) -> dict:
    """Shared 'redistribute unavailable weights' utility (spec §2 / §4.2). Given a
    weight map and which keys are available, scale the available weights up so they
    sum to the original total. Never silently treats a missing component as 0."""
    total = sum(weights.values())
    avail_total = sum(w for k, w in weights.items() if available.get(k))
    if avail_total <= 0:
        return {k: 0.0 for k in weights}
    scale = total / avail_total
    return {k: (weights[k] * scale if available.get(k) else 0.0) for k in weights}
