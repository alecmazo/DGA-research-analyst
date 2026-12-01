"""Foreign-issuer safety: non-USD companyfacts are not stored as dollars."""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import sec_edgar_xbrl as edgar

FIX = Path(__file__).resolve().parent / "fixtures" / "foreign"


def _load(name: str) -> dict:
    return json.loads((FIX / name).read_text())


def _history(monkeypatch, ticker: str, facts_name: str, subs_name: str) -> dict:
    monkeypatch.setattr(edgar, "resolve_cik", lambda *a, **k: "0000000001")
    monkeypatch.setattr(edgar, "fetch_company_facts", lambda *a, **k: _load(facts_name))
    monkeypatch.setattr(edgar, "fetch_submissions", lambda *a, **k: _load(subs_name))
    return edgar.extract_financials_history(ticker, user_agent="DGA Test test@example.com")


def test_usd_request_does_not_fall_back_to_eur():
    facts = _load("asml_companyfacts.json")
    rows = edgar._iter_facts(facts, "Revenues", ("USD",))
    assert rows == []
    eur = edgar._iter_facts(facts, "Revenues", ("EUR",))
    assert eur and eur[0]["val"] == 32667300000
    assert eur[0]["_unit"] == "EUR"


def test_asml_sony_tsm_store_nothing(monkeypatch):
    for ticker, facts, subs in (
        ("ASML", "asml_companyfacts.json", "asml_submissions.json"),
        ("SONY", "sony_companyfacts.json", "sony_submissions.json"),
        ("TSM", "tsm_companyfacts.json", "tsm_submissions.json"),
    ):
        out = _history(monkeypatch, ticker, facts, subs)
        assert out["rows"] == [], ticker
        assert out["foreign_non_usd"] is True
        blob = json.dumps(out)
        assert "32667300000" not in blob
        assert "8993000000000" not in blob


def test_aapl_and_shop_still_return_usd_rows(monkeypatch):
    aapl = _history(monkeypatch, "AAPL", "aapl_companyfacts.json", "aapl_submissions.json")
    assert aapl.get("foreign_non_usd") is not True
    assert any(r.get("Revenue") == 416161000000 for r in aapl["rows"])

    shop = _history(monkeypatch, "SHOP", "shop_companyfacts.json", "shop_submissions.json")
    assert shop.get("foreign_non_usd") is not True
    assert any(r.get("Revenue") == 11000000000 for r in shop["rows"])
    filing = edgar.latest_annual_filing(_load("shop_submissions.json"), asof="2026-12-01")
    assert filing["form"] == "10-K"
    assert filing["fresh"] is True


def test_stale_20f_is_not_fresh():
    subs = {
        "filings": {"recent": {
            "form": ["20-F"],
            "filingDate": ["2020-06-01"],
            "reportDate": ["2019-12-31"],
            "accessionNumber": ["0000000000-20-000001"],
        }}
    }
    filing = edgar.latest_annual_filing(subs, asof="2026-12-01")
    assert filing["form"] == "20-F"
    assert filing["fresh"] is False


def test_sync_marks_foreign_and_does_not_store():
    """The financials body is exec'd into the server, so run the one function."""
    import ast

    src = (Path(__file__).resolve().parents[1] / "api/domains/_financials_body.py").read_text()
    mod = ast.parse(src)
    fn = next(n for n in mod.body if isinstance(n, ast.FunctionDef) and n.name == "_sync_one_ticker_financials")
    stored: list = []
    marked: list = []

    def _extract(ticker, years_back=10, user_agent=None):
        return {
            "ticker": ticker, "cik": "1", "entity_name": "ASML",
            "rows": [{"Revenue": 32667300000, "end": "2025-12-31", "fy": 2025,
                      "fp": "FY", "period_type": "annual"}],
            "errors": ["foreign_non_usd"], "foreign_non_usd": True,
        }

    ns = {
        "_fin_ticker_already_stored": lambda t: False,
        "_fin_latest_store_period": lambda t: None,
        "_fin_mark_no_data": lambda ticker, reason="": marked.append((ticker, reason)),
        "_store_financials_rows": lambda *a, **k: stored.append(a) or 1,
        "analyst": type("A", (), {"get_sec_user_agent": staticmethod(lambda: "DGA Test test@example.com")})(),
    }
    import sec_edgar_xbrl as edgar_mod
    edgar_mod.extract_financials_history = _extract
    exec(ast.get_source_segment(src, fn), ns)
    out = ns["_sync_one_ticker_financials"]("ASML", excel=False)
    assert out["stored"] == 0
    assert out["foreign_non_usd"] is True
    assert stored == []
    assert marked == [("ASML", "foreign_non_usd")]


def test_audit_lists_only_20f_and_40f():
    from scripts.audit_foreign_rows import audit, foreign_annual_hit

    subs = {
        "TSM": _load("tsm_submissions.json"),
        "AAPL": _load("aapl_submissions.json"),
        "SHOP": _load("shop_submissions.json"),
    }
    pairs = [("TSM", "0001046179"), ("AAPL", "0000320193"), ("SHOP", "0001594805"), ("NONE", "")]
    hits = audit(pairs, lambda cik: {
        "0001046179": subs["TSM"],
        "0000320193": subs["AAPL"],
        "0001594805": subs["SHOP"],
    }[cik])
    assert [h["ticker"] for h in hits] == ["TSM"]
    assert hits[0]["form"] == "20-F"
    assert foreign_annual_hit("AAPL", "0000320193", subs["AAPL"]) is None


def _profile(ticker, exchange, submissions, yahoo, home=None, asof="2026-12-01"):
    import issuer_profile as ip
    return ip.build_issuer_profile(
        ticker, exchange_row=exchange, submissions=submissions,
        yahoo_info=yahoo, home_yahoo_info=home, asof=asof,
    )


def test_shop_is_domestic_after_moving_off_40f():
    import issuer_profile as ip
    profile = _profile(
        "SHOP",
        {"cik": "0001594805", "name": "SHOPIFY INC.", "exchange": "Nasdaq"},
        _load("shop_submissions.json"),
        {"currency": "USD", "financialCurrency": "USD"},
    )
    assert profile["issuer_class"] == "domestic"
    assert profile["latest_annual_form"] == "10-K"
    assert profile["accounting_standard"] == "us-gaap"
    assert profile["quote_currency"] == "USD"
    filing = ip.classify_issuer(
        {"cik": "0001594805"}, _load("shop_submissions.json"), asof="2026-12-01")
    assert filing[0] == "domestic"


def test_tsm_profile_uses_seed_ratio_and_yahoo_currencies():
    profile = _profile(
        "TSM",
        {"cik": "0001046179", "name": "TAIWAN SEMICONDUCTOR MANUFACTURING CO LTD", "exchange": "NYSE"},
        _load("tsm_submissions.json"),
        {"currency": "USD", "financialCurrency": "TWD", "sharesOutstanding": 5_000_000_000},
        {"sharesOutstanding": 25_000_000_000},
    )
    assert profile["issuer_class"] == "fpi_20f"
    assert profile["accounting_standard"] == "IFRS"
    assert profile["reporting_currency"] == "TWD"
    assert profile["quote_currency"] == "USD"
    assert profile["is_adr"] is True
    assert profile["home_ticker"] == "2330.TW"
    assert profile["adr_ratio"] == 5
    assert profile["adr_ratio_source"] == "seed"


def test_ratio_must_sit_near_an_integer_and_ignores_sec_shares():
    import issuer_profile as ip
    assert ip.derive_adr_ratio(25_000_000_000, 5_000_000_000) == (5, "shares_outstanding")
    assert ip.derive_adr_ratio(27_000_000_000, 5_000_000_000)[1] == "ratio_unverified"
    near = ip.derive_adr_ratio(5_020_000, 1_000_000)
    assert near == (5, "shares_outstanding")
    profile = _profile(
        "ZZZ",
        {"cik": "0000000999", "name": "ZZZ ADR", "exchange": "NYSE"},
        _load("tsm_submissions.json"),
        {"currency": "USD", "financialCurrency": "TWD", "sharesOutstanding": 1_000_000},
        {"sharesOutstanding": 5_400_000},
    )
    assert profile["adr_ratio_source"] == "ratio_unverified"
    assert profile["adr_ratio"] is None


def test_stale_20f_is_sec_stale_and_unsponsored_is_non_sec():
    import issuer_profile as ip
    stale = {
        "filings": {"recent": {
            "form": ["20-F"],
            "filingDate": ["2020-06-01"],
            "reportDate": ["2019-12-31"],
            "accessionNumber": ["0000000000-20-000001"],
        }}
    }
    klass, _filing = ip.classify_issuer(
        {"cik": "0000001111", "name": "HITACHI"}, stale, asof="2026-12-01")
    assert klass == "sec_stale"
    klass2, _ = ip.classify_issuer(None, None, asof="2026-12-01")
    assert klass2 == "non_sec"


def test_fx_average_and_end_from_fixture_and_twd_skips_ecb():
    import fx_rates as fx
    series = [
        (date(2025, 1, 2), 32.0),
        (date(2025, 1, 3), 32.4),
        (date(2025, 12, 31), 31.0),
    ]
    assert fx.avg_rate("TWD", "2025-01-01", "2025-01-03", series=series, fetch=False) == 32.2
    assert fx.end_rate("TWD", "2025-01-04", series=series, fetch=False) == 32.4
    assert fx.end_rate("USD", "2025-01-04", fetch=False) == 1.0
    assert "TWD" not in fx.ECB_CURRENCIES
    assert fx._fetch_frankfurter("TWD", date(2025, 1, 1), date(2025, 1, 3)) == []
    assert abs(fx.frankfurter_to_local_per_usd(1.25) - 0.8) < 1e-9


def test_issuer_profile_route_requires_auth():
    src = (Path(__file__).resolve().parents[1] / "api/server.py").read_text()
    start = src.index('@app.get("/api/issuer-profile")')
    chunk = src[start:start + 700]
    assert "_claims_or_401" in chunk
    assert "GP only" in chunk
