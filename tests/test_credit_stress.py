"""Settlement stress is a price versus par. No spread is invented."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.domains import credit_analysis
from credit.stress import load_board, parse_contract, reset_cache, stress_board

XEROX = {
    "clearingDate": "2026-12-10",
    "eodPrice": "9.9393",
    "instrumentName": "XRX.SNRFOR.USD.XR14.100.2031-12-20",
    "name": "Xerox Corp",
}
XEROX_500 = {
    "clearingDate": "2026-12-10",
    "eodPrice": "12.6483",
    "instrumentName": "XRX.SNRFOR.USD.XR14.500.2031-12-20",
    "name": "Xerox Corp",
}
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
HERTZ_500 = {
    "clearingDate": "2026-12-10",
    "eodPrice": "15.1435",
    "instrumentName": "HTZ.SNRFOR.USD.XR14.500.2031-12-20",
    "name": "HERTZ CORP",
}
HERTZ = {
    "clearingDate": "2026-12-10",
    "eodPrice": "40.0000",
    "instrumentName": "HTZ.SNRFOR.USD.XR14.100.2031-12-20",
    "name": "HERTZ CORP",
}


@pytest.fixture(autouse=True)
def _clean():
    reset_cache()
    yield
    reset_cache()


def _board():
    rows = [parse_contract(item) for item in (XEROX, XEROX_500, ORACLE, ABBOTT, HERTZ, HERTZ_500)]
    return stress_board([row for row in rows if row])


def test_a_500_coupon_name_with_no_100_contract_still_leads():
    only = {
        "clearingDate": "2026-12-10",
        "eodPrice": "15.1435",
        "instrumentName": "F-HERTZ.SNRFOR.USD.XR14.500.2031-12-20",
        "name": "HERTZ CORP",
    }
    board = stress_board([parse_contract(only), parse_contract(ORACLE), parse_contract(ABBOTT)])
    assert board["rows"][0]["red"] == "F-HERTZ"
    assert board["rows"][0]["price"] is None
    assert board["rows"][0]["band"] == "through_500"
    assert board["through_500"] == 1
    assert board["standard_count"] == 2


def test_a_price_under_par_leads_and_a_spread_is_not_stored():
    board = _board()
    assert [row["red"] for row in board["rows"]] == ["XRX", "HTZ", "ORCLE", "ABT"]
    xerox = board["rows"][0]
    assert xerox["band"] == "through_500"
    assert xerox["price"] == "9.9393"
    assert xerox["price_500"] == "12.6483"
    assert "spread" not in xerox
    oracle = next(row for row in board["rows"] if row["red"] == "ORCLE")
    assert oracle["band"] == "through_100"
    assert oracle["price_500"] is None
    abbott = board["rows"][-1]
    assert abbott["band"] == "inside"
    assert board["below_par"] == 3
    assert board["through_500"] == 2
    assert board["median_price"] is not None


def test_a_spread_shaped_number_is_dropped():
    assert parse_contract({**ORACLE, "eodPrice": "404.935"}) is None
    assert parse_contract({"instrumentName": "NOT-A-CONTRACT", "eodPrice": "90", "clearingDate": "2026-12-10"}) is None


def test_loader_does_not_invent_a_row_when_the_file_fails():
    with pytest.raises(ValueError):
        load_board(lambda: [], now=1)
    load_board(lambda: [ORACLE, ABBOTT], now=1)
    board, stale = load_board(lambda: [], now=1 + 3 * 60 * 60 + 1)
    assert [row["red"] for row in board["rows"]] == ["ORCLE", "ABT"]
    assert stale


def test_route_puts_the_stressed_mark_first_and_names_the_source(monkeypatch):
    monkeypatch.setattr(
        "credit.stress.fetch_ice",
        lambda: [XEROX, XEROX_500, ORACLE, ABBOTT],
    )
    app = FastAPI()
    app.include_router(credit_analysis.create_router(lambda _request: {"role": "gp"}))
    client = TestClient(app)
    response = client.get("/api/credit/stress")
    assert response.status_code == 200
    body = response.json()
    assert body["source"] == "ICE Clear Credit settlement"
    assert "not a live CDS spread" in body["note"]
    assert body["rows"][0]["red"] == "XRX"
    assert body["rows"][0]["band"] == "through_500"
    assert body["through_500"] == 1
    assert body["below_par"] == 2
    assert all("spread" not in row for row in body["rows"])
    empty = client.get("/api/credit/stress")
    assert empty.json()["rows"][0]["red"] == "XRX"
