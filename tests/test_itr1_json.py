from datetime import date

import pytest

from cagent.compute.packs.individual import Regime, compute_individual
from cagent.facts import (
    Address,
    BankAccount,
    Challan,
    Deductions,
    Deductor,
    HouseProperty,
    IndividualFacts,
    OtherSources,
    PropertyUse,
    Salary,
    SalaryTDS,
    TaxPaid,
    TaxpayerProfile,
)
from cagent.periods import Period
from cagent.returns.itr1 import build_itr1
from cagent.rules import default_registry

FY = Period.financial_year(2025)
PROFILE = TaxpayerProfile(
    pan="ABCPE1234F",
    first_name="Test",
    last_name="Person",
    father_name="Father Person",
    address=Address(
        flat_door="12", area="Indiranagar", city="Bengaluru", state_code="15", pin_code=560038,
        mobile=9876543210, email="test@example.com",
    ),
    bank_accounts=[BankAccount(ifsc="HDFC0000001", bank_name="HDFC Bank", account_no="50100012345678")],
    place="Bengaluru",
)


def salaried_facts(**kw):
    return IndividualFacts(
        date_of_birth=date(1990, 6, 15),
        salary=Salary(
            gross_salary=1_800_000, basic_plus_da=900_000, hra_received=360_000, rent_paid=420_000,
            rented_city="Bengaluru", professional_tax=2_400,
        ),
        other_sources=OtherSources(savings_interest=12_000, deposit_interest=30_000),
        deductions=Deductions(sec_80c=150_000, health_premium_self_family=20_000),
        tax_paid=TaxPaid(
            salary_tds=[SalaryTDS(employer=Deductor(tan="BLRA12345B", name="Acme Pvt Ltd"),
                                  income_chargeable=1_722_600, tds=150_000)],
        ),
        **kw,
    )


@pytest.mark.parametrize("regime", [Regime.NEW, Regime.OLD])
def test_itr1_payload_matches_official_schema(regime):
    f = salaried_facts()
    result = compute_individual(f, FY, default_registry())
    draft = build_itr1(f, PROFILE, result, regime=regime, created_on=date(2026, 12, 21))
    assert draft.schema_errors == []
    itr1 = draft.payload["ITR"]["ITR1"]
    assert itr1["FilingStatus"]["OptOutNewTaxRegime"] == ("Y" if regime is Regime.OLD else "N")
    total = itr1["ITR1_TaxComputation"]["TotTaxPlusIntrstPay"]
    paid = itr1["TaxPaid"]["TaxesPaid"]["TotalTaxesPaid"]
    net = itr1["TaxPaid"]["BalTaxPayable"] - itr1["Refund"]["RefundDue"]
    assert abs((total - paid) - net) < 10  # rounding u/s 288B


def test_old_regime_includes_hra_schedule():
    f = salaried_facts()
    draft = build_itr1(f, PROFILE, compute_individual(f, FY, default_registry()), regime=Regime.OLD)
    ea = draft.payload["ITR"]["ITR1"]["ScheduleEA10_13A"]
    # Least of 3,60,000 HRA; 4,20,000 - 90,000 = 3,30,000; 40% of 9,00,000 = 3,60,000
    assert ea["EligbleExmpAllwncUs13A"] == 330_000
    assert ea["Placeofwork"] == "2"


def test_belated_return_with_house_property_and_challan():
    f = salaried_facts(
        house_properties=[HouseProperty(use=PropertyUse.LET_OUT, rent_received=240_000, municipal_taxes_paid=10_000,
                                        interest_on_loan=50_000, address="Flat 4, MG Road", city="Bengaluru",
                                        state_code="15", pin_code=560001)],
        filing_date=date(2026, 12, 21),
    )
    f.tax_paid.self_assessment_tax = [Challan(date=date(2026, 12, 20), amount=60_000, bsr_code="0510308",
                                              challan_serial=12345)]
    result = compute_individual(f, FY, default_registry())
    draft = build_itr1(f, PROFILE, result, regime=Regime.NEW, created_on=date(2026, 12, 21))
    assert draft.schema_errors == []
    itr1 = draft.payload["ITR"]["ITR1"]
    assert itr1["FilingStatus"]["ReturnFileSec"] == 12
    assert itr1["ITR1_TaxComputation"]["IntrstPay"]["LateFilingFee234F"] == 5000
