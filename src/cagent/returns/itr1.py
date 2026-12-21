"""Build an ITR-1 (Sahaj) JSON for AY 2026-27 from facts, a profile and a computation.

The builder copies numbers from the computation trace; it does no tax arithmetic of its own.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from cagent.compute.packs.individual import IndividualResult, Regime, RegimeResult
from cagent.facts import IndividualFacts, PropertyUse, TaxpayerProfile
from cagent.money import ZERO, D
from cagent.returns.schema import schema_errors

FORM = "ITR-1"
ASSESSMENT_YEAR = "2026"


@dataclass
class ReturnDraft:
    form: str
    assessment_year: str
    regime: Regime
    payload: dict
    schema_errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return not self.schema_errors


def _i(x: Decimal | int) -> int:
    return int(D(x))


def _personal_info(facts: IndividualFacts, p: TaxpayerProfile) -> dict:
    a = p.address
    name = {"SurNameOrOrgName": p.last_name}
    if p.first_name:
        name["FirstName"] = p.first_name
    if p.middle_name:
        name["MiddleName"] = p.middle_name
    address = {
        "ResidenceNo": a.flat_door,
        "LocalityOrArea": a.area,
        "CityOrTownOrDistrict": a.city,
        "StateCode": a.state_code,
        "CountryCode": "91",
        "PinCode": a.pin_code,
        "CountryCodeMobile": 91,
        "MobileNo": a.mobile,
        "EmailAddress": a.email,
    }
    if a.premises:
        address["ResidenceName"] = a.premises
    if a.road:
        address["RoadOrStreet"] = a.road
    info = {
        "AssesseeName": name,
        "PAN": p.pan,
        "Address": address,
        "SecondaryAdd": "N",
        "DOB": facts.date_of_birth.isoformat(),
        "EmployerCategory": p.employer_category,
    }
    if p.aadhaar:
        info["AadhaarCardNo"] = p.aadhaar
    return info


def _properties(facts: IndividualFacts, r: RegimeResult, warnings: list[str]) -> list[dict]:
    steps = {s.key: s for s in r.trace.steps}
    out = []
    for i, hp in enumerate(facts.house_properties):
        step = steps[f"hp[{i}].income"]
        if not (hp.address and hp.city and hp.state_code):
            warnings.append(f"House property {i + 1} needs an address, city and state code")
        addr = {
            "AddrDetail": hp.address or "-",
            "CityOrTownOrDistrict": hp.city or "-",
            "StateCode": hp.state_code or "99",
            "CountryCode": "91",
        }
        if hp.pin_code:
            addr["PinCode"] = hp.pin_code
        if hp.use is PropertyUse.LET_OUT:
            nav = step.inputs["nav"]
            sd = step.inputs["std_deduction"]
            interest = step.inputs["interest"]
            rent = {
                "AnnualLetableValue": _i(hp.rent_received),
                "LocalTaxes": _i(hp.municipal_taxes_paid),
                "TotalUnrealizedAndTax": _i(hp.municipal_taxes_paid),
                "BalanceALV": _i(nav),
                "AnnualOfPropOwned": _i(nav),
                "ThirtyPercentOfBalance": _i(sd),
                "IntOnBorwCap": _i(interest),
                "TotalDeduct": _i(sd + interest),
                "IncomeOfHP": _i(step.value),
            }
        else:
            interest = -step.value
            rent = {
                "AnnualLetableValue": 0,
                "TotalUnrealizedAndTax": 0,
                "BalanceALV": 0,
                "AnnualOfPropOwned": 0,
                "ThirtyPercentOfBalance": 0,
                "IntOnBorwCap": _i(interest),
                "TotalDeduct": _i(interest),
                "IncomeOfHP": _i(step.value),
            }
        out.append(
            {
                "HPSNo": i + 1,
                "AddressDetailWithZipCode": addr,
                "PropertyOwner": "SE",
                "PropCoOwnedFlg": "NO",
                "ifLetOut": "L" if hp.use is PropertyUse.LET_OUT else "S",
                "Rentdetails": rent,
            }
        )
    return out


def _other_sources(facts: IndividualFacts, warnings: list[str]) -> list[dict]:
    o = facts.other_sources
    rows = []
    for code, amount in (("SAV", o.savings_interest), ("IFD", o.deposit_interest), ("FAP", o.family_pension), ("OTH", o.other)):
        if amount:
            row = {"OthSrcNatureDesc": code, "OthSrcOthAmount": _i(amount)}
            if code == "OTH":
                row["OthSrcOthNatOfInc"] = "Other income"
            rows.append(row)
    if o.dividends:
        q = o.dividends_by_quarter
        if q is None:
            warnings.append("Dividend dates not given; all dividends reported in the last period (16-31 Mar)")
            q = [ZERO, ZERO, ZERO, ZERO, D(o.dividends)]
        keys = ["Upto15Of6", "Upto15Of9", "Up16Of9To15Of12", "Up16Of12To15Of3", "Up16Of3To31Of3"]
        rows.append(
            {
                "OthSrcNatureDesc": "DIV",
                "OthSrcOthAmount": _i(o.dividends),
                "DividendInc": {"DateRange": {k: _i(v) for k, v in zip(keys, q, strict=True)}},
            }
        )
    return rows


CHAP_VIA_KEYS = [
    "Section80C", "Section80CCC", "Section80CCDEmployeeOrSE", "Section80CCD1B", "Section80CCDEmployer",
    "Section80D", "Section80DD", "Section80DDB", "Section80E", "Section80EE", "Section80EEA", "Section80EEB",
    "Section80G", "Section80GG", "Section80GGA", "Section80GGC", "Section80U", "Section80TTA", "Section80TTB",
    "AnyOthSec80CCH",
]


def _chapter_via(facts: IndividualFacts, r: RegimeResult) -> tuple[dict, dict]:
    v = r.trace.values
    old = r.regime is Regime.OLD
    d = facts.deductions
    o = facts.other_sources
    claimed = dict.fromkeys(CHAP_VIA_KEYS, 0)
    allowed = dict.fromkeys(CHAP_VIA_KEYS, 0)
    claimed["Section80CCDEmployer"] = _i(facts.salary.employer_nps)
    allowed["Section80CCDEmployer"] = _i(v["ded.80ccd_2"])
    if old:
        claimed["Section80C"] = _i(d.sec_80c)
        claimed["Section80CCD1B"] = _i(d.sec_80ccd_1b)
        claimed["Section80D"] = _i(d.health_premium_self_family + d.health_premium_parents)
        allowed["Section80C"] = _i(v["ded.80c"])
        allowed["Section80CCD1B"] = _i(v["ded.80ccd_1b"])
        allowed["Section80D"] = _i(v["ded.80d"])
        if "ded.80ttb" in v:
            claimed["Section80TTB"] = _i(o.savings_interest + o.deposit_interest)
            allowed["Section80TTB"] = _i(v["ded.80ttb"])
        else:
            claimed["Section80TTA"] = _i(o.savings_interest)
            allowed["Section80TTA"] = _i(v["ded.80tta"])
    # Deductions are capped at income in the computation; mirror that in the total.
    claimed["TotalChapVIADeductions"] = sum(claimed.values())
    allowed["TotalChapVIADeductions"] = _i(v["deductions.total"])
    return claimed, allowed


def build_itr1(
    facts: IndividualFacts,
    profile: TaxpayerProfile,
    result: IndividualResult,
    regime: Regime | None = None,
    software_id: str = "SW00000000",
    created_on: date | None = None,
) -> ReturnDraft:
    regime = regime or result.recommended
    r = result.old if regime is Regime.OLD else result.new
    v = r.trace.values
    warnings: list[str] = [f"Not eligible for ITR-1: {x}" for x in result.itr1_issues]
    s = facts.salary
    paid = facts.tax_paid

    if software_id == "SW00000000":
        warnings.append("Placeholder software ID: the portal may reject the upload until a registered ID is used")

    exempt_rows = []
    if v["salary.hra_exempt"]:
        exempt_rows.append({"SalNatureDesc": "10(13A)", "SalOthAmount": _i(v["salary.hra_exempt"])})
    if regime is Regime.OLD:
        exempt_rows += [{"SalNatureDesc": a.nature, "SalOthAmount": _i(a.amount)} for a in s.exempt_allowances]
    exempt_total = _i(v["salary.hra_exempt"] + v["salary.other_exempt"])

    income = {
        "GrossSalary": _i(s.gross_salary),
        "Salary": _i(s.gross_salary - s.perquisites - s.profits_in_lieu),
        "PerquisitesValue": _i(s.perquisites),
        "ProfitsInSalary": _i(s.profits_in_lieu),
        "AllwncExemptUs10": {"AllwncExemptUs10Dtls": exempt_rows, "TotalAllwncExemptUs10": exempt_total}
        if exempt_rows
        else {"TotalAllwncExemptUs10": 0},
        "NetSalary": _i(v["salary.net"]),
        "DeductionUs16": _i(v["salary.standard_deduction"] + v["salary.professional_tax"]),
        "DeductionUs16ia": _i(v["salary.standard_deduction"]),
        "EntertainmentAlw16ii": 0,
        "ProfessionalTaxUs16iii": _i(v["salary.professional_tax"]),
        "IncomeFromSal": _i(v["income.salary"]),
        "TotalIncomeChargeableUnHP": _i(v["income.house_property"]),
        "IncomeOthSrc": _i(v["income.other_sources"]),
        "DeductionUs57iia": _i(v["os.family_pension_deduction"]),
        "GrossTotIncome": _i(v["gross_total_income"] - v["income.cg.ltcg_112a"]),
        "GrossTotIncomeIncLTCG112A": _i(v["gross_total_income"]),
        "TotalIncome": _i(v["total_income"]),
    }
    props = _properties(facts, r, warnings)
    if props:
        income["PropertyDetails"] = props
    os_rows = _other_sources(facts, warnings)
    if os_rows:
        income["OthersInc"] = {"OthersIncDtlsOthSrc": os_rows}
    claimed, allowed = _chapter_via(facts, r)
    income["UsrDeductUndChapVIA"] = claimed
    income["DeductUndChapVIA"] = allowed
    if facts.agricultural_income:
        income["ExemptIncAgriOthUs10"] = {
            "ExemptIncAgriOthUs10Dtls": [{"Category": "AGRI", "OthAmount": facts.agricultural_income}],
            "ExemptIncAgriOthUs10Total": facts.agricultural_income,
        }

    interest = {
        "IntrstPayUs234A": _i(v["interest.234a"]),
        "IntrstPayUs234B": _i(v["interest.234b"]),
        "IntrstPayUs234C": _i(v["interest.234c"]),
        "LateFilingFee234F": _i(v["fee.234f"]),
    }
    after_rebate = v["tax.on_total_income"] - v["tax.rebate_87a"]
    gross_liability = _i(after_rebate + v["tax.surcharge"] + v["tax.cess"])
    total_interest = sum(interest.values())
    tax_comp = {
        "TotalTaxPayable": _i(v["tax.on_total_income"]),
        "Rebate87A": _i(v["tax.rebate_87a"]),
        "TaxPayableOnRebate": _i(after_rebate),
        "EducationCess": _i(v["tax.cess"]),
        "GrossTaxLiability": gross_liability,
        "Section89": 0,
        "NetTaxLiability": gross_liability,
        "TotalIntrstPay": total_interest,
        "IntrstPay": interest,
        "TotTaxPlusIntrstPay": gross_liability + total_interest,
    }

    tds_total = _i(paid.tds_salary + paid.tds_other)
    taxes_paid = {
        "AdvanceTax": _i(paid.advance_tax_total),
        "TDS": tds_total,
        "TCS": _i(paid.tcs),
        "SelfAssessmentTax": _i(paid.self_assessment_total),
    }
    taxes_paid["TotalTaxesPaid"] = sum(taxes_paid.values())
    net = v["net_payable"]

    due = date(2026, 7, 31)
    filed = facts.filing_date or due
    itr1 = {
        "CreationInfo": {
            "SWVersionNo": "1.0",
            "SWCreatedBy": software_id,
            "JSONCreatedBy": software_id,
            "JSONCreationDate": (created_on or date.today()).isoformat(),
            "IntermediaryCity": "Delhi",
            "Digest": "-",
        },
        "Form_ITR1": {
            "FormName": FORM,
            "Description": "For Indls having Income from Salary, Pension, family pension and Interest",
            "AssessmentYear": ASSESSMENT_YEAR,
            "SchemaVer": "Ver1.0",
            "FormVer": "Ver1.0",
        },
        "PersonalInfo": _personal_info(facts, profile),
        "FilingStatus": {
            "ReturnFileSec": 11 if filed <= due else 12,
            "OptOutNewTaxRegime": "Y" if regime is Regime.OLD else "N",
            "SeventhProvisio139": "N",
            "AsseseeRepFlg": "N",
            "ItrFilingDueDate": due.isoformat(),
        },
        "ITR1_IncomeDeductions": income,
        "ITR1_TaxComputation": tax_comp,
        "TaxPaid": {"TaxesPaid": taxes_paid, "BalTaxPayable": _i(max(net, ZERO))},
        "Refund": {
            "RefundDue": _i(max(-net, ZERO)),
            "BankAccountDtls": {
                "AddtnlBankDetails": [
                    {
                        "IFSCCode": b.ifsc,
                        "BankName": b.bank_name,
                        "BankAccountNo": b.account_no,
                        "AccountType": b.account_type,
                        "UseForRefund": "true" if b.use_for_refund else "false",
                    }
                    for b in profile.bank_accounts
                ]
            },
        },
        "Verification": {
            "Declaration": {
                "AssesseeVerName": " ".join(x for x in (profile.first_name, profile.middle_name, profile.last_name) if x),
                "FatherName": profile.father_name,
                "AssesseeVerPAN": profile.pan,
            },
            "Capacity": "S",
            "Place": profile.place,
        },
    }

    if paid.salary_tds:
        itr1["TDSonSalaries"] = {
            "TDSonSalary": [
                {
                    "EmployerOrDeductorOrCollectDetl": {
                        "TAN": x.employer.tan,
                        "EmployerOrDeductorOrCollecterName": x.employer.name,
                    },
                    "IncChrgSal": _i(x.income_chargeable),
                    "TotalTDSSal": _i(x.tds),
                }
                for x in paid.salary_tds
            ],
            "TotalTDSonSalaries": _i(paid.tds_salary),
        }
    if paid.other_tds:
        itr1["TDSonOthThanSals"] = {
            "TDSonOthThanSal": [
                {
                    "EmployerOrDeductorOrCollectDetl": {
                        "TAN": x.deductor.tan,
                        "EmployerOrDeductorOrCollecterName": x.deductor.name,
                    },
                    "TDSSection": x.section,
                    "AmtForTaxDeduct": _i(x.amount_paid),
                    "DeductedYr": str(x.deducted_year),
                    "TotTDSOnAmtPaid": _i(x.tds),
                    "ClaimOutOfTotTDSOnAmtPaid": _i(x.tds),
                }
                for x in paid.other_tds
            ],
            "TotalTDSonOthThanSals": _i(paid.tds_other),
        }
    challans = paid.advance_tax + paid.self_assessment_tax
    if challans:
        if any(c.bsr_code is None or c.challan_serial is None for c in challans):
            warnings.append("Every challan needs a BSR code and serial number")
        itr1["TaxPayments"] = {
            "TaxPayment": [
                {
                    "BSRCode": c.bsr_code or "0000000",
                    "DateDep": c.date.isoformat(),
                    "SrlNoOfChaln": c.challan_serial or 0,
                    "Amt": _i(c.amount),
                }
                for c in challans
            ],
            "TotalTaxPayments": _i(paid.advance_tax_total + paid.self_assessment_total),
        }
    if v["salary.hra_exempt"]:
        hra = next(st for st in r.trace.steps if st.key == "salary.hra_exempt").inputs
        itr1["ScheduleEA10_13A"] = {
            "Placeofwork": "1" if hra["metro"] else "2",
            "ActlHRARecv": _i(hra["hra_received"]),
            "ActlRentPaid": _i(hra["rent_paid"]),
            "DtlsSalUsSec171": _i(s.gross_salary - s.perquisites - s.profits_in_lieu),
            "BasicSalary": _i(hra["basic_plus_da"]),
            "ActlRentPaid10Per": _i(hra["rent_minus_10pct_salary"]),
            "Sal40Or50Per": _i(hra["pct_of_salary"]),
            "EligbleExmpAllwncUs13A": _i(v["salary.hra_exempt"]),
        }
    cg = facts.capital_gains
    if cg.ltcg_112a:
        itr1["LTCG112A"] = {
            "TotSaleCnsdrn": _i(cg.ltcg_112a_sale_value),
            "TotCstAcqisn": _i(cg.ltcg_112a_cost),
            "LongCap112A": _i(cg.ltcg_112a),
        }
    if facts.deductions.sec_80c and regime is Regime.OLD:
        warnings.append("Schedule 80C details (policy or account numbers) are not filled in yet")
    if (facts.deductions.health_premium_self_family or facts.deductions.health_premium_parents) and regime is Regime.OLD:
        warnings.append("Schedule 80D insurer and policy details are not filled in yet")

    payload = {"ITR": {"ITR1": itr1}}
    return ReturnDraft(FORM, ASSESSMENT_YEAR, regime, payload, schema_errors(payload, FORM, ASSESSMENT_YEAR), warnings)
