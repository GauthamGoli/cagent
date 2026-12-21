"""Typed inputs for an individual's income tax computation.

These are the "facts" layer: computation reads facts, never raw documents. A fact can come from
Form 16/130, a payslip, AIS, a bank statement or manual entry; the engine does not care which.
All amounts are whole rupees for the period.
"""

from datetime import date
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, Field, NonNegativeInt


class ResidentialStatus(StrEnum):
    RESIDENT = "resident"  # resident and ordinarily resident
    RNOR = "rnor"
    NON_RESIDENT = "non_resident"


class PropertyUse(StrEnum):
    SELF_OCCUPIED = "self_occupied"
    LET_OUT = "let_out"


Money = Decimal


class ExemptAllowance(BaseModel):
    nature: str = Field(description="Section code as in the ITR schema, e.g. 10(5) for LTA")
    amount: Money = Field(ge=0)


class Salary(BaseModel):
    gross_salary: Money = Field(Decimal(0), ge=0, description="Section 17(1)+17(2)+17(3) total")
    perquisites: Money = Field(Decimal(0), ge=0, description="Section 17(2), included in gross_salary")
    profits_in_lieu: Money = Field(Decimal(0), ge=0, description="Section 17(3), included in gross_salary")
    basic_plus_da: Money = Field(Decimal(0), ge=0, description="Basic pay plus DA forming part of retirement benefits")
    hra_received: Money = Field(Decimal(0), ge=0)
    rent_paid: Money = Field(Decimal(0), ge=0)
    rented_city: str | None = None
    exempt_allowances: list["ExemptAllowance"] = Field(
        default_factory=list, description="Other section 10 exemptions (old regime only), e.g. LTA"
    )
    professional_tax: Money = Field(Decimal(0), ge=0)
    employer_nps: Money = Field(Decimal(0), ge=0, description="Employer contribution u/s 80CCD(2)")


class HouseProperty(BaseModel):
    use: PropertyUse = PropertyUse.SELF_OCCUPIED
    address: str | None = None
    city: str | None = None
    state_code: str | None = None
    pin_code: int | None = None
    rent_received: Money = Field(Decimal(0), ge=0)
    municipal_taxes_paid: Money = Field(Decimal(0), ge=0)
    interest_on_loan: Money = Field(Decimal(0), ge=0)


class OtherSources(BaseModel):
    savings_interest: Money = Field(Decimal(0), ge=0)
    deposit_interest: Money = Field(Decimal(0), ge=0)
    dividends: Money = Field(Decimal(0), ge=0)
    dividends_by_quarter: list[Money] | None = Field(
        None, min_length=5, max_length=5,
        description="Dividends received: to 15 Jun, 16 Jun-15 Sep, 16 Sep-15 Dec, 16 Dec-15 Mar, 16-31 Mar",
    )
    family_pension: Money = Field(Decimal(0), ge=0)
    other: Money = Field(Decimal(0), ge=0)


class CapitalGains(BaseModel):
    """Net gains for the period by tax bucket. Losses and their set-off are not modelled yet."""

    stcg_111a: Money = Field(Decimal(0), ge=0, description="Listed equity/equity MF, STT paid, held <= 12 months")
    stcg_other: Money = Field(Decimal(0), ge=0, description="Other short-term gains, taxed at slab rates")
    ltcg_112a: Money = Field(Decimal(0), ge=0, description="Listed equity/equity MF, STT paid, held > 12 months")
    ltcg_112a_sale_value: Money = Field(Decimal(0), ge=0)
    ltcg_112a_cost: Money = Field(Decimal(0), ge=0)
    ltcg_112: Money = Field(Decimal(0), ge=0, description="Other long-term gains, without indexation")


class Deductions(BaseModel):
    """Amounts invested or paid; the engine applies caps and regime availability."""

    sec_80c: Money = Field(Decimal(0), ge=0, description="80C + 80CCC + 80CCD(1)")
    sec_80ccd_1b: Money = Field(Decimal(0), ge=0)
    health_premium_self_family: Money = Field(Decimal(0), ge=0)
    health_premium_parents: Money = Field(Decimal(0), ge=0)
    parents_senior: bool = False


class Challan(BaseModel):
    """A tax payment (advance or self-assessment tax)."""

    date: date
    amount: Money = Field(ge=0)
    bsr_code: str | None = None
    challan_serial: int | None = None


class Deductor(BaseModel):
    tan: str
    name: str


class SalaryTDS(BaseModel):
    employer: Deductor
    income_chargeable: Money = Field(ge=0)
    tds: Money = Field(ge=0)


class OtherTDS(BaseModel):
    deductor: Deductor
    section: str = Field(description="TDS section code as in the ITR schema, e.g. 194A")
    amount_paid: Money = Field(ge=0)
    tds: Money = Field(ge=0)
    deducted_year: int


class TaxPaid(BaseModel):
    salary_tds: list[SalaryTDS] = []
    other_tds: list[OtherTDS] = []
    tcs: Money = Field(Decimal(0), ge=0)
    advance_tax: list[Challan] = []
    self_assessment_tax: list[Challan] = []

    @property
    def tds_salary(self) -> Decimal:
        return sum((x.tds for x in self.salary_tds), Decimal(0))

    @property
    def tds_other(self) -> Decimal:
        return sum((x.tds for x in self.other_tds), Decimal(0))

    @property
    def advance_tax_total(self) -> Decimal:
        return sum((x.amount for x in self.advance_tax), Decimal(0))

    @property
    def self_assessment_total(self) -> Decimal:
        return sum((x.amount for x in self.self_assessment_tax), Decimal(0))


class IndividualFacts(BaseModel):
    pan: str | None = None
    date_of_birth: date
    residential_status: ResidentialStatus = ResidentialStatus.RESIDENT
    salary: Salary = Salary()
    house_properties: list[HouseProperty] = []
    other_sources: OtherSources = OtherSources()
    capital_gains: CapitalGains = CapitalGains()
    deductions: Deductions = Deductions()
    tax_paid: TaxPaid = TaxPaid()
    filing_date: date | None = Field(None, description="Date the return is (or will be) filed")
    agricultural_income: NonNegativeInt = 0
    is_company_director: bool = False
    holds_unlisted_equity: bool = False


class Address(BaseModel):
    flat_door: str
    premises: str | None = None
    road: str | None = None
    area: str
    city: str
    state_code: str = Field(description="Two-digit state code as in the ITR schema, e.g. 15 for Karnataka")
    pin_code: int
    mobile: int
    email: str


class BankAccount(BaseModel):
    ifsc: str
    bank_name: str
    account_no: str
    account_type: str = "SB"
    use_for_refund: bool = True


class TaxpayerProfile(BaseModel):
    """Identity details a return needs but the computation does not."""

    pan: str
    first_name: str | None = None
    middle_name: str | None = None
    last_name: str
    father_name: str
    aadhaar: str | None = None
    employer_category: str = Field("OTH", description="CGOV, SGOV, PSU, PE, PESG, PEPS, PEO, OTH or NA")
    address: Address
    bank_accounts: list[BankAccount]
    place: str = Field(description="Place of verification")
