"""Pure helpers for slab tax and surcharge with marginal relief."""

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


def surcharge_with_marginal_relief(
    income: Decimal, tax: Decimal, brackets: list[dict], tax_at: "callable[[Decimal], Decimal]"
) -> tuple[Decimal, Decimal]:
    """Return (surcharge, marginal_relief).

    brackets: [{above: threshold, rate: percent}] ascending. tax_at(x) gives income-tax on income x,
    used to apply marginal relief: tax + surcharge may not exceed the tax + surcharge payable at the
    threshold by more than the income above the threshold.
    """
    applicable = [b for b in brackets if income > D(b["above"])]
    if not applicable:
        return ZERO, ZERO
    bracket = applicable[-1]
    surcharge = tax * D(bracket["rate"]) / 100

    threshold = D(bracket["above"])
    lower = [b for b in brackets if D(b["above"]) < threshold]
    rate_at_threshold = D(lower[-1]["rate"]) if lower else ZERO
    tax_th = tax_at(threshold)
    cap = tax_th + tax_th * rate_at_threshold / 100 + (income - threshold)
    relief = max(ZERO, tax + surcharge - cap)
    return surcharge - relief, relief
