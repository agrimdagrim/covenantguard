"""Command line.

    covenantguard generate              write synthetic tape, financials and agreements to ./data
    covenantguard extract  [agreement]  print extracted covenants with citations (synthetic format)
    covenantguard extract-real <file>   extract covenants from a real agreement converted to text
    covenantguard check                 run covenant tests (exit code 1 on breach)
    covenantguard bbase                 print the draft borrowing-base certificate
    covenantguard ask "question"        sourced answer about the loan book
    covenantguard alert                 post covenant alert to Slack (dry run without SLACK_WEBHOOK_URL)
    covenantguard serve                 dashboard + API on :8000
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="covenantguard")
    sub = p.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate"); g.add_argument("--out", default="data"); g.add_argument("--loans", type=int, default=2000)
    e = sub.add_parser("extract"); e.add_argument("path", nargs="?")
    er = sub.add_parser("extract-real"); er.add_argument("path")
    sub.add_parser("check")
    sub.add_parser("bbase")
    a = sub.add_parser("ask"); a.add_argument("question", nargs="+")
    sub.add_parser("alert")
    s = sub.add_parser("serve"); s.add_argument("--port", type=int, default=8000)
    args = p.parse_args(argv)

    if args.cmd == "generate":
        from .synth import generate_all
        print(generate_all(Path(args.out), n_loans=args.loans))
        return 0

    if args.cmd == "extract-real":
        import json as _json
        from .extract_real import extract_real
        print(_json.dumps([c.to_dict() for c in extract_real(Path(args.path).read_text())], indent=2))
        return 0

    if args.cmd == "serve":
        import uvicorn
        uvicorn.run("covenantguard.api:app", host="0.0.0.0", port=args.port)
        return 0

    from .service import Facility
    fac = Facility()

    if args.cmd == "extract":
        from .extract import covenants_to_json, get_extractor
        text = Path(args.path).read_text() if args.path else fac.agreement_text
        print(covenants_to_json(get_extractor().extract(text)))
        return 0

    if args.cmd == "check":
        from .schema import format_value
        res = fac.results()
        for r in res:
            c = r.covenant
            tag = "PASS  " if r.passed else "BREACH"
            print(f"{tag} §{c.citation.section:<5} {c.describe():<42} actual {format_value(r.actual, c.unit):>12}  "
                  f"headroom {r.headroom_pct:+6.1f}%  | {r.detail}")
        return 1 if any(not r.passed for r in res) else 0

    if args.cmd == "bbase":
        from .borrowing_base import certificate_markdown
        print(certificate_markdown(fac.borrowing_base()))
        return 0

    if args.cmd == "ask":
        from .qa import QAError
        try:
            ans = fac.ask(" ".join(args.question))
        except QAError as err:
            print(err)
            return 2
        print(ans.text)
        print(f"\nSQL: {ans.sql}\nRows: {ans.row_count}  e.g. {', '.join(ans.row_ids[:8])}")
        return 0

    if args.cmd == "alert":
        from .alerts import covenant_blocks, post_webhook
        post_webhook(covenant_blocks(fac.results(), fac.rules["facility"]["name"]), "Covenant monitor")
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
