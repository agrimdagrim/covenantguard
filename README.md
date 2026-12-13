# CovenantGuard

Covenant monitoring, borrowing-base certificates and a loan-book Q&A bot for private credit teams.
**Every number it reports is traced to its source:** the clause of the credit agreement it was read from,
and the SQL and loan-tape rows it was computed from.

![Dashboard](docs/dashboard.png)

Demo video (1:40): [`docs/demo.mp4`](docs/demo.mp4)

## What it does

| Workflow | Input | Output |
|---|---|---|
| **Covenant extraction** | Credit agreement (text) | Typed covenants: metric, max/min, threshold, unit, test frequency, and the exact clause span |
| **Covenant monitoring** | Covenants + loan tape + borrower financials | Pass / watch / breach per covenant, headroom, the SQL and loan IDs behind each figure; Slack alert |
| **Borrowing base** | Loan tape + eligibility rules (YAML) | Draft certificate for CFO sign-off; every excluded dollar tagged with the rule that excluded it |
| **Loan-book Q&A** | A question in plain English, in Slack or the dashboard | An answer with the SQL that produced it and the rows behind it; refuses what it can't answer |

## Results

Measured by `python eval/run_eval.py` (rule backends, offline, no API key). Full output in [`eval/results.json`](eval/results.json).

**Covenant extraction** on synthetic credit agreements. Each agreement has 3–6 covenants plus 2–4 distractor
clauses with numbers that are *not* covenants (pricing, restricted payments, debt baskets, definitions).

| Agreement set | Agreements | Covenants | Precision | Recall | Exact match (all 5 fields) | Time / agreement |
|---|---:|---:|---:|---:|---:|---:|
| Dev templates | 60 | 275 | 100% | 100% | 100% | 0.3 ms |
| Held-out templates | 60 | 261 | 100% | 100% | 100% | 0.3 ms |

**Real credit agreements** from SEC EDGAR (Ares Capital, Franklin BSP, AFC Gamma, Star Mountain, CURO, AutoZone,
Ingles, The Meet Group, B. Riley), with 27 covenants labelled by hand. Details and protocol in [`eval/real/`](eval/real/README.md).

| Extractor | Scored on | Recall | Precision | Invented numbers |
|---|---|---:|---:|---:|
| v1, frozen before the held-out agreements were labelled | 6 unseen agreements, 18 covenants | 33% | 67% | 0 |
| v2, after fixing v1's failures (not an unseen result) | all 9 agreements, 27 covenants | 100% | 100% | 0 |

Every covenant v1 found had the right direction and levels; its misses were document formatting (wrapped lines,
unusual heading styles, thresholds in tables). Five CURO covenants are redacted in the public filing: both versions
find them and report no number rather than inventing one.

**Loan-book Q&A**, 30 questions with gold SQL, each asked three ways. A number counts as correct within 0.5%;
lists must match in order.

| Phrasing set | Correct | How it was used |
|---|---:|---|
| Dev | 30 / 30 | Written while building the parser |
| Held-out | 30 / 30 | First unseen set: scored 18/30, then its failures were used to fix the parser |
| **Fresh** | **29 / 30 (96.7%)** | Written before those fixes and scored once. The miss was a refusal, not a wrong number |

**Throughput** on a 100,000-loan tape (2-core cloud VM): load 0.13 s, all six covenant tests 0.04 s,
full borrowing base with cross-aging and concentration limits about 0.4 s (varies 0.38–0.42 s between runs).

**Tests:** 48 pytest cases covering real-agreement formats (step-downs, tables, redactions), threshold formats, distractor clauses, citation offsets, LLM-output grounding,
borrowing-base reconciliation, SQL guardrails, Slack Block Kit limits and every API endpoint.

### Honest limits

- The real-agreement benchmark is small (9 agreements). v2's 100% is on agreements it was fixed against; the
  only unseen-data number is v1's 33% recall. Cure rights, defined-term chains, add-backs and scanned PDFs are not
  handled. For those, the Claude backend is grounded: a covenant the model returns is dropped unless its quote
  appears verbatim in the agreement.
- The held-out templates were written by the same person as the extractor, so 100% there shows the rules
  generalise across wording, not across real-world drafting.
- The rule Q&A covers the common analyst questions (balances, counts, delinquency, concentrations, rates,
  maturities, top-N, breakdowns, with any mix of industry, state, obligor, status, DPD and maturity filters).
  For open-ended questions, switch to the Claude backend.

## Architecture

```mermaid
flowchart LR
    A[Credit agreement] --> X[Extractor<br/>rules or Claude + grounding]
    X --> C[Covenants<br/>with clause citations]
    T[Loan tape CSV] --> D[(DuckDB)]
    F[Borrower financials] --> D
    C --> M[Covenant tests]
    D --> M
    R[Eligibility rules YAML] --> B[Borrowing base]
    D --> B
    D --> Q[Loan-book Q&A<br/>rules or Claude text-to-SQL + guard]
    M --> S[Slack alerts]
    Q --> SB[Slack bot]
    M --> W[FastAPI + dashboard]
    B --> W
    Q --> W
```

```
covenantguard/
  extract.py         clause splitting, rule extractor, Claude extractor + grounding
  extract_real.py    extractor for real SEC agreements: wrapped lines, step-down tables, redactions
  metrics.py         DuckDB loan book; metric calculations that return value + SQL + loan IDs
  covenants.py       pass / breach / watch and headroom
  borrowing_base.py  YAML-driven eligibility, cross-aging, concentration excess, certificate
  qa.py              rule Q&A and Claude text-to-SQL with a read-only guard
  alerts.py          Slack Block Kit messages, webhook posting
  slack_app.py       Slack bot: /loanbook, /covenants, /bbase, @mentions
  api.py             FastAPI endpoints + dashboard
  synth.py           synthetic loan tape, financials and agreements with ground-truth labels
eval/                extraction + Q&A evaluation (regenerates its 120 test agreements), 100k-loan runtime test
tests/               pytest suite
```

## Run it

```bash
pip install -e ".[dev,slack]"
covenantguard check                 # covenant tests; exit code 1 on breach (cron / CI friendly)
covenantguard bbase                 # draft borrowing-base certificate (markdown)
covenantguard ask "top 5 obligors in Construction"
covenantguard serve                 # dashboard on http://localhost:8000
covenantguard extract-real eval/real/text/ho_briley.txt   # covenants from a real agreement
pytest                              # 48 tests
python eval/run_eval.py             # synthetic extraction, Q&A and runtime numbers
python eval/real/score.py heldout   # real-agreement benchmark
```

Or with Docker: `docker build -t covenantguard . && docker run -p 8000:8000 covenantguard`

**Use Claude for extraction and Q&A:** `pip install -e ".[llm]"`, set `ANTHROPIC_API_KEY`, then
`CG_EXTRACTOR=llm CG_QA=llm covenantguard serve`. Optional `CG_MODEL` picks the model.

**Your own data:** point `CG_DATA_DIR` at a folder with `loan_tape.csv`, `financials.csv` and
`agreements/<name>.txt` (column names in `metrics.TAPE_SCHEMA`). Copy `covenantguard/rules/default_facility.yaml`
for each facility's eligibility criteria.

## Slack

1. Create an app at api.slack.com from [`slack_manifest.yaml`](slack_manifest.yaml) and install it to your workspace.
2. Set `SLACK_BOT_TOKEN` (xoxb-…) and `SLACK_APP_TOKEN` (xapp-…, Socket Mode), then `python -m covenantguard.slack_app`.
3. For scheduled breach alerts, set `SLACK_WEBHOOK_URL` and run `covenantguard alert` from cron after each tape refresh.

| Command | Reply |
|---|---|
| `/loanbook delinquency rate in TX` | Answer, source SQL, row count and largest loan IDs |
| `/covenants` | Breaches and watch items with the clause quote and SQL |
| `/bbase` | Borrowing base, exclusions by rule, availability |
| `@CovenantGuard top 5 obligors` | Threaded answer |

## Design choices

- **Citations are part of the type, not an afterthought.** `Covenant` cannot be built without a `ClauseCitation`,
  and every metric returns a `TapeCitation`. Anything a lender acts on can be checked in one click.
- **Deterministic first, LLM where it pays.** Rules run offline in under a millisecond per agreement and never
  invent numbers. The LLM path is behind the same interface and is constrained (tool schema, verbatim-quote
  grounding, read-only single-statement SQL with an enforced LIMIT).
- **Rules as data.** A new facility's eligibility criteria and concentration limits are YAML, not code.
- **Refuse rather than guess.** The Q&A raises instead of answering a question it can't map to SQL.
