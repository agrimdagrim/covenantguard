"""Ask questions about the loan book in plain English and get sourced answers.

Every answer carries the SQL that produced it and the loan_ids behind it, so an analyst
can check the number instead of trusting it.

Two backends:
* ``RuleQA`` - offline. Parses filters (industry, state, obligor, status, days past due,
  maturity window) and the measure asked for (balance, count, rate, top-N, breakdown),
  then builds parameterised SQL.
* ``LLMQA``  - Claude writes the SQL from the schema. The SQL is checked to be a single
  read-only SELECT before it runs.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

from .metrics import TAPE_SCHEMA, LoanBook

STATE_NAMES = {"california": "CA", "texas": "TX", "florida": "FL", "new york": "NY", "illinois": "IL",
               "georgia": "GA", "ohio": "OH", "north carolina": "NC", "arizona": "AZ", "washington": "WA",
               "colorado": "CO", "new jersey": "NJ", "pennsylvania": "PA", "michigan": "MI", "tennessee": "TN"}

INDUSTRY_ALIASES = {
    "Healthcare Services": ["healthcare", "health care", "medical", "clinics"],
    "Construction": ["construction", "builders", "contractors"],
    "Retail Trade": ["retail"],
    "Transportation & Logistics": ["transportation", "logistics", "trucking", "freight"],
    "Professional Services": ["professional services"],
    "Manufacturing": ["manufacturing", "manufacturers"],
    "Hospitality": ["hospitality", "hotels", "restaurants"],
    "Wholesale Trade": ["wholesale"],
    "Agriculture": ["agriculture", "agricultural", "farms", "farming"],
    "Technology": ["technology", "tech"],
    "Real Estate Services": ["real estate"],
    "Education": ["education", "schools"],
}

WORD_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
            "nine": 9, "ten": 10, "twelve": 12, "fifteen": 15, "twenty": 20}


@dataclass
class Answer:
    question: str
    text: str
    sql: str
    value: float | list | None = None
    rows: list[dict] = field(default_factory=list)
    row_ids: list[str] = field(default_factory=list)
    row_count: int = 0
    backend: str = "rules"

    def to_dict(self) -> dict:
        return {"question": self.question, "answer": self.text, "sql": self.sql, "value": self.value,
                "rows": self.rows[:20], "row_ids": self.row_ids[:25], "row_count": self.row_count,
                "backend": self.backend}


class QAError(Exception):
    pass


# --------------------------------------------------------------------------- rule backend

def _num(s: str) -> int:
    return WORD_NUM.get(s.lower(), None) or int(s)


class RuleQA:
    name = "rules"

    def __init__(self, book: LoanBook):
        self.book = book
        self.industries = [r[0] for r in book.query("SELECT DISTINCT industry FROM loan_tape")]
        self.states = [r[0] for r in book.query("SELECT DISTINCT state FROM loan_tape")]
        self.obligors = sorted((r[0] for r in book.query("SELECT DISTINCT obligor FROM loan_tape")), key=len, reverse=True)

    # ---- filters -------------------------------------------------------------
    def _filters(self, q: str) -> tuple[list[str], list, list[str]]:
        where, params, labels = [], [], []
        ql = q.lower()

        for ob in self.obligors:
            core = re.sub(r"\s+(llc|inc\.|group|holdings|co\.)$", "", ob.lower())
            if ob.lower() in ql or core in ql:
                where.append("obligor = ?"); params.append(ob); labels.append(ob)
                break

        for ind in self.industries:
            names = [ind.lower(), ind.lower().replace(" & ", " and ")] + INDUSTRY_ALIASES.get(ind, [])
            if any(re.search(rf"\b{re.escape(n)}\b", ql) for n in names):
                # an obligor name like "Silverline Builders" is not an industry filter
                if not (labels and any(n in labels[0].lower() for n in names)):
                    where.append("industry = ?"); params.append(ind); labels.append(ind)
                    break

        state = None
        for st in self.states:  # two-letter codes, written in capitals
            if re.search(rf"(?<![A-Za-z]){st}(?![A-Za-z])", q):
                state = st
                break
        if state is None:
            for name, st in STATE_NAMES.items():
                if re.search(rf"\b{name}\b", ql) and st in self.states:
                    state = st
                    break
        if state:
            where.append("state = ?"); params.append(state); labels.append(state)

        m = re.search(r"(?:more than|over|greater than|above|>|at least|exceeding)\s*(\d+)\s*(?:\+\s*)?(?:days|dpd)", ql) \
            or re.search(r"(\d+)\s*(?:\+|or more)?\s*(?:days past due|dpd|days late|days delinquent|days)", ql)
        if m:
            n = int(m.group(1))
            op = ">=" if re.search(r"at least|\+|or more", m.group(0)) else ">"
            where.append(f"days_past_due {op} ?"); params.append(n); labels.append(f"DPD {op} {n}")
        elif re.search(r"\bdefault(?:ed)?\b|in default", ql):
            where.append("status = 'Defaulted'"); labels.append("defaulted")
        elif re.search(r"\bdelinquent\b|\blate\b|past due", ql) and "rate" not in ql and "ratio" not in ql:
            where.append("days_past_due > 0"); labels.append("past due")
        elif re.search(r"\bcurrent\b(?! balance)", ql):
            where.append("status = 'Current'"); labels.append("current")

        m = re.search(r"(?:matur\w*|run(?:ning)? off|roll(?:ing)? off|com(?:e|ing) due|expir\w*)\s+(?:in|within|over)\s+"
                      r"(?:the\s+)?(?:next\s+)?(\d+|\w+)\s+months?", ql)
        if m:
            n = _num(m.group(1))
            where.append(f"maturity_date <= DATE '{self.book.as_of}' + INTERVAL {int(n)} MONTH")
            labels.append(f"maturing within {n} months")
        return where, params, labels

    # ---- main ------------------------------------------------------------------
    def ask(self, question: str) -> Answer:
        q = question.strip()
        ql = q.lower()
        where, params, labels = self._filters(q)
        w = " AND ".join(["1=1"] + where)
        scope = f" ({', '.join(labels)})" if labels else ""

        # breakdowns
        m = re.search(r"\b(?:by|per|across|split by|breakdown by|broken down by)\s+(industry|industries|sector|state|states|obligor|status)", ql) \
            or re.search(r"\b(?:which|rank)\s+(industries|states|sectors)\b", ql)
        if m:
            dim = {"industries": "industry", "sector": "industry", "sectors": "industry", "states": "state"}.get(m.group(1), m.group(1))
            sql = (f"SELECT {dim}, count(*) AS loans, round(sum(current_balance), 2) AS balance, "
                   f"round(100.0 * sum(current_balance) / (SELECT sum(current_balance) FROM pool WHERE {w}), 2) AS pct "
                   f"FROM pool WHERE {w} GROUP BY {dim} ORDER BY balance DESC")
            rows = self.book.query_dicts(sql, params + params)
            top = ", ".join(f"{r[dim]} {r['pct']}%" for r in rows[:3])
            return self._ans(q, f"Pool balance by {dim}{scope}. Largest: {top}.", sql, params + params,
                             value=[r[dim] for r in rows], rows=rows, w=w, p=params)

        # top N obligors / largest loans
        m = re.search(r"\b(\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s+(?:top|largest|biggest)\s+"
                      r"(obligors|borrowers|exposures|loans|receivables)", ql) \
            or re.search(r"(?:top|largest|biggest)\s+(\d+|\w+)?\s*(obligors|borrowers|exposures|loans|receivables)", ql) \
            or re.search(r"(largest|biggest)\s+(obligor|borrower|exposure|loan|receivable)\b", ql) \
            or re.search(r"\b(\d+|one|two|three|four|five|six|seven|eight|nine|ten|single)?\s*(obligors?|borrowers?|loans?|receivables?)\b"
                         r".*\b(?:most|biggest|largest|highest)\b", ql)
        if m and not re.search(r"\b(by|per|across|split by)\s+(industry|industries|state|states)\b", ql):
            raw_n = m.group(1)
            raw_n = "1" if raw_n in (None, "single") or (raw_n and raw_n.lower() in ("largest", "biggest")) else raw_n
            n = _num(raw_n) if raw_n and (raw_n.isdigit() or raw_n.lower() in WORD_NUM) else 1
            kind = m.group(2)
            if raw_n and not (raw_n.isdigit() or raw_n.lower() in WORD_NUM):
                n = 1 if not kind.endswith("s") else n
            if kind.startswith(("loan", "receivable")):
                sql = (f"SELECT loan_id, obligor, current_balance, days_past_due FROM pool WHERE {w} "
                       f"ORDER BY current_balance DESC LIMIT {n}")
                rows = self.book.query_dicts(sql, params)
                txt = "; ".join(f"{r['loan_id']} ({r['obligor']}) ${r['current_balance']:,.0f}" for r in rows)
                return self._ans(q, f"Largest {n} receivable{'s' if n > 1 else ''}{scope}: {txt}.", sql, params,
                                 value=[r["loan_id"] for r in rows], rows=rows, w=w, p=params,
                                 ids=[r["loan_id"] for r in rows])
            sql = (f"SELECT obligor, count(*) AS loans, round(sum(current_balance), 2) AS balance, "
                   f"round(100.0 * sum(current_balance) / (SELECT sum(current_balance) FROM pool), 2) AS pct_of_pool "
                   f"FROM pool WHERE {w} GROUP BY obligor ORDER BY balance DESC LIMIT {n}")
            rows = self.book.query_dicts(sql, params)
            txt = "; ".join(f"{r['obligor']} ${r['balance']:,.0f} ({r['pct_of_pool']}%)" for r in rows)
            names = [r["obligor"] for r in rows]
            idw = f"{w} AND obligor IN ({', '.join('?' for _ in names)})"
            return self._ans(q, f"Top {n} obligor{'s' if n > 1 else ''}{scope}: {txt}.", sql, params,
                             value=names, rows=rows, w=idw, p=params + names)

        # delinquency rate
        if re.search(r"delinquen\w*\s+(rate|ratio|percent\w*)|(rate|ratio|share|percent\w*|%|fraction)\b.*(delinquen|past due|late)"
                     r"|(delinquen\w*|past due).*\b(rate|ratio|percent\w*|share|fraction)\b", ql):
            thr = 30
            m2 = re.search(r"(\d+)\s*\+?\s*(?:days?|dpd)", ql)
            if m2:
                thr = int(m2.group(1))
            base_where = [c for c in where if not c.startswith("days_past_due")]
            base_params = [p for c, p in zip([c for c in where if "?" in c], params) if not c.startswith("days_past_due")]
            bw = " AND ".join(["1=1"] + base_where)
            sql = (f"SELECT round(100.0 * sum(CASE WHEN days_past_due > {thr} THEN current_balance ELSE 0 END) "
                   f"/ sum(current_balance), 2) AS delinquency_pct FROM pool WHERE {bw}")
            v = self.book.query(sql, base_params)[0][0]
            return self._ans(q, f"{v:.2f}% of pool balance is more than {thr} days past due{scope}.", sql,
                             base_params, value=v, w=bw + f" AND days_past_due > {thr}", p=base_params)

        # weighted average rate
        if re.search(r"(weighted|wa|average|avg)\b.*\b(rate|coupon|yield)\b|\bwac\b|\bcoupon\b", ql):
            sql = (f"SELECT round(100.0 * sum(interest_rate * current_balance) / sum(current_balance), 3) AS wa_rate_pct "
                   f"FROM pool WHERE {w}")
            v = self.book.query(sql, params)[0][0]
            return self._ans(q, f"Balance-weighted average interest rate{scope}: {v:.2f}%.", sql, params, value=v, w=w, p=params)

        # average loan size
        if re.search(r"\b(average|mean|avg)\b.*\b(loan|balance|receivable|ticket|size|exposure)\b", ql):
            sql = f"SELECT round(avg(current_balance), 2) AS avg_balance FROM pool WHERE {w}"
            v = self.book.query(sql, params)[0][0]
            return self._ans(q, f"Average outstanding balance per receivable{scope}: ${v:,.0f}.", sql, params, value=v, w=w, p=params)

        # share / percentage of pool
        if re.search(r"(what share|what percent\w*|what %|how much of the (pool|book)|%\s*of the (pool|book)|percent\w* of the (pool|book)"
                     r"|share of (the )?(pool|book)|as a percent\w* of|percent of the|share of pool|concentrat)", ql) and where:
            sql = (f"SELECT round(100.0 * (SELECT sum(current_balance) FROM pool WHERE {w}) / "
                   f"(SELECT sum(current_balance) FROM pool), 2) AS pct_of_pool")
            v = self.book.query(sql, params)[0][0]
            return self._ans(q, f"{v:.2f}% of pool balance{scope}.", sql, params, value=v, w=w, p=params)

        # counts
        if re.search(r"how many|number of|count", ql):
            sql = f"SELECT count(*) AS loans, round(sum(current_balance), 2) AS balance FROM pool WHERE {w}"
            n, bal = self.book.query(sql, params)[0]
            return self._ans(q, f"{n:,} receivables{scope}, with ${(bal or 0):,.0f} outstanding.", sql, params,
                             value=float(n), w=w, p=params)

        # balances / exposure
        if re.search(r"balance|exposure|outstanding|how much|total|size|amount|owe", ql):
            sql = f"SELECT round(sum(current_balance), 2) AS balance, count(*) AS loans FROM pool WHERE {w}"
            bal, n = self.book.query(sql, params)[0]
            return self._ans(q, f"${(bal or 0):,.0f} outstanding across {n:,} receivables{scope}.", sql, params,
                             value=float(bal or 0), w=w, p=params)

        # filters but no explicit measure: describe the matching slice
        if where:
            sql = f"SELECT count(*) AS loans, round(sum(current_balance), 2) AS balance FROM pool WHERE {w}"
            n, bal = self.book.query(sql, params)[0]
            return self._ans(q, f"{n:,} receivables{scope}, with ${(bal or 0):,.0f} outstanding.", sql, params,
                             value=float(n), w=w, p=params)

        raise QAError("I can answer questions about balances, counts, delinquency, concentrations, rates and "
                      "maturities. Try: 'top 5 obligors', 'exposure to Construction', 'delinquency rate in TX'.")

    def _ans(self, q, text, sql, params, value=None, rows=None, w="1=1", p=None, ids=None) -> Answer:
        if ids is None:
            idrows = self.book.query(f"SELECT loan_id FROM pool WHERE {w} ORDER BY current_balance DESC", p or [])
            ids, count = [r[0] for r in idrows[:25]], len(idrows)
        else:
            count = len(ids)
        return Answer(question=q, text=text, sql=_inline(sql, params), value=value, rows=rows or [],
                      row_ids=ids, row_count=count, backend="rules")


def _inline(sql: str, params: list) -> str:
    """Render parameters into the SQL for display only (never executed)."""
    out = sql
    for p in params:
        out = out.replace("?", repr(p) if isinstance(p, str) else str(p), 1)
    return out.replace("WHERE 1=1 AND ", "WHERE ").replace(" WHERE 1=1", "")


# --------------------------------------------------------------------------- LLM backend

FORBIDDEN = re.compile(r"\b(insert|update|delete|drop|alter|create|attach|detach|copy|export|import|pragma|"
                       r"install|load|call|set|checkpoint)\b", re.I)


def check_sql(sql: str) -> str:
    s = sql.strip().rstrip(";").strip()
    if ";" in s:
        raise QAError("Only a single statement is allowed.")
    if not re.match(r"^(select|with)\b", s, re.I):
        raise QAError("Only SELECT queries are allowed.")
    if FORBIDDEN.search(s):
        raise QAError("Query contains a forbidden keyword.")
    if not re.search(r"\blimit\b", s, re.I):
        s += " LIMIT 200"
    return s


LLM_PROMPT = """Write one DuckDB SQL query that answers the question about a private credit loan book.
Use the view `pool` (active receivables, same columns as loan_tape) unless the question needs matured loans.
Return only SQL, no prose. Today is {as_of}.

Schema:
{schema}

Question: {question}"""


class LLMQA:
    name = "llm"

    def __init__(self, book: LoanBook, model: str | None = None):
        import anthropic

        self.book = book
        self.client = anthropic.Anthropic()
        self.model = model or os.environ.get("CG_MODEL", "claude-sonnet-5-5")

    def ask(self, question: str) -> Answer:
        resp = self.client.messages.create(
            model=self.model, max_tokens=600,
            messages=[{"role": "user", "content": LLM_PROMPT.format(as_of=self.book.as_of, schema=TAPE_SCHEMA,
                                                                     question=question)}])
        sql = resp.content[0].text.strip().strip("`")
        sql = re.sub(r"^sql\s*", "", sql, flags=re.I)
        sql = check_sql(sql)
        rows = self.book.query_dicts(sql)
        value = list(rows[0].values())[0] if len(rows) == 1 and len(rows[0]) <= 2 else [list(r.values())[0] for r in rows]
        text = f"{rows[0]}" if len(rows) == 1 else f"{len(rows)} rows returned."
        ids = [r["loan_id"] for r in rows if "loan_id" in r][:25]
        return Answer(question=question, text=text, sql=sql, value=value, rows=rows, row_ids=ids,
                      row_count=len(rows), backend="llm")


def get_qa(book: LoanBook, kind: str | None = None):
    kind = kind or os.environ.get("CG_QA", "rules")
    return LLMQA(book) if kind == "llm" else RuleQA(book)
