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
    assert "P&amp;L actual" in body
    assert "colPnlAct" in body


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
    assert "background-color:#FFE08A" in html
    assert html.index("P&amp;L actual") > html.index("Strategy number")
