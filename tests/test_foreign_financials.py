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
    import issuer_profile as ip
    edgar_mod.extract_financials_history = _extract
    ip.get_issuer_profile = lambda *a, **k: {"issuer_class": "domestic", "ticker": "ASML"}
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


def _edgar_is(end, lines):
    import pandas as pd
    rows = []
    for concept, standard, val in lines:
        rows.append({
            "concept": concept,
            "standard_concept": standard,
            "abstract": False,
            "dimension": False,
            "is_breakdown": False,
            f"{end} (FY)": val,
        })
    return pd.DataFrame(rows)


def _profile_fx(ccy, rate):
    import foreign_financials as ff
    return ff._Fx(avg={ccy: rate}, end={ccy: rate})


def test_tsm_20f_converts_twd_and_keeps_yahoo_quarters():
    import pandas as pd
    import foreign_financials as ff
    end = "2025-12-31"
    income = _edgar_is(end, [
        ("ifrs-full_Revenue", "Revenue", 3_809_054_300_000),
        ("ifrs-full_ProfitLossAttributableToOwnersOfParent",
         "ProfitLossAttributableToOwnersOfParent", 1_697_604_000_000),
        ("ifrs-full_DilutedEarningsLossPerShare", "DilutedEarningsPerShare", 65.5),
    ])
    profile = {
        "ticker": "TSM", "issuer_class": "fpi_20f", "accounting_standard": "IFRS",
        "reporting_currency": "TWD", "quote_currency": "USD",
        "home_ticker": "2330.TW", "adr_ratio": 5, "adr_ratio_source": "seed",
        "name": "TSMC", "cik": "0001046179",
    }
    yahoo_income = pd.DataFrame(
        {
            pd.Timestamp("2026-09-30"): [900e9, 400e9],
            pd.Timestamp("2026-06-30"): [800e9, 350e9],
            pd.Timestamp("2026-03-31"): [700e9, 300e9],
        },
        index=["Total Revenue", "Net Income"],
    )
    rate = 3_809_054_300_000 / 121_423_500_000
    result = ff.get_foreign_financials(
        "TSM", profile,
        annual_frames={"income": income, "balance": None, "cashflow": None},
        yahoo_frames={"income": yahoo_income, "balance": None, "cashflow": None},
        fx=_profile_fx("TWD", rate),
    )
    annual = next(r for r in result["rows"] if r["period_type"] == "annual" and r["end"] == end)
    assert annual["reported_currency"] == "TWD"
    assert annual["currency"] == "USD"
    assert annual["converted"] is True
    assert annual["metrics_json"]["native"]["Revenue"] == 3_809_054_300_000
    assert annual["metrics_json"]["native"]["NetIncome"] == 1_697_604_000_000
    assert abs(annual["Revenue"] - 121_423_500_000) / 121_423_500_000 < 0.02
    assert abs(annual["DilutedEPS"] - (65.5 * 5 / rate)) < 1e-6
    ends = {r["end"] for r in result["rows"] if r["period_type"] == "quarter"}
    assert "2026-09-30" in ends
    again = ff.get_foreign_financials(
        "TSM", profile,
        annual_frames={"income": income, "balance": None, "cashflow": None},
        yahoo_frames={"income": yahoo_income, "balance": None, "cashflow": None},
        fx=_profile_fx("TWD", rate),
    )
    assert [r["end"] for r in again["rows"]] == [r["end"] for r in result["rows"]]
    assert ff.route_for({"issuer_class": "domestic"}) == "domestic"


def test_asml_eur_is_labeled_and_not_stored_as_raw_dollars():
    import foreign_financials as ff
    income = _edgar_is("2025-12-31", [
        ("us-gaap_Revenues", "Revenue", 32_667_300_000),
        ("us-gaap_NetIncomeLoss", "NetIncomeLoss", 7_000_000_000),
    ])
    profile = {
        "ticker": "ASML", "issuer_class": "fpi_20f", "accounting_standard": "us-gaap",
        "reporting_currency": "EUR", "quote_currency": "USD",
        "home_ticker": "ASML.AS", "adr_ratio": 1, "adr_ratio_source": "seed",
    }
    result = ff.get_foreign_financials(
        "ASML", profile,
        annual_frames={"income": income, "balance": None, "cashflow": None},
        yahoo_frames={"income": None},
        fx=_profile_fx("EUR", 0.92),
    )
    row = result["rows"][0]
    assert row["reported_currency"] == "EUR"
    assert row["metrics_json"]["native"]["Revenue"] == 32_667_300_000
    assert row["currency"] == "USD"
    assert row["Revenue"] != 32_667_300_000


def test_sony_baba_nvo_native_years():
    import foreign_financials as ff
    sony_income = _edgar_is("2026-03-31", [
        ("ifrs-full_Revenue", "Revenue", 12_479_600_000_000),
        ("ifrs-full_ProfitLossAttributableToOwnersOfParent",
         "ProfitLossAttributableToOwnersOfParent", -326_900_000_000),
    ])
    sony = ff.get_foreign_financials(
        "SONY",
        {"ticker": "SONY", "issuer_class": "fpi_20f", "accounting_standard": "IFRS",
         "reporting_currency": "JPY", "quote_currency": "USD",
         "home_ticker": "6758.T", "adr_ratio": 1, "adr_ratio_source": "seed"},
        annual_frames={"income": sony_income, "balance": None, "cashflow": None},
        yahoo_frames={"income": None},
        fx=_profile_fx("JPY", 150),
    )
    native = sony["rows"][0]["metrics_json"]["native"]
    assert native["Revenue"] == 12_479_600_000_000
    assert native["NetIncome"] == -326_900_000_000
    assert "8993000000000" not in json.dumps(sony)

    baba_income = _edgar_is("2026-03-31", [
        ("us-gaap_Revenues", "Revenue", 1_023_670_000_000),
    ])
    baba = ff.get_foreign_financials(
        "BABA",
        {"ticker": "BABA", "issuer_class": "fpi_20f", "accounting_standard": "us-gaap",
         "reporting_currency": "CNY", "quote_currency": "USD",
         "home_ticker": "9988.HK", "adr_ratio": 8, "adr_ratio_source": "seed"},
        annual_frames={"income": baba_income, "balance": None, "cashflow": None},
        yahoo_frames={"income": None},
        fx=_profile_fx("CNY", 7.2),
    )
    assert baba["rows"][0]["metrics_json"]["native"]["Revenue"] == 1_023_670_000_000
    assert baba["rows"][0]["adr_ratio"] == 8

    nvo_income = _edgar_is("2025-12-31", [
        ("ifrs-full_Revenue", "Revenue", 309_064_000_000),
        ("ifrs-full_ProfitLossAttributableToOwnersOfParent",
         "ProfitLossAttributableToOwnersOfParent", 102_434_000_000),
    ])
    nvo = ff.get_foreign_financials(
        "NVO",
        {"ticker": "NVO", "issuer_class": "fpi_20f", "accounting_standard": "IFRS",
         "reporting_currency": "DKK", "quote_currency": "USD",
         "home_ticker": "NOVO-B.CO", "adr_ratio": 1, "adr_ratio_source": "seed"},
        annual_frames={"income": nvo_income, "balance": None, "cashflow": None},
        yahoo_frames={"income": None},
        fx=_profile_fx("DKK", 6.5),
    )
    native = nvo["rows"][0]["metrics_json"]["native"]
    assert native["Revenue"] == 309_064_000_000
    assert native["NetIncome"] == 102_434_000_000


def test_home_listing_keeps_twd_and_fx_outage_skips_comps():
    import pandas as pd
    import foreign_financials as ff
    from research_comps import _comps_skip_reason
    income = _edgar_is("2025-12-31", [
        ("ifrs-full_Revenue", "Revenue", 3_809_054_300_000),
    ])
    profile = {
        "ticker": "2330.TW", "issuer_class": "non_sec", "accounting_standard": "IFRS",
        "reporting_currency": "TWD", "quote_currency": "TWD",
        "home_ticker": "2330.TW", "adr_ratio": 5, "adr_ratio_source": "seed",
    }
    result = ff.get_foreign_financials(
        "2330.TW", profile,
        annual_frames={"income": income, "balance": None, "cashflow": None},
        yahoo_frames={"income": None},
        fx=_profile_fx("TWD", 32),
    )
    # non_sec does not read the 20-F frames. Feed the same native row as a Yahoo annual-like quarter.
    yahoo = pd.DataFrame(
        {pd.Timestamp("2025-12-31"): [3_809_054_300_000]},
        index=["Total Revenue"],
    )
    result = ff.get_foreign_financials(
        "2330.TW", profile, annual_frames=None,
        yahoo_frames={"income": yahoo, "balance": None, "cashflow": None},
        fx=_profile_fx("TWD", 32),
    )
    row = result["rows"][0]
    assert row["currency"] == "TWD"
    assert row["Revenue"] == 3_809_054_300_000
    assert "Yahoo feed, unaudited" in ff.banners_for(result, profile)

    blocked = ff.convert_row(
        {"period_type": "annual", "fy": 2025, "fp": "FY", "end": "2025-12-31",
         "Revenue": 100, "source": "yahoo"},
        {"ticker": "NSRGY", "reporting_currency": "CHF", "quote_currency": "USD",
         "issuer_class": "non_sec", "home_ticker": None, "adr_ratio_source": "ratio_unverified"},
        present="USD", fx=ff._Fx(),
    )
    assert blocked["converted"] is False
    assert blocked["currency"] == "CHF"
    assert _comps_skip_reason({"converted": False, "currency": "CHF"}) == "converted=false"
    assert ff.shown_in_period_view("semiannual", "quarter") is False


def test_non_sec_prefers_the_home_ticker_and_says_yahoo():
    import foreign_financials as ff
    assert ff.yahoo_symbol_order("2330.TW", {
        "issuer_class": "non_sec", "home_ticker": "2330.TW",
    }) == ["2330.TW"]
    assert ff.yahoo_symbol_order("NSRGY", {
        "issuer_class": "non_sec", "home_ticker": "",
    }) == ["NSRGY"]
    assert ff.yahoo_symbol_order("HTHIY", {
        "issuer_class": "sec_stale", "home_ticker": "6501.T",
    }) == ["6501.T", "HTHIY"]
    assert ff.yahoo_symbol_order("TSM", {
        "issuer_class": "fpi_20f", "home_ticker": "2330.TW",
    }) == ["TSM", "2330.TW"]
    profile = {
        "ticker": "NSRGY", "issuer_class": "non_sec", "accounting_standard": None,
        "reporting_currency": "CHF", "quote_currency": "USD", "home_ticker": "",
        "adr_ratio_source": "ratio_unverified",
    }
    row = ff.convert_row(
        {"period_type": "quarter", "fy": 2025, "fp": "Q3", "end": "2025-09-30",
         "Revenue": 100, "source": "yahoo"},
        profile, present="USD", fx=ff._Fx(avg={"CHF": 0.8}, end={"CHF": 0.8}),
    )
    assert row["source"] == "yahoo"
    assert row["converted"] is True
    assert row["reported_currency"] == "CHF"
    assert "Yahoo feed, unaudited" in ff.banners_for(
        {"rows": [row], "source_summary": {"annual": "yahoo"}, "errors": []}, profile)
    stale = dict(profile, ticker="HTHIY", issuer_class="sec_stale", home_ticker="6501.T")
    pack = ff.get_foreign_financials(
        "HTHIY", stale, fx=ff._Fx(avg={"CHF": 0.8}, end={"CHF": 0.8}),
        annual_frames={"income": None},
        yahoo_frames={"income": None},
    )
    assert pack["rows"] == []
    assert pack["source_summary"]["annual"] == "yahoo"


def test_twse_confirms_ytd_thousands_and_does_not_replace_a_match():
    import json
    from pathlib import Path
    import foreign_regulators as reg
    root = Path("tests/fixtures/foreign")
    income = json.loads((root / "twse_2330_income.json").read_text())
    balance = json.loads((root / "twse_2330_balance.json").read_text())
    rows = [
        {"period_type": "quarter", "end": "2026-03-31", "Revenue": 1_134_103_440_000, "NetIncome": 572_479_752_000},
        {"period_type": "quarter", "end": "2026-06-30", "Revenue": 1_270_380_250_000, "NetIncome": 706_561_938_000},
        {"period_type": "quarter", "end": "2026-09-30", "Revenue": 1_494_243_284_000, "NetIncome": 763_064_422_000},
    ]
    kept, notes = reg.check_twse(rows, income, balance)
    assert kept[2]["Revenue"] == 1_494_243_284_000
    assert kept[2]["TotalAssets"] == 10_052_887_514_000
    assert any(n.startswith("twse confirmed") for n in notes)
    bad = [
        {"period_type": "quarter", "end": "2026-03-31", "Revenue": 1_134_103_440_000, "NetIncome": 572_479_752_000},
        {"period_type": "quarter", "end": "2026-06-30", "Revenue": 1_270_380_250_000, "NetIncome": 706_561_938_000},
        {"period_type": "quarter", "end": "2026-09-30", "Revenue": 1.0, "NetIncome": 763_064_422_000},
    ]
    _, miss = reg.check_twse(bad, income, balance)
    assert any("does not match" in n for n in miss)
    assert bad[2].get("TotalAssets") is None
    assert reg.apply_twse(rows, {"home_ticker": "2330.TW"}) == (rows, [])


def test_esef_confirms_annual_revenue_and_ignores_a_segment():
    import json
    from pathlib import Path
    import foreign_regulators as reg
    payload = json.loads(Path("tests/fixtures/foreign/esef_asml_fy2025.json").read_text())
    row = {"period_type": "annual", "end": "2025-12-31", "Revenue": 32_667_300_000}
    kept, notes = reg.check_esef([row], payload)
    assert kept[0]["Revenue"] == 32_667_300_000
    assert any(n == "esef confirmed Revenue 2025-12-31" for n in notes)
    blank = {"period_type": "annual", "end": "2025-12-31"}
    filled, notes = reg.check_esef([blank], payload)
    assert filled[0]["Revenue"] == 32_667_300_000
    assert any(n.startswith("esef filled") for n in notes)
    clash = {"period_type": "annual", "end": "2025-12-31", "Revenue": 1.0}
    kept, notes = reg.check_esef([clash], payload)
    assert kept[0]["Revenue"] == 1.0
    assert any("does not match" in n for n in notes)
    assert reg.apply_esef([row], {"name": "ASML Holding N.V."}) == ([row], [])


def test_edinet_and_opendart_do_not_run_without_a_key(monkeypatch):
    import foreign_regulators as reg
    row = [{"period_type": "annual", "end": "2026-03-31", "Revenue": 1}]
    monkeypatch.setenv("FOREIGN_REGULATOR_ADAPTERS", "1")
    monkeypatch.delenv("EDINET_API_KEY", raising=False)
    monkeypatch.delenv("OPENDART_API_KEY", raising=False)
    kept, notes = reg.apply_edinet(row, {})
    assert kept[0]["Revenue"] == 1
    assert notes == ["edinet skipped: EDINET_API_KEY is not set"]
    kept, notes = reg.apply_opendart(row, {})
    assert notes == ["opendart skipped: OPENDART_API_KEY is not set"]
    monkeypatch.setenv("EDINET_API_KEY", "not-a-real-secret")
    kept, notes = reg.apply_edinet(row, {})
    assert kept[0]["Revenue"] == 1
    assert notes == ["edinet key is set; Yahoo rows were not changed"]
    assert "not-a-real-secret" not in notes[0]


def test_foreign_tab_says_where_tsm_came_from():
    import foreign_financials as ff
    profile = {
        "ticker": "TSM", "issuer_class": "fpi_20f", "accounting_standard": "IFRS",
        "reporting_currency": "TWD", "quote_currency": "USD",
        "home_ticker": "2330.TW", "adr_ratio": 5, "adr_ratio_source": "seed",
        "name": "TSMC", "latest_annual_form": "20-F",
    }
    result = {
        "entity_name": "TSMC",
        "rows": [
            {"period_type": "annual", "fy": 2025, "fp": "FY", "end": "2025-12-31",
             "source": "sec_edgar_20f", "currency": "USD", "reported_currency": "TWD",
             "fx_rate": 31.37, "fx_basis": "avg", "filed": "2026-04-16",
             "accession": "0001628280-26-025362", "Revenue": 121_423_500_000,
             "NetIncome": 54_000_000_000, "DilutedEPS": 10.4},
            {"period_type": "quarter", "fp": "Q3", "end": "2026-09-30",
             "source": "yahoo", "currency": "USD", "Revenue": 47_000_000_000},
        ],
        "source_summary": {
            "annual": "sec_edgar_20f", "interim": "yahoo", "present": "USD",
            "yahoo_symbol": "TSM",
        },
        "errors": [],
    }
    view = ff.desk_view("TSM", profile, result)
    text = " ".join(view["where_lines"])
    assert "SEC 20-F" in text
    assert "filed 2026-04-16" in text
    assert "Yahoo (TSM)" in text
    assert "2330.TW" in text
    assert "IFRS" in text
    assert "Shown in USD" in text
    assert "1 ADS = 5" in text
    by_end = {row["end"]: row["source_label"] for row in view["rows"]}
    assert by_end["2025-12-31"] == "SEC 20-F"
    assert by_end["2026-09-30"] == "Yahoo"
    domestic = ff.where_lines(
        {"ticker": "AAPL", "issuer_class": "domestic", "latest_annual_form": "10-K"},
        {"rows": [], "source_summary": {}},
    )
    assert "10-K" in domestic[0]
    body = open("api/domains/_financials_body.py", encoding="utf-8").read()
    assert '@app.post("/api/financials/{ticker}/foreign")' in body
    assert "def financials_foreign_pull" in body


def test_issuer_profile_route_requires_auth():
    src = (Path(__file__).resolve().parents[1] / "api/server.py").read_text()
    start = src.index('@app.get("/api/issuer-profile")')
    chunk = src[start:start + 700]
    assert "_claims_or_401" in chunk
    assert "GP only" in chunk
