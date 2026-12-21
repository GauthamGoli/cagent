"""Audit trace: every computed figure records the rule versions and inputs that produced it."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from cagent.rules import RuleVersion


@dataclass(frozen=True)
class TraceStep:
    key: str
    value: Decimal
    explanation: str
    rules: tuple[str, ...] = ()
    inputs: dict[str, Decimal] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "key": self.key,
            "value": str(self.value),
            "explanation": self.explanation,
            "rules": list(self.rules),
            "inputs": {k: str(v) for k, v in self.inputs.items()},
        }


class Trace:
    def __init__(self) -> None:
        self.steps: list[TraceStep] = []
        self.values: dict[str, Decimal] = {}
        self.rules_used: dict[str, RuleVersion] = {}

    def record(
        self,
        key: str,
        value: Decimal,
        explanation: str,
        rules: list[RuleVersion] | None = None,
        inputs: dict[str, Decimal] | None = None,
    ) -> Decimal:
        rules = rules or []
        for rv in rules:
            self.rules_used[rv.ref] = rv
        self.steps.append(
            TraceStep(key, value, explanation, tuple(rv.ref for rv in rules), dict(inputs or {}))
        )
        self.values[key] = value
        return value

    def __getitem__(self, key: str) -> Decimal:
        return self.values[key]
