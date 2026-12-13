"""Slack bot (Socket Mode).

    /loanbook <question>   sourced answer about the loan book
    /covenants             covenant test results with clause and SQL citations
    /bbase                 draft borrowing base summary
    @CovenantGuard <question>  same as /loanbook

Needs SLACK_BOT_TOKEN (xoxb-...) and SLACK_APP_TOKEN (xapp-...). See README for the app manifest.
"""

from __future__ import annotations

import os

from .alerts import answer_blocks, borrowing_base_blocks, covenant_blocks
from .qa import QAError
from .service import Facility


def handle_question(fac: Facility, text: str) -> dict:
    text = (text or "").strip()
    if not text:
        return {"text": "Ask me about the loan book, e.g. `/loanbook top 5 obligors`."}
    try:
        a = fac.ask(text)
    except QAError as e:
        return {"text": str(e)}
    return {"text": a.text, "blocks": answer_blocks(a)}


def handle_covenants(fac: Facility) -> dict:
    res = fac.results()
    n = sum(not r.passed for r in res)
    return {"text": f"{n} covenant breaches", "blocks": covenant_blocks(res, fac.rules["facility"]["name"])}


def handle_bbase(fac: Facility) -> dict:
    r = fac.borrowing_base()
    return {"text": f"Borrowing base ${r.borrowing_base:,.0f}", "blocks": borrowing_base_blocks(r)}


def build_app(fac: Facility | None = None):
    from slack_bolt import App

    fac = fac or Facility()
    app = App(token=os.environ["SLACK_BOT_TOKEN"])

    @app.command("/loanbook")
    def _loanbook(ack, command, respond):
        ack()
        respond(**handle_question(fac, command.get("text", "")), response_type="in_channel")

    @app.command("/covenants")
    def _covenants(ack, respond):
        ack()
        respond(**handle_covenants(fac), response_type="in_channel")

    @app.command("/bbase")
    def _bbase(ack, respond):
        ack()
        respond(**handle_bbase(fac), response_type="in_channel")

    @app.event("app_mention")
    def _mention(event, say):
        text = " ".join(w for w in event.get("text", "").split() if not w.startswith("<@"))
        say(**handle_question(fac, text), thread_ts=event.get("ts"))

    return app


def main() -> None:
    from slack_bolt.adapter.socket_mode import SocketModeHandler

    SocketModeHandler(build_app(), os.environ["SLACK_APP_TOKEN"]).start()


if __name__ == "__main__":
    main()
