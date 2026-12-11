from datetime import date, datetime
from pathlib import Path

from podcast_intel.tree import (
    call_is_current,
    call_label,
    followed_calls,
    group_calls,
    group_interviews,
    interview_folder,
    interview_label,
    recent_quarters,
    refresh_due,
    split_calls,
)


def test_interview_folders_prefer_channel_then_person():
    rows = [
        {"id": "a", "channel": "Acquired", "person": "Ben", "title": "NVIDIA", "created_at": "2026-03-02T00:00:00"},
        {"id": "b", "channel": "", "person": "Bill Ackman", "title": "CNBC hit", "published_at": "2026-01-15"},
        {"id": "c", "channel": "Acquired", "person": "", "title": "Costco", "created_at": "2026-05-01"},
        {"id": "d", "title": "No names", "source": "youtube"},
    ]
    folders = {f["label"]: f for f in group_interviews(rows)}
    assert set(folders) == {"Acquired", "Bill Ackman", "YouTube"}
    assert folders["Acquired"]["count"] == 2
    assert folders["Acquired"]["items"][0]["label"].startswith("2026-05-01")
    assert interview_folder(rows[1]) == "Bill Ackman"
    assert "Ben" in interview_label(rows[0], "Acquired")


def test_call_labels_name_the_source():
    rows = [
        {"ticker": "aapl", "quarter": "Q3 2026", "call_date": "2026-07-30", "source": "motley_fool", "chunks": 40},
        {"ticker": "AAPL", "quarter": "Q2 2026", "call_date": "2026-05-01", "source": "fmp", "chunks": 12},
        {"ticker": "MSFT", "quarter": "", "call_date": "", "source": "unknown", "chunks": 1},
    ]
    folders = {f["label"]: f for f in group_calls(rows)}
    assert list(folders) == ["AAPL", "MSFT"]
    assert folders["AAPL"]["count"] == 2
    assert folders["AAPL"]["items"][0]["label"] == "Q3 2026 · 2026-07-30 · Motley Fool"
    assert call_label(rows[2]) == "Undated"


def test_watchlist_calls_come_first_and_the_rest_stay_alphabetical():
    rows = [
        {"ticker": "MSFT", "quarter": "Q1 2026", "call_date": "2026-01-01", "chunks": 2},
        {"ticker": "AAPL", "quarter": "Q1 2026", "call_date": "2026-01-02", "chunks": 2},
        {"ticker": "NVDA", "quarter": "Q1 2026", "call_date": "2026-01-03", "chunks": 2},
        {"ticker": "COST", "quarter": "Q1 2026", "call_date": "2026-01-04", "chunks": 2},
    ]
    watch, rest = split_calls(group_calls(rows), ["nvda", "AAPL", "AAPL", "TSLA", ""])
    assert [folder["label"] for folder in watch] == ["NVDA", "AAPL"]
    assert [folder["label"] for folder in rest] == ["COST", "MSFT"]
    page = Path(__file__).resolve().parents[2] / "web/gp-app/src/components/transcripts/LibraryTree.tsx"
    src = page.read_text()
    assert 'title="Earnings calls from watchlist & saved reports"' in src
    assert "Refresh all" in src
    assert "since_year: 2023" in src
    assert 'title="Earnings calls"' in src
    transcripts = Path(__file__).resolve().parents[2] / "web/gp-app/src/pages/TranscriptsPage.tsx"
    assert "Earnings-call index" not in transcripts.read_text()
    ask = Path(__file__).resolve().parents[2] / "web/gp-app/src/components/transcripts/TranscriptAsk.tsx"
    assert "Earnings calls from watchlist & saved reports" in ask.read_text()


def test_followed_names_stay_listed_when_they_have_no_calls():
    rows = [
        {"ticker": "NVDA", "quarter": "2026Q1", "call_date": "2026-01-03", "chunks": 2},
        {"ticker": "COST", "quarter": "2026Q1", "call_date": "2026-01-04", "chunks": 2},
    ]
    followed, rest = followed_calls(group_calls(rows), ["nvda", "TSLA"], today=date(2026, 12, 11))
    assert [folder["label"] for folder in followed] == ["NVDA", "TSLA"]
    assert followed[1]["count"] == 0
    assert followed[1]["current"] is False
    assert followed[0]["current"] is False
    assert [folder["label"] for folder in rest] == ["COST"]


def test_checkmark_means_the_latest_call_is_indexed():
    today = date(2026, 12, 11)
    fresh = [{"ticker": "AAPL", "quarter": "2026Q3", "call_date": "2026-10-30", "chunks": 4}]
    stale = [{"ticker": "AAPL", "quarter": "2026Q1", "call_date": "2026-05-01", "chunks": 4}]
    old = [{"ticker": "AAPL", "quarter": "2022Q4", "call_date": "2022-11-01", "chunks": 1}]
    assert followed_calls(group_calls(fresh), ["AAPL"], today=today)[0][0]["current"] is True
    assert followed_calls(group_calls(stale), ["AAPL"], today=today)[0][0]["current"] is False
    assert followed_calls(group_calls(old), ["AAPL"], today=today)[0][0]["current"] is False
    assert call_is_current([], today=today) is False


def test_quarters_stop_before_2023():
    quarters = recent_quarters(datetime(2026, 12, 11), 40, include_current=False, min_year=2023)
    assert quarters[0] == (2026, 3)
    assert quarters[-1] == (2023, 1)
    assert all(year >= 2023 for year, _q in quarters)
    assert (2022, 4) not in quarters


def test_quarterly_refresh_runs_once_every_three_months():
    now = datetime(2026, 12, 11)
    assert refresh_due({}, now) is True
    assert refresh_due({"ts": "2026-12-01T00:00:00", "ok": True}, now) is False
    assert refresh_due({"ts": "2026-06-01T00:00:00", "ok": True}, now) is True
    assert refresh_due({"ts": "2026-12-11T10:00:00", "ok": None}, datetime(2026, 12, 11, 12, 0)) is False
    assert refresh_due({"ts": "2026-12-11T00:00:00", "ok": None}, datetime(2026, 12, 11, 8, 0)) is True
    assert refresh_due({"ts": "2026-12-10T00:00:00", "ok": False}, now) is False
    assert refresh_due({"ts": "2026-12-01T00:00:00", "ok": False}, now) is True
    server = Path(__file__).resolve().parents[2] / "api/server.py"
    src = server.read_text()
    assert "_CALL_REFRESH_DAYS = 90" in src
    assert "calls.followed_refresh" in src
    assert "_desk_followed_tickers" in src
    assert "gurufocus" not in src[src.index("def _desk_followed_tickers"):src.index("def _desk_followed_tickers") + 1800]
