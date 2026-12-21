"""Versioned rules base.

Every statutory parameter (rate, threshold, cap, due date) is a data row with an Act, an
effective-date window and a source. Versions are append-only: a change in law adds a version,
it never edits one. Computations ask for a rule "as of" a period and record the exact version
they used.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from cagent.periods import Act, Period

DATA_DIR = Path(__file__).parent / "data"


class RuleNotFound(LookupError):
    pass


@dataclass(frozen=True)
class RuleVersion:
    rule_id: str
    version: int
    act: Act
    section: str
    effective_from: date
    effective_to: date | None
    source: str
    reviewed: bool
    params: dict[str, Any] = field(hash=False)
    title: str = ""

    def applies_to(self, period: Period) -> bool:
        if self.act is not period.act:
            return False
        if period.start < self.effective_from:
            return False
        return self.effective_to is None or period.start <= self.effective_to

    @property
    def ref(self) -> str:
        return f"{self.rule_id}@v{self.version} ({self.act} s.{self.section})"


class RuleRegistry:
    def __init__(self) -> None:
        self._rules: dict[str, list[RuleVersion]] = {}
        self._concordance: dict[str, str] = {}

    # Loading -----------------------------------------------------------------------------

    def load_dir(self, path: Path) -> None:
        for file in sorted(path.rglob("*.yaml")):
            self.load_file(file)
        concordance = path / "concordance.csv"
        if concordance.exists():
            with concordance.open() as fh:
                for row in csv.DictReader(ln for ln in fh if not ln.startswith("#")):
                    self._concordance[row["it1961"]] = row["it2025"]

    def load_file(self, file: Path) -> None:
        doc = yaml.safe_load(file.read_text())
        act = Act(doc["act"])
        for rule in doc["rules"]:
            for v in rule["versions"]:
                self.add(
                    RuleVersion(
                        rule_id=rule["id"],
                        title=rule.get("title", ""),
                        version=int(v["version"]),
                        act=act,
                        section=str(rule["section"]),
                        effective_from=v["effective_from"],
                        effective_to=v.get("effective_to"),
                        source=v["source"],
                        reviewed=bool(v.get("reviewed", False)),
                        params=v["params"],
                    )
                )

    def add(self, rv: RuleVersion) -> None:
        versions = self._rules.setdefault(rv.rule_id, [])
        if any(x.version == rv.version and x.act is rv.act for x in versions):
            raise ValueError(f"Duplicate version {rv.version} for {rv.rule_id} under {rv.act}")
        versions.append(rv)

    # Lookup ------------------------------------------------------------------------------

    def get(self, rule_id: str, period: Period) -> RuleVersion:
        matches = [rv for rv in self._rules.get(rule_id, []) if rv.applies_to(period)]
        if not matches:
            raise RuleNotFound(f"No version of {rule_id!r} in force for {period.label}")
        if len(matches) > 1:
            raise RuleNotFound(f"Overlapping versions of {rule_id!r} for {period.label}")
        return matches[0]

    def rule_ids(self) -> list[str]:
        return sorted(self._rules)

    def section_2025(self, section_1961: str) -> str | None:
        """Map a 1961 Act section to its Income-tax Act, 2025 equivalent (unverified mapping)."""
        return self._concordance.get(section_1961)


@lru_cache(maxsize=1)
def default_registry() -> RuleRegistry:
    reg = RuleRegistry()
    reg.load_dir(DATA_DIR)
    return reg
