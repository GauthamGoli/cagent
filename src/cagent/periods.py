"""Periods and regimes.

The engine never keys anything on "AY" or "tax year" labels. A period is a date range plus the
Act that governs it; the label is derived for display.
"""

from dataclasses import dataclass
from datetime import date
from enum import StrEnum


class Act(StrEnum):
    IT1961 = "IT1961"  # Income-tax Act, 1961: periods ending on or before 31 Mar 2026
    IT2025 = "IT2025"  # Income-tax Act, 2025: periods starting on or after 1 Apr 2026


IT2025_COMMENCEMENT = date(2026, 4, 1)


@dataclass(frozen=True)
class Period:
    start: date
    end: date

    @classmethod
    def financial_year(cls, start_year: int) -> "Period":
        return cls(date(start_year, 4, 1), date(start_year + 1, 3, 31))

    @property
    def act(self) -> Act:
        return Act.IT2025 if self.start >= IT2025_COMMENCEMENT else Act.IT1961

    @property
    def label(self) -> str:
        y = self.start.year
        if self.act is Act.IT2025:
            return f"Tax year {y}-{str(y + 1)[-2:]}"
        return f"AY {y + 1}-{str(y + 2)[-2:]} (FY {y}-{str(y + 1)[-2:]})"
