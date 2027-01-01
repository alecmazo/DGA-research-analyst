"""DGA Value is the mean of the available Grok, Claude, and Astra targets."""

from pathlib import Path

from api.domains.dga_value import dga_value_from_engine_targets

ROOT = Path(__file__).resolve().parents[1]


def test_all_three_engines_average():
    assert dga_value_from_engine_targets(100, 130, 160) == 130.0


def test_missing_engine_uses_the_mean_of_the_rest():
    assert dga_value_from_engine_targets(100, None, 160) == 130.0
    assert dga_value_from_engine_targets(None, 120, 180) == 150.0


def test_one_engine_is_the_value():
    assert dga_value_from_engine_targets(None, 142.5, None) == 142.5
    assert dga_value_from_engine_targets(90, 0, -4) == 90.0


def test_no_engine_leaves_the_value_blank():
    assert dga_value_from_engine_targets(None, None, None) is None


def test_saved_reports_shows_dga_score_under_price():
    page = (ROOT / "web/gp-app/src/components/desk/SavedReports.tsx").read_text(encoding="utf-8")
    price_cell = page.split("<td className={styles.num}>", 1)[1].split("</td>", 1)[0]
    assert "fmtPx(price)" in price_cell
    assert "dga_score" in price_cell
    assert "DGA " in price_cell
    assert price_cell.index("fmtPx(price)") < price_cell.index("dga_score")
    server = (ROOT / "api/server.py").read_text(encoding="utf-8")
    assert "_attach_report_dga_scores" in server
    fin = (ROOT / "api/domains/_financials_body.py").read_text(encoding="utf-8")
    assert "def _attach_report_dga_scores" in fin
    dash = (ROOT / "web/gp-app/src/pages/financials/CompanyDashboard.tsx").read_text(encoding="utf-8")
    assert "Astra:" in dash
    assert "tg.astra" in dash
