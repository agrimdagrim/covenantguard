from covenantguard.extract_real import extract_real


def one(text):
    covs = extract_real(text)
    assert len(covs) == 1, [c.to_dict() for c in covs]
    return covs[0]


def test_permit_form_under_financial_covenants_heading():
    c = one("7.11 Financial Covenants.\n\n"
            "(a) Consolidated Leverage Ratio. Permit the Consolidated Leverage Ratio as of the end of any fiscal quarter "
            "of the Borrower to be greater than 3.50 to 1.00.")
    assert (c.section, c.metric, c.bound, c.thresholds, c.unit) == ("7.11", "total_leverage_ratio", "max", [3.5], "ratio")


def test_inline_step_down_keeps_every_level():
    c = one("8.2.15 Maximum Leverage Ratio. The Loan Parties shall not permit the Consolidated Leverage Ratio, as measured "
            "at the end of each fiscal quarter, to exceed (i) for the periods of measurement ended June 30, 2013 and "
            "September 30, 2013, 4.00 to 1.00, and (ii) for all other periods of measurement, 3.50 to 1.00.")
    assert c.thresholds == [4.0, 3.5] and c.bound == "max"


def test_step_down_table():
    text = ("6.15 Financial Covenants.\n\n"
            "(a) Maximum Total Net Leverage Ratio. Permit the Total Net Leverage Ratio on the last day of any Test Period "
            "to exceed the ratio set forth below opposite the last day of such Test Period:\n\n"
            "Fiscal Quarter | Total Net Leverage Ratio\n"
            "March 31, 2025 | 4.50:1.00\n"
            "June 30, 2025 | 4.25:1.00\n"
            "September 30, 2025 and thereafter | 4.00:1.00\n\n"
            "6.16 Reserved.")
    c = one(text)
    assert c.status == "stated" and c.thresholds == [4.5, 4.25, 4.0]


def test_asset_coverage_and_equity():
    covs = extract_real("6.07 Certain Financial Covenants.\n\n"
                        "(a) Minimum Shareholders’ Equity. The Borrower will not permit Stockholders’ Equity at the last day "
                        "of any fiscal quarter to be less than $1,200,000,000.\n\n"
                        "(b) Asset Coverage Ratio. The Borrower will not permit the Asset Coverage Ratio to be less than "
                        "1.50 to 1 at any time.")
    got = {(c.metric, c.bound, tuple(c.thresholds)) for c in covs}
    assert got == {("minimum_equity", "min", (1.2e9,)), ("asset_coverage_ratio", "min", (1.5,))}


def test_value_before_direction_word():
    c = one("5.03 Financial Covenants.\n\n(b) Tangible Net Worth. The Borrower shall maintain a Tangible Net Worth of "
            "$25,000,000 or greater, measured as of the last day of any fiscal quarter.")
    assert c.bound == "min" and c.thresholds == [25e6]


def test_redacted_and_schedule_report_no_number():
    covs = extract_real("6.19 Financial Covenants.\n\n(b) Minimum Liquidity. Holdings shall maintain Liquidity of at least $[***].\n\n"
                        "(c) Leverage Ratio. Holdings shall maintain a Consolidated Total Leverage Ratio of no more than [***].")
    assert {(c.metric, c.status) for c in covs} == {("minimum_liquidity", "redacted"), ("total_leverage_ratio", "redacted")}
    assert all(c.thresholds == [] for c in covs)


def test_definitions_toc_and_pricing_are_ignored():
    text = ("1.01 Defined Terms.\n\n“Consolidated Leverage Ratio” means the ratio of Funded Debt to EBITDA; provided it shall not "
            "exceed 5.00 to 1.00 for pricing.\n\n"
            "7.11 | Financial Covenants | 87\n\n"
            "2.08 Interest.\n\nLoans shall bear interest at a rate per annum; if the Consolidated Leverage Ratio is greater than "
            "3.00 to 1.00 the Applicable Rate shall be 2.00%.")
    assert extract_real(text) == []
