"""CDS settlements stay labeled as end-of-day prices. No network."""

from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.domains import credit_analysis
from credit.cds import (
    CACHE_SECONDS,
    accept_live,
    board_rows,
    history,
    load_settlements,
    name_packet,
    on_the_run,
    parse_contract,
    remember,
    reset_books,
    series_stats,
)

ORACLE = {
    "clearingDate": "2026-12-10",
    "eodPrice": "88.4476",
    "instrumentName": "ORCLE.SNRFOR.USD.XR14.100.2031-12-20",
    "name": "Oracle Cop",
}
ABBOTT = {
    "clearingDate": "2026-12-10",
    "eodPrice": "102.7751",
    "instrumentName": "ABT.SNRFOR.USD.XR14.100.2031-12-20",
    "name": "Abbott Labs",
}
CAPITAL_ONE_500 = {
    "clearingDate": "2026-12-10",
    "eodPrice": "121.0470",
    "instrumentName": "ONENA.SNRFOR.USD.XR14.500.2031-12-20",
    "name": "Cap One Ntl Assn",
}
PRIOR = {
    "clearingDate": "2026-12-09",
    "eodPrice": "89.1000",
    "instrumentName": "ORCLE.SNRFOR.USD.XR14.100.2031-12-20",
    "name": "Oracle Cop",
}


@pytest.fixture(autouse=True)
def _clean():
    reset_books()
    yield
    reset_books()


def test_parse_keeps_the_cleared_price_and_drops_a_spread_shaped_row():
    row = parse_contract(ORACLE)
    assert row["red"] == "ORCLE"
    assert row["tier_label"] == "Senior"
    assert row["currency"] == "USD"
    assert row["doc"] == "XR14"
    assert row["coupon"] == "100"
    assert row["maturity"] == "2031-12-20"
    assert row["price"] == "88.4476"
    assert row["source"] == "ice_settlement"
    assert parse_contract({"instrumentName": "NOT-A-CONTRACT", "eodPrice": "404.935"}) is None
    assert parse_contract({**ORACLE, "eodPrice": "404.935"}) is None
    citi = parse_contract({
        "clearingDate": "2026-12-10",
        "eodPrice": "102.1000",
        "instrumentName": "C.SNRFOR.USD.XR14.100.2031-12-20",
        "name": "Citigroup",
    })
    assert citi["red"] == "C"
    air = parse_contract({
        "clearingDate": "2026-12-10",
        "eodPrice": "96.5000",
        "instrumentName": "AF-AirFrance.SNRFOR.EUR.MM.500.2031-12-20",
        "name": "Air France",
    })
    assert air["red"] == "AF-AIRFRANCE"
    levi = parse_contract({
        "clearingDate": "2026-12-10",
        "eodPrice": "99.1000",
        "instrumentName": "LEVI-+Co.SNRFOR.USD.XR14.500.2031-12-20",
        "name": "Levi Strauss",
    })
    assert levi["red"] == "LEVI-+CO"


def test_on_the_run_is_the_usd_senior_100_coupon():
    rows = [parse_contract(item) for item in (ORACLE, ABBOTT, CAPITAL_ONE_500)]
    board = on_the_run(rows)
    assert [row["red"] for row in board] == ["ABT", "ORCLE"]
    assert board_rows(rows, "oracle")[0]["price"] == "88.4476"
    assert len(board_rows(rows, "", scope="all")) == 3


def test_a_second_saved_day_is_the_only_change():
    remember([parse_contract(PRIOR), parse_contract(ORACLE)])
    points = history(ORACLE["instrumentName"])
    stats = series_stats(points)
    assert stats["days"] == 2
    assert stats["last"] == "88.4476"
    assert Decimal(stats["change"]) == Decimal("-0.6524")
    assert stats["high"] == "89.1000"
    assert stats["low"] == "88.4476"
    assert series_stats(points[:1])["change"] is None


def test_live_snap_requires_a_licensed_source():
    snap = accept_live({"red": "ORCLE", "source": "bloomberg_cman", "spread_bp": "404.935", "as_of": "2026-12-08"})
    assert snap["spread_bp"] == "404.935"
    assert snap["kind"] == "live"
    with pytest.raises(ValueError):
        accept_live({"red": "ORCLE", "source": "ice_settlement", "spread_bp": "404.935"})
    with pytest.raises(ValueError):
        accept_live({"red": "ORCLE", "source": "bloomberg_cman"})


def test_loader_does_not_invent_a_row_when_the_file_fails():
    def empty():
        return []

    with pytest.raises(ValueError):
        load_settlements(empty, now=1)
    load_settlements(lambda: [ORACLE], now=1)
    rows, stale, fresh = load_settlements(empty, now=1 + CACHE_SECONDS + 1)
    assert rows[0]["red"] == "ORCLE"
    assert stale
    assert fresh is False


def test_name_packet_does_not_turn_the_settlement_into_a_spread():
    rows = [parse_contract(ORACLE)]
    remember(rows)
    packet = name_packet(rows, "orcle")
    assert packet["focus"]["price"] == "88.4476"
    assert "spread" not in packet["focus"]
    assert packet["live"] is None
    assert packet["stats"]["change"] is None


def test_route_labels_the_file_and_leaves_live_empty(monkeypatch):
    monkeypatch.setattr(credit_analysis, "_connect", lambda: None)
    monkeypatch.setattr("credit.cds.fetch_ice", lambda: [ORACLE, ABBOTT])
    app = FastAPI()
    app.include_router(credit_analysis.create_router(lambda _request: {"role": "gp", "email": "a@dga.test"}))
    client = TestClient(app)
    listed = client.get("/api/credit/cds")
    assert listed.status_code == 200
    body = listed.json()
    assert body["live"] is False
    assert body["source"] == "ICE Clear Credit settlement"
    assert "not a live quote" in body["note"]
    assert "CMAN" in body["note"]
    oracle = next(row for row in body["rows"] if row["red"] == "ORCLE")
    assert oracle["price"] == "88.4476"
    assert oracle["live_spread_bp"] is None
    detail = client.get("/api/credit/cds/ORCLE")
    assert detail.status_code == 200
    assert detail.json()["stats"]["last"] == "88.4476"
    assert detail.json()["live"] is None
    posted = client.post(
        "/api/credit/cds/live",
        json={"red": "ORCLE", "source": "bloomberg_cman", "spread_bp": "404.935", "as_of": "2026-12-08T16:30:00"},
    )
    assert posted.status_code == 200
    again = client.get("/api/credit/cds/ORCLE")
    assert again.json()["live"]["source"] == "bloomberg_cman"
    assert again.json()["live"]["spread_bp"] == "404.935"
    assert again.json()["focus"]["price"] == "88.4476"
    refused = client.post("/api/credit/cds/live", json={"red": "ORCLE", "source": "ice_settlement", "price": "88.4476"})
    assert refused.status_code == 400
