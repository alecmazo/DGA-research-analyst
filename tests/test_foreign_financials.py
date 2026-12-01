"""Foreign-issuer safety: non-USD companyfacts are not stored as dollars."""
from __future__ import annotations

import json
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
