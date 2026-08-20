"""Small shared helpers for the analytics services.

Money is always handled as ``Decimal`` and serialized as a 2-decimal string so
the API contract is stable regardless of the JSON encoder (never float).
"""
from __future__ import annotations

import math
from decimal import Decimal, ROUND_HALF_UP

TWO_PLACES = Decimal('0.01')
ZERO = Decimal('0.00')


def to_decimal(value) -> Decimal:
    """Coerce ``None``/int/float/str/Decimal to a quantized Decimal."""
    if value is None:
        return ZERO
    if not isinstance(value, Decimal):
        value = Decimal(str(value))
    return value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def money(value) -> str:
    """Serialize a monetary amount as a fixed 2-decimal string (e.g. '1250.00')."""
    return str(to_decimal(value))


def pct(value, places: int = 2):
    """Round a percentage/number to ``places`` decimals as a float, or None."""
    if value is None:
        return None
    return round(float(value), places)


def pct_change(current, previous):
    """Period-over-period change: ((current - previous) / previous) * 100.

    Returns None when there is no comparable previous value (None or zero) to
    avoid a misleading/infinite percentage.
    """
    if previous is None:
        return None
    previous = Decimal(str(previous))
    if previous == 0:
        return None
    current = Decimal(str(current or 0))
    return round(float((current - previous) / previous) * 100, 2)


def safe_div(numerator, denominator):
    """Divide, returning Decimal('0') when the denominator is zero/None."""
    if not denominator:
        return ZERO
    return Decimal(str(numerator or 0)) / Decimal(str(denominator))


def coefficient_of_variation(values):
    """Population coefficient of variation (std / mean) for a list of numbers.

    Returns None when it cannot be computed (fewer than 2 points, or mean == 0).
    """
    nums = [float(v) for v in values]
    if len(nums) < 2:
        return None
    mean = sum(nums) / len(nums)
    if mean == 0:
        return None
    variance = sum((x - mean) ** 2 for x in nums) / len(nums)
    return math.sqrt(variance) / mean
