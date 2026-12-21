"""Golden cases for FY 2025-26 (AY 2026-27), worked by hand.

Each case states the arithmetic so a reviewer can check it without running code.
"""

from datetime import date
from decimal import Decimal

import pytest

from cagent.compute.packs.individual import Regime, compute_individual, compute_regime
from cagent.facts import (
    Deductions,
    Deductor,
    HouseProperty,
    IndividualFacts,
    PropertyUse,
    Salary,
    SalaryTDS,
    TaxPaid,
)
from cagent.periods import Period
from cagent.rules import default_registry

FY = Period.financial_year(2025)
RULES = default_registry()
DOB = date(1990, 6, 15)


def salaried(gross: int, **kw) -> IndividualFacts:
    return IndividualFacts(date_of_birth=DOB, salary=Salary(gross_salary=gross, basic_plus_da=gross // 2), **kw)


def new(facts):
    return compute_regime(facts, FY, Regime.NEW, RULES)


def old(facts):
    return compute_regime(facts, FY, Regime.OLD, RULES)


def test_new_regime_15_lakh():
    # 15,00,000 - 75,000 = 14,25,000
    # 4-8L 5% = 20,000; 8-12L 10% = 40,000; 12-14.25L 15% = 33,750 -> 93,750; cess 3,750
    r = new(salaried(1_500_000))
    assert r.total_income == Decimal(1_425_000)
    assert r.trace["tax.on_total_income"] == Decimal(93_750)
    assert r.total_tax_liability == Decimal(97_500)


def test_new_regime_full_rebate_at_12_lakh():
    # 12,75,000 - 75,000 = 12,00,000; tax 60,000; rebate 60,000
    r = new(salaried(1_275_000))
    assert r.total_income == Decimal(1_200_000)
    assert r.trace["tax.rebate_87a"] == Decimal(60_000)
    assert r.total_tax_liability == 0


def test_new_regime_rebate_marginal_relief():
    # TI 12,10,000: tax 61,500; excess over 12L = 10,000 -> tax limited to 10,000; cess 400
    r = new(salaried(1_285_000))
    assert r.total_income == Decimal(1_210_000)
    assert r.trace["tax.rebate_87a"] == Decimal(51_500)
    assert r.total_tax_liability == Decimal(10_400)


def test_old_regime_with_80c_and_professional_tax():
    # 10,00,000 - 50,000 - 2,500 = 9,47,500; less 80C 1,50,000 = 7,97,500
    # 2.5-5L 5% = 12,500; 5-7.975L 20% = 59,500 -> 72,000; cess 2,880
    f = IndividualFacts(
        date_of_birth=DOB,
        salary=Salary(gross_salary=1_000_000, basic_plus_da=500_000, professional_tax=2_500),
        deductions=Deductions(sec_80c=200_000),
    )
    r = old(f)
    assert r.trace["ded.80c"] == Decimal(150_000)
    assert r.total_income == Decimal(797_500)
    assert r.total_tax_liability == Decimal(74_880)


def test_hra_exemption_metro():
    # Least of 2,40,000 received; 2,40,000 - 60,000 = 1,80,000; 50% of 6,00,000 = 3,00,000
    f = IndividualFacts(
        date_of_birth=DOB,
        salary=Salary(
            gross_salary=1_200_000, basic_plus_da=600_000, hra_received=240_000,
            rent_paid=240_000, rented_city="mumbai",
        ),
    )
    assert old(f).trace["salary.hra_exempt"] == Decimal(180_000)
    assert new(f).trace["salary.hra_exempt"] == 0


def test_surcharge_without_marginal_relief():
    # TI 60,00,000 new regime: slab tax 13,80,000; surcharge 10% = 1,38,000; cess 60,720
    r = new(salaried(6_075_000))
    assert r.trace["tax.on_total_income"] == Decimal(1_380_000)
    assert r.trace["tax.surcharge"] == Decimal(138_000)
    assert r.total_tax_liability == Decimal(1_578_720)


def test_surcharge_marginal_relief():
    # TI 50,10,000: tax 10,83,000; surcharge 1,08,300; cap 10,80,000 + 10,000 = 10,90,000
    # surcharge after relief 7,000; cess 4% of 10,90,000 = 43,600
    r = new(salaried(5_085_000))
    assert r.total_income == Decimal(5_010_000)
    assert r.trace["tax.surcharge"] == Decimal(7_000)
    assert r.total_tax_liability == Decimal(1_133_600)


def test_self_occupied_interest_old_only():
    f = IndividualFacts(
        date_of_birth=DOB,
        salary=Salary(gross_salary=1_500_000, basic_plus_da=750_000),
        house_properties=[HouseProperty(use=PropertyUse.SELF_OCCUPIED, interest_on_loan=300_000)],
    )
    assert old(f).trace["income.house_property"] == Decimal(-200_000)
    assert new(f).trace["income.house_property"] == 0


def test_let_out_property():
    # NAV 3,00,000 - 20,000 = 2,80,000; 30% = 84,000; interest 1,00,000 -> 96,000
    f = IndividualFacts(
        date_of_birth=DOB,
        house_properties=[
            HouseProperty(use=PropertyUse.LET_OUT, rent_received=300_000,
                          municipal_taxes_paid=20_000, interest_on_loan=100_000)
        ],
    )
    assert new(f).trace["income.house_property"] == Decimal(96_000)


def test_refund_and_regime_recommendation():
    f = salaried(1_500_000, tax_paid=TaxPaid(salary_tds=[SalaryTDS(employer=Deductor(tan="BLRA12345B", name="Acme"), income_chargeable=1_425_000, tds=120_000)]))
    result = compute_individual(f, FY, RULES)
    assert result.recommended is Regime.NEW
    assert result.new.net_payable == Decimal(-22_500)
    assert result.itr1_eligible


def test_itr1_ineligible_above_50_lakh():
    result = compute_individual(salaried(6_075_000), FY, RULES)
    assert not result.itr1_eligible


def test_every_step_is_traced_with_rule_versions():
    r = new(salaried(1_500_000))
    slab = next(s for s in r.trace.steps if s.key == "tax.on_total_income")
    assert slab.rules == ("slabs.new_regime@v1 (IT1961 s.115BAC(1A))",)


@pytest.mark.parametrize("year", [2026])
def test_no_rules_yet_for_2025_act(year):
    from cagent.rules import RuleNotFound

    with pytest.raises(RuleNotFound):
        compute_regime(salaried(1_000_000), Period.financial_year(year), Regime.NEW, RULES)
