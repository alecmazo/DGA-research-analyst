"""Index drawdown buckets, summary math, and Desk routes. No network."""
from __future__ import annotations

import datetime as dt
import sys
import time
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from api.domains import index_drawdowns as dd


AS_OF = dt.date(2026, 12, 15)


def _row(ticker, pct_off, sector="Information Technology", **extra):
    rec = {
        "ticker": ticker,
        "company": extra.get("company", ticker),
        "sector": sector,
        "pct_off": pct_off,
        "high_date": extra.get("high_date", "2026-03-02"),
        "close": extra.get("close", 10.0),
        "high_close": extra.get("high_close", 20.0),
        "bucket": dd.bucket(pct_off),
        "first_date": extra.get("first_date", "2026-01-02"),
        "last_date": extra.get("last_date", "2026-12-15"),
    }
    rec.update({k: v for k, v in extra.items() if k in rec})
    return rec


def test_bucket_boundaries():
    assert dd.bucket(9.99) == "0-10%"
    assert dd.bucket(10) == "10-20%"
    assert dd.bucket(19.99) == "10-20%"
    assert dd.bucket(20) == "20-30%"
    assert dd.bucket(50) == "50-60%"
    assert dd.bucket(60) == "50-60%"
    assert dd.bucket(60.01) == ">60%"


def test_summary_math_and_sector_breakdown():
    rows = [
        _row("AAA", 5.0, "Financials"),
        _row("BBB", 15.0, "Financials"),
        _row("CCC", 25.0, "Financials"),
        _row("DDD", 45.0, "Health Care"),
        _row("EEE", 60.0, "Health Care"),
        _row("FFF", 60.01, "Health Care"),
        _row("GGG", 33.3, "Industrials"),
    ]
    packed = dd.summarize_rows(rows, constituents=8)
    s = packed["summary"]
    assert s["constituents"] == 8
    assert s["analyzed"] == 7
    # 25, 45, 60, 33.3 — 60 is inside 20-60; 60.01 is over.
    assert s["in_20_60"] == 4
    assert s["pct_in_20_60"] == 57.1
    assert s["over_60"] == 1
    assert s["pct_over_60"] == 14.3
    assert s["at_least_20"] == 5
    assert s["pct_at_least_20"] == 71.4
    assert s["median_pct_off"] == 33.3

    counts = {b["bucket"]: b["count"] for b in packed["buckets"]}
    assert counts == {
        "0-10%": 1,
        "10-20%": 1,
        "20-30%": 1,
        "30-40%": 1,
        "40-50%": 1,
        "50-60%": 1,
        ">60%": 1,
    }

    sectors = {r["sector"]: r for r in packed["sectors"]}
    assert sectors["Financials"]["members"] == 3
    assert sectors["Financials"]["in_20_60"] == 1
    assert sectors["Financials"]["share_of_sector_pct"] == 33.3
    assert sectors["Health Care"]["in_20_60"] == 2
    assert sectors["Health Care"]["over_60"] == 1
    assert packed["sectors"][0]["in_20_60"] >= packed["sectors"][-1]["in_20_60"]

    names = [r["ticker"] for r in packed["names_20_60"]]
    assert names == ["EEE", "DDD", "GGG", "CCC"]
    assert packed["names_over_60"][0]["ticker"] == "FFF"


def test_score_history_uses_closes_from_jan_2_and_rejects_stale():
    closes = [
        (dt.date(2026, 1, 1), 50.0),  # before the high window
        (dt.date(2026, 1, 2), 100.0),
        (dt.date(2026, 6, 1), 80.0),
        (dt.date(2026, 12, 15), 70.0),
    ]
    scored = dd.score_history(closes, AS_OF)
    assert scored["stale"] is False
    assert scored["high_close"] == 100.0
    assert scored["high_date"] == "2026-01-02"
    assert scored["pct_off"] == 30.0
    assert scored["bucket"] == "30-40%"

    stale = dd.score_history(closes[:-1], AS_OF)
    assert stale["stale"] is True


def test_year_is_taken_from_the_as_of_date():
    assert dd.high_from(dt.date(2027, 3, 1)) == dt.date(2027, 1, 2)
    assert "2027-01-02" in dd.method_text(dt.date(2027, 3, 1))
    assert dd.late_start_cutoff(dt.date(2027, 3, 1)) == "2027-01-05"


def _fake_result(index: str) -> dict:
    rows = [_row("AAA", 25.0), _row("BBB", 8.0)]
    return dd.build_result(
        index=index,
        as_of=AS_OF,
        source={"constituents": "test", "constituents_url": "", "prices": "fixed"},
        rows=rows,
        failures=[],
        excluded=[],
        notes=[],
        stale=[],
        constituents=2,
    )


def _client(monkeypatch):
    import api.server as server
    import auth_v2

    monkeypatch.setattr(
        auth_v2,
        "verify_token",
        lambda tok: (
            {
                "role": "gp",
                "lp_id": "gp_alec",
                "email": "gp@example.com",
                "name": "GP",
                "fund_memberships": {},
                "managed_account_ids": [],
            }
            if tok == "desk-token"
            else None
        ),
    )
    store: dict = {}
    monkeypatch.setattr(server, "_kv_get", lambda key: store.get(key))
    monkeypatch.setattr(server, "_kv_put", lambda key, value: store.__setitem__(key, value) or True)
    dd.B._kv_get = server._kv_get
    dd.B._kv_put = server._kv_put
    return TestClient(server.app), store


def test_three_endpoints_reject_without_v2_token(monkeypatch):
    client, _store = _client(monkeypatch)
    for method, path in (
        ("post", "/api/index-drawdowns/refresh"),
        ("get", "/api/index-drawdowns/status"),
        ("get", "/api/index-drawdowns/latest"),
    ):
        res = getattr(client, method)(path)
        assert res.status_code == 401, path
    src = (ROOT / "api" / "server.py").read_text(encoding="utf-8")
    public = src[src.index("_PUBLIC_PATHS = {"): src.index("}", src.index("_PUBLIC_PATHS = {"))]
    assert "/api/index-drawdowns" not in public


def test_refresh_does_not_start_a_second_job(monkeypatch):
    dd.reset_job_state_for_tests()
    started = []

    def slow_compute(index, as_of=None):
        started.append(index)
        time.sleep(0.15)
        return _fake_result(index)

    dd.set_compute_fn_for_tests(slow_compute)
    try:
        client, store = _client(monkeypatch)
        headers = {"x-auth-v2-token": "desk-token"}
        first = client.post("/api/index-drawdowns/refresh", headers=headers)
        assert first.status_code == 200
        body = first.json()
        assert body["started"] is True
        assert body["running"] is True
        second = client.post("/api/index-drawdowns/refresh", headers=headers)
        assert second.status_code == 200
        again = second.json()
        assert again["started"] is False
        assert again["running"] is True

        deadline = time.time() + 5
        status = {}
        while time.time() < deadline:
            status = client.get("/api/index-drawdowns/status", headers=headers).json()
            if not status.get("running"):
                break
            time.sleep(0.05)
        assert status.get("running") is False
        assert started == ["sp500", "ndx", "dji", "rut"]
        latest = client.get("/api/index-drawdowns/latest", headers=headers).json()
        assert latest["exists"] is True
        assert set(latest["indexes"]) == {"sp500", "ndx", "dji", "rut"}
        assert store["index_drawdowns.latest.dji"]["summary"]["in_20_60"] == 1
    finally:
        dd.set_compute_fn_for_tests(None)
        dd.reset_job_state_for_tests()


def test_failed_index_keeps_the_last_good_cache(monkeypatch):
    dd.reset_job_state_for_tests()
    prior = _fake_result("dji")
    prior["as_of"] = "2026-12-14"

    def compute(index, as_of=None):
        if index == "dji":
            raise RuntimeError("yahoo down")
        return _fake_result(index)

    dd.set_compute_fn_for_tests(compute)
    try:
        client, store = _client(monkeypatch)
        dd._store("dji", prior)
        headers = {"x-auth-v2-token": "desk-token"}
        client.post("/api/index-drawdowns/refresh", headers=headers)
        deadline = time.time() + 5
        status = {}
        while time.time() < deadline:
            status = client.get("/api/index-drawdowns/status", headers=headers).json()
            if not status.get("running"):
                break
            time.sleep(0.05)
        assert "dji:" in (status.get("error") or "")
        assert store["index_drawdowns.latest.dji"]["as_of"] == "2026-12-14"
        latest = client.get("/api/index-drawdowns/latest", headers=headers).json()
        assert latest["indexes"]["dji"]["as_of"] == "2026-12-14"
        assert latest["indexes"]["sp500"]["as_of"] == "2026-12-15"
    finally:
        dd.set_compute_fn_for_tests(None)
        dd.reset_job_state_for_tests()


def test_desk_card_and_refresh_wiring():
    board = (ROOT / "web/gp-app/src/components/desk/DeskBoard.tsx").read_text(encoding="utf-8")
    desk = (ROOT / "web/gp-app/src/pages/DeskPage.tsx").read_text(encoding="utf-8")
    card = (ROOT / "web/gp-app/src/components/desk/IndexDrawdownCard.tsx").read_text(encoding="utf-8")
    assert "| 'drawdowns'" in board
    assert "drawdowns: { x: 0, y: 792, w: 1172, h: 528 }" in board
    assert "pulse: { x: 0, y: 612, w: 281, h: 280, collapsed: true }" in board
    assert "title: 'Index drawdown analysis'" in desk
    assert "title: 'Morning note'" in desk
    assert "kickIndexDrawdownRefresh" in desk
    assert "PAGE = 50" in card
    assert "computing…" in card
    assert "/api/index-drawdowns/latest" in card
    assert "req ==" not in card
