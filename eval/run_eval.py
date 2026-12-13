"""Measure extraction and Q&A accuracy, and runtime. Writes eval/results.json and prints a table.

    python eval/run_eval.py            # rule backends (offline)
    CG_EXTRACTOR=llm CG_QA=llm python eval/run_eval.py   # Claude backends (needs ANTHROPIC_API_KEY)
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from covenantguard.borrowing_base import compute_borrowing_base  # noqa: E402
from covenantguard.covenants import run_all  # noqa: E402
from covenantguard.extract import get_extractor  # noqa: E402
from covenantguard.metrics import LoanBook  # noqa: E402
from covenantguard.qa import QAError, get_qa  # noqa: E402
from covenantguard.synth import generate_all, make_loan_tape, write_csv  # noqa: E402

DATA = ROOT / "data"


def eval_extraction(family: str) -> dict:
    ex = get_extractor()
    folder = DATA / "eval_agreements" / family
    n_gold = n_pred = tp = exact = 0
    field_hits = {"bound": 0, "threshold": 0, "unit": 0, "frequency": 0, "section": 0}
    failures = []
    t0 = time.perf_counter()
    files = sorted(folder.glob("*.txt"))
    for f in files:
        gold = json.loads((folder / f"{f.stem}.labels.json").read_text())
        pred = ex.extract(f.read_text())
        n_gold += len(gold)
        n_pred += len(pred)
        by_metric = {p.metric.value: p for p in pred}
        for g in gold:
            p = by_metric.get(g["metric"])
            if p is None:
                failures.append({"file": f.name, "metric": g["metric"], "error": "missed"})
                continue
            tp += 1
            ok = {
                "bound": p.bound == g["bound"],
                "threshold": abs(p.threshold - g["threshold"]) < 1e-6,
                "unit": p.unit == g["unit"],
                "frequency": p.frequency == g["frequency"],
                "section": p.citation.section == g["section"],
            }
            for k, v in ok.items():
                field_hits[k] += v
            if all(ok.values()):
                exact += 1
            else:
                failures.append({"file": f.name, "metric": g["metric"], "error": [k for k, v in ok.items() if not v]})
        gold_metrics = {g["metric"] for g in gold}
        for p in pred:
            if p.metric.value not in gold_metrics:
                failures.append({"file": f.name, "metric": p.metric.value, "error": "spurious"})
    secs = time.perf_counter() - t0
    return {
        "family": family, "agreements": len(files), "gold_covenants": n_gold, "predicted": n_pred,
        "precision": tp / n_pred if n_pred else 0.0, "recall": tp / n_gold if n_gold else 0.0,
        "exact_match": exact / n_gold if n_gold else 0.0,
        "field_accuracy": {k: v / tp if tp else 0.0 for k, v in field_hits.items()},
        "ms_per_agreement": 1000 * secs / max(1, len(files)), "failures": failures[:30],
    }


def _close(a, b) -> bool:
    try:
        a, b = float(a), float(b)
    except (TypeError, ValueError):
        return False
    return abs(a - b) <= max(0.005 * abs(b), 0.01)


def eval_qa(book: LoanBook) -> dict:
    cases = yaml.safe_load((ROOT / "eval" / "qa_cases.yaml").read_text())
    qa = get_qa(book)
    out = {}
    for split in ("dev", "heldout", "fresh"):
        right, rows = 0, []
        for c in cases:
            gold_rows = book.query(c["gold"])
            gold = gold_rows[0][0] if c["kind"] == "number" else [r[0] for r in gold_rows][: c.get("k", 5)]
            q = c[split]
            try:
                a = qa.ask(q)
                got = a.value
                if c["kind"] == "number":
                    ok = _close(got, gold)
                else:
                    ok = isinstance(got, list) and list(got)[: c.get("k", 5)] == gold
            except QAError as e:
                got, ok = f"refused: {e}"[:60], False
            except Exception as e:  # noqa: BLE001
                got, ok = f"error: {e}"[:60], False
            right += ok
            rows.append({"id": c["id"], "question": q, "ok": bool(ok), "got": got if ok else str(got)[:80],
                         "gold": gold if c["kind"] == "list" else round(float(gold or 0), 4)})
        out[split] = {"questions": len(cases), "correct": right, "accuracy": right / len(cases), "cases": rows}
    return out


def eval_runtime() -> dict:
    """Covenant run + borrowing base on a 100,000-loan tape."""
    tmp = ROOT / "eval" / ".big"
    tmp.mkdir(exist_ok=True)
    write_csv(make_loan_tape(n_loans=100_000, n_obligors=8000, seed=11), tmp / "loan_tape.csv")
    (tmp / "financials.csv").write_text((DATA / "financials.csv").read_text())
    t0 = time.perf_counter()
    book = LoanBook.from_dir(tmp)
    load_s = time.perf_counter() - t0
    covs = get_extractor().extract((DATA / "agreements" / "demo_facility.txt").read_text())
    t1 = time.perf_counter()
    run_all(book, covs)
    cov_s = time.perf_counter() - t1
    t2 = time.perf_counter()
    rep = compute_borrowing_base(book)
    bb_s = time.perf_counter() - t2
    return {"loans": 100_000, "load_s": round(load_s, 2), "covenant_tests_s": round(cov_s, 3),
            "borrowing_base_s": round(bb_s, 2), "pool_receivables": rep.pool_count}


def main() -> None:
    if not (DATA / "eval_agreements").exists():
        generate_all(DATA)
    res = {
        "backends": {"extractor": os.environ.get("CG_EXTRACTOR", "rules"), "qa": os.environ.get("CG_QA", "rules")},
        "extraction": [eval_extraction("dev"), eval_extraction("heldout")],
        "qa": eval_qa(LoanBook.from_dir(DATA)),
        "runtime": eval_runtime(),
    }
    (ROOT / "eval" / "results.json").write_text(json.dumps(res, indent=2, default=str))

    print("\nCOVENANT EXTRACTION")
    print(f"{'set':<9}{'agreements':>11}{'covenants':>11}{'precision':>11}{'recall':>9}{'exact':>8}{'ms/doc':>9}")
    for e in res["extraction"]:
        print(f"{e['family']:<9}{e['agreements']:>11}{e['gold_covenants']:>11}{e['precision']:>11.1%}"
              f"{e['recall']:>9.1%}{e['exact_match']:>8.1%}{e['ms_per_agreement']:>9.1f}")
    print("\nLOAN-BOOK Q&A")
    for split, r in res["qa"].items():
        print(f"{split:<9}{r['correct']}/{r['questions']} = {r['accuracy']:.1%}")
        for c in r["cases"]:
            if not c["ok"]:
                print(f"   x {c['id']:<20} {c['question'][:60]:<60} got={c['got']}")
    rt = res["runtime"]
    print(f"\nRUNTIME on {rt['loans']:,} loans: load {rt['load_s']}s, covenant tests {rt['covenant_tests_s']}s, "
          f"borrowing base {rt['borrowing_base_s']}s")


if __name__ == "__main__":
    main()
