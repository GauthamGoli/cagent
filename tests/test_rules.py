from datetime import date

import pytest

from cagent.periods import Act, Period
from cagent.rules import RuleNotFound, RuleRegistry, RuleVersion, default_registry


def test_period_act_and_label():
    assert Period.financial_year(2025).act is Act.IT1961
    assert Period.financial_year(2025).label == "AY 2026-27 (FY 2025-26)"
    assert Period.financial_year(2026).act is Act.IT2025
    assert Period.financial_year(2026).label == "Tax year 2026-27"


def test_versions_resolve_by_effective_date():
    reg = RuleRegistry()
    for v, start, end, cap in [(1, date(2024, 4, 1), date(2025, 3, 31), 50000), (2, date(2025, 4, 1), None, 75000)]:
        reg.add(RuleVersion("x", v, Act.IT1961, "16", start, end, "test", False, {"cap": cap}))
    assert reg.get("x", Period.financial_year(2024)).params["cap"] == 50000
    assert reg.get("x", Period.financial_year(2025)).params["cap"] == 75000
    with pytest.raises(RuleNotFound):
        reg.get("x", Period.financial_year(2026))  # different Act


def test_duplicate_version_rejected():
    reg = RuleRegistry()
    rv = RuleVersion("x", 1, Act.IT1961, "16", date(2025, 4, 1), None, "t", False, {})
    reg.add(rv)
    with pytest.raises(ValueError):
        reg.add(rv)


def test_default_registry_and_concordance():
    reg = default_registry()
    assert "slabs.new_regime" in reg.rule_ids()
    assert reg.section_2025("80C") == "123"
