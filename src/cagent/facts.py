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


class Salary(BaseModel):
    gross_salary: Money = Field(Decimal(0), ge=0, description="Section 17(1)+17(2)+17(3) total")
    basic_plus_da: Money = Field(Decimal(0), ge=0, description="Basic pay plus DA forming part of retirement benefits")
    hra_received: Money = Field(Decimal(0), ge=0)
    rent_paid: Money = Field(Decimal(0), ge=0)
    rented_city: str | None = None
    other_exempt_allowances: Money = Field(
        Decimal(0), ge=0, description="Other section 10 exemptions (old regime only), e.g. LTA"
    )
    professional_tax: Money = Field(Decimal(0), ge=0)
    employer_nps: Money = Field(Decimal(0), ge=0, description="Employer contribution u/s 80CCD(2)")


class HouseProperty(BaseModel):
    use: PropertyUse = PropertyUse.SELF_OCCUPIED
    rent_received: Money = Field(Decimal(0), ge=0)
    municipal_taxes_paid: Money = Field(Decimal(0), ge=0)
    interest_on_loan: Money = Field(Decimal(0), ge=0)


class OtherSources(BaseModel):
    savings_interest: Money = Field(Decimal(0), ge=0)
    deposit_interest: Money = Field(Decimal(0), ge=0)
    dividends: Money = Field(Decimal(0), ge=0)
    family_pension: Money = Field(Decimal(0), ge=0)
    other: Money = Field(Decimal(0), ge=0)


class Deductions(BaseModel):
    """Amounts invested or paid; the engine applies caps and regime availability."""

    sec_80c: Money = Field(Decimal(0), ge=0, description="80C + 80CCC + 80CCD(1)")
    sec_80ccd_1b: Money = Field(Decimal(0), ge=0)
    health_premium_self_family: Money = Field(Decimal(0), ge=0)
    health_premium_parents: Money = Field(Decimal(0), ge=0)
    parents_senior: bool = False


class TaxPaid(BaseModel):
    tds_salary: Money = Field(Decimal(0), ge=0)
    tds_other: Money = Field(Decimal(0), ge=0)
    tcs: Money = Field(Decimal(0), ge=0)
    advance_tax: Money = Field(Decimal(0), ge=0)
    self_assessment_tax: Money = Field(Decimal(0), ge=0)


class IndividualFacts(BaseModel):
    pan: str | None = None
    date_of_birth: date
    residential_status: ResidentialStatus = ResidentialStatus.RESIDENT
    salary: Salary = Salary()
    house_properties: list[HouseProperty] = []
    other_sources: OtherSources = OtherSources()
    deductions: Deductions = Deductions()
    tax_paid: TaxPaid = TaxPaid()
    agricultural_income: NonNegativeInt = 0
    is_company_director: bool = False
    holds_unlisted_equity: bool = False
