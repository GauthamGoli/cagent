"""Persist a computation as a ComputationRun with its full trace."""

import hashlib
import json

from sqlalchemy.orm import Session

from cagent import __version__
from cagent.compute.packs.individual import IndividualResult
from cagent.db.models import ComputationRun, TraceRow
from cagent.facts import IndividualFacts


def result_to_dict(result: IndividualResult) -> dict:
    def regime(r):
        return {
            "total_income": str(r.total_income),
            "total_tax_liability": str(r.total_tax_liability),
            "net_payable": str(r.net_payable),
            "trace": [s.as_dict() for s in r.trace.steps],
        }

    return {
        "period": result.period.label,
        "act": result.period.act.value,
        "recommended_regime": result.recommended.value,
        "itr1_eligible": result.itr1_eligible,
        "itr1_issues": result.itr1_issues,
        "old": regime(result.old),
        "new": regime(result.new),
    }


def save_run(session: Session, entity_id: str, facts: IndividualFacts, result: IndividualResult) -> ComputationRun:
    inputs = json.loads(facts.model_dump_json())
    digest = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
    rules = {
        ref: {"rule_id": rv.rule_id, "version": rv.version, "section": rv.section, "source": rv.source}
        for r in (result.old, result.new)
        for ref, rv in r.trace.rules_used.items()
    }
    full = result_to_dict(result)
    summary = {k: v for k, v in full.items() if k not in ("old", "new")}
    for reg in ("old", "new"):
        summary[reg] = {k: v for k, v in full[reg].items() if k != "trace"}
    run = ComputationRun(
        entity_id=entity_id,
        module="income_tax",
        period_start=result.period.start,
        period_end=result.period.end,
        act=result.period.act.value,
        inputs_sha256=digest,
        inputs=inputs,
        rule_versions=rules,
        outputs=summary,
        engine_version=__version__,
    )
    seq = 0
    for r in (result.old, result.new):
        for step in r.trace.steps:
            run.steps.append(
                TraceRow(
                    regime=r.regime.value, seq=seq, key=step.key, value=step.value,
                    explanation=step.explanation, rules={"refs": list(step.rules)},
                    inputs={k: str(v) for k, v in step.inputs.items()},
                )
            )
            seq += 1
    session.add(run)
    session.flush()
    return run
