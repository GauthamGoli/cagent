"""Money helpers. All amounts are Decimal rupees; floats are never used."""

from decimal import ROUND_HALF_UP, Decimal

ZERO = Decimal(0)


def D(value: object) -> Decimal:
    """Convert int, str or Decimal to Decimal. Floats are rejected to avoid binary rounding."""
    if isinstance(value, float):
        raise TypeError("Use str or int for money, never float")
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def rupees(value: Decimal) -> Decimal:
    """Round to whole rupees, half up."""
    return value.quantize(Decimal(1), rounding=ROUND_HALF_UP)


def round_to_nearest(value: Decimal, multiple: int) -> Decimal:
    """Round to the nearest multiple, with halves rounded up (sections 288A and 288B style)."""
    m = Decimal(multiple)
    return (value / m).quantize(Decimal(1), rounding=ROUND_HALF_UP) * m


def clamp(value: Decimal, low: Decimal = ZERO, high: Decimal | None = None) -> Decimal:
    if value < low:
        return low
    if high is not None and value > high:
        return high
    return value
