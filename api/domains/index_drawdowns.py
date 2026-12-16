"""Index drawdown analysis for the Desk.

Port of the drawdown-reference script: S&P 500, Nasdaq-100, Dow 30 and
Russell 2000 (IWM holdings as proxy). Heavy libraries load on first compute
so importing this module does not pull pandas or Yahoo at process start.
"""
from __future__ import annotations

import datetime as dt
import io
import threading
import time
from typing import Any, Callable, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request

router = APIRouter(tags=["index-drawdowns"])

INDEXES = ("sp500", "ndx", "dji", "rut")
KV_PREFIX = "index_drawdowns.latest."
UA = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124 Safari/537.36"
    )
}
WIKI_UA = {"User-Agent": "DGA-drawdown-analysis/1.0 (research; contact via dgacapital.com)"}
PLAIN_UA = {"User-Agent": "Mozilla/5.0"}
NY = ZoneInfo("America/New_York")

SOURCES = {
    "sp500": "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies",
    "ndx": "https://en.wikipedia.org/wiki/List_of_NASDAQ-100_companies",
    "dji": "https://en.wikipedia.org/wiki/List_of_Dow_Jones_Industrial_Average_companies",
    "rut": "https://www.ishares.com/us/products/239710/ishares-russell-2000-etf/latest-holdings.csv",
}
NAMES = {
    "sp500": "S&P 500",
    "ndx": "Nasdaq-100",
    "dji": "Dow Jones Industrial Average",
    "rut": "Russell 2000 (iShares IWM holdings as proxy)",
}
BUCKETS = ["0-10%", "10-20%", "20-30%", "30-40%", "40-50%", "50-60%", ">60%"]
IN_20_60_BUCKETS = ("20-30%", "30-40%", "40-50%", "50-60%")

SECTOR_MAP = {
    "Technology": "Information Technology",
    "Telecommunications": "Communication Services",
    "Communication": "Communication Services",
    "Basic Materials": "Materials",
    "Consumer Cyclical": "Consumer Discretionary",
    "Consumer Defensive": "Consumer Staples",
    "Financial Services": "Financials",
    "Healthcare": "Health Care",
}


class _Bag:
    pass


B = _Bag()

_job_lock = threading.Lock()
_job: dict[str, Any] = {
    "running": False,
    "index": None,
    "done": [],
    "error": None,
    "started_at": None,
    "finished_at": None,
}
_mem_latest: dict[str, dict] = {}
_compute_fn: Optional[Callable[..., dict]] = None


def yahoo_symbol(t: str) -> str:
    return t.strip().replace(".", "-").replace(" ", "-").replace("/", "-")


def norm_sector(s) -> str:
    if s is None:
        return ""
    try:
        import math
        if isinstance(s, float) and math.isnan(s):
            return ""
    except Exception:
        pass
    text = str(s).strip()
    if text.lower() == "nan":
        return ""
    return SECTOR_MAP.get(text, text)


def bucket(off_pct: float) -> str:
    if off_pct < 10:
        return "0-10%"
    if off_pct < 20:
        return "10-20%"
    if off_pct < 30:
        return "20-30%"
    if off_pct < 40:
        return "30-40%"
    if off_pct < 50:
        return "40-50%"
    if off_pct <= 60:
        return "50-60%"
    return ">60%"


def year_start(as_of: dt.date) -> dt.date:
    return dt.date(as_of.year, 1, 1)


def high_from(as_of: dt.date) -> dt.date:
    return dt.date(as_of.year, 1, 2)


def late_start_cutoff(as_of: dt.date) -> str:
    return f"{as_of.year}-01-05"


def method_text(as_of: dt.date) -> str:
    y = as_of.year
    return (
        f"pct_off = 1 - close on as_of / highest daily close from {y}-01-02 through as_of. "
        "Buckets: [0,10), [10,20), [20,30), [30,40), [40,50), [50,60], >60. "
        "20-60% group = pct_off >= 20 and <= 60."
    )


def summarize_rows(
    rows: list[dict],
    *,
    constituents: int,
) -> dict:
    """Build summary, buckets, sectors and name lists from analyzed rows."""
    n = len(rows)
    pct = (lambda k: round(100 * k / n, 1) if n else None)
    buckets = []
    for b in BUCKETS:
        count = sum(1 for r in rows if r.get("bucket") == b)
        buckets.append({"bucket": b, "count": count, "pct": pct(count)})

    in_range_rows = [r for r in rows if r.get("bucket") in IN_20_60_BUCKETS]
    over_rows = [r for r in rows if r.get("bucket") == ">60%"]
    in_20_60 = len(in_range_rows)
    over_60 = len(over_rows)
    at_least_20 = in_20_60 + over_60
    median = None
    if n:
        offs = sorted(float(r["pct_off"]) for r in rows)
        mid = n // 2
        if n % 2:
            median = round(offs[mid], 1)
        else:
            median = round((offs[mid - 1] + offs[mid]) / 2, 1)

    by_sector: dict[str, list[dict]] = {}
    for r in rows:
        by_sector.setdefault(r.get("sector") or "Unclassified", []).append(r)
    sectors = []
    for s, g in by_sector.items():
        k = sum(1 for r in g if r.get("bucket") in IN_20_60_BUCKETS)
        sectors.append({
            "sector": s,
            "members": len(g),
            "in_20_60": k,
            "share_of_sector_pct": round(100 * k / len(g), 1),
            "over_60": sum(1 for r in g if r.get("bucket") == ">60%"),
        })
    sectors.sort(key=lambda r: (-r["in_20_60"], -r["share_of_sector_pct"], r["sector"]))

    cols = ("ticker", "company", "sector", "pct_off", "high_date", "close", "high_close")

    def _list(mask_rows: list[dict]) -> list[dict]:
        ordered = sorted(mask_rows, key=lambda r: (-float(r["pct_off"]), str(r["ticker"])))
        return [{c: r[c] for c in cols} for r in ordered]

    return {
        "summary": {
            "constituents": int(constituents),
            "analyzed": n,
            "in_20_60": in_20_60,
            "pct_in_20_60": pct(in_20_60),
            "over_60": over_60,
            "pct_over_60": pct(over_60),
            "at_least_20": at_least_20,
            "pct_at_least_20": pct(at_least_20),
            "median_pct_off": median,
        },
        "buckets": buckets,
        "sectors": sectors,
        "names_20_60": _list(in_range_rows),
        "names_over_60": _list(over_rows),
    }


def score_history(
    closes: list[tuple[dt.date, float]],
    as_of: dt.date,
) -> Optional[dict]:
    """Return high/close/pct_off from daily closes, or None if as_of is missing."""
    usable = [(d, c) for d, c in closes if d <= as_of and c is not None]
    if not usable:
        return None
    last_date, close = usable[-1]
    if last_date != as_of:
        return {"stale": True, "last_date": last_date}
    window = [(d, c) for d, c in usable if d >= high_from(as_of)]
    if not window:
        return None
    high_date, high_close = max(window, key=lambda p: p[1])
    if high_close == 0:
        return None
    off = (1 - close / high_close) * 100
    return {
        "stale": False,
        "close": round(float(close), 2),
        "high_close": round(float(high_close), 2),
        "high_date": str(high_date),
        "pct_off": round(off, 4),
        "bucket": bucket(off),
        "first_date": str(usable[0][0]),
        "last_date": str(last_date),
    }


def build_result(
    *,
    index: str,
    as_of: dt.date,
    source: dict,
    rows: list[dict],
    failures: list[dict],
    excluded: list[dict],
    notes: list[str],
    stale: list[dict],
    constituents: int,
) -> dict:
    packed = summarize_rows(rows, constituents=constituents)
    late = [
        {"ticker": r["ticker"], "company": r["company"], "first_date": r["first_date"]}
        for r in rows
        if r.get("first_date") and r["first_date"] > late_start_cutoff(as_of)
    ]
    return {
        "index": index,
        "index_name": NAMES[index],
        "as_of": str(as_of),
        "generated_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "source": source,
        "method": method_text(as_of),
        **packed,
        "failures": failures,
        "excluded": excluded,
        "stale_last_close": stale,
        "late_start": late,
        "notes": notes,
    }


def _get(url: str):
    import requests

    agents = [UA, WIKI_UA, PLAIN_UA]
    last = None
    for attempt in range(6):
        hdr = agents[attempt % len(agents)] if "wikipedia.org" in url else agents[attempt % 2]
        try:
            r = requests.get(url, headers=hdr, timeout=60)
            if r.status_code in (429, 500, 502, 503):
                last = requests.HTTPError(f"{r.status_code} for {url}")
                time.sleep(5 * (attempt + 1))
                continue
            r.raise_for_status()
            return r
        except requests.RequestException as e:
            last = e
            time.sleep(5 * (attempt + 1))
    raise last


def _read_html_tables(html: str):
    import pandas as pd

    buf = io.StringIO(html)
    last_err = None
    for flavor in ("lxml", "bs4", "html5lib"):
        buf.seek(0)
        try:
            return pd.read_html(buf, flavor=flavor)
        except Exception as exc:
            last_err = exc
    raise last_err


def constituents(index: str):
    """Return (DataFrame[symbol, name, sector], source_note, excluded list)."""
    import pandas as pd

    excluded: list[dict] = []
    if index == "sp500":
        t = _read_html_tables(_get(SOURCES[index]).text)[0]
        df = pd.DataFrame({"symbol": t["Symbol"], "name": t["Security"], "sector": t["GICS Sector"]})
        note = "Wikipedia, List of S&P 500 companies (GICS sectors)"
    elif index == "ndx":
        t = _read_html_tables(_get(SOURCES[index]).text)[0]
        icb = [c for c in t.columns if str(c).startswith("ICB Industry")][0]
        df = pd.DataFrame({"symbol": t["Ticker"], "name": t["Company"], "sector": t[icb]})
        note = "Wikipedia, List of NASDAQ-100 companies (ICB Industry mapped to GICS sector names)"
    elif index == "dji":
        t = _read_html_tables(_get(SOURCES[index]).text)[0]
        df = pd.DataFrame({"symbol": t["Symbol"], "name": t["Company"], "sector": t["Sector"]})
        note = "Wikipedia, List of Dow Jones Industrial Average companies (GICS-style sectors)"
    elif index == "rut":
        text = _get(SOURCES[index]).content.decode("utf-8-sig")
        lines = text.splitlines()
        asof = next((ln for ln in lines[:5] if ln.startswith("Fund Holdings as of")), "")
        start = next(i for i, ln in enumerate(lines) if ln.startswith("Ticker,"))
        end = start + 1
        while end < len(lines) and lines[end].strip() and lines[end].count(",") > 5:
            end += 1
        h = pd.read_csv(io.StringIO("\n".join(lines[start:end])), dtype=str)
        h = h[h["Asset Class"] == "Equity"]
        keep = []
        for _, r in h.iterrows():
            tk = str(r["Ticker"]).strip()
            exch = str(r.get("Exchange", ""))
            if tk in ("-", "", "nan") or not tk.replace(" ", "").isalpha() or "NO MARKET" in exch.upper():
                excluded.append({
                    "symbol": tk,
                    "name": r["Name"],
                    "reason": "no tradable ticker / unlisted, escrow, CVR or contingent line",
                })
                continue
            keep.append(r)
        h = pd.DataFrame(keep)
        df = pd.DataFrame({
            "symbol": h["Ticker"].str.strip(),
            "name": h["Name"].str.strip(),
            "sector": h["Sector"],
        })
        note = (
            f"iShares IWM holdings CSV, equity rows only ({asof.replace(chr(34), '')}); "
            "proxy for the Russell 2000; iShares sectors (GICS-style)"
        )
    else:
        raise ValueError(index)
    df["symbol"] = df["symbol"].astype(str).str.strip()
    df["sector"] = df["sector"].map(norm_sector)
    df = df.drop_duplicates(subset="symbol").reset_index(drop=True)
    df["yahoo"] = df["symbol"].map(yahoo_symbol)
    return df, note, excluded


def download_daily(symbols: list[str], start: str, end: str) -> dict:
    """Fetch daily High/Close one symbol at a time. Yahoo rate-limits bursts."""
    import pandas as pd
    import yfinance as yf

    out: dict = {}
    for s in symbols:
        x = None
        for attempt in range(3):
            try:
                hist = yf.Ticker(s).history(start=start, end=end, auto_adjust=False)
                if hist is not None and len(hist):
                    x = hist[["High", "Close"]].copy()
                    x.index = pd.to_datetime(x.index).tz_localize(None).normalize()
                    x = x.dropna(how="all")
                break
            except Exception:
                time.sleep(1.5 * (attempt + 1))
                x = None
        if x is not None and len(x):
            out[s] = x
        time.sleep(0.05)
    return out


def chart_meta(symbol: str):
    """Yahoo chart endpoint: last daily bar plus regularMarketPrice/Time."""
    import requests

    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range=5d&interval=1d"
    for attempt in range(5):
        try:
            resp = requests.get(url, headers=PLAIN_UA, timeout=30)
            if resp.status_code == 429:
                time.sleep(3 * (attempt + 1))
                continue
            j = resp.json()
            res = j["chart"]["result"][0]
            m = res["meta"]
            ts = res.get("timestamp") or []
            q = res["indicators"]["quote"][0]
            last_bar = dt.datetime.fromtimestamp(ts[-1], NY).date() if ts else None
            return {
                "last_bar": last_bar,
                "bar_close": q["close"][-1] if ts else None,
                "bar_high": q["high"][-1] if ts else None,
                "rmp": m.get("regularMarketPrice"),
                "rmt": dt.datetime.fromtimestamp(m["regularMarketTime"], NY) if m.get("regularMarketTime") else None,
            }
        except Exception:
            time.sleep(2)
    return None


def fill_latest_close(prices: dict, as_of: Optional[dt.date]):
    """Ensure each series has the as-of close. Sequential chart requests."""
    import pandas as pd

    notes: list[str] = []
    metas = {}
    for s in list(prices):
        metas[s] = chart_meta(s)
        time.sleep(0.05)
    if as_of is None:
        cands = [x.index.max().date() for x in prices.values() if len(x)]
        cands += [m["rmt"].date() for m in metas.values() if m and m["rmt"]]
        if not cands:
            raise RuntimeError("no price dates available to pick as-of")
        as_of = max(cands)
    filled = 0
    missing_meta = []
    for s, x in prices.items():
        ts = pd.Timestamp(as_of)
        have = ts in x.index and pd.notna(x.loc[ts, "Close"])
        if have:
            continue
        m = metas.get(s)
        if m and m["rmt"] and m["rmt"].date() == as_of and m["rmp"] is not None:
            high = m["bar_high"] if (m["last_bar"] == as_of and m["bar_high"] is not None) else m["rmp"]
            x.loc[ts, "Close"] = float(m["rmp"])
            x.loc[ts, "High"] = float(high)
            prices[s] = x.sort_index()
            filled += 1
        else:
            missing_meta.append(s)
    if filled:
        notes.append(
            f"Yahoo's daily closing price for {as_of} was not filled in for {filled} symbols; "
            "the regular-market price stamped at the close (chart endpoint) was used instead."
        )
    return as_of, notes, filled, missing_meta


def yf_sector(symbol: str) -> str:
    try:
        import yfinance as yf
        return norm_sector(yf.Ticker(symbol).info.get("sector"))
    except Exception:
        return ""


def analyze(index: str, as_of: Optional[dt.date] = None) -> dict:
    import pandas as pd

    cons, cnote, excluded = constituents(index)
    year_anchor = as_of or dt.date.today()
    start = year_start(year_anchor).isoformat()
    end_day = as_of or dt.date.today()
    end = (end_day + dt.timedelta(days=1)).isoformat()
    prices = download_daily(cons["yahoo"].tolist(), start, end)
    as_of, notes, _filled, _missing = fill_latest_close(prices, as_of)

    rows: list[dict] = []
    failures: list[dict] = []
    stale: list[dict] = []
    for _, c in cons.iterrows():
        x = prices.get(c["yahoo"])
        if x is None:
            failures.append({"symbol": c["symbol"], "name": c["name"], "reason": "no price data from Yahoo"})
            continue
        x = x[x.index <= pd.Timestamp(as_of)].dropna(subset=["Close"])
        if x.empty:
            failures.append({
                "symbol": c["symbol"],
                "name": c["name"],
                "reason": f"no closes in {as_of.year} up to as-of",
            })
            continue
        last_date = x.index.max().date()
        if last_date != as_of:
            stale.append({"symbol": c["symbol"], "name": c["name"], "last_close_date": str(last_date)})
            failures.append({
                "symbol": c["symbol"],
                "name": c["name"],
                "reason": f"no usable close on {as_of} (last close {last_date}); excluded",
            })
            continue
        window = x[x.index >= pd.Timestamp(high_from(as_of))]
        if window.empty:
            failures.append({
                "symbol": c["symbol"],
                "name": c["name"],
                "reason": f"no closes from {high_from(as_of)} through {as_of}",
            })
            continue
        hi_idx = window["Close"].idxmax()
        close = float(x["Close"].iloc[-1])
        hi = float(window.loc[hi_idx, "Close"])
        off = (1 - close / hi) * 100
        sector = c["sector"]
        if sector in ("", "Other", "Cash and/or Derivatives"):
            sector = yf_sector(c["yahoo"]) or "Unclassified"
        rows.append({
            "ticker": c["symbol"],
            "company": c["name"],
            "sector": sector,
            "close": round(close, 2),
            "high_close": round(hi, 2),
            "high_date": str(hi_idx.date()),
            "pct_off": round(off, 4),
            "bucket": bucket(off),
            "first_date": str(x.index.min().date()),
            "last_date": str(last_date),
        })

    source = {
        "constituents": cnote,
        "constituents_url": SOURCES[index],
        "prices": "Yahoo Finance daily prices via yfinance (split-adjusted, not dividend-adjusted closes)",
    }
    return build_result(
        index=index,
        as_of=as_of,
        source=source,
        rows=rows,
        failures=failures,
        excluded=excluded,
        notes=notes,
        stale=stale,
        constituents=int(len(cons)),
    )


def _kv_get(key: str):
    fn = getattr(B, "_kv_get", None)
    if callable(fn):
        return fn(key)
    return None


def _kv_put(key: str, value) -> bool:
    fn = getattr(B, "_kv_put", None)
    if callable(fn):
        return bool(fn(key, value))
    return False


def _cached(index: str):
    payload = _kv_get(KV_PREFIX + index)
    if isinstance(payload, dict) and payload.get("index") == index:
        return payload
    mem = _mem_latest.get(index)
    return mem if isinstance(mem, dict) else None


def _store(index: str, result: dict) -> None:
    _mem_latest[index] = result
    _kv_put(KV_PREFIX + index, result)


def _as_of_map() -> dict:
    out = {}
    for ix in INDEXES:
        row = _cached(ix)
        out[ix] = row.get("as_of") if isinstance(row, dict) else None
    return out


def status_payload() -> dict:
    with _job_lock:
        snap = dict(_job)
        snap["done"] = list(_job.get("done") or [])
    snap["as_of"] = _as_of_map()
    return snap


def latest_payload() -> dict:
    indexes = {}
    for ix in INDEXES:
        row = _cached(ix)
        if row:
            indexes[ix] = row
    if not indexes:
        return {"exists": False}
    return {"exists": True, "indexes": indexes, "as_of": _as_of_map()}


def _run_job() -> None:
    compute = _compute_fn or analyze
    errors: list[str] = []
    try:
        for ix in INDEXES:
            with _job_lock:
                _job["index"] = ix
            try:
                result = compute(ix)
                if not isinstance(result, dict) or result.get("index") != ix:
                    raise RuntimeError(f"{ix} compute returned an incomplete result")
                _store(ix, result)
                with _job_lock:
                    _job["done"] = list(_job.get("done") or []) + [ix]
            except Exception as exc:
                errors.append(f"{ix}: {exc}")
                with _job_lock:
                    _job["error"] = "; ".join(errors)
        with _job_lock:
            _job["error"] = "; ".join(errors) if errors else None
            _job["finished_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
    finally:
        with _job_lock:
            _job["running"] = False
            _job["index"] = None


def start_refresh() -> dict:
    with _job_lock:
        if _job["running"]:
            out = dict(_job)
            out["done"] = list(_job.get("done") or [])
            out["started"] = False
            out["as_of"] = _as_of_map()
            return out
        _job["running"] = True
        _job["index"] = None
        _job["done"] = []
        _job["error"] = None
        _job["started_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
        _job["finished_at"] = None
    thread = threading.Thread(target=_run_job, name="index-drawdowns", daemon=True)
    thread.start()
    out = status_payload()
    out["started"] = True
    out["running"] = True
    return out


def reset_job_state_for_tests() -> None:
    """Clear in-memory job and cache. Tests only."""
    with _job_lock:
        _job.update({
            "running": False,
            "index": None,
            "done": [],
            "error": None,
            "started_at": None,
            "finished_at": None,
        })
    _mem_latest.clear()


def set_compute_fn_for_tests(fn: Optional[Callable[..., dict]]) -> None:
    global _compute_fn
    _compute_fn = fn


def mount(ns: dict) -> None:
    for key in ("app", "_kv_get", "_kv_put", "_claims_or_401"):
        if key in ns:
            setattr(B, key, ns[key])
    ns["app"].include_router(router)


def _require_auth(request: Request) -> dict:
    claims_fn = getattr(B, "_claims_or_401", None)
    if callable(claims_fn):
        return claims_fn(request)
    claims = getattr(request.state, "auth_claims", None)
    if claims:
        return claims
    raise HTTPException(status_code=401, detail="Authentication required")


@router.post("/api/index-drawdowns/refresh")
def post_index_drawdowns_refresh(request: Request):
    _require_auth(request)
    return start_refresh()


@router.get("/api/index-drawdowns/status")
def get_index_drawdowns_status(request: Request):
    _require_auth(request)
    return status_payload()


@router.get("/api/index-drawdowns/latest")
def get_index_drawdowns_latest(request: Request):
    _require_auth(request)
    return latest_payload()
