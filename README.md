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

## Status

| Area | State |
| --- | --- |
| Rules registry with versioning, Act tagging and 1961→2025 concordance | Done |
| Rule data for FY 2025-26 (AY 2026-27), individuals | Done, not yet CA-reviewed |
| Rule data for tax year 2026-27 (2025 Act) | Not started; computing it raises `RuleNotFound` |
| Salary (HRA, standard deduction, professional tax), house property, other sources, Chapter VI-A | Done, both regimes |
| Capital gains: 111A, 112A (with the 1.25 lakh exemption), 112, other STCG | Done; losses and the 20%-with-indexation property option not yet |
| Unused basic exemption against special-rate gains, 87A limits on special-rate tax, 15% surcharge cap | Done |
| Slabs, 87A rebate with marginal relief, surcharge with marginal relief, cess | Done |
| Interest u/s 234A, 234B, 234C and fee u/s 234F | Done (234C capital-gains timing relief not applied) |
| ITR-1 JSON for AY 2026-27, validated against the official schema (V1.1) | Done; Schedules 80C/80D detail and loan details for 24(b) to follow |
| ITR-2 JSON | Schema downloaded; builder not started |
| Form 16 reading with Claude, plus deterministic checks | Done (needs `ANTHROPIC_API_KEY` or `ant auth login`) |
| AIS reconciliation | Engine done on a normalised CSV; parser for the portal's AIS file to be fitted to a real file |
| Chat with your CA (`cagent ui`): the model talks to you, reads your documents and calls the engine | Done; first version. OpenRouter (default `google/gemini-4-neon`) or Claude |
| Core data model and API (`/compute/individual`, `/returns/itr1`, `/reconcile/ais`) | Done |

## Talk to your CA

```bash
uv venv && uv pip install -e '.[dev]'
cp .env.example .env            # then put your key from openrouter.ai/keys in OPENROUTER_API_KEY
cagent ui                       # uses google/gemini-4-neon on OpenRouter
```

Pick another model with `cagent ui --model <openrouter model id>`, or use Claude directly with
`cagent ui --provider claude` (after `ant auth login` or setting `ANTHROPIC_API_KEY`). The same
settings can go in `.env` (`CAGENT_PROVIDER`, `CAGENT_MODEL`); anything already exported in your
shell takes precedence over the file.

This opens a chat in your browser. Send your Form 16 (and AIS or Form 26AS if you have them) and
answer a few questions. The model reads the documents and asks the questions; every figure it quotes
comes from the deterministic engine through a tool, never from the model's own arithmetic. The
panel on the right shows what is on file, both regimes, and the ITR-1 download once it's ready.

Conversations are saved under `~/.cagent/cases/` (set `CAGENT_HOME` to move them). Your documents
are sent to the model provider you chose (OpenRouter and the model's host, or Anthropic) to be read. Password-protected PDFs (the AIS PDF is one)
need to be saved without a password first. Prefer filling in everything yourself? Open `/form`.

## Try it on the command line

```bash
uv venv && uv pip install -e '.[dev]'
cagent compute examples/facts.json            # both regimes; add --trace for every step
cagent itr1 examples/facts.json examples/profile.json -o itr1.json
cagent ais examples/facts.json examples/ais.csv
cagent form16 path/to/form16.pdf              # reads the PDF with Claude
```

Copy the files in `examples/` and replace the numbers with yours. Amounts are rupees, as strings.
Set `filing_date` in the facts file to compute late-filing interest and fee.

Before uploading a generated ITR-1, check it in the department's offline utility: the JSON
carries a placeholder software ID (`--software-id`), and Schedules 80C/80D detail is not filled in.

## Run the API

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
