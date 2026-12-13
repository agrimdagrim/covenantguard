"""Borrowing-base calculation and certificate drafting.

Rules live in YAML (see rules/default_facility.yaml). Every excluded dollar carries the
id of the rule that excluded it, so the certificate can be audited line by line.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from pathlib import Path

import yaml
from pydantic import BaseModel

from .metrics import LoanBook

DEFAULT_RULES = Path(__file__).parent / "rules" / "default_facility.yaml"


class Exclusion(BaseModel):
    loan_id: str
    obligor: str
    rule_id: str
    amount: float


class Excess(BaseModel):
    kind: str          # obligor | industry
    name: str
    eligible_balance: float
    cap: float
    excess: float


class BorrowingBaseReport(BaseModel):
    facility: str
    as_of: str
    pool_balance: float
    pool_count: int
    ineligible_by_rule: dict[str, float]
    rule_descriptions: dict[str, str]
    ineligible_total: float
    eligible_before_limits: float
    excess_by_limit: list[Excess]
    excess_total: float
    eligible_pool: float
    advance_rate: float
    borrowing_base: float
    commitment: float
    advances_outstanding: float
    availability: float
    exclusions: list[Exclusion]

    @property
    def in_compliance(self) -> bool:
        return self.advances_outstanding <= min(self.borrowing_base, self.commitment)


def load_rules(path: Path | None = None) -> dict:
    return yaml.safe_load(Path(path or DEFAULT_RULES).read_text())


def _months_between(a: date, b: date) -> float:
    return (b - a).days / 30.44


def compute_borrowing_base(book: LoanBook, rules: dict | None = None) -> BorrowingBaseReport:
    rules = rules or load_rules()
    fac = rules["facility"]
    as_of = date.fromisoformat(str(fac["as_of"]))
    loans = book.query_dicts("SELECT * FROM pool ORDER BY loan_id")

    # obligor-level stats needed by cross-aging
    ob_bal: dict[str, float] = defaultdict(float)
    ob_aged: dict[str, float] = defaultdict(float)
    for ln in loans:
        ob_bal[ln["obligor"]] += ln["current_balance"]
        if ln["days_past_due"] > 60:
            ob_aged[ln["obligor"]] += ln["current_balance"]

    # SQL rules are evaluated once each, as a set of failing loan_ids
    sql_hits = {r["id"]: {row[0] for row in book.query(f"SELECT loan_id FROM pool WHERE {r['sql']}")}
                for r in rules["eligibility"] if "sql" in r}

    exclusions: list[Exclusion] = []
    eligible: list[dict] = []
    descriptions = {r["id"]: r["description"] for r in rules["eligibility"]}
    for ln in loans:
        failed = None
        for r in rules["eligibility"]:
            rid = r["id"]
            if "sql" in r:
                hit = ln["loan_id"] in sql_hits[rid]
            elif "obligor_share_over_60dpd_pct" in r:
                share = 100 * ob_aged[ln["obligor"]] / ob_bal[ln["obligor"]] if ob_bal[ln["obligor"]] else 0
                hit = share > r["obligor_share_over_60dpd_pct"]
            elif "industries" in r:
                hit = ln["industry"] in r["industries"]
            elif "max_remaining_months" in r:
                hit = _months_between(as_of, ln["maturity_date"]) > r["max_remaining_months"]
            elif "min_balance_usd" in r:
                hit = ln["current_balance"] < r["min_balance_usd"]
            else:
                raise ValueError(f"rule {rid} has no test")
            if hit:
                failed = rid
                break
        if failed:
            exclusions.append(Exclusion(loan_id=ln["loan_id"], obligor=ln["obligor"], rule_id=failed,
                                        amount=ln["current_balance"]))
        else:
            eligible.append(ln)

    pool_balance = sum(l["current_balance"] for l in loans)
    eligible_before = sum(l["current_balance"] for l in eligible)

    # concentration limits: balance above the cap is excess
    lim = rules["concentration_limits"]
    excesses: list[Excess] = []
    by_ob: dict[str, float] = defaultdict(float)
    by_ind: dict[str, float] = defaultdict(float)
    for l in eligible:
        by_ob[l["obligor"]] += l["current_balance"]
        by_ind[l["industry"]] += l["current_balance"]
    ob_cap = eligible_before * lim["obligor_max_pct"] / 100
    for name, bal in sorted(by_ob.items(), key=lambda kv: -kv[1]):
        if bal > ob_cap:
            excesses.append(Excess(kind="obligor", name=name, eligible_balance=bal, cap=ob_cap, excess=bal - ob_cap))
            by_ind[next(l["industry"] for l in eligible if l["obligor"] == name)] -= bal - ob_cap
    ind_cap = eligible_before * lim["industry_max_pct"] / 100
    for name, bal in sorted(by_ind.items(), key=lambda kv: -kv[1]):
        if bal > ind_cap:
            excesses.append(Excess(kind="industry", name=name, eligible_balance=bal, cap=ind_cap, excess=bal - ind_cap))

    by_rule: dict[str, float] = defaultdict(float)
    for e in exclusions:
        by_rule[e.rule_id] += e.amount
    excess_total = sum(e.excess for e in excesses)
    eligible_pool = eligible_before - excess_total
    bb = eligible_pool * fac["advance_rate"]
    commitment = float(fac["commitment_usd"])
    outstanding = float(fac["advances_outstanding_usd"])
    return BorrowingBaseReport(
        facility=fac["name"], as_of=str(fac["as_of"]), pool_balance=pool_balance, pool_count=len(loans),
        ineligible_by_rule={r["id"]: by_rule.get(r["id"], 0.0) for r in rules["eligibility"]},
        rule_descriptions=descriptions, ineligible_total=sum(by_rule.values()),
        eligible_before_limits=eligible_before, excess_by_limit=excesses, excess_total=excess_total,
        eligible_pool=eligible_pool, advance_rate=fac["advance_rate"], borrowing_base=bb,
        commitment=commitment, advances_outstanding=outstanding,
        availability=min(bb, commitment) - outstanding, exclusions=exclusions,
    )


def certificate_markdown(r: BorrowingBaseReport) -> str:
    """Draft borrowing-base certificate, ready for a CFO to review and sign."""
    lines = [
        f"# Borrowing Base Certificate (DRAFT)",
        f"**Facility:** {r.facility}  ",
        f"**Calculation date:** {r.as_of}",
        "",
        "| Line | Item | Amount (USD) |",
        "|---|---|---:|",
        f"| 1 | Aggregate Outstanding Balance of Receivables ({r.pool_count:,} receivables) | {r.pool_balance:,.2f} |",
    ]
    n = 2
    for rid, amt in r.ineligible_by_rule.items():
        lines.append(f"| {n} | Less: {r.rule_descriptions[rid]} | ({amt:,.2f}) |")
        n += 1
    lines.append(f"| {n} | Eligible Receivables before concentration limits | {r.eligible_before_limits:,.2f} |"); n += 1
    for e in r.excess_by_limit:
        lines.append(f"| {n} | Less: excess over {e.kind} limit - {e.name} | ({e.excess:,.2f}) |"); n += 1
    lines += [
        f"| {n} | Eligible Pool Balance | {r.eligible_pool:,.2f} |",
        f"| {n+1} | Advance Rate | {r.advance_rate:.0%} |",
        f"| {n+2} | Borrowing Base (line {n} x line {n+1}) | {r.borrowing_base:,.2f} |",
        f"| {n+3} | Facility Commitment | {r.commitment:,.2f} |",
        f"| {n+4} | Advances Outstanding | {r.advances_outstanding:,.2f} |",
        f"| {n+5} | Availability (lesser of line {n+2} and line {n+3}, less line {n+4}) | {r.availability:,.2f} |",
        "",
        f"**Status:** {'In compliance' if r.in_compliance else 'BORROWING BASE DEFICIENCY'}",
        "",
        "The undersigned certifies that the information above is true and correct as of the calculation date.",
        "",
        "Signature: ______________________   Name: ______________________   Title: Chief Financial Officer",
        "",
        f"_Supporting schedule: {len(r.exclusions):,} excluded receivables, each tagged with the rule that excluded it._",
    ]
    return "\n".join(lines)
