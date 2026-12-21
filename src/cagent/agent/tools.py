"""Tools the CA agent can call. Each one reads or changes the case and returns JSON for Claude."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from pydantic import ValidationError

from cagent.agent.case import Case, deep_merge
from cagent.compute.packs.individual import IndividualResult, Regime, compute_individual
from cagent.facts import IndividualFacts, TaxpayerProfile
from cagent.periods import Period
from cagent.returns.itr1 import build_itr1
from cagent.rules import default_registry

FY_START = 2025  # FY 2025-26, AY 2026-27

# Trace keys worth showing in a short summary; the full trace is available through get_working.
HEADLINE_KEYS = (
    "salary.gross", "salary.hra_exempt", "salary.other_exempt", "salary.standard_deduction",
    "salary.professional_tax", "income.salary", "income.house_property", "income.other_sources",
    "income.cg.stcg_111a", "income.cg.ltcg_112a", "gross_total_income", "ded.80c", "ded.80ccd_1b",
    "ded.80ccd_2", "ded.80d", "ded.80tta", "ded.80ttb", "deductions.total", "total_income", "tax.slab",
    "tax.special_rate", "tax.rebate_87a", "tax.surcharge", "tax.cess", "total_tax_liability",
    "interest.234a", "interest.234b", "interest.234c", "fee.234f", "tax.credits", "net_payable",
)

TOOLS: list[dict[str, Any]] = [
    {
        "name": "record_facts",
        "description": (
            "Save facts about the client into the case file. Pass only what changed. Objects merge into "
            "what is already there; lists (salary_tds, other_tds, advance_tax, house_properties, "
            "bank_accounts, exempt_allowances) replace the whole list, so send the full list. Set a "
            "field to null to remove it. Amounts are whole rupees as strings or numbers. `facts` follows "
            "the IndividualFacts schema and `profile` the TaxpayerProfile schema from the system prompt. "
            "Always say where the figures came from in `source`."
        ),
        "eager_input_streaming": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "facts": {"type": "object", "description": "Partial IndividualFacts"},
                "profile": {"type": "object", "description": "Partial TaxpayerProfile"},
                "source": {"type": "string", "description": "e.g. 'Form 16 Part B (Acme Ltd)' or 'client said'"},
            },
            "required": ["source"],
        },
    },
    {
        "name": "compute_tax",
        "description": (
            "Run the tax engine on the case file for FY 2025-26 (AY 2026-27). Returns both regimes, the "
            "recommended one, ITR-1 eligibility and headline figures. Use these numbers verbatim; never "
            "work out tax yourself."
        ),
        "eager_input_streaming": True,
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "get_working",
        "description": "Get every step of the computation for one regime, with the section each step applies.",
        "eager_input_streaming": True,
        "input_schema": {
            "type": "object",
            "properties": {"regime": {"type": "string", "enum": ["old", "new"]}},
            "required": ["regime"],
        },
    },
    {
        "name": "prepare_itr1",
        "description": (
            "Build the ITR-1 JSON for upload on the e-filing portal and check it against the official "
            "schema. Needs a complete profile (name, father's name, address, mobile, email, bank account). "
            "Returns problems to fix, or confirms the file is ready for the client to download."
        ),
        "eager_input_streaming": True,
        "input_schema": {
            "type": "object",
            "properties": {"regime": {"type": "string", "enum": ["old", "new"],
                                      "description": "Defaults to the recommended regime"}},
        },
    },
]


def _errors(e: ValidationError) -> list[str]:
    return [f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in e.errors()]


def _facts(case: Case) -> IndividualFacts:
    return IndividualFacts.model_validate(case.facts)


def _amount(x: Decimal) -> str:
    return str(int(x))


def summarize(result: IndividualResult) -> dict:
    def regime(r) -> dict:
        values = r.trace.values
        return {
            "total_income": _amount(r.total_income),
            "total_tax_liability": _amount(r.total_tax_liability),
            "net_payable": _amount(r.net_payable),
            "headline": {k: _amount(values[k]) for k in HEADLINE_KEYS if k in values and values[k] != 0},
        }

    old, new = regime(result.old), regime(result.new)
    saving = abs(result.old.net_payable - result.new.net_payable)
    return {
        "assessment_year": "2026-27",
        "recommended_regime": result.recommended.value,
        "saving_vs_other_regime": _amount(saving),
        "new": new,
        "old": old,
        "itr1_eligible": result.itr1_eligible,
        "itr1_issues": result.itr1_issues,
        "note": "net_payable > 0 is tax still to pay; < 0 is a refund.",
    }


def record_facts(case: Case, facts: dict | None = None, profile: dict | None = None, source: str = "") -> dict:
    new_facts = deep_merge(case.facts, facts or {})
    new_profile = deep_merge(case.profile, profile or {})
    problems: list[str] = []
    # Validate what we can now; missing required fields are fine until compute time.
    try:
        IndividualFacts.model_validate({"date_of_birth": "1990-01-01"} | new_facts)
    except ValidationError as e:
        problems += _errors(e)
    if problems:
        return {"saved": False, "problems": problems}
    case.facts, case.profile = new_facts, new_profile
    case.sources.append({"source": source, "facts": facts or {}, "profile": profile or {}})
    return {"saved": True, "facts": case.facts, "profile_fields": sorted(case.profile)}


def compute_tax(case: Case) -> dict:
    try:
        facts = _facts(case)
    except ValidationError as e:
        return {"error": "The case file is incomplete", "problems": _errors(e)}
    result = compute_individual(facts, Period.financial_year(FY_START), default_registry())
    case.summary = summarize(result)
    return case.summary


def get_working(case: Case, regime: str) -> dict:
    try:
        facts = _facts(case)
    except ValidationError as e:
        return {"error": "The case file is incomplete", "problems": _errors(e)}
    result = compute_individual(facts, Period.financial_year(FY_START), default_registry())
    r = result.old if regime == "old" else result.new
    return {
        "regime": regime,
        "steps": [
            {"step": s.key, "amount": _amount(s.value), "how": s.explanation, "sections": list(s.rules)}
            for s in r.trace.steps
        ],
    }


def prepare_itr1(case: Case, regime: str | None = None) -> dict:
    try:
        facts = _facts(case)
        profile = TaxpayerProfile.model_validate(case.profile)
    except ValidationError as e:
        return {"ready": False, "problems": _errors(e)}
    result = compute_individual(facts, Period.financial_year(FY_START), default_registry())
    if not result.itr1_eligible:
        return {"ready": False, "problems": result.itr1_issues,
                "note": "This client needs ITR-2 or another form, which is not built yet."}
    draft = build_itr1(facts, profile, result, Regime(regime) if regime else None)
    if not draft.valid:
        return {"ready": False, "problems": draft.schema_errors, "warnings": draft.warnings}
    case.itr1 = draft.payload
    return {"ready": True, "regime": draft.regime.value, "warnings": draft.warnings,
            "download": "The client can now download the file from the panel on the right."}


HANDLERS = {
    "record_facts": record_facts,
    "compute_tax": lambda case: compute_tax(case),
    "get_working": get_working,
    "prepare_itr1": prepare_itr1,
}


def run_tool(case: Case, name: str, args: dict) -> tuple[dict, bool]:
    """Run a tool. Returns (result, is_error)."""
    fn = HANDLERS.get(name)
    if fn is None:
        return {"error": f"Unknown tool {name}"}, True
    try:
        return fn(case, **args), False
    except TypeError as e:  # wrong or missing arguments
        return {"error": f"Bad arguments for {name}: {e}"}, True
    except Exception as e:  # noqa: BLE001 - an engine error should reach Claude, not end the chat
        return {"error": f"{type(e).__name__}: {e}"}, True


