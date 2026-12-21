"""Form 16 (Form 130 under the 2026 Rules) extraction.

The model only reads the document into typed fields. Every number is then checked with plain
code (PAN/TAN format, totals that must add up) before it can become a fact. A field that fails a
check goes to review instead of into the computation.
"""

from __future__ import annotations

import base64
import re
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel, Field

from cagent.facts import Deductor, ExemptAllowance, Salary, SalaryTDS

PAN_RE = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")
TAN_RE = re.compile(r"^[A-Z]{4}[0-9]{5}[A-Z]$")
TOLERANCE = Decimal(1)  # rupees; Form 16s are sometimes rounded line by line


class Form16Allowance(BaseModel):
    section: str = Field(description="Exemption section as printed, e.g. 10(13A), 10(5)")
    amount: int


class Form16Quarter(BaseModel):
    quarter: Literal["Q1", "Q2", "Q3", "Q4"]
    amount_paid: int
    tax_deducted: int


class Form16Extraction(BaseModel):
    """Fields read from Form 16 Parts A and B. Amounts are whole rupees; 0 if absent."""

    employer_name: str
    employer_tan: str
    employee_pan: str
    employee_name: str
    assessment_year: str = Field(description="As printed, e.g. 2026-27")
    regime: Literal["new", "old", "not_stated"] = Field(
        description="Whether the employer computed TDS under section 115BAC (new) or not"
    )
    part_a_quarters: list[Form16Quarter]
    part_a_total_tds: int
    salary_17_1: int
    perquisites_17_2: int
    profits_17_3: int
    gross_salary: int
    exempt_allowances: list[Form16Allowance]
    standard_deduction: int
    professional_tax: int
    deduction_80c: int
    deduction_80ccd_1b: int
    deduction_80ccd_2: int
    deduction_80d: int
    total_taxable_income: int
    tax_payable: int
    unreadable_fields: list[str] = Field(description="Names of fields that could not be read clearly")


class Extractor(Protocol):
    def extract_form16(self, pdf: bytes) -> Form16Extraction: ...


class ClaudeExtractor:
    """Reads a Form 16 PDF with Claude and structured outputs. Needs the `llm` extra."""

    MODEL = "claude-opus-5-5"
    PROMPT = (
        "This is an Indian Form 16 (TDS certificate for salary). Read Part A and Part B into the "
        "schema. Copy numbers exactly as printed, as whole rupees. Use 0 for lines that are absent. "
        "Do not compute or correct anything: if a total looks wrong, copy it as printed. List in "
        "unreadable_fields any field you could not read with confidence."
    )

    def __init__(self, client=None) -> None:
        if client is None:
            import anthropic

            client = anthropic.Anthropic()
        self.client = client

    def extract_form16(self, pdf: bytes) -> Form16Extraction:
        response = self.client.beta.messages.parse(
            model=self.MODEL,
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={"effort": "high"},
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "document",
                            "source": {
                                "type": "base64",
                                "media_type": "application/pdf",
                                "data": base64.standard_b64encode(pdf).decode(),
                            },
                        },
                        {"type": "text", "text": self.PROMPT},
                    ],
                }
            ],
            output_format=Form16Extraction,
        )
        if response.stop_reason == "refusal" or response.parsed_output is None:
            raise RuntimeError(f"Extraction did not complete (stop_reason={response.stop_reason})")
        return response.parsed_output


@dataclass
class Form16Review:
    extraction: Form16Extraction
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def check_form16(x: Form16Extraction, expected_ay: str = "2026-27") -> Form16Review:
    """Deterministic checks. Errors block use; warnings need a human look."""
    r = Form16Review(x)
    if not PAN_RE.match(x.employee_pan):
        r.errors.append(f"Employee PAN {x.employee_pan!r} is not a valid PAN")
    if not TAN_RE.match(x.employer_tan):
        r.errors.append(f"Employer TAN {x.employer_tan!r} is not a valid TAN")
    if x.assessment_year.replace(" ", "") != expected_ay:
        r.errors.append(f"Form is for AY {x.assessment_year}, expected {expected_ay}")
    parts = x.salary_17_1 + x.perquisites_17_2 + x.profits_17_3
    if abs(parts - x.gross_salary) > TOLERANCE:
        r.errors.append(f"17(1)+17(2)+17(3) = {parts} but gross salary reads {x.gross_salary}")
    q_total = sum(q.tax_deducted for q in x.part_a_quarters)
    if x.part_a_quarters and abs(q_total - x.part_a_total_tds) > TOLERANCE:
        r.errors.append(f"Quarterly TDS adds to {q_total} but Part A total reads {x.part_a_total_tds}")
    if x.unreadable_fields:
        r.warnings.append("Could not read clearly: " + ", ".join(x.unreadable_fields))
    if x.regime == "not_stated":
        r.warnings.append("Form does not say which regime the employer used")
    r.warnings.append(
        "Form 16 does not show basic pay + DA; enter it to apply HRA and employer NPS limits"
    )
    return r


def to_facts(x: Form16Extraction) -> tuple[Salary, SalaryTDS]:
    """Map a checked extraction to salary facts and a TDS credit."""
    allowances = [a for a in x.exempt_allowances if a.section != "10(13A)"]
    hra = next((a.amount for a in x.exempt_allowances if a.section == "10(13A)"), 0)
    salary = Salary(
        gross_salary=x.gross_salary,
        perquisites=x.perquisites_17_2,
        profits_in_lieu=x.profits_17_3,
        professional_tax=x.professional_tax,
        exempt_allowances=[ExemptAllowance(nature=a.section, amount=a.amount) for a in allowances],
    )
    if hra:
        # The employer's HRA figure is kept as a declared exemption until rent and salary details
        # are entered; then the engine recomputes it.
        salary.exempt_allowances.append(ExemptAllowance(nature="10(13A)", amount=hra))
    income_chargeable = Decimal(x.gross_salary) - sum(Decimal(a.amount) for a in x.exempt_allowances)
    income_chargeable -= Decimal(x.standard_deduction + x.professional_tax)
    tds = SalaryTDS(
        employer=Deductor(tan=x.employer_tan, name=x.employer_name),
        income_chargeable=max(income_chargeable, Decimal(0)),
        tds=x.part_a_total_tds,
    )
    return salary, tds


def read_form16(path: Path, extractor: Extractor) -> Form16Review:
    return check_form16(extractor.extract_form16(path.read_bytes()))
