"""Graphic research notes on the Desk can be printed and emailed."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_graphic_print_html_keeps_the_page_and_drops_scripts():
    from api.domains.desk_notes import graphic_print_html, note_filename

    raw = (
        "<!DOCTYPE html><html><head><title>Note</title></head>"
        "<body><svg></svg><script>alert(1)</script><p>Chart stays.</p></body></html>"
    )
    doc = graphic_print_html(raw, "Fannie note", autoprint=True)
    assert "<svg></svg>" in doc
    assert "Chart stays." in doc
    assert "alert(1)" not in doc
    assert "print-color-adjust:exact" in doc
    assert "window.print()" in doc
    assert note_filename("Fannie Mae & Freddie Mac", "pdf") == "DGA_Capital_Fannie_Mae_Freddie_Mac.pdf"


def test_research_notes_card_can_print_and_email_graphic_notes():
    card = (ROOT / "web/gp-app/src/components/desk/ResearchNotesCard.tsx").read_text()
    server = (ROOT / "api/server.py").read_text()
    assert "Print" in card and "Email" in card
    assert "/email" in card
    assert "printGraphicNote" in card
    assert '@app.post("/api/finance-manager/notes/{note_id}/email")' in server
    assert '@app.get("/api/finance-manager/notes/{note_id}/print")' in server
    assert "apiRetry" in card
    assert "delayAfterWatchlist" in card
    assert "Retry" in card
    pulse = (ROOT / "web/gp-app/src/components/desk/MarketPulse.tsx").read_text()
    assert "apiRetry" in pulse
    assert 'WEB_BUILD_VERSION = "ui913-20270101-analyze-disclaimer"' in server
    assert "def _desk_notes_read_direct" in server
