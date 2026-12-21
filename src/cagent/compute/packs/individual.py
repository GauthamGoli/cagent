"""Income tax computation for resident individuals (ITR-1 / ITR-2 scope, no capital gains yet).

Pure functions: same facts + same rule versions => same output. No model calls, no floats.
Each figure is written to the trace with the rule versions it used.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from enum import StrEnum

from cagent.compute.slabs import slab_tax, surcharge_with_marginal_relief
from cagent.compute.trace import Trace
from cagent.facts import IndividualFacts, PropertyUse, ResidentialStatus
from cagent.money import ZERO, D, clamp, round_to_nearest, rupees
from cagent.periods import Period
from cagent.rules import RuleRegistry


class Regime(StrEnum):
    OLD = "old"
    NEW = "new"


@dataclass
class RegimeResult:
    regime: Regime
    trace: Trace

    @property
    def total_income(self) -> Decimal:
        return self.trace["total_income"]

    @property
    def total_tax_liability(self) -> Decimal:
        return self.trace["total_tax_liability"]

    @property
    def net_payable(self) -> Decimal:
        """Positive = tax payable, negative = refund."""
        return self.trace["net_payable"]


@dataclass
class IndividualResult:
    period: Period
    old: RegimeResult
    new: RegimeResult
    recommended: Regime
    itr1_issues: list[str] = field(default_factory=list)

    @property
    def itr1_eligible(self) -> bool:
        return not self.itr1_issues


def age_at_period_end(dob: date, period: Period) -> int:
    # A person is treated as attaining an age on the day before the birthday anniversary, so
    # compare against the day after period end.
    ref = period.end + timedelta(days=1)
    return ref.year - dob.year - ((ref.month, ref.day) < (dob.month, dob.day))


def compute_regime(
    facts: IndividualFacts, period: Period, regime: Regime, rules: RuleRegistry
) -> RegimeResult:
    t = Trace()
    r = lambda rule_id: rules.get(rule_id, period)
    old = regime is Regime.OLD
    age = age_at_period_end(facts.date_of_birth, period)
    senior = age >= 60

    # Salary -------------------------------------------------------------------------------
    s = facts.salary
    gross = t.record("salary.gross", D(s.gross_salary), "Gross salary u/s 17")

    hra_rule = r("salary.hra_exemption")
    hra_exempt = ZERO
    if old and s.hra_received > 0 and s.rent_paid > 0:
        p = hra_rule.params
        metro = (s.rented_city or "").strip().title() in p["metro_cities"]
        pct = D(p["metro_pct"] if metro else p["non_metro_pct"])
        rent_excess = clamp(D(s.rent_paid) - D(s.basic_plus_da) * D(p["rent_excess_pct"]) / 100)
        hra_exempt = rupees(min(D(s.hra_received), rent_excess, D(s.basic_plus_da) * pct / 100))
    t.record(
        "salary.hra_exempt",
        hra_exempt,
        "Least of HRA received, rent minus 10% of salary, and 50%/40% of salary"
        if old
        else "Not available in the new regime",
        [hra_rule],
        {"hra_received": D(s.hra_received), "rent_paid": D(s.rent_paid), "basic_plus_da": D(s.basic_plus_da)},
    )
    other_exempt = D(s.other_exempt_allowances) if old else ZERO
    t.record("salary.other_exempt", other_exempt, "Other section 10 exemptions (old regime only)")
    net_salary = t.record(
        "salary.net", clamp(gross - hra_exempt - other_exempt), "Gross salary less exemptions"
    )

    sd_rule = r("salary.standard_deduction")
    sd_cap = D(sd_rule.params["old" if old else "new"])
    std_ded = t.record(
        "salary.standard_deduction",
        min(sd_cap, net_salary) if gross > 0 else ZERO,
        f"Standard deduction, capped at {sd_cap}",
        [sd_rule],
    )
    pt_rule = r("salary.professional_tax")
    pt = ZERO
    if old or pt_rule.params["allowed_in_new"]:
        pt = min(D(s.professional_tax), D(pt_rule.params["cap"]))
    t.record("salary.professional_tax", pt, "Tax on employment u/s 16(iii)", [pt_rule])
    salary_income = t.record(
        "income.salary", clamp(net_salary - std_ded - pt), "Income chargeable under Salaries"
    )

    # House property -----------------------------------------------------------------------
    hp_sd_rule = r("hp.standard_deduction")
    hp_int_rule = r("hp.interest_self_occupied")
    hp_total = ZERO
    for i, hp in enumerate(facts.house_properties):
        if hp.use is PropertyUse.LET_OUT:
            nav = clamp(D(hp.rent_received) - D(hp.municipal_taxes_paid))
            sd = rupees(nav * D(hp_sd_rule.params["pct"]) / 100)
            interest = D(hp.interest_on_loan)
            income = nav - sd - interest
            t.record(
                f"hp[{i}].income", income, "Let-out: NAV less 30% less interest",
                [hp_sd_rule], {"nav": nav, "std_deduction": sd, "interest": interest},
            )
        else:
            cap = D(hp_int_rule.params["cap_old" if old else "cap_new"])
            interest = min(D(hp.interest_on_loan), cap)
            income = -interest
            t.record(
                f"hp[{i}].income", income, f"Self-occupied: nil annual value less interest (cap {cap})",
                [hp_int_rule], {"interest": D(hp.interest_on_loan)},
            )
        hp_total += income
    setoff_rule = r("hp.loss_setoff")
    if hp_total < 0:
        cap = D(setoff_rule.params["cap_old" if old else "cap_new"])
        hp_allowed = -min(-hp_total, cap)
        explanation = f"House property loss set off against other heads, capped at {cap}"
    else:
        hp_allowed = hp_total
        explanation = "Income from house property"
    hp_income = t.record("income.house_property", hp_allowed, explanation, [setoff_rule])

    # Other sources ------------------------------------------------------------------------
    o = facts.other_sources
    fp_rule = r("os.family_pension")
    fp = D(o.family_pension)
    fp_ded = min(
        rupees(fp / D(fp_rule.params["fraction_denominator"])),
        D(fp_rule.params["cap_old" if old else "cap_new"]),
    )
    t.record("os.family_pension_deduction", fp_ded, "Deduction u/s 57(iia)", [fp_rule])
    os_income = t.record(
        "income.other_sources",
        D(o.savings_interest) + D(o.deposit_interest) + D(o.dividends) + fp - fp_ded + D(o.other),
        "Interest, dividends, family pension (net) and other income",
    )

    gti = t.record(
        "gross_total_income",
        clamp(salary_income + hp_income + os_income),
        "Salary + house property + other sources",
    )

    # Chapter VI-A deductions ---------------------------------------------------------------
    d = facts.deductions
    ded_80ccd2_rule = r("ded.80ccd_2")
    pct = D(ded_80ccd2_rule.params["pct_old" if old else "pct_new"])
    ded_80ccd2 = min(D(s.employer_nps), rupees(D(s.basic_plus_da) * pct / 100))
    t.record("ded.80ccd_2", ded_80ccd2, f"Employer NPS, capped at {pct}% of salary", [ded_80ccd2_rule])

    chapter_via = ded_80ccd2
    if old:
        c_rule = r("ded.80c")
        ded_80c = t.record("ded.80c", min(D(d.sec_80c), D(c_rule.params["cap"])), "80C/80CCC/80CCD(1)", [c_rule])
        b_rule = r("ded.80ccd_1b")
        ded_1b = t.record("ded.80ccd_1b", min(D(d.sec_80ccd_1b), D(b_rule.params["cap"])), "Additional NPS", [b_rule])
        d_rule = r("ded.80d")
        dp = d_rule.params
        self_cap = D(dp["cap_self_senior"] if senior else dp["cap_self"])
        parent_cap = D(dp["cap_parents_senior"] if d.parents_senior else dp["cap_parents"])
        ded_80d = t.record(
            "ded.80d",
            min(D(d.health_premium_self_family), self_cap) + min(D(d.health_premium_parents), parent_cap),
            "Health insurance, self/family and parents",
            [d_rule],
        )
        if senior:
            tb_rule = r("ded.80ttb")
            ded_int = min(D(o.savings_interest) + D(o.deposit_interest), D(tb_rule.params["cap"]))
            t.record("ded.80ttb", ded_int, "Deposit interest, senior citizen", [tb_rule])
        else:
            ta_rule = r("ded.80tta")
            ded_int = min(D(o.savings_interest), D(ta_rule.params["cap"]))
            t.record("ded.80tta", ded_int, "Savings interest", [ta_rule])
        chapter_via += ded_80c + ded_1b + ded_80d + ded_int
    total_ded = t.record(
        "deductions.total", min(chapter_via, gti), "Chapter VI-A deductions, capped at gross total income"
    )

    ti_rule = r("rounding.total_income")
    total_income = t.record(
        "total_income",
        round_to_nearest(gti - total_ded, ti_rule.params["multiple"]),
        "Gross total income less deductions, rounded",
        [ti_rule],
    )

    # Tax ------------------------------------------------------------------------------------
    if old:
        slab_rule = r("slabs.old_regime")
        band_key = "age_80_plus" if age >= 80 else "age_60_to_79" if senior else "below_60"
        bands = slab_rule.params[band_key]
    else:
        slab_rule = r("slabs.new_regime")
        bands = slab_rule.params["bands"]
    tax_on_income = t.record(
        "tax.on_total_income", rupees(slab_tax(total_income, bands)), "Tax at slab rates", [slab_rule]
    )

    rebate_rule = r("rebate.87a")
    rp = rebate_rule.params["old" if old else "new"]
    rebate = ZERO
    if facts.residential_status is not ResidentialStatus.NON_RESIDENT:
        limit = D(rp["income_limit"])
        if total_income <= limit:
            rebate = min(tax_on_income, D(rp["max_rebate"]))
        elif rp["marginal_relief"]:
            excess = total_income - limit
            rebate = clamp(tax_on_income - excess)
    t.record("tax.rebate_87a", rebate, "Rebate u/s 87A", [rebate_rule])
    tax_after_rebate = tax_on_income - rebate

    sur_rule = r("surcharge.individual")
    surcharge, relief = surcharge_with_marginal_relief(
        total_income,
        tax_after_rebate,
        sur_rule.params["old" if old else "new"],
        lambda x: rupees(slab_tax(x, bands)),
    )
    surcharge = rupees(surcharge)
    t.record("tax.surcharge_marginal_relief", rupees(relief), "Marginal relief on surcharge", [sur_rule])
    t.record("tax.surcharge", surcharge, "Surcharge after marginal relief", [sur_rule])

    cess_rule = r("cess.health_education")
    cess = t.record(
        "tax.cess",
        rupees((tax_after_rebate + surcharge) * D(cess_rule.params["rate"]) / 100),
        "Health and Education Cess",
        [cess_rule],
    )
    liability = t.record(
        "total_tax_liability", tax_after_rebate + surcharge + cess, "Tax + surcharge + cess"
    )

    paid = facts.tax_paid
    credits = t.record(
        "tax.credits",
        D(paid.tds_salary) + D(paid.tds_other) + D(paid.tcs) + D(paid.advance_tax) + D(paid.self_assessment_tax),
        "TDS, TCS, advance tax and self-assessment tax",
    )
    tax_round_rule = r("rounding.tax")
    net = liability - credits
    sign = 1 if net >= 0 else -1
    t.record(
        "net_payable",
        sign * round_to_nearest(abs(net), tax_round_rule.params["multiple"]),
        "Payable (+) or refund (-), rounded",
        [tax_round_rule],
    )
    return RegimeResult(regime, t)


def itr1_issues(facts: IndividualFacts, result: RegimeResult, period: Period, rules: RuleRegistry) -> list[str]:
    p = rules.get("itr1.eligibility", period).params
    issues = []
    if facts.residential_status is not ResidentialStatus.RESIDENT:
        issues.append("ITR-1 is only for residents (ordinarily resident)")
    if result.total_income > D(p["max_total_income"]):
        issues.append(f"Total income exceeds {p['max_total_income']}")
    if len(facts.house_properties) > p["max_house_properties"]:
        issues.append("More than one house property")
    if facts.agricultural_income > p["max_agricultural_income"]:
        issues.append(f"Agricultural income exceeds {p['max_agricultural_income']}")
    if facts.is_company_director:
        issues.append("Company directors cannot use ITR-1")
    if facts.holds_unlisted_equity:
        issues.append("Holders of unlisted equity shares cannot use ITR-1")
    return issues


def compute_individual(facts: IndividualFacts, period: Period, rules: RuleRegistry) -> IndividualResult:
    old = compute_regime(facts, period, Regime.OLD, rules)
    new = compute_regime(facts, period, Regime.NEW, rules)
    # Ties go to the new regime, which is the default under section 115BAC(1A).
    recommended = Regime.OLD if old.total_tax_liability < new.total_tax_liability else Regime.NEW
    chosen = old if recommended is Regime.OLD else new
    return IndividualResult(period, old, new, recommended, itr1_issues(facts, chosen, period, rules))
