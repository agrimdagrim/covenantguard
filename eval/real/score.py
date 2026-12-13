"""Score extract_real on real SEC EDGAR credit agreements against hand labels.

    python eval/real/score.py dev        # the agreements the extractor was developed on
    python eval/real/score.py heldout    # agreements labelled only after the extractor was frozen

The agreements themselves are public but large, so they are not in the repo: download the URLs in
the label files, convert with eval/real/html2text.py, and put the .txt files in eval/real/text/.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from covenantguard.extract_real import extract_real  # noqa: E402

HERE = Path(__file__).resolve().parent


def same_vals(a: list[float], b: list[float]) -> bool:
    return len(a) == len(b) and all(abs(x - y) <= 1e-6 * max(1, abs(y)) for x, y in zip(sorted(a), sorted(b)))


def score(split: str, text_dir: Path) -> dict:
    labels = json.loads((HERE / f"labels_{split}.json").read_text())
    tot = {"gold": 0, "pred": 0, "found": 0, "bound_ok": 0, "fully_correct": 0, "invented_numbers": 0,
           "stated_gold": 0, "stated_correct": 0}
    per_doc = {}
    for doc, lab in labels.items():
        if doc.startswith("_"):
            continue
        pred = extract_real((text_dir / f"{doc}.txt").read_text())
        gold = lab["covenants"]
        pkey = {(p.section, p.metric): p for p in pred}
        rows, used = [], set()

        def compatible(a: str, b: str) -> bool:
            return a == b or a.startswith(b + ".") or b.startswith(a + ".")

        for g in gold:
            cands = [k for k in pkey if k[1] == g["metric"] and compatible(k[0], g["section"]) and k not in used]
            key = cands[0] if cands else None
            p = pkey.get(key) if key else None
            r = {"section": g["section"], "metric": g["metric"], "gold": f"{g['bound']} {g['status']} {g['thresholds']} {g['unit']}"}
            tot["gold"] += 1
            tot["stated_gold"] += g["status"] == "stated"
            if p is None:
                r["result"] = "MISSED"
            else:
                used.add(key)
                tot["found"] += 1
                bound_ok = p.bound == g["bound"]
                tot["bound_ok"] += bound_ok
                vals_ok = p.status == g["status"] and (g["status"] != "stated" or (same_vals(p.thresholds, g["thresholds"]) and p.unit == g["unit"]))
                if g["status"] != "stated" and p.thresholds:
                    tot["invented_numbers"] += 1
                ok = bound_ok and vals_ok
                tot["fully_correct"] += ok
                tot["stated_correct"] += ok and g["status"] == "stated"
                r["pred"] = f"{p.bound} {p.status} {p.thresholds} {p.unit}"
                r["result"] = "OK" if ok else "WRONG"
            rows.append(r)
        extra = [p for k, p in pkey.items() if k not in used]
        tot["pred"] += len(gold) - sum(r["result"] == "MISSED" for r in rows) + len(extra)
        for p in extra:
            rows.append({"section": p.section, "metric": p.metric, "pred": f"{p.bound} {p.status} {p.thresholds} {p.unit}",
                         "result": "SPURIOUS", "quote": p.quote[:120]})
        per_doc[doc] = rows
    summary = {
        "agreements": len(per_doc),
        "covenants": tot["gold"],
        "recall": tot["found"] / tot["gold"] if tot["gold"] else 0,
        "precision": tot["found"] / tot["pred"] if tot["pred"] else 0,
        "fully_correct": tot["fully_correct"],
        "fully_correct_rate": tot["fully_correct"] / tot["gold"] if tot["gold"] else 0,
        "stated_thresholds": tot["stated_gold"],
        "stated_thresholds_correct": tot["stated_correct"],
        "invented_numbers": tot["invented_numbers"],
    }
    return {"split": split, "summary": summary, "per_doc": per_doc}


if __name__ == "__main__":
    split = sys.argv[1] if len(sys.argv) > 1 else "dev"
    text_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else HERE / "text"
    res = score(split, text_dir)
    for doc, rows in res["per_doc"].items():
        print(f"\n{doc}")
        for r in rows:
            print(f"  {r['result']:<9} §{r['section']:<6} {r['metric']:<28} gold: {r.get('gold', '-'):<38} pred: {r.get('pred', '-')}"
                  + (f"\n            {r['quote']}" if r.get("quote") else ""))
    s = res["summary"]
    print(f"\n{split.upper()}: {s['agreements']} agreements, {s['covenants']} covenants | recall {s['recall']:.0%} | "
          f"precision {s['precision']:.0%} | fully correct {s['fully_correct']}/{s['covenants']} | "
          f"stated thresholds correct {s['stated_thresholds_correct']}/{s['stated_thresholds']} | invented numbers {s['invented_numbers']}")
    (HERE / f"results_{split}.json").write_text(json.dumps(res, indent=2))
