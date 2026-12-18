"""Planning keeps the strategy line and drops the five summary cards."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_planning_page_has_no_summary_cards():
    page = (ROOT / "web/gp-app/src/pages/fund/LpPlanning.tsx").read_text()
    body = page.split("function LpPlanning", 1)[-1].split("function TaxYtdModal", 1)[0]
    for label in (
        "kpiLabel}>Net worth",
        "kpiLabel}>Investable",
        "Required P&amp;L",
        "Taxable P&amp;L",
        "Gap vs expenses",
    ):
        assert label not in body
    assert "Strategy number" in body
    assert "LT gain" in body
    assert "ST gain" in body
    assert "Div / int" in body
    assert "colPnlAct" not in body
    assert "colAct" in body
    assert "setShowYield" in body
    assert "setShowYtd" in body
    assert "Collapse this line" in page
    assert "Open unrealized YTD" in page
    assert "Hide this line" not in page
    assert "yield_on" in body
    assert "taxRoll" in page
    assert "unsplit" not in page


def test_typed_gains_override_and_tax_ytd_income_stays():
    from api.domains.lp_planning import _actual_parts, _parts_total
    pulled = _actual_parts({
        "section": "current",
        "label": "EM Defensive",
        "capital_gains": 738862,
        "income_live": 58795.76,
    })
    assert pulled["lt"] is None and pulled["st"] is None
    assert pulled["income"] == 58795.76
    assert _parts_total(pulled) == 58795.76
    typed = _actual_parts({
        "section": "current",
        "label": "EM Defensive",
        "capital_gains_lt": 400000,
        "capital_gains_st": 120000,
        "income_actual": 59000,
        "income_live": 58795.76,
    })
    assert typed["lt"] == 400000 and typed["st"] == 120000
    assert typed["income"] == 59000
    assert _parts_total(typed) == 579000


def test_planning_pdf_leads_with_the_strategy_number():
    from api.domains.lp_planning import _planning_pdf_html
    html = _planning_pdf_html({
        "lp": {"name": "Anatoly Mazo"},
        "snapshot": {
            "title": "Anatoly Mazo — snapshot",
            "as_of": "2026-12-15",
            "annual_expenses": 200000,
            "notes": "",
            "rows": [{
                "section": "current",
                "label": "Book",
                "amount": 1000,
                "capital_gains_lt": 400,
                "capital_gains_st": -50,
                "income_actual": 25,
            }],
        },
        "computed": {
            "required_generation": 137072,
            "other_income": 62928,
            "covered": True,
            "gap": 0,
            "net_worth": 7418148,
            "total_assets": 8061148,
            "total_liabilities": 643000,
            "investable": 5023148,
            "pnl_estimate": 138063,
            "annual_expenses": 200000,
        },
    })
    assert "Strategy number" in html
    assert "Gap vs expenses" not in html
    assert "Taxable P&amp;L" not in html
    assert "Current yield covers the nut." in html
    assert "LT gain" in html
    assert "Div / int" in html
    assert "background-color:#FBF6E8" in html
    assert "<u>" in html
    assert "background-color:#FFE08A" not in html
    assert html.index("LT gain") > html.index("Strategy number")


def test_pdf_leaves_out_folded_columns():
    from api.domains.lp_planning import _planning_pdf_html
    html = _planning_pdf_html({
        "lp": {"name": "Eugene Mazo"},
        "show_pct": True,
        "show_yield": False,
        "show_ytd": False,
        "snapshot": {
            "title": "Eugene",
            "as_of": "2026-12-18",
            "notes": "",
            "rows": [{
                "section": "current",
                "label": "EM Defensive",
                "amount": 1000,
                "capital_gains_lt": 10,
            }],
        },
        "computed": {"required_generation": 0, "net_worth": 1000, "pnl_estimate": 1},
    })
    assert "% Tot" in html
    assert "Yld %" not in html
    assert "P&amp;L est" not in html
    assert "YTD" not in html
    assert "LT gain" in html
    assert 'colspan="8"' in html
