# api/domains/_financials_body.py
# ---------------------------------------------------------------------------
# Financials store, market-data cache, company dashboard, Value Line sheet,
# and price-history. This file is EXEC'd into api.server's module namespace by
# api.domains.financials_api.mount() so it can use server helpers (_fund_conn,
# _claims_or_401, app, …) without circular imports.
#
# Edit freely; keep using the same helper names as server.py.
# Do NOT import this module for side effects — call financials_api.mount(mod).
# ---------------------------------------------------------------------------

# === extracted from server.py lines 23340-25155 ===
# ═══════════════════════════════════════════════════════════════════════
# Structured financial statements (SEC EDGAR XBRL → queryable Postgres store)
# ─────────────────────────────────────────────────────────────────────────
# The analyst report flow already pulls SEC XBRL data, but throws away the
# parsed numbers after rendering them into prose. This store PERSISTS a
# multi-year quarterly + annual history (income statement, balance sheet,
# cash flow, comprehensive income) so it can be screened across companies,
# charted per company, and cited consistently by the AI Analyst.
# ═══════════════════════════════════════════════════════════════════════
_fin_sync_jobs: dict[str, dict] = {}             # financials sync jobs
# Manual/UI job cap. Overnight batch uses FIN_OVERNIGHT_BUDGET (default 400/night)
# and resumes across nights — never loads the full universe into memory at once.
_FIN_SYNC_CAP = 800
_FIN_UNIVERSE_CACHE: dict[str, tuple] = {}        # key → (epoch, rows)
_FIN_UNIVERSE_TTL_S = 24 * 3600
_FIN_UNIVERSE_WARM_LOCK = threading.Lock()
_FIN_UNIVERSE_WARMING = False
_FIN_DASH_CACHE: dict = {}                         # (ticker, period) → (epoch, payload)
_FIN_DASH_TTL_S = 600                              # 10 min — mobile was 17–23s cold
_FIN_8K_CACHE: dict = {}                           # ticker → (epoch, payload)
_FIN_8K_TTL_S = 3600
_FIN_8K_NEG_TTL_S = 900
# Overnight: sequential SEC pulls (1 ticker at a time) → same RAM footprint as
# interactive use. No LLM tokens. Postgres growth is slim numerics only
# (~tens of MB at full US-listed scale). Safe on Railway hobby/pro without
# upsizing the service. Kill switch: FIN_OVERNIGHT_SYNC=0 or automation UI.
_FIN_OVERNIGHT_BUDGET = max(50, min(int(os.environ.get("FIN_OVERNIGHT_BUDGET") or "400"), 800))
_FIN_OVERNIGHT_YEARS = max(3, min(int(os.environ.get("FIN_OVERNIGHT_YEARS") or "6"), 12))
# Chunk size for continuous supervisor — short runs survive Railway restarts better
# than one multi-hour thread. Missing-only; never overwrites stored names.
_FIN_CHUNK_SIZE = max(25, min(int(os.environ.get("FIN_CHUNK_SIZE") or "150"), 400))
_FIN_TICKER_TIMEOUT_S = max(30, min(int(os.environ.get("FIN_TICKER_TIMEOUT_S") or "90"), 180))
_DBX_FIN_BACKUP = "/Financials/company_financials.jsonl.gz"
_FIN_WORKER_LOCK = threading.Lock()
_FIN_WORKER_ACTIVE = False

# Extractor metric name (CamelCase) → DB column (snake_case). Insertion order
# defines the column order used when binding values, so keep them in sync.
_FIN_COLMAP = {
    "Revenue": "revenue", "CostOfRevenue": "cost_of_revenue", "GrossProfit": "gross_profit",
    "OperatingIncome": "operating_income", "NetIncome": "net_income",
    "ComprehensiveIncome": "comprehensive_income",
    "OtherComprehensiveIncome": "other_comprehensive_income",
    "RnD": "rnd", "DepreciationAmortization": "dep_amort",
    "OperatingCashFlow": "operating_cash_flow", "CapEx": "capex",
    "FreeCashFlow": "free_cash_flow", "Dividends": "dividends", "BuybacksCash": "buybacks",
    "EBITDA": "ebitda", "DilutedEPS": "diluted_eps", "DilutedShares": "diluted_shares",
    "SharesOutstanding": "shares_outstanding", "Cash": "cash",
    "ShortTermInvestments": "short_term_investments", "TotalAssets": "total_assets",
    "TotalLiabilities": "total_liabilities", "StockholdersEquity": "stockholders_equity",
    "LongTermDebt": "long_term_debt", "ShortTermDebt": "short_term_debt", "TotalDebt": "total_debt",
    "LeaseLiability": "lease_liability",
    "LeaseLiabilityCurrent": "lease_liability_current",
    "LeaseLiabilityNoncurrent": "lease_liability_noncurrent",
    "GrossMargin": "gross_margin", "OperatingMargin": "operating_margin",
    "NetMargin": "net_margin", "EBITDAMargin": "ebitda_margin",
}


def _http_get_text(url: str, timeout: float = 8.0) -> str:
    """Free HTTP GET with a real User-Agent. Falls back to an unverified SSL
    context when the local cert store is broken (common on some macOS Python
    installs); Railway/production normally uses the verified path."""
    import urllib.request
    req = urllib.request.Request(
        url, headers={"User-Agent": "DGACapitalResearch/1.0 (financials-universe; contact@dgacapital.com)"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", "replace")
    except Exception:
        import ssl
        ctx = ssl._create_unverified_context()
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            return resp.read().decode("utf-8", "replace")


def _fin_universe_sp500() -> list[dict]:
    """S&P 500 constituents from the free datasets/s-and-p-500-companies CSV
    (GitHub). Includes GICS sector + sub-industry for comps. Cached 24h."""
    cached = _FIN_UNIVERSE_CACHE.get("sp500")
    if cached and (time.time() - cached[0]) < _FIN_UNIVERSE_TTL_S:
        return list(cached[1])
    url = ("https://raw.githubusercontent.com/datasets/s-and-p-500-companies/"
           "master/data/constituents.csv")
    text = _http_get_text(url)
    import csv, io
    rows = []
    rdr = csv.DictReader(io.StringIO(text))
    for r in rdr:
        # Source uses BRK.B / BF.B style — keep as-is (matches SEC / our store).
        sym = (r.get("Symbol") or r.get("symbol") or "").strip().upper()
        sym = sym.replace("-", ".")
        if not sym or not re.match(r"^[A-Z][A-Z0-9.]{0,6}$", sym):
            continue
        rows.append({
            "ticker": sym,
            "name": (r.get("Security") or r.get("Name") or "").strip() or None,
            "sector": (r.get("GICS Sector") or r.get("Sector") or "").strip() or None,
            "industry": (r.get("GICS Sub-Industry") or r.get("Industry") or "").strip() or None,
            "source": "sp500",
        })
    if len(rows) < 400:
        raise RuntimeError(f"S&P 500 list too short ({len(rows)}) — source may have moved")
    _FIN_UNIVERSE_CACHE["sp500"] = (time.time(), rows)
    return list(rows)


def _fin_universe_nasdaq100() -> list[dict]:
    """Nasdaq-100 from Wikipedia (free). Sector column when present. Cached 24h."""
    cached = _FIN_UNIVERSE_CACHE.get("nasdaq100")
    if cached and (time.time() - cached[0]) < _FIN_UNIVERSE_TTL_S:
        return list(cached[1])
    # Wikipedia free page (full Nasdaq Composite listing is ~3–4k names — not
    # offered as a one-click job). Prefer the wikitable whose header has Ticker.
    rows = []
    try:
        html = _http_get_text("https://en.wikipedia.org/wiki/Nasdaq-100")
        tables = re.findall(
            r'<table[^>]*class="[^"]*wikitable[^"]*"[^>]*>[\s\S]*?</table>',
            html, re.I)
        body = ""
        for t in tables:
            if re.search(r'Ticker|Symbol', t, re.I):
                body = t
                break
        body = body or (tables[0] if tables else "")
        for tr in re.findall(r'<tr[\s\S]*?</tr>', body, re.I):
            tds = re.findall(r'<td[^>]*>([\s\S]*?)</td>', tr, re.I)
            if not tds:
                continue
            raw = re.sub(r'<[^>]+>', '', tds[0]).strip().upper()
            raw = raw.replace("&amp;", "&").split()[0] if raw else ""
            if not re.match(r"^[A-Z][A-Z0-9.\-]{0,6}$", raw):
                continue
            name = re.sub(r'<[^>]+>', '', tds[1]).strip() if len(tds) > 1 else None
            sector = re.sub(r'<[^>]+>', '', tds[2]).strip() if len(tds) > 2 else None
            rows.append({
                "ticker": raw.replace("-", "."),
                "name": name or None,
                "sector": sector or None,
                "industry": None,
                "source": "nasdaq100",
            })
    except Exception as e:
        print(f"[fin-universe] nasdaq100 wiki failed: {e!s:.140}", flush=True)
        rows = []
    # Dedupe
    seen, out = set(), []
    for r in rows:
        if r["ticker"] in seen:
            continue
        seen.add(r["ticker"])
        out.append(r)
    if len(out) < 80:
        raise RuntimeError(f"Nasdaq-100 list too short ({len(out)}) — source may have moved")
    _FIN_UNIVERSE_CACHE["nasdaq100"] = (time.time(), out)
    return list(out)


def _fin_universe_nasdaq_listed() -> list[dict]:
    """Full Nasdaq-listed common stocks from the free nasdaqtrader.com symbol
    directory (not ETFs, not test issues). ~4k names. Cached 24h."""
    cached = _FIN_UNIVERSE_CACHE.get("nasdaq_listed")
    if cached and (time.time() - cached[0]) < _FIN_UNIVERSE_TTL_S:
        return list(cached[1])
    text = _http_get_text("https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt")
    rows = []
    for line in text.splitlines()[1:]:
        if not line or line.startswith("File Creation"):
            continue
        p = line.split("|")
        if len(p) < 8:
            continue
        # Symbol|Security Name|Market Category|Test Issue|Financial Status|Round Lot|ETF|NextShares
        sym, name, _mkt, test, _fs, _lot, etf = p[0], p[1], p[2], p[3], p[4], p[5], p[6]
        if test == "Y" or etf == "Y":
            continue
        sym = (sym or "").strip().upper()
        if not re.match(r"^[A-Z][A-Z0-9.]{0,6}$", sym):
            continue
        # Skip warrants / units / rights noise when obvious from name
        nl = (name or "").lower()
        if any(x in nl for x in (" warrant", " right", " unit", " preferred")):
            continue
        rows.append({"ticker": sym, "name": (name or "").strip() or None,
                     "sector": None, "industry": None, "source": "nasdaq_listed"})
    if len(rows) < 1000:
        raise RuntimeError(f"Nasdaq listed list too short ({len(rows)})")
    _FIN_UNIVERSE_CACHE["nasdaq_listed"] = (time.time(), rows)
    return list(rows)


def _fin_universe_nyse_listed() -> list[dict]:
    """NYSE / NYSE American / etc. common stocks from free nasdaqtrader
    otherlisted.txt. Covers most of Russell 1000 (large/mid US). Cached 24h."""
    cached = _FIN_UNIVERSE_CACHE.get("nyse_listed")
    if cached and (time.time() - cached[0]) < _FIN_UNIVERSE_TTL_S:
        return list(cached[1])
    text = _http_get_text("https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt")
    rows = []
    for line in text.splitlines()[1:]:
        if not line or line.startswith("File Creation"):
            continue
        p = line.split("|")
        if len(p) < 8:
            continue
        # ACT Symbol|Security Name|Exchange|CQS Symbol|ETF|Round Lot|Test Issue|NASDAQ Symbol
        sym, name, _ex, _cqs, etf, _lot, test = p[0], p[1], p[2], p[3], p[4], p[5], p[6]
        if test == "Y" or etf == "Y":
            continue
        sym = (sym or "").strip().upper()
        # CQS uses dots/spaces; normalize
        sym = sym.replace(" ", "").replace("-", ".")
        if not re.match(r"^[A-Z][A-Z0-9.]{0,6}$", sym):
            continue
        nl = (name or "").lower()
        if any(x in nl for x in (" warrant", " right", " unit", " preferred")):
            continue
        rows.append({"ticker": sym, "name": (name or "").strip() or None,
                     "sector": None, "industry": None, "source": "nyse_listed"})
    if len(rows) < 500:
        raise RuntimeError(f"NYSE/other listed list too short ({len(rows)})")
    _FIN_UNIVERSE_CACHE["nyse_listed"] = (time.time(), rows)
    return list(rows)


def _fin_universe_us_listed() -> list[dict]:
    """Full free US equity directory: Nasdaq + NYSE/AMEX common stocks.
    Supersets full Nasdaq + Russell 1000 for comps (R1000 is not redistributed
    as a free official CSV). Deduped. Cached 24h."""
    cached = _FIN_UNIVERSE_CACHE.get("us_listed")
    if cached and (time.time() - cached[0]) < _FIN_UNIVERSE_TTL_S:
        return list(cached[1])
    by = {}
    for r in _fin_universe_nasdaq_listed() + _fin_universe_nyse_listed():
        t = r["ticker"]
        if t not in by:
            by[t] = r
        else:
            # Prefer keeping a name if the other is blank
            if not by[t].get("name") and r.get("name"):
                by[t]["name"] = r["name"]
    rows = list(by.values())
    _FIN_UNIVERSE_CACHE["us_listed"] = (time.time(), rows)
    return list(rows)


def _fin_universe_rows(universe: str) -> list[dict]:
    """Resolve a named free universe into [{ticker, name, sector, industry}]."""
    u = (universe or "reports").strip().lower()
    if u in ("sp500", "s&p500", "s&p 500"):
        return _fin_universe_sp500()
    if u in ("nasdaq100", "ndx", "nasdaq-100"):
        return _fin_universe_nasdaq100()
    if u in ("sp500_nasdaq100", "sp500+nasdaq100", "broad", "indices"):
        by = {}
        for r in _fin_universe_sp500() + _fin_universe_nasdaq100():
            by[r["ticker"]] = {**by.get(r["ticker"], {}), **{k: v for k, v in r.items() if v}}
            by[r["ticker"]]["ticker"] = r["ticker"]
        return list(by.values())
    if u in ("nasdaq_listed", "nasdaq", "nasdaq_all", "nasdaq_composite"):
        return _fin_universe_nasdaq_listed()
    if u in ("nyse_listed", "nyse", "russell1000", "r1000"):
        # Russell 1000 is not free as an official list; NYSE+AMEX common stocks
        # plus SP500 is the free proxy. True R1000 lives mostly on NYSE/Nasdaq.
        # For "russell1000" we return us_listed (covers it) via alias below.
        if u in ("russell1000", "r1000"):
            return _fin_universe_us_listed()
        return _fin_universe_nyse_listed()
    if u in ("us_listed", "full", "overnight", "nasdaq_russell"):
        return _fin_universe_us_listed()
    return []


def _fin_persist_universe_meta(rows: list[dict]) -> int:
    """Upsert GICS/wiki sector+industry into security_meta so peer comps work
    without a separate market sync. Free data only."""
    if not rows or not (_PSYCOPG2_OK and os.environ.get("DATABASE_URL")):
        return 0
    n = 0
    try:
        _ensure_market_tables()
        with _fund_conn() as conn, conn.cursor() as cur:
            for r in rows:
                tk = (r.get("ticker") or "").upper()
                if not tk:
                    continue
                if not (r.get("sector") or r.get("industry") or r.get("name")):
                    continue
                _store_meta(cur, tk, {
                    "sector": r.get("sector"),
                    "industry": r.get("industry"),
                    "name": r.get("name"),
                    "source": r.get("source") or "fin-universe",
                })
                n += 1
            conn.commit()
    except Exception as e:
        print(f"[fin-universe] meta persist failed: {e!s:.140}", flush=True)
    return n


def _fin_nightly_enabled() -> bool:
    """Nightly refresh for followed names (reports + watchlist)."""
    env = (os.environ.get("FIN_NIGHTLY") or os.environ.get("FIN_OVERNIGHT_SYNC") or "").strip().lower()
    if env in ("0", "false", "off", "no"):
        return False
    if env in ("1", "true", "on", "yes"):
        return True
    try:
        raw = _kv_get("automation.settings") or {}
        s = _get_automation_settings()
        if "fin_nightly" in raw:
            return bool(s.get("fin_nightly", {}).get("enabled", True))
        # Fall back to legacy fin_overnight key if never migrated
        if "fin_overnight" in raw:
            return bool(s.get("fin_overnight", {}).get("enabled", True))
        return bool(s.get("fin_nightly", {}).get("enabled", True))
    except Exception:
        return True


def _fin_monthly_enabled() -> bool:
    env = (os.environ.get("FIN_MONTHLY") or "").strip().lower()
    if env in ("0", "false", "off", "no"):
        return False
    if env in ("1", "true", "on", "yes"):
        return True
    try:
        return bool(_get_automation_settings().get("fin_monthly", {}).get("enabled", False))
    except Exception:
        return True


def _fin_us_backfill_enabled() -> bool:
    """Continuous full-US chunk supervisor — OFF by default (keeps Railway quiet)."""
    env = (os.environ.get("FIN_US_BACKFILL") or "").strip().lower()
    if env in ("0", "false", "off", "no"):
        return False
    if env in ("1", "true", "on", "yes"):
        return True
    try:
        return bool(_get_automation_settings().get("fin_us_backfill", {}).get("enabled", False))
    except Exception:
        return False


def _fin_overnight_enabled() -> bool:
    """Backward-compat alias → nightly followed refresh."""
    return _fin_nightly_enabled()


def _fin_followed_tickers() -> list[str]:
    """Tickers the GP actually follows: saved reports ∪ all watchlists.
    Small set — safe for nightly SEC refresh without taxing Railway."""
    out: set[str] = set()
    if not (_PSYCOPG2_OK and os.environ.get("DATABASE_URL")):
        return []
    try:
        with _fund_conn() as conn, conn.cursor() as cur:
            try:
                cur.execute("""SELECT DISTINCT UPPER(ticker) FROM analyst_reports
                                WHERE archived IS NOT TRUE AND ticker IS NOT NULL""")
                for (t,) in (cur.fetchall() or []):
                    if t and re.match(r"^[A-Z][A-Z0-9.]{0,6}$", str(t)):
                        out.add(str(t))
            except Exception as e:
                print(f"[fin] followed reports: {e!s:.100}", flush=True)
            try:
                cur.execute("""SELECT DISTINCT UPPER(ticker) FROM watchlists
                                WHERE ticker IS NOT NULL""")
                for (t,) in (cur.fetchall() or []):
                    if t and re.match(r"^[A-Z][A-Z0-9.]{0,6}$", str(t)):
                        out.add(str(t))
            except Exception as e:
                print(f"[fin] followed watchlist: {e!s:.100}", flush=True)
    except Exception as e:
        print(f"[fin] followed tickers failed: {e!s:.120}", flush=True)
    return sorted(out)


def _fin_store_oldest_tickers(limit: int = 200, exclude: set[str] | None = None) -> list[str]:
    """Oldest-updated names already in company_financials (for monthly refresh)."""
    exclude = exclude or set()
    try:
        with _fund_conn() as conn, conn.cursor() as cur:
            cur.execute("""
                SELECT ticker FROM company_financials
                 GROUP BY ticker
                 ORDER BY MAX(updated_at) ASC NULLS FIRST
                 LIMIT %s
            """, (max(1, min(int(limit), 500)),))
            return [str(r[0]).upper() for r in (cur.fetchall() or [])
                    if r and r[0] and str(r[0]).upper() not in exclude]
    except Exception as e:
        print(f"[fin] oldest tickers failed: {e!s:.120}", flush=True)
        return []


def _fin_pt_now() -> datetime:
    """US/Pacific now (DST-aware when zoneinfo is present)."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("America/Los_Angeles"))
    except Exception:
        return _now_pacific()


def _fin_window_hours() -> tuple[int, int]:
    cfg = {}
    try:
        cfg = (_get_automation_settings().get("fin_nightly") or {})
    except Exception:
        cfg = {}
    start = int(cfg.get("window_start_hour", 23) or 23)
    end = int(cfg.get("window_end_hour", 6) or 6)
    start = max(0, min(23, start))
    end = max(0, min(23, end))
    return start, end


def _fin_in_overnight_window(now: datetime | None = None) -> bool:
    """True inside 11:00pm–6:00am PT (wraps midnight)."""
    t = (now or _fin_pt_now()).time()
    start, end = _fin_window_hours()
    if start == end:
        return True
    if start > end:
        return t.hour >= start or t.hour < end
    return start <= t.hour < end


def _fin_secs_until_window_open() -> float:
    now = _fin_pt_now()
    if _fin_in_overnight_window(now):
        return 0.0
    start, _end = _fin_window_hours()
    target = now.replace(hour=start, minute=0, second=0, microsecond=0)
    if now >= target:
        target += timedelta(days=1)
    return max(1.0, (target - now).total_seconds())


def _fin_secs_until_window_close() -> float:
    now = _fin_pt_now()
    if not _fin_in_overnight_window(now):
        return 0.0
    _start, end = _fin_window_hours()
    close = now.replace(hour=end, minute=0, second=0, microsecond=0)
    if now.hour >= 12 and end < 12:
        close += timedelta(days=1)
    return max(0.0, (close - now).total_seconds())


def _fin_cost_card() -> dict:
    """User-facing cost — SEC is free; no LLM. Railway CPU only in-window."""
    return {
        "sec_usd": 0,
        "llm_usd": 0,
        "label": "$0 SEC · $0 LLM",
        "note": (
            "Public EDGAR only. Typical nightly: 1 daily-index file + companyfacts "
            "for names that filed a 10-K/10-Q that day (often 5–40). A few minutes "
            "of Railway CPU inside 11:00pm–6:00am PT. Rematerialize of the existing "
            "store is also $0 SEC, ~1–2s/name, pauses at 6:00am PT and resumes the "
            "next night. Full US listed fill is off unless you launch it."
        ),
    }


def _fin_stored_ticker_set() -> set[str]:
    try:
        with _fund_conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT DISTINCT ticker FROM company_financials")
            return {str(r[0]).upper() for r in (cur.fetchall() or []) if r and r[0]}
    except Exception as e:
        print(f"[fin] stored ticker set: {e!s:.120}", flush=True)
        return set()


def _fin_publish_notice(**kw) -> dict:
    """Desktop Desk popup payload. Overwrites the previous notice."""
    rec = {
        "id": kw.get("id") or ("FINN_" + datetime.utcnow().strftime("%Y%m%d%H%M%S")),
        "kind": kw.get("kind") or "nightly",
        "status": kw.get("status") or "done",
        "title": kw.get("title") or "SEC financials",
        "body": kw.get("body") or "",
        "updated": list(kw.get("updated") or [])[:120],
        "updated_count": int(kw.get("updated_count") or len(kw.get("updated") or [])),
        "scanned": int(kw.get("scanned") or 0),
        "done": kw.get("done"),
        "total": kw.get("total"),
        "window": kw.get("window") or "11:00pm–6:00am PT",
        "cost": kw.get("cost") or _fin_cost_card(),
        "ts": datetime.utcnow().isoformat() + "Z",
        "job_id": kw.get("job_id"),
    }
    rec["updated_tickers"] = [
        u.get("ticker") if isinstance(u, dict) else str(u)
        for u in rec["updated"] if u
    ][:120]
    try:
        _kv_put("fin.desk_notice", rec)
    except Exception as e:
        print(f"[fin] notice persist: {e!s:.100}", flush=True)
    return rec


def _fin_new_filing_tickers(days: int = 2, user_agent: str | None = None) -> list[dict]:
    """Tickers in our store (or followed) that filed 10-K/10-Q in the last N days.

    One HTTP GET per calendar day (daily master index). Never walks the
    whole 5,043-name warehouse.
    """
    import sec_edgar_xbrl as _edgar
    now = _fin_pt_now()
    want: dict[str, dict] = {}
    try:
        ua = user_agent or analyst.get_sec_user_agent()
    except Exception:
        ua = user_agent
    for i in range(max(1, int(days))):
        d = (now - timedelta(days=i)).date()
        try:
            rows = _edgar.fetch_daily_master_index(d, user_agent=ua) or []
        except Exception as e:
            print(f"[fin] daily index {d}: {e!s:.120}", flush=True)
            rows = []
        for row in rows:
            cik = row.get("cik")
            tk = _edgar.resolve_ticker_for_cik(cik, user_agent=ua)
            if not tk:
                continue
            tk = tk.upper()
            prev = want.get(tk)
            if not prev or str(row.get("filed") or "") >= str(prev.get("filed") or ""):
                want[tk] = {
                    "ticker": tk,
                    "cik": cik,
                    "form": row.get("form"),
                    "filed": row.get("filed"),
                    "company": row.get("company"),
                    "accession": row.get("accession") or "",
                    "filename": row.get("filename") or "",
                }
    if not want:
        return []
    allow = _fin_stored_ticker_set() | set(_fin_followed_tickers())
    return [want[t] for t in sorted(want) if t in allow]


def _fin_merge_overnight_rows(hits: list, updated: list) -> list[dict]:
    """Every overnight 10-K/10-Q in coverage, tagged new-period vs already current."""
    by = {
        str(u.get("ticker") or "").upper(): u
        for u in (updated or [])
        if isinstance(u, dict) and u.get("ticker")
    }
    rows: list[dict] = []
    seen: set[str] = set()
    for h in hits or []:
        if not isinstance(h, dict):
            continue
        tk = str(h.get("ticker") or "").upper()
        if not tk or tk in seen:
            continue
        seen.add(tk)
        u = by.get(tk) or {}
        new_p = tk in by
        cik = h.get("cik") or u.get("cik") or ""
        accession = h.get("accession") or u.get("accession") or ""
        filing_url = ""
        if cik and accession:
            try:
                import sec_edgar_xbrl as _edgar
                filing_url = _edgar.filing_index_url(cik, accession)
            except Exception:
                filing_url = ""
        rows.append({
            "ticker": tk,
            "form": u.get("form") or h.get("form"),
            "filed": u.get("filed") or h.get("filed"),
            "company": h.get("company") or u.get("company"),
            "latest_period_end": u.get("latest_period_end"),
            "fp": u.get("fp"),
            "cik": cik,
            "accession": accession,
            "filing_url": filing_url,
            "status": "new_period" if new_p else "downloaded",
        })
    for tk, u in by.items():
        if tk in seen:
            continue
        rows.append({
            **u,
            "ticker": tk,
            "status": u.get("status") or "new_period",
        })
    return rows


def _fin_nightly_notice_text(rows: list[dict], *, paused: bool = False) -> tuple[str, str]:
    """Title + body that always names the overnight filings (never only a count)."""
    n = len(rows or [])
    n_new = sum(1 for r in (rows or []) if (r or {}).get("status") == "new_period")
    if paused:
        title = f"SEC nightly paused · {n_new} updated, resumes tonight"
        remain = "Remaining names resume at 11:00pm PT."
    elif not n:
        return (
            "SEC nightly · no new filings",
            "Checked the EDGAR daily index for the last 2 days. "
            "No 10-K or 10-Q from names we follow.",
        )
    else:
        title = f"SEC nightly · {n} overnight filing{'s' if n != 1 else ''}"
        remain = ""
    bits = []
    for r in (rows or [])[:24]:
        tk = r.get("ticker") or ""
        form = r.get("form") or "10-K/10-Q"
        filed = str(r.get("filed") or "")[:10]
        bit = f"{tk} {form}"
        if filed:
            bit += f" filed {filed}"
        bits.append(bit)
    extra = f" (+{n - 24} more)" if n > 24 else ""
    body = "Overnight 10-K/10-Q in coverage: " + "; ".join(bits) + extra + "."
    if remain:
        body += " " + remain
    return title, body


def _run_fin_nightly_followed(job_id: str | None = None) -> dict:
    """Nightly: refresh ONLY names that filed a 10-K/10-Q recently.

    Does not walk the full store. Pauses at 6:00am PT if still running.
    """
    years = _FIN_OVERNIGHT_YEARS
    jid = job_id or ("FINNIGHT_" + _fin_pt_now().strftime("%Y%m%d"))
    try:
        ua = analyst.get_sec_user_agent()
    except Exception as e:
        _fin_job_set(jid, stage="error", status="error",
                     label=f"SEC_USER_AGENT missing: {e!s:.80}")
        return _fin_sync_jobs.get(jid) or {}
    hits = _fin_new_filing_tickers(days=2, user_agent=ua)
    tickers = [h["ticker"] for h in hits]
    state = _kv_get("fin_nightly.scan_state") or {}
    already = list(state.get("done_tickers") or [])
    if state.get("job_id") == jid and already:
        done_set = {str(t).upper() for t in already}
        tickers = [t for t in tickers if t not in done_set]
        updated = list(state.get("updated") or [])
    else:
        updated = []
        already = []
    _fin_job_set(jid, stage="syncing", status="running",
                 label=(f"Nightly new filings ({len(hits)} in index, "
                        f"{len(tickers)} still to pull)…"),
                 started_at=time.time(), total=len(hits) or len(tickers),
                 done=len(already), stored=0, universe="new_filings")
    if not hits:
        _fin_job_set(jid, stage="done", status="done",
                     label="✓ Nightly: no new 10-K/10-Q in the last 2 days",
                     result={"periods_stored": 0, "names": 0, "updated": []})
        last = {
            "ts": datetime.utcnow().isoformat() + "Z",
            "job_id": jid,
            "count": 0,
            "scanned": 0,
            "updated": [],
            "updated_count": 0,
            "updated_tickers": [],
            "label": "no new 10-K/10-Q",
            "kind": "nightly",
        }
        _kv_put("fin_nightly.last", last)
        _kv_put("fin_nightly.scan_state", {})
        _fin_publish_notice(
            id=jid, kind="nightly", status="done", job_id=jid,
            title="SEC nightly · no new filings",
            body="Checked EDGAR daily index for the last 2 days. No 10-K/10-Q "
                 "from names already in the store.",
            updated=[], scanned=0,
        )
        return _fin_sync_jobs[jid]

    stored_n = 0
    names_ok = 0
    names_fail = 0
    paused = False
    for i, tk in enumerate(tickers):
        if not _fin_in_overnight_window():
            paused = True
            break
        try:
            r = _sync_one_ticker_financials(
                tk, years_back=years, skip_if_stored=False, excel=False)
            stored_n += int(r.get("stored") or 0)
            already.append(tk)
            if r.get("new_filing"):
                names_ok += 1
                store_latest = r.get("latest_store") or {}
                updated.append({
                    "ticker": tk,
                    "form": next((h.get("form") for h in hits if h["ticker"] == tk), None),
                    "filed": next((h.get("filed") for h in hits if h["ticker"] == tk), None),
                    "latest_period_end": (store_latest.get("period_end") or "")[:10],
                    "fp": store_latest.get("fp"),
                    "prior_period_end": ((r.get("latest_before") or {}).get("period_end") or "")[:10] or None,
                })
            elif not r.get("errors"):
                names_ok += 1
            else:
                names_fail += 1
        except Exception as e:
            names_fail += 1
            print(f"[fin-nightly] {tk}: {e!s:.120}", flush=True)
        _fin_job_set(
            jid, done=len(already), stored=stored_n,
            label=f"Nightly {tk} ({len(already)}/{len(hits)}) · {len(updated)} updated",
            updated=updated)
        time.sleep(0.15)

    result = {
        "periods_stored": stored_n,
        "names": names_ok,
        "names_fail": names_fail,
        "updated": updated,
        "paused": paused,
        "scanned": len(hits),
    }
    if paused:
        _kv_put("fin_nightly.scan_state", {
            "job_id": jid, "done_tickers": already, "updated": updated,
        })
        label = (f"⏸ Nightly paused at 6:00am PT · {len(updated)} updated, "
                 f"{len(tickers) - (len(already) - len(state.get('done_tickers') or []))} remain — resumes tonight")
        _fin_job_set(jid, stage="paused", status="paused", label=label, result=result)
        status = "paused"
    else:
        _kv_put("fin_nightly.scan_state", {})
        label = (f"✓ Nightly new filings · {len(updated)} updated / {len(hits)} in index "
                 f"({names_fail} err)")
        _fin_job_set(jid, stage="done", status="done", label=label, result=result)
        status = "done"
    rows = _fin_merge_overnight_rows(hits, updated)
    title, body = _fin_nightly_notice_text(rows, paused=paused)
    last = {
        "ts": datetime.utcnow().isoformat() + "Z",
        "job_id": jid,
        "count": len(hits),
        "scanned": len(hits),
        "filings": hits[:80],
        "updated": rows[:80],
        "updated_count": sum(1 for u in rows if u.get("status") == "new_period"),
        "updated_tickers": [u.get("ticker") for u in rows if u.get("ticker")][:80],
        "label": label,
        "kind": "nightly",
        "paused": paused,
    }
    _kv_put("fin_nightly.last", last)
    _fin_publish_notice(
        id=jid, kind="nightly", status=status, job_id=jid,
        title=title, body=body, updated=rows, scanned=len(hits),
        done=len(already), total=len(hits),
    )
    return _fin_sync_jobs.get(jid) or {}


def _fin_remap_state() -> dict:
    return _kv_get("fin_remap.state") or {"status": "idle"}


def _fin_remap_save(state: dict) -> dict:
    _kv_put("fin_remap.state", state)
    return state


def _fin_queue_rematerialize(reason: str = "mapper / new line items") -> dict:
    """Queue a store rematerialize for the overnight window. Does not start now
    if the window is closed. Never fills missing US-listed names."""
    st = _fin_remap_state()
    if (st.get("status") or "") in ("queued", "running", "paused"):
        return st
    total = len(_fin_stored_ticker_set())
    jid = "FINREMAP_" + _fin_pt_now().strftime("%Y%m%d")
    st = {
        "status": "queued",
        "job_id": jid,
        "reason": reason,
        "queued_at": datetime.utcnow().isoformat() + "Z",
        "cursor": "",
        "done": 0,
        "total": total,
        "updated": [],
        "updated_count": 0,
        "names_ok": 0,
        "names_fail": 0,
    }
    _fin_remap_save(st)
    when = "now (window open)" if _fin_in_overnight_window() else "tonight at 11:00pm PT"
    _fin_publish_notice(
        id=jid, kind="remap", status="scheduled", job_id=jid,
        title="SEC rematerialize scheduled",
        body=(f"Queued for {when}. Existing store only ({total} names) — not a "
              f"full US listed backfill. $0 SEC. Pauses at 6:00am PT if still running."),
        updated=[], scanned=0, done=0, total=total,
    )
    return st


def _fin_cancel_rematerialize() -> dict:
    st = _fin_remap_state()
    st["status"] = "cancelled"
    st["cancelled_at"] = datetime.utcnow().isoformat() + "Z"
    _fin_remap_save(st)
    _fin_publish_notice(
        id=(st.get("job_id") or "FINREMAP_CANCEL") + "_x",
        kind="remap", status="cancelled", job_id=st.get("job_id"),
        title="SEC rematerialize cancelled",
        body="The overnight rematerialize will not run.",
        updated=st.get("updated") or [], done=st.get("done"), total=st.get("total"),
    )
    return st


def _run_fin_rematerialize_window(job_id: str | None = None) -> dict:
    """Overwrite existing store rows from current extractor. Overnight only.

    Pauses at 6:00am PT and resumes the next night from cursor.
    """
    st = _fin_remap_state()
    if (st.get("status") or "") not in ("queued", "paused", "running"):
        return st
    years = _FIN_OVERNIGHT_YEARS
    jid = job_id or st.get("job_id") or ("FINREMAP_" + _fin_pt_now().strftime("%Y%m%d"))
    tickers = sorted(_fin_stored_ticker_set())
    cursor = (st.get("cursor") or "").upper()
    if cursor:
        try:
            idx = tickers.index(cursor) + 1
        except ValueError:
            idx = int(st.get("done") or 0)
        tickers = tickers[max(0, idx):]
    st["status"] = "running"
    st["job_id"] = jid
    st["total"] = int(st.get("done") or 0) + len(tickers)
    _fin_remap_save(st)
    _fin_job_set(jid, stage="syncing", status="running",
                 label=f"Rematerialize {st.get('done') or 0}/{st.get('total')}…",
                 started_at=time.time(), total=st.get("total"),
                 done=st.get("done") or 0, universe="remap_store")
    import sec_edgar_xbrl as _edgar
    try:
        ua = analyst.get_sec_user_agent()
    except Exception as e:
        st["status"] = "paused"
        st["error"] = str(e)[:120]
        _fin_remap_save(st)
        return st
    updated = list(st.get("updated") or [])
    names_ok = int(st.get("names_ok") or 0)
    names_fail = int(st.get("names_fail") or 0)
    done = int(st.get("done") or 0)
    paused = False
    for tk in tickers:
        if not _fin_in_overnight_window():
            paused = True
            st["cursor"] = tk
            break
        try:
            res = _edgar.extract_financials_history(
                tk, years_back=years, user_agent=ua)
            rows = res.get("rows") or []
            n = int(_store_financials_rows(
                tk, res.get("cik"), res.get("entity_name"), rows,
                overwrite=True) or 0)
            names_ok += 1
            done += 1
            if n:
                updated.append({"ticker": tk, "rows_written": n})
                if len(updated) > 120:
                    updated = updated[-120:]
            st["cursor"] = tk
            st["done"] = done
            st["names_ok"] = names_ok
            st["updated"] = updated
            st["updated_count"] = len(updated)
            _fin_remap_save(st)
            _fin_job_set(jid, done=done, stored=len(updated),
                         label=f"Rematerialize {tk} ({done}/{st.get('total')})")
        except Exception as e:
            names_fail += 1
            done += 1
            st["cursor"] = tk
            st["done"] = done
            st["names_fail"] = names_fail
            _fin_remap_save(st)
            print(f"[fin-remap] {tk}: {e!s:.120}", flush=True)
        time.sleep(0.12)
    st["names_ok"] = names_ok
    st["names_fail"] = names_fail
    st["done"] = done
    st["updated"] = updated
    st["updated_count"] = len(updated)
    if paused:
        st["status"] = "paused"
        _fin_remap_save(st)
        _fin_job_set(jid, stage="paused", status="paused",
                     label=f"⏸ Rematerialize paused {done}/{st.get('total')} — resumes 11:00pm PT")
        _fin_publish_notice(
            id=jid + f"_p{done}", kind="remap", status="paused", job_id=jid,
            title=f"SEC rematerialize paused · {done}/{st.get('total')}",
            body=(f"6:00am PT window closed. {len(updated)} names wrote new/updated "
                  f"rows. Continues tonight at 11:00pm PT."),
            updated=updated, done=done, total=st.get("total"),
        )
    else:
        st["status"] = "done"
        st["finished_at"] = datetime.utcnow().isoformat() + "Z"
        _fin_remap_save(st)
        _fin_job_set(jid, stage="done", status="done",
                     label=f"✓ Rematerialize done {done} names · {len(updated)} wrote rows")
        names = ", ".join((u.get("ticker") or "") for u in updated[:12])
        extra = f" +{len(updated)-12} more" if len(updated) > 12 else ""
        _fin_publish_notice(
            id=jid + "_done", kind="remap", status="done", job_id=jid,
            title=f"SEC rematerialize complete · {done} names",
            body=(f"Existing store rewritten with current line items. "
                  f"{len(updated)} names had row updates"
                  + (f": {names}{extra}." if names else ".")),
            updated=updated, done=done, total=st.get("total"),
        )
    return st


def _run_fin_monthly_store(job_id: str | None = None) -> dict:
    """Monthly: light refresh of the rest of the store (oldest first, exclude
    followed names already covered nightly). Insert-only new periods."""
    years = _FIN_OVERNIGHT_YEARS
    followed = set(_fin_followed_tickers())
    tickers = _fin_store_oldest_tickers(limit=200, exclude=followed)
    jid = job_id or ("FINMONTH_" + datetime.utcnow().strftime("%Y%m"))
    _fin_job_set(jid, stage="queued", status="running",
                 label=f"Monthly store refresh ({len(tickers)} oldest non-followed)…",
                 started_at=time.time(), total=len(tickers), done=0, stored=0,
                 universe="store_monthly")
    if not tickers:
        _fin_job_set(jid, stage="done", status="done",
                     label="✓ Monthly: nothing to refresh",
                     result={"periods_stored": 0, "names": 0})
        return _fin_sync_jobs[jid]
    _run_financials_sync(jid, tickers, years, skip_if_stored=False, excel=False)
    try:
        ok, info = _dropbox_backup_financials()
        note = f" · ☁️ {info}" if ok else f" · backup skipped ({str(info)[:60]})"
        job = _fin_sync_jobs.get(jid) or {}
        result = job.get("result") or {}
        updated = result.get("updated") or []
        _fin_job_set(jid, label=(job.get("label") or "Monthly done") + note)
        _kv_put("fin_monthly.last", {
            "ts": datetime.utcnow().isoformat() + "Z",
            "count": len(tickers),
            "job_id": jid,
            "periods_stored": result.get("periods_stored") or 0,
            "updated": updated[:80],
            "updated_count": len(updated),
            "updated_tickers": [u.get("ticker") for u in updated if u.get("ticker")][:80],
        })
    except Exception:
        pass
    return _fin_sync_jobs.get(jid) or {}


def _fin_pick_overnight_batch(budget: int) -> list[str]:
    """Pick up to `budget` tickers for tonight: never-synced first, then
    oldest updated_at. Pure free universe + DB — no LLM."""
    budget = max(1, min(int(budget or _FIN_OVERNIGHT_BUDGET), 800))
    try:
        universe = [r["ticker"] for r in _fin_universe_us_listed()]
    except Exception as e:
        print(f"[fin-overnight] universe failed, falling back to sp500+ndx: {e!s:.120}", flush=True)
        try:
            universe = [r["ticker"] for r in _fin_universe_rows("sp500_nasdaq100")]
        except Exception:
            universe = []
    if not universe:
        return []
    have: dict[str, object] = {}
    try:
        with _fund_conn() as conn, conn.cursor() as cur:
            cur.execute("""
                SELECT ticker, MAX(updated_at) AS u
                  FROM company_financials
                 GROUP BY ticker
            """)
            for tk, u in (cur.fetchall() or []):
                if tk:
                    have[str(tk).upper()] = u
    except Exception as e:
        print(f"[fin-overnight] coverage lookup failed: {e!s:.120}", flush=True)
    missing = [t for t in universe if t not in have]
    stale = sorted(
        (t for t in universe if t in have),
        key=lambda t: have.get(t) or datetime.min,
    )
    ordered = missing + stale
    return ordered[:budget]


def _dropbox_backup_financials() -> tuple:
    """Gzip JSONL dump of company_financials → Dropbox Financials folder.
    Slim columns only (no metrics_json). Returns (ok, path_or_error)."""
    try:
        dbx = analyst._dropbox_client()
    except Exception as e:
        return False, f"dropbox client error: {e!s:.100}"
    if not dbx:
        return False, "Dropbox not configured"
    if not (_PSYCOPG2_OK and os.environ.get("DATABASE_URL")):
        return False, "no database"
    try:
        import gzip, io as _io, dropbox as _dx
        cols = ["ticker", "cik", "entity_name", "period_type", "fy", "fp",
                "period_end", "period_start", "filed", "accession", "derived"] + list(_FIN_COLMAP.values())
        buf = _io.BytesIO()
        n = 0
        with _fund_conn() as conn, conn.cursor(cursor_factory=_RealDictCursor) as cur:
            # Stream in chunks so we never hold the full table in RAM
            cur.execute(
                f"SELECT {', '.join(cols)} FROM company_financials ORDER BY ticker, period_end")
            with gzip.GzipFile(fileobj=buf, mode="wb", compresslevel=6) as gz:
                meta = {"exported_at": datetime.utcnow().isoformat() + "Z",
                        "columns": cols, "note": "DGA company_financials slim backup"}
                gz.write((json.dumps({"_meta": meta}) + "\n").encode("utf-8"))
                while True:
                    batch = cur.fetchmany(500)
                    if not batch:
                        break
                    for r in batch:
                        rec = {}
                        for k in cols:
                            v = r.get(k)
                            if hasattr(v, "isoformat"):
                                v = v.isoformat()
                            elif isinstance(v, (int, float)) or v is None or isinstance(v, bool):
                                pass
                            else:
                                try:
                                    v = float(v)
                                except Exception:
                                    v = str(v) if v is not None else None
                            rec[k] = v
                        gz.write((json.dumps(rec, default=str) + "\n").encode("utf-8"))
                        n += 1
        data = buf.getvalue()
        folder = analyst._dropbox_folder() or ""
        path = folder + _DBX_FIN_BACKUP
        # Ensure parent folder exists (idempotent)
        try:
            parent = path.rsplit("/", 1)[0]
            if parent:
                try:
                    dbx.files_create_folder_v2(parent)
                except Exception:
                    pass
        except Exception:
            pass
        dbx.files_upload(data, path, mode=_dx.files.WriteMode.overwrite)
        return True, f"{path} ({len(data) // 1024} KB, {n} rows)"
    except Exception as e:
        return False, f"upload failed: {e!s:.160}"


def _run_fin_overnight(job_id: str | None = None) -> dict:
    """One overnight batch: pull SEC for budget tickers, then Dropbox backup.
    Sequential, slim, free — designed for Railway without memory upsizing.

    If true gaps remain → missing-only fill (skip stored).
    If coverage is full → light refresh of oldest names so NEW quarter/FY
    period_end rows can insert (existing periods still not overwritten)."""
    budget = _FIN_OVERNIGHT_BUDGET
    years = _FIN_OVERNIGHT_YEARS
    tickers = _fin_pick_overnight_batch(budget)
    # Are we still filling gaps, or maintenance-refreshing known names?
    try:
        still_missing, _, _ = _fin_missing_tickers()
        refresh_mode = len(still_missing) == 0
    except Exception:
        refresh_mode = False
    jid = job_id or ("FINOVER_" + datetime.utcnow().strftime("%Y%m%d") + "_" + str(int(time.time()) % 100000))
    _fin_sync_jobs[jid] = {
        "stage": "queued", "status": "running",
        "label": (f"Overnight refresh ({len(tickers)} oldest)…" if refresh_mode
                  else f"Overnight fill ({len(tickers)} missing)…"),
        "started_at": time.time(), "updated_at": time.time(),
        "total": len(tickers), "done": 0, "stored": 0, "universe": "us_listed_overnight",
    }
    if not tickers:
        _fin_sync_jobs[jid].update(stage="done", status="done",
                                   label="✓ Overnight: nothing to pull (universe empty or all fresh)",
                                   result={"periods_stored": 0, "names": 0, "backup": None})
        return _fin_sync_jobs[jid]
    # Seed names into security_meta when we have them (nasdaq/nyse lists)
    try:
        meta = {r["ticker"]: r for r in _fin_universe_us_listed()}
        _fin_persist_universe_meta([meta[t] for t in tickers if t in meta])
    except Exception:
        pass
    # refresh_mode must re-hit SEC so new period_end rows can insert
    _run_financials_sync(jid, tickers, years, skip_if_stored=not refresh_mode)
    # Dropbox backup after the batch (best-effort)
    backup_note = ""
    try:
        _fin_sync_jobs[jid] = {**(_fin_sync_jobs.get(jid) or {}),
                               "stage": "backup", "label": "☁️ Backing up financials to Dropbox…",
                               "updated_at": time.time()}
        ok, info = _dropbox_backup_financials()
        backup_note = f" · ☁️ {info}" if ok else f" · backup skipped ({str(info)[:80]})"
        print(f"[fin-overnight] dropbox backup: ok={ok} {info}", flush=True)
    except Exception as e:
        backup_note = f" · backup error ({e!s:.60})"
    job = _fin_sync_jobs.get(jid) or {}
    label = (job.get("label") or "Overnight done") + backup_note
    result = dict(job.get("result") or {})
    result["backup"] = backup_note
    result["tickers_attempted"] = len(tickers)
    _fin_sync_jobs[jid] = {**job, "label": label, "result": result,
                           "stage": "done", "status": job.get("status") or "done",
                           "updated_at": time.time()}
    return _fin_sync_jobs[jid]


@_ddl_once
def _ensure_financials_table() -> None:
    """Create the company_financials store. Idempotent. PK is (ticker,
    period_type, period_end) — robust to non-calendar filers whose fiscal-year
    end coincides with a calendar-quarter end (the annual and the Q row share an
    end date but differ in period_type)."""
    if not (_PSYCOPG2_OK and os.environ.get("DATABASE_URL")):
        return
    num_cols = ",\n                    ".join(f"{c} NUMERIC" for c in _FIN_COLMAP.values())
    try:
        with _fund_conn() as conn, conn.cursor() as cur:
            cur.execute(f"""
                CREATE TABLE IF NOT EXISTS company_financials (
                    ticker        TEXT NOT NULL,
                    cik           TEXT,
                    entity_name   TEXT,
                    period_type   TEXT NOT NULL,
                    fy            INTEGER NOT NULL,
                    fp            TEXT NOT NULL,
                    period_end    DATE NOT NULL,
                    period_start  DATE,
                    filed         DATE,
                    accession     TEXT,
                    derived       BOOLEAN DEFAULT FALSE,
                    {num_cols},
                    metrics_json  JSONB,
                    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
                    PRIMARY KEY (ticker, period_type, period_end)
                )
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS company_fin_ticker_idx ON company_financials(ticker, period_end DESC)")
            cur.execute("CREATE INDEX IF NOT EXISTS company_fin_period_idx ON company_financials(period_type, period_end DESC)")
            for col in ("lease_liability", "lease_liability_current",
                        "lease_liability_noncurrent"):
                cur.execute(
                    f"ALTER TABLE company_financials ADD COLUMN IF NOT EXISTS {col} NUMERIC")
            for col, typ in (
                ("currency", "TEXT DEFAULT 'USD'"),
                ("reported_currency", "TEXT"),
                ("fx_rate", "NUMERIC"),
                ("fx_basis", "TEXT"),
                ("accounting_standard", "TEXT"),
                ("source", "TEXT DEFAULT 'sec_edgar_xbrl'"),
                ("source_asof", "DATE"),
                ("adr_ratio", "NUMERIC"),
                ("converted", "BOOLEAN"),
            ):
                cur.execute(
                    f"ALTER TABLE company_financials ADD COLUMN IF NOT EXISTS {col} {typ}")
            cur.execute("UPDATE company_financials SET currency='USD' WHERE currency IS NULL")
            cur.execute("""
                UPDATE company_financials SET source='sec_edgar_xbrl' WHERE source IS NULL
            """)
            conn.commit()
    except Exception as e:
        print(f"❌ _ensure_financials_table failed: {e!s:.300}", flush=True)


def _store_financials_rows(ticker: str, cik, entity_name, rows: list,
                           overwrite: bool = False) -> int:
    """Insert financials rows for one ticker. Returns count of NEW rows written.

    Default is insert-only (ON CONFLICT DO NOTHING) so a resume/retry never
    clobbers periods we already stored. Pass overwrite=True only for an
    explicit re-sync of a single name."""
    if not rows:
        return 0
    meta_cols = ["ticker", "cik", "entity_name", "period_type", "fy", "fp",
                 "period_end", "period_start", "filed", "accession", "derived"]
    prov_cols = ["currency", "reported_currency", "fx_rate", "fx_basis",
                 "accounting_standard", "source", "source_asof", "adr_ratio", "converted"]
    num_cols = list(_FIN_COLMAP.values())
    all_cols = meta_cols + num_cols + ["metrics_json"] + prov_cols
    ph = ",".join(["%s"] * len(all_cols))
    rank_sql = """
        CASE COALESCE({alias}, 'sec_edgar_xbrl')
          WHEN 'sec_edgar_20f' THEN 50
          WHEN 'sec_edgar_40f' THEN 50
          WHEN 'sec_edgar_xbrl' THEN 40
          WHEN 'esef' THEN 30
          WHEN 'regulator' THEN 30
          WHEN 'yahoo' THEN 20
          WHEN 'llm_pdf' THEN 10
          ELSE 0
        END
    """
    upd = [c for c in all_cols if c not in ("ticker", "period_type", "period_end")]
    set_clause = ",".join(f"{c}=EXCLUDED.{c}" for c in upd) + ", updated_at=now()"
    if overwrite:
        conflict = f"ON CONFLICT (ticker, period_type, period_end) DO UPDATE SET {set_clause}"
    else:
        # A higher-trust source may replace a lower one. Equals stay put.
        conflict = (
            f"ON CONFLICT (ticker, period_type, period_end) DO UPDATE SET {set_clause} "
            f"WHERE {rank_sql.format(alias='company_financials.source')} "
            f"< {rank_sql.format(alias='EXCLUDED.source')}"
        )
    sql = (f"INSERT INTO company_financials ({','.join(all_cols)}) VALUES ({ph}) "
           f"{conflict}")
    def _num(v):
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None
    n = 0
    with _fund_conn() as conn, conn.cursor() as cur:
        for r in rows:
            end = r.get("end")
            if not end or r.get("fy") is None:
                continue
            vals = [ticker.upper(), (cik or None), (entity_name or None),
                    r.get("period_type"), int(r.get("fy")), r.get("fp"), end,
                    (r.get("start") or None), (r.get("filed") or None),
                    (r.get("accession") or None), bool(r.get("derived"))]
            vals += [_num(r.get(metric)) for metric in _FIN_COLMAP]
            native = r.get("metrics_json")
            vals.append(json.dumps(native) if isinstance(native, (dict, list)) else None)
            vals += [
                r.get("currency") or "USD",
                r.get("reported_currency"),
                _num(r.get("fx_rate")),
                r.get("fx_basis"),
                r.get("accounting_standard"),
                r.get("source") or "sec_edgar_xbrl",
                (str(r.get("source_asof") or r.get("filed") or "")[:10] or None),
                _num(r.get("adr_ratio")),
                r.get("converted") if isinstance(r.get("converted"), bool) else None,
            ]
            cur.execute(sql, vals)
            n += max(0, cur.rowcount or 0)
            _upgrade_debt_columns(cur, ticker, r, _num)
        conn.commit()
    try:
        _fin_series._fin_rows_cache_drop(ticker)
    except Exception:
        pass
    return n


def _upgrade_debt_columns(cur, ticker: str, r: dict, num_fn) -> None:
    """Write notes vs lease split from a fresh extract.

    Always overwrite the six debt/lease columns when the extract has them so a
    prior combine (leases stuffed into long_term_debt) is corrected. 0 is a
    real value (undrawn revolver).
    """
    ltd = num_fn(r.get("LongTermDebt"))
    std = num_fn(r.get("ShortTermDebt"))
    td = num_fn(r.get("TotalDebt"))
    llc = num_fn(r.get("LeaseLiabilityCurrent"))
    lln = num_fn(r.get("LeaseLiabilityNoncurrent"))
    ll = num_fn(r.get("LeaseLiability"))
    end = r.get("end")
    ptype = r.get("period_type")
    if not end or not ptype:
        return
    if all(v is None for v in (ltd, std, td, llc, lln, ll)):
        return
    cur.execute(
        """
        UPDATE company_financials SET
          long_term_debt = COALESCE(%s, long_term_debt),
          short_term_debt = COALESCE(%s, short_term_debt),
          total_debt = COALESCE(%s, total_debt),
          lease_liability_current = COALESCE(%s, lease_liability_current),
          lease_liability_noncurrent = COALESCE(%s, lease_liability_noncurrent),
          lease_liability = COALESCE(%s, lease_liability),
          updated_at = now()
        WHERE ticker=%s AND period_type=%s AND period_end=%s
        """,
        (ltd, std, td, llc, lln, ll, ticker.upper(), ptype, end),
    )


def _backfill_store_debt_leases(tickers=None, sleep_s: float = 0.12):
    """Re-map notes vs ASC 842 leases for every stored ticker from companyfacts.

    One SEC GET per name; updates existing period_end rows only.
    """
    import sec_edgar_xbrl as _edgar
    _ensure_financials_table()
    try:
        ua = analyst.get_sec_user_agent()
    except Exception as e:
        return {"ok": False, "error": f"SEC_USER_AGENT: {e!s:.80}"}
    with _fund_conn() as conn, conn.cursor() as cur:
        if tickers:
            tks = [str(t).upper().strip() for t in tickers if t]
        else:
            cur.execute("SELECT DISTINCT ticker FROM company_financials ORDER BY 1")
            tks = [r[0] for r in (cur.fetchall() or []) if r and r[0]]
    n_ok = 0
    n_rows = 0
    errors: list[str] = []
    for tk in tks:
        try:
            cik = _edgar.resolve_cik(tk, user_agent=ua)
            facts = _edgar.fetch_company_facts(cik, user_agent=ua)
            with _fund_conn() as conn, conn.cursor() as cur:
                cur.execute(
                    "SELECT period_type, period_end FROM company_financials WHERE ticker=%s",
                    (tk,))
                periods = cur.fetchall() or []
                for ptype, pend in periods:
                    end = (pend.isoformat()[:10] if hasattr(pend, "isoformat")
                           else str(pend or "")[:10])
                    row = {"period_type": ptype, "end": end}
                    _edgar._fill_debt_metrics(
                        row, facts,
                        lambda f, e=end: _edgar._pick_instant_near(f, e))
                    _upgrade_debt_columns(
                        cur, tk, row,
                        lambda v: float(v) if isinstance(v, (int, float)) else None)
                    n_rows += 1
                conn.commit()
            n_ok += 1
        except Exception as e:
            errors.append(f"{tk}: {e!s:.100}")
        if sleep_s:
            time.sleep(max(0.0, float(sleep_s)))
    return {"ok": True, "tickers": n_ok, "periods": n_rows,
            "n_err": len(errors), "errors": errors[:25]}


def _fin_ticker_already_stored(ticker: str) -> bool:
    """True if we already have any company_financials rows for this ticker."""
    try:
        with _fund_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM company_financials WHERE ticker=%s LIMIT 1",
                (ticker.upper(),))
            return cur.fetchone() is not None
    except Exception:
        return False


def _ensure_fin_skip_table() -> None:
    """Tickers we tried and got no usable XBRL — so the supervisor does not
    retry them forever (would burn Railway CPU for no gain)."""
    if not (_PSYCOPG2_OK and os.environ.get("DATABASE_URL")):
        return
    try:
        with _fund_conn() as conn, conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS company_financials_skip (
                    ticker     TEXT PRIMARY KEY,
                    reason     TEXT,
                    attempts   INTEGER DEFAULT 1,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
            """)
            conn.commit()
    except Exception as e:
        print(f"[fin] skip table ensure failed: {e!s:.120}", flush=True)


def _fin_mark_no_data(ticker: str, reason: str = "no usable SEC XBRL") -> None:
    """Record that this ticker was attempted and produced nothing — stop retrying."""
    if not ticker:
        return
    try:
        _ensure_fin_skip_table()
        with _fund_conn() as conn, conn.cursor() as cur:
            cur.execute("""
                INSERT INTO company_financials_skip (ticker, reason, attempts, updated_at)
                VALUES (%s, %s, 1, now())
                ON CONFLICT (ticker) DO UPDATE SET
                  reason=EXCLUDED.reason,
                  attempts=company_financials_skip.attempts + 1,
                  updated_at=now()
            """, (ticker.upper(), (reason or "")[:200]))
            conn.commit()
    except Exception as e:
        print(f"[fin] mark no-data {ticker}: {e!s:.100}", flush=True)


def _fin_skip_set() -> set[str]:
    try:
        _ensure_fin_skip_table()
        with _fund_conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT ticker FROM company_financials_skip")
            return {str(r[0]).upper() for r in (cur.fetchall() or []) if r and r[0]}
    except Exception:
        return set()


def _fin_is_rate_limit_error(msg: str) -> bool:
    m = (msg or "").lower()
    return any(x in m for x in ("429", "rate limit", "rate-limit", "too many requests",
                                "throttle", "slow down"))


def _fin_provenance(row: dict | None) -> dict:
    """Currency, source, and ADS ratio for the Financials badge."""
    row = row or {}
    ratio = row.get("adr_ratio")
    try:
        ratio_n = float(ratio) if ratio is not None else None
    except (TypeError, ValueError):
        ratio_n = None
    fx = row.get("fx_rate")
    try:
        fx_n = float(fx) if fx is not None else None
    except (TypeError, ValueError):
        fx_n = None
    reported = row.get("reported_currency") or row.get("currency") or "USD"
    present = row.get("currency") or "USD"
    standard = row.get("accounting_standard") or ""
    source = row.get("source") or "sec_edgar_xbrl"
    basis = row.get("fx_basis") or ""
    bits = []
    if standard:
        bits.append(standard)
    if reported and present and str(reported).upper() != str(present).upper():
        rate = f"{fx_n:.4g}" if fx_n else "n/a"
        bits.append(f"{reported}→{present} @{basis or 'avg'} {rate}")
    elif present:
        bits.append(str(present))
    if source == "yahoo":
        bits.append("Yahoo")
    elif source in ("sec_edgar_20f", "sec_edgar_40f"):
        bits.append("SEC 20-F + Yahoo" if source.endswith("20f") else "SEC 40-F + Yahoo")
    elif source == "llm_pdf":
        bits.append("AI-extracted")
    else:
        bits.append("SEC 10-K/10-Q")
    label = " · ".join(b for b in bits if b)
    banners = []
    if row.get("converted") is False:
        banners.append("FX unavailable — figures left in the reporting currency")
    if source == "yahoo":
        banners.append("Yahoo feed, unaudited")
    if source == "llm_pdf":
        banners.append("AI-extracted")
    return {
        "label": label,
        "currency": present,
        "reported_currency": reported,
        "accounting_standard": standard or None,
        "source": source,
        "fx_rate": fx_n,
        "fx_basis": basis or None,
        "adr_ratio": ratio_n,
        "converted": row.get("converted"),
        "banners": banners,
    }


def _fin_period_public(row: dict | None) -> dict | None:
    """Newest-period card from a store row already in memory."""
    if not row:
        return None

    def _txt(v):
        if v is None:
            return None
        if hasattr(v, "isoformat"):
            return v.isoformat()[:10]
        return str(v)[:10]

    return {
        "period_type": row.get("period_type"),
        "fy": row.get("fy"),
        "fp": row.get("fp"),
        "period_end": _txt(row.get("period_end")),
        "filed": _txt(row.get("filed")),
    }


def _fin_latest_store_period(ticker: str) -> dict | None:
    """Newest quarter (else annual) already in company_financials for ticker."""
    try:
        with _fund_conn() as conn, conn.cursor(cursor_factory=_RealDictCursor) as cur:
            cur.execute("""
                SELECT period_type, fy, fp, period_end::text AS period_end, filed::text AS filed
                  FROM company_financials
                 WHERE ticker=%s AND period_type='quarter'
                 ORDER BY period_end DESC NULLS LAST
                 LIMIT 1
            """, (ticker.upper(),))
            row = cur.fetchone()
            if row:
                return dict(row)
            cur.execute("""
                SELECT period_type, fy, fp, period_end::text AS period_end, filed::text AS filed
                  FROM company_financials
                 WHERE ticker=%s AND period_type='annual'
                 ORDER BY period_end DESC NULLS LAST
                 LIMIT 1
            """, (ticker.upper(),))
            row = cur.fetchone()
            return dict(row) if row else None
    except Exception:
        return None


def _fin_recent_earnings_8k(
    ticker: str, after_period_end: str | None = None, *, allow_network: bool = True,
) -> dict | None:
    """Recent Item 2.02 8-K (earnings) after our latest 10-Q period_end.

    Returns filing meta so the UI can show 'earnings out, 10-Q not yet in XBRL store'.
    Does not invent financial numbers. Ticker GETs pass allow_network=False and
    serve the cache only — submissions.json is not on the paint path.
    """
    tk = (ticker or "").upper().strip()
    now = time.time()
    hit = _FIN_8K_CACHE.get(tk)
    if hit:
        ts, val = hit
        ttl = _FIN_8K_TTL_S if val else _FIN_8K_NEG_TTL_S
        if now - ts < ttl:
            return val
    if not allow_network:
        return None
    try:
        import sec_edgar_xbrl as _edgar
        import requests as _req
        ua = analyst.get_sec_user_agent()
        cik = _edgar.resolve_cik(ticker, user_agent=ua)
        if not cik:
            _FIN_8K_CACHE[tk] = (now, None)
            return None
        cik10 = str(cik).zfill(10)
        url = f"https://data.sec.gov/submissions/CIK{cik10}.json"
        r = _req.get(url, headers={"User-Agent": ua, "Accept-Encoding": "gzip, deflate"},
                     timeout=2.5)
        if r.status_code != 200:
            _FIN_8K_CACHE[tk] = (now, None)
            return None
        recent = (r.json().get("filings") or {}).get("recent") or {}
        forms = recent.get("form") or []
        dates = recent.get("filingDate") or []
        items = recent.get("items") or []
        accs = recent.get("accessionNumber") or []
        after = (after_period_end or "")[:10]
        for i, form in enumerate(forms):
            if form not in ("8-K", "8-K/A"):
                continue
            it = str(items[i] if i < len(items) else "") or ""
            if "2.02" not in it:
                continue
            filed = str(dates[i] if i < len(dates) else "")[:10]
            if not filed:
                continue
            if after and filed <= after:
                continue
            found = {
                "filed": filed,
                "accession": accs[i] if i < len(accs) else None,
                "items": it,
                "note": "Earnings 8-K (Item 2.02) on file; full 10-Q/XBRL may not be filed yet",
            }
            _FIN_8K_CACHE[tk] = (now, found)
            return found
        _FIN_8K_CACHE[tk] = (now, None)
        return None
    except Exception as e:
        print(f"[fin] 8-K probe {ticker}: {e!s:.100}", flush=True)
        _FIN_8K_CACHE[tk] = (now, None)
        return None


def _fin_excel_latest_upsert(ticker: str, budget_s: float = 45.0) -> dict:
    """Pull latest 10-K/10-Q Excel via edgartools and upsert into company_financials.

    Nightly companyfacts-only misses just-filed 10-Qs that companyfacts lags on.
    """
    import concurrent.futures as _cf
    out: dict = {"excel_ok": False, "upserted": 0, "quarter_end": None, "errors": []}
    os.environ.setdefault("EDGAR_RATE_LIMIT_PER_SEC", "2")
    try:
        import pull_sec_financials as _pull
        import excel_financials as _xlsx
    except Exception as e:
        out["errors"].append(f"excel imports: {e!s:.80}")
        return out

    def _dl():
        return _pull.download_financials(ticker)

    lock = None
    try:
        lock = analyst._sec_download_lock()
    except Exception:
        pass
    try:
        if lock is not None:
            with lock:
                pool = _cf.ThreadPoolExecutor(max_workers=1)
                try:
                    fut = pool.submit(_dl)
                    paths = fut.result(timeout=budget_s)
                finally:
                    try:
                        pool.shutdown(wait=False, cancel_futures=True)
                    except TypeError:
                        pool.shutdown(wait=False)
        else:
            pool = _cf.ThreadPoolExecutor(max_workers=1)
            try:
                fut = pool.submit(_dl)
                paths = fut.result(timeout=budget_s)
            finally:
                try:
                    pool.shutdown(wait=False, cancel_futures=True)
                except TypeError:
                    pool.shutdown(wait=False)
    except Exception as e:
        msg = str(e)
        out["errors"].append(f"excel download: {msg[:120]}")
        out["rate_limited"] = _fin_is_rate_limit_error(msg)
        return out

    if not paths:
        out["errors"].append("excel download returned nothing (rate limit or no filings)")
        return out
    try:
        data = _xlsx.extract_financials(ticker)
    except Exception as e:
        out["errors"].append(f"excel extract: {e!s:.120}")
        return out
    if not data:
        out["errors"].append("excel extract empty")
        return out
    qcur = (data.get("quarterly") or {}).get("current") or {}
    out["quarter_end"] = str(qcur.get("end") or "")[:10] or None
    out["fp"] = qcur.get("fp")
    try:
        n = _xlsx.upsert_extract_to_company_financials(data)
        out["upserted"] = int(n or 0)
        out["excel_ok"] = True
    except Exception as e:
        out["errors"].append(f"excel upsert: {e!s:.120}")
    return out


def _sync_foreign_ticker(ticker: str, profile: dict) -> dict:
    """20-F / 40-F annual plus Yahoo interim. Does not write non-USD as dollars."""
    import foreign_financials as _ff
    res = _ff.get_foreign_financials(ticker, profile)
    rows = res.get("rows") or []
    errors = list(res.get("errors") or [])
    if not rows:
        _fin_mark_no_data(ticker, (errors or ["no foreign rows"])[0][:180])
        return {"stored": 0, "periods": 0, "errors": errors, "foreign": True,
                "entity": res.get("entity_name")}
    try:
        stored = int(_store_financials_rows(
            ticker, res.get("cik"), res.get("entity_name"), rows, overwrite=False) or 0)
    except Exception as exc:
        errors.append(f"{ticker} store failed: {exc!s:.120}")
        stored = 0
    return {
        "stored": stored, "facts_stored": stored, "periods": len(rows),
        "entity": res.get("entity_name"), "errors": errors, "foreign": True,
        "rate_limited": False,
    }


def _sync_one_ticker_financials(ticker: str, years_back: int = 10,
                                max_rate_retries: int = 3,
                                skip_if_stored: bool = True,
                                excel: bool = True) -> dict:
    """Pull SEC data for one ticker and persist to company_financials.

    Two sources (both free SEC):
      1) companyfacts multi-year history (insert-only new period_end rows)
      2) live edgartools 10-K/10-Q Excel for the *latest* filing (upsert) on
         refresh paths — surfaces just-filed 10-Qs companyfacts still lags on.

    skip_if_stored=True: bulk backfill resume (skip names already in store).
    skip_if_stored=False: nightly/monthly — re-hit SEC for new periods.
    """
    if skip_if_stored and _fin_ticker_already_stored(ticker):
        return {"stored": 0, "periods": 0, "skipped": True, "errors": []}
    try:
        import issuer_profile as _ip
        import foreign_financials as _ff
        _prof = _ip.get_issuer_profile(ticker)
        if _ff.route_for(_prof) == "foreign":
            return _sync_foreign_ticker(ticker, _prof)
    except Exception as _route_err:
        print(f"[fin sync] {ticker} classifier skipped ({_route_err!s:.120})", flush=True)
    import sec_edgar_xbrl as _edgar
    try:
        ua = analyst.get_sec_user_agent()
    except Exception as e:
        return {"stored": 0, "periods": 0, "errors": [f"SEC_USER_AGENT not set: {e!s:.80}"]}
    waits = (30, 60, 120)
    last_err = None
    facts_stored = 0
    excel_upserted = 0
    entity = None
    all_errors: list[str] = []
    rate_limited = False
    periods_seen = 0
    latest_before = _fin_latest_store_period(ticker)
    before_end = ((latest_before or {}).get("period_end") or "")[:10]

    for attempt in range(max(1, max_rate_retries)):
        try:
            res = _edgar.extract_financials_history(
                ticker, years_back=years_back, user_agent=ua)
            if res.get("foreign_non_usd"):
                # 20-F/40-F or non-USD / ifrs-full facts. Do not write them as USD.
                _fin_mark_no_data(ticker, "foreign_non_usd")
                return {
                    "stored": 0, "periods": 0, "facts_stored": 0,
                    "entity": res.get("entity_name"),
                    "errors": ["foreign_non_usd"],
                    "foreign_non_usd": True,
                    "rate_limited": False,
                }
            rows = res.get("rows") or []
            periods_seen = len(rows)
            entity = res.get("entity_name")
            try:
                # Insert-only — rowcount = truly new period_end rows
                facts_stored = int(_store_financials_rows(
                    ticker, res.get("cik"), res.get("entity_name"), rows,
                    overwrite=False) or 0)
            except Exception as e:
                all_errors.append(f"{ticker} store failed: {e!s:.120}")
            break
        except Exception as e:
            last_err = e
            msg = str(e)
            if _fin_is_rate_limit_error(msg) and attempt < max_rate_retries - 1:
                wait = waits[min(attempt, len(waits) - 1)]
                print(f"[fin sync] rate limited on {ticker} (companyfacts) — waiting {wait}s "
                      f"(retry {attempt+1}/{max_rate_retries})", flush=True)
                time.sleep(wait)
                continue
            all_errors.append(f"{ticker}: {msg[:140]}")
            rate_limited = _fin_is_rate_limit_error(msg)
            break

    excel_q = None
    # Latest Excel pull on refresh paths only (manual pull). Nightly new-filing
    # scans skip Excel — companyfacts is enough and 50s/name would blow the
    # overnight window.
    if excel and not skip_if_stored:
        time.sleep(0.6)
        xl = _fin_excel_latest_upsert(ticker, budget_s=50.0)
        excel_upserted = int(xl.get("upserted") or 0)
        excel_q = (xl.get("quarter_end") or "")[:10] or None
        if xl.get("errors"):
            all_errors.extend(xl["errors"][:2])
        if xl.get("rate_limited"):
            rate_limited = True

    store_latest = _fin_latest_store_period(ticker)
    after_end = ((store_latest or {}).get("period_end") or "")[:10]
    # New filing = store latest period advanced, or companyfacts inserted rows
    new_filing = bool(
        facts_stored > 0
        or (after_end and before_end and after_end > before_end)
        or (after_end and not before_end)
        or (excel_q and before_end and excel_q > before_end)
        or (excel_q and not before_end)
    )
    pend = None
    if excel and not skip_if_stored:
        pend = _fin_recent_earnings_8k(ticker, after_end or before_end)
        if pend:
            print(f"[fin sync] {ticker}: earnings 8-K {pend.get('filed')} but "
                  f"store latest period={after_end or '—'} "
                  f"— 10-Q may still be pending on EDGAR", flush=True)

    total_stored = facts_stored + excel_upserted
    if last_err and not periods_seen and not total_stored and skip_if_stored:
        return {"stored": 0, "periods": 0,
                "errors": all_errors or [f"{ticker}: {str(last_err)[:140]}"],
                "rate_limited": rate_limited}
    return {
        "stored": total_stored,
        "facts_stored": facts_stored,
        "excel_upserted": excel_upserted,
        "periods": periods_seen,
        "entity": entity,
        "errors": all_errors,
        "rate_limited": rate_limited,
        "excel_quarter_end": excel_q,
        "latest_store": store_latest,
        "latest_before": latest_before,
        "new_filing": new_filing,
        "earnings_8k_pending_10q": pend,
    }


def _fin_job_set(job_id: str, **kw) -> None:
    """Update in-memory job + durable kv checkpoint so restarts can resume."""
    prev = _fin_sync_jobs.get(job_id) or {}
    rec = {**prev, **kw, "updated_at": time.time(), "job_id": job_id}
    _fin_sync_jobs[job_id] = rec
    # Checkpoint every update for full pulls (cheap kv write) so client timeouts
    # / deploys don't lose the "still running" signal.
    try:
        if str(job_id).startswith(("FINFULL", "FINCHUNK")) or rec.get("universe") in (
                "us_listed_full", "us_listed_overnight"):
            _kv_put("fin_full_pull.checkpoint", {
                "job_id": job_id,
                "status": rec.get("status"),
                "stage": rec.get("stage"),
                "label": (rec.get("label") or "")[:240],
                "done": rec.get("done"),
                "total": rec.get("total"),
                "stored": rec.get("stored"),
                "names_ok": rec.get("names_ok"),
                "ts": datetime.utcnow().isoformat() + "Z",
            })
            # Keep durable lease alive while running so supervisor doesn't
            # double-launch — and so a dead process's lease expires in ~3 min.
            if (rec.get("status") or "").lower() in (
                    "running", "syncing", "preparing", "queued", "backup"):
                _fin_lease_heartbeat(job_id)
            elif (rec.get("status") or "").lower() in ("done", "error"):
                _fin_lease_clear(job_id)
    except Exception:
        pass


def _run_financials_sync(job_id: str, tickers: list, years_back: int,
                         skip_if_stored: bool = True,
                         excel: bool = True) -> None:
    """Background worker: build/refresh the structured financials store.
    Polite to SEC; pauses longer after rate-limit hits then continues.
    Never depends on the browser staying open — progress is server-side.

    skip_if_stored=True  → initial fill / resume (don't re-touch completed names)
    skip_if_stored=False → maintenance refresh (re-hit SEC; insert-only still
                           means existing periods are not overwritten, but NEW
                           quarter/FY period_end rows can land)
    """
    def _set(**kw):
        _fin_job_set(job_id, **kw)
    # Preserve total if caller already set it; do NOT flash a dead "Queued…" label
    # for minutes while the first SEC XBRL extract runs (can take 15–60s).
    existing = _fin_sync_jobs.get(job_id) or {}
    _set(stage="syncing", status="running",
         label=existing.get("label") or f"Starting ({len(tickers)} names)…",
         started_at=existing.get("started_at") or time.time(),
         total=existing.get("total") or len(tickers),
         done=existing.get("done") or 0,
         stored=existing.get("stored") or 0)
    try:
        _ensure_financials_table()
        total_stored = int(existing.get("stored") or 0)
        names_ok = int(existing.get("names_ok") or 0)
        names_fail = int(existing.get("names_fail") or 0)
        names_skip = int(existing.get("names_skip") or 0)
        all_errors = []
        # Tickers that got new period rows and/or a fresh Excel filing this run
        updated: list[dict] = list(existing.get("updated") or [])
        consecutive_rl = 0
        # Support resume: skip tickers already done this run if checkpoint has cursor
        start_i = int(existing.get("done") or 0)
        if start_i < 0 or start_i > len(tickers):
            start_i = 0
        for i in range(start_i, len(tickers)):
            tk = tickers[i]
            # Update BEFORE the SEC call so UI never sits on 0/N with "Queued"
            _set(stage="syncing", status="running",
                 label=f"📊 Pulling {tk} ({i+1}/{len(tickers)}) · "
                       f"+{names_ok} new names this chunk…",
                 done=i, current=tk, names_ok=names_ok,
                 names_fail=names_fail, names_skip=names_skip,
                 updated=updated)
            advance_cursor = True  # set False only if we want to hard-retry same tk
            try:
                r = _sync_one_ticker_financials(tk, years_back=years_back,
                                                skip_if_stored=skip_if_stored,
                                                excel=excel)
                if r.get("skipped"):
                    names_skip += 1
                    consecutive_rl = 0
                    _set(stored=total_stored, done=i + 1, names_ok=names_ok,
                         names_skip=names_skip, names_fail=names_fail,
                         updated=updated,
                         label=f"↷ Skip {tk} (already stored) ({i+1}/{len(tickers)}) "
                               f"· +{names_ok} new")
                    _fin_advance_cursor(tk)
                    continue
                if r.get("foreign_non_usd"):
                    names_fail += 1
                    consecutive_rl = 0
                    _set(stored=total_stored, done=i + 1, names_ok=names_ok,
                         names_skip=names_skip, names_fail=names_fail,
                         updated=updated,
                         label=f"↷ {tk} foreign filer, not stored as USD "
                               f"({i+1}/{len(tickers)})")
                    _fin_advance_cursor(tk)
                    continue
                periods = int(r.get("stored") or 0)
                total_stored += periods
                excel_q = (r.get("excel_quarter_end") or "")[:10] or None
                store_latest = r.get("latest_store") or {}
                store_end = (store_latest.get("period_end") or "")[:10] or None
                # Record only when a *new* filing period landed (not every Excel re-upsert)
                if r.get("new_filing"):
                    names_ok += 1
                    consecutive_rl = 0
                    updated.append({
                        "ticker": tk,
                        "new_rows": int(r.get("facts_stored") or 0),
                        "latest_period_end": store_end or excel_q,
                        "fp": store_latest.get("fp") or r.get("fp"),
                        "excel_quarter_end": excel_q,
                        "prior_period_end": ((r.get("latest_before") or {}).get("period_end") or "")[:10] or None,
                        "pending_8k": bool(r.get("earnings_8k_pending_10q")),
                    })
                elif r.get("periods") and not r.get("errors"):
                    # SEC returned data but all periods already present
                    names_ok += 1
                    consecutive_rl = 0
                elif r.get("rate_limited"):
                    names_fail += 1
                    # Still advance cursor so a deploy doesn't replay the same
                    # rate-limited head forever; supervisor will come back around.
                elif r.get("timed_out"):
                    names_fail += 1
                elif r.get("errors"):
                    names_fail += 1
                    err0 = " ".join(r.get("errors") or [])
                    if any(x in err0.lower() for x in (
                            "no xbrl", "no periods", "not found", "no companyfacts",
                            "unknown cik", "no data", "0 periods")):
                        _fin_mark_no_data(tk, err0[:180])
                    elif not r.get("periods"):
                        _fin_mark_no_data(tk, err0[:180] or "empty SEC result")
                else:
                    names_fail += 1
                    _fin_mark_no_data(tk, "no usable periods in SEC extract")
                for e in (r.get("errors") or [])[:1]:
                    all_errors.append(f"{tk}: {e}")
                if r.get("timed_out"):
                    consecutive_rl = 0
                    time.sleep(0.2)
                elif r.get("rate_limited"):
                    consecutive_rl += 1
                    cool = min(120, 20 * consecutive_rl)
                    _set(label=f"⏳ Rate limited after {tk} — waiting {cool}s "
                               f"({i+1}/{len(tickers)}) · +{names_ok} new…",
                         updated=updated)
                    print(f"[fin sync] cool-down {cool}s after rate limit "
                          f"(streak={consecutive_rl})", flush=True)
                    time.sleep(cool)
                else:
                    time.sleep(0.35)
            except Exception as e:
                names_fail += 1
                all_errors.append(f"{tk}: {e!s:.100}")
                print(f"⚠️ [fin sync {tk}] {e!s:.150}", flush=True)
                time.sleep(0.5)
            if advance_cursor:
                _fin_advance_cursor(tk)
            _set(stored=total_stored, done=i + 1, names_ok=names_ok,
                 names_fail=names_fail, names_skip=names_skip, updated=updated,
                 label=f"📊 {tk} done ({i+1}/{len(tickers)}) · "
                       f"+{names_ok} new · {names_fail} no-data/err"
                       + (f" · {len(updated)} updated" if updated else ""))
        if names_ok > 0 or total_stored > 0:
            label = (f"✓ +{names_ok} names / {total_stored} new periods "
                     f"({names_fail} no-data, {names_skip} skipped"
                     f"{f', {len(updated)} with new filings' if updated else ''})")
        else:
            label = (f"⚠ 0 new names this chunk — "
                     f"{(all_errors[0] if all_errors else 'SEC returned no usable data')[:150]}")
        _set(stage="done", status="done", done=len(tickers), label=label,
             names_ok=names_ok, names_fail=names_fail, names_skip=names_skip,
             updated=updated,
             result={"periods_stored": total_stored, "names": names_ok,
                     "names_fail": names_fail, "names_skip": names_skip,
                     "updated": updated[:80],
                     "updated_tickers": [u.get("ticker") for u in updated][:80],
                     "errors": all_errors[:20]})
    except Exception as e:
        print(f"❌ [fin sync {job_id}] {e!s:.300}", flush=True)
        _set(stage="error", status="error", label=f"❌ {e!s:.200}", error=str(e))


def _fin_missing_tickers() -> tuple[list[str], int, int]:
    """Return (missing_tickers, have_count, universe_count).

    Missing = on free US list AND not in company_financials AND not on the
    no-data skip list. Already-stored names are never re-queued. Tickers we
    already tried with zero usable XBRL are skipped so the supervisor can
    actually finish and stop burning Railway CPU."""
    universe = [r["ticker"] for r in _fin_universe_us_listed()]
    have: set[str] = set()
    with _fund_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT DISTINCT ticker FROM company_financials")
        have = {str(r[0]).upper() for r in (cur.fetchall() or []) if r and r[0]}
    skip = _fin_skip_set()
    missing = [t for t in universe if t not in have and t not in skip]
    return missing, len(have), len(universe)


def _fin_get_cursor() -> str | None:
    """Durable resume cursor: last ticker we finished processing (any outcome
    except mid-rate-limit). Survives Railway deploys so we don't re-start the
    same head-of-queue chunk after every push."""
    try:
        rec = _kv_get("fin_full_pull.cursor") or {}
        t = (rec.get("after_ticker") or "").strip().upper()
        return t or None
    except Exception:
        return None


def _fin_advance_cursor(ticker: str) -> None:
    if not ticker:
        return
    try:
        _kv_put("fin_full_pull.cursor", {
            "after_ticker": ticker.upper(),
            "ts": datetime.utcnow().isoformat() + "Z",
        })
    except Exception:
        pass


def _fin_chunk_from_missing(missing: list[str], max_names: int) -> list[str]:
    """Take the next `max_names` from missing, starting AFTER the durable cursor.
    Wraps to the start of the list when the cursor is past the end — so deploys
    continue forward instead of replaying the same first 150 forever."""
    if not missing or max_names <= 0:
        return []
    n = len(missing)
    cap = min(int(max_names), n)
    cursor = _fin_get_cursor()
    start = 0
    if cursor:
        # Prefer exact position; else first ticker strictly after cursor in list order
        try:
            start = missing.index(cursor) + 1
        except ValueError:
            start = 0
            for i, t in enumerate(missing):
                if t > cursor:
                    start = i
                    break
            else:
                start = 0  # wrap
    if start >= n:
        start = 0
    chunk = missing[start: start + cap]
    if len(chunk) < cap and start > 0:
        chunk = chunk + missing[: cap - len(chunk)]
    return chunk


def _fin_pull_seems_stalled(max_idle_min: float = 5.0) -> bool:
    """True if a full-pull checkpoint looks abandoned (no update for max_idle_min)
    while coverage is still incomplete. Used to auto-resume after Railway
    restarts or hung workers."""
    try:
        missing, have_n, uni_n = _fin_missing_tickers()
        if not missing:
            return False
        # Live in-memory job with a fresh heartbeat → not stalled
        now = time.time()
        for jid, j in list(_fin_sync_jobs.items()):
            if not str(jid).startswith(("FINFULL", "FINCHUNK")):
                continue
            if (j.get("status") == "running"
                    and now - float(j.get("updated_at") or 0) < max_idle_min * 60):
                return False
        cp = _kv_get("fin_full_pull.checkpoint") or {}
        ts = cp.get("ts")
        if not ts:
            return have_n > 0   # progress made, gaps remain, no live checkpoint
        from datetime import datetime as _dt
        age_min = (_dt.utcnow() - _dt.fromisoformat(
            str(ts).replace("Z", "")).replace(tzinfo=None)).total_seconds() / 60.0
        status = (cp.get("status") or "").lower()
        if status == "done" and missing:
            return True
        if age_min >= max_idle_min:
            return True
        return False
    except Exception as e:
        print(f"[fin] stall check failed: {e!s:.120}", flush=True)
        return False


def _run_fin_full_pull(job_id: str | None = None, years_back: int | None = None,
                       max_names: int | None = None) -> dict:
    """Pull never-synced US-listed names (missing-only), then optional backup.

    max_names: if set, only process that many missing tickers this run (chunk).
    Supervisor chains chunks until the store is full. Already-stored names are
    never re-fetched or overwritten (insert-only + skip_if_stored)."""
    global _FIN_WORKER_ACTIVE
    years = years_back if years_back is not None else _FIN_OVERNIGHT_YEARS
    chunk_cap = max_names  # None = all missing
    jid = job_id or ("FINFULL_" + datetime.utcnow().strftime("%Y%m%d_%H%M%S"))
    _fin_job_set(jid, stage="preparing", status="running",
                 label="📋 Building missing-only list (will not touch stored names)…",
                 started_at=time.time(), total=0, done=0, stored=0,
                 universe="us_listed_full")
    tickers: list[str] = []
    have_n = uni_n = total_missing = 0
    try:
        _fin_job_set(jid, label="📋 Resolving missing list (cursor-aware)…")
        missing_all, have_n, uni_n = _fin_missing_tickers()
        total_missing = len(missing_all)
        if chunk_cap is not None and chunk_cap > 0:
            # CRITICAL: do NOT always take missing[:150] — that restarts the
            # same head after every Railway deploy. Advance via durable cursor.
            tickers = _fin_chunk_from_missing(missing_all, int(chunk_cap))
        else:
            tickers = missing_all
        cur = _fin_get_cursor() or "—"
        _fin_job_set(
            jid,
            label=f"📋 Store {have_n:,} · chunk {len(tickers):,} of "
                  f"{total_missing:,} missing · after {cur}")
    except Exception as e:
        print(f"[fin-full] missing-list failed: {e!s:.160}", flush=True)
        tickers, have_n, uni_n = [], 0, 0
        try:
            missing_all, have_n, uni_n = _fin_missing_tickers()
            total_missing = len(missing_all)
            tickers = (_fin_chunk_from_missing(missing_all, int(chunk_cap))
                       if chunk_cap else missing_all)
        except Exception:
            pass

    _fin_job_set(jid, total=len(tickers), done=0,
                 label=f"🚀 Chunk — {len(tickers):,} missing "
                       f"(keeping {have_n:,} stored · cursor {_fin_get_cursor() or 'start'})…")
    if not tickers:
        _fin_job_set(jid, stage="done", status="done",
                     label=f"✓ Store complete ({have_n:,} names) — nothing missing",
                     result={"periods_stored": 0, "names": 0, "have": have_n})
        return _fin_sync_jobs[jid]

    print(f"[fin-full] RESUME chunk: have={have_n} missing_total={total_missing} "
          f"chunk={len(tickers)} first={tickers[0]} last={tickers[-1]} "
          f"cursor={_fin_get_cursor()} years={years} job={jid}", flush=True)
    try:
        _run_financials_sync(jid, tickers, years)
    except Exception as e:
        print(f"[fin-full] sync crashed: {e!s:.200}", flush=True)
        _fin_job_set(jid, stage="error", status="error",
                     label=f"❌ chunk error: {e!s:.160}", error=str(e)[:200])

    # Backup only when remaining missing is small — avoids Dropbox spam every chunk.
    backup_note = ""
    remaining: list[str] = []
    have_now = have_n
    try:
        remaining, have_now, _ = _fin_missing_tickers()
        do_backup = (chunk_cap is None) or (len(remaining) == 0) or (len(remaining) < 50)
        if do_backup:
            _fin_job_set(jid, stage="backup",
                         label="☁️ Backing up financials to Dropbox…")
            ok, info = _dropbox_backup_financials()
            backup_note = f" · ☁️ {info}" if ok else f" · backup skipped ({str(info)[:80]})"
        else:
            backup_note = f" · {len(remaining):,} still missing (next chunk will continue)"
    except Exception as e:
        backup_note = f" · post-chunk error ({e!s:.60})"

    job = _fin_sync_jobs.get(jid) or {}
    label = (job.get("label") or "Chunk done") + backup_note
    result = dict(job.get("result") or {})
    result["backup"] = backup_note
    result["tickers_attempted"] = len(tickers)
    result["have_after"] = have_now
    result["missing_after"] = len(remaining)
    _fin_job_set(jid, label=label, result=result, stage="done",
                 status="done" if job.get("status") != "error" else "error")
    try:
        _kv_put("fin_full_pull.last", {
            "ts": datetime.utcnow().isoformat() + "Z",
            "tickers": len(tickers),
            "label": label[:300],
            "job_id": jid,
            "have": result.get("have_after"),
            "missing": result.get("missing_after"),
        })
    except Exception:
        pass
    return _fin_sync_jobs[jid]


def _fin_lease_age_s() -> float | None:
    """Seconds since durable worker lease was last heartbeated. None if no lease."""
    try:
        lease = _kv_get("fin_full_pull.lease") or {}
        ts = lease.get("ts")
        if not ts:
            return None
        from datetime import datetime as _dt
        return (_dt.utcnow() - _dt.fromisoformat(
            str(ts).replace("Z", "")).replace(tzinfo=None)).total_seconds()
    except Exception:
        return None


def _fin_lease_is_live(max_age_s: float = 180.0) -> bool:
    """True if another worker heartbeated the lease within max_age_s.
    After a deploy the old process is dead — lease goes stale in ≤3 min and
    a new chunk is allowed. Prevents stuck _FIN_WORKER_ACTIVE forever."""
    age = _fin_lease_age_s()
    if age is None:
        return False
    return age < max_age_s


def _fin_lease_heartbeat(job_id: str) -> None:
    try:
        _kv_put("fin_full_pull.lease", {
            "job_id": job_id,
            "ts": datetime.utcnow().isoformat() + "Z",
            "pid": os.getpid(),
        })
    except Exception:
        pass


def _fin_lease_clear(job_id: str | None = None) -> None:
    try:
        lease = _kv_get("fin_full_pull.lease") or {}
        if job_id and lease.get("job_id") and lease.get("job_id") != job_id:
            return
        _kv_put("fin_full_pull.lease", {"job_id": None, "ts": None})
    except Exception:
        pass


def _fin_start_chunk_async(years: int | None = None, max_names: int | None = None,
                           reason: str = "manual") -> str | None:
    """Start one missing-only chunk in a daemon thread if none is live.

    Durable lease + cursor: survives deploys, never replays the same head
    forever, and cannot wedge on a dead in-memory lock after a hung SEC call."""
    global _FIN_WORKER_ACTIVE
    force = reason in ("manual", "manual-resume", "stall-resume", "force")

    if not _FIN_WORKER_LOCK.acquire(blocking=False):
        return None
    try:
        now = time.time()
        # In-process live job with recent heartbeat
        for jid, j in list(_fin_sync_jobs.items()):
            if (str(jid).startswith(("FINFULL", "FINCHUNK"))
                    and j.get("status") == "running"
                    and now - float(j.get("updated_at") or 0) < 120):
                if not force:
                    return None
        # Durable lease from this or a previous process
        if _fin_lease_is_live(180) and not force:
            print(f"[fin-supervisor] skip launch ({reason}) — lease still live",
                  flush=True)
            return None
        # Force path: steal stale lease
        if force and _fin_lease_is_live(180):
            # Only steal if lease older than 90s (avoid double manual clicks)
            age = _fin_lease_age_s() or 999
            if age < 90:
                print(f"[fin-supervisor] skip force ({reason}) — lease age {age:.0f}s",
                      flush=True)
                return None
        _FIN_WORKER_ACTIVE = True
    finally:
        _FIN_WORKER_LOCK.release()

    import uuid as _uuid
    job_id = "FINCHUNK_" + _uuid.uuid4().hex[:10]
    yrs = years if years is not None else _FIN_OVERNIGHT_YEARS
    cap = max_names if max_names is not None else _FIN_CHUNK_SIZE
    _fin_lease_heartbeat(job_id)

    def _runner():
        global _FIN_WORKER_ACTIVE
        try:
            print(f"[fin-supervisor] starting chunk job={job_id} cap={cap} "
                  f"reason={reason} cursor={_fin_get_cursor()}", flush=True)
            _run_fin_full_pull(job_id, yrs, max_names=cap)
        except Exception as e:
            print(f"[fin-supervisor] chunk failed: {e!s:.200}", flush=True)
        finally:
            _fin_lease_clear(job_id)
            with _FIN_WORKER_LOCK:
                _FIN_WORKER_ACTIVE = False

    cur = _fin_get_cursor() or "start"
    _fin_job_set(job_id, stage="queued", status="running",
                 label=f"Queued chunk ({cap}) after {cur} · {reason}…",
                 started_at=time.time(), total=0, done=0, stored=0,
                 universe="us_listed_full")
    threading.Thread(target=_runner, daemon=True,
                     name=f"fin-chunk-{job_id[-8:]}").start()
    return job_id


def _auto_fin_supervisor_worker() -> None:
    """Optional full-US backfill (OFF by default). Only runs when
    fin_us_backfill is enabled — otherwise sleeps and costs nothing."""
    import time as _time
    _time.sleep(90)
    print("[fin-supervisor] online (US backfill opt-in only)", flush=True)
    while True:
        try:
            if not _fin_us_backfill_enabled():
                _time.sleep(600)  # check toggle every 10 min
                continue
            if not _fin_in_overnight_window():
                wait = min(1800.0, _fin_secs_until_window_open())
                print(f"[fin-supervisor] US fill waits for 23:00–06:00 PT "
                      f"({wait/60:.0f}m)", flush=True)
                _time.sleep(max(60.0, wait))
                continue
            if not (_PSYCOPG2_OK and os.environ.get("DATABASE_URL")):
                _time.sleep(300)
                continue
            try:
                if not analyst.get_sec_user_agent():
                    _time.sleep(600)
                    continue
            except Exception:
                _time.sleep(600)
                continue
            try:
                missing, have_n, uni_n = _fin_missing_tickers()
            except Exception as e:
                print(f"[fin-supervisor] missing list error: {e!s:.120}", flush=True)
                _time.sleep(180)
                continue
            if not missing:
                print(f"[fin-supervisor] US backfill complete have={have_n}/{uni_n}",
                      flush=True)
                _time.sleep(12 * 3600)
                continue
            if _fin_lease_is_live(150):
                _time.sleep(60)
                continue
            jid = _fin_start_chunk_async(max_names=_FIN_CHUNK_SIZE, reason="continue")
            print(f"[fin-supervisor] chunk={jid} have={have_n} missing={len(missing)}",
                  flush=True)
            _time.sleep(90 if jid else 45)
        except Exception as e:
            print(f"[fin-supervisor] loop error: {e!s:.200}", flush=True)
            _time.sleep(120)


# Opt-in US backfill supervisor (disabled by default via fin_us_backfill)
threading.Thread(target=_auto_fin_supervisor_worker, daemon=True,
                 name="fin-supervisor").start()


# Series helpers live in api.domains.financials_series (configure immediately —
# fin schedulers already started above may load series soon after boot).
from api.domains import financials_series as _fin_series
try:
    _fin_series.configure(
        fund_conn=_fund_conn,
        RealDictCursor=globals().get("_RealDictCursor"),
    )
except Exception as _fs_early:
    print(f"[boot] financials_series early configure: {_fs_early!s:.160}", flush=True)


def _fin_rows_for_ticker(ticker: str, period_type: str = "all") -> list:
    """Time series for one ticker, newest first (annual FY de-duped)."""
    return _fin_series._fin_rows_for_ticker(ticker, period_type)


def _fin_dedupe_annual_rows(rows: list) -> list:
    """One annual row per fiscal year — see financials_series module."""
    return _fin_series._fin_dedupe_annual_rows(rows)


@app.get("/api/financials/universes")
def financials_universes(request: Request):
    """Universe counts + low-cost automation status for the Financials store UI.
    Does not hit SEC."""
    claims = _claims_or_401(request)
    if claims.get("role") not in ("gp", "admin"):
        raise HTTPException(403, "GP only")
    followed = _fin_followed_tickers()
    out = {
        "followed": {
            "label": "My companies",
            "count": len(followed),
            "note": "Saved reports ∪ watchlist — nightly auto target",
            "sample": followed[:12],
        },
        "reports": {"label": "Saved reports only", "note": "Analyzed names only"},
        "sp500": {"label": "S&P 500", "count": None, "note": "Free GICS list (~503)"},
        "nasdaq100": {"label": "Nasdaq-100", "count": None, "note": "Free Wikipedia list (~100)"},
        "sp500_nasdaq100": {"label": "S&P 500 + Nasdaq-100", "count": None,
                            "note": "Optional comps set (~550) — manual only"},
        "us_listed": {"label": "Full US listed", "count": None,
                      "note": "Opt-in backfill only (fin_us_backfill) — not default"},
        "custom": {"label": "Custom tickers", "note": "Enter symbols in the ticker field"},
        "cap": _FIN_SYNC_CAP,
        "nightly": {
            "enabled": _fin_nightly_enabled(),
            "years_back": _FIN_OVERNIGHT_YEARS,
            "window": "11:00pm–6:00am PT",
            "note": "Nightly: EDGAR daily index → only names that filed a 10-K/10-Q. Not a full-store backfill.",
            "last": _kv_get("fin_nightly.last") or _kv_get("automation.last_run.fin_nightly"),
            "cost": _fin_cost_card(),
        },
        "monthly": {
            "enabled": _fin_monthly_enabled(),
            "note": "Once a month: oldest non-followed store names. Insert-only.",
            "last": _kv_get("fin_monthly.last") or _kv_get("automation.last_run.fin_monthly"),
        },
        "us_backfill": {
            "enabled": _fin_us_backfill_enabled(),
            "note": "Continuous full-US gap fill — OFF by default (saves Railway CPU).",
        },
        # Legacy alias for older UI bits
        "overnight": {
            "enabled": _fin_nightly_enabled(),
            "budget_per_night": None,
            "years_back": _FIN_OVERNIGHT_YEARS,
            "note": "Alias of nightly followed refresh (not full US).",
            "last_run": _kv_get("automation.last_run.fin_nightly")
                        or _kv_get("automation.last_run.fin_overnight"),
        },
        "storage": {
            "primary": "Postgres company_financials (queryable, slim numerics)",
            "files": "stock-financials/{TICKER}/ Excel (report pipeline, optional)",
            "dropbox_backup": f"App folder{_DBX_FIN_BACKUP} (gzip JSONL after monthly)",
        },
    }
    for key in ("sp500", "nasdaq100", "sp500_nasdaq100", "us_listed"):
        cached = _FIN_UNIVERSE_CACHE.get(key)
        if cached and cached[1] is not None:
            out[key]["count"] = len(cached[1])
        else:
            out[key]["count"] = out[key].get("count")
    global _FIN_UNIVERSE_WARMING
    if _FIN_UNIVERSE_WARM_LOCK.acquire(blocking=False):
        try:
            if not _FIN_UNIVERSE_WARMING:
                _FIN_UNIVERSE_WARMING = True

                def _warm_universes():
                    global _FIN_UNIVERSE_WARMING
                    try:
                        for key in ("sp500", "nasdaq100", "us_listed"):
                            try:
                                _fin_universe_rows(key)
                            except Exception as e:
                                print(f"[fin-universe] warm {key}: {e!s:.120}", flush=True)
                    finally:
                        _FIN_UNIVERSE_WARMING = False
                threading.Thread(target=_warm_universes, daemon=True,
                                 name="fin-universe-warm").start()
        finally:
            _FIN_UNIVERSE_WARM_LOCK.release()
    try:
        with _fund_conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT COUNT(DISTINCT ticker) FROM company_financials")
            out["stored_tickers"] = int((cur.fetchone() or [0])[0] or 0)
            cur.execute("SELECT pg_total_relation_size('company_financials')")
            out["stored_bytes"] = int((cur.fetchone() or [0])[0] or 0)
            try:
                cur.execute("SELECT COUNT(DISTINCT ticker) FROM analyst_reports "
                            "WHERE archived IS NOT TRUE AND ticker IS NOT NULL")
                out["reports"]["count"] = int((cur.fetchone() or [0])[0] or 0)
            except Exception:
                pass
    except Exception:
        pass
    return {"ok": True, **out}


@app.post("/api/financials/sync")
def financials_sync(req: Request, background_tasks: BackgroundTasks):
    """Build/refresh the structured financials store from SEC EDGAR XBRL.

    Body: {
      tickers?: string[],          # optional extras / custom list
      years_back?: int,            # default 10 (use 5–7 for bulk index jobs)
      universe?: "reports" | "sp500" | "nasdaq100" | "sp500_nasdaq100" | "custom"
    }

    Storage note: rows land in Postgres `company_financials` (source of truth
    for the dashboard/comps). Dropbox is NOT used as the warehouse — keep it
    for research docs; Postgres is ~tens of MB even at S&P scale and supports
    SQL peer comps. Free index lists also seed security_meta (GICS sector)."""
    claims = _claims_or_401(req)
    if claims.get("role") not in ("gp", "admin"):
        raise HTTPException(403, "GP only")
    try:
        if not analyst.get_sec_user_agent():
            raise ValueError("no UA")
    except Exception:
        return JSONResponse({"ok": False, "error": "SEC_USER_AGENT not configured on server."}, status_code=400)
    try:
        body = _request_json_sync(req)
    except Exception:
        body = {}
    years_back = max(1, min(int((body or {}).get("years_back") or 7), 20))
    universe = str((body or {}).get("universe") or "followed").strip().lower()
    extras = [t.upper().strip() for t in ((body or {}).get("tickers") or []) if t and str(t).strip()]
    # refresh=True (default for manual Sync): re-hit SEC so new quarters insert
    refresh = bool((body or {}).get("refresh", True))
    tickers: list[str] = []
    meta_rows: list[dict] = []
    try:
        if universe in ("custom", "one", "ticker"):
            tickers = list(extras)
            if not tickers:
                return JSONResponse(
                    {"ok": False, "error": "Enter at least one ticker for Custom."},
                    status_code=400)
        elif universe in ("followed", "mine", "my", "watchlist_reports"):
            tickers = _fin_followed_tickers()
            for t in extras:
                if t not in tickers:
                    tickers.append(t)
        elif universe in ("reports", "saved"):
            try:
                with _fund_conn() as conn, conn.cursor(cursor_factory=_RealDictCursor) as cur:
                    cur.execute("SELECT ticker FROM analyst_reports WHERE archived IS NOT TRUE ORDER BY ticker")
                    tickers = [r["ticker"].upper() for r in (cur.fetchall() or []) if r.get("ticker")]
            except Exception:
                tickers = []
            for t in extras:
                if t not in tickers:
                    tickers.append(t)
        elif universe in ("sp500", "nasdaq100", "sp500_nasdaq100", "us_listed"):
            meta_rows = _fin_universe_rows(universe)
            base = [r["ticker"] for r in meta_rows]
            for t in extras:
                if t not in base:
                    base.append(t)
            tickers = base
        else:
            tickers = _fin_followed_tickers()
            for t in extras:
                if t not in tickers:
                    tickers.append(t)
    except Exception as e:
        return JSONResponse({"ok": False, "error": f"Universe resolve failed: {e!s:.160}"}, status_code=400)

    if meta_rows:
        try:
            _fin_persist_universe_meta(meta_rows)
        except Exception as e:
            print(f"[fin sync] meta seed failed: {e!s:.120}", flush=True)

    tickers = [t for t in tickers if t][:_FIN_SYNC_CAP]
    if not tickers:
        return JSONResponse(
            {"ok": False,
             "error": "No tickers to sync. Use My companies (reports+watchlist), "
                      "or Custom with a ticker symbol."},
            status_code=400)
    import uuid as _uuid
    job_id = "FINSYNC_" + _uuid.uuid4().hex[:12]
    _fin_job_set(job_id, stage="queued", status="running",
                 label=f"Sync {universe}: {len(tickers)} names…",
                 started_at=time.time(), total=len(tickers), done=0, stored=0,
                 universe=universe)
    # Manual Sync always refresh-mode so new filings can insert for known names
    threading.Thread(
        target=_run_financials_sync,
        args=(job_id, tickers, years_back),
        kwargs={"skip_if_stored": not refresh},
        daemon=True, name=f"fin-sync-{job_id[-8:]}",
    ).start()
    print(f"📊 [fin sync] {job_id} universe={universe} n={len(tickers)} "
          f"yrs={years_back} refresh={refresh}", flush=True)
    return {"ok": True, "job_id": job_id, "tickers": tickers, "universe": universe,
            "count": len(tickers), "cap": _FIN_SYNC_CAP, "refresh": refresh}


@app.get("/api/financials/sync/{job_id}")
def financials_sync_status(job_id: str, request: Request):
    """Poll a financials sync job. Falls back to durable checkpoint if the
    in-memory job was lost (deploy) so the UI can still show progress / resume."""
    _claims_or_401(request)
    job = _fin_sync_jobs.get(job_id)
    if job:
        return {"ok": True, **job}
    # Durable checkpoint from a full pull (may be this job or a successor)
    try:
        cp = _kv_get("fin_full_pull.checkpoint") or {}
        if cp and (cp.get("job_id") == job_id or str(job_id).startswith("FINFULL")):
            return {"ok": True, "from_checkpoint": True,
                    "status": cp.get("status") or "running",
                    "stage": cp.get("stage") or "syncing",
                    "label": cp.get("label") or "Resuming from checkpoint…",
                    "done": cp.get("done"), "total": cp.get("total"),
                    "stored": cp.get("stored"), "job_id": cp.get("job_id") or job_id}
    except Exception:
        pass
    return JSONResponse({"ok": False, "stage": "idle", "error": "no such job",
                         "resumable": True}, status_code=404)


@app.post("/api/financials/overnight")
def financials_overnight_now(request: Request, background_tasks: BackgroundTasks):
    """Manual financials jobs (GP only). Free SEC — no LLM.

    Body: { mode?: "nightly"|"monthly"|"us_chunk"|"remap"|"remap_cancel", years_back?: int }
      nightly       (default) — new 10-K/10-Q filings only (daily index)
      remap         — queue rematerialize of EXISTING store (overnight window)
      remap_cancel  — cancel a queued/paused rematerialize
      monthly       — oldest non-followed store names (optional)
      us_chunk      — one missing US-listed chunk (not default; still windowed)
    """
    claims = _claims_or_401(request)
    if claims.get("role") not in ("gp", "admin"):
        raise HTTPException(403, "GP only")
    try:
        if not analyst.get_sec_user_agent():
            raise ValueError("no UA")
    except Exception:
        return JSONResponse({"ok": False, "error": "SEC_USER_AGENT not configured."}, status_code=400)
    try:
        body = _request_json_sync(request) or {}
    except Exception:
        body = {}
    # Back-compat: full=true → us_chunk
    if body.get("full") is True and not body.get("mode"):
        mode = "us_chunk"
    else:
        mode = str(body.get("mode") or "nightly").strip().lower()
    years = body.get("years_back")
    years = int(years) if years is not None else _FIN_OVERNIGHT_YEARS
    years = max(3, min(years, 12))
    import uuid as _uuid

    if mode in ("remap", "rematerialize", "full_refresh"):
        st = _fin_queue_rematerialize()
        if _fin_in_overnight_window() and (st.get("status") == "queued"):
            threading.Thread(target=_run_fin_rematerialize_window,
                             daemon=True, name="fin-remap-now").start()
        return {"ok": True, "mode": "remap", **st,
                "cost": _fin_cost_card(),
                "note": "Existing store only. Runs 11:00pm–6:00am PT; pauses at 6am."}

    if mode in ("remap_cancel", "cancel_remap"):
        st = _fin_cancel_rematerialize()
        return {"ok": True, "mode": "remap_cancel", **st}

    if mode in ("nightly", "followed", "mine"):
        job_id = "FINNIGHT_M_" + _uuid.uuid4().hex[:8]
        threading.Thread(target=_run_fin_nightly_followed, args=(job_id,),
                         daemon=True, name=f"fin-night-{job_id[-6:]}").start()
        return {"ok": True, "job_id": job_id, "mode": "nightly",
                "cost": _fin_cost_card(),
                "note": "New 10-K/10-Q filings only (EDGAR daily index). "
                        "Does not walk the full store."}

    if mode in ("monthly", "store"):
        job_id = "FINMONTH_M_" + _uuid.uuid4().hex[:8]
        threading.Thread(target=_run_fin_monthly_store, args=(job_id,),
                         daemon=True, name=f"fin-month-{job_id[-6:]}").start()
        return {"ok": True, "job_id": job_id, "mode": "monthly",
                "note": "Monthly store refresh (oldest non-followed). Insert-only."}

    # Optional US backfill chunk
    have_n = miss_n = uni_n = 0
    try:
        miss, have_n, uni_n = _fin_missing_tickers()
        miss_n = len(miss)
    except Exception:
        pass
    job_id = _fin_start_chunk_async(years=years, max_names=_FIN_CHUNK_SIZE, reason="force")
    if not job_id:
        return {"ok": True, "job_id": None, "mode": "us_chunk",
                "have": have_n, "missing": miss_n,
                "note": "US backfill worker busy — try again in a few minutes."}
    return {"ok": True, "job_id": job_id, "mode": "us_chunk", "chunk": _FIN_CHUNK_SIZE,
            "have": have_n, "missing": miss_n, "universe": uni_n,
            "note": f"One US-listed missing chunk ({_FIN_CHUNK_SIZE}). "
                    f"Enable fin_us_backfill for continuous fill. No overwrite."}


_FIN_SETTINGS_CACHE: dict = {"ts": 0.0, "payload": None}
_FIN_SETTINGS_TTL_S = 30.0


@app.get("/api/financials/settings")
def financials_settings_get(request: Request):
    """Nightly / monthly / US-backfill toggles for the Financials store UI."""
    claims = _claims_or_401(request)
    if claims.get("role") not in ("gp", "admin"):
        raise HTTPException(403, "GP only")
    now = time.time()
    hit = _FIN_SETTINGS_CACHE.get("payload")
    if hit is not None and (now - float(_FIN_SETTINGS_CACHE.get("ts") or 0)) < _FIN_SETTINGS_TTL_S:
        return hit
    s = _get_automation_settings()
    followed = _fin_followed_tickers()
    out = {
        "ok": True,
        "followed_count": len(followed),
        "followed_sample": followed[:12],
        "fin_nightly": {
            "enabled": _fin_nightly_enabled(),
            "hour": s.get("fin_nightly", {}).get("hour", 23),
            "minute": s.get("fin_nightly", {}).get("minute", 0),
            "window_start_hour": s.get("fin_nightly", {}).get("window_start_hour", 23),
            "window_end_hour": s.get("fin_nightly", {}).get("window_end_hour", 6),
            "window": "11:00pm–6:00am PT",
            "in_window": _fin_in_overnight_window(),
            "next_window_secs": round(_fin_secs_until_window_open()),
            "last": _kv_get("fin_nightly.last"),
            "cost": _fin_cost_card(),
            "remap": _fin_remap_state(),
        },
        "fin_monthly": {
            "enabled": _fin_monthly_enabled(),
            "hour": s.get("fin_monthly", {}).get("hour", 3),
            "minute": s.get("fin_monthly", {}).get("minute", 15),
            "day": s.get("fin_monthly", {}).get("day", 1),
            "last": _kv_get("fin_monthly.last"),
        },
        "fin_us_backfill": {
            "enabled": _fin_us_backfill_enabled(),
            "note": "Off by default. Continuous full-US gap fill — higher CPU.",
        },
    }
    _FIN_SETTINGS_CACHE["payload"] = out
    _FIN_SETTINGS_CACHE["ts"] = time.time()
    return out


@app.post("/api/financials/settings")
def financials_settings_post(request: Request):
    """Update fin_nightly / fin_monthly / fin_us_backfill toggles (GP only)."""
    claims = _claims_or_401(request)
    if claims.get("role") not in ("gp", "admin"):
        raise HTTPException(403, "GP only")
    try:
        body = _request_json_sync(request) or {}
    except Exception:
        body = {}
    current = _kv_get("automation.settings") or {}
    for key in ("fin_nightly", "fin_monthly", "fin_us_backfill", "fin_overnight"):
        if key in body and isinstance(body[key], dict):
            prev = dict(current.get(key) or {})
            prev.update({k: body[key][k] for k in body[key]
                         if k in ("enabled", "hour", "minute", "day",
                                  "window_start_hour", "window_end_hour")})
            if "enabled" in body[key]:
                prev["enabled"] = bool(body[key]["enabled"])
            current[key] = prev
            # Keep legacy fin_overnight in sync with fin_nightly
            if key == "fin_nightly":
                lo = dict(current.get("fin_overnight") or {})
                lo["enabled"] = bool(prev.get("enabled", True))
                if "hour" in prev:
                    lo["hour"] = prev["hour"]
                if "minute" in prev:
                    lo["minute"] = prev["minute"]
                current["fin_overnight"] = lo
    _kv_put("automation.settings", current)
    _FIN_SETTINGS_CACHE["ts"] = 0.0
    _FIN_SETTINGS_CACHE["payload"] = None
    return financials_settings_get(request)


@app.get("/api/financials/desk-notice")
def financials_desk_notice(request: Request):
    """Desktop Desk popup: last scheduled/completed SEC overnight run."""
    claims = _claims_or_401(request)
    if claims.get("role") not in ("gp", "admin"):
        raise HTTPException(403, "GP only")
    notice = _kv_get("fin.desk_notice") or None
    last = _kv_get("fin_nightly.last") or {}
    if (
        isinstance(notice, dict)
        and not (notice.get("updated") or [])
        and (last.get("filings") or last.get("updated"))
    ):
        rows = _fin_merge_overnight_rows(
            last.get("filings") or [], last.get("updated") or [])
        if rows:
            title, body = _fin_nightly_notice_text(
                rows, paused=str(notice.get("status") or "") == "paused")
            notice = {**notice, "title": title, "body": body, "updated": rows}
            try:
                _kv_put("fin.desk_notice", notice)
            except Exception:
                pass
    if isinstance(notice, dict):
        blob = f"{notice.get('title') or ''} {notice.get('body') or ''}"
        stale = "already in store" in blob.lower() or "already current" in blob.lower()
        rows = notice.get("updated") or []
        if stale and rows:
            title, body = _fin_nightly_notice_text(
                rows, paused=str(notice.get("status") or "") == "paused")
            notice = {**notice, "title": title, "body": body}
            try:
                _kv_put("fin.desk_notice", notice)
            except Exception:
                pass
    dismissed = _kv_get("fin.desk_notice.dismissed_id")
    if notice and dismissed and notice.get("id") == dismissed:
        return {"ok": True, "notice": None, "dismissed": True,
                "cost": _fin_cost_card(),
                "in_window": _fin_in_overnight_window(),
                "remap": _fin_remap_state()}
    return {
        "ok": True,
        "notice": notice,
        "cost": _fin_cost_card(),
        "in_window": _fin_in_overnight_window(),
        "window": "11:00pm–6:00am PT",
        "remap": _fin_remap_state(),
        "nightly_enabled": _fin_nightly_enabled(),
        "last": _kv_get("fin_nightly.last"),
    }


@app.post("/api/financials/desk-notice/dismiss")
def financials_desk_notice_dismiss(request: Request):
    claims = _claims_or_401(request)
    if claims.get("role") not in ("gp", "admin"):
        raise HTTPException(403, "GP only")
    try:
        body = _request_json_sync(request) or {}
    except Exception:
        body = {}
    nid = str(body.get("id") or "").strip()
    if not nid:
        n = _kv_get("fin.desk_notice") or {}
        nid = str(n.get("id") or "")
    if nid:
        _kv_put("fin.desk_notice.dismissed_id", nid)
    return {"ok": True, "id": nid}


@app.post("/api/financials/backup")
def financials_backup_now(request: Request):
    """Push a slim gzip JSONL of company_financials to Dropbox now. GP only."""
    claims = _claims_or_401(request)
    if claims.get("role") not in ("gp", "admin"):
        raise HTTPException(403, "GP only")
    ok, info = _dropbox_backup_financials()
    if not ok:
        return JSONResponse({"ok": False, "error": info}, status_code=400)
    return {"ok": True, "path": info}


# ── Low-cost financials schedulers (followed nightly + store monthly) ────────
def _auto_fin_nightly_worker() -> None:
    """11:00pm–6:00am PT: (1) queued rematerialize, else (2) new-filings scan.

    Never walks the full US listed universe. Kill: FIN_NIGHTLY=0.
    """
    import time as _time
    _time.sleep(75)
    print("[fin-nightly] scheduler online (new filings · 23:00–06:00 PT)", flush=True)
    last_scan_date = ""
    while True:
        try:
            if not _fin_nightly_enabled():
                _time.sleep(1800)
                continue
            if not (_PSYCOPG2_OK and os.environ.get("DATABASE_URL")):
                _time.sleep(1800)
                continue
            if not _fin_in_overnight_window():
                wait = min(1800.0, _fin_secs_until_window_open())
                print(f"[fin-nightly] window closed — sleep {wait/60:.0f}m", flush=True)
                _time.sleep(max(30.0, wait))
                continue
            try:
                if not analyst.get_sec_user_agent():
                    _time.sleep(1800)
                    continue
            except Exception:
                _time.sleep(1800)
                continue

            remap = _fin_remap_state()
            if (remap.get("status") or "") in ("queued", "paused", "running"):
                print(f"[fin-nightly] rematerialize {remap.get('status')} "
                      f"{remap.get('done')}/{remap.get('total')}", flush=True)
                st = _run_fin_rematerialize_window()
                _automation_record_run(
                    "fin_nightly", st.get("status") == "done",
                    (st.get("status") or "") + f" {st.get('done')}/{st.get('total')}")
                _time.sleep(20)
                continue

            today = _fin_pt_now().date().isoformat()
            if last_scan_date == today and (_fin_nightly_scan_complete_today()):
                _time.sleep(min(900.0, max(60.0, _fin_secs_until_window_close() or 900)))
                continue
            print("[fin-nightly] starting new-filings scan", flush=True)
            job = _run_fin_nightly_followed()
            detail = (job.get("label") or "ok")[:400]
            ok = (job.get("status") or "") in ("done", "paused")
            last_scan_date = today
            _automation_record_run("fin_nightly", ok, detail)
            try:
                _automation_record_run("fin_overnight", ok, detail)
            except Exception:
                pass
            print(f"[fin-nightly] finished: {detail}", flush=True)
            _time.sleep(60)
        except Exception as _e:
            print(f"[fin-nightly] error (retry 15m): {_e!s:.200}", flush=True)
            try:
                _automation_record_run("fin_nightly", False, str(_e)[:400])
            except Exception:
                pass
            _time.sleep(900)


def _fin_nightly_scan_complete_today() -> bool:
    last = _kv_get("fin_nightly.last") or {}
    ts = str(last.get("ts") or "")
    if not ts:
        return False
    if last.get("paused"):
        return False
    try:
        day = ts[:10]
        return day == datetime.utcnow().strftime("%Y-%m-%d")
    except Exception:
        return False


def _auto_fin_monthly_worker() -> None:
    """Daemon: once a month, light refresh of oldest non-followed store names.
    Insert-only new periods. Keeps the warehouse from going fully stale without
    continuous full-US backfill."""
    import time as _time
    _time.sleep(120)
    print("[fin-monthly] scheduler online (oldest non-followed)", flush=True)
    while True:
        try:
            if not _fin_monthly_enabled():
                print("[fin-monthly] disabled — sleeping 6h", flush=True)
                _time.sleep(6 * 3600)
                continue
            cfg = _get_automation_settings().get(
                "fin_monthly", _DEFAULT_AUTOMATION["fin_monthly"])
            day = int(cfg.get("day", 1))
            h, m = int(cfg.get("hour", 3)), int(cfg.get("minute", 15))
            wait_secs = _secs_until_dom(day, h, m)
            print(f"[fin-monthly] next day={day} at {h:02d}:{m:02d} PT — "
                  f"sleep {wait_secs/3600:.1f}h", flush=True)
            _time.sleep(max(60.0, wait_secs))
            if not _fin_monthly_enabled():
                continue
            if not (_PSYCOPG2_OK and os.environ.get("DATABASE_URL")):
                _time.sleep(6 * 3600)
                continue
            try:
                if not analyst.get_sec_user_agent():
                    _time.sleep(6 * 3600)
                    continue
            except Exception:
                _time.sleep(6 * 3600)
                continue
            print("[fin-monthly] starting store refresh", flush=True)
            job = _run_fin_monthly_store()
            detail = (job.get("label") or "ok")[:400]
            _automation_record_run("fin_monthly", job.get("status") == "done", detail)
            print(f"[fin-monthly] finished: {detail}", flush=True)
            # Avoid double-fire same calendar day if clock skew / quick restart
            _time.sleep(3600)
        except Exception as _e:
            print(f"[fin-monthly] error (retry 6h): {_e!s:.200}", flush=True)
            try:
                _automation_record_run("fin_monthly", False, str(_e)[:400])
            except Exception:
                pass
            _time.sleep(6 * 3600)


threading.Thread(target=_auto_fin_nightly_worker, daemon=True,
                 name="fin-nightly-scheduler").start()
threading.Thread(target=_auto_fin_monthly_worker, daemon=True,
                 name="fin-monthly-scheduler").start()


# === extracted from server.py lines 25427-27955 ===
# ════════════════════════ Persistent market-data store ════════════════════════
# Quotes + security meta + option chains persisted to Postgres so user-facing
# reads are instant DB lookups, decoupled from the slow/rate-limited live calls
# (the cloud-IP yfinance problem). Source is Yahoo chart → yfinance via market_data.py (free).
# Every reader falls back to a live call when a row is missing, so this is safe
# to deploy before the first sync and degrades gracefully per-symbol.
_market_sync_jobs: dict[str, dict] = {}


@_ddl_once
def _ensure_market_tables():
    if not (_PSYCOPG2_OK and os.environ.get("DATABASE_URL")):
        return
    with _fund_conn() as conn, conn.cursor() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS market_quotes (
                symbol        TEXT PRIMARY KEY,
                price         DOUBLE PRECISION,
                prev_close    DOUBLE PRECISION,
                pct_change    DOUBLE PRECISION,
                realized_vol  DOUBLE PRECISION,
                source        TEXT,
                updated_at    TIMESTAMPTZ DEFAULT now()
            );
            CREATE TABLE IF NOT EXISTS security_meta (
                symbol         TEXT PRIMARY KEY,
                sector         TEXT,
                industry       TEXT,
                name           TEXT,
                analyst_target DOUBLE PRECISION,
                source         TEXT,
                updated_at     TIMESTAMPTZ DEFAULT now()
            );
            CREATE TABLE IF NOT EXISTS option_quotes (
                symbol        TEXT,
                expiration    DATE,
                strike        DOUBLE PRECISION,
                opt_type      TEXT,
                bid           DOUBLE PRECISION,
                ask           DOUBLE PRECISION,
                last          DOUBLE PRECISION,
                iv            DOUBLE PRECISION,
                delta         DOUBLE PRECISION,
                open_interest INTEGER,
                volume        INTEGER,
                source        TEXT,
                updated_at    TIMESTAMPTZ DEFAULT now(),
                PRIMARY KEY (symbol, expiration, strike, opt_type)
            );
            CREATE INDEX IF NOT EXISTS idx_option_quotes_symbol ON option_quotes(symbol);
            CREATE TABLE IF NOT EXISTS price_history (
                symbol      TEXT,
                d           DATE,
                close       DOUBLE PRECISION,
                source      TEXT,
                updated_at  TIMESTAMPTZ DEFAULT now(),
                PRIMARY KEY (symbol, d)
            );
            CREATE INDEX IF NOT EXISTS idx_price_history_symbol ON price_history(symbol);
        """)
        cur.execute(
            "ALTER TABLE security_meta ADD COLUMN IF NOT EXISTS business_summary TEXT"
        )
        cur.execute(
            "ALTER TABLE security_meta ADD COLUMN IF NOT EXISTS summary_at TIMESTAMPTZ"
        )
        conn.commit()


def _store_quote(cur, sym, q, realized_vol=None):
    cur.execute("""INSERT INTO market_quotes
                     (symbol, price, prev_close, pct_change, realized_vol, source, updated_at)
                   VALUES (%s,%s,%s,%s,%s,%s, now())
                   ON CONFLICT (symbol) DO UPDATE SET
                     price=EXCLUDED.price, prev_close=EXCLUDED.prev_close,
                     pct_change=EXCLUDED.pct_change,
                     realized_vol=COALESCE(EXCLUDED.realized_vol, market_quotes.realized_vol),
                     source=EXCLUDED.source, updated_at=now()""",
                (sym, q.get("price"), q.get("prev_close"), q.get("pct_change"),
                 realized_vol, q.get("source")))


def _store_meta(cur, sym, m):
    cur.execute("""INSERT INTO security_meta
                     (symbol, sector, industry, name, analyst_target, source, updated_at)
                   VALUES (%s,%s,%s,%s,%s,%s, now())
                   ON CONFLICT (symbol) DO UPDATE SET
                     sector=COALESCE(EXCLUDED.sector, security_meta.sector),
                     industry=COALESCE(EXCLUDED.industry, security_meta.industry),
                     name=COALESCE(EXCLUDED.name, security_meta.name),
                     analyst_target=COALESCE(EXCLUDED.analyst_target, security_meta.analyst_target),
                     source=EXCLUDED.source, updated_at=now()""",
                (sym, m.get("sector"), m.get("industry"), m.get("name"),
                 m.get("analyst_target"), m.get("source")))


def _dash_quote_move(tk: str) -> dict:
    """Today's move from the quote row the dashboard already uses for price."""
    q = (_db_quotes([tk]).get(tk) or {})
    px = _dash_f(q.get("price"))
    pct = q.get("pct_change")
    chg = None
    if px is not None and pct is not None:
        try:
            p = float(pct)
            denom = 1.0 + p / 100.0
            if denom:
                chg = round(float(px) * (p / 100.0) / denom, 2)
        except (TypeError, ValueError):
            chg = None
    return {"price": px, "price_change": chg, "price_change_pct": pct}


def _db_quotes(symbols, max_age_s=None) -> dict:
    """{SYM: {price, pct_change}} from market_quotes. If max_age_s is given, only
    rows refreshed within that window are returned (freshness gate for the
    watchlist, which must never show stale prices)."""
    syms = [s.strip().upper() for s in (symbols or []) if s and str(s).strip()]
    if not syms or not (_PSYCOPG2_OK and os.environ.get("DATABASE_URL")):
        return {}
    try:
        with _fund_conn() as conn, conn.cursor(cursor_factory=_RealDictCursor) as cur:
            if max_age_s is not None:
                cur.execute("""SELECT upper(symbol) AS symbol, price, pct_change, updated_at FROM market_quotes
                                WHERE upper(symbol) = ANY(%s)
                                  AND updated_at > now() - (%s || ' seconds')::interval""",
                            (syms, str(int(max_age_s))))
            else:
                cur.execute("""SELECT upper(symbol) AS symbol, price, pct_change, updated_at
                                 FROM market_quotes WHERE upper(symbol) = ANY(%s)""", (syms,))
            out = {}
            for r in (cur.fetchall() or []):
                if not r.get("symbol"):
                    continue
                px = _clean_quote_px(r.get("price"))
                if px is None:
                    continue
                out[str(r["symbol"]).upper()] = {
                    "price": px,
                    "pct_change": _clean_quote_pct(r.get("pct_change")),
                    "as_of": r["updated_at"].isoformat() if r.get("updated_at") else None,
                }
            return out
    except Exception as e:
        print(f"[market] db_quotes failed: {e!s:.120}", flush=True)
        return {}


def _quote_one_yahoo_chart(sym: str) -> dict | None:
    """Direct Yahoo chart API (no yfinance). Free, last-resort live price."""
    try:
        import urllib.request
        ysym = _resolve_ticker_alias(sym)
        url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{ysym}"
               f"?range=10d&interval=1d")
        req = urllib.request.Request(
            url, headers={"User-Agent": "Mozilla/5.0 DGACapital/1.0"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        result = ((data.get("chart") or {}).get("result") or [None])[0]
        if not result:
            return None
        meta = result.get("meta") or {}
        closes = ((result.get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
        closes = [float(c) for c in closes if c is not None]
        px = meta.get("regularMarketPrice") or meta.get("postMarketPrice")
        if px is None and closes:
            px = closes[-1]
        # Never chartPreviousClose — range-start close (IBM −29% phantom).
        prev = meta.get("previousClose") or meta.get("regularMarketPreviousClose")
        if prev is None and len(closes) >= 2:
            prev = closes[-2]
        if px is None:
            return None
        pct = meta.get("regularMarketChangePercent")
        if pct is None and prev not in (None, 0):
            pct = (float(px) - float(prev)) / float(prev) * 100.0
        return {"price": float(px), "pct_change": pct, "source": "yahoo-chart"}
    except Exception as e:
        print(f"[fin-comps] yahoo-chart {sym}: {e!s:.100}", flush=True)
        return None


def _quote_one_yfinance_fast(sym: str) -> dict | None:
    """Per-ticker yfinance fast_info / info — when batch download misses."""
    if not _YFINANCE_OK:
        return None
    try:
        import yfinance as yf
        ysym = _resolve_ticker_alias(sym)
        t = yf.Ticker(ysym)
        px = prev = None
        try:
            fi = t.fast_info
            px = getattr(fi, "last_price", None) or getattr(fi, "regular_market_price", None)
            prev = getattr(fi, "previous_close", None)
        except Exception:
            pass
        if px is None:
            try:
                info = t.info or {}
                px = info.get("regularMarketPrice") or info.get("currentPrice") or info.get("previousClose")
                prev = info.get("previousClose") or prev
            except Exception:
                pass
        if px is None:
            return None
        pct = None
        if prev not in (None, 0):
            pct = (float(px) - float(prev)) / float(prev) * 100.0
        return {"price": float(px), "pct_change": pct, "source": "yfinance-fast"}
    except Exception as e:
        print(f"[fin-comps] yf-fast {sym}: {e!s:.100}", flush=True)
        return None


def _warm_quotes_for_comps(symbols: list, cap: int = 16) -> dict:
    """Fill missing prices for comps using multiple free sources.

    Cascade (stop on first hit per ticker):
      1. market_quotes store (any age)
      2. batch_quotes (Yahoo download + Tiingo + store)
      3. market_data.get_quotes (Yahoo chart → optional Tiingo)
      4. yfinance Ticker.fast_info / .info per symbol
      5. Yahoo chart HTTP API

    Never treat a miss as success — keep trying sources. Persist hits so the
    next dashboard load is free. No LLM.
    """
    syms = []
    seen = set()
    for s in (symbols or []):
        t = (s or "").strip().upper()
        if t and t not in seen:
            seen.add(t)
            syms.append(t)
    if not syms:
        return {}
    have = _db_quotes(syms)
    miss = [t for t in syms if t not in have or have[t].get("price") is None]
    miss = miss[: max(1, min(int(cap), 24))]
    if not miss:
        return have

    # 1) batch_quotes — Yahoo batch + Tiingo + any-age store (existing cascade)
    try:
        raw = batch_quotes(",".join(miss)) or {}
        for sym in list(miss):
            q = raw.get(sym) or {}
            if q.get("price") is not None:
                have[sym] = {
                    "price": float(q["price"]),
                    "pct_change": q.get("pct_change"),
                    "source": q.get("source") or "batch_quotes",
                }
        miss = [t for t in miss if t not in have or have[t].get("price") is None]
    except Exception as e:
        print(f"[fin-comps] batch_quotes warm failed: {e!s:.140}", flush=True)

    # 2) market_data (Yahoo chart + optional Tiingo)
    if miss:
        try:
            import market_data as _md
            mdq = _md.get_quotes(miss) or {}
            for sym in list(miss):
                q = mdq.get(sym) or {}
                px = q.get("price") or q.get("last") or q.get("close")
                if px is None:
                    continue
                prev = q.get("prev_close") or q.get("previous_close")
                pct = q.get("pct_change")
                if pct is None and prev not in (None, 0):
                    pct = (float(px) - float(prev)) / float(prev) * 100.0
                have[sym] = {
                    "price": float(px),
                    "pct_change": pct,
                    "source": q.get("source") or "market_data",
                }
            miss = [t for t in miss if t not in have or have[t].get("price") is None]
            if have:
                print(f"[fin-comps] market_data filled {[s for s in have if s in mdq]}", flush=True)
        except Exception as e:
            print(f"[fin-comps] market_data warm failed: {e!s:.140}", flush=True)

    # 3) Per-ticker yfinance fast_info
    if miss:
        for sym in list(miss):
            q = _quote_one_yfinance_fast(sym)
            if q and q.get("price") is not None:
                have[sym] = q
        miss = [t for t in miss if t not in have or have[t].get("price") is None]

    # 4) Yahoo chart HTTP API (works when yfinance packaging fails)
    if miss:
        for sym in list(miss):
            q = _quote_one_yahoo_chart(sym)
            if q and q.get("price") is not None:
                have[sym] = q
        miss = [t for t in miss if t not in have or have[t].get("price") is None]

    if miss:
        print(f"[fin-comps] still no price after all sources: {miss}", flush=True)

    # Persist successful warms for next free load
    try:
        with _fund_conn() as conn, conn.cursor() as cur:
            for sym, q in have.items():
                if q.get("price") is None:
                    continue
                if q.get("source") in (None, "store"):
                    continue  # already from DB
                _store_quote(cur, sym, {
                    "price": float(q["price"]),
                    "prev_close": None,
                    "pct_change": q.get("pct_change"),
                    "source": (q.get("source") or "comps-warm")[:40],
                })
            conn.commit()
    except Exception as e:
        print(f"[fin-comps] quote persist failed: {e!s:.140}", flush=True)

    return have


def _clip_business_summary(text: str, limit: int = 420) -> str:
    """Two or three sentences. A Yahoo profile is a page; the card is not."""
    t = " ".join((text or "").split())
    if len(t) <= limit:
        return t
    cut = t[:limit]
    for sep in (". ", "; "):
        i = cut.rfind(sep)
        if i >= 160:
            return cut[: i + 1].strip()
    return cut.rsplit(" ", 1)[0].strip() + "…"


_BIZ_FILLING: set = set()
_BIZ_STOP = {
    "international", "incorporated", "company", "corporation", "corp",
    "inc", "ltd", "limited", "holdings", "group", "the", "and",
}


def _summary_fits_company(text: str, name: str) -> bool:
    """True when the blurb is actually about this issuer.

    Wikipedia search for TRT returned a jazz trio. The legal name's words
    have to show up, not just a shared ticker.
    """
    tokens = [
        w for w in re.findall(r"[a-z]{4,}", (name or "").lower())
        if w not in _BIZ_STOP
    ]
    if not tokens:
        return bool((text or "").strip())
    low = (text or "").lower()
    return all(tok in low for tok in tokens)


def _excerpt_10k_overview(html: str) -> str:
    """The 10-K 'Overview' paragraph — what the company says it does."""
    raw = re.sub(r"(?is)<script[^>]*>.*?</script>", " ", html or "")
    raw = re.sub(r"(?is)<style[^>]*>.*?</style>", " ", raw)
    text = re.sub(r"(?is)<[^>]+>", " ", raw)
    text = text.replace("&nbsp;", " ").replace("&#160;", " ")
    text = re.sub(r"\s+", " ", text)
    text = (
        text.replace("&#160;", " ").replace("&#8217;", "'")
        .replace("&#8220;", '"').replace("&#8221;", '"')
        .replace("&amp;", "&")
    )
    text = re.sub(r"&#\d+;", " ", text)
    text = re.sub(r"\s+", " ", text)
    text = text.replace(" fo r ", " for ")
    low = text.lower()
    body = ""
    start = 0
    while True:
        i = low.find("our core business", start)
        if i < 0:
            break
        chunk = text[i:i + 900]
        if "segment" in chunk.lower():
            body = chunk
            break
        if not body:
            body = chunk
        start = i + 16
    if not body:
        mark = low.find("overview")
        body = text[mark + len("overview"):mark + 900] if mark >= 0 else ""
    return _clip_business_summary(body.strip(" .:-"), 720)


def _sec_business_summary(ticker: str, name: str) -> str:
    """One paragraph from the latest 10-K. Empty on any miss. Not for the request path."""
    import requests
    tk = (ticker or "").strip().upper()
    headers = {"User-Agent": "DGA Capital research alec@dgacapital.com"}
    cik = ""
    try:
        with _fund_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT cik FROM company_financials WHERE ticker=%s AND cik IS NOT NULL LIMIT 1",
                (tk,),
            )
            row = cur.fetchone()
            cik = (row[0] if row else "") or ""
    except Exception:
        cik = ""
    cik_digits = re.sub(r"\D", "", str(cik))
    if not cik_digits:
        return ""
    sub = requests.get(
        f"https://data.sec.gov/submissions/CIK{cik_digits.zfill(10)}.json",
        headers=headers, timeout=8,
    )
    sub.raise_for_status()
    recent = (sub.json().get("filings") or {}).get("recent") or {}
    forms = recent.get("form") or []
    acc = doc = ""
    for i, form in enumerate(forms):
        if form in ("10-K", "20-F", "10-K/A"):
            acc = (recent.get("accessionNumber") or [""])[i]
            doc = (recent.get("primaryDocument") or [""])[i]
            break
    if not acc or not doc:
        return ""
    acc_nodash = acc.replace("-", "")
    url = (
        f"https://www.sec.gov/Archives/edgar/data/{int(cik_digits)}/"
        f"{acc_nodash}/{doc}"
    )
    filing = requests.get(url, headers=headers, timeout=20)
    filing.raise_for_status()
    text = _excerpt_10k_overview(filing.text)
    if not _summary_fits_company(text, name):
        return ""
    return text


def _fill_business_summary(ticker: str, name: str) -> None:
    try:
        text = _sec_business_summary(ticker, name)
        if not text:
            return
        with _fund_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """INSERT INTO security_meta
                       (symbol, business_summary, summary_at, source, updated_at)
                   VALUES (%s, %s, now(), 'sec-10k', now())
                   ON CONFLICT (symbol) DO UPDATE SET
                     business_summary = EXCLUDED.business_summary,
                     summary_at = now(),
                     source = 'sec-10k'""",
                (ticker, text),
            )
            conn.commit()
    except Exception as e:
        print(f"[fin] business summary fill {ticker}: {e!s:.140}", flush=True)
    finally:
        _BIZ_FILLING.discard(ticker)


def _company_business_summary(ticker: str, name: str = "") -> str:
    """Stored 10-K blurb. A missing or wrong one is filled off the request.

    Wikipedia search is not used: TRT came back as a jazz trio. The page
    does not wait on EDGAR.
    """
    tk = (ticker or "").strip().upper()
    if not tk or not (_PSYCOPG2_OK and os.environ.get("DATABASE_URL")):
        return ""
    try:
        _ensure_market_tables()
    except Exception:
        return ""
    stored = ""
    fresh = False
    try:
        with _fund_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """SELECT business_summary, summary_at, source
                     FROM security_meta WHERE symbol=%s""",
                (tk,),
            )
            row = cur.fetchone()
        if row:
            stored = (row[0] or "").strip()
            ts = row[1]
            source = (row[2] or "") if len(row) > 2 else ""
            if source == "sec-10k" and stored and ts is not None:
                import datetime as _dt
                now = _dt.datetime.now(_dt.timezone.utc)
                if getattr(ts, "tzinfo", None) is None:
                    ts = ts.replace(tzinfo=_dt.timezone.utc)
                if (now - ts).total_seconds() < 180 * 24 * 3600:
                    return stored
            if stored and ts is not None:
                import datetime as _dt
                now = _dt.datetime.now(_dt.timezone.utc)
                if getattr(ts, "tzinfo", None) is None:
                    ts = ts.replace(tzinfo=_dt.timezone.utc)
                fresh = (now - ts).total_seconds() < 30 * 24 * 3600
    except Exception as e:
        print(f"[fin] business summary read {tk}: {e!s:.120}", flush=True)
        return ""
    good = stored if (fresh and _summary_fits_company(stored, name or "")) else ""
    if good:
        return good
    if tk not in _BIZ_FILLING:
        _BIZ_FILLING.add(tk)
        threading.Thread(
            target=_fill_business_summary, args=(tk, name or ""),
            daemon=True, name=f"biz-{tk}",
        ).start()
    return good


def _db_meta(symbols) -> dict:
    """{SYM: {sector, industry, name, analyst_target}} from security_meta."""
    syms = [s.strip().upper() for s in (symbols or []) if s and str(s).strip()]
    if not syms or not (_PSYCOPG2_OK and os.environ.get("DATABASE_URL")):
        return {}
    try:
        with _fund_conn() as conn, conn.cursor(cursor_factory=_RealDictCursor) as cur:
            cur.execute("""SELECT symbol, sector, industry, name, analyst_target
                             FROM security_meta WHERE symbol = ANY(%s)""", (syms,))
            return {r["symbol"]: {"sector": r.get("sector"), "industry": r.get("industry"),
                                  "name": r.get("name"), "analyst_target": r.get("analyst_target")}
                    for r in (cur.fetchall() or [])}
    except Exception as e:
        print(f"[market] db_meta failed: {e!s:.120}", flush=True)
        return {}


def _run_market_sync(job_id: str, universe: list) -> None:
    """Background worker: refresh QUOTES + SECTORS (+ analyst targets) into the
    persistent store. Sectors come from the SEC SIC code (EDGAR — un-throttled,
    works when Yahoo is slow); quotes from Yahoo chart. Option
    chains and realized-vol are NOT synced — the Options wheel scans those live."""
    import market_data as _md

    def _set(**kw):
        _market_sync_jobs[job_id] = {**(_market_sync_jobs.get(job_id) or {}), **kw,
                                     "updated_at": time.time()}
    total = len(universe)
    _set(stage="syncing", status="running", label="Starting…", total=total, done=0)
    try:
        _ensure_market_tables()
        # 1. Batch quotes for the whole universe (one call).
        # Fetch with provider-format symbols (BRKB→BRK-B), store under the
        # originals — the store previously held wrong-instrument prices for
        # alias symbols, which the any-age quote fallback then served.
        _alias_of = {s: _resolve_ticker_alias(s) for s in universe}
        _q_raw = _builder_call_timeout(
            lambda: _md.get_quotes(list(_alias_of.values())), 25.0, {}) or {}
        quotes = {}
        for _orig, _al in _alias_of.items():
            _qv = _q_raw.get(_al) or _q_raw.get(_al.upper()) or _q_raw.get(_orig)
            if _qv:
                quotes[_orig] = _qv
        with _fund_conn() as conn, conn.cursor() as cur:
            for sym, q in quotes.items():
                _store_quote(cur, sym, q)
            conn.commit()
        # 2. Per-name: sector (EDGAR SIC, reliable) + analyst target (best-effort).
        # Only for names whose stored meta is stale (>24h) — sectors/targets
        # change daily at most, but this loop used to refetch yf .info for the
        # WHOLE universe on every 10-minute market-hours autosync run.
        stale = list(universe)
        try:
            with _fund_conn() as conn, conn.cursor() as cur:
                cur.execute("SELECT symbol FROM security_meta "
                            "WHERE symbol = ANY(%s) AND updated_at > now() - interval '24 hours'",
                            (list(universe),))
                _fresh = {r[0] for r in cur.fetchall()}
            stale = [s for s in universe if s not in _fresh]
        except Exception:
            pass
        sectors_n = 0
        meta_conn = _fund_conn()
        meta_conn.autocommit = True
        meta_cur = meta_conn.cursor()
        try:
            for i, sym in enumerate(stale):
                _set(label=f"⚙ {sym} ({i+1}/{len(stale)})…", done=i)
                sec, ind = _builder_call_timeout(
                    lambda: _builder_resolve_sector_live(sym), 5.0, (None, None))
                target = None
                if _YFINANCE_OK:
                    info = _builder_call_timeout(lambda: (yf.Ticker(sym).info or {}), 6.0, {}) or {}
                    t = info.get("targetMeanPrice") or info.get("targetMedianPrice")
                    try:
                        if t and float(t) > 0:
                            target = float(t)
                    except Exception:
                        pass
                if sec or target:
                    _store_meta(meta_cur, sym, {"sector": sec, "industry": ind, "name": None,
                                                "analyst_target": target, "source": "edgar+yf"})
                    if sec:
                        sectors_n += 1
        finally:
            try:
                meta_cur.close()
                meta_conn.close()
            except Exception:
                pass
        _set(stage="done", status="done", done=total,
             label=f"✓ Synced {len(quotes)} quotes · {sectors_n}/{len(stale) or 1} sectors refreshed ({len(universe)-len(stale)} fresh)",
             result={"quotes": len(quotes), "names": total, "sectors": sectors_n,
                     "source": _md.source_label(),
                     "synced_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    except Exception as e:
        print(f"❌ [market sync {job_id}] {e!s:.300}", flush=True)
        _set(stage="error", status="error", label=f"❌ {e!s:.200}", error=str(e))


@app.post("/api/market/sync")
def market_sync(req: Request, background_tasks: BackgroundTasks):
    """Refresh the persistent market-data store (quotes + sectors + targets).
    Body: {tickers?}. With no tickers, syncs holdings + watchlist + saved
    reports (capped)."""
    claims = _claims_or_401(req)
    if claims.get("role") not in ("gp", "admin"):
        raise HTTPException(403, "GP only")
    try:
        body = _request_json_sync(req)
    except Exception:
        body = {}
    body = body or {}
    explicit = [str(t).upper().strip() for t in (body.get("tickers") or [])
                if t and str(t).strip()]
    if explicit:
        universe = _filter_scan_tickers(explicit)[:_OPTIONS_SCAN_CAP]
    else:
        universe = _market_universe()
    if not universe:
        return JSONResponse({"ok": False, "error": "No tickers to sync."}, status_code=400)
    import uuid as _uuid
    job_id = "MKTSYNC_" + _uuid.uuid4().hex[:12]
    _market_sync_jobs[job_id] = {"stage": "queued", "status": "running", "label": "Queued…",
                                 "started_at": time.time(), "updated_at": time.time(),
                                 "total": len(universe), "done": 0}
    background_tasks.add_task(_run_market_sync, job_id, universe)
    import market_data as _md
    print(f"⚙ [market sync] queued {job_id} universe={len(universe)} "
          f"src={_md.source_label()}", flush=True)
    return {"ok": True, "job_id": job_id, "universe": universe, "source": _md.source_label()}


@app.get("/api/market/sync/{job_id}")
def market_sync_status(job_id: str, request: Request):
    """Poll a market-data sync job."""
    _claims_or_401(request)
    job = _market_sync_jobs.get(job_id)
    if not job:
        return JSONResponse({"ok": False, "stage": "idle", "error": "no such job"}, status_code=404)
    return {"ok": True, **job}


@app.get("/api/market/coverage")
def market_coverage(request: Request):
    """Freshness summary of the persisted store (counts + most-recent update)."""
    _claims_or_401(request)
    if not (_PSYCOPG2_OK and os.environ.get("DATABASE_URL")):
        return {"ok": False, "error": "DB unavailable"}
    try:
        out = {}
        with _fund_conn() as conn, conn.cursor(cursor_factory=_RealDictCursor) as cur:
            for tbl in ("market_quotes", "security_meta", "option_quotes"):
                cur.execute(f"SELECT COUNT(*) AS n, MAX(updated_at) AS latest FROM {tbl}")
                row = cur.fetchone() or {}
                out[tbl] = {"rows": row.get("n") or 0,
                            "latest": row["latest"].isoformat() if row.get("latest") else None}
        return {"ok": True, "autosync": _market_autosync_state, **out}
    except Exception as e:
        return {"ok": False, "error": f"{e!s:.150}"}


# ──────────────────── Automatic market-data refresh (free) ────────────────────
# Runs inside this web process (a daemon thread) — no extra container/cost. Keeps
# the persisted store fresh (quotes + sectors + targets) so the watchlist + the
# Builder candidate pool read current data without anyone clicking Refresh.
# Bootstraps on startup, then every 10 min during US market hours. Toggle off with
# MARKET_AUTOSYNC=0.
_market_autosync_state = {"last_sync": 0.0, "last_run": None, "runs": 0, "source": None}
_MARKET_SYNC_EVERY = 600        # 10 min


def _market_universe() -> list:
    """Default sync/scan universe: holdings + watchlist + saved reports (held
    first so they're never pushed out of the cap), deduped and capped."""
    held = _filter_scan_tickers(_held_tickers())
    watch = _filter_scan_tickers(_all_watchlist_tickers())
    reports = _filter_scan_tickers(_saved_report_tickers())
    seen, uni = set(), []
    for src in (held, watch, reports):
        for t in src:
            if t not in seen:
                seen.add(t)
                uni.append(t)
    return uni[:_OPTIONS_SCAN_CAP]


def _is_market_hours() -> bool:
    """Roughly US equity regular hours: Mon–Fri 09:30–16:00 America/New_York.
    Ignores market holidays (an extra free sync on a holiday is harmless)."""
    try:
        from zoneinfo import ZoneInfo
        et = datetime.now(ZoneInfo("America/New_York"))
    except Exception:
        return True   # if tz data is unavailable, don't block the refresh
    if et.weekday() >= 5:
        return False
    mins = et.hour * 60 + et.minute
    return (9 * 60 + 30) <= mins <= (16 * 60)


def _autosync_run(now: float):
    import market_data as _md
    universe = _market_universe()
    if not universe:
        return
    import uuid as _uuid
    job_id = "AUTOSYNC_" + _uuid.uuid4().hex[:8]
    _run_market_sync(job_id, universe)
    st = _market_autosync_state
    st["last_sync"] = now
    st["last_run"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    st["runs"] += 1
    st["source"] = _md.source_label()


def _market_autosync_loop():
    """Daemon loop. Bootstraps once on startup so the store is populated, then
    refreshes every _MARKET_SYNC_EVERY during market hours."""
    bootstrapped = False
    while True:
        try:
            time.sleep(60)
            if os.environ.get("MARKET_AUTOSYNC", "1") == "0":
                continue
            if not (_PSYCOPG2_OK and os.environ.get("DATABASE_URL")):
                continue
            # Idle gate: when nobody's used the app recently, do nothing — no
            # universe pull, no yfinance churn, no memory growth. The
            # bootstrap is deferred to the first activity too, so a deployed-but-
            # unopened instance stays at near-zero. Resumes within ≤60s of use.
            if not _app_active():
                continue
            now = time.time()
            if not bootstrapped:
                bootstrapped = True
                _autosync_run(now)   # populate on first use
                continue
            if not _is_market_hours():
                continue
            if (now - _market_autosync_state["last_sync"]) >= _MARKET_SYNC_EVERY:
                _autosync_run(now)
        except Exception as e:
            print(f"[market autosync] loop error: {e!s:.150}", flush=True)


if os.environ.get("MARKET_AUTOSYNC", "1") != "0":
    try:
        threading.Thread(target=_market_autosync_loop, daemon=True,
                         name="market-autosync").start()
        print("⚙ [market autosync] background refresher started", flush=True)
    except Exception as _e:
        print(f"[market autosync] failed to start: {_e!s:.150}", flush=True)


@app.get("/api/financials/metrics")
def financials_metrics_batch(request: Request, tickers: str = ""):
    """Last-FY revenue / NI / FCF + live market cap for Market Pulse rows."""
    claims = _claims_or_401(request)
    if claims.get("role") not in ("gp", "admin"):
        raise HTTPException(403, "GP only")
    raw = [t.strip().upper() for t in (tickers or "").split(",") if t.strip()]
    try:
        import research_comps as _rc
        rows = _rc.metrics_batch(raw)
    except Exception as e:
        print(f"[fin-metrics] {e!s:.160}", flush=True)
        rows = {}
    return {"ok": True, "metrics": rows, "count": len(rows)}


@app.get("/api/financials/coverage")
def financials_coverage(request: Request):
    """What's in the store: per-ticker period counts and date range."""
    claims = _claims_or_401(request)
    if claims.get("role") not in ("gp", "admin"):
        raise HTTPException(403, "GP only")
    _ensure_financials_table()
    try:
        with _fund_conn() as conn, conn.cursor(cursor_factory=_RealDictCursor) as cur:
            cur.execute("""
                SELECT ticker, max(entity_name) AS entity_name,
                       count(*) FILTER (WHERE period_type='quarter') AS quarters,
                       count(*) FILTER (WHERE period_type='annual')  AS annuals,
                       max(period_end) AS latest, min(period_end) AS earliest
                  FROM company_financials GROUP BY ticker ORDER BY ticker
            """)
            rows = cur.fetchall() or []
        return {"ok": True, "coverage": [{
            "ticker": r["ticker"], "entity_name": r.get("entity_name"),
            "quarters": int(r["quarters"] or 0), "annuals": int(r["annuals"] or 0),
            "latest": r["latest"].isoformat() if r.get("latest") else None,
            "earliest": r["earliest"].isoformat() if r.get("earliest") else None,
        } for r in rows]}
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)[:200]}, status_code=500)


@app.get("/api/financials/sheet-links")
def financials_sheet_links(request: Request, limit: int = 40):
    """Tickers with stored financials for the Value Line sheet link strip.
    Prefer followed (reports+watchlist), then rest of store. DB only.
    Registered before /api/financials/{ticker} so 'sheet-links' is not a ticker."""
    claims = _claims_or_401(request)
    if claims.get("role") not in ("gp", "admin"):
        raise HTTPException(403, "GP only")
    limit = max(5, min(int(limit or 40), 80))
    followed = set(_fin_followed_tickers())
    out = []
    try:
        with _fund_conn() as conn, conn.cursor(cursor_factory=_RealDictCursor) as cur:
            cur.execute("""
                SELECT ticker,
                       MAX(entity_name) AS entity_name,
                       MAX(period_end)  AS latest,
                       COUNT(*) FILTER (WHERE period_type='annual')  AS annuals,
                       COUNT(*) FILTER (WHERE period_type='quarter') AS quarters
                  FROM company_financials
                 GROUP BY ticker
            """)
            rows = cur.fetchall() or []
        def sort_key(r):
            t = (r.get("ticker") or "").upper()
            return (0 if t in followed else 1, t)
        for r in sorted(rows, key=sort_key)[:limit]:
            t = (r.get("ticker") or "").upper()
            out.append({
                "ticker": t,
                "name": r.get("entity_name") or t,
                "followed": t in followed,
                "annuals": int(r.get("annuals") or 0),
                "quarters": int(r.get("quarters") or 0),
                "latest": (r["latest"].isoformat() if hasattr(r.get("latest"), "isoformat")
                           else r.get("latest")),
            })
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)[:200]}, status_code=500)
    return {
        "ok": True,
        "links": out,
        "followed_count": sum(1 for x in out if x.get("followed")),
        "note": "Links open Value Line–style sheets from the free store. No LLM.",
    }


@app.get("/api/financials/screen")
def financials_screen(request: Request, period_type: str = "quarter",
                      metric: str = "", op: str = "", value: float = None,
                      order: str = "revenue", desc: bool = True, limit: int = 200):
    """Cross-company snapshot: the latest period per ticker (one row each),
    optionally filtered by a metric threshold and sorted. Use period_type=
    'quarter' (default) or 'annual'. Screening is limited to the metrics in this
    store — price-based ratios (P/E etc.) need the live market snapshot."""
    claims = _claims_or_401(request)
    if claims.get("role") not in ("gp", "admin"):
        raise HTTPException(403, "GP only")
    _ensure_financials_table()
    pt = period_type if period_type in ("quarter", "annual") else "quarter"
    valid_cols = set(_FIN_COLMAP.values())
    order_col = order if order in valid_cols else "revenue"
    try:
        with _fund_conn() as conn, conn.cursor(cursor_factory=_RealDictCursor) as cur:
            cur.execute(f"""
                SELECT DISTINCT ON (ticker) *
                  FROM company_financials WHERE period_type=%s
              ORDER BY ticker, period_end DESC
            """, [pt])
            rows = cur.fetchall() or []
        # Optional metric filter (applied in Python; the set is small — one row/name).
        if metric in valid_cols and op in ("gt", "lt", "gte", "lte") and value is not None:
            def keep(r):
                v = r.get(metric)
                if v is None:
                    return False
                v = float(v)
                return {"gt": v > value, "lt": v < value,
                        "gte": v >= value, "lte": v <= value}[op]
            rows = [r for r in rows if keep(r)]
        rows.sort(key=lambda r: (r.get(order_col) is not None, float(r.get(order_col) or 0)),
                  reverse=bool(desc))
        return {"ok": True, "period_type": pt, "count": len(rows[:limit]),
                "rows": rows[:max(1, min(int(limit or 200), 500))]}
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)[:200]}, status_code=500)


@app.get("/api/financials/{ticker}")
def financials_ticker(ticker: str, request: Request, period_type: str = "all"):
    """Per-company financial history (time series), newest period first."""
    claims = _claims_or_401(request)
    if claims.get("role") not in ("gp", "admin"):
        raise HTTPException(403, "GP only")
    _ensure_financials_table()
    try:
        tk = ticker.upper().strip()
        rows = _fin_rows_for_ticker(tk, period_type)
        qrow = next((r for r in rows if (r.get("period_type") or "") == "quarter"), None)
        latest = _fin_period_public(qrow or (rows[0] if rows else None))
        # Cache only. A live submissions.json pull (2.5s) was sitting behind
        # the dashboard on the one worker.
        pend = None
        try:
            if latest:
                pend = _fin_recent_earnings_8k(
                    tk, latest.get("period_end"), allow_network=False)
        except Exception:
            pend = None
        return {
            "ok": True,
            "ticker": tk,
            "entity_name": (rows[0].get("entity_name") if rows else None),
            "latest_period": latest,
            "earnings_8k_pending_10q": pend,
            "rows": rows,
        }
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)[:200]}, status_code=500)


@app.post("/api/financials/{ticker}/refresh")
def financials_ticker_refresh(ticker: str, request: Request, background_tasks: BackgroundTasks):
    """Force SEC refresh for one ticker into company_financials (GP only).

    Re-hits companyfacts history + latest Excel 10-K/10-Q. Use when a new
    10-Q just filed or the Financials tab looks stale. Runs in background;
    poll GET /api/financials/{ticker} for updated latest_period.
    """
    claims = _claims_or_401(request)
    if claims.get("role") not in ("gp", "admin"):
        raise HTTPException(403, "GP only")
    tk = (ticker or "").strip().upper()
    if not tk or not re.match(r"^[A-Z][A-Z0-9.\-]{0,11}$", tk):
        raise HTTPException(422, "Invalid ticker")
    try:
        if not analyst.get_sec_user_agent():
            raise ValueError("no UA")
    except Exception:
        raise HTTPException(400, "SEC_USER_AGENT not configured on server")

    job_id = "FIN1_" + tk + "_" + datetime.utcnow().strftime("%H%M%S")

    def _work():
        _fin_job_set(job_id, stage="syncing", status="running",
                     label=f"Refreshing {tk} from SEC…",
                     started_at=time.time(), total=1, done=0, stored=0,
                     universe="single")
        try:
            r = _sync_one_ticker_financials(tk, years_back=_FIN_OVERNIGHT_YEARS,
                                            skip_if_stored=False)
            _fin_job_set(
                job_id, stage="done", status="done",
                label=(f"✓ {tk}: +{r.get('stored') or 0} rows · "
                       f"excel_Q={r.get('excel_quarter_end') or '—'} · "
                       f"store={(r.get('latest_store') or {}).get('period_end') or '—'}"),
                done=1, stored=int(r.get("stored") or 0),
                result=r)
        except Exception as e:
            _fin_job_set(job_id, stage="error", status="error",
                         label=f"✗ {tk}: {e!s:.120}", done=1)

    background_tasks.add_task(_work)
    return {"ok": True, "job_id": job_id, "ticker": tk,
            "note": "SEC companyfacts + latest 10-K/10-Q Excel → company_financials"}


# ── Company dashboard (GuruFocus-style) — 100% persisted data, ZERO LLM ───────
# Everything below is arithmetic over company_financials (SEC XBRL), the
# market_quotes store (price), and analyst_reports (saved Grok/Claude targets).
# Rendering this page never spends a token; targets only change when the user
# re-runs a report through the normal Analyze flow.

_DASH_COE      = 0.09    # est. cost of equity (rf ~4.3% + ~4.7% ERP, no beta)
_DASH_COD_AT   = 0.043   # est. after-tax cost of debt (~5.5% × (1 − 21%))
_DASH_TAX      = 0.21    # corporate tax for NOPAT
_DASH_DISCOUNT = 0.10    # DCF discount rate
_DASH_TERM_G   = 0.03    # DCF terminal growth


def _dash_f(v):
    """NUMERIC/None → float/None."""
    try:
        return float(v) if v is not None else None
    except Exception:
        return None


def _dash_cagr(first, last, years):
    if not first or not last or first <= 0 or last <= 0 or years <= 0:
        return None
    try:
        return (last / first) ** (1.0 / years) - 1.0
    except Exception:
        return None


def _dash_clamp(x, lo=0.0, hi=100.0):
    return max(lo, min(hi, x))


def _dash_lin(v, zero_at, full_at):
    """Linear 0→100 score: v ≤ zero_at → 0, v ≥ full_at → 100."""
    if v is None:
        return None
    if full_at == zero_at:
        return None
    return _dash_clamp((v - zero_at) / (full_at - zero_at) * 100.0)


# ── Ranking cards (Financial Strength / Profitability / Value) ──────────────
# Two bar columns, both comparative — never absolute "good/ok/poor" guesses:
#   Rating      = own-history percentile (where today sits vs this co's ≤12 FYs)
#   Vs Industry = peer percentile among industry (else sector) store peers
# Industry bar is BLANK unless ≥3 peers have a real value for that metric.
# No fabricated industry medians. Pure SEC store + market_quotes + security_meta.

def _rk_pct_color(pct):
    """0–100 percentile → green / amber / red."""
    if pct is None:
        return None
    return "#16a34a" if pct >= 66 else "#eab308" if pct >= 33 else "#dc2626"


def _rk_percentile(current, vals, higher_better, min_n=3):
    """Percentile of `current` within `vals` (0–100). None if < min_n samples.
    higher_better=True → larger value ranks higher (margins, yields).
    higher_better=False → smaller is better (PE, leverage)."""
    nums = [x for x in (vals or []) if x is not None and isinstance(x, (int, float))]
    if current is None or not isinstance(current, (int, float)) or len(nums) < min_n:
        return None
    eps = max(1e-9, abs(current) * 1e-6)
    worse = tie = 0
    for x in nums:
        if abs(x - current) <= eps:
            tie += 1
        elif (x < current) if higher_better else (x > current):
            worse += 1
    pct = (worse + 0.5 * tie) / len(nums) * 100.0
    return round(pct)


def _rk_abs_strength_quality(name: str, value) -> float | None:
    """Absolute 0–1 quality floors for fortress balance sheets.

    Own-history percentiles alone punish mega-caps that moved from ~zero debt
    to modest leverage (META Cash-To-Debt hist 5% → Financial Strength 0/10)
    even when absolute leverage is still excellent. Used only for the /10
    rank; Rating bars stay pure history.
    """
    if value is None or not isinstance(value, (int, float)):
        return None
    v = float(value)
    n = (name or "").lower()
    # Higher-is-better
    if "cash-to-debt" in n or "cash_to_debt" in n:
        if v >= 5:   return 0.95
        if v >= 2:   return 0.88
        if v >= 1:   return 0.80
        if v >= 0.5: return 0.65
        if v >= 0.25: return 0.45
        return 0.20
    if "equity-to-asset" in n or "equity_to_asset" in n:
        if v >= 0.60: return 0.92
        if v >= 0.45: return 0.80
        if v >= 0.30: return 0.60
        if v >= 0.20: return 0.40
        return 0.20
    if "wacc vs roic" in n or "spread" in n:
        # ROIC − WACC (pp). Positive spread = value creation.
        if v >= 15:  return 0.95
        if v >= 8:   return 0.88
        if v >= 3:   return 0.75
        if v >= 0:   return 0.55
        if v >= -3:  return 0.35
        return 0.15
    # Lower-is-better leverage
    if "debt-to-equity" in n or "debt_to_equity" in n:
        if v <= 0.05: return 0.95
        if v <= 0.15: return 0.90
        if v <= 0.30: return 0.85
        if v <= 0.50: return 0.72
        if v <= 1.0:  return 0.55
        if v <= 1.5:  return 0.40
        if v <= 2.5:  return 0.25
        return 0.10
    if "debt-to-ebitda" in n or "debt_to_ebitda" in n:
        if v <= 0.25: return 0.95
        if v <= 0.75: return 0.88
        if v <= 1.5:  return 0.78
        if v <= 2.5:  return 0.60
        if v <= 3.5:  return 0.45
        if v <= 5.0:  return 0.30
        return 0.12
    return None


def _rk_row(name, value, fmt, higher_better, series=None, peer_vals=None, note=None,
            strength_blend: bool = False):
    """Build one metric row.
    hist_pct → Rating bar (own history only — blank if no multi-year series).
    ind_pct  → Vs Industry bar (peers only — blank if &lt;3 peers).
    quality  → 0–1 for card /10: prefer history, else industry (score only).
    strength_blend → for Financial Strength: quality = max(hist, industry,
      absolute fortress floor) so modest leverage after zero-debt years
      cannot zero the whole card.
    Never copy industry into hist_pct — that made Rating and Vs Industry identical.
    """
    hist_vals = [x for x in (series or []) if x is not None]
    # Own history: need ≥3 observations including current era
    hp = _rk_percentile(value, hist_vals, higher_better, min_n=3)
    # Industry: peers only, never invent a number
    ip = _rk_percentile(value, peer_vals, higher_better, min_n=3)
    # Card /10 may use industry when history missing (value multiples with only
    # current price). UI Rating bar uses hist_pct alone so bars never twin.
    if strength_blend:
        qs = []
        if hp is not None:
            qs.append(hp / 100.0)
        if ip is not None:
            qs.append(ip / 100.0)
        aq = _rk_abs_strength_quality(name, value)
        if aq is not None:
            qs.append(aq)
        q = max(qs) if qs else None
    else:
        q = (hp / 100.0) if hp is not None else ((ip / 100.0) if ip is not None else None)
    return {
        "name": name,
        "value": (round(value, 4) if isinstance(value, (int, float)) else value),
        "fmt": fmt,
        # Rating column = company history comparison ONLY
        "hist_pct": hp, "hist_color": _rk_pct_color(hp),
        # Vs Industry column (blank when no peer sample)
        "ind_pct": ip, "ind_color": _rk_pct_color(ip),
        # quality drives card rank /10 (may be industry when hist blank)
        "quality": q,
        "rating": _rk_pct_color(hp) or "#cbd5e1",
        "note": note,
        "higher_better": higher_better,
    }


def _rk_fin_snapshot(row, price=None):
    """Compute comparable metric dict from one annual financials row + optional price.
    Keys are stable so peer/subject can be compared field-for-field."""
    f = _dash_f
    if not row:
        return {}
    rev = f(row.get("revenue")); ni = f(row.get("net_income"))
    ebitda = f(row.get("ebitda")); opin = f(row.get("operating_income"))
    ocf = f(row.get("operating_cash_flow")); fcf = f(row.get("free_cash_flow"))
    gp = f(row.get("gross_profit"))
    eq = f(row.get("stockholders_equity")); ta = f(row.get("total_assets"))
    debt = _dash_debt_for_ratio(row)
    cash = _dash_cash_of(row)
    cash_n = cash if cash is not None else 0.0
    shares = f(row.get("shares_outstanding")) or f(row.get("diluted_shares"))
    eps = f(row.get("diluted_eps"))
    if eps is None and ni is not None and shares:
        eps = ni / shares
    def mgn(num, den):
        return (num / den * 100.0) if (num is not None and den not in (None, 0)) else None
    def ratio(a, b):
        return (a / b) if (a is not None and b not in (None, 0)) else None
    def margin_pct(stored, num, den):
        """Prefer num/den; else stored fraction (0.15) or already-percent (>2)."""
        m = mgn(num, den)
        if m is not None:
            return m
        if stored is None:
            return None
        return stored * 100.0 if abs(stored) <= 2 else stored
    # ROIC — book IC, else operating capital when equity/IC is negative
    roic, _ = _dash_roic_of(row)
    roce = None
    den = (eq or 0.0) + (debt or 0.0)
    if opin is not None and den > 0:
        roce = opin / den * 100.0
    # cash-to-debt: zero debt is fortress (denom floor 1, cap 10×)
    c2d = _dash_cash_to_debt(cash_n if cash is not None else None, debt)
    mktcap = (price * shares) if (price and shares) else None
    ev = (mktcap + (debt or 0.0) - cash_n) if mktcap is not None else None
    pe = ratio(price, eps) if (price and eps and eps > 0) else None
    bvps = ratio(eq, shares)
    pb = ratio(price, bvps) if (price and bvps and bvps > 0) else None
    return {
        "cash_to_debt": c2d,
        "equity_to_asset": ratio(eq, ta),
        "debt_to_equity": _dash_leverage_ratio(debt, eq),
        "debt_to_ebitda": _dash_leverage_ratio(debt, ebitda),
        "gross_margin": margin_pct(f(row.get("gross_margin")), gp, rev),
        "operating_margin": mgn(opin, rev),
        "net_margin": mgn(ni, rev),
        "ebitda_margin": mgn(ebitda, rev),
        "fcf_margin": mgn(fcf, rev),
        "ocf_margin": mgn(ocf, rev),
        "roe": mgn(ni, eq),
        "roa": mgn(ni, ta),
        "roic": roic,
        "roce": roce,
        "pe": pe if (pe is not None and pe > 0) else None,
        "pb": pb if (pb is not None and pb > 0) else None,
        "ps": ratio(mktcap, rev) if (mktcap and rev and rev > 0) else None,
        "p_fcf": ratio(mktcap, fcf) if (mktcap and fcf and fcf > 0) else None,
        "p_ocf": ratio(mktcap, ocf) if (mktcap and ocf and ocf > 0) else None,
        "ev_ebit": ratio(ev, opin) if (ev is not None and opin and opin > 0) else None,
        "ev_ebitda": ratio(ev, ebitda) if (ev is not None and ebitda and ebitda > 0) else None,
        "ev_rev": ratio(ev, rev) if (ev is not None and rev and rev > 0) else None,
        "ev_fcf": ratio(ev, fcf) if (ev is not None and fcf and fcf > 0) else None,
        "earnings_yield": (opin / ev * 100.0) if (opin is not None and ev and ev > 0) else None,
        "fcf_yield": (fcf / mktcap * 100.0) if (fcf is not None and mktcap and mktcap > 0) else None,
    }


def _rk_margin_series(annuals, num_k, den_k):
    f = _dash_f
    out = []
    for r in annuals:
        num, den = f(r.get(num_k)), f(r.get(den_k))
        out.append((num / den * 100.0) if (num is not None and den not in (None, 0)) else None)
    return out


def _industry_peer_snapshots(tk: str, limit: int = 40) -> tuple[list, str | None]:
    """Latest-FY metric snapshots for sell-side-style industry peers in the store.

    Uses peer_comps (industry group + size) so rank cards are not polluted by
    unrelated same-sector names. Returns (snapshots, scope_label)."""
    try:
        meta = _db_meta([tk]).get(tk) or {}
        industry = (meta.get("industry") or "").strip() or None
        sector = (meta.get("sector") or "").strip() or None
        if not industry and not sector:
            return [], None

        # Subject market cap for size banding
        subj_mcap = None
        try:
            with _fund_conn() as conn, conn.cursor(cursor_factory=_RealDictCursor) as cur:
                cur.execute("""
                    SELECT DISTINCT ON (ticker)
                           shares_outstanding, diluted_shares
                      FROM company_financials
                     WHERE ticker=%s AND period_type='annual'
                     ORDER BY ticker, period_end DESC
                """, (tk,))
                fr = cur.fetchone() or {}
            px = _dash_f((_db_quotes([tk]).get(tk) or {}).get("price"))
            sh = _dash_f(fr.get("shares_outstanding")) or _dash_f(fr.get("diluted_shares"))
            if px and sh:
                subj_mcap = px * sh
        except Exception:
            pass

        # Pull a wide candidate pool from store (industry + sector), then rank
        with _fund_conn() as conn, conn.cursor(cursor_factory=_RealDictCursor) as cur:
            cand_rows = []
            if industry:
                cur.execute("""SELECT symbol, name, sector, industry FROM security_meta
                                WHERE industry=%s AND symbol<>%s LIMIT 80""",
                            (industry, tk))
                cand_rows.extend(cur.fetchall() or [])
            if sector:
                cur.execute("""SELECT symbol, name, sector, industry FROM security_meta
                                WHERE sector=%s AND symbol<>%s LIMIT 120""",
                            (sector, tk))
                seen = {r["symbol"].upper() for r in cand_rows if r.get("symbol")}
                for r in (cur.fetchall() or []):
                    s = (r.get("symbol") or "").upper()
                    if s and s not in seen:
                        cand_rows.append(r)
                        seen.add(s)

            # Market caps for candidates from latest financials + quotes
            cand_syms = list({(r.get("symbol") or "").upper()
                              for r in cand_rows if r.get("symbol")})
            # Always include curated peer_comps names so sell-side groups win
            try:
                from peer_comps import resolve_peer_tickers
                seed = resolve_peer_tickers(
                    tk, sector=sector, industry=industry,
                    subject_mcap=subj_mcap, limit=20,
                )
                for p in (seed.get("peers") or []):
                    if p not in cand_syms:
                        cand_syms.append(p)
            except Exception:
                pass

            if not cand_syms:
                return [], None

            cur.execute("""
                SELECT DISTINCT ON (ticker)
                       ticker, shares_outstanding, diluted_shares, revenue,
                       net_income, ebitda, operating_income, free_cash_flow,
                       diluted_eps, total_debt, long_term_debt, short_term_debt,
                       cash, short_term_investments, stockholders_equity,
                       total_assets, gross_profit, gross_margin, net_margin,
                       operating_cash_flow, period_end, entity_name
                  FROM company_financials
                 WHERE ticker = ANY(%s) AND period_type='annual'
                 ORDER BY ticker, period_end DESC
            """, (cand_syms,))
            fins = {r["ticker"].upper(): r for r in (cur.fetchall() or [])}

        # Store only. A live Yahoo cascade here was 17–23s on the dashboard.
        quotes = _db_quotes(list(fins.keys()) + [tk]) or {}
        # Build candidate_meta with mcaps for scoring
        cand_meta = []
        for r in cand_rows:
            s = (r.get("symbol") or "").upper()
            fin = fins.get(s) or {}
            px = _dash_f((quotes.get(s) or {}).get("price"))
            sh = _dash_f(fin.get("shares_outstanding")) or _dash_f(fin.get("diluted_shares"))
            mcap = (px * sh) if (px and sh) else None
            cand_meta.append({
                "symbol": s, "sector": r.get("sector"), "industry": r.get("industry"),
                "market_cap": mcap,
            })
        # Also attach mcaps for curated-only names
        have = {c["symbol"] for c in cand_meta}
        for s in cand_syms:
            if s in have:
                continue
            fin = fins.get(s) or {}
            px = _dash_f((quotes.get(s) or {}).get("price"))
            sh = _dash_f(fin.get("shares_outstanding")) or _dash_f(fin.get("diluted_shares"))
            mcap = (px * sh) if (px and sh) else None
            # Prefer industry of subject for curated inserts
            cand_meta.append({
                "symbol": s, "sector": sector, "industry": industry,
                "market_cap": mcap,
            })

        try:
            from peer_comps import resolve_peer_tickers
            resolved = resolve_peer_tickers(
                tk, sector=sector, industry=industry,
                subject_mcap=subj_mcap, candidate_meta=cand_meta,
                limit=min(limit, 24),
            )
            peers = list(resolved.get("peers") or [])
            scope = "industry" if resolved.get("method") in (
                "industry_group", "industry_store") else "sector"
        except Exception:
            peers = [c["symbol"] for c in cand_meta if c.get("industry") == industry][:limit]
            scope = "industry" if peers else "sector"

        snaps = []
        for t in peers:
            fin = fins.get(t)
            if not fin:
                continue
            px = _dash_f((quotes.get(t) or {}).get("price"))
            snaps.append(_rk_fin_snapshot(fin, px))
        return snaps, scope
    except Exception as e:
        print(f"[fin-dash] industry peer snaps failed {tk}: {e!s:.140}", flush=True)
        return [], None


def _build_rank_cards(annuals, price, anchor_map, growth_pct, ticker=None):
    """Three ranking cards from ≤12 FY annual history + current store price.
    Rating bar = own-history percentile. Vs Industry = peer percentile (≥3 peers).
    Card rank /10 = mean of available Rating percentiles (history first)."""
    if not annuals:
        return None
    f = _dash_f
    L = annuals[-1]
    peer_snaps, peer_scope = _industry_peer_snapshots(ticker) if ticker else ([], None)

    def peers_of(key):
        return [s.get(key) for s in peer_snaps if s.get(key) is not None]

    def g(r, k):
        return f(r.get(k))

    def ratio(a, b):
        return (a / b) if (a is not None and b not in (None, 0)) else None

    def pv(x):
        return x if (x is not None and x > 0) else None

    def debt_of(r):
        return _dash_debt_for_ratio(r)

    def cash_of(r):
        return _dash_cash_of(r)

    def roic_of(r):
        v, _ = _dash_roic_of(r)
        return v

    def roce_of(r):
        op = g(r, "operating_income")
        den = (g(r, "stockholders_equity") or 0.0) + (debt_of(r) or 0.0)
        return (op / den * 100.0) if (op is not None and den > 0) else None

    rev = g(L, "revenue"); ni = g(L, "net_income"); ebitda = g(L, "ebitda")
    opin = g(L, "operating_income")
    ocf = g(L, "operating_cash_flow"); fcf = g(L, "free_cash_flow")
    cash = cash_of(L); cash_n = cash if cash is not None else 0.0
    debt = debt_of(L)
    eq = g(L, "stockholders_equity"); ta = g(L, "total_assets")
    shares = g(L, "shares_outstanding") or g(L, "diluted_shares")
    eps = g(L, "diluted_eps")
    if eps is None and ni is not None and shares:
        eps = ni / shares
    bvps = (eq / shares) if (eq is not None and shares) else None
    mktcap = (price * shares) if (price and shares) else None
    ev = (mktcap + (debt or 0.0) - cash_n) if mktcap is not None else None

    roic_series = [roic_of(r) for r in annuals]
    roic_latest = roic_series[-1] if roic_series else None
    wacc_latest = None
    if eq and eq > 0:
        d = max(debt or 0.0, 0.0)
        wacc_latest = (eq * _DASH_COE + d * _DASH_COD_AT) / (eq + d) * 100.0

    # ── Financial Strength ──
    # Zero / untagged debt is a strength: show the ratios (not blank). Cash-to-
    # debt uses a 1-unit denom floor then caps at 10×. History still skips
    # synthetic 10× years so a later modest-leverage year (META) is not a
    # 5th-percentile collapse.
    c2d = _dash_cash_to_debt(cash_n if cash is not None else None, debt)
    cash_series = []
    for r in annuals:
        d = debt_of(r)
        c = cash_of(r)
        if d is None:
            cash_series.append(None)
        elif d == 0:
            cash_series.append(None)
        else:
            cash_series.append(((c or 0.0) / d))
    e2a_series = [ratio(g(r, "stockholders_equity"), g(r, "total_assets")) for r in annuals]
    d2e_series = [_dash_leverage_ratio(debt_of(r), g(r, "stockholders_equity")) for r in annuals]
    d2eb_series = [_dash_leverage_ratio(debt_of(r), g(r, "ebitda")) for r in annuals]
    spread = (roic_latest - wacc_latest) if (roic_latest is not None and wacc_latest is not None) else None
    # WACC–ROIC spread has no clean industry peer field; history only if we can.
    # strength_blend: /10 uses max(history, industry, absolute fortress floor).
    zero_debt = debt is not None and debt <= 0
    c2d_note = ("No interest-bearing debt — cash/debt uses a 1-unit floor, "
                "capped at 10× (fortress)" if zero_debt and c2d is not None else None)
    d2e = _dash_leverage_ratio(debt, eq)
    d2eb = _dash_leverage_ratio(debt, ebitda)
    fs = [
        _rk_row("Cash-To-Debt", c2d, ("x_ge" if zero_debt and c2d is not None else "x"), True,
                cash_series, peers_of("cash_to_debt"),
                c2d_note, strength_blend=True),
        _rk_row("Equity-to-Asset", ratio(eq, ta), "x", True, e2a_series, peers_of("equity_to_asset"),
                strength_blend=True),
        _rk_row("Debt-to-Equity", d2e, "x", False, d2e_series, peers_of("debt_to_equity"),
                ("No debt → 0× leverage (strength)" if zero_debt and d2e is not None else None),
                strength_blend=True),
        _rk_row("Debt-to-EBITDA", d2eb, "x", False, d2eb_series, peers_of("debt_to_ebitda"),
                ("No debt → 0× leverage (strength)" if zero_debt and d2eb is not None else None),
                strength_blend=True),
        _rk_row("WACC vs ROIC", spread, "spread", True, None, None,
                (f"ROIC {roic_latest:.1f}% − WACC {wacc_latest:.1f}% (est.)"
                 if spread is not None else None),
                strength_blend=True),
    ]

    # ── Profitability Rank ──
    ni_hist = [x for x in [g(r, "net_income") for r in annuals][-10:] if x is not None]
    yrs_prof = sum(1 for x in ni_hist if x > 0) if ni_hist else None
    yrs_tot = len(ni_hist)
    roiic = None
    if len(annuals) >= 4:
        def nopat(r):
            op = g(r, "operating_income")
            return op * (1 - _DASH_TAX) if op is not None else None
        def invested(r):
            e = g(r, "stockholders_equity")
            c = cash_of(r) or 0.0
            return ((debt_of(r) or 0.0) + (e or 0.0) - c) if e is not None else None
        n2, n1 = nopat(L), nopat(annuals[-4])
        i2, i1 = invested(L), invested(annuals[-4])
        if None not in (n1, n2, i1, i2) and (i2 - i1) != 0:
            roiic = (n2 - n1) / (i2 - i1) * 100.0
    gm_series = _rk_margin_series(annuals, "gross_profit", "revenue")
    # fill from stored gross_margin fraction if gross_profit missing
    for i, r in enumerate(annuals):
        if gm_series[i] is None:
            gm = g(r, "gross_margin")
            if gm is not None:
                gm_series[i] = gm * 100.0 if abs(gm) <= 2 else gm
    om_series = _rk_margin_series(annuals, "operating_income", "revenue")
    nm_series = _rk_margin_series(annuals, "net_income", "revenue")
    em_series = _rk_margin_series(annuals, "ebitda", "revenue")
    fm_series = _rk_margin_series(annuals, "free_cash_flow", "revenue")
    ocm_series = _rk_margin_series(annuals, "operating_cash_flow", "revenue")
    roe_series = _rk_margin_series(annuals, "net_income", "stockholders_equity")
    roa_series = _rk_margin_series(annuals, "net_income", "total_assets")
    roce_series = [roce_of(r) for r in annuals]
    moat = None
    rv = [x for x in roic_series if x is not None]
    if rv:
        moat = round(min(10.0, 6 * (sum(1 for x in rv if x > 12) / len(rv))
                         + 4 * min(1.0, (gm_series[-1] or 0) / 60)))
    prof = [
        _rk_row("Gross Margin %", gm_series[-1] if gm_series else None, "pct", True,
                gm_series, peers_of("gross_margin")),
        _rk_row("Operating Margin %", om_series[-1] if om_series else None, "pct", True,
                om_series, peers_of("operating_margin")),
        _rk_row("Net Margin %", nm_series[-1] if nm_series else None, "pct", True,
                nm_series, peers_of("net_margin")),
        _rk_row("EBITDA Margin %", em_series[-1] if em_series else None, "pct", True,
                em_series, peers_of("ebitda_margin")),
        _rk_row("FCF Margin %", fm_series[-1] if fm_series else None, "pct", True,
                fm_series, peers_of("fcf_margin")),
        _rk_row("OCF Margin %", ocm_series[-1] if ocm_series else None, "pct", True,
                ocm_series, peers_of("ocf_margin")),
        _rk_row("ROE %", roe_series[-1] if roe_series else None, "pct", True,
                roe_series, peers_of("roe")),
        _rk_row("ROA %", roa_series[-1] if roa_series else None, "pct", True,
                roa_series, peers_of("roa")),
        _rk_row("ROIC %", roic_latest, "pct", True, roic_series, peers_of("roic")),
        _rk_row("3-Year ROIIC %", roiic, "pct", True, None, None,
                "Incremental NOPAT / incremental invested capital, 3-yr — no peer series"),
        _rk_row("ROCE %", roce_of(L), "pct", True, roce_series, peers_of("roce")),
        _rk_row("Years of Profitability (10y)",
                (float(yrs_prof) if yrs_prof is not None else None), "int", True, None, None,
                (f"{yrs_prof}/{yrs_tot} years positive NI — company-only metric"
                 if yrs_prof is not None else None)),
        _rk_row("Moat Score", (float(moat) if moat is not None else None), "score10", True,
                None, None, "0–10 DGA proxy (ROIC durability + GM) — company-only"),
    ]

    # ── DGA Value Rank ── lower multiple = better, higher yield = better
    # History for trading multiples needs multi-year prices — we only have the
    # current store price, so Rating (history) stays blank for most multiples.
    # Vs Industry uses peer multiples when ≥3 peers have prices + financials.
    am = anchor_map or {}
    pe = pv(ratio(price, eps))
    eps_hist = [x for x in [g(r, "diluted_eps") for r in annuals][-10:] if x is not None and x > 0]
    shiller = pv(ratio(price, (sum(eps_hist) / len(eps_hist)) if eps_hist else None))
    peg = pv(ratio(pe, growth_pct)) if (pe and growth_pct and growth_pct > 0) else None
    da = g(L, "dep_amort"); capex_raw = g(L, "capex")
    owner_earn = None
    if ni is not None and capex_raw is not None:
        owner_earn = ni + (da or 0.0) - abs(capex_raw)
    val = [
        _rk_row("PE Ratio", pe, "x", False, None, peers_of("pe"),
                "Price / diluted EPS — Rating blank (no multi-year price history)"),
        _rk_row("Shiller PE", shiller, "x", False, None, None,
                "Price / 10y avg positive EPS — company-only construct"),
        _rk_row("Price-to-Owner-Earnings", pv(ratio(mktcap, owner_earn)), "x", False, None, None,
                "Mkt cap / (NI + D&A − CapEx)"),
        _rk_row("PEG Ratio", peg, "x", False, None, None,
                "PE / rev (or NI) CAGR % — company-only"),
        _rk_row("PS Ratio", pv(ratio(mktcap, rev)), "x", False, None, peers_of("ps")),
        _rk_row("PB Ratio", pv(ratio(price, bvps)), "x", False, None, peers_of("pb")),
        _rk_row("Price-to-Free-Cash-Flow", pv(ratio(mktcap, fcf)), "x", False, None, peers_of("p_fcf")),
        _rk_row("Price-to-Operating-Cash-Flow", pv(ratio(mktcap, ocf)), "x", False, None, peers_of("p_ocf")),
        _rk_row("EV-to-EBIT", pv(ratio(ev, opin)), "x", False, None, peers_of("ev_ebit")),
        _rk_row("EV-to-EBITDA", pv(ratio(ev, ebitda)), "x", False, None, peers_of("ev_ebitda")),
        _rk_row("EV-to-Revenue", pv(ratio(ev, rev)), "x", False, None, peers_of("ev_rev")),
        _rk_row("EV-to-FCF", pv(ratio(ev, fcf)), "x", False, None, peers_of("ev_fcf")),
        _rk_row("Price-to-DGA-Value",
                pv(ratio(price, am.get("DGA Value (mean of targets)"))), "x", False, None, None),
        _rk_row("Price-to-DCF (Earnings)",
                pv(ratio(price, am.get("Earnings Power Value"))), "x", False, None, None),
        _rk_row("Price-to-DCF (FCF)",
                pv(ratio(price, am.get("DCF (FCF, 10% disc.)"))), "x", False, None, None),
        _rk_row("Price-to-Peter-Lynch-Value",
                pv(ratio(price, am.get("Peter Lynch Value"))), "x", False, None, None),
        _rk_row("Price-to-Graham-Number",
                pv(ratio(price, am.get("Graham Number"))), "x", False, None, None),
        _rk_row("Earnings Yield (Greenblatt) %",
                (opin / ev * 100.0) if (opin is not None and ev and ev > 0) else None,
                "pct", True, None, peers_of("earnings_yield")),
        _rk_row("FCF Yield %",
                (fcf / mktcap * 100.0) if (fcf is not None and mktcap and mktcap > 0) else None,
                "pct", True, None, peers_of("fcf_yield")),
    ]

    def card(title, rows):
        rows = [r for r in rows if r["value"] is not None]
        # Prefer history-based quality for the /10; fall back to industry scores
        qs = [r["quality"] for r in rows if r.get("quality") is not None]
        rank = round(10 * sum(qs) / len(qs)) if qs else None
        return {"title": title, "rank": rank, "metrics": rows,
                "peer_scope": peer_scope,
                "peer_count": len(peer_snaps)}

    return {"financial_strength": card("Financial Strength", fs),
            "profitability":      card("Profitability Rank", prof),
            "value":              card("DGA Value Rank", val),
            "peer_scope": peer_scope,
            "peer_count": len(peer_snaps)}


_CASH_TO_DEBT_CAP = 10.0  # fortress ceiling when debt is 0 (÷0 would be inf)


def _dash_leases_of(r) -> float | None:
    """ASC 842 operating/finance lease PV. None when untagged."""
    ll = _dash_f((r or {}).get("lease_liability"))
    cur = _dash_f((r or {}).get("lease_liability_current"))
    ncur = _dash_f((r or {}).get("lease_liability_noncurrent"))
    if cur is not None or ncur is not None:
        return (cur or 0.0) + (ncur or 0.0)
    return ll


def _dash_borrowings_of(r) -> float | None:
    """Interest-bearing notes/revolver only (not leases)."""
    ltd = _dash_f((r or {}).get("long_term_debt"))
    std = _dash_f((r or {}).get("short_term_debt"))
    if ltd is None and std is None:
        return None
    return (ltd or 0.0) + (std or 0.0)


def _dash_debt_of(r) -> float | None:
    """Gross debt for EV: borrowings + lease liabilities.

    Prefer stored total_debt (notes+leases). Do not treat missing as 0 on charts.
    """
    td = _dash_f((r or {}).get("total_debt"))
    notes = _dash_borrowings_of(r)
    leases = _dash_leases_of(r)
    if notes is not None or leases is not None:
        summed = (notes or 0.0) + (leases or 0.0)
        if td is None or td == 0:
            return summed
        return td
    if td is not None:
        return td
    return None


def _dash_debt_for_ratio(r) -> float | None:
    """Debt for leverage ratios and Financial Strength.

    Untagged debt on an otherwise complete balance sheet (CPRT annuals: assets
    and equity present, every debt column NULL) means no interest-bearing debt
    — treat as 0 so the strength card is not blank. Charts still use
    ``_dash_debt_of`` and stay None.
    """
    d = _dash_debt_of(r)
    if d is not None:
        return max(float(d), 0.0)
    if (_dash_f((r or {}).get("total_assets")) is None
            and _dash_f((r or {}).get("stockholders_equity")) is None):
        return None
    return 0.0


def _dash_cash_to_debt(cash, debt) -> float | None:
    """Cash / debt. Zero debt uses a 1-unit denominator (ticket
    SUP_20260827_3c8bf016) then caps at 10× so we don't print cash-in-dollars
    as a multiple. That 10× is fortress / max strength."""
    if cash is None or debt is None:
        return None
    c = float(cash)
    d = float(debt)
    if d <= 0:
        d = 1.0
        raw = c / d
        return min(raw, _CASH_TO_DEBT_CAP) if c > 0 else None
    return c / d


def _dash_leverage_ratio(debt, den) -> float | None:
    """Debt / x. Zero known debt is 0× leverage (a strength), even if the
    denominator is missing — not NaN and not skipped."""
    if debt is None:
        return None
    d = float(debt)
    if d <= 0:
        return 0.0
    if den in (None, 0):
        return None
    try:
        return d / float(den)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _dash_cash_of(r) -> float | None:
    c = _dash_f((r or {}).get("cash"))
    sti = _dash_f((r or {}).get("short_term_investments"))
    if c is None and sti is None:
        return None
    return (c or 0.0) + (sti or 0.0)


def _dash_invested_capital(r) -> tuple[float | None, str]:
    """Book IC = debt + equity − cash.

    Buyback names (BKNG, AZO, …) often have negative book equity, so book IC
    is ≤ 0 and ROIC used to go blank. Fall back to operating capital =
    total assets − cash so FY columns and the DGA score still have a number.
    """
    eq = _dash_f((r or {}).get("stockholders_equity"))
    if eq is None:
        return None, "no_equity"
    cash = _dash_cash_of(r) or 0.0
    debt = _dash_debt_of(r) or 0.0
    ic = debt + eq - cash
    if ic > 0:
        return ic, "book"
    ta = _dash_f((r or {}).get("total_assets"))
    if ta is not None and (ta - cash) > 0:
        return ta - cash, "operating"
    return None, "none"


def _dash_roic_of(r, *, quarterly: bool = False) -> tuple[float | None, str]:
    opin = _dash_f((r or {}).get("operating_income"))
    if opin is None:
        return None, "no_ebit"
    ic, method = _dash_invested_capital(r)
    if not ic:
        return None, method
    nopat = opin * (1.0 - _DASH_TAX) * (4.0 if quarterly else 1.0)
    return nopat / ic * 100.0, method


_DGA_SCORE_WEIGHTS = {
    "profitability": 0.30,
    "growth": 0.25,
    "financial_strength": 0.20,
    "predictability": 0.15,
    "value": 0.10,
}
# Negative book equity (buybacks: BKNG, AZO, …) is never a quality signal.
# Do not drop ROE and let NM+ROIC average to 100. Do not allow growth = 100.
_NEG_EQ_PROFIT_CAP = 70
_NEG_EQ_GROWTH_CAP = 75


def _dga_score_from_annuals(annuals: list,
                            price=None,
                            dga_value=None) -> dict:
    """DGA Score 0–100 from annual financials (same formula as the dashboard).

    Components: profitability 30%, growth 25%, financial strength 20%,
    predictability 15%, value 10% (value only when a DGA target exists).
    Missing components are dropped and remaining weights renormalized.
    """
    empty = {
        "total": None,
        "components": {
            "profitability": None, "growth": None, "financial_strength": None,
            "predictability": None, "value": None,
        },
        "weights": dict(_DGA_SCORE_WEIGHTS),
        "g_rev": None, "g_ni": None, "g_cf": None, "l_roic": None,
        "n_op": 0, "n_rev": 0, "revenue": None, "fy": None,
    }
    if not annuals:
        return empty

    def _col(rs, k):
        return [_dash_f(x.get(k)) for x in rs]

    a_rev = _col(annuals, "revenue")
    a_ni = _col(annuals, "net_income")
    a_fcf = _col(annuals, "free_cash_flow")
    last = annuals[-1] if annuals else {}
    l_nm = _dash_f(last.get("net_margin"))
    if l_nm is None:
        _lr = _dash_f(last.get("revenue"))
        _ln = _dash_f(last.get("net_income"))
        if _lr not in (None, 0) and _ln is not None:
            l_nm = _ln / _lr
    if l_nm is not None and abs(l_nm) > 2:
        l_nm = l_nm / 100.0
    l_eq = _dash_f(last.get("stockholders_equity"))
    l_ni = _dash_f(last.get("net_income"))
    l_opin = _dash_f(last.get("operating_income"))
    l_cash = _dash_cash_of(last) or 0.0
    l_debt = _dash_debt_for_ratio(last)
    l_debt_for_score = l_debt if l_debt is not None else 0.0
    l_fcf = _dash_f(last.get("free_cash_flow"))

    l_roic, roic_method = _dash_roic_of(last)
    neg_eq = l_eq is not None and l_eq <= 0
    if l_ni is not None and l_eq and l_eq > 0:
        l_roe = l_ni / l_eq * 100
    elif neg_eq:
        l_roe = 0.0  # not a quality ROE; include as 0 so NM+ROIC cannot print 100
    else:
        l_roe = None
    l_ta = _dash_f(last.get("total_assets"))
    l_roa = (l_ni / l_ta * 100) if (l_ni is not None and l_ta and l_ta > 0) else None
    p_named = [
        ("Net margin", l_nm * 100 if l_nm is not None else None,
         _dash_lin(l_nm, 0, 0.20), "cap 20% net margin → 100"),
        ("ROIC", l_roic, _dash_lin(l_roic, 0, 18),
         ("NOPAT / (assets − cash); book equity negative"
          if roic_method == "operating"
          else "NOPAT / (debt + equity − cash); cap 18% → 100")),
        ("ROE", l_roe, (0.0 if neg_eq else _dash_lin(l_roe, 0, 22)),
         (f"book equity {l_eq/1e9:.1f}B ≤ 0 — scores 0, not omitted"
          if neg_eq else "cap 22% ROE → 100")),
    ]
    if l_roic is None and l_roa is not None:
        p_named.append(("ROA (ROIC proxy)", l_roa, _dash_lin(l_roa, 0, 12),
                         "ROIC blank; ROA used so missing capital does not inflate"))
    p_parts = [s for _, _, s, _ in p_named if s is not None]
    profitability = round(sum(p_parts) / len(p_parts)) if p_parts else None
    if neg_eq and profitability is not None and profitability > _NEG_EQ_PROFIT_CAP:
        profitability = _NEG_EQ_PROFIT_CAP
        p_named.append((
            "Negative-equity cap", None, float(_NEG_EQ_PROFIT_CAP),
            f"Profitability capped at {_NEG_EQ_PROFIT_CAP} — negative book is never elite",
        ))

    def _cagr5(vals):
        vv = [v for v in vals if v is not None]
        if len(vv) < 3:
            return None
        n = min(6, len(vv))
        return _dash_cagr(vv[-n], vv[-1], n - 1)

    g_rev = _cagr5(a_rev)
    g_ni = _cagr5(a_ni)
    g_cf = _cagr5(a_fcf) if any(v for v in a_fcf if v and v > 0) else g_ni
    g_named = [
        ("Revenue CAGR", (g_rev * 100 if g_rev is not None else None),
         _dash_lin(g_rev, 0, 0.15), "cap 15% CAGR → 100"),
        ("FCF/NI CAGR", (g_cf * 100 if g_cf is not None else None),
         _dash_lin(g_cf, 0, 0.15), "cap 15% CAGR → 100"),
    ]
    g_parts = [s for _, _, s, _ in g_named if s is not None]
    growth = round(sum(g_parts) / len(g_parts)) if g_parts else None
    if neg_eq and growth is not None and growth > _NEG_EQ_GROWTH_CAP:
        growth = _NEG_EQ_GROWTH_CAP
        g_named.append((
            "Negative-equity cap", None, float(_NEG_EQ_GROWTH_CAP),
            f"Growth capped at {_NEG_EQ_GROWTH_CAP} — buybacks that hollow the book are not a 100 growth score",
        ))

    fs_named = []
    if l_debt is None:
        pass
    elif l_debt_for_score == 0:
        fs_named.append((
            "Net cash / no debt", None, 100.0,
            "zero or untagged debt on a complete BS → 100 (fortress, not blank)",
        ))
    else:
        fs_named.append((
            "Cash / debt",
            (l_cash / l_debt_for_score if l_debt_for_score else None),
            _dash_lin(l_cash / l_debt_for_score, 0, 1.0) or 0,
            "cap 1.0× cash/debt → 100",
        ))
        if l_eq is None:
            pass
        elif l_eq <= 0:
            fs_named.append((
                "Debt / equity",
                None, 0.0,
                f"Book equity {l_eq/1e9:.1f}B is negative (buybacks) — no cushion, scores 0",
            ))
        else:
            fs_named.append((
                "Debt / equity",
                l_debt_for_score / l_eq,
                _dash_lin(2.0 - (l_debt_for_score / l_eq), 0, 2.0) or 0,
                "lower leverage is better; 0 debt/equity → 100",
            ))
        if l_fcf is not None:
            fs_named.append((
                "FCF / debt",
                l_fcf / l_debt_for_score,
                _dash_lin(l_fcf / l_debt_for_score, 0, 0.5) or 0,
                "cap 0.5× FCF/debt → 100",
            ))
    fs_parts = [s for _, _, s, _ in fs_named if s is not None]
    financial_strength = round(sum(fs_parts) / len(fs_parts)) if fs_parts else None

    ni_hist = [v for v in a_ni if v is not None][-10:]
    rev_hist = [v for v in a_rev if v is not None][-10:]
    pred_named = []
    if len(ni_hist) >= 3:
        pred_named.append((
            "Profitable years",
            sum(1 for v in ni_hist if v > 0) / len(ni_hist) * 100,
            sum(1 for v in ni_hist if v > 0) / len(ni_hist) * 100,
            f"{sum(1 for v in ni_hist if v > 0)}/{len(ni_hist)} years with +NI",
        ))
    if len(rev_hist) >= 4:
        ups = sum(1 for i in range(1, len(rev_hist)) if rev_hist[i] >= rev_hist[i - 1])
        pred_named.append((
            "Revenue up-years",
            ups / (len(rev_hist) - 1) * 100,
            ups / (len(rev_hist) - 1) * 100,
            f"{ups}/{len(rev_hist) - 1} YoY revenue increases",
        ))
    pred_parts = [s for _, _, s, _ in pred_named if s is not None]
    predictability = round(sum(pred_parts) / len(pred_parts)) if pred_parts else None

    value_score = None
    value_note = "No saved Grok, Claude, or Astra target — value dropped, other weights scaled"
    try:
        px = float(price) if price is not None else None
        dv = float(dga_value) if dga_value is not None else None
    except (TypeError, ValueError):
        px, dv = None, None
    if dv and px and px > 0:
        upside = dv / px - 1.0
        value_score = round(_dash_clamp(50 + upside * 100, 0, 100))
        value_note = (
            f"Target ${dv:,.0f} vs price ${px:,.0f} ({upside*100:+.1f}%); "
            "50 + upside×100, clamped 0–100"
        )

    comps = {
        "profitability": profitability,
        "growth": growth,
        "financial_strength": financial_strength,
        "predictability": predictability,
        "value": value_score,
    }
    weights = dict(_DGA_SCORE_WEIGHTS)
    avail = {k: v for k, v in comps.items() if v is not None}
    dga_score = (round(sum(v * weights[k] for k, v in avail.items())
                       / sum(weights[k] for k in avail)) if avail else None)
    n_op = sum(1 for k in ("profitability", "growth", "financial_strength",
                           "predictability") if comps.get(k) is not None)

    def _exp_block(key, score, named, blurb):
        parts = []
        for name, raw, sc, note in named:
            rec = {"name": name, "score": (round(sc) if sc is not None else None),
                   "note": note}
            if isinstance(raw, (int, float)):
                rec["raw"] = round(float(raw), 2)
            else:
                rec["raw"] = None
            parts.append(rec)
        return {
            "score": score,
            "weight": weights.get(key),
            "blurb": blurb,
            "parts": parts,
        }

    used_w = sum(weights[k] for k in avail) if avail else 0
    explain = {
        "profitability": _exp_block(
            "profitability", profitability, p_named,
            "Average of net margin, ROIC, ROE. Negative book equity scores ROE 0 "
            f"(never omitted) and caps profitability at {_NEG_EQ_PROFIT_CAP}."),
        "growth": _exp_block(
            "growth", growth, g_named,
            "Average of ~5y revenue CAGR and FCF (or NI) CAGR. 15% CAGR caps at 100. "
            f"Negative book equity caps growth at {_NEG_EQ_GROWTH_CAP}."),
        "financial_strength": _exp_block(
            "financial_strength", financial_strength, fs_named,
            "Average of cash/debt, debt/equity, FCF/debt. Zero or untagged debt "
            "on a complete balance sheet is 100 (fortress). Negative equity scores "
            "0 on D/E — it used to be skipped, which inflated 100s."),
        "predictability": _exp_block(
            "predictability", predictability, pred_named,
            "Share of last ≤10 years with positive NI and rising revenue."),
        "value": _exp_block(
            "value", value_score,
            [("DGA target vs price", None, value_score, value_note)],
            "Needs a saved Analyze target. If missing, this 10% is dropped and the other four scale up."),
        "total_blurb": (
            (f"Weighted average of available components "
             f"({', '.join(f'{k} {int(weights[k]*100)}%' for k in avail)}; "
             f"weights scaled to {used_w*100:.0f}% → 100). ")
            if avail else "No components."
        ) + (f"Total {dga_score}/100." if dga_score is not None else ""),
        "roic_method": roic_method,
    }
    return {
        "total": dga_score,
        "components": comps,
        "weights": weights,
        "explain": explain,
        "g_rev": g_rev, "g_ni": g_ni, "g_cf": g_cf, "l_roic": l_roic,
        "n_op": n_op,
        "n_rev": sum(1 for v in a_rev if v and v > 0),
        "revenue": _dash_f(last.get("revenue")),
        "fy": last.get("fy"),
    }


_DGA_UNIVERSE_CACHE: dict = {"ts": 0.0, "rows": []}
_DGA_UNIVERSE_TTL_S = 6 * 3600
_DGA_SCORED_MIN = 90           # strictly above
_DGA_SCORED_LIMIT = 30
_DGA_SCORED_MIN_REV = 500_000_000
_DGA_SCORED_MIN_PX = 5.0
_DGA_SCORED_MIN_FY_LAG = 2     # latest FY at least calendar_year - 2


def _dga_score_universe(min_score: float = _DGA_SCORED_MIN,
                        limit: int = _DGA_SCORED_LIMIT,
                        force: bool = False) -> list[dict]:
    """Top operating companies with DGA Score strictly above ``min_score``.

    Drops SPACs / thin filings: need a live price, a name in security_meta,
    ≥$500M latest revenue, ≥4 revenue years, ≥3 score components, and a
    recent fiscal year. GOOG is folded into GOOGL.
    """
    import re as _re
    import time as _time
    now = _time.time()
    cached = _DGA_UNIVERSE_CACHE.get("rows") or []
    if (not force and cached
            and now - float(_DGA_UNIVERSE_CACHE.get("ts") or 0) < _DGA_UNIVERSE_TTL_S):
        return list(cached)[:limit]
    if not (_PSYCOPG2_OK and os.environ.get("DATABASE_URL")):
        return []
    from collections import defaultdict as _dd
    by: dict[str, list] = _dd(list)
    px: dict[str, float] = {}
    meta: dict[str, dict] = {}
    dga_val: dict[str, float] = {}
    try:
        with _fund_conn() as conn, conn.cursor(cursor_factory=_RealDictCursor) as cur:
            cur.execute("""
                SELECT ticker, fy, period_end, revenue, net_income, operating_income,
                       free_cash_flow, net_margin, stockholders_equity, total_debt,
                       long_term_debt, short_term_debt, cash, short_term_investments
                  FROM company_financials
                 WHERE period_type = 'annual'
                 ORDER BY ticker, period_end NULLS LAST, fy
            """)
            for r in cur.fetchall() or []:
                tk = (r.get("ticker") or "").strip().upper()
                if tk:
                    by[tk].append(dict(r))
            cur.execute("""
                SELECT symbol, price FROM market_quotes
                 WHERE price IS NOT NULL AND price > 0
            """)
            for r in cur.fetchall() or []:
                sym = (r.get("symbol") or "").strip().upper()
                try:
                    if sym:
                        px[sym] = float(r["price"])
                except (TypeError, ValueError):
                    pass
            cur.execute("SELECT symbol, name, sector FROM security_meta")
            for r in cur.fetchall() or []:
                sym = (r.get("symbol") or "").strip().upper()
                if sym:
                    meta[sym] = dict(r)
            cur.execute("""
                SELECT ticker, price_target, claude_price_target, astra_price_target
                  FROM analyst_reports
                 WHERE archived IS NOT TRUE
            """)
            from api.domains.dga_value import dga_value_from_engine_targets
            for r in cur.fetchall() or []:
                tk = (r.get("ticker") or "").strip().upper()
                value = dga_value_from_engine_targets(
                    r.get("price_target"),
                    r.get("claude_price_target"),
                    r.get("astra_price_target"),
                )
                if tk and value is not None:
                    dga_val[tk] = value
    except Exception as e:
        print(f"[dga-score] universe load failed: {e!s:.160}", flush=True)
        return list(cached)[:limit] if cached else []

    from datetime import date as _date
    min_fy = _date.today().year - _DGA_SCORED_MIN_FY_LAG
    tk_re = _re.compile(r"^[A-Z]{1,5}$")
    ranked: list[dict] = []
    for tk, rows in by.items():
        if tk == "GOOG":
            tk_use = "GOOGL"
        else:
            tk_use = tk
        if not tk_re.match(tk_use):
            continue
        if len(tk_use) >= 5 and tk_use[-1] in ("U", "W", "R"):
            continue
        scored = _dga_score_from_annuals(
            rows[-12:], price=px.get(tk_use) or px.get(tk),
            dga_value=dga_val.get(tk_use) or dga_val.get(tk),
        )
        total = scored.get("total")
        if total is None or float(total) <= float(min_score):
            continue
        if int(scored.get("n_op") or 0) < 3:
            continue
        if (scored.get("components") or {}).get("profitability") is None:
            continue
        if int(scored.get("n_rev") or 0) < 4:
            continue
        try:
            fy_i = int(scored.get("fy") or 0)
        except (TypeError, ValueError):
            fy_i = 0
        if fy_i < min_fy:
            continue
        price = px.get(tk_use) or px.get(tk)
        if price is None or float(price) < _DGA_SCORED_MIN_PX:
            continue
        rev = scored.get("revenue")
        if rev is None or float(rev) < _DGA_SCORED_MIN_REV:
            continue
        m = meta.get(tk_use) or meta.get(tk) or {}
        if not (m.get("name") or m.get("sector")):
            continue
        ranked.append({
            "ticker": tk_use,
            "dga_score": int(total),
            "name": m.get("name") or "",
            "sector": m.get("sector") or "",
            "components": scored.get("components") or {},
            "price": price,
            "revenue": rev,
            "fy": scored.get("fy"),
        })
    ranked.sort(key=lambda r: (-int(r["dga_score"]), r["ticker"]))
    # Dedup GOOGL if both classes survived.
    seen: set[str] = set()
    out: list[dict] = []
    for r in ranked:
        if r["ticker"] in seen:
            continue
        seen.add(r["ticker"])
        out.append(r)
        if len(out) >= int(limit):
            break
    _DGA_UNIVERSE_CACHE["ts"] = now
    _DGA_UNIVERSE_CACHE["rows"] = out
    print(f"[dga-score] universe n={len(out)} min>{min_score}", flush=True)
    return list(out)


def _dash_ebitda_of(row: dict) -> float | None:
    """EBITDA on the row, or operating income plus D&A when both are stored."""
    v = _dash_f((row or {}).get("ebitda"))
    if v is not None:
        return v
    opin = _dash_f((row or {}).get("operating_income"))
    da = _dash_f((row or {}).get("dep_amort"))
    if opin is not None and da is not None:
        return opin + da
    return None


def _annual_ebitda_from_quarters(annual_rows: list, quarter_rows: list) -> dict:
    """Full-year EBITDA from four quarters that each have a figure.

    A year with a blank quarter stays blank. A three-quarter sum is not a year.
    """
    ends = []
    for row in annual_rows or []:
        pe = row.get("period_end")
        if pe is not None:
            ends.append(pe)
    ends.sort()
    out = {}
    prev = None
    for end in ends:
        window = [
            q for q in (quarter_rows or [])
            if q.get("period_end") is not None
            and (prev is None or q["period_end"] > prev)
            and q["period_end"] <= end
        ]
        if len(window) > 4:
            window = window[-4:]
        vals = [_dash_ebitda_of(q) for q in window]
        if len(window) == 4 and all(v is not None for v in vals):
            out[end] = sum(vals)
        prev = end
    return out


def _dash_ttm_from_quarters(quarters: list) -> dict:
    """Sum last ≤4 discrete quarters into a TTM block. Pure arithmetic."""
    qs = [q for q in (quarters or []) if q][-4:]
    if len(qs) < 2:
        return {}
    def s(k):
        vals = [_dash_f(q.get(k)) for q in qs]
        nums = [v for v in vals if v is not None]
        return sum(nums) if nums else None
    ebitda_parts = [_dash_ebitda_of(q) for q in qs]
    ebitda = sum(v for v in ebitda_parts if v is not None) if any(v is not None for v in ebitda_parts) else None
    rev, ni, fcf, ocf, opin = (s("revenue"), s("net_income"), s("free_cash_flow"),
                               s("operating_cash_flow"), s("operating_income"))
    # Prefer sum of quarterly diluted EPS; else NI / latest shares.
    eps_parts = [_dash_f(q.get("diluted_eps")) for q in qs]
    eps_nums = [v for v in eps_parts if v is not None]
    shares = (_dash_f(qs[-1].get("shares_outstanding"))
              or _dash_f(qs[-1].get("diluted_shares")))
    eps = sum(eps_nums) if eps_nums else ((ni / shares) if (ni is not None and shares) else None)
    return {
        "periods": len(qs),
        "revenue": rev, "net_income": ni, "free_cash_flow": fcf,
        "operating_cash_flow": ocf, "ebitda": ebitda, "operating_income": opin,
        "eps": eps, "shares": shares,
        "net_margin": (ni / rev) if (ni is not None and rev not in (None, 0)) else None,
        "fcf_margin": (fcf / rev) if (fcf is not None and rev not in (None, 0)) else None,
        "period_end": (qs[-1]["period_end"].isoformat()
                       if qs[-1].get("period_end") else None),
    }


def _build_peer_comps(tk: str, subject_metrics: dict, limit: int = 8) -> dict:
    """Sell-side-style peers: GICS industry group + market-cap band.

    Morgan Stanley / Goldman / BofA desks pick business-model peers of
    similar scale — not alphabetically-first names in the whole sector.
    Data still comes from free store only (security_meta + company_financials
    + market_quotes). No network, no LLM on the request path.

    Returns {sector, industry, peers:[…], source, method, group_id, note}."""
    out = {
        "sector": None, "industry": None, "peers": [], "source": "store",
        "method": None, "group_id": None, "note": None,
    }
    try:
        meta = _db_meta([tk]).get(tk) or {}
        sector = (meta.get("sector") or "").strip() or None
        industry = (meta.get("industry") or "").strip() or None
        out["sector"] = sector
        out["industry"] = industry
        if not sector and not industry:
            if subject_metrics:
                out["peers"] = [{**subject_metrics, "ticker": tk, "is_subject": True}]
            return out

        sub_mkt = subject_metrics.get("market_cap") if subject_metrics else None

        with _fund_conn() as conn, conn.cursor(cursor_factory=_RealDictCursor) as cur:
            # Wide candidate pool (industry + sector); ranking is sell-side style
            peers_meta = []
            if industry:
                cur.execute("""SELECT symbol, name, sector, industry FROM security_meta
                                WHERE industry=%s AND symbol<>%s LIMIT 80""",
                            (industry, tk))
                peers_meta.extend(cur.fetchall() or [])
            if sector:
                cur.execute("""SELECT symbol, name, sector, industry FROM security_meta
                                WHERE sector=%s AND symbol<>%s LIMIT 120""",
                            (sector, tk))
                seen = {(p.get("symbol") or "").upper() for p in peers_meta}
                for r in (cur.fetchall() or []):
                    s = (r.get("symbol") or "").upper()
                    if s and s not in seen:
                        peers_meta.append(r)
                        seen.add(s)

            cand = list({(p.get("symbol") or "").upper()
                         for p in peers_meta if p.get("symbol")})
            # Seed curated industry-group names so comps work even if the store
            # only has the subject (common right after a custom ticker pull).
            try:
                from peer_comps import resolve_peer_tickers
                seed = resolve_peer_tickers(
                    tk, sector=sector, industry=industry,
                    subject_mcap=sub_mkt, limit=16,
                )
                for p in (seed.get("peers") or []):
                    if p not in cand:
                        cand.append(p)
            except Exception:
                pass

            fin_map: dict = {}
            prior_map: dict = {}
            if cand:
                cur.execute("""
                    SELECT DISTINCT ON (ticker)
                           ticker, entity_name, revenue, net_income, ebitda,
                           operating_income, free_cash_flow, diluted_eps,
                           diluted_shares, shares_outstanding, total_debt,
                           long_term_debt, short_term_debt, cash,
                           short_term_investments, stockholders_equity,
                           net_margin, period_end, fy
                      FROM company_financials
                     WHERE ticker = ANY(%s) AND period_type='annual'
                     ORDER BY ticker, period_end DESC
                """, (cand,))
                for r in (cur.fetchall() or []):
                    fin_map[r["ticker"].upper()] = r
                cur.execute("""
                    SELECT ticker, revenue
                      FROM (
                        SELECT ticker, revenue,
                               row_number() OVER (
                                 PARTITION BY ticker ORDER BY period_end DESC
                               ) AS rn
                          FROM company_financials
                         WHERE ticker = ANY(%s) AND period_type='annual'
                      ) prior
                     WHERE rn = 2
                """, (list(fin_map.keys()) or cand,))
                for r in (cur.fetchall() or []):
                    prior_map[r["ticker"].upper()] = _dash_f(r.get("revenue"))

        # Warm free prices for peers that have SEC financials but no market_quotes
        # row — otherwise PE / EV / mkt cap render blank (MSFT ticket).
        quote_syms = list({*(fin_map.keys()), tk, *cand[:16]})
        # Store only on the dashboard GET. Live Yahoo/yfinance cascade was
        # 17–23s on mobile (MSFT/AAPL). Autosync fills market_quotes.
        quotes = _db_quotes(quote_syms) or {}
        name_by = {(p.get("symbol") or "").upper(): (p.get("name") or p.get("industry"))
                   for p in peers_meta}

        def row_metrics(tkr, fin, name=None, is_subject=False):
            price = _dash_f((quotes.get(tkr) or {}).get("price"))
            shares = (_dash_f((fin or {}).get("shares_outstanding"))
                      or _dash_f((fin or {}).get("diluted_shares")))
            eps = _dash_f((fin or {}).get("diluted_eps"))
            ni = _dash_f((fin or {}).get("net_income"))
            if eps is None and ni is not None and shares:
                eps = ni / shares
            rev = _dash_f((fin or {}).get("revenue"))
            ebitda = _dash_f((fin or {}).get("ebitda"))
            debt = _dash_debt_of(fin or {})
            cash = _dash_cash_of(fin or {}) or 0.0
            mkt = (price * shares) if (price and shares) else None
            ev = (mkt + (debt or 0.0) - cash) if mkt is not None else None
            pe = (price / eps) if (price and eps and eps > 0) else None
            # Negative / zero EPS → PE not meaningful (e.g. SNOW) — not a quote failure
            pe_nm = bool(eps is not None and eps <= 0 and price is not None)
            ev_eb = (ev / ebitda) if (ev is not None and ebitda and ebitda > 0) else None
            nm = _dash_f((fin or {}).get("net_margin"))
            if nm is not None and abs(nm) <= 2:
                nm_pct = nm * 100.0
            elif nm is not None:
                nm_pct = nm
            elif ni is not None and rev not in (None, 0):
                nm_pct = ni / rev * 100.0
            else:
                nm_pct = None
            prior = prior_map.get(tkr) if not is_subject else subject_metrics.get("_prior_rev")
            yoy = ((rev / prior - 1.0) * 100.0) if (rev and prior and prior > 0) else None
            return {
                "ticker": tkr,
                "name": name or (fin or {}).get("entity_name") or tkr,
                "is_subject": is_subject,
                "price": round(price, 2) if price is not None else None,
                "market_cap": round(mkt) if mkt is not None else None,
                "pe": round(pe, 2) if pe is not None else None,
                "pe_nm": pe_nm,  # True → show n/m (loss-making), not blank failure
                "ev_ebitda": round(ev_eb, 2) if ev_eb is not None else None,
                "net_margin_pct": round(nm_pct, 2) if nm_pct is not None else None,
                "rev_yoy_pct": round(yoy, 2) if yoy is not None else None,
                "revenue": rev,
            }

        # Build candidate_meta with mcaps for peer_comps scoring
        cand_meta = []
        for s in cand:
            fin = fin_map.get(s)
            # Allow curated names not yet in financials store — they'll be
            # dropped from the table rows but still influence ranking order
            # once their financials exist.
            if not fin:
                cand_meta.append({
                    "symbol": s, "sector": sector, "industry": industry,
                    "market_cap": None,
                })
                continue
            m = row_metrics(s, fin, name=name_by.get(s) or fin.get("entity_name"))
            cand_meta.append({
                "symbol": s,
                "sector": sector,
                "industry": industry if any(
                    (p.get("symbol") or "").upper() == s and p.get("industry") == industry
                    for p in peers_meta) else (meta.get("industry") if s == tk else None),
                "market_cap": m.get("market_cap"),
            })
            # Prefer actual meta industry when known
            for p in peers_meta:
                if (p.get("symbol") or "").upper() == s:
                    cand_meta[-1]["industry"] = p.get("industry")
                    cand_meta[-1]["sector"] = p.get("sector") or sector
                    break

        try:
            from peer_comps import resolve_peer_tickers, format_peer_rationale
            resolved = resolve_peer_tickers(
                tk, sector=sector, industry=industry,
                subject_mcap=sub_mkt, candidate_meta=cand_meta,
                limit=max(limit * 2, 12),
            )
            ordered = list(resolved.get("peers") or [])
            out["method"] = resolved.get("method")
            out["group_id"] = resolved.get("group_id")
            out["note"] = format_peer_rationale(resolved)
            out["source"] = (
                "industry" if resolved.get("method") in ("industry_group", "industry_store")
                else "sector"
            )
        except Exception as e:
            print(f"[fin-dash] peer_comps resolve failed: {e!s:.120}", flush=True)
            ordered = [c["symbol"] for c in cand_meta]
            out["source"] = "sector"
            out["note"] = "Fallback alphabetical/size sort"

        rows_out = []
        if subject_metrics:
            rows_out.append({
                **{k: v for k, v in subject_metrics.items() if not k.startswith("_")},
                "ticker": tk, "is_subject": True,
            })
        peer_rows = []
        # Preserve sell-side order from resolve_peer_tickers (industry first).
        # Do NOT re-sort purely by mkt-cap — that promoted Consumer Cyclical
        # mega-caps (AMZN/HD/SBUX) over true auto peers (F/GM) for TSLA.
        rank_pos = {t: i for i, t in enumerate(ordered)}
        for t in ordered:
            fin = fin_map.get(t)
            if not fin:
                continue
            peer_rows.append(row_metrics(
                t, fin, name=name_by.get(t) or fin.get("entity_name")))
        peer_rows.sort(key=lambda r: rank_pos.get(r.get("ticker") or "", 999))
        rows_out.extend(peer_rows[: max(0, limit)])
        out["peers"] = rows_out
        return out
    except Exception as e:
        print(f"[fin-dash] peer comps failed {tk}: {e!s:.160}", flush=True)
        if subject_metrics:
            out["peers"] = [{
                **{k: v for k, v in subject_metrics.items() if not k.startswith("_")},
                "ticker": tk, "is_subject": True,
            }]
        return out


@app.get("/api/financials/{ticker}/comps")
def financials_comps(ticker: str, request: Request, limit: int = 8):
    """Last-reported-FY competitor multiples from company_financials + live last.

    Market Pulse Comps chip. Not NTM, not (E). Missing cells stay null (UI: n/a).
    """
    claims = _claims_or_401(request)
    if claims.get("role") not in ("gp", "admin"):
        raise HTTPException(403, "GP only")
    tk = (ticker or "").strip().upper()
    if not tk:
        raise HTTPException(400, "ticker required")
    try:
        lim = int(limit or 8)
    except (TypeError, ValueError):
        lim = 8
    lim = max(1, min(lim, 16))
    try:
        import research_comps as _rc
        data = _rc.load(tk, limit=lim)
    except Exception as e:
        print(f"[fin-comps] {tk}: {e!s:.160}", flush=True)
        raise HTTPException(500, f"comps failed: {e!s:.160}") from e
    return {"ok": True, **(data or {})}


_DEBT_MAT_CACHE: dict = {}
_DEBT_MAT_TTL_S = 6 * 3600


@app.get("/api/financials/{ticker}/debt-maturities")
def financials_debt_maturities(ticker: str, request: Request):
    """Contractual debt maturity schedule from the latest 10-K XBRL.

    Not on the dashboard payload — the table stays store-only. The hover
    calls this once and the result is cached for hours.
    """
    _claims_or_401(request)
    tk = (ticker or "").strip().upper()
    if not tk:
        raise HTTPException(400, "ticker required")
    now = time.time()
    hit = _DEBT_MAT_CACHE.get(tk)
    if hit and (now - float(hit.get("ts") or 0)) < float(hit.get("ttl") or _DEBT_MAT_TTL_S):
        return hit["payload"]

    def _pull():
        import sec_edgar_xbrl as edgar
        cik = edgar.resolve_cik(tk)
        facts = edgar.fetch_company_facts(cik)
        sched = edgar.maturity_rows_from_facts(facts if isinstance(facts, dict) else {})
        return {
            "ok": True,
            "ticker": tk,
            "source": "10-K XBRL",
            **sched,
            "note": (
                None if sched.get("rows")
                else "This 10-K does not tag a contractual maturity schedule in XBRL."
            ),
        }

    try:
        payload = _run_with_timeout(_pull, 8.0, default=None)
    except Exception as e:
        payload = None
        print(f"[debt-mat] {tk}: {e!s:.140}", flush=True)
    if not payload:
        payload = {
            "ok": False,
            "ticker": tk,
            "rows": [],
            "error": "Maturity schedule unavailable",
        }
    ttl = _DEBT_MAT_TTL_S if payload.get("rows") else 600
    _DEBT_MAT_CACHE[tk] = {"ts": now, "ttl": ttl, "payload": payload}
    return payload


def _append_fwd_points(series: list, fwd: dict | None) -> str | None:
    """Append hollow forecast years onto a chart series. No network."""
    if not isinstance(fwd, dict):
        return None
    next_earnings_date = fwd.get("next_earnings_date")
    next_earnings_date = str(next_earnings_date)[:10] if next_earnings_date else None
    have_fy = {str(p.get("label") or "") for p in series}
    for p in (fwd.get("points") or []):
        lab = p.get("label") or ""
        if not lab or lab in have_fy:
            continue
        series.append({
            "label": lab,
            "period_end": None,
            "forecast": True,
            "revenue": p.get("revenue"),
            "net_income": p.get("net_income"),
            "ebitda": p.get("ebitda"),
            "cash": None, "debt": None, "leases": None, "borrowings": None,
            "ocf": None, "fcf": None, "dividends": None, "buybacks": None,
            "sbc": None, "shares": None, "buyback_ratio_pct": None,
            "equity": None, "assets": None, "liabilities": None,
            "gross_margin_pct": None, "operating_margin_pct": None,
            "net_margin_pct": None, "roic_pct": None, "wacc_pct": None,
        })
        have_fy.add(lab)
    return next_earnings_date


_FIN_FWD_INFLIGHT: set = set()


def _apply_mgmt_revenue_tick(series: list, guide: dict | None) -> None:
    """Mark the next forecast year with management's outlook.

    Revenue guidance ticks the revenue bar. Operating-income guidance (the
    figure CRS actually gives) ticks against last year's EBITDA, else net
    income, so a profit outlook is not drawn as if it were sales. The tick
    is only the first hollow year. A figure far from that anchor is left off.
    """
    if not isinstance(guide, dict) or guide.get("revenue") is None:
        return
    try:
        rev = float(guide["revenue"])
    except (TypeError, ValueError):
        return
    if rev <= 0:
        return
    metric = guide.get("metric") or "revenue"
    if metric not in ("revenue", "operating_income"):
        metric = "revenue"
    anchor = None
    anchor_key = "revenue" if metric == "revenue" else "ebitda"
    first_fwd = None
    for p in series:
        if not isinstance(p, dict):
            continue
        if p.get("forecast"):
            if first_fwd is None:
                first_fwd = p
            continue
        raw = p.get(anchor_key)
        if raw is None and metric == "operating_income":
            raw = p.get("net_income")
        if raw is None:
            continue
        try:
            anchor = float(raw)
        except (TypeError, ValueError):
            continue
    if first_fwd is None:
        return
    if anchor and anchor > 0:
        ratio = rev / anchor
        if ratio < 0.35 or ratio > 2.5:
            return
    first_fwd["mgmt_revenue"] = rev
    first_fwd["mgmt_metric"] = metric
    for src, dst in (("low", "mgmt_revenue_low"), ("high", "mgmt_revenue_high")):
        if guide.get(src) is None:
            continue
        try:
            first_fwd[dst] = float(guide[src])
        except (TypeError, ValueError):
            continue


def _schedule_dash_forecast(tk: str, pt: str, args: dict) -> None:
    """Yahoo annual estimates and management guidance off the request."""
    key = (tk, pt)
    if key in _FIN_FWD_INFLIGHT:
        return
    _FIN_FWD_INFLIGHT.add(key)

    def _run():
        try:
            import market_data as _md
            hit = _FIN_DASH_CACHE.get(key)
            if not hit or not isinstance(hit[1], dict):
                return
            body = dict(hit[1])
            if (body.get("ticker") or "").upper() != tk or body.get("period_type") != pt:
                return
            series = [dict(p) for p in (body.get("series") or [])]
            if not any(p.get("forecast") for p in series):
                fwd = _md.yahoo_fwd_annuals(
                    args.get("symbol") or tk,
                    last_fy=args.get("last_fy"),
                    last_rev=args.get("last_rev"),
                    last_ni=args.get("last_ni"),
                    last_ebitda=args.get("last_ebitda"),
                    shares=args.get("shares"),
                ) or {}
                ned = _append_fwd_points(series, fwd)
                body["series"] = series
                if ned:
                    body["next_earnings_date"] = ned
            body["forecasts_pending"] = False
            _FIN_DASH_CACHE[key] = (hit[0], body)
            guide: dict = {}
            try:
                guide = _md.sec_mgmt_revenue_guidance(args.get("symbol") or tk) or {}
            except Exception as _ge:
                print(f"[fin-dash] mgmt guidance {tk}: {_ge!s:.120}", flush=True)
            hit = _FIN_DASH_CACHE.get(key)
            if not hit or not isinstance(hit[1], dict):
                return
            body = dict(hit[1])
            series = [dict(p) for p in (body.get("series") or [])]
            _apply_mgmt_revenue_tick(series, guide)
            body["series"] = series
            body["forecasts_pending"] = False
            body["guidance_pending"] = False
            _FIN_DASH_CACHE[key] = (hit[0], body)
        except Exception as _fe:
            print(f"[fin-dash] fwd annuals {tk}: {_fe!s:.120}", flush=True)
            hit = _FIN_DASH_CACHE.get(key)
            if hit and isinstance(hit[1], dict):
                body = dict(hit[1])
                body["forecasts_pending"] = False
                body["guidance_pending"] = False
                _FIN_DASH_CACHE[key] = (hit[0], body)
        finally:
            _FIN_FWD_INFLIGHT.discard(key)

    threading.Thread(target=_run, daemon=True, name=f"fin-fwd-{tk}").start()


def _dash_engine_targets(tk: str) -> dict:
    """Saved Grok, Claude, and Astra targets for one ticker."""
    out = {"grok": None, "claude": None, "astra": None, "as_of": None, "rating": None}
    if not (_PSYCOPG2_OK and os.environ.get("DATABASE_URL")):
        return out
    try:
        with _fund_conn() as conn, conn.cursor(cursor_factory=_RealDictCursor) as cur:
            cur.execute(
                """SELECT price_target, claude_price_target, astra_price_target,
                          rating, claude_rating, astra_rating, generated_at,
                          claude_generated_at, astra_generated_at
                     FROM analyst_reports
                    WHERE ticker=%s AND archived IS NOT TRUE
                    LIMIT 1""",
                (tk,),
            )
            row = cur.fetchone()
    except Exception as exc:
        print(f"[fin-dash] targets lookup failed {tk}: {exc!s:.120}", flush=True)
        return out
    if not row:
        return out
    out["grok"] = _dash_f(row.get("price_target"))
    out["claude"] = _dash_f(row.get("claude_price_target"))
    out["astra"] = _dash_f(row.get("astra_price_target"))
    out["rating"] = row.get("rating") or row.get("claude_rating") or row.get("astra_rating")
    stamps = [
        row.get("generated_at"),
        row.get("claude_generated_at"),
        row.get("astra_generated_at"),
    ]
    latest = None
    for stamp in stamps:
        if stamp is None:
            continue
        if latest is None or stamp > latest:
            latest = stamp
    if latest is not None and hasattr(latest, "isoformat"):
        out["as_of"] = latest.isoformat()
    elif latest is not None:
        out["as_of"] = str(latest)
    return out


def _dash_verdict(price, dga_value) -> str | None:
    if not dga_value or not price or price <= 0:
        return None
    prem = price / dga_value - 1.0
    if prem <= -0.30:
        return "Significantly Undervalued"
    if prem <= -0.10:
        return "Undervalued"
    if prem < 0.10:
        return "Fairly Valued"
    if prem < 0.30:
        return "Overvalued"
    return "Significantly Overvalued"


def _refresh_dash_engine_targets(body: dict, tk: str) -> dict:
    """Keep a cached dashboard on the current Grok, Claude, and Astra mean."""
    if not isinstance(body, dict) or not body.get("ok"):
        return body
    from api.domains.dga_value import dga_value_from_engine_targets
    engine = _dash_engine_targets(tk)
    dga_value = dga_value_from_engine_targets(engine["grok"], engine["claude"], engine["astra"])
    body["dga_value"] = dga_value
    body["rating"] = engine["rating"] or body.get("rating")
    targets = dict(body.get("targets") or {})
    targets["grok"] = engine["grok"]
    targets["claude"] = engine["claude"]
    targets["astra"] = engine["astra"]
    if engine["as_of"]:
        targets["as_of"] = engine["as_of"]
    body["targets"] = targets
    price = body.get("price")
    try:
        price_f = float(price) if price is not None else None
    except (TypeError, ValueError):
        price_f = None
    body["verdict"] = _dash_verdict(price_f, dga_value)
    keep = []
    for anchor in body.get("valuation") or []:
        label = (anchor or {}).get("label")
        if label in (
            "DGA Value (mean of targets)",
            "Grok target",
            "Claude target",
            "Astra target",
            "Local target",
        ):
            continue
        keep.append(anchor)
    head = []
    if dga_value is not None:
        head.append({"label": "DGA Value (mean of targets)", "value": dga_value, "kind": "dga"})
    for label, value in (
        ("Grok target", engine["grok"]),
        ("Claude target", engine["claude"]),
        ("Astra target", engine["astra"]),
    ):
        if value is not None and value > 0:
            head.append({"label": label, "value": round(float(value), 2), "kind": "target"})
    body["valuation"] = head + keep
    return body


def _attach_report_dga_scores(rows: list) -> None:
    """DGA score for each saved-report ticker, from stored annuals and the live last.

    One financials read and one target read. No Yahoo. A ticker with no
    stored annuals stays blank.
    """
    wanted = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        tk = str(row.get("ticker") or "").strip().upper()
        if tk and tk not in wanted:
            wanted.append(tk)
    if not wanted or not (_PSYCOPG2_OK and os.environ.get("DATABASE_URL")):
        return
    from collections import defaultdict
    from api.domains.dga_value import dga_value_from_engine_targets

    annuals: dict[str, list] = defaultdict(list)
    targets: dict[str, dict] = {}
    try:
        with _fund_conn() as conn, conn.cursor(cursor_factory=_RealDictCursor) as cur:
            cur.execute(
                """
                SELECT ticker, fy, period_end, revenue, net_income, operating_income,
                       free_cash_flow, net_margin, stockholders_equity, total_assets,
                       total_debt, long_term_debt, short_term_debt, cash,
                       short_term_investments, lease_liability, lease_liability_current,
                       lease_liability_noncurrent
                  FROM company_financials
                 WHERE period_type = 'annual' AND ticker = ANY(%s)
                 ORDER BY ticker, period_end DESC NULLS LAST
                """,
                (wanted,),
            )
            for raw in cur.fetchall() or []:
                tk = str(raw.get("ticker") or "").strip().upper()
                if tk:
                    annuals[tk].append(dict(raw))
            cur.execute(
                """
                SELECT ticker, price_target, claude_price_target, astra_price_target
                  FROM analyst_reports
                 WHERE archived IS NOT TRUE AND ticker = ANY(%s)
                """,
                (wanted,),
            )
            for raw in cur.fetchall() or []:
                tk = str(raw.get("ticker") or "").strip().upper()
                if tk:
                    targets[tk] = dict(raw)
    except Exception as exc:
        print(f"[reports] dga score load failed: {exc!s:.160}", flush=True)
        return

    for row in rows or []:
        if not isinstance(row, dict):
            continue
        tk = str(row.get("ticker") or "").strip().upper()
        if not tk:
            continue
        newest = _fin_dedupe_annual_rows(annuals.get(tk) or [])
        series = list(reversed(newest))[-12:]
        price = row.get("current_price")
        try:
            price_f = float(price) if price is not None else None
        except (TypeError, ValueError):
            price_f = None
        hit = targets.get(tk) or {}
        dga_value = dga_value_from_engine_targets(
            hit.get("price_target") if hit else row.get("grok_price_target"),
            hit.get("claude_price_target") if hit else row.get("claude_price_target"),
            hit.get("astra_price_target") if hit else row.get("astra_price_target"),
        )
        try:
            scored = _dga_score_from_annuals(series, price=price_f, dga_value=dga_value)
            total = scored.get("total")
            row["dga_score"] = int(total) if total is not None else None
        except Exception as exc:
            print(f"[reports] dga score {tk}: {exc!s:.120}", flush=True)
            row["dga_score"] = None
        row["dga_value"] = dga_value


def _dash_local_target(tk: str):
    """12-month target from a saved local note. GPT-oss wins when it has one.

    DGA Value is the mean of the available Grok, Claude, and Astra targets.
    This local number is only a line on that card.
    """
    if not (_PSYCOPG2_OK and os.environ.get("DATABASE_URL")):
        return None
    try:
        with _fund_conn() as conn, conn.cursor(cursor_factory=_RealDictCursor) as cur:
            cur.execute(
                """SELECT local_price_target, local_upside_pct, local_rating,
                          local_model, local_runs, report_md_local,
                          local_generated_at, local_report_date
                     FROM analyst_reports
                    WHERE ticker=%s AND archived IS NOT TRUE
                    LIMIT 1""",
                (tk,),
            )
            row = cur.fetchone()
    except Exception as exc:
        print(f"[fin-dash] local target {tk}: {exc!s:.120}", flush=True)
        return None
    if not row:
        return None
    try:
        views = _local_saved_views(dict(row))
    except Exception:
        views = []

    def _pt(view) -> float | None:
        try:
            value = float(view.get("price_target"))
        except (TypeError, ValueError):
            return None
        return value if value > 0 else None

    oss = other = None
    for view in views:
        value = _pt(view)
        if value is None:
            continue
        model = str(view.get("model") or "").lower()
        if "gpt-oss" in model:
            if oss is None:
                oss = value
        elif other is None:
            other = value
    if oss is not None:
        return oss
    if other is not None:
        return other
    stored = _dash_f(row.get("local_price_target"))
    return stored if stored and stored > 0 else None


def _with_local_target(body: dict, tk: str) -> dict:
    """Put Local target on the DGA Value card, after Grok, Claude, and Astra."""
    if not isinstance(body, dict) or not body.get("ok"):
        return body
    pt = _dash_local_target(tk)
    targets = dict(body.get("targets") or {})
    targets["local"] = round(float(pt), 2) if pt else None
    body["targets"] = targets
    valuation = [
        a for a in (body.get("valuation") or [])
        if (a or {}).get("label") != "Local target"
    ]
    if pt:
        item = {"label": "Local target", "value": round(float(pt), 2), "kind": "target"}
        insert_at = len(valuation)
        for i, anchor in enumerate(valuation):
            if (anchor or {}).get("label") in ("Grok target", "Claude target", "Astra target"):
                insert_at = i + 1
        valuation.insert(insert_at, item)
    body["valuation"] = valuation
    return body


@app.get("/api/financials/{ticker}/dashboard")
def financials_dashboard(ticker: str, request: Request, period_type: str = "annual"):
    """Chart-ready company dashboard: fundamentals series, ROIC/WACC, DGA Score,
    DGA Value (mean of available Grok, Claude, and Astra targets), valuation anchors, TTM block,
    and sector peer comps. No LLM tokens. Annual forecast bars come from the
    Yahoo cache when it is warm; a cold cache paints stored years and fills
    the hollow bars off this request. Not on the quarterly path."""
    claims = _claims_or_401(request)
    if claims.get("role") not in ("gp", "admin"):
        raise HTTPException(403, "GP only")
    _ensure_financials_table()
    tk = ticker.upper().strip()
    pt = period_type if period_type in ("annual", "quarter") else "annual"
    dash_ck = (tk, pt)
    hit = _FIN_DASH_CACHE.get(dash_ck)
    if hit and (time.time() - hit[0]) < _FIN_DASH_TTL_S and isinstance(hit[1], dict):
        body = dict(hit[1])
        if not body.get("business_summary"):
            body["business_summary"] = _company_business_summary(
                tk, body.get("entity_name") or "")
        move = _dash_quote_move(tk)
        if move["price"] is not None:
            body["price"] = move["price"]
        body["price_change"] = move["price_change"]
        body["price_change_pct"] = move["price_change_pct"]
        return _with_local_target(_refresh_dash_engine_targets(body, tk), tk)

    # One store read (was 3× SELECT *). Split + annual de-dupe in process.
    raw_all = [r for r in _fin_rows_for_ticker(tk, "all")]
    annuals_newest = _fin_dedupe_annual_rows(
        [r for r in raw_all if (r.get("period_type") or "") == "annual"]
    )
    quarters_newest = [r for r in raw_all if (r.get("period_type") or "") == "quarter"]
    annuals_all = list(reversed(annuals_newest))
    annuals = annuals_all[-12:]
    quarters_all = list(reversed(quarters_newest))
    src = annuals_newest if pt == "annual" else quarters_newest
    rows = list(reversed(src[: (12 if pt == "annual" else 16)]))
    if not rows:
        return {"ok": False, "error": f"No financials stored for {tk} — run "
                                      f"'Sync from SEC' on the Financials tab first."}

    # ── Price (store) + saved targets ─────────────────────────────────
    move = _dash_quote_move(tk)
    price = move["price"]
    price_change = move["price_change"]
    price_change_pct = move["price_change_pct"]
    engine = _dash_engine_targets(tk)
    pt_grok = engine["grok"]
    pt_claude = engine["claude"]
    pt_astra = engine["astra"]
    targets_asof = engine["as_of"]
    rating = engine["rating"]
    from api.domains.dga_value import dga_value_from_engine_targets
    dga_value = dga_value_from_engine_targets(pt_grok, pt_claude, pt_astra)

    # ── Per-period series with computed ROIC / WACC / share Δ ───
    series = []
    prev_shares = None
    year_ebitda = (
        _annual_ebitda_from_quarters(annuals, quarters_all) if pt == "annual" else {}
    )
    for r in rows:
        fy, fp = r.get("fy"), (r.get("fp") or "")
        label = (f"FY{fy}" if pt == "annual" else f"{fp}'{str(fy)[-2:]}")
        rev   = _dash_f(r.get("revenue"));            ni   = _dash_f(r.get("net_income"))
        ebitda = _dash_ebitda_of(r)
        if ebitda is None and pt == "annual":
            ebitda = year_ebitda.get(r.get("period_end"))
        opin = _dash_f(r.get("operating_income"))
        cash  = _dash_cash_of(r)
        debt  = _dash_debt_of(r)
        leases = _dash_leases_of(r)
        borrowings = _dash_borrowings_of(r)
        ocf = _dash_f(r.get("operating_cash_flow")); fcf = _dash_f(r.get("free_cash_flow"))
        div = _dash_f(r.get("dividends"));           bb  = _dash_f(r.get("buybacks"))
        # Buybacks stored as positive outflow magnitude — chart as positive spend.
        if bb is not None:
            bb = abs(bb)
        if div is not None:
            div = abs(div)
        sbc = None   # not extracted in the store (yet)
        shares = _dash_f(r.get("shares_outstanding")) or _dash_f(r.get("diluted_shares"))
        eq  = _dash_f(r.get("stockholders_equity")); ta = _dash_f(r.get("total_assets"))
        liab = _dash_f(r.get("total_liabilities"))
        gm = _dash_f(r.get("gross_margin")); om = _dash_f(r.get("operating_margin"))
        nm = _dash_f(r.get("net_margin"))
        # Margins stored as fractions (0.15) → percent points for charts.
        def _m_pct(m, num, den):
            if m is not None:
                return (m * 100.0) if abs(m) <= 2 else m
            if num is not None and den not in (None, 0):
                return num / den * 100.0
            return None
        gp = _dash_f(r.get("gross_profit"))

        # ROIC: NOPAT / invested capital (book, else assets − cash if IC ≤ 0).
        roic, _ = _dash_roic_of(r, quarterly=(pt == "quarter"))
        # WACC est. — book-equity-weighted blend of est. CoE and after-tax CoD.
        wacc = None
        if eq is not None and eq > 0:
            d = max(debt or 0.0, 0.0)
            wacc = (eq * _DASH_COE + d * _DASH_COD_AT) / (eq + d) * 100.0
        # Share-count change vs prior period in this series: shrink (+) / dilute (−).
        # Annual view ≈ YoY; quarterly view ≈ sequential (QoQ) — UI labels accordingly.
        bb_ratio = None
        if shares and prev_shares and prev_shares > 0:
            bb_ratio = (prev_shares - shares) / prev_shares * 100.0
        prev_shares = shares if shares else prev_shares

        series.append({
            "label": label, "period_end": (r["period_end"].isoformat()
                                           if r.get("period_end") else None),
            "revenue": rev, "net_income": ni, "ebitda": ebitda,
            "cash": cash, "debt": debt, "leases": leases, "borrowings": borrowings,
            "ocf": ocf, "fcf": fcf, "dividends": div, "buybacks": bb, "sbc": sbc,
            "shares": shares, "buyback_ratio_pct": (round(bb_ratio, 3)
                                                    if bb_ratio is not None else None),
            "equity": eq, "assets": ta, "liabilities": liab,
            "gross_margin_pct": _m_pct(gm, gp, rev),
            "operating_margin_pct": _m_pct(om, opin, rev),
            "net_margin_pct": _m_pct(nm, ni, rev),
            "roic_pct": round(roic, 2) if roic is not None else None,
            "wacc_pct": round(wacc, 2) if wacc is not None else None,
        })

    next_earnings_date = None
    forecasts_pending = False
    guidance_pending = False
    fwd_args = None
    if pt == "annual" and series:
        try:
            import market_data as _md
            last_row = rows[-1] if rows else {}
            try:
                last_fy = int(last_row.get("fy")) if last_row.get("fy") is not None else None
            except (TypeError, ValueError):
                last_fy = None
            fwd_args = {
                "symbol": tk,
                "last_fy": last_fy,
                "last_rev": _dash_f(last_row.get("revenue")),
                "last_ni": _dash_f(last_row.get("net_income")),
                "last_ebitda": _dash_f(last_row.get("ebitda")),
                "shares": (_dash_f(last_row.get("shares_outstanding"))
                           or _dash_f(last_row.get("diluted_shares"))),
            }
            fwd = _md.yahoo_fwd_if_cached(
                tk,
                last_fy=fwd_args["last_fy"],
                last_rev=fwd_args["last_rev"],
                last_ni=fwd_args["last_ni"],
                last_ebitda=fwd_args["last_ebitda"],
                shares=fwd_args["shares"],
            )
            if fwd is None:
                forecasts_pending = True
            else:
                next_earnings_date = _append_fwd_points(series, fwd)
            cached_g = _md.mgmt_revenue_guidance_cached(tk)
            if cached_g is None:
                guidance_pending = True
            else:
                _apply_mgmt_revenue_tick(series, cached_g)
        except Exception as _fe:
            print(f"[fin-dash] fwd annuals {tk}: {_fe!s:.120}", flush=True)
            forecasts_pending = False
            guidance_pending = False

    # ── DGA Score (0-100) from ANNUAL history ──────────────────────────
    def _col(rs, k):
        return [_dash_f(x.get(k)) for x in rs]
    a_rev = _col(annuals, "revenue"); a_ni = _col(annuals, "net_income")
    a_fcf = _col(annuals, "free_cash_flow")
    last = annuals[-1] if annuals else {}
    l_nm   = _dash_f(last.get("net_margin"))
    # net_margin is a fraction (0.15); if missing, derive from NI/rev.
    if l_nm is None:
        _lr = _dash_f(last.get("revenue")); _ln = _dash_f(last.get("net_income"))
        if _lr not in (None, 0) and _ln is not None:
            l_nm = _ln / _lr
    # Guard: if a bad row stored pct points (e.g. 15), normalize to fraction.
    if l_nm is not None and abs(l_nm) > 2:
        l_nm = l_nm / 100.0
    l_eq   = _dash_f(last.get("stockholders_equity"))
    l_ni   = _dash_f(last.get("net_income"))
    l_opin = _dash_f(last.get("operating_income"))
    l_cash = _dash_cash_of(last) or 0.0
    l_debt = _dash_debt_for_ratio(last)
    l_debt_for_score = l_debt if l_debt is not None else 0.0
    l_fcf  = _dash_f(last.get("free_cash_flow"))
    l_ebitda = _dash_f(last.get("ebitda"))
    l_rev = _dash_f(last.get("revenue"))

    scored = _dga_score_from_annuals(annuals, price=price, dga_value=dga_value)
    dga_score = scored.get("total")
    comps = scored.get("components") or {}
    profitability = comps.get("profitability")
    growth = comps.get("growth")
    financial_strength = comps.get("financial_strength")
    predictability = comps.get("predictability")
    value_score = comps.get("value")
    g_rev = scored.get("g_rev")
    g_ni = scored.get("g_ni")
    g_cf = scored.get("g_cf")
    l_roic = scored.get("l_roic")
    if l_roic is None:
        l_roic, _ = _dash_roic_of(last)

    # ── TTM from last 4 quarters (preferred for trading multiples) ─────
    ttm = _dash_ttm_from_quarters(quarters_all)

    # ── Valuation anchors (per share) — prefer TTM EPS for earnings models ──
    valuation = []
    shares_l = (_dash_f(last.get("shares_outstanding"))
                or _dash_f(last.get("diluted_shares"))
                or ttm.get("shares"))
    eps_fy = _dash_f(last.get("diluted_eps"))
    if eps_fy is None and l_ni is not None and shares_l:
        eps_fy = l_ni / shares_l
    eps_ttm = ttm.get("eps") if ttm else None
    # Trading PE: TTM first; model anchors: TTM if available else FY.
    eps = eps_ttm if (eps_ttm is not None and eps_ttm > 0) else eps_fy
    bvps = (l_eq / shares_l) if (l_eq is not None and shares_l) else None

    mktcap = (price * shares_l) if (price and shares_l) else None
    pe_ratio = (price / eps) if (price and eps and eps > 0) else None
    pe_fy = (price / eps_fy) if (price and eps_fy and eps_fy > 0) else None
    pb_ratio = (price / bvps) if (price and bvps and bvps > 0) else None
    ev = (mktcap + (l_debt_for_score or 0) - (l_cash or 0)) if mktcap is not None else None
    fcf_for_mult = ttm.get("free_cash_flow") if (ttm and ttm.get("free_cash_flow") is not None) else l_fcf
    ebitda_for_mult = ttm.get("ebitda") if (ttm and ttm.get("ebitda") is not None) else l_ebitda
    rev_for_mult = ttm.get("revenue") if (ttm and ttm.get("revenue") is not None) else l_rev
    ev_ebitda = (ev / ebitda_for_mult) if (ev is not None and ebitda_for_mult and ebitda_for_mult > 0) else None
    fcf_yield = (fcf_for_mult / mktcap * 100.0) if (fcf_for_mult is not None and mktcap and mktcap > 0) else None
    # YoY growth (latest FY vs prior FY)
    prior = annuals[-2] if len(annuals) >= 2 else None
    rev_yoy = None
    if prior and l_rev and _dash_f(prior.get("revenue")) not in (None, 0):
        rev_yoy = (l_rev / _dash_f(prior.get("revenue")) - 1.0) * 100.0
    ni_yoy = None
    if prior and l_ni is not None and _dash_f(prior.get("net_income")) not in (None, 0):
        pni = _dash_f(prior.get("net_income"))
        if pni:
            ni_yoy = (l_ni / pni - 1.0) * 100.0

    key_metrics = {
        "pe":               round(pe_ratio, 2) if pe_ratio is not None else None,
        "pe_fy":            round(pe_fy, 2) if pe_fy is not None else None,
        "pe_basis":         ("TTM" if (eps_ttm is not None and eps_ttm > 0) else "FY"),
        "pb":               round(pb_ratio, 2) if pb_ratio is not None else None,
        "market_cap":       round(mktcap)      if mktcap   is not None else None,
        "enterprise_value": round(ev)          if ev       is not None else None,
        "ev_ebitda":        round(ev_ebitda, 2) if ev_ebitda is not None else None,
        "fcf_yield_pct":    round(fcf_yield, 2) if fcf_yield is not None else None,
        "eps":              round(eps, 2)      if eps      is not None else None,
        "eps_fy":           round(eps_fy, 2)   if eps_fy   is not None else None,
        "rev_yoy_pct":      round(rev_yoy, 2)  if rev_yoy  is not None else None,
        "ni_yoy_pct":       round(ni_yoy, 2)   if ni_yoy   is not None else None,
        "net_margin_pct":   round(l_nm * 100, 2) if l_nm is not None else None,
        "roic_pct":         round(l_roic, 2) if l_roic is not None else None,
    }

    def _anchor(label, v, kind="model"):
        if v is not None and not (v != v):     # NaN guard
            valuation.append({"label": label, "value": round(v, 2), "kind": kind})
    _anchor("DGA Value (mean of targets)", dga_value, "dga")
    _anchor("Grok target", pt_grok, "target")
    _anchor("Claude target", pt_claude, "target")
    _anchor("Astra target", pt_astra, "target")
    if eps and eps > 0 and bvps and bvps > 0:
        _anchor("Graham Number", (22.5 * eps * bvps) ** 0.5)
    if eps and eps > 0:
        _anchor("Earnings Power Value", eps / _DASH_COE)
        # Lynch: fair value ≈ EPS × earnings-growth rate (use rev CAGR as proxy).
        g_lynch = g_rev if g_rev is not None else g_ni
        if g_lynch is not None:
            _anchor("Peter Lynch Value", eps * _dash_clamp((g_lynch * 100), 5, 25))
    _anchor("Book Value / share", bvps)
    if shares_l:
        _anchor("Net Cash / share", (l_cash - l_debt_for_score) / shares_l)
    if l_fcf and l_fcf > 0 and shares_l:
        # Simple 2-stage DCF on FCF/share: 5y at clamped hist growth, 3% terminal.
        g = _dash_clamp(g_cf if g_cf is not None else 0.05, 0.0, 0.15)
        f = l_fcf / shares_l
        pv = 0.0
        for yr in range(1, 6):
            f *= (1 + g)
            pv += f / ((1 + _DASH_DISCOUNT) ** yr)
        term = f * (1 + _DASH_TERM_G) / (_DASH_DISCOUNT - _DASH_TERM_G)
        pv += term / ((1 + _DASH_DISCOUNT) ** 5)
        _anchor("DCF (FCF, 10% disc.)", pv)

    # Verdict vs DGA Value
    verdict = _dash_verdict(price, dga_value)

    # ── Ranking cards — PEG uses rev (or NI) CAGR, NOT FCF growth ──
    anchor_map = {a["label"]: a["value"] for a in valuation}
    g_for_peg = g_rev if g_rev is not None else g_ni
    growth_pct = (g_for_peg * 100) if g_for_peg is not None else None
    # Prefer TTM EPS for value-rank PE when available.
    rank_price = price
    if annuals and eps_ttm is not None and eps_ttm > 0:
        # Patch latest annual diluted_eps for rank-card PE only (copy, don't mutate store).
        annuals_for_rank = [dict(a) for a in annuals]
        annuals_for_rank[-1] = dict(annuals_for_rank[-1])
        annuals_for_rank[-1]["diluted_eps"] = eps_ttm
    else:
        annuals_for_rank = annuals
    rank_cards = _build_rank_cards(annuals_for_rank, rank_price, anchor_map, growth_pct,
                                   ticker=tk)

    # ── Peer comps (sector/industry from security_meta + SEC store) ──
    subject_for_peers = {
        "name": rows[-1].get("entity_name") or tk,
        "price": round(price, 2) if price is not None else None,
        "market_cap": key_metrics.get("market_cap"),
        "pe": key_metrics.get("pe"),
        "ev_ebitda": key_metrics.get("ev_ebitda"),
        "net_margin_pct": key_metrics.get("net_margin_pct"),
        "rev_yoy_pct": key_metrics.get("rev_yoy_pct"),
        "revenue": rev_for_mult or l_rev,
        "_prior_rev": _dash_f(prior.get("revenue")) if prior else None,
    }
    peers = _build_peer_comps(tk, subject_for_peers, limit=8)

    meta = (_db_meta([tk]).get(tk) or {})

    # Persist daily metric snapshots off this response. The sparkline still
    # includes today — the row is stitched below, the upsert can land after.
    _vr = None
    if isinstance(rank_cards, dict) and isinstance(rank_cards.get("value"), dict):
        _vr = rank_cards["value"].get("rank")
    snap_metrics = {
        "dga_score": dga_score,
        "dga_value": dga_value,
        "dga_value_rank": _vr,
        "price": price,
        "value_score": value_score,
        "report_price_target": dga_value,  # mean of saved targets
    }

    def _snap_later(metrics=snap_metrics, sym=tk):
        try:
            _snapshot_ticker_metrics(sym, metrics, {"source": "financials_dashboard"})
        except Exception as _se:
            print(f"[fin-dash] metric snapshot {sym}: {_se!s:.100}", flush=True)

    threading.Thread(target=_snap_later, daemon=True, name=f"fin-snap-{tk}").start()
    try:
        metric_history = _metric_history(tk, [
            "dga_score", "dga_value_rank", "dga_value", "price", "value_score",
            "report_price_target", "report_upside_pct",
        ])
    except Exception:
        metric_history = {}
    try:
        from datetime import date as _date
        _today = _date.today().isoformat()
        for _k, _v in snap_metrics.items():
            if _v is None:
                continue
            try:
                _fv = float(_v)
            except (TypeError, ValueError):
                continue
            _hist = metric_history.setdefault(_k, [])
            if _hist and str(_hist[-1].get("as_of") or "")[:10] == _today:
                _hist[-1] = {"as_of": _today, "value": _fv}
            else:
                _hist.append({"as_of": _today, "value": _fv})
    except Exception:
        pass

    latest_src = (quarters_newest[0] if quarters_newest
                  else (annuals_newest[0] if annuals_newest else None))
    latest_period = _fin_period_public(latest_src)
    earnings_pending = None
    try:
        # Live SEC submissions.json stays off this GET (2.5s+). Serve cache only.
        hit8 = _FIN_8K_CACHE.get(tk)
        if hit8:
            ts8, val8 = hit8
            ttl8 = _FIN_8K_TTL_S if val8 else _FIN_8K_NEG_TTL_S
            if time.time() - ts8 < ttl8:
                earnings_pending = val8
    except Exception:
        earnings_pending = None

    payload = {"ok": True, "ticker": tk,
            "entity_name": rows[-1].get("entity_name") or tk,
            "sector": meta.get("sector") or peers.get("sector"),
            "industry": meta.get("industry") or peers.get("industry"),
            "period_type": pt, "series": series,
            "forecasts_pending": forecasts_pending,
            "guidance_pending": guidance_pending,
            "next_earnings_date": next_earnings_date,
            "business_summary": _company_business_summary(
                tk, (rows[-1].get("entity_name") if rows else None) or meta.get("name") or ""),
            "price": price,
            "price_change": price_change,
            "price_change_pct": price_change_pct,
            "rating": rating,
            "dga_value": dga_value, "verdict": verdict,
            "targets": {
                "grok": pt_grok,
                "claude": pt_claude,
                "astra": pt_astra,
                "as_of": targets_asof,
            },
            "key_metrics": key_metrics,
            "ttm": ttm,
            "peers": peers,
            "rank_cards": rank_cards,
            "dga_score": {"total": dga_score, "components": comps,
                          "weights": scored.get("weights") or dict(_DGA_SCORE_WEIGHTS),
                          "explain": scored.get("explain") or {}},
            "valuation": valuation,
            "metric_history": metric_history,
            # Filing freshness — store is 10-Q/10-K XBRL only (not earnings 8-Ks)
            "latest_period": latest_period,
            "provenance": _fin_provenance(rows[-1] if rows else {}),
            "earnings_8k_pending_10q": earnings_pending,
            "notes": {
                "wacc": "WACC est.: 9% CoE / 4.3% after-tax CoD, book-equity weighted (no beta).",
                "roic": "NOPAT (21% tax) / (debt + equity − cash). If book capital ≤ 0 (buybacks), uses total assets − cash. Quarterly NOPAT ×4.",
                "pe": "Prefers TTM diluted EPS (sum of last ≤4 quarters) over last FY.",
                "share_delta": ("YoY share change" if pt == "annual"
                                else "Sequential (QoQ) share change — not annualized."),
                "peers": "Sell-side style: industry group + market-cap band (not whole-sector dump).",
                "tokens": "Dashboard is pure DB arithmetic — zero LLM tokens.",
                "history": "metric_history tracks DGA score / Value Rank / DGA value over days you open this dashboard or re-run Analyze.",
                "filings": (
                    "Financials store uses SEC 10-K/10-Q XBRL only. An earnings "
                    "8-K (Item 2.02) does not update quarters until the 10-Q is filed."
                    + (f" Latest store period: {(latest_period or {}).get('period_end') or '—'}."
                       if latest_period else "")
                    + (f" Earnings 8-K filed {(earnings_pending or {}).get('filed')} — "
                       f"10-Q not yet in store."
                       if earnings_pending else "")
                ),
                "debt": (
                    "Borrowings = interest-bearing notes/revolver (can be $0). "
                    "Lease liabilities = ASC 842 present value of store/office/"
                    "equipment leases, not bank debt. Total debt on the cash/debt "
                    "chart and EV is borrowings + leases (Yahoo/GuruFocus convention)."
                ),
            }}
    payload = _with_local_target(payload, tk)
    try:
        _FIN_DASH_CACHE[dash_ck] = (time.time(), payload)
    except Exception:
        pass
    if (forecasts_pending or guidance_pending) and fwd_args:
        try:
            _schedule_dash_forecast(tk, pt, fwd_args)
        except Exception:
            pass
    return payload


# ── Value Line–style financial sheet (pure store, zero LLM, zero continuous cost) ─
# Renders all pulled SEC numbers as a printable statistical array (years × metrics).
# View path = Postgres only. PDF is generated only when the user clicks Download
# (on-demand CPU) — never on a schedule, never touches SEC/LLM.

_VL_TAX = 0.21


def _vl_f(v):
    try:
        if v is None:
            return None
        x = float(v)
        if x != x:  # NaN
            return None
        return x
    except (TypeError, ValueError):
        return None


def _vl_pct(num, den):
    n, d = _vl_f(num), _vl_f(den)
    if n is None or d in (None, 0):
        return None
    return n / d * 100.0


def _vl_ratio(num, den):
    n, d = _vl_f(num), _vl_f(den)
    if n is None or d in (None, 0):
        return None
    return n / d


def _vl_debt(r) -> float | None:
    return _dash_debt_of(r)


def _vl_cash(r) -> float | None:
    return _dash_cash_of(r)


def _vl_period_label(r, kind: str) -> str:
    fy = r.get("fy")
    pe = r.get("period_end")
    if kind == "quarter":
        fp = (r.get("fp") or "").strip()
        if fp and fy:
            return f"{fp}'{str(fy)[-2:]}"
        if pe is not None:
            return str(pe)[:10]
        return "—"
    if fy:
        return f"FY{fy}"
    if pe is not None:
        return str(pe)[:4]
    return "—"


def _vl_yoy(series, lag: int):
    """Percent change versus `lag` periods earlier.

    Annual uses the prior year (lag 1). Quarterly uses the same fiscal
    quarter a year ago (lag 4), not the adjacent quarter.
    """
    step = lag if lag and lag > 0 else 1
    out = [None] * len(series)
    for i in range(step, len(series)):
        a, b = series[i - step], series[i]
        if a and a != 0 and b is not None:
            out[i] = (b / a - 1.0) * 100.0
    return out


def _vl_slice_block(block: dict, n: int) -> dict:
    """Keep the newest n columns. Growth is already computed on the longer window."""
    labels = list((block or {}).get("labels") or [])
    if n <= 0 or len(labels) <= n:
        return block
    rows = []
    for r in block.get("rows") or []:
        item = dict(r)
        item["values"] = list(r.get("values") or [])[-n:]
        rows.append(item)
    out = dict(block)
    out["labels"] = labels[-n:]
    out["rows"] = rows
    out["n_years"] = len(out["labels"])
    return out


def _vl_series_from_rows(annuals: list, *, kind: str = "annual") -> dict:
    """Build the Value Line statistical array (oldest → newest).

    kind 'annual' labels FY{year}. kind 'quarter' labels Q2'26.
    """
    lag = 4 if kind == "quarter" else 1
    labels = [_vl_period_label(r, kind) for r in annuals]
    if kind == "quarter":
        # FICO stores two different quarter-ends under the same fp+fy.
        # Keep both columns and stamp the period end so the headers differ.
        counts: dict[str, int] = {}
        for lab in labels:
            counts[lab] = counts.get(lab, 0) + 1
        if any(n > 1 and lab != "—" for lab, n in counts.items()):
            stamped = []
            for r, lab in zip(annuals, labels):
                if counts.get(lab, 0) > 1 and lab != "—":
                    pe = r.get("period_end")
                    stamp = str(pe)[:7] if pe is not None else ""
                    stamped.append(f"{lab} {stamp}".strip())
                else:
                    stamped.append(lab)
            labels = stamped

    def col(key):
        return [_vl_f(r.get(key)) for r in annuals]

    rev = col("revenue")
    cogs = col("cost_of_revenue")
    gp = col("gross_profit")
    opin = col("operating_income")
    ni = col("net_income")
    ebitda = col("ebitda")
    ocf = col("operating_cash_flow")
    fcf = col("free_cash_flow")
    capex = col("capex")
    div = col("dividends")
    bb = col("buybacks")
    eps = col("diluted_eps")
    shares = []
    for r in annuals:
        sh = _vl_f(r.get("shares_outstanding")) or _vl_f(r.get("diluted_shares"))
        shares.append(sh)
    # Fill EPS from NI/shares when missing
    for i, e in enumerate(eps):
        if e is None and ni[i] is not None and shares[i]:
            eps[i] = ni[i] / shares[i]
    cash = [_vl_cash(r) for r in annuals]
    debt = [_vl_debt(r) for r in annuals]
    leases = [_dash_leases_of(r) for r in annuals]
    std_notes = col("short_term_debt")
    equity = col("stockholders_equity")
    assets = col("total_assets")
    liab = col("total_liabilities")
    ltd = col("long_term_debt")
    rnd = col("rnd")

    # Margins (prefer stored fraction, else compute)
    def margin_series(stored_key, num_series):
        out = []
        for i, r in enumerate(annuals):
            m = _vl_f(r.get(stored_key))
            if m is not None:
                out.append(m * 100.0 if abs(m) <= 2 else m)
            else:
                out.append(_vl_pct(num_series[i], rev[i]))
        return out

    gm = margin_series("gross_margin", gp)
    om = margin_series("operating_margin", opin)
    nm = margin_series("net_margin", ni)
    em = margin_series("ebitda_margin", ebitda)
    fcfm = [_vl_pct(fcf[i], rev[i]) for i in range(len(annuals))]
    ocfm = [_vl_pct(ocf[i], rev[i]) for i in range(len(annuals))]

    roe = [_vl_pct(ni[i], equity[i]) for i in range(len(annuals))]
    roa = [_vl_pct(ni[i], assets[i]) for i in range(len(annuals))]
    # ROIC ≈ NOPAT / invested capital (book, else assets − cash)
    roic = []
    for r in annuals:
        v, _ = _dash_roic_of(r, quarterly=(kind == "quarter"))
        roic.append(v)

    bvps = []
    dps = []  # dividends per share
    for i in range(len(annuals)):
        sh = shares[i]
        bvps.append((equity[i] / sh) if (equity[i] is not None and sh) else None)
        # Dividends stored as cash outflow (often total); per-share if we have shares
        if div[i] is not None and sh and sh > 0:
            dps.append(abs(div[i]) / sh)
        else:
            dps.append(None)

    de = [_vl_ratio(debt[i], equity[i]) for i in range(len(annuals))]
    c2d = []
    for i in range(len(annuals)):
        d = debt[i]
        c = cash[i]
        if d is None:
            c2d.append(None)
        elif d == 0:
            c2d.append(10.0 if (c or 0) > 0 else None)
        else:
            c2d.append((c or 0.0) / d)

    rows = [
        {"id": "revenue", "label": "Revenues", "unit": "$", "values": rev},
        {"id": "cogs", "label": "Cost of Revenue", "unit": "$", "values": cogs},
        {"id": "gross_profit", "label": "Gross Profit", "unit": "$", "values": gp},
        {"id": "rnd", "label": "R&D", "unit": "$", "values": rnd},
        {"id": "operating_income", "label": "Operating Income", "unit": "$", "values": opin},
        {"id": "ebitda", "label": "EBITDA", "unit": "$", "values": ebitda},
        {"id": "net_income", "label": "Net Income", "unit": "$", "values": ni},
        {"id": "diluted_eps", "label": "Diluted EPS", "unit": "$/sh", "values": eps},
        {"id": "dps", "label": "Dividends / sh", "unit": "$/sh", "values": dps},
        {"id": "ocf", "label": "Operating Cash Flow", "unit": "$", "values": ocf},
        {"id": "capex", "label": "Capital Spending", "unit": "$", "values": [abs(x) if x is not None else None for x in capex]},
        {"id": "fcf", "label": "Free Cash Flow", "unit": "$", "values": fcf},
        {"id": "buybacks", "label": "Share Buybacks (cash)", "unit": "$", "values": [abs(x) if x is not None else None for x in bb]},
        {"id": "cash", "label": "Cash & ST Investments", "unit": "$", "values": cash},
        {"id": "short_term_debt", "label": "Short-Term Debt (borrowings)", "unit": "$", "values": std_notes},
        {"id": "long_term_debt", "label": "Long-Term Debt (notes)", "unit": "$", "values": ltd},
        {"id": "lease_liability", "label": "Operating lease liabilities *", "unit": "$", "values": leases},
        {"id": "total_debt", "label": "Total Debt (borrowings + leases) *", "unit": "$", "values": debt},
        {"id": "equity", "label": "Shareholders' Equity", "unit": "$", "values": equity},
        {"id": "assets", "label": "Total Assets", "unit": "$", "values": assets},
        {"id": "liabilities", "label": "Total Liabilities", "unit": "$", "values": liab},
        {"id": "shares", "label": "Shares Outstanding", "unit": "sh", "values": shares},
        {"id": "bvps", "label": "Book Value / sh", "unit": "$/sh", "values": bvps},
        {"id": "section_ratios", "label": "— Rates & margins —", "unit": "section", "values": [None] * len(annuals)},
        {"id": "gross_margin", "label": "Gross Margin", "unit": "%", "values": gm},
        {"id": "op_margin", "label": "Operating Margin", "unit": "%", "values": om},
        {"id": "ebitda_margin", "label": "EBITDA Margin", "unit": "%", "values": em},
        {"id": "net_margin", "label": "Net Profit Margin", "unit": "%", "values": nm},
        {"id": "ocf_margin", "label": "OCF Margin", "unit": "%", "values": ocfm},
        {"id": "fcf_margin", "label": "FCF Margin", "unit": "%", "values": fcfm},
        {"id": "roe", "label": "Return on Equity", "unit": "%", "values": roe},
        {"id": "roa", "label": "Return on Assets", "unit": "%", "values": roa},
        {"id": "roic", "label": "ROIC (NOPAT)", "unit": "%", "values": roic},
        {"id": "debt_equity", "label": "Debt / Equity", "unit": "x", "values": de},
        {"id": "cash_debt", "label": "Cash / Debt", "unit": "x", "values": c2d},
        {"id": "section_growth", "label": "— Growth (YoY) —", "unit": "section", "values": [None] * len(annuals)},
        {"id": "rev_yoy", "label": "Revenue Growth", "unit": "%", "values": _vl_yoy(rev, lag)},
        {"id": "eps_yoy", "label": "EPS Growth", "unit": "%", "values": _vl_yoy(eps, lag)},
        {"id": "ni_yoy", "label": "Net Income Growth", "unit": "%", "values": _vl_yoy(ni, lag)},
        {"id": "fcf_yoy", "label": "FCF Growth", "unit": "%", "values": _vl_yoy(fcf, lag)},
    ]
    footnotes = []
    if any((x or 0) > 0 for x in leases):
        footnotes.append(
            "* Operating lease liabilities are the present value of store, office, "
            "and equipment leases (ASC 842) — not bank debt. Total debt = "
            "interest-bearing borrowings + lease liabilities (Yahoo Finance / "
            "GuruFocus EV convention). A name like LULU can have $0 of notes "
            "and still show lease PV here."
        )
    return {"labels": labels, "rows": rows, "n_years": len(annuals),
            "footnotes": footnotes}


def _vl_series_from_annuals(annuals: list) -> dict:
    """Annual statistical array. Kept so existing callers stay on lag-1 FY labels."""
    return _vl_series_from_rows(annuals, kind="annual")


def _vl_iso(v):
    if v is None:
        return None
    return v.isoformat() if hasattr(v, "isoformat") else v


def _build_fin_sheet(ticker: str) -> dict:
    """Value Line–style sheet payload from company_financials + quotes + meta.
    Pure DB — no SEC, no LLM, no peer scans."""
    tk = (ticker or "").strip().upper()
    if not tk:
        return {"ok": False, "error": "ticker required"}
    _ensure_financials_table()
    annuals = [r for r in _fin_rows_for_ticker(tk, "annual")][::-1]  # oldest→newest
    annuals = annuals[-12:]  # last 12 FYs like Value Line statistical array
    # 16 quarters: show the latest 8, and keep the prior year so YoY (lag 4) fills them.
    quarters = [r for r in _fin_rows_for_ticker(tk, "quarter")][::-1]
    quarters = quarters[-16:]
    if not annuals and not quarters:
        return {"ok": False, "error": f"No financials stored for {tk}. Pull SEC data first."}

    meta = _db_meta([tk]).get(tk) or {}
    # Store only. A missing quote used to run the Yahoo/yfinance cascade
    # on this GET and pin the one worker.
    q = _db_quotes([tk]).get(tk) or {}
    price = _vl_f(q.get("price"))
    entity = None
    if annuals:
        entity = annuals[-1].get("entity_name")
    if not entity and quarters:
        entity = quarters[-1].get("entity_name")
    entity = entity or meta.get("name") or tk

    # Capital structure snapshot from latest annual + price
    L = annuals[-1] if annuals else (quarters[-1] if quarters else {})
    shares = _vl_f(L.get("shares_outstanding")) or _vl_f(L.get("diluted_shares"))
    cash = _vl_cash(L) or 0.0
    debt = _vl_debt(L)
    equity = _vl_f(L.get("stockholders_equity"))
    mktcap = (price * shares) if (price and shares) else None
    ev = (mktcap + (debt or 0.0) - cash) if mktcap is not None else None
    eps = _vl_f(L.get("diluted_eps"))
    ni = _vl_f(L.get("net_income"))
    if eps is None and ni is not None and shares:
        eps = ni / shares
    pe = (price / eps) if (price and eps and eps > 0) else None
    bvps = (equity / shares) if (equity is not None and shares) else None
    pb = (price / bvps) if (price and bvps and bvps > 0) else None
    rev = _vl_f(L.get("revenue"))
    ebitda = _vl_f(L.get("ebitda"))
    fcf = _vl_f(L.get("free_cash_flow"))
    ev_eb = (ev / ebitda) if (ev is not None and ebitda and ebitda > 0) else None
    fcf_y = (fcf / mktcap * 100.0) if (fcf is not None and mktcap and mktcap > 0) else None

    annual_block = (
        _vl_series_from_annuals(annuals)
        if annuals else {"labels": [], "rows": [], "n_years": 0, "footnotes": []}
    )
    # Same row set as the annual array. Compute YoY on the longer window, then
    # show the latest 8 quarters so the table stays the width it already was.
    quarterly = (
        _vl_slice_block(_vl_series_from_rows(quarters, kind="quarter"), 8)
        if quarters else {"labels": [], "rows": [], "n_years": 0, "footnotes": []}
    )
    Q = quarters[-1] if quarters else {}

    return {
        "ok": True,
        "ticker": tk,
        "entity_name": entity,
        "sector": meta.get("sector"),
        "industry": meta.get("industry"),
        "business_summary": _company_business_summary(tk, entity or ""),
        "price": price,
        "as_of_quote": q.get("as_of") or q.get("updated_at"),
        "capital": {
            "market_cap": mktcap,
            "enterprise_value": ev,
            "price": price,
            "pe": pe,
            "pb": pb,
            "ev_ebitda": ev_eb,
            "fcf_yield_pct": fcf_y,
            "cash": cash if cash else _vl_cash(L),
            "borrowings": _dash_borrowings_of(L),
            "lease_liability": _dash_leases_of(L),
            "total_debt": debt,
            "equity": equity,
            "shares": shares,
            "book_value_ps": bvps,
            "revenue_ltm_or_fy": rev,
            "net_income_fy": ni,
            "fcf_fy": fcf,
            "period_end": _vl_iso(L.get("period_end")),
            "fy": L.get("fy"),
            "quarter_period_end": _vl_iso(Q.get("period_end")) if Q else None,
            "quarter_fp": Q.get("fp") if Q else None,
            "quarter_fy": Q.get("fy") if Q else None,
        },
        "annual": annual_block,
        "quarterly": quarterly,
        "footnotes": list(dict.fromkeys(
            list(annual_block.get("footnotes") or [])
            + list(quarterly.get("footnotes") or [])
        )),
        "source": "Postgres company_financials + market_quotes (SEC XBRL pull)",
        "cost": "DB read only · zero LLM · zero SEC on view",
    }


def _fin_sheet_pdf_bytes(sheet: dict) -> bytes:
    """Render a compact Value Line–style PDF from a sheet payload (reportlab)."""
    if not _REPORTLAB_OK:
        raise RuntimeError("reportlab not installed")
    from io import BytesIO
    from reportlab.lib.pagesizes import letter, landscape
    from reportlab.lib import colors
    from reportlab.lib.units import inch
    from reportlab.platypus import (
        SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, HRFlowable,
        Image as RLImage,
    )
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.enums import TA_LEFT, TA_RIGHT, TA_CENTER

    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=landscape(letter),
        leftMargin=0.4 * inch, rightMargin=0.4 * inch,
        topMargin=0.35 * inch, bottomMargin=0.35 * inch,
    )
    styles = getSampleStyleSheet()
    title_s = ParagraphStyle(
        "vl_title", parent=styles["Heading1"], fontSize=14, leading=16,
        spaceAfter=2, textColor=colors.HexColor("#0A1628"))
    sub_s = ParagraphStyle(
        "vl_sub", parent=styles["Normal"], fontSize=8, leading=10,
        textColor=colors.HexColor("#475569"))
    cell_s = ParagraphStyle(
        "vl_cell", parent=styles["Normal"], fontSize=6.5, leading=8,
        alignment=TA_RIGHT)
    lab_s = ParagraphStyle(
        "vl_lab", parent=styles["Normal"], fontSize=6.5, leading=8,
        alignment=TA_LEFT, textColor=colors.HexColor("#0f172a"))
    sec_s = ParagraphStyle(
        "vl_sec", parent=styles["Normal"], fontSize=7, leading=9,
        textColor=colors.HexColor("#0369a1"), fontName="Helvetica-Bold")

    def money(v, unit="$"):
        if v is None:
            return "—"
        try:
            x = float(v)
        except (TypeError, ValueError):
            return "—"
        if unit == "%":
            return f"{x:.1f}%"
        if unit == "x":
            return f"{x:.2f}×"
        if unit == "$/sh":
            return f"${x:,.2f}"
        if unit == "sh":
            if abs(x) >= 1e9:
                return f"{x/1e9:.2f}B"
            if abs(x) >= 1e6:
                return f"{x/1e6:.1f}M"
            return f"{x:,.0f}"
        # $ absolute
        ax = abs(x)
        sign = "-" if x < 0 else ""
        if ax >= 1e12:
            return f"{sign}${ax/1e12:.2f}T"
        if ax >= 1e9:
            return f"{sign}${ax/1e9:.2f}B"
        if ax >= 1e6:
            return f"{sign}${ax/1e6:.1f}M"
        if ax >= 1e3:
            return f"{sign}${ax/1e3:.0f}K"
        return f"{sign}${ax:,.0f}"

    story = []
    try:
        from pathlib import Path as _P
        _logo = _P(__file__).resolve().parent.parent.parent / "branding" / "dga_logo_small.png"
        if not _logo.exists():
            _logo = _P(__file__).resolve().parent.parent / "branding" / "dga_logo_small.png"
        if _logo.exists():
            img = RLImage(str(_logo))
            aspect = (float(img.imageWidth) / float(img.imageHeight or 1)) or 3.53
            h = 0.32 * inch
            story.append(RLImage(str(_logo), width=h * aspect, height=h))
            story.append(Spacer(1, 4))
    except Exception:
        pass
    tk = sheet.get("ticker") or ""
    name = sheet.get("entity_name") or tk
    px = sheet.get("price")
    px_s = f"${px:,.2f}" if px is not None else "—"
    story.append(Paragraph(
        f"{name} <font color='#64748b'>({tk})</font>  ·  Recent price {px_s}",
        title_s))
    ind = " · ".join(x for x in [sheet.get("industry"), sheet.get("sector")] if x)
    cap = sheet.get("capital") or {}
    story.append(Paragraph(
        f"{ind or '—'}  ·  Mkt cap {money(cap.get('market_cap'))}  ·  "
        f"EV {money(cap.get('enterprise_value'))}  ·  P/E {money(cap.get('pe'), 'x')}  ·  "
        f"EV/EBITDA {money(cap.get('ev_ebitda'), 'x')}  ·  Cash {money(cap.get('cash'))}  ·  "
        f"Debt {money(cap.get('total_debt'))}  ·  SEC store (no LLM)",
        sub_s))
    story.append(Spacer(1, 6))
    story.append(HRFlowable(width="100%", thickness=0.6, color=colors.HexColor("#94a3b8")))
    story.append(Spacer(1, 4))

    annual = sheet.get("annual") or {}
    labels = annual.get("labels") or []
    rows = annual.get("rows") or []
    if labels and rows:
        header = [Paragraph("<b>Annual statistical array</b>", lab_s)] + [
            Paragraph(f"<b>{l}</b>", cell_s) for l in labels]
        data = [header]
        for r in rows:
            unit = r.get("unit") or "$"
            if unit == "section":
                data.append([Paragraph(r.get("label") or "", sec_s)] +
                            [""] * len(labels))
                continue
            data.append(
                [Paragraph(r.get("label") or "", lab_s)] +
                [Paragraph(money(v, unit), cell_s) for v in (r.get("values") or [])]
            )
        ncols = 1 + len(labels)
        label_w = 1.55 * inch
        rest = max(0.45 * inch, (10.2 * inch - label_w) / max(len(labels), 1))
        col_w = [label_w] + [rest] * len(labels)
        t = Table(data, colWidths=col_w, repeatRows=1)
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0A1628")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 6.5),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1),
             [colors.white, colors.HexColor("#f8fafc")]),
            ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#e2e8f0")),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 3),
            ("RIGHTPADDING", (0, 0), (-1, -1), 3),
            ("TOPPADDING", (0, 0), (-1, -1), 2),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
        ]))
        story.append(t)

    # The download stays the annual array. Quarterly is chosen on the card.

    story.append(Spacer(1, 8))
    story.append(Paragraph(
        "DGA Capital · Value Line–style sheet from SEC EDGAR XBRL store · "
        "Insert-only warehouse · Not investment advice · Generated on demand",
        sub_s))
    doc.build(story)
    return buf.getvalue()


_FIN_STMT_CACHE: dict = {}
_FIN_STMT_TTL_S = 6 * 3600
# (label, tags, kind, role, note tags). role is line, total, or section.
# A missing tag stays blank — it is not zero. Core P&L lines are always shown.
_STMT_SPECS = {
    "assets": [
        ("Assets", (), "section", "section", ()),
        ("Cash and cash equivalents", ("CashAndCashEquivalentsAtCarryingValue", "Cash"), "instant", "line", ("CashAndCashEquivalentsDisclosureTextBlock", "CashAndCashEquivalentsPolicyTextBlock")),
        ("Short-term investments", ("ShortTermInvestments", "MarketableSecuritiesCurrent"), "instant", "line", ("MarketableSecuritiesDisclosureTextBlock",)),
        ("Receivables", ("AccountsReceivableNetCurrent", "AccountsReceivableNet"), "instant", "line", ("AccountsReceivableDisclosureTextBlock", "ScheduleOfAccountsReceivableTextBlock")),
        ("Inventory", ("InventoryNet", "Inventory"), "instant", "line", ("InventoryDisclosureTextBlock", "InventoryPolicyTextBlock")),
        ("Other current assets", ("OtherAssetsCurrent",), "instant", "line", ()),
        ("Total current assets", ("AssetsCurrent",), "instant", "total", ()),
        ("Property and equipment", ("PropertyPlantAndEquipmentNet",), "instant", "line", ("PropertyPlantAndEquipmentDisclosureTextBlock", "PropertyPlantAndEquipmentPolicyTextBlock")),
        ("Goodwill", ("Goodwill",), "instant", "line", ("GoodwillDisclosureTextBlock", "GoodwillAndIntangibleAssetsDisclosureTextBlock")),
        ("Intangible assets", ("IntangibleAssetsNetExcludingGoodwill", "FiniteLivedIntangibleAssetsNet"), "instant", "line", ("IntangibleAssetsDisclosureTextBlock", "GoodwillAndIntangibleAssetsDisclosureTextBlock")),
        ("Other assets", ("OtherAssetsNoncurrent", "OtherAssets"), "instant", "line", ()),
        ("Total assets", ("Assets",), "instant", "total", ("OrganizationConsolidationAndPresentationOfFinancialStatementsDisclosureTextBlock",)),
    ],
    "liabilities": [
        ("Liabilities", (), "section", "section", ()),
        ("Accounts payable", ("AccountsPayableCurrent", "AccountsPayable"), "instant", "line", ("AccountsPayableAndAccruedLiabilitiesDisclosureTextBlock",)),
        ("Accrued liabilities", ("AccruedLiabilitiesCurrent",), "instant", "line", ("AccountsPayableAndAccruedLiabilitiesDisclosureTextBlock",)),
        ("Short-term borrowings", ("ShortTermBorrowings", "LongTermDebtCurrent", "DebtCurrent"), "instant", "line", ("DebtDisclosureTextBlock", "ShortTermDebtTextBlock")),
        ("Current lease liabilities", ("OperatingLeaseLiabilityCurrent",), "instant", "line", ("LesseeOperatingLeaseLiabilityTextBlock", "LesseeLeaseDescriptionTextBlock")),
        ("Deferred revenue, current", ("ContractWithCustomerLiabilityCurrent", "DeferredRevenueCurrent"), "instant", "line", ("RevenueFromContractWithCustomerPolicyTextBlock", "ContractWithCustomerLiabilityDisclosureTextBlock")),
        ("Other current liabilities", ("OtherLiabilitiesCurrent",), "instant", "line", ()),
        ("Total current liabilities", ("LiabilitiesCurrent",), "instant", "total", ()),
        ("Long-term debt", ("LongTermDebtNoncurrent", "LongTermDebt"), "instant", "line", ("DebtDisclosureTextBlock", "LongTermDebtTextBlock", "ScheduleOfMaturitiesOfLongTermDebtTableTextBlock")),
        ("Lease liabilities", ("OperatingLeaseLiabilityNoncurrent",), "instant", "line", ("LesseeOperatingLeaseLiabilityTextBlock", "LesseeLeaseDescriptionTextBlock")),
        ("Other liabilities", ("OtherLiabilitiesNoncurrent",), "instant", "line", ()),
        ("Total liabilities", ("Liabilities",), "instant", "total", ()),
    ],
    "equity": [
        ("Equity", (), "section", "section", ()),
        ("Common stock and paid-in capital", ("CommonStockValue", "AdditionalPaidInCapital"), "instant", "line", ("StockholdersEquityNoteDisclosureTextBlock",)),
        ("Retained earnings", ("RetainedEarningsAccumulatedDeficit",), "instant", "line", ("StockholdersEquityNoteDisclosureTextBlock",)),
        ("Accumulated other comprehensive income", ("AccumulatedOtherComprehensiveIncomeLossNetOfTax",), "instant", "line", ("OtherComprehensiveIncomeDisclosureTextBlock",)),
        ("Shareholders' equity", ("StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"), "instant", "total", ("StockholdersEquityNoteDisclosureTextBlock",)),
    ],
    "income": [
        ("Revenue", ("RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet", "Revenue"), "duration", "line", ()),
        ("Cost of revenue", ("CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold"), "duration", "line", ()),
        ("Gross income", ("GrossProfit",), "duration", "total", ()),
        ("Operating expenses", (), "section", "section", ()),
        ("Selling, general and administrative", ("SellingGeneralAndAdministrativeExpense",), "duration", "line", ()),
        ("Research and development", ("ResearchAndDevelopmentExpense",), "duration", "line", ()),
        ("Operating income", ("OperatingIncomeLoss",), "duration", "total", ()),
        ("Below operating income", (), "section", "section", ()),
        ("Interest expense", ("InterestExpense",), "duration", "line", ()),
        ("Income before tax", ("IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest", "IncomeLossFromContinuingOperationsBeforeIncomeTaxes"), "duration", "line", ()),
        ("Income tax", ("IncomeTaxExpenseBenefit",), "duration", "line", ()),
        ("Net income", ("NetIncomeLoss",), "duration", "total", ()),
        ("Diluted EPS", ("EarningsPerShareDiluted",), "per_share", "line", ()),
    ],
    "cash_flow": [
        ("Operating", (), "section", "section", ()),
        ("Net income", ("NetIncomeLoss",), "duration", "line", ()),
        ("Depreciation and amortization", ("DepreciationDepletionAndAmortization", "DepreciationAndAmortization"), "duration", "line", ()),
        ("Stock-based compensation", ("ShareBasedCompensation", "AllocatedShareBasedCompensationExpense"), "duration", "line", ()),
        ("Operating cash flow", ("NetCashProvidedByUsedInOperatingActivities",), "duration", "total", ()),
        ("Investing", (), "section", "section", ()),
        ("Capital expenditures", ("PaymentsToAcquirePropertyPlantAndEquipment",), "duration", "line", ()),
        ("Acquisitions", ("PaymentsToAcquireBusinessesNetOfCashAcquired",), "duration", "line", ()),
        ("Investing cash flow", ("NetCashProvidedByUsedInInvestingActivities",), "duration", "total", ()),
        ("Financing", (), "section", "section", ()),
        ("Dividends paid", ("PaymentsOfDividendsCommonStock", "PaymentsOfDividends"), "duration", "line", ()),
        ("Share repurchases", ("PaymentsForRepurchaseOfCommonStock",), "duration", "line", ()),
        ("Financing cash flow", ("NetCashProvidedByUsedInFinancingActivities",), "duration", "total", ()),
    ],
    "comprehensive": [
        ("Net income", ("NetIncomeLoss",), "duration", "line", ()),
        ("Other comprehensive income", ("OtherComprehensiveIncomeLossNetOfTax",), "duration", "line", ()),
        ("Comprehensive income", ("ComprehensiveIncomeNetOfTax",), "duration", "total", ()),
    ],
}
_INCOME_ALWAYS = {
    "Revenue", "Cost of revenue", "Gross income",
    "Selling, general and administrative", "Operating income",
}
_DEBT_MATURITY = (
    ("Due within one year", ("LongTermDebtMaturitiesRepaymentsOfPrincipalInNextTwelveMonths", "LongTermDebtMaturitiesRepaymentsOfPrincipalInYearOne")),
    ("Year 2", ("LongTermDebtMaturitiesRepaymentsOfPrincipalInYearTwo",)),
    ("Year 3", ("LongTermDebtMaturitiesRepaymentsOfPrincipalInYearThree",)),
    ("Year 4", ("LongTermDebtMaturitiesRepaymentsOfPrincipalInYearFour",)),
    ("Year 5", ("LongTermDebtMaturitiesRepaymentsOfPrincipalInYearFive",)),
    ("Thereafter", ("LongTermDebtMaturitiesRepaymentsOfPrincipalAfterYearFive",)),
)


def _stmt_line_value(facts: dict, tags: tuple, fy: int, kind: str):
    import sec_edgar_xbrl as edgar
    if kind == "per_share":
        units = ("USD/shares", "USD/share")
        picker = edgar._pick_annual
    elif kind == "instant":
        units = ("USD",)
        picker = edgar._pick_annual_instant
    else:
        units = ("USD",)
        picker = edgar._pick_annual
    for tag in tags:
        rows = edgar._iter_facts(facts, tag, units)
        hit = picker(rows, fy) if rows else None
        if hit is not None and hit.get("val") is not None:
            try:
                return float(hit["val"])
            except (TypeError, ValueError):
                continue
    return None


def _plain_note(raw: str, limit: int = 1400) -> str:
    text = re.sub(r"(?is)<script[^>]*>.*?</script>", " ", raw or "")
    text = re.sub(r"(?is)<style[^>]*>.*?</style>", " ", text)
    text = re.sub(r"(?is)<[^>]+>", " ", text)
    text = (
        text.replace("&nbsp;", " ").replace("&#160;", " ")
        .replace("&#8217;", "'").replace("&#8220;", '"').replace("&#8221;", '"')
        .replace("&amp;", "&")
    )
    text = re.sub(r"&#\d+;", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].strip() + "…"


def _latest_text_block(facts: dict, tags: tuple) -> str:
    us = ((facts or {}).get("facts") or {}).get("us-gaap") or {}
    best = ""
    best_filed = ""
    for tag in tags:
        units = ((us.get(tag) or {}).get("units") or {})
        for rows in units.values():
            if not isinstance(rows, list):
                continue
            for row in rows:
                if row.get("form") not in ("10-K", "10-K/A"):
                    continue
                val = row.get("val")
                if not isinstance(val, str) or len(val) < 40:
                    continue
                filed = str(row.get("filed") or "")
                if filed >= best_filed:
                    best_filed = filed
                    best = val
    return _plain_note(best)


def _debt_maturity_note(facts: dict, fy: int) -> str:
    bits = []
    for label, tags in _DEBT_MATURITY:
        val = _stmt_line_value(facts, tags, fy, "instant")
        if val is None:
            continue
        bits.append(f"{label}: ${val:,.0f}")
    if not bits:
        return ""
    return "Debt maturities (latest year in this table). " + "; ".join(bits) + "."


def _add_ebit_lines(facts: dict, periods: list, lines: list, value_at=None) -> list:
    """EBIT when it is not the same as operating income. EBITDA when D&A is filed."""
    if value_at is None:
        def value_at(tags, kind, period):
            return _stmt_line_value(facts, tags, period, kind)
    oi = next((ln["values"] for ln in lines if ln.get("label") == "Operating income"), None)
    ebit_tags = (
        "IncomeLossFromContinuingOperationsBeforeInterestExpenseInterestIncomeIncomeTaxesExtraordinaryItemsNoncontrollingInterestsMinorityInterestsNetOfTax",
    )
    ebit_vals = [value_at(ebit_tags, "duration", period) for period in periods]
    if any(v is not None for v in ebit_vals) and ebit_vals != oi:
        lines.append({"label": "EBIT", "unit": "$", "role": "total", "values": ebit_vals, "note": ""})
    da = [
        value_at(
            ("DepreciationDepletionAndAmortization", "DepreciationAndAmortization"),
            "duration",
            period,
        )
        for period in periods
    ]
    base = ebit_vals if any(v is not None for v in ebit_vals) else oi
    if base and any(v is not None for v in da):
        ebitda = []
        for a, b in zip(base, da):
            if a is None and b is None:
                ebitda.append(None)
            else:
                ebitda.append((a or 0.0) + abs(b or 0.0))
        lines.append({
            "label": "EBITDA", "unit": "$", "role": "total", "values": ebitda,
            "note": "Operating income (or EBIT) plus depreciation and amortization.",
        })
    return lines


def _cash_flow_with_total(lines: list) -> list:
    """Section the three cash-flow totals, then sum them."""
    def vals(label):
        for ln in lines:
            if ln.get("label") == label:
                return list(ln.get("values") or [])
        return []
    ocf, inv, fin = vals("Operating cash flow"), vals("Investing cash flow"), vals("Financing cash flow")
    n = max(len(ocf), len(inv), len(fin))
    total = []
    for i in range(n):
        parts = [
            ocf[i] if i < len(ocf) else None,
            inv[i] if i < len(inv) else None,
            fin[i] if i < len(fin) else None,
        ]
        if all(p is None for p in parts):
            total.append(None)
        else:
            total.append(sum(p or 0.0 for p in parts))
    lines.append({
        "label": "Free cash flow",
        "unit": "$",
        "role": "total",
        "values": total,
        "note": (
            "Operating cash flow plus investing cash flow plus financing cash flow. "
            "That is the net cash those three sections produced, before exchange-rate effects."
        ),
    })
    return lines


def _statement_tables(facts: dict, n_years: int = 5) -> dict:
    import sec_edgar_xbrl as edgar
    found = set()
    for tag in ("Assets", "NetIncomeLoss", "Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax"):
        for row in edgar._iter_facts(facts, tag, ("USD",)):
            if row.get("form") == "10-K" and row.get("fp") == "FY" and row.get("fy"):
                found.add(int(row["fy"]))
    years = sorted(found)[-n_years:]
    latest_fy = years[-1] if years else None
    out = {"years": [f"FY{y}" for y in years], "fy": years}

    def build(key: str) -> list:
        lines = []
        for label, tags, kind, role, note_tags in _STMT_SPECS[key]:
            if role == "section":
                lines.append({"label": label, "unit": "section", "role": "section", "values": []})
                continue
            vals = [_stmt_line_value(facts, tags, fy, kind) for fy in years] if tags else [None] * len(years)
            keep = any(v is not None for v in vals) or label in _INCOME_ALWAYS
            if not keep:
                continue
            note = _latest_text_block(facts, note_tags) if note_tags else ""
            if label == "Long-term debt" and latest_fy:
                mat = _debt_maturity_note(facts, latest_fy)
                note = (note + " " + mat).strip()
            unit = "$/sh" if kind == "per_share" else "$"
            lines.append({
                "label": label, "unit": unit, "role": role,
                "values": vals, "note": note,
            })
        return lines

    out["assets"] = build("assets")
    out["liabilities"] = build("liabilities")
    out["equity"] = build("equity")
    out["balance"] = out["assets"] + out["liabilities"] + out["equity"]
    out["income"] = _place_operating_extras(_add_ebit_lines(facts, years, build("income")))
    out["cash_flow"] = _cash_flow_with_total(build("cash_flow"))
    out["comprehensive"] = build("comprehensive")
    return out


def _place_operating_extras(income: list) -> list:
    """Keep EBIT and EBITDA with the operating block, before the next section."""
    extras = [ln for ln in income if ln.get("label") in ("EBIT", "EBITDA")]
    rest = [ln for ln in income if ln.get("label") not in ("EBIT", "EBITDA")]
    idx = next((i for i, ln in enumerate(rest) if ln.get("label") == "Below operating income"), None)
    if idx is None:
        return rest + extras
    return rest[:idx] + extras + rest[idx:]


_STMT_ANCHORS = (
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "Revenues", "SalesRevenueNet", "Revenue", "NetIncomeLoss",
)


def _stmt_tag_rows(facts: dict, tags: tuple, units: tuple) -> list:
    import sec_edgar_xbrl as edgar
    rows = []
    for tag in tags:
        rows.extend(edgar._iter_facts(facts, tag, units))
    return rows


def _latest_span(rows: list, end: str, lo: int, hi: int):
    import sec_edgar_xbrl as edgar
    best = None
    best_filed = ""
    for row in rows:
        if (row.get("end") or "") != end:
            continue
        span = edgar._days(row.get("start") or "", end)
        if not (lo <= span <= hi):
            continue
        filed = str(row.get("filed") or "")
        if best is None or filed >= best_filed:
            best = row
            best_filed = filed
    return best


def _fact_float(row) -> float | None:
    if not row or row.get("val") is None or isinstance(row.get("val"), str):
        return None
    try:
        return float(row["val"])
    except (TypeError, ValueError):
        return None


def _anchor_spans(facts: dict) -> tuple:
    """Quarter-end → start, and fiscal-year-end → start, from core income tags."""
    import sec_edgar_xbrl as edgar
    quarters: dict = {}
    annuals: dict = {}
    for row in _stmt_tag_rows(facts, _STMT_ANCHORS, ("USD",)):
        end = row.get("end") or ""
        start = row.get("start") or ""
        if not end:
            continue
        span = edgar._days(start, end)
        filed = str(row.get("filed") or "")
        bucket = quarters if 80 <= span <= 100 else annuals if 340 <= span <= 380 else None
        if bucket is None:
            continue
        prev = bucket.get(end)
        if prev is None or filed >= prev[1]:
            bucket[end] = (start, filed)
    return (
        {end: start for end, (start, _filed) in quarters.items()},
        {end: start for end, (start, _filed) in annuals.items()},
    )


def _quarter_columns(facts: dict, n_quarters: int = 8) -> tuple:
    """Oldest → newest columns. A missing standalone Q4 is the year-end column."""
    q_start, a_start = _anchor_spans(facts)
    columns = [{"end": end, "derived": False} for end in q_start]
    for end, start in a_start.items():
        if end in q_start:
            continue
        interims = [e for e in q_start if start < e < end]
        if len(interims) >= 3:
            columns.append({"end": end, "derived": True})
    columns.sort(key=lambda col: col["end"])
    columns = columns[-max(1, int(n_quarters or 8)):]
    labels = []
    for col in columns:
        end = col["end"]
        try:
            month = int(end[5:7])
            label = f"Q{(month - 1) // 3 + 1}'{end[2:4]}"
        except (TypeError, ValueError):
            label = end
        col["label"] = label
        labels.append(label)
    counts: dict = {}
    for label in labels:
        counts[label] = counts.get(label, 0) + 1
    for col in columns:
        if counts.get(col["label"], 0) > 1:
            col["label"] = f"{col['label']} {col['end'][:7]}"
    return columns, a_start


def _cash_discrete_map(rows: list) -> dict:
    """Discrete quarter from year-to-date cash-flow facts that share a start."""
    import sec_edgar_xbrl as edgar
    ytd: dict = {}
    for row in rows:
        end = row.get("end") or ""
        start = row.get("start") or ""
        span = edgar._days(start, end)
        val = _fact_float(row)
        if not end or span <= 0 or val is None:
            continue
        filed = str(row.get("filed") or "")
        cur = ytd.get(end)
        if cur is None or span > cur[1] or (span == cur[1] and filed >= cur[3]):
            ytd[end] = (start, span, val, filed)
    out = {}
    for end in sorted(ytd):
        start, _span, val, _filed = ytd[end]
        prev = None
        for earlier in sorted(ytd):
            if earlier < end and ytd[earlier][0] == start:
                prev = earlier
        out[end] = (val - ytd[prev][2]) if prev is not None else val
    return out


def _discrete_flow_value(tag_rows: list, end: str, annual_starts: dict):
    """Three-month fact when filed. Otherwise fiscal year minus the interim quarters."""
    import sec_edgar_xbrl as edgar
    for rows in tag_rows:
        hit = _fact_float(_latest_span(rows, end, 80, 100))
        if hit is not None:
            return hit
    fyv = None
    start = annual_starts.get(end)
    for rows in tag_rows:
        ann = _latest_span(rows, end, 340, 380)
        hit = _fact_float(ann)
        if hit is None:
            continue
        fyv = hit
        if ann and ann.get("start"):
            start = ann.get("start")
        break
    if fyv is None or not start:
        return None
    interims = set()
    for rows in tag_rows:
        for row in rows:
            q_end = row.get("end") or ""
            if start < q_end < end and 80 <= edgar._days(row.get("start") or "", q_end) <= 100:
                interims.add(q_end)
    if len(interims) < 3:
        return None
    parts = []
    for q_end in sorted(interims):
        qv = None
        for rows in tag_rows:
            qv = _fact_float(_latest_span(rows, q_end, 80, 100))
            if qv is not None:
                break
        if qv is None:
            return None
        parts.append(qv)
    return fyv - sum(parts)


def _instant_at(rows: list, end: str):
    import sec_edgar_xbrl as edgar
    from datetime import datetime
    hit = edgar._pick_instant_near(rows, end)
    val = _fact_float(hit)
    if val is None or not hit:
        return None
    try:
        left = datetime.strptime(hit.get("end") or "", "%Y-%m-%d").date()
        right = datetime.strptime(end, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None
    if abs((left - right).days) > 7:
        return None
    return val


def _values_for_columns(facts, tags, kind, columns, annual_starts, flow: str) -> list:
    if not tags:
        return [None] * len(columns)
    units = ("USD/shares", "USD/share") if kind == "per_share" else ("USD",)
    import sec_edgar_xbrl as edgar
    tag_rows = [edgar._iter_facts(facts, tag, units) for tag in tags]
    if kind == "instant":
        out = []
        for col in columns:
            val = None
            for rows in tag_rows:
                val = _instant_at(rows, col["end"])
                if val is not None:
                    break
            out.append(val)
        return out
    if flow == "cash":
        maps = [_cash_discrete_map(rows) for rows in tag_rows]
        out = []
        for col in columns:
            val = None
            for mp in maps:
                if col["end"] in mp:
                    val = mp[col["end"]]
                    break
            out.append(val)
        return out
    return [
        _discrete_flow_value(tag_rows, col["end"], annual_starts)
        for col in columns
    ]


def _append_ttm(lines: list, *, instant: bool) -> list:
    """Flows sum the last four quarters. A balance-sheet line keeps the latest instant."""
    for ln in lines:
        if ln.get("unit") == "section" or ln.get("role") == "section":
            continue
        vals = list(ln.get("values") or [])
        if instant:
            ttm = vals[-1] if vals else None
        else:
            tail = vals[-4:]
            ttm = sum(tail) if len(tail) == 4 and all(v is not None for v in tail) else None
        ln["values"] = vals + [ttm]
    return lines


def _quarterly_statement_tables(facts: dict, n_quarters: int = 8) -> dict:
    """Same statement lines as the annual array, for recent quarters plus TTM."""
    columns, annual_starts = _quarter_columns(facts, n_quarters)
    note = (
        "Recent quarters from SEC company facts. "
        "TTM on the income statement, cash flow, comprehensive income, and diluted EPS "
        "is the sum of the last four quarters, and only when all four are filed. "
        "On the balance sheet, TTM is the latest quarter-end. "
        "A fourth quarter with no standalone filing is the fiscal year minus the first three quarters. "
        "A blank cell means that tag was not filed."
    )
    empty = {
        "labels": [], "assets": [], "liabilities": [], "equity": [],
        "balance": [], "income": [], "cash_flow": [], "comprehensive": [],
        "note": "No quarterly facts in the SEC company file.",
    }
    if not columns:
        return empty

    def build(key: str) -> list:
        flow = "cash" if key == "cash_flow" else "duration"
        lines = []
        for label, tags, kind, role, _note_tags in _STMT_SPECS[key]:
            if role == "section":
                lines.append({"label": label, "unit": "section", "role": "section", "values": []})
                continue
            vals = (
                _values_for_columns(facts, tags, kind, columns, annual_starts, flow)
                if tags else [None] * len(columns)
            )
            if not any(v is not None for v in vals) and label not in _INCOME_ALWAYS:
                continue
            unit = "$/sh" if kind == "per_share" else "$"
            lines.append({
                "label": label, "unit": unit, "role": role, "values": vals, "note": "",
            })
        return lines

    def flow_value(tags, kind, col):
        vals = _values_for_columns(facts, tags, kind, [col], annual_starts, "duration")
        return vals[0] if vals else None

    assets = build("assets")
    liabilities = build("liabilities")
    equity = build("equity")
    income = _place_operating_extras(_add_ebit_lines(
        facts, columns, build("income"), value_at=flow_value,
    ))
    cash_flow = _cash_flow_with_total(build("cash_flow"))
    comprehensive = build("comprehensive")
    _append_ttm(assets, instant=True)
    _append_ttm(liabilities, instant=True)
    _append_ttm(equity, instant=True)
    _append_ttm(income, instant=False)
    _append_ttm(cash_flow, instant=False)
    _append_ttm(comprehensive, instant=False)
    return {
        "labels": [col["label"] for col in columns] + ["TTM"],
        "assets": assets,
        "liabilities": liabilities,
        "equity": equity,
        "balance": assets + liabilities + equity,
        "income": income,
        "cash_flow": cash_flow,
        "comprehensive": comprehensive,
        "note": note,
    }


@app.post("/api/financials/{ticker}/foreign")
def financials_foreign_pull(ticker: str, request: Request):
    """Pull one foreign name from the 20-F/40-F or Yahoo and say where it came from.

    A US 10-K is not pulled here. Rows that come back are stored for the dashboard.
    """
    claims = _claims_or_401(request)
    if claims.get("role") not in ("gp", "admin"):
        raise HTTPException(403, "GP only")
    tk = (ticker or "").strip().upper()
    if not tk:
        raise HTTPException(400, "ticker required")
    import issuer_profile as _ip
    import foreign_financials as _ff
    try:
        if _PSYCOPG2_OK and os.environ.get("DATABASE_URL"):
            profile = _ip.cached_issuer_profile(tk, _fund_conn)
        else:
            profile = _ip.get_issuer_profile(tk, conn=None)
    except Exception as exc:
        return {"ok": False, "ticker": tk, "error": f"Could not classify {tk}: {exc!s:.160}",
                "where_lines": [], "rows": [], "banners": [], "errors": []}
    if _ff.route_for(profile) != "foreign":
        view = _ff.desk_view(tk, profile, {"rows": [], "source_summary": {}, "errors": []})
        view["ok"] = False
        view["error"] = view["where_lines"][0] if view.get("where_lines") else (
            f"{tk} is a US filer. Use the dashboard.")
        return view
    try:
        res = _ff.get_foreign_financials(tk, profile)
    except Exception as exc:
        return {"ok": False, "ticker": tk, "entity_name": profile.get("name") or tk,
                "where_lines": [f"Pull failed: {exc!s:.160}"],
                "rows": [], "banners": [], "errors": [str(exc)[:160]]}
    view = _ff.desk_view(tk, profile, res)
    if view.get("rows"):
        try:
            view["stored"] = int(_store_financials_rows(
                tk, res.get("cik"), res.get("entity_name"), res.get("rows") or [],
                overwrite=False) or 0)
        except Exception as exc:
            view.setdefault("errors", []).append(f"store: {exc!s:.120}")
            view["stored"] = 0
    else:
        view["ok"] = False
        view["error"] = (view.get("errors") or ["No figures returned"])[0]
        view["stored"] = 0
    return view


@app.get("/api/financials/{ticker}/statements")
def financials_statements(ticker: str, request: Request):
    """Annual and quarterly statement lines. SEC companyfacts, cached six hours.

    Not called when the Value Line card first paints — only when a total is
    opened or a statement is chosen. Quarterly adds a TTM column.
    """
    claims = _claims_or_401(request)
    if claims.get("role") not in ("gp", "admin"):
        raise HTTPException(403, "GP only")
    tk = (ticker or "").strip().upper()
    if not tk:
        raise HTTPException(400, "ticker required")
    hit = _FIN_STMT_CACHE.get(tk)
    if hit and (time.time() - hit[0]) < _FIN_STMT_TTL_S:
        return hit[1]
    try:
        import sec_edgar_xbrl as edgar
        ua = analyst.get_sec_user_agent()
        cik = edgar.resolve_cik(tk, user_agent=ua)
        facts = edgar.fetch_company_facts(cik, user_agent=ua)
        tables = _statement_tables(facts, 5)
        try:
            quarterly = _quarterly_statement_tables(facts, 8)
        except Exception as qe:
            print(f"[fin-stmt] {tk} quarterly: {qe!s:.160}", flush=True)
            quarterly = {
                "labels": [], "assets": [], "liabilities": [], "equity": [],
                "balance": [], "income": [], "cash_flow": [], "comprehensive": [],
                "note": "Quarterly statement lines could not be built from this filing.",
            }
    except Exception as e:
        print(f"[fin-stmt] {tk}: {e!s:.160}", flush=True)
        return {"ok": False, "ticker": tk, "error": f"Could not read SEC statements for {tk}."}
    payload = {"ok": True, "ticker": tk, **tables, "quarterly": quarterly,
               "note": "Last five fiscal years from the 10-K. A blank line means the company did not file that tag."}
    _FIN_STMT_CACHE[tk] = (time.time(), payload)
    return payload


@app.get("/api/financials/{ticker}/sheet")
def financials_valueline_sheet(ticker: str, request: Request):
    """Value Line–style financial sheet (JSON). Pure DB — free, no LLM, no SEC."""
    claims = _claims_or_401(request)
    if claims.get("role") not in ("gp", "admin"):
        raise HTTPException(403, "GP only")
    sheet = _build_fin_sheet(ticker)
    if not sheet.get("ok"):
        return JSONResponse(sheet, status_code=404 if "No financials" in (sheet.get("error") or "") else 400)
    return sheet


@app.get("/api/financials/{ticker}/sheet.pdf")
def financials_valueline_pdf(ticker: str, request: Request):
    """On-demand PDF of the Value Line sheet. CPU only when clicked — not scheduled."""
    claims = _claims_or_401(request)
    if claims.get("role") not in ("gp", "admin"):
        raise HTTPException(403, "GP only")
    if not _REPORTLAB_OK:
        raise HTTPException(400, "PDF engine (reportlab) not installed on this server")
    sheet = _build_fin_sheet(ticker)
    if not sheet.get("ok"):
        raise HTTPException(404, sheet.get("error") or "not found")
    try:
        pdf = _fin_sheet_pdf_bytes(sheet)
    except Exception as e:
        raise HTTPException(500, f"PDF render failed: {e!s:.160}")
    tk = sheet.get("ticker") or ticker.upper()
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="{tk}_DGA_Financials_Sheet.pdf"',
            "Cache-Control": "private, max-age=120",
        },
    )


# ── Interactive price chart (GuruFocus-style) — Yahoo history, durable cache ─
# Daily bars persist in price_history so range clicks are instant DB reads.
# Intraday (5D) is fetched live with a short in-memory TTL (not worth persisting
# at minute granularity). All pure market data — ZERO LLM tokens.
_PRICE_SYNC_TS: dict[str, float] = {}     # symbol -> last daily-sync epoch (throttle)
_INTRADAY_CACHE: dict[str, tuple] = {}    # symbol -> (epoch, [points])
_PRICE_SYNC_MIN_S = 3 * 3600              # re-sync a symbol's daily tail at most every 3h
_INTRADAY_TTL_S = 120                     # 5D intraday cache lifetime


def _sync_price_history(tk: str) -> None:
    """Fetch the missing daily-bar tail for tk from Yahoo/free sources and upsert it.
    Throttled per-symbol; first call backfills ~11 years. Best-effort: any
    failure leaves whatever is already stored intact (still served below)."""
    from datetime import date as _date, timedelta as _td
    if not (_PSYCOPG2_OK and os.environ.get("DATABASE_URL")):
        return
    now = time.time()
    if now - _PRICE_SYNC_TS.get(tk, 0) < _PRICE_SYNC_MIN_S:
        return                                   # synced recently — serve from DB
    _PRICE_SYNC_TS[tk] = now                      # set before the call (avoid stampede)
    try:
        import market_data as _md
        _ensure_market_tables()
        with _fund_conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT max(d) FROM price_history WHERE symbol=%s", (tk,))
            last_d = cur.fetchone()[0]
        today = _date.today()
        if last_d is None:
            start = (today - _td(days=3700)).isoformat()      # ~11y backfill
        elif last_d >= today - _td(days=1):
            return                                            # already current
        else:
            start = last_d.isoformat()                        # tail only
        bars = _md.get_price_history(_resolve_ticker_alias(tk), interval="daily",
                                     start=start, end=today.isoformat())
        if not bars:
            return
        src = "yahoo"
        with _fund_conn() as conn, conn.cursor() as cur:
            for b in bars:
                if not b.get("date") or b.get("close") is None:
                    continue
                cur.execute("""INSERT INTO price_history (symbol, d, close, source, updated_at)
                               VALUES (%s,%s,%s,%s, now())
                               ON CONFLICT (symbol, d) DO UPDATE SET
                                 close=EXCLUDED.close, source=EXCLUDED.source,
                                 updated_at=now()""",
                            (tk, b["date"], b["close"], src))
            conn.commit()
    except Exception as e:
        print(f"[price-hist] sync {tk} failed: {e!s:.160}", flush=True)


def _price_stats(pts: list, range_label: str) -> dict:
    """Window change + above-low / below-high, from a [{t,c}] series."""
    closes = [p["c"] for p in pts if p.get("c") is not None]
    if len(closes) < 2:
        return {}
    first, last = closes[0], closes[-1]
    lo, hi = min(closes), max(closes)
    pct = lambda a, b: ((b - a) / a * 100.0) if a else None
    return {
        "last": round(last, 2),
        "range_low": round(lo, 2), "range_high": round(hi, 2),
        "change_pct": (round(pct(first, last), 2) if pct(first, last) is not None else None),
        "change_label": range_label,
        "above_low_pct": (round(pct(lo, last), 2) if pct(lo, last) is not None else None),
        "below_high_pct": (round(pct(hi, last), 2) if pct(hi, last) is not None else None),
    }


@app.get("/api/financials/{ticker}/price-history")
def financials_price_history(ticker: str, request: Request, range: str = "YTD"):
    """Interactive-chart price series for one ticker. Daily bars from the durable
    price_history store (Yahoo-synced); 5D from live intraday. Pure market
    data — no LLM. Returns {ok, ticker, range, points:[{t,c}], stats{...}}."""
    from datetime import date as _date, timedelta as _td, datetime as _dt
    claims = _claims_or_401(request)
    if claims.get("role") not in ("gp", "admin"):
        raise HTTPException(403, "GP only")
    tk = ticker.upper().strip()
    rng = (range or "YTD").upper()

    # ── 5D → live intraday (15-min bars), short TTL cache ─────────────────
    if rng == "5D":
        cached = _INTRADAY_CACHE.get(tk)
        if cached and (time.time() - cached[0]) < _INTRADAY_TTL_S:
            pts = cached[1]
        else:
            pts = []
            try:
                import market_data as _md
                bars = _md.get_intraday(tk)            # Yahoo v8 chart (free)
                pts = [{"t": b["time"], "c": b["close"]}
                       for b in (bars or []) if b.get("close") is not None]
                _INTRADAY_CACHE[tk] = (time.time(), pts)
            except Exception as e:
                print(f"[price-hist] intraday {tk} failed: {e!s:.140}", flush=True)
        if not pts:
            # Intraday unavailable (e.g. weekend / unsupported) → fall back to the
            # last ~7 daily closes from the store so the 5D button still plots.
            _sync_price_history(tk)
            try:
                with _fund_conn() as conn, conn.cursor() as cur:
                    cur.execute("SELECT d, close FROM price_history WHERE symbol=%s "
                                "ORDER BY d DESC LIMIT 7", (tk,))
                    daily = [{"t": d.isoformat(), "c": float(c)}
                             for d, c in cur.fetchall()][::-1]
                if len(daily) >= 2:
                    return {"ok": True, "ticker": tk, "range": "5D", "points": daily,
                            "stats": _price_stats(daily, "5D"), "intraday": False}
            except Exception as e:
                print(f"[price-hist] 5D daily-fallback {tk} failed: {e!s:.140}", flush=True)
            return {"ok": False, "error": f"No intraday data for {tk} "
                                          f"(market may be closed or symbol unsupported)."}
        return {"ok": True, "ticker": tk, "range": "5D", "points": pts,
                "stats": _price_stats(pts, "5D"), "intraday": True}

    # ── Daily ranges → durable store. Don't block the GET on Yahoo tail
    #     (mobile YTD was ~5s). Sync in a daemon when we already have bars.
    nstore = 0
    try:
        with _fund_conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM price_history WHERE upper(symbol)=%s", (tk,))
            nstore = int((cur.fetchone() or [0])[0] or 0)
    except Exception:
        nstore = 0
    if nstore == 0:
        _sync_price_history(tk)
    else:
        try:
            threading.Thread(target=_sync_price_history, args=(tk,), daemon=True,
                             name=f"px-sync-{tk}").start()
        except Exception:
            pass
    today = _date.today()
    if rng == "YTD":
        start_d = _date(today.year, 1, 1)
    elif rng == "ALL":
        start_d = None
    else:
        _days = {"1M": 31, "3M": 92, "1Y": 366, "3Y": 1096,
                 "5Y": 1827, "10Y": 3653}.get(rng, 366)
        start_d = today - _td(days=_days)

    pts = []
    try:
        with _fund_conn() as conn, conn.cursor() as cur:
            if start_d is None:
                cur.execute("SELECT d, close FROM price_history WHERE symbol=%s "
                            "ORDER BY d ASC", (tk,))
            else:
                cur.execute("SELECT d, close FROM price_history WHERE symbol=%s "
                            "AND d >= %s ORDER BY d ASC", (tk, start_d.isoformat()))
            for d, c in cur.fetchall():
                pts.append({"t": d.isoformat(), "c": float(c)})
    except Exception as e:
        print(f"[price-hist] read {tk} failed: {e!s:.140}", flush=True)

    if not pts:
        return {"ok": False, "error": f"No price history stored for {tk} yet — "
                                      f"Yahoo/history unavailable or the symbol is unsupported."}
    return {"ok": True, "ticker": tk, "range": rng, "points": pts,
            "stats": _price_stats(pts, rng)}

