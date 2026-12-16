"""The account letter keeps the period books and the cover letter."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _pdf_text(raw: bytes) -> str:
    return raw.decode("latin1", "replace")


def test_period_books_tie_and_the_letter_is_on_the_page():
    from api.domains.investor_letter import reconcile, render_investor_letter, slice_months
    monthly = [
        {"label": "Jan", "month": 1, "return_pct": 4.0, "beg_balance": 1000, "end_balance": 1040,
         "market_change": 40, "perf_detail": {"deposits": 0, "withdrawals": 0}, "spy_ytd_pct": 1.0},
        {"label": "Apr", "month": 4, "return_pct": 2.0, "beg_balance": 1100, "end_balance": 1172,
         "market_change": 22, "perf_detail": {"deposits": 50, "withdrawals": 0}, "spy_ytd_pct": 3.0},
        {"label": "May", "month": 5, "return_pct": -1.0, "beg_balance": 1172, "end_balance": 1160.28,
         "market_change": -11.72, "perf_detail": {"deposits": 0, "withdrawals": 0}, "spy_ytd_pct": 2.5},
    ]
    q2 = slice_months(monthly, "Q2")
    assert [m["label"] for m in q2] == ["Apr", "May"]
    rec = reconcile(q2)
    assert rec["ties"]
    assert abs(rec["begin"] - 1100) < 0.01
    assert abs(rec["end"] - 1160.28) < 0.01
    books = {
        "name": "Anat Defensive",
        "short_name": "ANAT-DEF",
        "fund_type": "managed_account",
        "period": "Q2",
        "period_label": "Q2 2026",
        "inception": "2026-01-01",
        "fee_pct": 0.01,
        "months": q2,
        "reconcile": rec,
        "spy_return_pct": 1.5,
        "alpha_pct": rec["return_pct"] - 1.5,
        "tax": {"income": 12.5, "sell_proceeds": 400, "fees": 0, "tax_withheld": 0, "months": ["2026-04"]},
        "activity": [],
        "positions": [],
        "flows": [],
        "lps": [],
        "prepared": "December 15, 2026",
    }
    pdf = render_investor_letter(books, "Partners,\n\nThe book was quiet in the spring.")
    assert pdf.startswith(b"%PDF")
    text = _pdf_text(pdf)
    assert "The book was quiet in the spring" in text
    assert "Q2 2026" in text
    assert "DGA CAPITAL" in text
    assert "The identity ties" in text
    assert "Fidelity" in text


def test_semi_annual_is_the_first_half():
    from api.domains.investor_letter import period_key, render_investor_letter, slice_months
    assert period_key("semi-annual") == "H1"
    monthly = [
        {"label": "Jan", "month": 1, "return_pct": 1.0, "beg_balance": 100, "end_balance": 101,
         "perf_detail": {"deposits": 0, "withdrawals": 0}},
        {"label": "Jun", "month": 6, "return_pct": 2.0, "beg_balance": 101, "end_balance": 103.02,
         "perf_detail": {"deposits": 0, "withdrawals": 0}},
        {"label": "Jul", "month": 7, "return_pct": -1.0, "beg_balance": 103.02, "end_balance": 102,
         "perf_detail": {"deposits": 0, "withdrawals": 0}},
    ]
    half = slice_months(monthly, "H1")
    assert [m["label"] for m in half] == ["Jan", "Jun"]
    books = {
        "name": "Anat Defensive",
        "short_name": "ANAT-DEF",
        "fund_type": "managed_account",
        "period": "H1",
        "period_label": "Semi-annual 2026",
        "months": half,
        "reconcile": None,
        "tax": {},
        "activity": [],
        "positions": [],
        "flows": [],
        "lps": [],
        "prepared": "December 15, 2026",
    }
    text = render_investor_letter(books, "").decode("latin1", "replace")
    assert "Semi-annual 2026" in text


def test_the_letter_route_can_stream_the_pdf():
    src = (ROOT / "api/server.py").read_text()
    head, fn = src.split("def fund_investor_letter", 1)
    fn = fn.split("\ndef ", 1)[0]
    assert "StreamingResponse" in head
    assert "return StreamingResponse(" in fn


def test_the_menu_and_the_half_card_are_on_the_account_page():
    page = (ROOT / "web/gp-app/src/pages/fund/ManagedDetail.tsx").read_text()
    lp = (ROOT / "web/gp-app/src/pages/fund/LpDetail.tsx").read_text()
    chrome = (ROOT / "web/gp-app/src/pages/fund/AccountChrome.tsx").read_text()
    assert "halfRow" in page
    body = page.split("return (", 1)[1]
    assert body.index("Monthly Performance YTD") < body.index("<InvestorLetterPanel")
    assert "onReportPeriod" in page
    assert "onReportPeriod" in lp
    assert "Financial Reports" in chrome
    assert 'value="H1"' in chrome
    assert "Semi-annual" in chrome
    panel = (ROOT / "web/gp-app/src/pages/fund/InvestorLetterPanel.tsx").read_text()
    assert "Generate Report" in panel
    assert "Semi-annual" in panel
    server = (ROOT / "api/server.py").read_text()
    assert '/api/fund/investor-letter' in server
