"""Classify a ticker before any financials are stored.

SEC map, then submissions, then the latest annual form inside 15 months.
Quote currency and reporting currency come from Yahoo when a statement
feed is available. OpenFIGI stays off unless OPENFIGI_ENABLED=1.
"""
from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import sec_edgar_xbrl as edgar

_ROOT = Path(__file__).resolve().parent
_SEED_PATH = _ROOT / "foreign_adr_map.json"
_TTL = timedelta(days=7)
_EXCHANGE_URL = "https://www.sec.gov/files/company_tickers_exchange.json"
_exchange_cache: tuple[float, dict] | None = None


def load_adr_seed(path: Path | None = None) -> dict[str, dict]:
    raw = json.loads((path or _SEED_PATH).read_text())
    out = {}
    for ticker, row in (raw or {}).items():
        out[str(ticker).upper()] = dict(row or {})
    return out


def seed_hit(ticker: str, seed: dict | None = None) -> dict:
    """ADR row, or the reverse home-listing row, for a seeded name."""
    seed = seed if seed is not None else load_adr_seed()
    tk = (ticker or "").upper()
    if tk in seed:
        row = dict(seed[tk])
        row["adr_ticker"] = tk
        row["listed_as"] = "adr"
        return row
    for adr, row in seed.items():
        home = str((row or {}).get("home_ticker") or "").upper()
        if home and home == tk:
            found = dict(row)
            found["adr_ticker"] = adr
            found["listed_as"] = "home"
            return found
    return {}


def derive_adr_ratio(home_shares: float | None, adr_shares: float | None) -> tuple[int | None, str]:
    """Home shares ÷ ADR shares, kept only when it sits within 0.5% of an integer.

    SEC dei share counts are not an input. A miss is ratio_unverified.
    """
    try:
        home = float(home_shares or 0)
        adr = float(adr_shares or 0)
    except (TypeError, ValueError):
        return None, "ratio_unverified"
    if home <= 0 or adr <= 0:
        return None, "ratio_unverified"
    raw = home / adr
    nearest = round(raw)
    if nearest <= 0:
        return None, "ratio_unverified"
    if abs(raw - nearest) / nearest <= 0.005:
        return int(nearest), "shares_outstanding"
    return None, "ratio_unverified"


def classify_issuer(exchange_row: dict | None, submissions: dict | None,
                    *, asof: str | None = None) -> tuple[str, dict | None]:
    """issuer_class, latest annual filing or None.

    A 10-K inside 15 months is domestic even when an older 40-F exists.
    A 20-F/40-F inside 15 months is an FPI. An annual form older than that
    is sec_stale. No SEC row is non_sec.
    """
    filing = edgar.latest_annual_filing(submissions, asof=asof) if submissions else None
    if not exchange_row and not filing:
        return "non_sec", None
    if not filing or not filing.get("fresh"):
        return "sec_stale", filing
    form = filing.get("form")
    if form == "10-K":
        return "domestic", filing
    if form == "20-F":
        return "fpi_20f", filing
    if form == "40-F":
        return "fpi_40f", filing
    return "non_sec", filing


def openfigi_enabled() -> bool:
    return (os.environ.get("OPENFIGI_ENABLED") or "").strip().lower() in ("1", "true", "yes")


def _utc_now(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now


def ensure_issuer_profile_table(conn) -> None:
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS issuer_profile (
            ticker TEXT PRIMARY KEY,
            cik TEXT,
            name TEXT,
            issuer_class TEXT,
            latest_annual_form TEXT,
            latest_annual_date DATE,
            accounting_standard TEXT,
            reporting_currency TEXT,
            quote_currency TEXT,
            is_adr BOOLEAN,
            home_ticker TEXT,
            adr_ratio NUMERIC,
            adr_ratio_source TEXT,
            checked_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            payload JSONB
        )
    """)
    conn.commit()


def _cache_get(conn, ticker: str, now: datetime) -> dict | None:
    if conn is None:
        return None
    ensure_issuer_profile_table(conn)
    cur = conn.cursor()
    cur.execute("""
        SELECT payload, checked_at FROM issuer_profile WHERE ticker=%s
    """, (ticker,))
    row = cur.fetchone()
    if not row:
        return None
    payload, checked = row[0], row[1]
    if isinstance(payload, str):
        payload = json.loads(payload)
    if not isinstance(payload, dict) or checked is None:
        return None
    if checked.tzinfo is None:
        checked = checked.replace(tzinfo=timezone.utc)
    if _utc_now(now) - checked > _TTL:
        return None
    return payload


def _cache_put(conn, profile: dict) -> None:
    if conn is None:
        return
    ensure_issuer_profile_table(conn)
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO issuer_profile (
            ticker, cik, name, issuer_class, latest_annual_form, latest_annual_date,
            accounting_standard, reporting_currency, quote_currency, is_adr,
            home_ticker, adr_ratio, adr_ratio_source, checked_at, payload
        ) VALUES (
            %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s
        )
        ON CONFLICT (ticker) DO UPDATE SET
            cik=EXCLUDED.cik,
            name=EXCLUDED.name,
            issuer_class=EXCLUDED.issuer_class,
            latest_annual_form=EXCLUDED.latest_annual_form,
            latest_annual_date=EXCLUDED.latest_annual_date,
            accounting_standard=EXCLUDED.accounting_standard,
            reporting_currency=EXCLUDED.reporting_currency,
            quote_currency=EXCLUDED.quote_currency,
            is_adr=EXCLUDED.is_adr,
            home_ticker=EXCLUDED.home_ticker,
            adr_ratio=EXCLUDED.adr_ratio,
            adr_ratio_source=EXCLUDED.adr_ratio_source,
            checked_at=EXCLUDED.checked_at,
            payload=EXCLUDED.payload
    """, (
        profile.get("ticker"), profile.get("cik"), profile.get("name"),
        profile.get("issuer_class"), profile.get("latest_annual_form"),
        profile.get("latest_annual_date") or None,
        profile.get("accounting_standard"), profile.get("reporting_currency"),
        profile.get("quote_currency"), bool(profile.get("is_adr")),
        profile.get("home_ticker"), profile.get("adr_ratio"),
        profile.get("adr_ratio_source"), profile.get("checked_at"),
        json.dumps(profile),
    ))
    conn.commit()


def _exchange_index(rows: list) -> dict[str, dict]:
    """company_tickers_exchange.json data rows → ticker → {cik, name, exchange}."""
    out = {}
    for row in rows or []:
        if not isinstance(row, (list, tuple)) or len(row) < 3:
            continue
        cik, name, ticker = row[0], row[1], row[2]
        exchange = row[3] if len(row) > 3 else ""
        tk = str(ticker or "").upper()
        if not tk:
            continue
        try:
            cik_s = f"{int(cik):010d}"
        except (TypeError, ValueError):
            cik_s = str(cik or "")
        out[tk] = {"cik": cik_s, "name": name or "", "ticker": tk, "exchange": exchange or ""}
    return out


# National exchanges in the SEC company_tickers_exchange file.
# OTC and a blank exchange are not a US listing.
US_LISTED_EXCHANGES = {
    "nasdaq",
    "nyse",
    "nyse american",
    "nyse arca",
    "nyse mkt",
    "amex",
    "cboe",
    "bats",
    "txse",
}

# A fifth letter Y or F is the NASDAQ mark for an ADR or a foreign ordinary.
_FOREIGN_FIFTH = {"Y", "F"}
_FOREIGN_SUFFIXES = {
    "L", "TO", "V", "CN", "NE", "HK", "TW", "TWO", "T", "SS", "SZ",
    "KS", "KQ", "AX", "NZ", "PA", "DE", "F", "BE", "MU", "SW", "AS",
    "BR", "MI", "MC", "LS", "ST", "OL", "CO", "HE", "IR", "VI", "WA",
    "PR", "AT", "IS", "SA", "MX", "BA", "SN", "JO", "SI", "BK", "JK",
    "KL", "NS", "BO", "SR", "TA", "QA",
}


def exchange_index() -> dict[str, dict]:
    """Ticker → SEC exchange row. Cached for a day."""
    global _exchange_cache
    import time
    now = time.time()
    if _exchange_cache and now - _exchange_cache[0] < 24 * 3600:
        return _exchange_cache[1]
    import requests
    ua = edgar._resolve_user_agent(None)
    resp = requests.get(_EXCHANGE_URL, headers={"User-Agent": ua}, timeout=30)
    resp.raise_for_status()
    body = resp.json()
    data = body.get("data") if isinstance(body, dict) else body
    index = _exchange_index(data or [])
    _exchange_cache = (now, index)
    return index


def _default_exchange_row(ticker: str) -> dict | None:
    return exchange_index().get((ticker or "").upper())


def is_us_listed(row: dict | None) -> bool:
    exchange = str((row or {}).get("exchange") or "").strip().lower()
    return exchange in US_LISTED_EXCHANGES


def obvious_foreign_symbol(ticker: str) -> bool:
    """True for a home listing or an OTC foreign symbol, without the SEC file.

    BRK.B and BRK-B stay. 2330.TW, SHEL.L, and AAVMY do not.
    """
    tk = (ticker or "").strip().upper()
    if not tk or tk.startswith("^"):
        return True
    if "." in tk:
        suffix = tk.rsplit(".", 1)[-1]
        if suffix in _FOREIGN_SUFFIXES:
            return True
        if len(suffix) == 1 and suffix not in {"A", "B", "C"}:
            return True
    if len(tk) == 5 and tk[-1] in _FOREIGN_FIFTH:
        return True
    return False


def partition_us_listed(
    tickers: list[str] | None,
    index: dict[str, dict] | None,
    *,
    index_ok: bool = True,
) -> tuple[list[str], list[str]]:
    """US-listed names, then the ones a menu run should leave out.

    The SEC file is the listing. When it cannot be read, an obvious foreign
    symbol is still left out and a plain ticker is kept.
    """
    kept: list[str] = []
    skipped: list[str] = []
    seen: set[str] = set()
    book = index or {}
    for raw in tickers or []:
        tk = (raw or "").strip().upper()
        if not tk or tk in seen:
            continue
        seen.add(tk)
        if index_ok:
            listed = is_us_listed(book.get(tk))
        else:
            listed = not obvious_foreign_symbol(tk)
        if listed:
            kept.append(tk)
        else:
            skipped.append(tk)
    return kept, skipped


def _default_yahoo_info(ticker: str) -> dict:
    import yfinance as yf
    info = getattr(yf.Ticker(ticker), "info", None) or {}
    if not isinstance(info, dict):
        return {}
    keep = ("currency", "financialCurrency", "sharesOutstanding", "shortName", "longName")
    return {k: info.get(k) for k in keep if k in info}


def build_issuer_profile(
    ticker: str,
    *,
    exchange_row: dict | None,
    submissions: dict | None,
    yahoo_info: dict | None = None,
    home_yahoo_info: dict | None = None,
    asof: str | None = None,
    now: datetime | None = None,
    seed: dict | None = None,
) -> dict:
    """Pure classifier. No network and no database."""
    tk = (ticker or "").upper().strip()
    seed_row = seed_hit(tk, seed if seed is not None else load_adr_seed())
    issuer_class, filing = classify_issuer(exchange_row, submissions, asof=asof)
    info = yahoo_info or {}
    quote_ccy = (info.get("currency") or "").upper() or None
    report_ccy = (info.get("financialCurrency") or seed_row.get("reporting_currency") or "").upper() or None
    if issuer_class == "domestic" and not report_ccy:
        report_ccy = "USD"
    if issuer_class == "domestic" and not quote_ccy:
        quote_ccy = "USD"
    home = str(seed_row.get("home_ticker") or "").upper() or None
    listed_as = seed_row.get("listed_as")
    is_adr = listed_as == "adr" or bool(quote_ccy and report_ccy and quote_ccy != report_ccy)
    if listed_as == "home":
        is_adr = False
        home = tk
    ratio = seed_row.get("adr_ratio")
    ratio_source = "seed" if ratio not in (None, "") else None
    if ratio in (None, "") and is_adr:
        derived, ratio_source = derive_adr_ratio(
            (home_yahoo_info or {}).get("sharesOutstanding"),
            info.get("sharesOutstanding"),
        )
        ratio = derived
    elif ratio not in (None, ""):
        try:
            ratio = int(ratio)
        except (TypeError, ValueError):
            ratio, ratio_source = None, "ratio_unverified"
    standard = seed_row.get("accounting_standard")
    if issuer_class == "domestic":
        standard = standard or "us-gaap"
    checked = _utc_now(now)
    return {
        "ticker": tk,
        "cik": (exchange_row or {}).get("cik") or None,
        "name": (exchange_row or {}).get("name") or info.get("longName") or info.get("shortName") or tk,
        "issuer_class": issuer_class,
        "latest_annual_form": (filing or {}).get("form"),
        "latest_annual_date": (filing or {}).get("filed") or None,
        "accounting_standard": standard or None,
        "reporting_currency": report_ccy,
        "quote_currency": quote_ccy,
        "is_adr": bool(is_adr),
        "home_ticker": home,
        "adr_ratio": ratio,
        "adr_ratio_source": ratio_source,
        "checked_at": checked.isoformat(),
    }


def get_issuer_profile(
    ticker: str,
    *,
    conn=None,
    now: datetime | None = None,
    asof: str | None = None,
    exchange_row: dict | None = None,
    submissions: dict | None = None,
    yahoo_info: dict | None = None,
    home_yahoo_info: dict | None = None,
    fetch: bool = True,
) -> dict:
    """Cached profile. Pass exchange_row/submissions/yahoo_info to stay offline."""
    tk = (ticker or "").upper().strip()
    now_dt = _utc_now(now)
    if fetch and exchange_row is None and submissions is None and yahoo_info is None:
        cached = _cache_get(conn, tk, now_dt)
        if cached:
            return cached
    row = exchange_row
    subs = submissions
    info = yahoo_info
    if fetch and row is None and subs is None:
        try:
            row = _default_exchange_row(tk)
        except Exception:
            row = None
        cik = (row or {}).get("cik")
        if cik:
            try:
                subs = edgar.fetch_submissions(cik)
            except Exception:
                subs = None
    if fetch and info is None:
        try:
            info = _default_yahoo_info(tk)
        except Exception:
            info = {}
    home_info = home_yahoo_info
    profile = build_issuer_profile(
        tk, exchange_row=row, submissions=subs, yahoo_info=info or {},
        home_yahoo_info=home_info, asof=asof or now_dt.date().isoformat(), now=now_dt,
    )
    if openfigi_enabled():
        profile["openfigi"] = "skipped"
    else:
        profile["openfigi"] = "off"
    if fetch and exchange_row is None and submissions is None and yahoo_info is None:
        try:
            _cache_put(conn, profile)
        except Exception:
            pass
    return profile


def cached_issuer_profile(ticker: str, open_conn) -> dict:
    """Read and write the 7-day cache without holding the connection during Yahoo."""
    tk = (ticker or "").upper().strip()
    now = _utc_now()
    if open_conn is not None:
        try:
            with open_conn() as conn:
                hit = _cache_get(conn, tk, now)
            if hit:
                return hit
        except Exception:
            pass
    profile = get_issuer_profile(tk, conn=None, now=now)
    if open_conn is not None:
        try:
            with open_conn() as conn:
                _cache_put(conn, profile)
        except Exception:
            pass
    return profile
