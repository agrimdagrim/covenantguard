import pytest
from fastapi.testclient import TestClient

from covenantguard import api
from covenantguard.alerts import answer_blocks, covenant_blocks
from covenantguard.qa import QAError, RuleQA, check_sql
from covenantguard.slack_app import handle_bbase, handle_covenants, handle_question


@pytest.fixture(scope="module")
def qa(book):
    return RuleQA(book)


def test_total_balance(qa, book):
    a = qa.ask("What is the total outstanding balance?")
    assert a.value == pytest.approx(book.query("SELECT sum(current_balance) FROM pool")[0][0], rel=1e-6)
    assert "SELECT" in a.sql and a.row_count == book.query("SELECT count(*) FROM pool")[0][0]


def test_filters_combine(qa, book):
    a = qa.ask("How many Hospitality loans in CA are more than 30 days past due?")
    want = book.query("SELECT count(*) FROM pool WHERE industry='Hospitality' AND state='CA' AND days_past_due > 30")[0][0]
    assert a.value == want


def test_top_obligors_cite_only_their_loans(qa, book):
    a = qa.ask("top 3 obligors")
    assert len(a.value) == 3
    owners = {r[0] for r in book.query(f"SELECT obligor FROM pool WHERE loan_id IN ({','.join(repr(i) for i in a.row_ids)})")}
    assert owners <= set(a.value)


def test_unanswerable_question_is_refused(qa):
    with pytest.raises(QAError):
        qa.ask("What's the weather in Delhi?")


@pytest.mark.parametrize("sql", [
    "DROP TABLE loan_tape", "SELECT 1; DELETE FROM loan_tape", "COPY loan_tape TO 'x.csv'", "ATTACH 'x.db'",
    "PRAGMA database_list",
])
def test_llm_sql_guard_blocks_writes(sql):
    with pytest.raises(QAError):
        check_sql(sql)


def test_llm_sql_guard_adds_limit():
    assert check_sql("SELECT * FROM pool").endswith("LIMIT 200")


def test_slack_handlers(facility):
    r = handle_question(facility, "exposure to Construction")
    assert r["blocks"] and "Construction" in r["text"]
    assert "Ask me" in handle_question(facility, "")["text"]
    cov = handle_covenants(facility)
    assert "breach" in cov["blocks"][0]["text"]["text"]
    assert handle_bbase(facility)["blocks"][0]["text"]["text"].startswith("Borrowing base")


def test_block_kit_limits(facility):
    for b in covenant_blocks(facility.results(), "Facility") + answer_blocks(facility.ask("balance by state")):
        t = b.get("text", {}).get("text") or " ".join(e["text"] for e in b.get("elements", []))
        assert len(t) <= 3000


@pytest.fixture(scope="module")
def client(facility):
    api._fac = facility
    return TestClient(api.app)


def test_api_endpoints(client):
    assert client.get("/healthz").json() == {"ok": True}
    covs = client.get("/api/covenants").json()
    assert len(covs) == 6 and all("citation" in c["covenant"] for c in covs)
    bb = client.get("/api/borrowing-base").json()
    assert bb["borrowing_base"] > 0 and "exclusion_count" in bb
    assert "Borrowing Base Certificate" in client.get("/api/borrowing-base/certificate.md").text
    assert client.get("/api/borrowing-base/exclusions.csv").text.startswith("loan_id,obligor,rule_id,amount")
    r = client.post("/api/ask", json={"question": "top 5 obligors"})
    assert r.status_code == 200 and len(r.json()["value"]) == 5
    assert client.post("/api/ask", json={"question": "tell me a joke"}).status_code == 422
    assert "CovenantGuard" in client.get("/").text
