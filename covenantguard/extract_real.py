"""Covenant extraction for real credit agreements (SEC EDGAR exhibits converted to text).

Real agreements differ from the synthetic ones in ways this module handles:

* headings without the word "Section" ("6.10 Adjusted Debt to EBITDAR Ratio.") and lettered
  sub-clauses ("(b) Tangible Net Worth. ...")
* direction words before or after the number ("no greater than 3.50 to 1.00", "$25,000,000 or greater")
* coverage tests written as percentages ("not less than 150%")
* step-downs: several levels in one clause, or a table of levels by quarter
* thresholds that are redacted in the public filing ([***]) or kept in a schedule
* definitions, tables of contents and pricing grids that contain ratios but are not covenants

A threshold is only reported when it is written in the clause. Redacted or scheduled levels are
reported with status "redacted" / "schedule" and no number, so nothing is invented.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Specific names first: the first match wins.
METRICS: list[tuple[str, str, list[str]]] = [
    ("fixed_charge_coverage_ratio", "ratio", [r"fixed charge coverage"]),
    ("debt_service_coverage_ratio", "ratio", [r"debt service coverage"]),
    ("asset_coverage_ratio", "ratio", [r"asset coverage"]),
    ("interest_coverage_ratio", "ratio", [r"interest coverage", r"ebitdar? to (?:consolidated )?interest"]),
    ("senior_leverage_ratio", "ratio", [r"senior (?:secured )?(?:net )?leverage", r"first lien (?:net )?leverage"]),
    ("total_leverage_ratio", "ratio", [r"leverage ratio", r"(?:adjusted |funded |total )?debt to (?:consolidated )?ebitdar?"]),
    ("tangible_net_worth", "usd", [r"tangible net worth"]),
    ("minimum_equity", "usd", [r"(?:shareholders|stockholders|members)[’'] equity", r"\bnet worth\b"]),
    ("minimum_liquidity", "usd", [r"\bliquidity\b", r"unrestricted cash"]),
    ("minimum_ebitda", "usd", [r"minimum (?:consolidated )?ebitda"]),
    ("capital_expenditures", "usd", [r"capital expenditures"]),
    ("delinquency_ratio", "percent", [r"delinquen"]),
    ("excess_spread", "percent", [r"excess spread"]),
    ("cash_collection_percentage", "percent", [r"cash coll(?:ection|ateral) percentage"]),
    ("charge_off_ratio", "percent", [r"charge[- ]?off", r"net loss ratio", r"annualized net loss"]),
    ("loan_to_value", "percent", [r"loan[- ]to[- ]value", r"\bltv\b"]),
    ("secured_debt_to_assets", "percent", [r"secured debt"]),
]

MAX_PH = [r"to exceed", r"not exceed", r"shall exceed", r"greater than", r"more than", r"higher than", r"no greater",
          r"no more", r"not more", r"at or below", r"capped at"]
MIN_PH = [r"less than", r"at least", r"no less", r"not less", r"lower than", r"at or above", r"minimum of"]
POST_MAX = r"^\s*(?:\)\s*)?or (?:less|lower)\b"
POST_MIN = r"^\s*(?:\)\s*)?or (?:greater|more|higher)\b"

NUM = r"(\d[\d,]*(?:\.\d+)?)"
UNIT_RE = {
    "ratio": re.compile(NUM + r"\s*(?:to\s*1(?:\.0+)?\b|:\s*1(?:\.0+)?\b|x\b|times\b)", re.I),
    "percent": re.compile(NUM + r"\s*(?:%|percent\b)", re.I),
    "usd": re.compile(r"\$\s?" + NUM + r"(\s*(?:million|billion))?", re.I),
}
REDACTED = re.compile(r"\[\s*\*+\s*\]")
SCHEDULE = re.compile(r"set forth (?:in|on) (?:the applicable table in )?(?:schedule|annex|exhibit)|"
                      r"(?:set forth|specified) (?:below|in the table)|opposite such|in the table below", re.I)
COVENANT_VERB = re.compile(r"\b(?:shall|will|must|agrees? to|permit|maintain|cause|have|keep)\b", re.I)

HEADING = re.compile(r"^(?:SECTION|Section|§)?\s*(\d{1,2}(?:\.\d{1,2}[a-z]?)*)\.?\s*(?=[A-Z\[])(.*)$")
TABLE_HEADING = re.compile(r"^(\d{1,2}(?:\.\d{1,2})*)\.?\s*\|\s*([A-Z][A-Z ,&\-]{3,80}?)\s*\.?\s*$")   # "8. | FINANCIAL COVENANTS ."
SKIP_SECTION = re.compile(r"defin|defined terms|interpretation|accounting terms|pricing|applicable (?:rate|margin)|"
                          r"rounding|times of day|representations|conditions|events? of default|remedies|"
                          r"amendments?,? waivers|notices|^fees\b|^interest(?: rates?| elections?| periods?| on\b|\.|$)|computation|"
                          r"restricted payments|^indebtedness|^investments|^liens|dispositions|asset sales|borrowing base|"
                          r"advance rate|transactions with affiliates|mergers", re.I)
# clauses that set a price or an advance rate rather than a requirement the borrower must meet
NOT_A_TEST = re.compile(r"(?:the|an?) advance rate (?:shall|will|is|of|equal|applicable)|applicable (?:rate|margin|percentage)|"
                        r"commitment fee", re.I)
FOOTER = re.compile(r"^(?:\d{1,4}|[-–]\s*\d+\s*[-–]|\|.*\|\||#\S+|exhibit [\d.]+|.*\bdocs?\\\S+)$", re.I)
DEFINITION = re.compile(r"^[“\"][^”\"]{2,80}[”\"]\s*(?:shall )?(?:mean|has the meaning|:)", re.I)


@dataclass
class RealCovenant:
    section: str
    metric: str
    bound: str
    status: str            # stated | redacted | schedule
    thresholds: list[float]
    unit: str
    quote: str
    lines: list[int] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"section": self.section, "metric": self.metric, "bound": self.bound, "status": self.status,
                "thresholds": self.thresholds, "unit": self.unit, "quote": self.quote[:400], "lines": self.lines}


def _metric(text: str) -> tuple[str, str] | None:
    t = text.lower()
    for name, unit, pats in METRICS:
        if any(re.search(p, t) for p in pats):
            return name, unit
    return None


def _clause_title(par: str) -> str:
    """'(b) Tangible Net Worth. The Borrower ...' -> 'Tangible Net Worth'."""
    m = re.match(r"^\((?:[a-z]{1,2}|[ivx]+)\)\s+([A-Z][^.]{2,90})\.\s", par)
    return m.group(1) if m else ""


def _value(unit: str, m: re.Match) -> float:
    v = float(m.group(1).replace(",", ""))
    if unit == "usd" and m.group(2):
        v *= 1e9 if "billion" in m.group(2).lower() else 1e6
    return v


def _direction(par: str) -> list[tuple[int, str]]:
    low = par.lower()
    hits = []
    for bound, phrases in (("max", MAX_PH), ("min", MIN_PH)):
        for p in phrases:
            hits += [(m.end(), bound) for m in re.finditer(p, low)]
    return sorted(hits)


def _parse_clause(par: str, unit: str) -> tuple[str, str, list[float], str] | None:
    """Return (bound, status, thresholds, unit) for one clause, or None when it states no requirement."""
    dirs = _direction(par)
    units = [unit] + [u for u in ("ratio", "percent", "usd") if u != unit]
    for u in units:
        vals, bounds = [], []
        for m in UNIT_RE[u].finditer(par):
            before = [d for d in dirs if d[0] <= m.start() and m.start() - d[0] <= 90]
            if not before and vals:   # a later level of a step-down inherits the clause's direction
                before = [d for d in dirs if d[0] <= m.start()]
            after = par[m.end(): m.end() + 25].lower()
            if re.search(POST_MIN, after):
                bounds.append("min")
            elif re.search(POST_MAX, after):
                bounds.append("max")
            elif before:
                bounds.append(before[-1][1])
            else:
                continue
            vals.append(_value(u, m))
        if vals:
            bound = max(set(bounds), key=bounds.count)
            return bound, "stated", sorted(set(vals), reverse=(bound == "max")), u
    if dirs and REDACTED.search(par):
        return dirs[0][1], "redacted", [], unit
    if dirs and SCHEDULE.search(par):
        return dirs[0][1], "schedule", [], unit
    return None


def _table_after(lines: list[str], i: int, unit: str) -> list[float]:
    """Levels in a table directly under a clause (step-downs by quarter)."""
    vals = []
    prose = 0
    for j in range(i + 1, min(i + 40, len(lines))):
        l = lines[j]
        if not l or FOOTER.match(l):      # blank lines, page numbers and document-id footers between clause and table
            continue
        if " | " not in l:
            if vals:
                break
            prose += 1
            if prose > 1:
                break
            continue
        for u in (unit, "ratio", "percent"):
            found = [_value(u, m) for m in UNIT_RE[u].finditer(l)]
            if found:
                vals += found
                break
    return vals


def reflow(text: str) -> list[str]:
    """Join hard-wrapped lines into paragraphs; keep headings, clause markers and table rows on their own lines."""
    out: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        starts_new = (not line or not out or not out[-1] or " | " in line or " | " in out[-1]
                      or HEADING.match(line) or re.match(r"^\((?:[a-z]{1,2}|[ivx]+|[A-Z])\)\s", line))
        if starts_new:
            out.append(line)
        else:
            out[-1] = out[-1] + " " + line
    return out


def extract_real(text: str) -> list[RealCovenant]:
    lines = reflow(text)
    out: dict[tuple[str, str], RealCovenant] = {}
    section, heading, skip = "", "", True
    for i, raw in enumerate(lines):
        line = raw.strip()
        tm = TABLE_HEADING.match(line)
        if tm:                                       # "8. | FINANCIAL COVENANTS ." (no page number: not a TOC row)
            section, heading = tm.group(1), tm.group(2)
            skip = bool(SKIP_SECTION.search(heading))
            continue
        if not line or " | " in line and HEADING.match(line):   # table of contents rows
            continue
        hm = HEADING.match(line)
        first = hm.group(2).split(". ", 1)[0] if hm else ""
        if hm and not hm.group(2)[:1].islower() and (len(hm.group(2)) < 160 or len(first) < 100):
            # heading alone ("6.10 Adjusted Debt to EBITDAR Ratio.") or heading + clause on one line
            section, heading = hm.group(1), first if len(hm.group(2)) >= 160 else hm.group(2)
            skip = bool(SKIP_SECTION.search(heading[:80]))
            body = hm.group(2)
            # heading on its own line ("6.10 Adjusted Debt to EBITDAR Ratio."): nothing more to read here
            if len(body) < 90 and not COVENANT_VERB.search(body):
                continue
            line = body
        if skip or " | " in line or DEFINITION.match(line):
            continue
        if not COVENANT_VERB.search(line) or NOT_A_TEST.search(line):
            continue
        title = _clause_title(line)
        met = _metric(title) or _metric(heading if len(heading) < 90 else "") or _metric(line[:220])
        if met is None:
            continue
        metric, unit = met
        parsed = _parse_clause(line, unit)
        if parsed is None:
            continue
        bound, status, vals, unit = parsed
        if status == "schedule" and not vals:
            tvals = _table_after(lines, i, unit)
            if tvals:
                status, vals = "stated", sorted(set(tvals), reverse=(bound == "max"))
        key = (section, metric)
        if key in out:
            c = out[key]
            c.thresholds = sorted(set(c.thresholds) | set(vals), reverse=(c.bound == "max"))
            if c.status != "stated" and status == "stated":
                c.status = "stated"
            c.lines.append(i + 1)
            continue
        out[key] = RealCovenant(section=section, metric=metric, bound=bound, status=status, thresholds=vals,
                                unit=unit, quote=line, lines=[i + 1])
    return list(out.values())
