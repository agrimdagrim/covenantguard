"""Synthetic data: a receivables loan tape, borrower financials, and credit agreements.

Real credit agreements and loan tapes are confidential, so the repo ships a generator.
Agreements are written from two separate families of clause templates:

* ``dev``      - wording the rule-based extractor was developed against
* ``heldout``  - wording written separately and used only by ``eval/`` to measure
                 how well extraction generalises to phrasing it has not seen

Each agreement comes with a ground-truth label file so extraction can be scored.
"""

from __future__ import annotations

import csv
import json
import random
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import accumulate
from pathlib import Path

INDUSTRIES = [
    "Healthcare Services", "Construction", "Retail Trade", "Transportation & Logistics",
    "Professional Services", "Manufacturing", "Hospitality", "Wholesale Trade",
    "Agriculture", "Technology", "Real Estate Services", "Education",
]
STATES = ["CA", "TX", "FL", "NY", "IL", "GA", "OH", "NC", "AZ", "WA", "CO", "NJ", "PA", "MI", "TN"]
NAME_A = ["Summit", "Harbor", "Pioneer", "Granite", "Cedar", "Atlas", "Beacon", "Keystone", "Redwood",
          "Liberty", "Silverline", "Northstar", "Bluewater", "Ironbridge", "Meridian", "Oakmont"]
NAME_B = ["Logistics", "Dental", "Builders", "Foods", "Medical", "Supply", "Freight", "Clinics",
          "Fabrication", "Hospitality", "Partners", "Systems", "Distributors", "Farms", "Labs"]
NAME_C = ["LLC", "Inc.", "Group", "Holdings", "Co."]

AS_OF = date(2026, 11, 30)


# --------------------------------------------------------------------------- loan tape

def make_loan_tape(n_loans: int = 2000, n_obligors: int = 420, seed: int = 7) -> list[dict]:
    rng = random.Random(seed)
    obligors = []
    used = set()
    combos = len(NAME_A) * len(NAME_B) * len(NAME_C)
    while len(obligors) < n_obligors:
        name = f"{rng.choice(NAME_A)} {rng.choice(NAME_B)} {rng.choice(NAME_C)}"
        if len(obligors) >= 0.8 * combos:  # large tapes: number the names so they stay unique
            name = f"{name} {len(obligors)}"
        if name in used:
            continue
        used.add(name)
        obligors.append({
            "name": name,
            "industry": rng.choice(INDUSTRIES),
            "state": rng.choice(STATES),
            # skewed exposure: a few large obligors, a long tail
            "weight": 1.0 / (len(obligors) + 6) ** 0.55,
        })
    # one deliberately large obligor so concentration tests have something to find
    obligors[0]["weight"] *= 8.0
    obligors[0]["industry"] = "Construction"

    cum = list(accumulate(o["weight"] for o in obligors))
    rows = []
    for i in range(n_loans):
        ob = rng.choices(obligors, cum_weights=cum, k=1)[0]
        orig = AS_OF - timedelta(days=rng.randint(30, 1400))
        term_m = rng.choice([12, 24, 36, 48, 60, 72, 84])
        maturity = orig + timedelta(days=int(term_m * 30.44))
        original = round(rng.lognormvariate(11.6, 0.7), 2)  # median ~ $110k
        amort = max(0.0, min(0.95, (AS_OF - orig).days / (term_m * 30.44)))
        current = round(original * (1 - amort * rng.uniform(0.6, 1.0)), 2)
        r = rng.random()
        if r < 0.86:
            dpd = 0
        elif r < 0.93:
            dpd = rng.randint(1, 29)
        elif r < 0.965:
            dpd = rng.randint(30, 59)
        elif r < 0.985:
            dpd = rng.randint(60, 89)
        else:
            dpd = rng.randint(90, 240)
        status = "Defaulted" if dpd >= 90 else ("Matured" if maturity < AS_OF else "Current" if dpd == 0 else "Delinquent")
        if status == "Matured":
            current = 0.0
        rows.append({
            "loan_id": f"L{100000 + i}",
            "obligor": ob["name"],
            "industry": ob["industry"],
            "state": ob["state"],
            "origination_date": orig.isoformat(),
            "maturity_date": maturity.isoformat(),
            "original_balance": original,
            "current_balance": current,
            "interest_rate": round(rng.uniform(0.085, 0.215), 4),
            "days_past_due": dpd,
            "status": status,
        })
    return rows


def make_financials(seed: int = 7) -> list[dict]:
    """Eight quarters of borrower financials. Leverage drifts up so the latest quarter
    breaches a 3.50x covenant: that is the demo story."""
    rng = random.Random(seed)
    out = []
    q_end = [date(2024, 12, 31), date(2025, 3, 31), date(2025, 6, 30), date(2025, 9, 30),
             date(2025, 12, 31), date(2026, 3, 31), date(2026, 6, 30), date(2026, 9, 30)]
    ebitda = 9_400_000.0
    debt = 27_000_000.0
    for i, d in enumerate(q_end):
        ebitda *= rng.uniform(0.975, 1.005) if i < 5 else rng.uniform(0.95, 0.97)
        debt *= rng.uniform(1.0, 1.02) if i < 5 else rng.uniform(1.025, 1.04)
        out.append({
            "quarter_end": d.isoformat(),
            "ttm_ebitda": round(ebitda, 0),
            "total_debt": round(debt, 0),
            "ttm_interest_expense": round(debt * rng.uniform(0.104, 0.112), 0),
            "unrestricted_cash": round(rng.uniform(5.6e6, 8.4e6) if i < 7 else 6_150_000, 0),
        })
    return out


def write_csv(rows: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


# --------------------------------------------------------------------------- number wording

_ONES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
         "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen",
         "nineteen"]
_TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]


def int_words(n: int) -> str:
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + ("" if n % 10 == 0 else "-" + _ONES[n % 10])
    return str(n)


def ratio_text(x: float, style: int) -> str:
    return [f"{x:.2f} to 1.00", f"{x:.2f}:1.00", f"{x:.2f}x", f"{x:.2f} times", f"{x:.2f} to 1.0"][style % 5]


def pct_text(p: float, style: int) -> str:
    whole = int(p) == p
    if style % 3 == 0:
        return f"{p:.1f}%"
    if style % 3 == 1 and whole:
        return f"{int_words(int(p))} percent ({p:.1f}%)"
    return f"{p:g} percent"


def usd_text(v: int, style: int) -> str:
    m = v / 1_000_000
    if style % 3 == 0:
        return f"${v:,}"
    if style % 3 == 1 and m == int(m):
        return f"{int_words(int(m)).title()} Million Dollars (${v:,})"
    return f"${m:g} million"


# --------------------------------------------------------------------------- clause templates
# placeholders: {sec} section number, {v} the formatted threshold, {freq} the test period phrase

FREQ_PHRASES = {
    "quarterly": ["as of the last day of any fiscal quarter", "as of the end of each Fiscal Quarter",
                  "on each Quarterly Test Date"],
    "monthly": ["as of the last day of any calendar month", "as of each Monthly Reporting Date"],
    "continuous": ["at any time", "at all times"],
}

DEV_TEMPLATES = {
    "total_leverage_ratio": ("max", "ratio", "quarterly", [
        "Section {sec} Total Leverage Ratio. The Borrower shall not permit the Total Leverage Ratio, {freq}, to exceed {v}.",
        "Section {sec} Maximum Leverage. The Borrower will not permit the ratio of Total Debt to Consolidated EBITDA, {freq}, to be greater than {v}.",
    ]),
    "interest_coverage_ratio": ("min", "ratio", "quarterly", [
        "Section {sec} Interest Coverage Ratio. The Borrower shall not permit the Interest Coverage Ratio, {freq}, to be less than {v}.",
        "Section {sec} Minimum Interest Coverage. The Borrower shall maintain an Interest Coverage Ratio, {freq}, of not less than {v}.",
    ]),
    "delinquency_ratio": ("max", "percent", "monthly", [
        "Section {sec} Delinquency Ratio. The Borrower shall not permit the Delinquency Ratio, {freq}, to exceed {v}.",
        "Section {sec} Maximum Delinquencies. The Delinquency Ratio, {freq}, shall not be greater than {v}.",
    ]),
    "obligor_concentration": ("max", "percent", "continuous", [
        "Section {sec} Obligor Concentration. The Borrower shall not permit the aggregate Outstanding Balance of Receivables owing by any single Obligor and its Affiliates, {freq}, to exceed {v} of the aggregate Outstanding Balance of all Receivables.",
        "Section {sec} Single Obligor Limit. {freq_cap}, the Outstanding Balance attributable to any one Obligor shall not exceed {v} of the Pool Balance.",
    ]),
    "industry_concentration": ("max", "percent", "continuous", [
        "Section {sec} Industry Concentration. The Borrower shall not permit the aggregate Outstanding Balance of Receivables owing by Obligors in any single Industry, {freq}, to exceed {v} of the aggregate Outstanding Balance of all Receivables.",
        "Section {sec} Industry Limit. {freq_cap}, Receivables of Obligors in any one Industry shall not exceed {v} of the Pool Balance.",
    ]),
    "minimum_liquidity": ("min", "usd", "continuous", [
        "Section {sec} Minimum Liquidity. The Borrower shall maintain Unrestricted Cash, {freq}, in an amount not less than {v}.",
        "Section {sec} Liquidity. The Borrower shall not permit Unrestricted Cash, {freq}, to be less than {v}.",
    ]),
}

# Written separately, with different verbs, headings and sentence shapes.
HELDOUT_TEMPLATES = {
    "total_leverage_ratio": ("max", "ratio", "quarterly", [
        "Section {sec} Financial Covenant - Leverage. {freq_cap}, the Consolidated Total Leverage Ratio may not be higher than {v}.",
        "Section {sec} Leverage Test. The Borrower agrees that it will keep the Leverage Ratio, measured {freq}, at or below {v}.",
        "Section {sec} Debt to EBITDA. The Borrower covenants that its Total Debt to EBITDA Ratio, measured {freq}, will not exceed {v}.",
    ]),
    "interest_coverage_ratio": ("min", "ratio", "quarterly", [
        "Section {sec} Financial Covenant - Coverage. {freq_cap}, the Interest Coverage Ratio must be at least {v}.",
        "Section {sec} EBITDA to Interest Expense. The Borrower covenants that the ratio of Consolidated EBITDA to Interest Expense, measured {freq}, shall be no lower than {v}.",
    ]),
    "delinquency_ratio": ("max", "percent", "monthly", [
        "Section {sec} Portfolio Performance - Delinquencies. {freq_cap}, the Delinquency Ratio may not be higher than {v}.",
        "Section {sec} Delinquent Receivables. The percentage of the Pool Balance consisting of Delinquent Receivables, measured {freq}, will not exceed {v}.",
    ]),
    "obligor_concentration": ("max", "percent", "continuous", [
        "Section {sec} Concentration Limits - Obligors. No single Obligor may account for more than {v} of the Pool Balance {freq}.",
        "Section {sec} Largest Obligor. {freq_cap}, Receivables owed by the largest Obligor are capped at {v} of the Pool Balance.",
    ]),
    "industry_concentration": ("max", "percent", "continuous", [
        "Section {sec} Concentration Limits - Industries. No single Industry may account for more than {v} of the Pool Balance {freq}.",
        "Section {sec} Sector Exposure. {freq_cap}, exposure to Obligors in any one Industry is capped at {v} of the Pool Balance.",
    ]),
    "minimum_liquidity": ("min", "usd", "continuous", [
        "Section {sec} Cash Requirement. {freq_cap}, the Borrower must hold Unrestricted Cash of at least {v}.",
        "Section {sec} Liquidity Floor. Unrestricted Cash of the Borrower, measured {freq}, shall be no lower than {v}.",
    ]),
}

# Sentences with numbers that are NOT financial covenants; the extractor must ignore them.
DISTRACTORS = [
    "Section {sec} Restricted Payments. The Borrower may make Restricted Payments in an aggregate amount not to exceed {pct} of Consolidated Net Income for such fiscal year.",
    "Section {sec} Advance Rate. The Advance Rate shall be {pct} of the Eligible Pool Balance.",
    "Section {sec} Interest. Advances shall bear interest at Term SOFR plus {pct} per annum.",
    "Section {sec} Notices. All notices shall be delivered within {days} Business Days to the address set forth on Schedule 10.02.",
    "Section {sec} Indebtedness. The Borrower shall not incur Indebtedness in excess of {usd} in the aggregate, other than Permitted Indebtedness.",
    "Section {sec} Reporting. Within 45 days after the end of each fiscal quarter, the Borrower shall deliver a Compliance Certificate.",
    "Section {sec} Defined Terms. \"Delinquent Receivable\" means any Receivable that is more than 30 days past due.",
]

PREAMBLE = (
    "CREDIT AND SECURITY AGREEMENT\n\ndated as of {date}\n\namong\n\n{borrower}, as Borrower,\n\n"
    "THE LENDERS PARTY HERETO\n\nand\n\n{agent}, as Administrative Agent\n\n"
    "ARTICLE VII\nNEGATIVE AND FINANCIAL COVENANTS\n\n"
)

THRESHOLD_RANGES = {
    "total_leverage_ratio": [3.0, 3.25, 3.5, 3.75, 4.0, 4.5],
    "interest_coverage_ratio": [1.75, 2.0, 2.25, 2.5, 3.0],
    "delinquency_ratio": [4.0, 5.0, 6.0, 7.5, 8.0],
    "obligor_concentration": [5.0, 7.5, 8.0, 10.0, 12.0],
    "industry_concentration": [20.0, 25.0, 30.0, 35.0],
    "minimum_liquidity": [2_500_000, 5_000_000, 7_500_000, 10_000_000],
}


@dataclass
class Agreement:
    agreement_id: str
    text: str
    labels: list[dict]


def _fmt(unit: str, value: float, style: int) -> str:
    if unit == "ratio":
        return ratio_text(value, style)
    if unit == "percent":
        return pct_text(value, style)
    return usd_text(int(value), style)


def make_agreement(agreement_id: str, family: str, rng: random.Random,
                   fixed: dict[str, float] | None = None, n_covenants: int | None = None,
                   borrower_name: str | None = None) -> Agreement:
    templates = DEV_TEMPLATES if family == "dev" else HELDOUT_TEMPLATES
    metrics = list(templates)
    if n_covenants is not None:
        metrics = rng.sample(metrics, n_covenants)
    borrower = f"{rng.choice(NAME_A)} Credit Funding {rng.choice(['I', 'II', 'III', 'IV'])} LLC"
    agent = rng.choice(["Northbridge Bank, N.A.", "Coastal Capital Partners LLC", "First Meridian Trust Company"])
    borrower = borrower_name or borrower
    text = PREAMBLE.format(date=f"{rng.choice(['March', 'June', 'August', 'October'])} {rng.randint(1, 28)}, 202{rng.randint(3, 6)}",
                           borrower=borrower, agent=agent)
    labels = []
    sec_no = 1
    clauses: list[tuple[str, dict | None]] = []
    for m in metrics:
        bound, unit, freq, tpls = templates[m]
        value = (fixed or {}).get(m, rng.choice(THRESHOLD_RANGES[m]))
        style = rng.randint(0, 4)
        v = _fmt(unit, value, style)
        fphrase = rng.choice(FREQ_PHRASES[freq])
        clauses.append((rng.choice(tpls), {"metric": m, "bound": bound, "threshold": value, "unit": unit,
                                           "frequency": freq, "v": v, "freq": fphrase}))
    for _ in range(rng.randint(2, 4)):
        clauses.append((rng.choice(DISTRACTORS), None))
    rng.shuffle(clauses)
    for tpl, lab in clauses:
        sec = f"7.{sec_no:02d}"
        sec_no += 1
        if lab is None:
            options = ([80.0, 85.0, 87.5, 90.0] if "Advance Rate" in tpl else
                       [2.5, 2.75, 3.0, 3.25] if "Term SOFR" in tpl else [15.0, 20.0, 25.0, 30.0])
            sentence = tpl.format(sec=sec, pct=f"{rng.choice(options)}%",
                                  days=rng.randint(3, 10), usd=f"${rng.choice([1, 2, 5])},000,000")
        else:
            sentence = tpl.format(sec=sec, v=lab["v"], freq=lab["freq"], freq_cap=lab["freq"][0].upper() + lab["freq"][1:])
            labels.append({k: lab[k] for k in ("metric", "bound", "threshold", "unit", "frequency")} | {"section": sec})
        text += sentence + "\n\n"
    text += "ARTICLE VIII\nEVENTS OF DEFAULT\n\n[Remainder of agreement omitted.]\n"
    return Agreement(agreement_id, text, labels)


DEMO_THRESHOLDS = {
    "total_leverage_ratio": 3.5,
    "interest_coverage_ratio": 2.0,
    "delinquency_ratio": 6.0,
    "obligor_concentration": 8.0,
    "industry_concentration": 25.0,
    "minimum_liquidity": 5_000_000,
}


def generate_all(out_dir: Path, n_loans: int = 2000, n_eval: int = 60, seed: int = 7) -> dict:
    """Write the demo dataset and the dev/heldout agreement sets with labels."""
    out_dir = Path(out_dir)
    write_csv(make_loan_tape(n_loans=n_loans, seed=seed), out_dir / "loan_tape.csv")
    write_csv(make_financials(seed=seed), out_dir / "financials.csv")

    rng = random.Random(seed)
    demo = make_agreement("demo_facility", "dev", rng, fixed=DEMO_THRESHOLDS, borrower_name="Summit Credit Funding II LLC")
    (out_dir / "agreements").mkdir(parents=True, exist_ok=True)
    (out_dir / "agreements" / "demo_facility.txt").write_text(demo.text)
    (out_dir / "agreements" / "demo_facility.labels.json").write_text(json.dumps(demo.labels, indent=2))

    counts = {}
    for family in ("dev", "heldout"):
        fam_dir = out_dir / "eval_agreements" / family
        fam_dir.mkdir(parents=True, exist_ok=True)
        frng = random.Random(f"{seed}-{family}")
        for i in range(n_eval):
            ag = make_agreement(f"{family}_{i:03d}", family, frng, n_covenants=frng.randint(3, 6))
            (fam_dir / f"{ag.agreement_id}.txt").write_text(ag.text)
            (fam_dir / f"{ag.agreement_id}.labels.json").write_text(json.dumps(ag.labels, indent=2))
        counts[family] = n_eval
    return {"loans": n_loans, "agreements": counts}
