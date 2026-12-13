"""Run extracted covenants against the loan book."""

from __future__ import annotations

from .metrics import LoanBook, compute
from .schema import Covenant, CovenantResult


def test_covenant(book: LoanBook, cov: Covenant) -> CovenantResult:
    mv = compute(book, cov.metric)
    if cov.bound == "max":
        passed = mv.value <= cov.threshold
        headroom = (cov.threshold - mv.value) / cov.threshold * 100
    else:
        passed = mv.value >= cov.threshold
        headroom = (mv.value - cov.threshold) / cov.threshold * 100
    return CovenantResult(covenant=cov, actual=mv.value, passed=passed, headroom_pct=headroom,
                          detail=mv.detail, source=mv.source)


def run_all(book: LoanBook, covenants: list[Covenant]) -> list[CovenantResult]:
    return [test_covenant(book, c) for c in covenants]


def breaches(results: list[CovenantResult]) -> list[CovenantResult]:
    return [r for r in results if not r.passed]


def watchlist(results: list[CovenantResult], within_pct: float = 10.0) -> list[CovenantResult]:
    """Passing covenants with less than `within_pct` headroom."""
    return [r for r in results if r.passed and r.headroom_pct < within_pct]
