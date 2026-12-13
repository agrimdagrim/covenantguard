"""Slack messages: covenant breach alerts and sourced Q&A replies, as Block Kit."""

from __future__ import annotations

import json
import os
import re

import httpx

from .borrowing_base import BorrowingBaseReport
from .qa import Answer
from .schema import CovenantResult, format_value


def _clip(s: str, n: int = 2900) -> str:
    return s if len(s) <= n else s[: n - 3] + "..."


def covenant_blocks(results: list[CovenantResult], facility: str, watch_pct: float = 10.0) -> list[dict]:
    breached = [r for r in results if not r.passed]
    watch = [r for r in results if r.passed and r.headroom_pct < watch_pct]
    head = (f":rotating_light: {len(breached)} covenant breach{'es' if len(breached) != 1 else ''}"
            if breached else ":white_check_mark: All covenants in compliance")
    blocks: list[dict] = [
        {"type": "header", "text": {"type": "plain_text", "text": _clip(head, 150)}},
        {"type": "context", "elements": [{"type": "mrkdwn", "text": f"*{facility}*"}]},
    ]
    for r in breached + watch:
        c = r.covenant
        tag = "BREACH" if not r.passed else "WATCH"
        sign = "≤" if c.bound == "max" else "≥"
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": _clip(
            f"*{tag} - {c.metric.value.replace('_', ' ').title()}*\n"
            f"Actual *{format_value(r.actual, c.unit)}* vs. limit {sign} {format_value(c.threshold, c.unit)} "
            f"({r.headroom_pct:+.1f}% headroom)\n{r.detail}")}})
        clause = re.sub(r"^Section\s+\S+\s+", "", c.citation.text)
        cite = f"> _Section {c.citation.section}:_ {clause[:400]}"
        src = f"`{r.source.sql[:250]}`" + (f"\n{r.source.row_count} loan-tape rows, e.g. {', '.join(r.source.row_ids[:5])}"
                                          if r.source.row_ids else "")
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": _clip(cite + "\n" + src)}]})
    ok = [r for r in results if r.passed and r.headroom_pct >= watch_pct]
    if ok:
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": "Passing: " + ", ".join(
            f"{r.covenant.metric.value.replace('_', ' ')} ({r.headroom_pct:.0f}% headroom)" for r in ok)}]})
    return blocks


def answer_blocks(a: Answer) -> list[dict]:
    blocks = [
        {"type": "section", "text": {"type": "mrkdwn", "text": _clip(f"*{a.text}*")}},
        {"type": "context", "elements": [{"type": "mrkdwn", "text": _clip(f"Source query:\n```{a.sql}```")}]},
    ]
    if a.row_ids:
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": _clip(
            f"{a.row_count} loan-tape rows. Largest: {', '.join(a.row_ids[:8])}")}]})
    return blocks


def borrowing_base_blocks(r: BorrowingBaseReport) -> list[dict]:
    status = ":white_check_mark: In compliance" if r.in_compliance else ":rotating_light: Borrowing base deficiency"
    lines = "\n".join(f"• {r.rule_descriptions[k]}: ${v:,.0f}" for k, v in r.ineligible_by_rule.items() if v)
    excess = "\n".join(f"• Excess over {e.kind} limit ({e.name}): ${e.excess:,.0f}" for e in r.excess_by_limit)
    return [
        {"type": "header", "text": {"type": "plain_text", "text": "Borrowing base (draft)"}},
        {"type": "section", "text": {"type": "mrkdwn", "text": _clip(
            f"{status}\nPool ${r.pool_balance:,.0f} → eligible ${r.eligible_pool:,.0f} × {r.advance_rate:.0%} = "
            f"*${r.borrowing_base:,.0f}*\nAdvances outstanding ${r.advances_outstanding:,.0f} · "
            f"availability *${r.availability:,.0f}*")}},
        {"type": "context", "elements": [{"type": "mrkdwn", "text": _clip("Exclusions:\n" + lines + ("\n" + excess if excess else ""))}]},
    ]


def post_webhook(blocks: list[dict], text: str, webhook_url: str | None = None) -> bool:
    """Post to a Slack incoming webhook. Without a URL, print the payload (dry run)."""
    url = webhook_url or os.environ.get("SLACK_WEBHOOK_URL")
    payload = {"text": text, "blocks": blocks}
    if not url:
        print(json.dumps(payload, indent=2))
        return False
    httpx.post(url, json=payload, timeout=10).raise_for_status()
    return True
