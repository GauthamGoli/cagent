"""Interest under sections 234A, 234B and 234C, and the 234F late filing fee.

Simple interest at 1% per month, any part of a month counted as a full month, on amounts
rounded down to the nearest 100 (Rule 119A).
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from cagent.facts import Challan
from cagent.money import ZERO, D, clamp


def months_inclusive(start: date, end: date) -> int:
    """Calendar months from start to end, counting part months as full. 0 if end < start."""
    if end < start:
        return 0
    return (end.year - start.year) * 12 + end.month - start.month + 1


def floor_to(value: Decimal, multiple: int) -> Decimal:
    m = D(multiple)
    return (clamp(value) // m) * m


def _segmented_interest(
    base: Decimal, start: date, end: date, payments: list[Challan], rate: Decimal, rounding: int
) -> Decimal:
    """Interest on a balance that payments reduce over time.

    Each payment's amount bears interest from start to its payment month; the balance left
    after all payments bears interest to `end`.
    """
    interest = ZERO
    remaining = base
    for p in sorted(payments, key=lambda c: c.date):
        if remaining <= 0:
            break
        if p.date < start:
            continue
        covered = min(D(p.amount), remaining)
        interest += floor_to(covered, rounding) * rate / 100 * months_inclusive(start, p.date)
        remaining -= covered
    interest += floor_to(remaining, rounding) * rate / 100 * months_inclusive(start, end)
    return interest


def interest_234a(
    liability: Decimal, prepaid: Decimal, sa_payments: list[Challan], due: date, filed: date, params: dict
) -> Decimal:
    """prepaid = TDS + TCS + advance tax. SA tax paid by the due date also reduces the base."""
    if filed <= due:
        return ZERO
    sa_by_due = sum((D(p.amount) for p in sa_payments if p.date <= due), ZERO)
    base = clamp(liability - prepaid - sa_by_due)
    later = [p for p in sa_payments if p.date > due]
    return _segmented_interest(
        base, due + timedelta(days=1), filed, later, D(params["rate_per_month"]), params["round_base_down_to"]
    )


def interest_234b(
    assessed_tax: Decimal, advance: list[Challan], sa_payments: list[Challan], fy_end: date, filed: date, params: dict
) -> Decimal:
    """assessed_tax = liability - TDS - TCS. Tax paid by 31 March counts as advance tax."""
    if assessed_tax < D(params["min_assessed_tax"]):
        return ZERO
    paid_in_year = sum((D(p.amount) for p in advance if p.date <= fy_end), ZERO)
    paid_in_year += sum((D(p.amount) for p in sa_payments if p.date <= fy_end), ZERO)
    if paid_in_year >= assessed_tax * D(params["paid_pct_threshold"]) / 100:
        return ZERO
    shortfall = assessed_tax - paid_in_year
    later = [p for p in sa_payments if p.date > fy_end]
    return _segmented_interest(
        shortfall, fy_end + timedelta(days=1), filed, later, D(params["rate_per_month"]), params["round_base_down_to"]
    )


def interest_234c(assessed_tax: Decimal, advance: list[Challan], fy_start: date, params: dict) -> Decimal:
    if assessed_tax < D(params["min_assessed_tax"]):
        return ZERO
    rate = D(params["rate_per_month"])
    total = ZERO
    for inst in params["instalments"]:
        month, day = (int(x) for x in inst["due"].split("-"))
        year = fy_start.year if month >= fy_start.month else fy_start.year + 1
        due = date(year, month, day)
        paid = sum((D(p.amount) for p in advance if p.date <= due), ZERO)
        if inst["safe_pct"] is not None and paid >= assessed_tax * D(inst["safe_pct"]) / 100:
            continue
        shortfall = assessed_tax * D(inst["pct"]) / 100 - paid
        total += floor_to(shortfall, params["round_base_down_to"]) * rate / 100 * inst["months"]
    return total


def fee_234f(total_income: Decimal, basic_exemption_limit: Decimal, due: date, filed: date, params: dict) -> Decimal:
    if filed <= due or total_income <= basic_exemption_limit:
        return ZERO
    if total_income <= D(params["reduced_if_income_upto"]):
        return D(params["reduced_fee"])
    return D(params["fee"])
