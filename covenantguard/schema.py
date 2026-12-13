"""Typed records shared across the pipeline.

Every number the system reports carries a `Citation` so a reviewer can trace it
back to the clause of the credit agreement or the rows of the loan tape it came from.
"""

from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field


class Metric(str, Enum):
    TOTAL_LEVERAGE = "total_leverage_ratio"
    INTEREST_COVERAGE = "interest_coverage_ratio"
    DELINQUENCY = "delinquency_ratio"
    OBLIGOR_CONCENTRATION = "obligor_concentration"
    INDUSTRY_CONCENTRATION = "industry_concentration"
    MIN_LIQUIDITY = "minimum_liquidity"


Bound = Literal["max", "min"]
Unit = Literal["ratio", "percent", "usd"]
Frequency = Literal["quarterly", "monthly", "continuous"]


class ClauseCitation(BaseModel):
    """Points at the exact words in the agreement a covenant was read from."""

    section: str
    start: int = Field(description="Character offset of the sentence in the agreement text")
    end: int
    text: str


class Covenant(BaseModel):
    metric: Metric
    bound: Bound
    threshold: float = Field(description="Ratios as x (3.5), percents as % (5.0), dollars as USD")
    unit: Unit
    frequency: Frequency
    citation: ClauseCitation

    def describe(self) -> str:
        sign = "<=" if self.bound == "max" else ">="
        return f"{self.metric.value} {sign} {format_value(self.threshold, self.unit)}"


class TapeCitation(BaseModel):
    """Points at the SQL and the loan-tape rows a computed figure came from."""

    sql: str
    row_ids: list[str] = Field(default_factory=list, description="Up to 25 loan_ids that drive the figure")
    row_count: int = 0


class CovenantResult(BaseModel):
    covenant: Covenant
    actual: float
    passed: bool
    headroom_pct: float = Field(description="Distance to the threshold as % of the threshold; negative when breached")
    detail: str
    source: TapeCitation


def format_value(value: float, unit: Unit) -> str:
    if unit == "ratio":
        return f"{value:.2f}x"
    if unit == "percent":
        return f"{value:.2f}%"
    return f"${value:,.0f}"
