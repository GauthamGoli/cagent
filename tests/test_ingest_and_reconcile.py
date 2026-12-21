from datetime import date
from decimal import Decimal

from cagent.facts import Deductor, IndividualFacts, OtherSources, Salary, SalaryTDS, TaxPaid
from cagent.ingest.form16 import (
    ClaudeExtractor,
    Form16Extraction,
    Form16Quarter,
    check_form16,
    to_facts,
)
from cagent.reconcile.ais import AISCategory, AISEntry, Severity, reconcile


def extraction(**over):
    base = {
        "employer_name": "Acme Pvt Ltd", "employer_tan": "BLRA12345B", "employee_pan": "ABCPE1234F",
        "employee_name": "Test Person", "assessment_year": "2026-27", "regime": "new",
        "part_a_quarters": [Form16Quarter(quarter=q, amount_paid=375_000, tax_deducted=20_000)
                         for q in ("Q1", "Q2", "Q3", "Q4")],
        "part_a_total_tds": 80_000, "salary_17_1": 1_450_000, "perquisites_17_2": 50_000, "profits_17_3": 0,
        "gross_salary": 1_500_000, "exempt_allowances": [], "standard_deduction": 75_000, "professional_tax": 0,
        "deduction_80c": 0, "deduction_80ccd_1b": 0, "deduction_80ccd_2": 0, "deduction_80d": 0,
        "total_taxable_income": 1_425_000, "tax_payable": 97_500, "unreadable_fields": [],
    }
    base.update(over)
    return Form16Extraction(**base)


def test_form16_checks_pass_and_map_to_facts():
    review = check_form16(extraction())
    assert review.ok
    salary, tds = to_facts(review.extraction)
    assert salary.gross_salary == Decimal(1_500_000)
    assert tds.tds == Decimal(80_000)
    assert tds.income_chargeable == Decimal(1_425_000)


def test_form16_checks_catch_bad_totals_and_ids():
    review = check_form16(extraction(gross_salary=1_600_000, employee_pan="ABC123", part_a_total_tds=90_000))
    assert len(review.errors) == 3


class FakeResponse:
    def __init__(self, parsed):
        self.parsed_output = parsed
        self.stop_reason = "end_turn"


class FakeClient:
    """Stands in for anthropic.Anthropic(); records the request."""

    def __init__(self, parsed):
        self.calls = []
        outer = self

        class Messages:
            def parse(self, **kw):
                outer.calls.append(kw)
                return FakeResponse(parsed)

        class Beta:
            messages = Messages()

        self.beta = Beta()


def test_claude_extractor_sends_pdf_and_schema():
    client = FakeClient(extraction())
    out = ClaudeExtractor(client).extract_form16(b"%PDF-1.7 fake")
    assert out.employer_tan == "BLRA12345B"
    call = client.calls[0]
    assert call["model"] == "claude-opus-5-5"
    assert call["output_format"] is Form16Extraction
    assert call["messages"][0]["content"][0]["type"] == "document"


def test_ais_reconciliation_flags_missing_income_and_tds():
    facts = IndividualFacts(
        date_of_birth=date(1990, 6, 15),
        salary=Salary(gross_salary=1_500_000),
        other_sources=OtherSources(savings_interest=5_000),
        tax_paid=TaxPaid(salary_tds=[SalaryTDS(employer=Deductor(tan="BLRA12345B", name="Acme"),
                                               income_chargeable=1_425_000, tds=80_000)]),
    )
    ais = [
        AISEntry(category=AISCategory.SALARY, source_name="Acme", source_id="BLRA12345B",
                 amount=Decimal(1_500_000), tds=Decimal(80_000)),
        AISEntry(category=AISCategory.SAVINGS_INTEREST, source_name="HDFC Bank", amount=Decimal(9_000)),
        AISEntry(category=AISCategory.DEPOSIT_INTEREST, source_name="SBI", source_id="MUMS12345C",
                 amount=Decimal(40_000), tds=Decimal(4_000)),
        AISEntry(category=AISCategory.EQUITY_SALE, source_name="Zerodha", amount=Decimal(250_000)),
    ]
    found = {m.area: m for m in reconcile(facts, ais)}
    assert found["Savings interest"].difference == Decimal(4_000)
    assert found["Deposit interest"].severity is Severity.HIGH
    assert found["Equity sales"].severity is Severity.HIGH
    assert found["TDS from MUMS12345C"].severity is Severity.MEDIUM
    assert "Salary" not in found
