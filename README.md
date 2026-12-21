# CAgent

A persistent, event-driven accountant agent for Indian tax compliance. It starts with income tax
(ITR-1 to ITR-6, TDS and advance tax) on a tax-agnostic core, so GST can be added as a second
module later.

Design doc: https://claude.ai/artifact/FmSzB3uwwjfz8GJpayWeYq

## Principles

- **The LLM classifies and explains; code computes.** Every tax figure comes from deterministic
  Python using `Decimal`, never from a model.
- **Law is data.** Rates, thresholds and caps live in versioned YAML under
  `src/cagent/rules/data/`, keyed by Act and effective date. A change in law adds a version.
- **Every number is traceable.** Each computed figure records the rule versions and inputs that
  produced it.
- **Two Acts side by side.** Periods up to FY 2025-26 run under the Income-tax Act, 1961; periods
  from 1 April 2026 run under the Income-tax Act, 2025. The period decides which rules load.

## Status: phase 1 (foundation)

| Area | State |
| --- | --- |
| Rules registry with versioning, Act tagging and 1961→2025 concordance | Done |
| Rule data for FY 2025-26 (AY 2026-27), individuals | Done, not yet CA-reviewed |
| Rule data for tax year 2026-27 (2025 Act) | Not started; computing it raises `RuleNotFound` |
| Individual computation: salary (HRA, standard deduction, professional tax), one or more house properties, other sources, Chapter VI-A, slabs, 87A rebate with marginal relief, surcharge with marginal relief, cess, credits | Done, both regimes, with regime recommendation |
| ITR-1 eligibility checks | Basic |
| Capital gains, ITR JSON generation, AIS reconciliation | Phase 2 |
| Core data model (tenants, entities, documents, extractions, facts, runs, traces, approvals, events) | Done (SQLAlchemy); Alembic migrations to follow |
| API: `POST /compute/individual`, `POST /entities/{id}/runs` | Done |

## Run it

```bash
uv venv && uv pip install -e '.[dev]'
pytest
uvicorn cagent.api.app:app --reload
```

Compute a return:

```bash
curl -s localhost:8000/compute/individual -H 'content-type: application/json' -d '{
  "fy_start_year": 2025,
  "facts": {
    "date_of_birth": "1990-06-15",
    "salary": {"gross_salary": "1500000", "basic_plus_da": "750000"},
    "tax_paid": {"tds_salary": "120000"}
  }
}'
```

The response has both regimes, the recommended one, ITR-1 eligibility, and a step-by-step trace
with the rule version behind each figure.

For persistence, start Postgres with `docker compose up -d db`. The app reads
`CAGENT_DATABASE_URL`.

## Layout

```
src/cagent/
  periods.py            Period, Act (IT1961 / IT2025), labels
  money.py              Decimal helpers and statutory rounding
  facts.py              Typed inputs (the facts layer)
  rules/registry.py     Versioned rules lookup
  rules/data/           Rule parameters (YAML) and the section concordance (CSV)
  compute/slabs.py      Slab tax, surcharge with marginal relief
  compute/packs/        Rule packs (individual income tax so far)
  compute/trace.py      Audit trace
  compute/runs.py       Persisting runs and traces
  db/                   Core data model
  api/                  FastAPI app
tests/                  Golden cases worked by hand, plus rules, API and DB tests
```

## Before relying on results

All rule parameters are marked `reviewed: false` until a CA signs them off. Check the golden cases
in `tests/test_individual_golden.py` against the department's own utility before filing anything.
