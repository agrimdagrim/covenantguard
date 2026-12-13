"""FastAPI service and dashboard.

    uvicorn covenantguard.api:app --reload
"""

from __future__ import annotations

import csv
import io
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, PlainTextResponse
from pydantic import BaseModel

from .alerts import covenant_blocks, post_webhook
from .borrowing_base import certificate_markdown
from .qa import QAError
from .service import Facility

app = FastAPI(title="CovenantGuard", version="0.1.0")
_fac: Facility | None = None


def fac() -> Facility:
    global _fac
    if _fac is None:
        _fac = Facility()
    return _fac


class AskIn(BaseModel):
    question: str


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/", response_class=HTMLResponse)
def dashboard():
    return (Path(__file__).parent / "templates" / "dashboard.html").read_text()


@app.get("/api/facility")
def facility():
    f = fac()
    return {"name": f.rules["facility"]["name"], "as_of": f.book.as_of, "agreement": f.agreement_path.name,
            "extractor": os.environ.get("CG_EXTRACTOR", "rules"), "qa": os.environ.get("CG_QA", "rules")}


@app.get("/api/agreement", response_class=PlainTextResponse)
def agreement():
    return fac().agreement_text


@app.get("/api/covenants")
def covenants():
    return [r.model_dump(mode="json") for r in fac().results()]


@app.get("/api/borrowing-base")
def borrowing_base():
    r = fac().borrowing_base()
    d = r.model_dump(mode="json")
    d["exclusion_count"] = len(d["exclusions"])
    d["exclusions"] = d["exclusions"][:300]
    d["in_compliance"] = r.in_compliance
    return d


@app.get("/api/borrowing-base/certificate.md", response_class=PlainTextResponse)
def certificate():
    return certificate_markdown(fac().borrowing_base())


@app.get("/api/borrowing-base/exclusions.csv", response_class=PlainTextResponse)
def exclusions_csv():
    r = fac().borrowing_base()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["loan_id", "obligor", "rule_id", "amount"])
    for e in r.exclusions:
        w.writerow([e.loan_id, e.obligor, e.rule_id, f"{e.amount:.2f}"])
    return buf.getvalue()


@app.post("/api/ask")
def ask(body: AskIn):
    try:
        return fac().ask(body.question).to_dict()
    except QAError as e:
        raise HTTPException(status_code=422, detail=str(e))


@app.post("/api/alerts/covenants")
def send_alert():
    f = fac()
    blocks = covenant_blocks(f.results(), f.rules["facility"]["name"])
    sent = post_webhook(blocks, "Covenant monitor")
    return {"sent": sent, "blocks": blocks}
