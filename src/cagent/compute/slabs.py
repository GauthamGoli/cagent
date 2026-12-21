"""Pure helpers for slab tax and surcharge."""

from decimal import Decimal

from cagent.money import ZERO, D


def slab_tax(income: Decimal, bands: list[dict]) -> Decimal:
    """Tax on income across progressive bands: [{upto: int|None, rate: percent}, ...]."""
    tax = ZERO
    lower = ZERO
    for band in bands:
        upper = None if band["upto"] is None else D(band["upto"])
        if income <= lower:
            break
        taxable = (income if upper is None else min(income, upper)) - lower
        tax += taxable * D(band["rate"]) / 100
        if upper is None:
            break
        lower = upper
    return tax


def basic_exemption(bands: list[dict]) -> Decimal:
    """Upper bound of the leading nil-rate band (the basic exemption limit)."""
    first = bands[0]
    return D(first["upto"]) if first["rate"] == 0 and first["upto"] is not None else ZERO


def surcharge_bracket(income: Decimal, brackets: list[dict]) -> tuple[Decimal, Decimal | None]:
    """(rate percent, threshold) for income; brackets apply when income *exceeds* 'above'."""
    applicable = [b for b in brackets if income > D(b["above"])]
    if not applicable:
        return ZERO, None
    b = applicable[-1]
    return D(b["rate"]), D(b["above"])


def surcharge(normal_tax: Decimal, special_tax: Decimal, rate: Decimal, special_cap: Decimal) -> Decimal:
    """Surcharge with the special-rate component capped (e.g. 15% on 111A/112/112A tax)."""
    return normal_tax * rate / 100 + special_tax * min(rate, special_cap) / 100
