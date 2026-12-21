"""Command line for trying CAgent on your own data.

  cagent ui                                 # open the web page
  cagent compute facts.json                 # both regimes, with the trace
  cagent itr1 facts.json profile.json -o itr1.json
  cagent form16 form16.pdf                  # read a Form 16 with Claude (needs the llm extra)
  cagent ais facts.json ais.csv             # reconcile against AIS entries
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from cagent.compute.packs.individual import Regime, compute_individual
from cagent.compute.runs import result_to_dict
from cagent.facts import IndividualFacts, TaxpayerProfile
from cagent.periods import Period
from cagent.rules import default_registry


def _facts(path: str) -> IndividualFacts:
    return IndividualFacts.model_validate_json(Path(path).read_text())


def cmd_compute(a) -> int:
    result = compute_individual(_facts(a.facts), Period.financial_year(a.fy), default_registry())
    d = result_to_dict(result)
    if not a.trace:
        for reg in ("old", "new"):
            d[reg].pop("trace")
    print(json.dumps(d, indent=2))
    return 0


def cmd_itr1(a) -> int:
    from cagent.returns.itr1 import build_itr1

    facts = _facts(a.facts)
    profile = TaxpayerProfile.model_validate_json(Path(a.profile).read_text())
    result = compute_individual(facts, Period.financial_year(2025), default_registry())
    draft = build_itr1(facts, profile, result, Regime(a.regime) if a.regime else None, software_id=a.software_id)
    Path(a.out).write_text(json.dumps(draft.payload, indent=2))
    print(f"Wrote {a.out} ({draft.form}, {draft.regime.value} regime)")
    for e in draft.schema_errors:
        print(f"SCHEMA ERROR  {e}")
    for w in draft.warnings:
        print(f"WARNING       {w}")
    return 0 if draft.valid else 1


def cmd_form16(a) -> int:
    from cagent.ingest.form16 import ClaudeExtractor, read_form16, to_facts

    review = read_form16(Path(a.pdf), ClaudeExtractor())
    print(review.extraction.model_dump_json(indent=2))
    for e in review.errors:
        print(f"ERROR    {e}", file=sys.stderr)
    for w in review.warnings:
        print(f"WARNING  {w}", file=sys.stderr)
    if review.ok:
        salary, tds = to_facts(review.extraction)
        print(json.dumps({"salary": json.loads(salary.model_dump_json()),
                          "salary_tds": json.loads(tds.model_dump_json())}, indent=2))
    return 0 if review.ok else 1


def cmd_ais(a) -> int:
    from cagent.reconcile.ais import load_csv, reconcile

    found = reconcile(_facts(a.facts), load_csv(Path(a.ais)))
    if not found:
        print("No differences above Rs 100")
    for m in found:
        print(f"[{m.severity.value:6}] {m.area}: reported {m.reported}, AIS {m.per_ais}. {m.suggestion}")
    return 0


def cmd_ui(a) -> int:
    import os
    import threading
    import webbrowser

    import uvicorn

    if a.provider:
        os.environ["CAGENT_PROVIDER"] = a.provider
    if a.model:
        os.environ["CAGENT_MODEL"] = a.model
    url = f"http://127.0.0.1:{a.port}/"
    threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    print(f"CAgent is running at {url} (Ctrl+C to stop)")
    uvicorn.run("cagent.api.app:app", host="127.0.0.1", port=a.port, log_level="warning")
    return 0


def main(argv: list[str] | None = None) -> int:
    from cagent.env import load_env

    load_env()
    p = argparse.ArgumentParser(prog="cagent")
    sub = p.add_subparsers(required=True)

    c = sub.add_parser("compute", help="Compute tax under both regimes")
    c.add_argument("facts")
    c.add_argument("--fy", type=int, default=2025, help="Start year of the financial year (default 2025)")
    c.add_argument("--trace", action="store_true", help="Include the step-by-step trace")
    c.set_defaults(fn=cmd_compute)

    i = sub.add_parser("itr1", help="Build ITR-1 JSON for AY 2026-27")
    i.add_argument("facts")
    i.add_argument("profile")
    i.add_argument("-o", "--out", default="itr1.json")
    i.add_argument("--regime", choices=["old", "new"])
    i.add_argument("--software-id", default="SW00000000")
    i.set_defaults(fn=cmd_itr1)

    f = sub.add_parser("form16", help="Read a Form 16 PDF with Claude")
    f.add_argument("pdf")
    f.set_defaults(fn=cmd_form16)

    r = sub.add_parser("ais", help="Reconcile facts against AIS entries (CSV)")
    r.add_argument("facts")
    r.add_argument("ais")
    r.set_defaults(fn=cmd_ais)

    u = sub.add_parser("ui", help="Open the web page in your browser")
    u.add_argument("--port", type=int, default=8000)
    u.add_argument("--provider", choices=["openrouter", "claude"], help="Model provider (default openrouter)")
    u.add_argument("--model", help="Model ID (default google/gemini-4-neon on OpenRouter)")
    u.set_defaults(fn=cmd_ui)

    a = p.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main())
