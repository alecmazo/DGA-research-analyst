"""Saved Reports shows the GPT Astra target beside Grok and Claude."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_saved_reports_shows_astra_target_and_upside():
    page = (ROOT / "web/gp-app/src/components/desk/SavedReports.tsx").read_text(encoding="utf-8")
    css = (ROOT / "web/gp-app/src/components/desk/deskWidgets.module.css").read_text(encoding="utf-8")
    assert "astra_price_target" in page
    assert "astra_upside_pct" in page
    assert "mark: 'O'" in page
    assert "GPT Astra 12m PT vs live last" in page
    assert ".tgtO" in css
    server = (ROOT / "api/server.py").read_text(encoding="utf-8")
    assert '"astra_price_target": pt_as' in server
    assert '"astra_upside_pct": up_as' in server
