"""Covenant extraction from credit agreement text.

Two backends share one output type (`Covenant`, with a `ClauseCitation`):

* ``RuleExtractor`` - deterministic, offline, no API key. Default.
* ``LLMExtractor``  - Claude with a strict tool schema. Every covenant it returns must
  quote text that exists verbatim in the agreement; anything it cannot ground is dropped,
  so the model cannot invent a covenant.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass

from .schema import ClauseCitation, Covenant, Metric

# --------------------------------------------------------------------------- sections

SECTION_RE = re.compile(r"Section\s+(\d+\.\d+)\s+(.*?)(?=\n\s*\n|\Z)", re.S)


@dataclass
class Section:
    number: str
    text: str
    start: int
    end: int


def split_sections(text: str) -> list[Section]:
    return [Section(m.group(1), m.group(0).strip(), m.start(), m.start() + len(m.group(0).strip()))
            for m in SECTION_RE.finditer(text)]


# --------------------------------------------------------------------------- rules

METRIC_KEYWORDS: dict[Metric, list[str]] = {
    Metric.TOTAL_LEVERAGE: [r"leverage", r"total debt to (?:consolidated )?ebitda", r"debt to ebitda"],
    Metric.INTEREST_COVERAGE: [r"interest coverage", r"ebitda to interest", r"fixed charge coverage"],
    Metric.DELINQUENCY: [r"delinquen"],
    Metric.OBLIGOR_CONCENTRATION: [r"\bobligor\b(?!s in)"],
    Metric.INDUSTRY_CONCENTRATION: [r"\bindustry\b", r"\bsector\b"],
    Metric.MIN_LIQUIDITY: [r"liquidity", r"unrestricted cash"],
}

EXPECTED_UNIT = {
    Metric.TOTAL_LEVERAGE: "ratio",
    Metric.INTEREST_COVERAGE: "ratio",
    Metric.DELINQUENCY: "percent",
    Metric.OBLIGOR_CONCENTRATION: "percent",
    Metric.INDUSTRY_CONCENTRATION: "percent",
    Metric.MIN_LIQUIDITY: "usd",
}

DEFAULT_FREQ = {
    Metric.TOTAL_LEVERAGE: "quarterly",
    Metric.INTEREST_COVERAGE: "quarterly",
    Metric.DELINQUENCY: "monthly",
    Metric.OBLIGOR_CONCENTRATION: "continuous",
    Metric.INDUSTRY_CONCENTRATION: "continuous",
    Metric.MIN_LIQUIDITY: "continuous",
}

# A threshold must sit right after one of these phrases for the clause to count as a covenant.
MAX_PHRASES = [r"to exceed", r"will not exceed", r"shall not exceed", r"not exceed", r"greater than",
               r"more than", r"higher than", r"at or below", r"capped at", r"no higher than", r"not more than"]
MIN_PHRASES = [r"less than", r"at least", r"no lower than", r"not lower than", r"at or above", r"no less than"]

NUM = r"(\d[\d,]*(?:\.\d+)?)"
RATIO_RE = re.compile(NUM + r"\s*(?:to\s*1(?:\.0+)?|:\s*1(?:\.0+)?|x\b|times\b)", re.I)
PCT_RE = re.compile(NUM + r"\s*(?:%|percent\b)", re.I)
USD_RE = re.compile(r"\$\s?" + NUM + r"(\s*million)?", re.I)

PARSERS = {"ratio": RATIO_RE, "percent": PCT_RE, "usd": USD_RE}


def _to_float(raw: str) -> float:
    return float(raw.replace(",", ""))


def _parse_value(unit: str, m: re.Match) -> float:
    v = _to_float(m.group(1))
    if unit == "usd" and m.group(2):
        v *= 1_000_000
    return v


def _frequency(text: str, metric: Metric) -> str:
    t = text.lower()
    if "quarter" in t:
        return "quarterly"
    if "month" in t:
        return "monthly"
    if "at any time" in t or "at all times" in t:
        return "continuous"
    return DEFAULT_FREQ[metric]


def _detect_metric(section: Section) -> Metric | None:
    t = section.text.lower()
    # the heading (first sentence) decides when it names a metric; body text breaks ties
    heading = t.split(".", 2)[1] if t.count(".") >= 2 else t
    scores: dict[Metric, int] = {}
    for metric, pats in METRIC_KEYWORDS.items():
        for p in pats:
            if re.search(p, heading):
                scores[metric] = scores.get(metric, 0) + 3
            if re.search(p, t):
                scores[metric] = scores.get(metric, 0) + 1
    if not scores:
        return None
    best = max(scores.values())
    tied = [m for m, s in scores.items() if s == best]
    return tied[0] if len(tied) == 1 else None


def _bound_and_value(text: str, unit: str) -> tuple[str, float, int] | None:
    """Find the threshold of the expected unit that directly follows a direction phrase."""
    best = None
    for vm in PARSERS[unit].finditer(text):
        window = text[max(0, vm.start() - 60): vm.start()].lower()
        cands = []
        for bound, phrases in (("max", MAX_PHRASES), ("min", MIN_PHRASES)):
            for p in phrases:
                for pm in re.finditer(p, window):
                    cands.append((pm.end(), bound))
        if not cands:
            continue
        end, bound = max(cands)  # the phrase closest to the number wins
        gap = len(window) - end
        if best is None or gap < best[2]:
            best = (bound, _parse_value(unit, vm), gap)
    if best is None:
        return None
    return best[0], best[1], best[2]


class RuleExtractor:
    name = "rules"

    def extract(self, text: str) -> list[Covenant]:
        out: list[Covenant] = []
        seen: set[Metric] = set()
        for sec in split_sections(text):
            metric = _detect_metric(sec)
            if metric is None or metric in seen:
                continue
            unit = EXPECTED_UNIT[metric]
            hit = _bound_and_value(sec.text, unit)
            if hit is None:
                continue
            bound, value, _ = hit
            out.append(Covenant(
                metric=metric, bound=bound, threshold=value, unit=unit,
                frequency=_frequency(sec.text, metric),
                citation=ClauseCitation(section=sec.number, start=sec.start, end=sec.end, text=sec.text),
            ))
            seen.add(metric)
        return out


# --------------------------------------------------------------------------- LLM backend

LLM_TOOL = {
    "name": "record_covenants",
    "description": "Record every financial or portfolio covenant found in the credit agreement.",
    "input_schema": {
        "type": "object",
        "properties": {
            "covenants": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "metric": {"type": "string", "enum": [m.value for m in Metric]},
                        "bound": {"type": "string", "enum": ["max", "min"]},
                        "threshold": {"type": "number", "description": "ratio as 3.5, percent as 5.0, dollars as 5000000"},
                        "unit": {"type": "string", "enum": ["ratio", "percent", "usd"]},
                        "frequency": {"type": "string", "enum": ["quarterly", "monthly", "continuous"]},
                        "section": {"type": "string", "description": "e.g. 7.04"},
                        "quote": {"type": "string", "description": "verbatim sentence from the agreement stating the threshold"},
                    },
                    "required": ["metric", "bound", "threshold", "unit", "frequency", "section", "quote"],
                },
            }
        },
        "required": ["covenants"],
    },
}

LLM_PROMPT = """You are reading the covenant article of a credit agreement for a private credit fund.
Extract each financial or portfolio covenant that maps to one of the allowed metrics.
Ignore definitions, pricing, advance rates, restricted payments, debt baskets and reporting deadlines.
Quote the threshold sentence exactly as written; do not paraphrase.

<agreement>
{text}
</agreement>"""


class LLMExtractor:
    name = "llm"

    def __init__(self, model: str | None = None):
        import anthropic  # optional dependency

        self.client = anthropic.Anthropic()
        self.model = model or os.environ.get("CG_MODEL", "claude-sonnet-5-5")

    def extract(self, text: str) -> list[Covenant]:
        resp = self.client.messages.create(
            model=self.model, max_tokens=2000, tools=[LLM_TOOL],
            tool_choice={"type": "tool", "name": "record_covenants"},
            messages=[{"role": "user", "content": LLM_PROMPT.format(text=text)}],
        )
        raw = next(b.input for b in resp.content if b.type == "tool_use")
        return ground(raw.get("covenants", []), text)


def ground(items: list[dict], text: str) -> list[Covenant]:
    """Keep only items whose quote appears verbatim in the agreement."""
    out: list[Covenant] = []
    norm = " ".join(text.split())
    for it in items:
        quote = " ".join(str(it.get("quote", "")).split())
        if not quote or quote not in norm:
            continue
        start = text.find(quote[:40]) if quote[:40] in text else 0
        try:
            out.append(Covenant(
                metric=Metric(it["metric"]), bound=it["bound"], threshold=float(it["threshold"]),
                unit=it["unit"], frequency=it["frequency"],
                citation=ClauseCitation(section=str(it["section"]), start=max(start, 0),
                                        end=max(start, 0) + len(quote), text=quote),
            ))
        except (KeyError, ValueError):
            continue
    return out


def get_extractor(kind: str | None = None):
    kind = kind or os.environ.get("CG_EXTRACTOR", "rules")
    if kind == "llm":
        return LLMExtractor()
    return RuleExtractor()


def covenants_to_json(covs: list[Covenant]) -> str:
    return json.dumps([c.model_dump(mode="json") for c in covs], indent=2)
