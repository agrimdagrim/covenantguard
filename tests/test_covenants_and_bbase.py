import copy

import pytest

from covenantguard.borrowing_base import certificate_markdown, compute_borrowing_base, load_rules
from covenantguard.covenants import breaches, test_covenant as run_test, watchlist
from covenantguard.metrics import compute
from covenantguard.schema import ClauseCitation, Covenant, Metric

CITE = ClauseCitation(section="7.01", start=0, end=1, text="x")


def cov(metric, bound, threshold, unit):
    return Covenant(metric=metric, bound=bound, threshold=threshold, unit=unit, frequency="quarterly", citation=CITE)


def test_leverage_matches_financials(book):
    debt, ebitda = book.query("SELECT total_debt, ttm_ebitda FROM financials ORDER BY quarter_end DESC LIMIT 1")[0]
    assert compute(book, Metric.TOTAL_LEVERAGE).value == pytest.approx(debt / ebitda)


def test_delinquency_ratio_and_row_citations(book):
    mv = compute(book, Metric.DELINQUENCY)
    num, den = book.query("SELECT sum(current_balance) FILTER (WHERE days_past_due > 30), sum(current_balance) FROM pool")[0]
    assert mv.value == pytest.approx(100 * num / den)
    n = book.query("SELECT count(*) FROM pool WHERE days_past_due > 30")[0][0]
    assert mv.source.row_count == n and 0 < len(mv.source.row_ids) <= 25


def test_max_and_min_bounds_and_headroom(book):
    lev = compute(book, Metric.TOTAL_LEVERAGE).value
    r = run_test(book, cov(Metric.TOTAL_LEVERAGE, "max", lev - 0.1, "ratio"))
    assert not r.passed and r.headroom_pct < 0
    r = run_test(book, cov(Metric.TOTAL_LEVERAGE, "max", lev + 1, "ratio"))
    assert r.passed and r.headroom_pct > 0
    cash = compute(book, Metric.MIN_LIQUIDITY).value
    assert not run_test(book, cov(Metric.MIN_LIQUIDITY, "min", cash + 1, "usd")).passed


def test_demo_story_has_breaches_and_a_watch_item(facility):
    res = facility.results()
    assert {r.covenant.metric for r in breaches(res)} == {Metric.TOTAL_LEVERAGE, Metric.OBLIGOR_CONCENTRATION}
    assert [r.covenant.metric for r in watchlist(res)] == [Metric.DELINQUENCY]


def test_borrowing_base_reconciles(book):
    r = compute_borrowing_base(book)
    assert r.pool_balance == pytest.approx(r.ineligible_total + r.eligible_before_limits)
    assert r.eligible_pool == pytest.approx(r.eligible_before_limits - r.excess_total)
    assert r.borrowing_base == pytest.approx(r.eligible_pool * r.advance_rate)
    assert sum(e.amount for e in r.exclusions) == pytest.approx(r.ineligible_total)
    assert all(e.rule_id in r.rule_descriptions for e in r.exclusions)


def test_each_loan_excluded_once_by_first_failing_rule(book):
    r = compute_borrowing_base(book)
    ids = [e.loan_id for e in r.exclusions]
    assert len(ids) == len(set(ids))
    defaulted = {x[0] for x in book.query("SELECT loan_id FROM pool WHERE status = 'Defaulted'")}
    assert {e.loan_id for e in r.exclusions if e.rule_id == "defaulted"} == defaulted


def test_obligor_cap_creates_excess(book):
    rules = copy.deepcopy(load_rules())
    rules["concentration_limits"]["obligor_max_pct"] = 100.0
    rules["concentration_limits"]["industry_max_pct"] = 100.0
    loose = compute_borrowing_base(book, rules)
    assert loose.excess_total == 0
    tight = compute_borrowing_base(book)
    assert tight.excess_total > 0 and tight.borrowing_base < loose.borrowing_base


def test_cross_aged_rule(book):
    r = compute_borrowing_base(book)
    for e in r.exclusions:
        if e.rule_id == "cross_aged":
            tot, aged = book.query("SELECT sum(current_balance), sum(current_balance) FILTER (WHERE days_past_due > 60) "
                                   "FROM pool WHERE obligor = ?", [e.obligor])[0]
            assert aged / tot > 0.25


def test_certificate_lines(book):
    md = certificate_markdown(compute_borrowing_base(book))
    assert "Borrowing Base" in md and "Availability" in md and "Chief Financial Officer" in md
