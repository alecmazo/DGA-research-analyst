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
    assert "S&P 500" in text
    assert "S&amp;P" not in text
    assert text.index("Performance") < text.index("The book was quiet in the spring")
    assert "Period return by quarter" in text
    assert "Period return by month" not in text
    assert "Quarterly book" in text
    assert "Monthly book" not in text
    assert "Q2" in text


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


def test_quarter_return_compounds_the_months_in_that_quarter():
    from api.domains.investor_letter import quarter_rows
    rows = quarter_rows([
        {"month": 4, "return_pct": 2.0, "beg_balance": 1100, "end_balance": 1172, "spy_ytd_pct": 3.0},
        {"month": 5, "return_pct": -1.0, "beg_balance": 1172, "end_balance": 1160.28, "spy_ytd_pct": 2.5},
        {"month": 7, "return_pct": 1.0, "beg_balance": 1160.28, "end_balance": 1171.88, "spy_ytd_pct": 4.0},
    ], spy_before=1.0)
    assert [r["label"] for r in rows] == ["Q2", "Q3"]
    assert abs(rows[0]["return_pct"] - ((1.02 * 0.99) - 1.0) * 100.0) < 1e-9
    assert abs(rows[0]["beg_balance"] - 1100) < 0.01
    assert abs(rows[0]["end_balance"] - 1160.28) < 0.01
    # Q2 S&P is the move from the prior YTD of 1.0 to the May YTD of 2.5.
    assert abs(rows[0]["spy_return_pct"] - ((1.025 / 1.01) - 1.0) * 100.0) < 1e-9
    assert abs(rows[1]["spy_return_pct"] - ((1.04 / 1.025) - 1.0) * 100.0) < 1e-9


def test_large_holdings_keep_a_thesis_and_cash_sits_above_the_tax_block():
    from api.domains.investor_letter import _thesis_from_report, render_investor_letter
    note = """
**Rating:** BUY | **12-Month Price Target:** $95

### SECTION 1 — INVESTMENT SUMMARY

**Our View in One Paragraph**
We own it because the franchise still compounds and the multiple is low.

**The 30-Second Pitch:**
The franchise compounds. That is the reason to own it.[[1]](https://example.com/note)

### SECTION 2 — RECENT DEVELOPMENTS
- A headline that must stay out of the recap.
"""
    assert _thesis_from_report(note).startswith("The franchise compounds.")
    assert "example.com" not in _thesis_from_report(note)
    spilled = note + "\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\nSECTION 2 — RECENT DEVELOPMENTS\n- A headline.\n"
    clean = _thesis_from_report(spilled)
    assert "SECTION 2" not in clean
    assert "RECENT DEVELOPMENTS" not in clean
    assert "━" not in clean
    books = {
        "name": "Anat Defensive",
        "short_name": "ANAT-DEF",
        "fund_type": "managed_account",
        "period": "Q1",
        "period_label": "Q1 2026",
        "months": [],
        "reconcile": None,
        "tax": {"income": 1, "sell_proceeds": 2, "fees": 0, "tax_withheld": 0, "months": []},
        "activity": [{"date": "2026-02-01", "type": "DIVIDEND", "symbol": "BIG", "units": 1, "price": 10, "amount": 4}],
        "positions": [
            {"symbol": "BIG", "name": "Big Co", "qty": 10, "price": 80, "mv": 800, "cost": 500,
             "thesis": "The franchise compounds.", "price_target": 100, "upside_pct": 10},
            {"symbol": "SMALL", "name": "Small Co", "qty": 1, "price": 10, "mv": 10, "cost": 10,
             "thesis": "Do not print me.", "price_target": 12},
            {"symbol": "SPAXX", "name": "Cash", "asset_class": "cash", "qty": 190, "price": 1, "mv": 190, "cost": 190},
        ],
        "flows": [{"date": "2026-01-15", "action": "Contribution", "symbol": "", "amount": 25}],
        "lps": [],
        "prepared": "December 15, 2026",
    }
    text = render_investor_letter(books, "").decode("latin1", "replace")
    hold = text.index("Holdings")
    why = text.index("Why we hold these")
    tax = text.index("Tax activity")
    sales = text.index("Sales, dividends, and fees")
    cash = text.index("External cash")
    assert hold < why < cash < tax < sales
    assert text.index("Performance") < text.index("No cover letter was written")
    recap = text[why:tax]
    assert "BIG" in recap
    assert "The franchise compounds." in recap
    assert "+25.0% upside" in recap
    assert "SMALL" not in recap
    assert "Do not print me." not in text


def test_the_word_file_is_named_for_the_account_and_keeps_the_letter():
    import io
    import zipfile
    from api.domains.investor_letter import letter_filename, render_investor_letter_docx
    books = {
        "name": "Anat Defensive",
        "short_name": "ANAT-DEF",
        "fund_type": "managed_account",
        "period": "Q1",
        "year": 2026,
        "period_label": "Q1 2026",
        "prepared": "December 15, 2026",
        "months": [],
        "reconcile": None,
        "tax": {},
        "activity": [],
        "positions": [
            {"symbol": "WFC", "name": "Wells Fargo", "qty": 10, "price": 80, "mv": 800,
             "thesis": "The franchise compounds.", "price_target": 100},
        ],
        "flows": [],
        "lps": [],
    }
    assert letter_filename(books) == "ANAT-DEF_Q1_2026_Financial_Report.docx"
    raw = render_investor_letter_docx(books, "Partners,\n\nThe book was quiet.")
    assert raw.startswith(b"PK")
    xml = zipfile.ZipFile(io.BytesIO(raw)).read("word/document.xml").decode("utf-8")
    assert "The book was quiet." in xml
    assert "The franchise compounds." in xml
    assert "+25.0% upside" in xml
    src = (ROOT / "api/domains/investor_letter.py").read_text()
    assert 'DROPBOX_FOLDER = "Financial Report"' in src
    panel = (ROOT / "web/gp-app/src/pages/fund/InvestorLetterPanel.tsx").read_text()
    assert "Saved reports" in panel
    assert "openSaved" in panel
    assert "Financial Report" in panel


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
    assert body.index("Monthly Performance YTD") < body.index("YTD Attribution (per-stock contribution)")
    assert body.index("YTD Attribution (per-stock contribution)") < body.index("<FundPositionsTable")
    assert body.index("<FundPositionsTable") < body.index("<RebalanceCard")
    assert body.index("<RebalanceCard") < body.index("All-Time Performance")
    assert body.index("All-Time Performance") < body.index("<InvestorLetterPanel")
    assert body.index("<InvestorLetterPanel") < body.index("YTD Cash Flows")
    assert "onReportPeriod" in page
    assert "onReportPeriod" in lp
    assert "Financial Reports" in chrome
    assert 'value="H1"' in chrome
    assert "Semi-annual" in chrome
    panel = (ROOT / "web/gp-app/src/pages/fund/InvestorLetterPanel.tsx").read_text()
    assert "Generate Report" in panel
    assert "Import Word" in panel
    assert "Gamma Presentation" in panel
    assert "Semi-annual" in panel
    server = (ROOT / "api/server.py").read_text()
    assert '/api/fund/investor-letter' in server
    assert '/api/fund/investor-letter/import' in server
    assert '/api/fund/investor-letter/gamma' in server
    assert '/api/fund/investor-letter/save' in server
    assert '/api/fund/investor-letters/book' in server
    assert '_partition_fund_rows(rows, bool(claims.get("demo_mode")))' in server
    assert '_require_letter_fund_lane' in server
    desk = (ROOT / "web/gp-app/src/components/desk/AccountReportsCard.tsx").read_text()
    page = (ROOT / "web/gp-app/src/pages/DeskPage.tsx").read_text()
    assert "Generate Report" in desk
    assert "Generate Gamma" in desk
    assert "Semi-annual" in desk
    assert "Annual" in desk
    assert "GP note" in desk
    assert "Whole book" in desk
    assert "Account Reports" in page
    assert "AccountReportsCard" in page


def test_imported_word_keeps_letter_and_notes_formatting():
    import io
    import zipfile
    from docx import Document
    from api.domains.investor_letter import (
        parse_letter_docx, render_investor_letter, render_investor_letter_docx,
    )

    src = Document()
    src.add_heading("Letter", level=1)
    para = src.add_paragraph()
    run = para.add_run("The book was quiet.")
    run.bold = True
    run.italic = True
    under = src.add_paragraph().add_run("Hold the cash.")
    under.underline = True
    src.add_heading("Important notes", level=1)
    note = src.add_paragraph().add_run("Do not sell the preferreds.")
    note.bold = True
    src.add_heading("Performance", level=1)
    src.add_paragraph("This table must stay out of the letter.")
    buf = io.BytesIO()
    src.save(buf)
    parsed = parse_letter_docx(buf.getvalue())
    assert "The book was quiet." in parsed["letter"]
    assert "Hold the cash." in parsed["letter"]
    assert "Do not sell the preferreds." in parsed["notes"]
    assert "This table must stay out" not in parsed["letter"]
    assert "This table must stay out" not in parsed["notes"]
    assert parsed["letter_blocks"][0]["runs"][0]["bold"] is True
    assert parsed["letter_blocks"][0]["runs"][0]["italic"] is True
    assert parsed["letter_blocks"][1]["runs"][0]["underline"] is True
    assert parsed["notes_blocks"][0]["runs"][0]["bold"] is True

    books = {
        "name": "Anat Defensive",
        "short_name": "ANAT-DEF",
        "fund_type": "managed_account",
        "period": "Q1",
        "year": 2026,
        "period_label": "Q1 2026",
        "prepared": "December 15, 2026",
        "months": [],
        "reconcile": None,
        "tax": {},
        "activity": [],
        "positions": [],
        "flows": [],
        "lps": [],
    }
    pdf = render_investor_letter(
        books, parsed["letter"], parsed["notes"],
        parsed["letter_blocks"], parsed["notes_blocks"],
    )
    text = pdf.decode("latin1", "replace")
    assert "The book was quiet." in text
    assert "Important notes" in text
    assert "Do not sell the preferreds." in text
    assert "/F2 11 Tf" in text and "(The book was quiet.)" in text
    raw = render_investor_letter_docx(
        books, parsed["letter"], parsed["notes"],
        parsed["letter_blocks"], parsed["notes_blocks"],
    )
    xml = zipfile.ZipFile(io.BytesIO(raw)).read("word/document.xml").decode("utf-8")
    assert "The book was quiet." in xml
    assert "Do not sell the preferreds." in xml
    assert "w:b" in xml
    assert "w:i" in xml
    assert "w:u" in xml


def test_gamma_prompt_uses_the_annual_review_and_the_books():
    from api.domains.investor_letter_gamma import ANNUAL_TEMPLATE_ID, presentation_prompt
    assert ANNUAL_TEMPLATE_ID == "g_q930x3zqo0g5oyg"
    prompt = presentation_prompt(
        {
            "name": "Anat Defensive",
            "short_name": "ANAT-DEF",
            "period_label": "Q1 2026",
            "prepared": "December 15, 2026",
            "reconcile": {"begin": 1000, "end": 1100, "return_pct": 10},
            "spy_return_pct": 4,
            "alpha_pct": 6,
            "months": [{"label": "Jan", "beg_balance": 1000, "end_balance": 1100, "return_pct": 10}],
            "positions": [{"symbol": "WFC", "name": "Wells Fargo", "qty": 10, "mv": 800, "pl": 40}],
            "tax": {"income": 12, "sell_proceeds": 0, "fees": 0, "tax_withheld": 0},
        },
        "Partners, the book was quiet.",
        "Keep the preferreds.",
    )
    assert "Follow this template's structure and visual style exactly" in prompt
    assert "Partners, the book was quiet." in prompt
    assert "Keep the preferreds." in prompt
    assert "10.00%" in prompt
    assert "WFC" in prompt
    assert "Do not invent figures" in prompt
    src = (ROOT / "api/domains/investor_letter_gamma.py").read_text()
    assert "https://public-api.gamma.app/v1.0/agent/generations" in src
    assert "templateId" in src
    assert "themeId" not in src
    assert "DGA-Capital-Server/1.0" in src


def test_gamma_request_sends_a_user_agent_cloudflare_accepts(monkeypatch):
    import io
    import urllib.request
    from api.domains import investor_letter_gamma as gamma

    seen = []

    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(req, timeout=0):
        seen.append(req)
        if req.get_method() == "POST":
            return _Resp(b'{"generationId":"gen_abc123"}')
        return _Resp(b'{"status":"completed","gamma":{"gammaUrl":"https://gamma.app/docs/x"}}')

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    generation_id = gamma.start_presentation("Brief.", "Review", api_key="test-key")
    polled = gamma.poll_presentation(generation_id, "test-key")
    assert generation_id == "gen_abc123"
    assert polled["gamma_url"] == "https://gamma.app/docs/x"
    assert len(seen) == 2
    for req in seen:
        assert req.get_header("User-agent") == "DGA-Capital-Server/1.0"
        assert req.get_header("X-api-key") == "test-key"
