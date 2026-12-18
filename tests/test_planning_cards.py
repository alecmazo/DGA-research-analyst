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


def test_planning_pdf_leads_with_the_strategy_number():
    from api.domains.lp_planning import _planning_pdf_html
    html = _planning_pdf_html({
        "lp": {"name": "Anatoly Mazo"},
        "snapshot": {
            "title": "Anatoly Mazo — snapshot",
            "as_of": "2026-12-15",
            "annual_expenses": 200000,
            "notes": "",
            "rows": [],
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
    assert "background-color:#FFE08A" not in html
    assert html.index("LT gain") > html.index("Strategy number")


def test_old_pnl_actual_splits_without_changing_the_total():
    from api.domains.lp_planning import _actual_parts, _parts_total
    parts = _actual_parts({
        "section": "current",
        "label": "Anat Defensive",
        "capital_gains": 524200,
        "income_live": 21118.22,
    })
    assert parts["unsplit"] == 503081.78
    assert parts["income"] == 21118.22
    assert parts["lt"] is None and parts["st"] is None
    assert _parts_total(parts) == 524200
    split = _actual_parts({
        "section": "current",
        "label": "Anat Defensive",
        "capital_gains": 524200,
        "capital_gains_lt": 398200,
        "capital_gains_st": 104881.78,
        "income_live": 21118.22,
    })
    assert split["unsplit"] is None
    assert _parts_total(split) == 524200
    ira = _actual_parts({
        "section": "current",
        "label": "Natalia IRA",
        "realized_na": True,
        "capital_gains": 100,
        "income_live": 50,
    })
    assert _parts_total(ira) is None
