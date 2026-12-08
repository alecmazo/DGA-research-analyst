"""Company full-year revenue outlook from an earnings release.

The Financials revenue card draws this as a black tick on the next year's
hollow bar. Street estimates and the quarter just reported are not the tick.
"""
from market_data import _extract_fy_revenue_guidance


CRS = """
Carpenter Technology reported third quarter net sales of $700 million.
For the full year fiscal 2026, the Company expects net sales to be between $2.9 billion and $3.1 billion.
The Company expects adjusted earnings per share of $6.10 to $6.40.
"""

BOTH = (
    "The Company expects second-quarter revenue of $700 million to $730 million "
    "and full-year revenue of $2.9 billion to $3.1 billion."
)


def test_full_year_range_is_the_midpoint():
    out = _extract_fy_revenue_guidance(CRS)
    assert abs(out["low"] - 2.9e9) < 1
    assert abs(out["high"] - 3.1e9) < 1
    assert abs(out["revenue"] - 3.0e9) < 1


def test_unit_on_the_second_number_applies_to_both():
    text = (
        "We expect revenue for fiscal 2026 of $2.8 to $2.9 billion."
    )
    out = _extract_fy_revenue_guidance(text)
    assert abs(out["low"] - 2.8e9) < 1
    assert abs(out["high"] - 2.9e9) < 1


def test_single_figure_guidance():
    text = "The company raised its full-year revenue guidance to approximately $3.0 billion."
    out = _extract_fy_revenue_guidance(text)
    assert abs(out["revenue"] - 3.0e9) < 1
    assert out["low"] == out["high"]


def test_quarter_only_and_street_and_the_print_are_ignored():
    assert _extract_fy_revenue_guidance(
        "The Company expects second-quarter revenue of $700 million to $730 million."
    ) == {}
    assert _extract_fy_revenue_guidance(
        "Analysts expect full-year revenue of $3.0 billion."
    ) == {}
    assert _extract_fy_revenue_guidance(
        "Record third-quarter revenues increased 12% to $700 million."
    ) == {}


def test_full_year_range_wins_when_the_quarter_is_in_the_same_sentence():
    out = _extract_fy_revenue_guidance(BOTH)
    assert abs(out["low"] - 2.9e9) < 1
    assert abs(out["high"] - 3.1e9) < 1


CRS_OI = """
For the first quarter of fiscal year 2027, the company anticipates between $195 million to $200 million in operating income.
Expect fiscal year 2027 operating income to be in the range of $850 million to $880 million.
The company set a medium-term target for operating income between $1.2 billion and $1.3 billion in fiscal year 2029.
"""


def test_operating_income_outlook_when_the_release_does_not_guide_sales():
    out = _extract_fy_revenue_guidance(CRS_OI)
    assert out["metric"] == "operating_income"
    assert abs(out["low"] - 850e6) < 1
    assert abs(out["high"] - 880e6) < 1
    assert abs(out["revenue"] - 865e6) < 1


def test_company_guidance_not_the_street_number_beside_it():
    text = (
        "The company raised full-year revenue guidance to $3.1 billion, "
        "above the Street's $3.0 billion."
    )
    out = _extract_fy_revenue_guidance(text)
    assert abs(out["revenue"] - 3.1e9) < 1
