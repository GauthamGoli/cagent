"""Income tax computation for resident individuals (ITR-1 / ITR-2 scope, no capital gains yet).

Pure functions: same facts + same rule versions => same output. No model calls, no floats.
Each figure is written to the trace with the rule versions it used.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from enum import StrEnum

from cagent.compute.interest import fee_234f, interest_234a, interest_234b, interest_234c
from cagent.compute.slabs import basic_exemption, slab_tax, surcharge, surcharge_bracket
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
    hra_exempt = rent_excess = pct_of_salary = ZERO
    p = hra_rule.params
    metro = (s.rented_city or "").strip().title() in p["metro_cities"]
    if old and s.hra_received > 0 and s.rent_paid > 0:
        pct = D(p["metro_pct"] if metro else p["non_metro_pct"])
        rent_excess = rupees(clamp(D(s.rent_paid) - D(s.basic_plus_da) * D(p["rent_excess_pct"]) / 100))
        pct_of_salary = rupees(D(s.basic_plus_da) * pct / 100)
        hra_exempt = min(D(s.hra_received), rent_excess, pct_of_salary)
    t.record(
        "salary.hra_exempt",
        hra_exempt,
        "Least of HRA received, rent minus 10% of salary, and 50%/40% of salary"
        if old
        else "Not available in the new regime",
        [hra_rule],
        {
            "hra_received": D(s.hra_received),
            "rent_paid": D(s.rent_paid),
            "basic_plus_da": D(s.basic_plus_da),
            "rent_minus_10pct_salary": rent_excess,
            "pct_of_salary": pct_of_salary,
            "metro": D(1 if metro else 0),
        },
    )
    other_exempt = sum((D(a.amount) for a in s.exempt_allowances), ZERO) if old else ZERO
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

    # Capital gains -------------------------------------------------------------------------
    cg = facts.capital_gains
    stcg_other = t.record("income.cg.stcg_other", D(cg.stcg_other), "Short-term gains at slab rates")
    stcg_111a = t.record("income.cg.stcg_111a", D(cg.stcg_111a), "Short-term gains u/s 111A")
    ltcg_112a = t.record("income.cg.ltcg_112a", D(cg.ltcg_112a), "Long-term gains u/s 112A")
    ltcg_112 = t.record("income.cg.ltcg_112", D(cg.ltcg_112), "Long-term gains u/s 112")
    special_income = stcg_111a + ltcg_112a + ltcg_112

    gti = t.record(
        "gross_total_income",
        clamp(salary_income + hp_income + os_income + stcg_other) + special_income,
        "Salary + house property + other sources + capital gains",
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
        "deductions.total",
        min(chapter_via, clamp(gti - special_income)),
        "Chapter VI-A deductions, capped at income other than special-rate gains",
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
    sp_rule = r("cg.special_rate_reliefs")
    sp = sp_rule.params
    resident = facts.residential_status is not ResidentialStatus.NON_RESIDENT

    def tax_parts(normal_income: Decimal) -> dict[str, Decimal]:
        """Slab tax on normal income plus special-rate tax per bucket, after any basic
        exemption shortfall (residents) is used against the highest-rate gains first."""
        shortfall = ZERO
        if resident and sp["basic_exemption_shortfall_for_residents"]:
            shortfall = clamp(basic_exemption(bands) - normal_income)
        parts = {"slab": rupees(slab_tax(normal_income, bands))}
        r111a, r112a, r112 = r("cg.stcg_111a"), r("cg.ltcg_112a"), r("cg.ltcg_112")
        buckets = [
            ("stcg_111a", stcg_111a, D(r111a.params["rate"])),
            ("ltcg_112a", clamp(ltcg_112a - D(r112a.params["exemption"])), D(r112a.params["rate"])),
            ("ltcg_112", ltcg_112, D(r112.params["rate"])),
        ]
        for name, amount, rate in sorted(buckets, key=lambda b: -b[2]):
            used = min(shortfall, amount)
            shortfall -= used
            parts[name] = rupees((amount - used) * rate / 100)
        return parts

    normal_income = t.record(
        "income.normal_rate", clamp(total_income - special_income), "Total income taxed at slab rates"
    )
    parts = tax_parts(normal_income)
    t.record("tax.slab", parts["slab"], "Tax at slab rates on normal income", [slab_rule])
    cg_rules = [r("cg.stcg_111a"), r("cg.ltcg_112a"), r("cg.ltcg_112"), sp_rule]
    special_tax = t.record(
        "tax.special_rate",
        parts["stcg_111a"] + parts["ltcg_112a"] + parts["ltcg_112"],
        "Tax on 111A, 112A (above the exemption) and 112 gains, after unused basic exemption",
        cg_rules,
        {k: v for k, v in parts.items() if k != "slab"},
    )
    tax_on_income = t.record(
        "tax.on_total_income", parts["slab"] + special_tax, "Slab tax plus special-rate tax", [slab_rule]
    )

    rebate_rule = r("rebate.87a")
    rp = rebate_rule.params["old" if old else "new"]
    excluded = sp["rebate_excludes_old" if old else "rebate_excludes_new"]
    eligible_tax = tax_on_income - sum((parts[k] for k in excluded), ZERO)
    rebate = ZERO
    if resident:
        limit = D(rp["income_limit"])
        if total_income <= limit:
            rebate = min(eligible_tax, D(rp["max_rebate"]))
        elif rp["marginal_relief"]:
            rebate = min(eligible_tax, clamp(tax_on_income - (total_income - limit)))
    t.record("tax.rebate_87a", rebate, "Rebate u/s 87A (not on excluded special-rate tax)", [rebate_rule, sp_rule])
    tax_after_rebate = tax_on_income - rebate
    rebate_on_normal = min(rebate, parts["slab"])
    normal_after = parts["slab"] - rebate_on_normal
    special_after = special_tax - (rebate - rebate_on_normal)

    sur_rule = r("surcharge.individual")
    brackets = sur_rule.params["old" if old else "new"]
    cap = D(sp["surcharge_cap_on_special"])
    rate, threshold = surcharge_bracket(total_income, brackets)
    raw_surcharge = surcharge(normal_after, special_after, rate, cap)
    relief = ZERO
    if threshold is not None and threshold - special_income >= 0:
        # Marginal relief: tax + surcharge may not exceed that at the threshold plus the excess.
        at = tax_parts(threshold - special_income)
        at_normal, at_special = at["slab"], at["stcg_111a"] + at["ltcg_112a"] + at["ltcg_112"]
        lower_rate, _ = surcharge_bracket(threshold, brackets)
        cap_total = at_normal + at_special + surcharge(at_normal, at_special, lower_rate, cap)
        relief = clamp(tax_after_rebate + raw_surcharge - (cap_total + total_income - threshold))
    surcharge_amt = rupees(clamp(raw_surcharge - relief))
    t.record("tax.surcharge_marginal_relief", rupees(relief), "Marginal relief on surcharge", [sur_rule])
    t.record("tax.surcharge", surcharge_amt, f"Surcharge at {rate}% after marginal relief", [sur_rule, sp_rule])
    surcharge_total = surcharge_amt

    cess_rule = r("cess.health_education")
    cess = t.record(
        "tax.cess",
        rupees((tax_after_rebate + surcharge_total) * D(cess_rule.params["rate"]) / 100),
        "Health and Education Cess",
        [cess_rule],
    )
    liability = t.record(
        "total_tax_liability", tax_after_rebate + surcharge_total + cess, "Tax + surcharge + cess"
    )

    # Interest and fee ---------------------------------------------------------------------------
    paid = facts.tax_paid
    due_rule = r("return.due_dates")
    due = date.fromisoformat(due_rule.params["non_audit"])
    filed = facts.filing_date or due
    tds_tcs = paid.tds_salary + paid.tds_other + D(paid.tcs)
    assessed = clamp(liability - tds_tcs)
    a_rule, b_rule, c_rule, f_rule = r("interest.234a"), r("interest.234b"), r("interest.234c"), r("fee.234f")
    i234a = t.record(
        "interest.234a",
        interest_234a(liability, tds_tcs + paid.advance_tax_total, paid.self_assessment_tax, due, filed, a_rule.params),
        f"Late return: due {due}, filed {filed}",
        [a_rule, due_rule],
    )
    i234b = t.record(
        "interest.234b",
        interest_234b(assessed, paid.advance_tax, paid.self_assessment_tax, period.end, filed, b_rule.params),
        "Advance tax paid below 90% of assessed tax",
        [b_rule],
        {"assessed_tax": assessed},
    )
    i234c = t.record(
        "interest.234c",
        interest_234c(assessed, paid.advance_tax, period.start, c_rule.params),
        "Advance tax instalments short (capital gains timing relief not applied)",
        [c_rule],
        {"assessed_tax": assessed},
    )
    f234f = t.record(
        "fee.234f",
        fee_234f(total_income, basic_exemption(bands), due, filed, f_rule.params),
        "Late filing fee",
        [f_rule, due_rule],
    )
    interest_total = t.record("interest.total", i234a + i234b + i234c + f234f, "Interest and fee")

    credits = t.record(
        "tax.credits",
        tds_tcs + paid.advance_tax_total + paid.self_assessment_total,
        "TDS, TCS, advance tax and self-assessment tax",
    )
    tax_round_rule = r("rounding.tax")
    net = liability + interest_total - credits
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
    cg = facts.capital_gains
    if cg.stcg_111a or cg.stcg_other or cg.ltcg_112:
        issues.append("Short-term gains and non-112A long-term gains need ITR-2")
    if cg.ltcg_112a > D(rules.get("cg.ltcg_112a", period).params["exemption"]):
        issues.append("112A gains above the exemption limit need ITR-2")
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
