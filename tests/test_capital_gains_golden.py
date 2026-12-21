"""Capital gains golden cases, FY 2025-26 (AY 2026-27)."""

from datetime import date
from decimal import Decimal

from cagent.compute.packs.individual import Regime, compute_regime
from cagent.facts import CapitalGains, IndividualFacts, Salary
from cagent.periods import Period
from cagent.rules import default_registry

FY = Period.financial_year(2025)
RULES = default_registry()


def facts(gross=0, **cg):
    return IndividualFacts(
        date_of_birth=date(1990, 6, 15),
        salary=Salary(gross_salary=gross, basic_plus_da=gross // 2),
        capital_gains=CapitalGains(**cg),
    )


def run(f, regime):
    return compute_regime(f, FY, regime, RULES)


def test_new_regime_rebate_not_on_111a_tax():
    # Normal 10,00,000: slab 40,000. 111A 1,00,000 at 20% = 20,000. TI 11,00,000 <= 12L,
    # but the rebate covers only slab tax: 40,000. Tax 20,000 + cess 800.
    r = run(facts(1_075_000, stcg_111a=100_000), Regime.NEW)
    assert r.total_income == Decimal(1_100_000)
    assert r.trace["tax.rebate_87a"] == Decimal(40_000)
    assert r.total_tax_liability == Decimal(20_800)


def test_basic_exemption_shortfall_new_regime():
    # Only 111A gains of 5,00,000: 4,00,000 unused exemption -> 1,00,000 at 20% = 20,000.
    r = run(facts(stcg_111a=500_000), Regime.NEW)
    assert r.trace["tax.special_rate"] == Decimal(20_000)
    assert r.trace["tax.rebate_87a"] == 0
    assert r.total_tax_liability == Decimal(20_800)


def test_basic_exemption_shortfall_old_regime_with_rebate():
    # 2,50,000 unused -> 2,50,000 at 20% = 50,000; TI 5,00,000 so rebate 12,500; cess 1,500.
    r = run(facts(stcg_111a=500_000), Regime.OLD)
    assert r.trace["tax.special_rate"] == Decimal(50_000)
    assert r.trace["tax.rebate_87a"] == Decimal(12_500)
    assert r.total_tax_liability == Decimal(39_000)


def test_112a_exemption_and_rate():
    # Normal 15,00,000: slab 1,05,000. 112A 2,25,000 - 1,25,000 = 1,00,000 at 12.5% = 12,500.
    r = run(facts(1_575_000, ltcg_112a=225_000), Regime.NEW)
    assert r.trace["tax.slab"] == Decimal(105_000)
    assert r.trace["tax.special_rate"] == Decimal(12_500)
    assert r.total_tax_liability == Decimal(122_200)


def test_surcharge_capped_at_15_percent_on_special_income():
    # Normal 1.5 Cr: slab 40,80,000. 111A 1 Cr: 20,00,000. TI 2.5 Cr -> 25% on slab tax,
    # 15% on 111A tax: 10,20,000 + 3,00,000. Cess 4% of 74,00,000.
    r = run(facts(15_075_000, stcg_111a=10_000_000), Regime.NEW)
    assert r.trace["tax.slab"] == Decimal(4_080_000)
    assert r.trace["tax.surcharge"] == Decimal(1_320_000)
    assert r.total_tax_liability == Decimal(7_696_000)


def test_deductions_do_not_reduce_special_income():
    f = facts(stcg_111a=500_000)
    f.deductions.sec_80c = Decimal(150_000)
    r = run(f, Regime.OLD)
    assert r.trace["deductions.total"] == 0
