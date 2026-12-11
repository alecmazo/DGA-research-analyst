"""The local card uses Morgan Stanley's published target."""

from pathlib import Path

from api.domains.ms_target import target_from_note, target_from_rows

ROOT = Path(__file__).resolve().parents[1]


def test_the_newest_morgan_stanley_print_wins():
    rows = [
        {"firm": "JP Morgan", "currentPriceTarget": 148.5, "GradeDate": "2026-10-30", "ToGrade": "Overweight"},
        {"firm": "Morgan Stanley", "currentPriceTarget": 164.0, "GradeDate": "2026-06-29", "ToGrade": "Overweight"},
        {"firm": "Morgan Stanley", "currentPriceTarget": 154.0, "GradeDate": "2026-04-15", "ToGrade": "Overweight"},
    ]
    hit = target_from_rows(rows)
    assert hit["price"] == 164.0
    assert hit["date"] == "2026-06-29"
    assert hit["rating"] == "Overweight"


def test_a_blank_morgan_stanley_target_is_skipped():
    rows = [
        {"firm": "Morgan Stanley", "currentPriceTarget": 0, "GradeDate": "2026-12-01", "ToGrade": "Equal-Weight"},
        {"firm": "Morgan Stanley", "currentPriceTarget": 90, "GradeDate": "2026-08-01", "ToGrade": "Underweight"},
    ]
    assert target_from_rows(rows)["price"] == 90.0


def test_the_saved_note_row_is_the_fallback():
    note = (
        "| Firm | Rating | 12M Price Target | Date | Action |\n"
        "| Morgan Stanley | Overweight | $164.00 | 2026-06-29 | main |\n"
    )
    hit = target_from_note(note)
    assert hit["price"] == 164.0
    assert hit["rating"] == "Overweight"
    assert hit["date"] == "2026-06-29"
    assert target_from_note("no table here") is None


def test_the_local_card_names_the_morgan_stanley_column():
    page = (ROOT / "web/gp-app/src/components/desk/SavedReports.tsx").read_text(encoding="utf-8")
    assert "MS 12m TGT / Upside" in page
    assert "ms_price_target" in page
    server = (ROOT / "api/server.py").read_text(encoding="utf-8")
    assert "targets_for" in server
