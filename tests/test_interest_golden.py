"""Interest u/s 234A/B/C and fee u/s 234F, AY 2026-27 (due date 31 Jul 2026)."""

from datetime import date
from decimal import Decimal

from cagent.compute.interest import months_inclusive
from cagent.compute.packs.individual import Regime, compute_regime
from cagent.facts import Challan, Deductor, IndividualFacts, Salary, SalaryTDS, TaxPaid
from cagent.periods import Period
from cagent.rules import default_registry

FY = Period.financial_year(2025)
RULES = default_registry()


def facts(filing_date, sa=()):
    return IndividualFacts(
        date_of_birth=date(1990, 6, 15),
        salary=Salary(gross_salary=1_500_000, basic_plus_da=750_000),
        tax_paid=TaxPaid(
            salary_tds=[SalaryTDS(employer=Deductor(tan="BLRA12345B", name="Acme"),
                                  income_chargeable=1_425_000, tds=80_000)],
            self_assessment_tax=[Challan(date=d, amount=a) for d, a in sa],
        ),
        filing_date=filing_date,
    )


def test_months_count_part_months_as_full():
    assert months_inclusive(date(2026, 8, 1), date(2026, 12, 21)) == 5
    assert months_inclusive(date(2026, 4, 1), date(2026, 4, 1)) == 1
    assert months_inclusive(date(2026, 8, 1), date(2026, 7, 31)) == 0


def test_belated_return_with_no_advance_tax():
    # Liability 97,500, TDS 80,000 -> assessed tax 17,500.
    # 234A: 17,500 x 1% x 5 (Aug-Dec) = 875
    # 234B: 17,500 x 1% x 9 (Apr-Dec) = 1,575
    # 234C: 2,600x3% + 7,800x3% + 13,100x3% + 17,500x1% = 78 + 234 + 393 + 175 = 880
    # 234F: 5,000 (income above 5 lakh)
    r = compute_regime(facts(date(2026, 12, 21)), FY, Regime.NEW, RULES)
    assert r.trace["interest.234a"] == Decimal(875)
    assert r.trace["interest.234b"] == Decimal(1_575)
    assert r.trace["interest.234c"] == Decimal(880)
    assert r.trace["fee.234f"] == Decimal(5_000)
    assert r.net_payable == Decimal(25_830)


def test_on_time_return_with_self_assessment_tax():
    # SA tax 17,500 paid 15 Jul: 234B 17,500 x 1% x 4 (Apr-Jul) = 700; 234C 880; no 234A/F.
    r = compute_regime(facts(date(2026, 7, 20), sa=[(date(2026, 7, 15), 17_500)]), FY, Regime.NEW, RULES)
    assert r.trace["interest.234a"] == 0
    assert r.trace["interest.234b"] == Decimal(700)
    assert r.trace["fee.234f"] == 0
    assert r.net_payable == Decimal(1_580)
