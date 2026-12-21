"""A client case: the facts gathered so far, the conversation, and the last computation.

Facts are kept as a partial JSON document while the conversation fills them in, and only
validated into IndividualFacts / TaxpayerProfile when the engine needs them.
"""

from __future__ import annotations

import json
import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


def deep_merge(base: dict, patch: dict) -> dict:
    """Merge patch into base. Nested objects merge; lists and scalars replace; None deletes."""
    out = dict(base)
    for k, v in patch.items():
        if v is None:
            out.pop(k, None)
        elif isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


@dataclass
class Case:
    id: str
    facts: dict = field(default_factory=dict)
    profile: dict = field(default_factory=dict)
    sources: list[dict] = field(default_factory=list)  # where each recorded fact came from
    messages: list[dict] = field(default_factory=list)  # API conversation (assistant turns as dumped blocks)
    transcript: list[dict] = field(default_factory=list)  # what the chat page shows
    summary: dict | None = None  # last computation, for the side panel
    itr1: dict | None = None  # last ITR-1 draft payload
    backend: str | None = None  # provider:model the stored messages belong to

    def to_json(self) -> dict[str, Any]:
        return self.__dict__.copy()

    @classmethod
    def from_json(cls, d: dict) -> Case:
        return cls(**d)


class CaseStore:
    """One JSON file per case under a local folder (default ~/.cagent/cases)."""

    def __init__(self, root: Path | None = None) -> None:
        self.root = Path(root or os.environ.get("CAGENT_HOME", Path.home() / ".cagent")) / "cases"
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, case_id: str) -> Path:
        if not case_id.isalnum():
            raise KeyError(case_id)
        return self.root / f"{case_id}.json"

    def new(self) -> Case:
        case = Case(id=secrets.token_hex(8))
        self.save(case)
        return case

    def get(self, case_id: str) -> Case:
        p = self._path(case_id)
        if not p.exists():
            raise KeyError(case_id)
        return Case.from_json(json.loads(p.read_text()))

    def save(self, case: Case) -> None:
        p = self._path(case.id)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(case.to_json(), default=str))
        tmp.replace(p)
