"""Daily FX. Yahoo `{CCY}=X` is local currency per 1 USD. Frankfurter is the
ECB fallback and is inverted into that same convention. TWD is not on the ECB.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Iterable

# Currencies Frankfurter serves. TWD is absent on purpose.
ECB_CURRENCIES = frozenset({
    "EUR", "JPY", "BGN", "CZK", "DKK", "GBP", "HUF", "PLN", "RON", "SEK",
    "CHF", "ISK", "NOK", "TRY", "AUD", "BRL", "CAD", "CNY", "HKD", "IDR",
    "ILS", "INR", "KRW", "MXN", "MYR", "NZD", "PHP", "SGD", "THB", "ZAR",
})


def yahoo_fx_symbol(ccy: str) -> str:
    return f"{(ccy or '').upper()}=X"


def ensure_fx_table(conn) -> None:
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS fx_rates (
            ccy TEXT NOT NULL,
            date DATE NOT NULL,
            rate NUMERIC NOT NULL,
            source TEXT,
            PRIMARY KEY (ccy, date)
        )
    """)
    conn.commit()


def _as_date(value) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _mean(rates: Iterable[tuple[date, float]], start: date, end: date) -> float | None:
    vals = [float(rate) for day, rate in rates if start < day <= end and rate]
    if not vals:
        return None
    return sum(vals) / len(vals)


def _on_or_before(rates: Iterable[tuple[date, float]], day: date) -> float | None:
    best = None
    best_day = None
    for d, rate in rates:
        if d <= day and (best_day is None or d > best_day):
            best, best_day = float(rate), d
    return best


def frankfurter_to_local_per_usd(usd_per_unit: float) -> float | None:
    """Frankfurter quotes USD per 1 unit of foreign currency. Invert it."""
    try:
        n = float(usd_per_unit)
    except (TypeError, ValueError):
        return None
    if n <= 0:
        return None
    return 1.0 / n


def avg_rate(ccy: str, start, end, *, series: list | None = None, conn=None,
             fetch: bool = True) -> float | None:
    """Average local-per-USD rate over (start, end]. USD is 1."""
    code = (ccy or "").upper()
    if code in ("USD", "US$", ""):
        return 1.0
    start_d, end_d = _as_date(start), _as_date(end)
    points = list(series) if series is not None else _series(code, start_d, end_d, conn, fetch)
    return _mean(points, start_d, end_d)


def end_rate(ccy: str, day, *, series: list | None = None, conn=None,
             fetch: bool = True) -> float | None:
    """Local-per-USD rate on `day`, or the latest stored day on or before it."""
    code = (ccy or "").upper()
    if code in ("USD", "US$", ""):
        return 1.0
    day_d = _as_date(day)
    if series is not None:
        points = list(series)
    else:
        points = _series(code, day_d - timedelta(days=10), day_d, conn, fetch)
    return _on_or_before(points, day_d)


def _series(ccy: str, start: date, end: date, conn, fetch: bool) -> list[tuple[date, float]]:
    cached = _read_cache(conn, ccy, start, end) if conn is not None else []
    if cached or not fetch:
        return cached
    points = _fetch_yahoo(ccy, start, end)
    if not points and ccy in ECB_CURRENCIES:
        points = _fetch_frankfurter(ccy, start, end)
    if conn is not None and points:
        _write_cache(conn, ccy, points, "yahoo" if points else "frankfurter")
    return points


def _read_cache(conn, ccy: str, start: date, end: date) -> list[tuple[date, float]]:
    ensure_fx_table(conn)
    cur = conn.cursor()
    cur.execute("""
        SELECT date, rate FROM fx_rates
         WHERE ccy=%s AND date>=%s AND date<=%s
         ORDER BY date
    """, (ccy, start, end))
    out = []
    for day, rate in cur.fetchall() or []:
        out.append((_as_date(day), float(rate)))
    return out


def _write_cache(conn, ccy: str, points: list[tuple[date, float]], source: str) -> None:
    ensure_fx_table(conn)
    cur = conn.cursor()
    for day, rate in points:
        cur.execute("""
            INSERT INTO fx_rates (ccy, date, rate, source)
            VALUES (%s,%s,%s,%s)
            ON CONFLICT (ccy, date) DO NOTHING
        """, (ccy, day, rate, source))
    conn.commit()


def _fetch_yahoo(ccy: str, start: date, end: date) -> list[tuple[date, float]]:
    try:
        import yfinance as yf
        hist = yf.Ticker(yahoo_fx_symbol(ccy)).history(
            start=start.isoformat(), end=(end + timedelta(days=1)).isoformat())
    except Exception:
        return []
    if hist is None or getattr(hist, "empty", True):
        return []
    out = []
    close = hist["Close"] if "Close" in getattr(hist, "columns", []) else None
    if close is None:
        return []
    for idx, val in close.items():
        try:
            day = idx.date() if hasattr(idx, "date") else _as_date(idx)
            rate = float(val)
        except (TypeError, ValueError):
            continue
        if rate > 0:
            out.append((day, rate))
    return out


def _fetch_frankfurter(ccy: str, start: date, end: date) -> list[tuple[date, float]]:
    if ccy not in ECB_CURRENCIES:
        return []
    try:
        import requests
        url = f"https://api.frankfurter.app/{start.isoformat()}..{end.isoformat()}?from={ccy}&to=USD"
        resp = requests.get(url, timeout=20)
        resp.raise_for_status()
        body = resp.json()
    except Exception:
        return []
    out = []
    for day, row in (body.get("rates") or {}).items():
        usd = (row or {}).get("USD")
        local = frankfurter_to_local_per_usd(usd)
        if local:
            try:
                out.append((_as_date(day), local))
            except Exception:
                continue
    return out


def yahoo_statements_smoke(ticker: str = "TSM") -> dict:
    """One live yfinance read. Callers report the result; they do not retry around a 401."""
    try:
        import yfinance as yf
        t = yf.Ticker(ticker)
        frame = t.income_stmt
        empty = frame is None or getattr(frame, "empty", True)
        return {
            "ok": not empty,
            "ticker": ticker,
            "rows": 0 if empty else int(getattr(frame, "shape", (0, 0))[0]),
            "error": "" if not empty else "empty income statement",
        }
    except Exception as exc:
        return {"ok": False, "ticker": ticker, "rows": 0, "error": str(exc)[:300]}
