"""Loan-book store and covenant metric calculations (DuckDB).

Each calculation returns the value together with the SQL that produced it and the
loan_ids that drive it, so every figure in an alert or certificate is traceable.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import duckdb

from .schema import Metric, TapeCitation

TAPE_SCHEMA = """loan_tape(
  loan_id VARCHAR, obligor VARCHAR, industry VARCHAR, state VARCHAR,
  origination_date DATE, maturity_date DATE, original_balance DOUBLE,
  current_balance DOUBLE, interest_rate DOUBLE  -- decimal, 0.12 = 12%
  , days_past_due INTEGER, status VARCHAR  -- Current | Delinquent | Defaulted | Matured
)
financials(quarter_end DATE, ttm_ebitda DOUBLE, total_debt DOUBLE,
  ttm_interest_expense DOUBLE, unrestricted_cash DOUBLE)"""


class LoanBook:
    """An in-memory DuckDB holding one facility's loan tape and borrower financials."""

    def __init__(self, tape_csv: Path, financials_csv: Path, as_of: str = "2026-11-30"):
        self.as_of = as_of
        self.con = duckdb.connect(":memory:")
        self.con.execute(f"CREATE TABLE loan_tape AS SELECT * FROM read_csv_auto('{Path(tape_csv).as_posix()}')")
        self.con.execute(f"CREATE TABLE financials AS SELECT * FROM read_csv_auto('{Path(financials_csv).as_posix()}')")
        self.con.execute("CREATE VIEW pool AS SELECT * FROM loan_tape WHERE status <> 'Matured' AND current_balance > 0")

    @classmethod
    def from_dir(cls, data_dir: Path, **kw) -> "LoanBook":
        data_dir = Path(data_dir)
        return cls(data_dir / "loan_tape.csv", data_dir / "financials.csv", **kw)

    def query(self, sql: str, params: list | None = None) -> list[tuple]:
        # a cursor per call: safe when API requests run on several threads at once
        return self.con.cursor().execute(sql, params or []).fetchall()

    def query_dicts(self, sql: str, params: list | None = None) -> list[dict]:
        cur = self.con.cursor().execute(sql, params or [])
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]

    def latest_quarter(self) -> str:
        return str(self.query("SELECT max(quarter_end) FROM financials")[0][0])


@dataclass
class MetricValue:
    value: float
    detail: str
    source: TapeCitation


def _ids(book: LoanBook, sql: str, params: list | None = None, limit: int = 25) -> tuple[list[str], int]:
    rows = book.query(f"SELECT loan_id FROM ({sql}) t ORDER BY current_balance DESC", params)
    return [r[0] for r in rows[:limit]], len(rows)


def compute(book: LoanBook, metric: Metric) -> MetricValue:
    q = book.latest_quarter()

    if metric == Metric.TOTAL_LEVERAGE:
        sql = "SELECT total_debt / ttm_ebitda AS v, total_debt, ttm_ebitda FROM financials WHERE quarter_end = ?"
        v, debt, ebitda = book.query(sql, [q])[0]
        return MetricValue(v, f"Total Debt ${debt:,.0f} / TTM EBITDA ${ebitda:,.0f} (quarter ending {q})",
                           TapeCitation(sql=sql.replace("?", f"'{q}'")))

    if metric == Metric.INTEREST_COVERAGE:
        sql = "SELECT ttm_ebitda / ttm_interest_expense AS v, ttm_ebitda, ttm_interest_expense FROM financials WHERE quarter_end = ?"
        v, ebitda, intexp = book.query(sql, [q])[0]
        return MetricValue(v, f"TTM EBITDA ${ebitda:,.0f} / TTM Interest ${intexp:,.0f} (quarter ending {q})",
                           TapeCitation(sql=sql.replace("?", f"'{q}'")))

    if metric == Metric.MIN_LIQUIDITY:
        sql = "SELECT unrestricted_cash FROM financials WHERE quarter_end = ?"
        v = book.query(sql, [q])[0][0]
        return MetricValue(v, f"Unrestricted cash at quarter ending {q}", TapeCitation(sql=sql.replace("?", f"'{q}'")))

    if metric == Metric.DELINQUENCY:
        sql = ("SELECT 100.0 * sum(CASE WHEN days_past_due > 30 THEN current_balance ELSE 0 END) / sum(current_balance) "
               "FROM pool")
        v = book.query(sql)[0][0]
        drivers = "SELECT loan_id, current_balance FROM pool WHERE days_past_due > 30"
        ids, n = _ids(book, drivers)
        return MetricValue(v, f"{n} receivables more than 30 days past due, as % of pool balance",
                           TapeCitation(sql=sql, row_ids=ids, row_count=n))

    if metric == Metric.OBLIGOR_CONCENTRATION:
        sql = ("SELECT obligor, 100.0 * sum(current_balance) / (SELECT sum(current_balance) FROM pool) AS pct "
               "FROM pool GROUP BY obligor ORDER BY pct DESC LIMIT 1")
        name, v = book.query(sql)[0]
        ids, n = _ids(book, "SELECT loan_id, current_balance FROM pool WHERE obligor = ?", [name])
        return MetricValue(v, f"Largest obligor: {name} ({n} receivables)",
                           TapeCitation(sql=sql, row_ids=ids, row_count=n))

    if metric == Metric.INDUSTRY_CONCENTRATION:
        sql = ("SELECT industry, 100.0 * sum(current_balance) / (SELECT sum(current_balance) FROM pool) AS pct "
               "FROM pool GROUP BY industry ORDER BY pct DESC LIMIT 1")
        name, v = book.query(sql)[0]
        ids, n = _ids(book, "SELECT loan_id, current_balance FROM pool WHERE industry = ?", [name])
        return MetricValue(v, f"Largest industry: {name} ({n} receivables)",
                           TapeCitation(sql=sql, row_ids=ids, row_count=n))

    raise ValueError(f"unsupported metric {metric}")
