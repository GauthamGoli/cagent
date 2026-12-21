"""Reconcile what the taxpayer reports against the Annual Information Statement (AIS).

AIS entries are normalised into a few categories. A parser for the portal's downloadable AIS
file will map into this shape; until it is fitted to a real file, entries can be loaded from CSV.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, Field

from cagent.facts import IndividualFacts
from cagent.money import ZERO, D


class AISCategory(StrEnum):
    SALARY = "salary"
    SAVINGS_INTEREST = "savings_interest"
    DEPOSIT_INTEREST = "deposit_interest"
    DIVIDEND = "dividend"
    RENT_RECEIVED = "rent_received"
    EQUITY_SALE = "equity_sale"  # sale consideration of listed shares / equity MF units
    OTHER = "other"


class AISEntry(BaseModel):
    category: AISCategory
    source_name: str
    source_id: str | None = Field(None, description="TAN or PAN of the reporting entity")
    amount: Decimal = Field(ge=0)
    tds: Decimal = Field(Decimal(0), ge=0)


def load_csv(path: Path) -> list[AISEntry]:
    """Columns: category, source_name, source_id, amount, tds."""
    with path.open() as fh:
        return [AISEntry(**{k: v for k, v in row.items() if v != ""}) for row in csv.DictReader(fh)]


class Severity(StrEnum):
    HIGH = "high"  # likely to trigger an adjustment or notice
    MEDIUM = "medium"
    INFO = "info"


@dataclass(frozen=True)
class Mismatch:
    area: str
    reported: Decimal
    per_ais: Decimal
    severity: Severity
    suggestion: str

    @property
    def difference(self) -> Decimal:
        return self.per_ais - self.reported


# Differences at or below this are ignored (rounding, small timing differences).
THRESHOLD = Decimal(100)


def _sum(entries: list[AISEntry], cat: AISCategory) -> Decimal:
    return sum((e.amount for e in entries if e.category is cat), ZERO)


def reconcile(facts: IndividualFacts, ais: list[AISEntry]) -> list[Mismatch]:
    out: list[Mismatch] = []
    o = facts.other_sources
    hp_rent = sum((D(h.rent_received) for h in facts.house_properties), ZERO)

    checks = [
        ("Salary", D(facts.salary.gross_salary), AISCategory.SALARY,
         "Check for a second employer or arrears; AIS salary higher than reported is a common notice trigger"),
        ("Savings interest", D(o.savings_interest), AISCategory.SAVINGS_INTEREST,
         "Add the missing savings interest, or give AIS feedback if the bank reported it wrongly"),
        ("Deposit interest", D(o.deposit_interest), AISCategory.DEPOSIT_INTEREST,
         "Report deposit interest on accrual basis; AIS shows what banks reported"),
        ("Dividends", D(o.dividends), AISCategory.DIVIDEND, "Add missing dividends"),
        ("Rent received", hp_rent, AISCategory.RENT_RECEIVED, "Check rent reported by tenants under 194-IB"),
    ]
    for area, reported, cat, suggestion in checks:
        per_ais = _sum(ais, cat)
        diff = per_ais - reported
        if abs(diff) <= THRESHOLD:
            continue
        severity = Severity.HIGH if diff > 0 else Severity.INFO
        if diff < 0:
            suggestion = "Reported more than AIS shows; fine if correct, keep the evidence"
        out.append(Mismatch(area, reported, per_ais, severity, suggestion))

    sales = _sum(ais, AISCategory.EQUITY_SALE)
    cg = facts.capital_gains
    reported_sales = D(cg.ltcg_112a_sale_value)
    if sales > THRESHOLD and (cg.stcg_111a + cg.ltcg_112a + cg.stcg_other + cg.ltcg_112) == 0:
        out.append(Mismatch(
            "Equity sales", reported_sales, sales, Severity.HIGH,
            "AIS shows share or fund sales but no capital gains are reported; add the broker's capital gains statement",
        ))

    # TDS: compare credit claimed per deductor with AIS/26AS.
    claimed: dict[str, Decimal] = {}
    for x in facts.tax_paid.salary_tds:
        claimed[x.employer.tan] = claimed.get(x.employer.tan, ZERO) + D(x.tds)
    for x in facts.tax_paid.other_tds:
        claimed[x.deductor.tan] = claimed.get(x.deductor.tan, ZERO) + D(x.tds)
    per_ais_tds: dict[str, Decimal] = {}
    for e in ais:
        if e.tds and e.source_id:
            per_ais_tds[e.source_id] = per_ais_tds.get(e.source_id, ZERO) + e.tds
    for tan in sorted(set(claimed) | set(per_ais_tds)):
        c, a = claimed.get(tan, ZERO), per_ais_tds.get(tan, ZERO)
        if abs(c - a) <= THRESHOLD:
            continue
        if c > a:
            out.append(Mismatch(
                f"TDS from {tan}", c, a, Severity.HIGH,
                "Credit claimed exceeds what the deductor filed; ask them to revise their TDS return or claim only what appears",
            ))
        else:
            out.append(Mismatch(
                f"TDS from {tan}", c, a, Severity.MEDIUM,
                "AIS shows more TDS than claimed; claim it and report the matching income",
            ))
    return out
