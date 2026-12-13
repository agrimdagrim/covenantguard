import json

import pytest

from covenantguard.extract import RuleExtractor, ground, split_sections
from covenantguard.schema import Metric

EX = RuleExtractor()


def one(text):
    covs = EX.extract(text)
    assert len(covs) == 1, covs
    return covs[0]


@pytest.mark.parametrize("phrase,value", [
    ("3.50 to 1.00", 3.5), ("3.50:1.00", 3.5), ("3.50x", 3.5), ("3.50 times", 3.5), ("4.25 to 1.0", 4.25),
])
def test_ratio_formats(phrase, value):
    c = one(f"Section 7.01 Total Leverage Ratio. The Borrower shall not permit the Total Leverage Ratio, "
            f"as of the last day of any fiscal quarter, to exceed {phrase}.")
    assert c.metric == Metric.TOTAL_LEVERAGE and c.bound == "max" and c.threshold == value
    assert c.unit == "ratio" and c.frequency == "quarterly"


@pytest.mark.parametrize("phrase,value", [
    ("$5,000,000", 5_000_000), ("Five Million Dollars ($5,000,000)", 5_000_000), ("$7.5 million", 7_500_000),
])
def test_usd_formats(phrase, value):
    c = one(f"Section 7.02 Minimum Liquidity. The Borrower shall maintain Unrestricted Cash, at all times, "
            f"in an amount not less than {phrase}.")
    assert c.metric == Metric.MIN_LIQUIDITY and c.bound == "min" and c.threshold == value


def test_min_bound_with_shall_not_permit_less_than():
    c = one("Section 7.03 Interest Coverage Ratio. The Borrower shall not permit the Interest Coverage Ratio, "
            "as of the end of each Fiscal Quarter, to be less than 2.00 to 1.00.")
    assert c.bound == "min" and c.threshold == 2.0


def test_percent_in_words_and_digits():
    c = one("Section 7.04 Obligor Concentration. The Borrower shall not permit the aggregate Outstanding Balance "
            "of Receivables owing by any single Obligor and its Affiliates, at any time, to exceed eight percent (8.0%) "
            "of the aggregate Outstanding Balance of all Receivables.")
    assert c.metric == Metric.OBLIGOR_CONCENTRATION and c.threshold == 8.0 and c.frequency == "continuous"


def test_industry_clause_mentioning_obligors_is_industry():
    c = one("Section 7.05 Industry Concentration. The Borrower shall not permit the aggregate Outstanding Balance "
            "of Receivables owing by Obligors in any single Industry, at any time, to exceed 25.0% of the Pool Balance.")
    assert c.metric == Metric.INDUSTRY_CONCENTRATION


@pytest.mark.parametrize("text", [
    "Section 7.06 Restricted Payments. The Borrower may make Restricted Payments in an aggregate amount not to exceed 25.0% of Consolidated Net Income.",
    "Section 7.07 Interest. Advances shall bear interest at Term SOFR plus 3.0% per annum.",
    "Section 7.08 Defined Terms. \"Delinquent Receivable\" means any Receivable that is more than 30 days past due.",
    "Section 7.09 Indebtedness. The Borrower shall not incur Indebtedness in excess of $5,000,000 in the aggregate.",
])
def test_distractors_are_ignored(text):
    assert EX.extract(text) == []


def test_citation_points_at_exact_text():
    text = "Preamble.\n\nSection 7.10 Delinquency Ratio. The Delinquency Ratio, as of the last day of any calendar month, shall not be greater than 6.0%.\n\n"
    c = one(text)
    assert text[c.citation.start:c.citation.end] == c.citation.text
    assert c.citation.section == "7.10" and c.frequency == "monthly"


def test_demo_agreement_matches_labels(data_dir):
    text = (data_dir / "agreements" / "demo_facility.txt").read_text()
    labels = json.loads((data_dir / "agreements" / "demo_facility.labels.json").read_text())
    got = {c.metric.value: (c.bound, c.threshold, c.citation.section) for c in EX.extract(text)}
    want = {l["metric"]: (l["bound"], l["threshold"], l["section"]) for l in labels}
    assert got == want


def test_llm_output_is_grounded_against_the_text():
    text = "Section 7.01 Total Leverage Ratio. The Borrower shall not permit the Total Leverage Ratio to exceed 3.50 to 1.00."
    items = [
        {"metric": "total_leverage_ratio", "bound": "max", "threshold": 3.5, "unit": "ratio", "frequency": "quarterly",
         "section": "7.01", "quote": "The Borrower shall not permit the Total Leverage Ratio to exceed 3.50 to 1.00."},
        {"metric": "minimum_liquidity", "bound": "min", "threshold": 1e7, "unit": "usd", "frequency": "continuous",
         "section": "7.02", "quote": "The Borrower shall keep $10,000,000 in cash."},  # invented: not in the text
    ]
    covs = ground(items, text)
    assert [c.metric for c in covs] == [Metric.TOTAL_LEVERAGE]


def test_split_sections():
    secs = split_sections("x\n\nSection 1.01 A. one.\n\nSection 1.02 B. two.\n")
    assert [s.number for s in secs] == ["1.01", "1.02"]
