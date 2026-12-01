"""
SEC EDGAR XBRL Data Fetcher
----------------------------
Pulls clean, filing-accurate financial data from the SEC EDGAR XBRL
companyfacts + submissions APIs and maps US-GAAP tags to a canonical set
of metrics used by the DGA research report.

Data sources (all free, no API key):
  - https://www.sec.gov/files/company_tickers.json          (ticker -> CIK map)
  - https://data.sec.gov/submissions/CIK{10-digit}.json    (filing history)
  - https://data.sec.gov/api/xbrl/companyfacts/CIK{10-digit}.json  (XBRL facts)

Design notes on mapping accuracy:
  * Revenue has several tags. We try them in priority order and keep the one
    that actually has data for the target period.
  * Income-statement facts have a DURATION (start..end). For quarterly
    filings we must pick 3-month durations (~88-95 days) to avoid YTD
    numbers bleeding in. For annuals we pick ~365 day durations flagged
    fp=FY on a 10-K.
  * Balance-sheet facts are INSTANT (end only). We pick the value whose
    `end` date matches the target period-end most closely.
  * We cross-reference `accn` (accession number) with the latest 10-K / 10-Q
    filings from the submissions feed to make sure we are reading the
    number *as reported in that filing*.
"""

from __future__ import annotations

import os

import json
import os
import time
from datetime import date, datetime, timedelta
from typing import Any, Iterable

import requests


# SEC requires an identifying User-Agent for automated access.
# See: https://www.sec.gov/os/accessing-edgar-data
#
# We read it from SEC_USER_AGENT at call time so nothing PII-related is
# hard-coded in source. Callers can also pass `user_agent=...` explicitly.
def _resolve_user_agent(user_agent: str | None) -> str:
    if user_agent:
        return user_agent
    env_val = os.environ.get("SEC_USER_AGENT", "").strip()
    if env_val:
        return env_val
    raise RuntimeError(
        "SEC requires an identifying User-Agent. "
        "Set SEC_USER_AGENT in your environment (or .env), e.g. "
        "SEC_USER_AGENT='Your Name your.email@example.com', "
        "or pass user_agent=... to this function."
    )

BASE_SUBMISSIONS = "https://data.sec.gov/submissions/CIK{cik}.json"
BASE_COMPANYFACTS = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
TICKER_MAP_URL = "https://www.sec.gov/files/company_tickers.json"


# ---------------------------------------------------------------------------
# Tag priority lists (higher = preferred). These cover ~95% of US filers.
# ---------------------------------------------------------------------------
TAG_PRIORITIES: dict[str, list[str]] = {
    # Banks: prefer interest income over ASC-606 contract revenue (fee fragment).
    "Revenue": [
        "InterestAndDividendIncomeOperating",
        "Revenues",
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "RevenueFromContractWithCustomerIncludingAssessedTax",
        "SalesRevenueNet",
        "SalesRevenueGoodsNet",
        "SalesRevenueServicesNet",
        "RevenueNotFromContractWithCustomerExcludingInterestIncome",
    ],
    "InterestIncome": [
        "InterestAndDividendIncomeOperating",
        "InterestAndFeeIncomeLoansAndLeases",
    ],
    "NetInterestIncome": [
        "InterestIncomeExpenseNet",
        "InterestIncomeExpenseAfterProvisionForLoanLoss",
    ],
    "NoninterestIncome": [
        "NoninterestIncome",
        "NoninterestIncomeOtherOperatingIncome",
    ],
    "CostOfRevenue": [
        "CostOfRevenue",
        "CostOfGoodsAndServicesSold",
        "CostOfGoodsSold",
        "CostOfServices",
        "InterestExpenseOperating",
    ],
    "GrossProfit": [
        "GrossProfit",
        "InterestIncomeExpenseNet",
    ],
    "OperatingIncome": [
        "OperatingIncomeLoss",
        "InterestIncomeExpenseAfterProvisionForLoanLoss",
    ],
    "NetIncome": [
        "NetIncomeLoss",
        "ProfitLoss",
        "NetIncomeLossAvailableToCommonStockholdersBasic",
    ],
    "ComprehensiveIncome": [
        "ComprehensiveIncomeNetOfTax",
        "ComprehensiveIncomeNetOfTaxIncludingPortionAttributableToNoncontrollingInterest",
    ],
    "OtherComprehensiveIncome": [
        "OtherComprehensiveIncomeLossNetOfTax",
        "OtherComprehensiveIncomeLossNetOfTaxPortionAttributableToParent",
    ],
    "DilutedEPS": [
        "EarningsPerShareDiluted",
        "IncomeLossFromContinuingOperationsPerDilutedShare",
    ],
    "BasicEPS": [
        "EarningsPerShareBasic",
    ],
    "OperatingCashFlow": [
        "NetCashProvidedByUsedInOperatingActivities",
        "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
    ],
    "CapEx": [
        "PaymentsToAcquirePropertyPlantAndEquipment",
        "PaymentsToAcquireProductiveAssets",
    ],
    "Cash": [
        "CashAndCashEquivalentsAtCarryingValue",
        "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
        "Cash",
    ],
    "ShortTermInvestments": [
        "ShortTermInvestments",
        "MarketableSecuritiesCurrent",
    ],
    "TotalAssets": [
        "Assets",
    ],
    "TotalLiabilities": [
        "Liabilities",
    ],
    "StockholdersEquity": [
        "StockholdersEquity",
        "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
    ],
    "LongTermDebt": [
        "LongTermDebtNoncurrent",
        "LongTermDebt",
        "LongTermNotesPayable",
    ],
    "ShortTermDebt": [
        "ShortTermBorrowings",
        "LongTermDebtCurrent",
        "DebtCurrent",
        "LinesOfCreditCurrent",
        "CommercialPaper",
    ],
    "LeaseLiabilityNoncurrent": [
        "OperatingLeaseLiabilityNoncurrent",
        "LeaseLiabilityNoncurrent",
        "FinanceLeaseLiabilityNoncurrent",
    ],
    "LeaseLiabilityCurrent": [
        "OperatingLeaseLiabilityCurrent",
        "LeaseLiabilityCurrent",
        "FinanceLeaseLiabilityCurrent",
    ],
    "LeaseLiability": [
        "OperatingLeaseLiability",
        "LeaseLiability",
    ],
    "TotalDebt": [
        # Borrowings + leases (EV / Yahoo-GF gross debt). Notes stay on LTD/STD.
        "LongTermDebtAndCapitalLeaseObligations",
        "DebtLongtermAndShorttermCombinedAmount",
    ],
    "DilutedShares": [
        "WeightedAverageNumberOfDilutedSharesOutstanding",
    ],
    "SharesOutstanding": [
        "CommonStockSharesOutstanding",
        "EntityCommonStockSharesOutstanding",
    ],
    "Dividends": [
        "PaymentsOfDividendsCommonStock",
        "PaymentsOfDividends",
    ],
    "BuybacksCash": [
        "PaymentsForRepurchaseOfCommonStock",
    ],
    "RnD": [
        "ResearchAndDevelopmentExpense",
    ],
    "DepreciationAmortization": [
        "DepreciationDepletionAndAmortization",
        "DepreciationAndAmortization",
        "Depreciation",
        "DepreciationAmortizationAndAccretionNet",
    ],
}

# Tags that are balance-sheet (instant period) vs income-statement (duration).
BALANCE_SHEET_KEYS = {
    "Cash",
    "ShortTermInvestments",
    "TotalAssets",
    "TotalLiabilities",
    "StockholdersEquity",
    "LongTermDebt",
    "ShortTermDebt",
    "LeaseLiability",
    "LeaseLiabilityCurrent",
    "LeaseLiabilityNoncurrent",
    "TotalDebt",
    "SharesOutstanding",
}


# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------
def _session(user_agent: str | None = None) -> requests.Session:
    s = requests.Session()
    s.headers.update({
        "User-Agent": _resolve_user_agent(user_agent),
        "Accept": "application/json",
        "Accept-Encoding": "gzip, deflate",
        "Host": None,  # will be overridden per request
    })
    return s


def _get_json(sess: requests.Session, url: str, *, retries: int = 8) -> dict:
    """GET JSON from SEC with aggressive 429 backoff.

    Fair-access guidance is ~10 req/s with a proper User-Agent. When we still
    hit 429, wait progressively longer so bulk pulls can finish instead of
    failing: 10s → 30s → 60s → 2m → 5m → 10m (then give up for this URL).
    """
    last_err: Exception | None = None
    # Seconds to sleep after each consecutive 429 (index = attempt number).
    # Interactive Analyze must never sit 5–10 min on a single 429. Cap waits;
    # bulk overnight sync can set SEC_429_AGGRESSIVE=1 for longer backoff.
    if os.environ.get("SEC_429_AGGRESSIVE", "").strip() in ("1", "true", "yes"):
        _429_WAITS = (10, 30, 60, 120, 300, 600, 600, 600)
    else:
        _429_WAITS = (5, 10, 15, 20, 20, 20, 20, 20)
    # Default retries 8 → but total sleep still bounded by shorter waits.
    for attempt in range(retries):
        try:
            resp = sess.get(url, timeout=45)
            if resp.status_code == 200:
                result = resp.json()
                if not isinstance(result, dict):
                    raise ValueError(
                        f"SEC API returned {type(result).__name__} instead of dict "
                        f"from {url}: {str(result)[:200]}"
                    )
                return result
            if resp.status_code == 429:
                wait = _429_WAITS[min(attempt, len(_429_WAITS) - 1)]
                print(f"[sec] 429 rate limited — waiting {wait}s before retry "
                      f"({attempt+1}/{retries}) {url[-60:]}", flush=True)
                time.sleep(wait)
                continue
            if resp.status_code in (500, 502, 503, 504):
                time.sleep(min(30, 2 ** attempt))
                continue
            resp.raise_for_status()
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            # Network blips — short backoff, not a 10-minute pause.
            time.sleep(min(20, 1.5 * (attempt + 1)))
    raise RuntimeError(f"SEC request failed after {retries} retries: {url} ({last_err})")


def _get_text(sess: requests.Session, url: str, *, retries: int = 4) -> str | None:
    """GET text from SEC. 404 → None (weekend/holiday daily index)."""
    last_err: Exception | None = None
    for attempt in range(retries):
        try:
            resp = sess.get(url, timeout=30, headers={"Accept": "text/plain"})
            if resp.status_code == 200:
                return resp.text or ""
            if resp.status_code == 404:
                return None
            if resp.status_code == 429:
                time.sleep(min(20, 5 * (attempt + 1)))
                continue
            if resp.status_code in (500, 502, 503, 504):
                time.sleep(min(15, 2 ** attempt))
                continue
            resp.raise_for_status()
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            time.sleep(min(10, 1.5 * (attempt + 1)))
    print(f"[sec] text GET failed {url[-70:]}: {last_err!s:.100}", flush=True)
    return None


# ---------------------------------------------------------------------------
# Ticker -> CIK resolver
# ---------------------------------------------------------------------------
# CRITICAL (ui418 deploy logs): concurrent resolve_cik used to download
# company_tickers.json once *per uncached ticker*, stampeding SEC into 429s
# (each retry sleeps 5–20s × 8). One process-wide map load fills the cache.
_TICKER_CACHE: dict[str, str] = {}
_TICKER_TITLES: dict[str, str] = {}  # ticker → legal name from the same map
_CIK_CACHE: dict[str, str] = {}  # zero-padded CIK → ticker
_TICKER_MAP_LOADED_AT: float = 0.0
_TICKER_MAP_LOCK = __import__("threading").Lock()
_TICKER_MAP_TTL_S = 6 * 3600  # refresh every 6h
_TICKER_NEGATIVE = object()  # sentinel: known-unknown (don't re-fetch map)
_EDGAR_FORMS_FIN = frozenset({
    "10-K", "10-Q", "10-K/A", "10-Q/A", "20-F", "20-F/A",
})


def _ensure_ticker_map(user_agent: str | None = None) -> None:
    """Load SEC company_tickers.json once and populate _TICKER_CACHE."""
    global _TICKER_MAP_LOADED_AT
    import time as _time
    now = _time.time()
    if _TICKER_MAP_LOADED_AT and (now - _TICKER_MAP_LOADED_AT) < _TICKER_MAP_TTL_S and _TICKER_CACHE:
        return
    with _TICKER_MAP_LOCK:
        now = _time.time()
        if _TICKER_MAP_LOADED_AT and (now - _TICKER_MAP_LOADED_AT) < _TICKER_MAP_TTL_S and _TICKER_CACHE:
            return
        sess = _session(user_agent)
        data = _get_json(sess, TICKER_MAP_URL)
        # data is {"0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."}, ...}
        n = 0
        for entry in (data or {}).values():
            if not isinstance(entry, dict):
                continue
            tk = str(entry.get("ticker") or "").strip().upper()
            if not tk:
                continue
            try:
                cik = f"{int(entry['cik_str']):010d}"
            except Exception:
                continue
            _TICKER_CACHE[tk] = cik
            _CIK_CACHE.setdefault(cik, tk)
            title = str(entry.get("title") or "").strip()
            if title:
                _TICKER_TITLES[tk] = title
            n += 1
        _TICKER_MAP_LOADED_AT = _time.time()
        print(f"[sec] ticker map loaded: {n} symbols", flush=True)


def company_title(ticker: str, user_agent: str | None = None) -> str | None:
    """Legal name from SEC company_tickers.json, or None.

    Does not call edgartools. Used when a quote vendor has no company name.
    """
    t = (ticker or "").strip().upper()
    if not t:
        return None
    if t not in _TICKER_TITLES:
        try:
            _ensure_ticker_map(user_agent)
        except Exception:
            return None
    title = _TICKER_TITLES.get(t)
    return title if isinstance(title, str) and title else None


def resolve_ticker_for_cik(cik, user_agent: str | None = None) -> str | None:
    """Map a CIK (int/str) to its primary ticker, or None."""
    try:
        key = f"{int(str(cik).strip()):010d}"
    except (TypeError, ValueError):
        return None
    hit = _CIK_CACHE.get(key)
    if isinstance(hit, str) and hit:
        return hit
    _ensure_ticker_map(user_agent)
    hit = _CIK_CACHE.get(key)
    return hit if isinstance(hit, str) and hit else None


def parse_daily_master_index(text: str) -> list[dict]:
    """Parse an EDGAR daily master.idx body into {cik, company, form, filed}."""
    out: list[dict] = []
    if not text:
        return out
    started = False
    for raw in text.splitlines():
        line = raw.strip()
        if not started:
            if line.lower().startswith("cik|company") or line.startswith("CIK|"):
                started = True
            continue
        parts = line.split("|")
        if len(parts) < 4:
            continue
        form = (parts[2] or "").strip()
        if form not in _EDGAR_FORMS_FIN:
            continue
        try:
            cik = f"{int(parts[0].strip()):010d}"
        except (TypeError, ValueError):
            continue
        filename = (parts[4] or "").strip() if len(parts) > 4 else ""
        accession = ""
        if filename:
            base = filename.rsplit("/", 1)[-1]
            if base.lower().endswith(".txt"):
                accession = base[:-4]
        out.append({
            "cik": cik,
            "company": (parts[1] or "").strip(),
            "form": form,
            "filed": (parts[3] or "").strip(),
            "filename": filename,
            "accession": accession,
        })
    return out


def fetch_daily_master_index(day, user_agent: str | None = None) -> list[dict]:
    """Filings from EDGAR daily master index for one calendar day (YYYYMMDD/date).

    Weekends/holidays 404 → empty list. One HTTP GET. Free public EDGAR.
    """
    import datetime as _dt
    if isinstance(day, str):
        d = _dt.datetime.strptime(day.replace("-", "")[:8], "%Y%m%d").date()
    elif isinstance(day, _dt.datetime):
        d = day.date()
    else:
        d = day
    qtr = (d.month - 1) // 3 + 1
    url = (
        f"https://www.sec.gov/Archives/edgar/daily-index/{d.year}/QTR{qtr}/"
        f"master.{d.strftime('%Y%m%d')}.idx"
    )
    sess = _session(user_agent)
    body = _get_text(sess, url)
    if not body:
        return []
    return parse_daily_master_index(body)


def resolve_cik(ticker: str, user_agent: str | None = None) -> str:
    """Return the 10-digit zero-padded CIK for a ticker (e.g. 'AAPL' -> '0000320193').

    Prefers edgartools ``Company(ticker).cik`` when available — the SEC
    company_tickers.json can lag re-incorporations (CLBK mapped to a thin new
    CIK while full 10-K history lives under the prior CIK).
    """
    t = ticker.strip().upper()

    # edgartools resolution first (authoritative for filing history)
    try:
        from edgar import Company  # type: ignore

        co = Company(t)
        cik_raw = getattr(co, "cik", None)
        if cik_raw is not None:
            return f"{int(cik_raw):010d}"
    except Exception:
        pass

    hit = _TICKER_CACHE.get(t)
    if hit is _TICKER_NEGATIVE:
        raise ValueError(
            f"Ticker '{ticker}' not found in SEC ticker map. "
            "Foreign issuers (ADRs) may not file XBRL; try the underlying CIK."
        )
    if isinstance(hit, str) and hit:
        return hit

    _ensure_ticker_map(user_agent)
    hit = _TICKER_CACHE.get(t)
    if isinstance(hit, str) and hit:
        return hit
    # Remember misses so we don't re-download the map for preferreds/ETFs
    _TICKER_CACHE[t] = _TICKER_NEGATIVE  # type: ignore[assignment]
    raise ValueError(
        f"Ticker '{ticker}' not found in SEC ticker map. "
        "Foreign issuers (ADRs) may not file XBRL; try the underlying CIK."
    )


# ---------------------------------------------------------------------------
# Pull latest filings & raw company facts
# ---------------------------------------------------------------------------
def fetch_submissions(cik: str, user_agent: str | None = None) -> dict:
    sess = _session(user_agent)
    return _get_json(sess, BASE_SUBMISSIONS.format(cik=cik))


# Contractual long-term debt repayments, as tagged on the 10-K.
# Order is the schedule investors expect. Aliases cover filers that use
# "year one" instead of "next twelve months".
_MATURITY_BUCKETS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Within 1 year", (
        "LongTermDebtMaturitiesRepaymentsOfPrincipalInNextTwelveMonths",
        "LongTermDebtMaturitiesRepaymentsOfPrincipalInYearOne",
    )),
    ("Year 2", ("LongTermDebtMaturitiesRepaymentsOfPrincipalInYearTwo",)),
    ("Year 3", ("LongTermDebtMaturitiesRepaymentsOfPrincipalInYearThree",)),
    ("Year 4", ("LongTermDebtMaturitiesRepaymentsOfPrincipalInYearFour",)),
    ("Year 5", ("LongTermDebtMaturitiesRepaymentsOfPrincipalInYearFive",)),
    ("Thereafter", (
        "LongTermDebtMaturitiesRepaymentsOfPrincipalAfterYearFive",
        "LongTermDebtMaturitiesRepaymentsOfPrincipalInYearSixAndBeyond",
    )),
)


def maturity_rows_from_facts(companyfacts: dict) -> dict:
    """Latest 10-K contractual debt maturity schedule. No network."""
    best_end = ""
    picked: list[tuple[str, dict]] = []
    for label, tags in _MATURITY_BUCKETS:
        hit = None
        for tag in tags:
            facts = _iter_facts(companyfacts or {}, tag, ("USD",))
            instants = [
                r for r in facts
                if str(r.get("form") or "").startswith("10-K")
                and r.get("val") is not None
            ]
            instants.sort(
                key=lambda r: (str(r.get("end") or ""), str(r.get("filed") or "")),
                reverse=True,
            )
            if instants:
                hit = instants[0]
                break
        if hit is None:
            continue
        end = str(hit.get("end") or "")
        if end > best_end:
            best_end = end
        picked.append((label, hit))
    rows = []
    for label, hit in picked:
        end = str(hit.get("end") or "")
        # Keep buckets from the same balance-sheet date as the newest bucket.
        if best_end and end and end != best_end:
            continue
        try:
            amount = float(hit["val"])
        except (TypeError, ValueError):
            continue
        rows.append({
            "label": label,
            "amount": amount,
            "end": end or None,
            "fy": hit.get("fy"),
        })
    total = sum(r["amount"] for r in rows) if rows else None
    fy = next((r.get("fy") for r in rows if r.get("fy")), None)
    return {
        "as_of": best_end or None,
        "fy": fy,
        "rows": rows,
        "total": total,
    }


def fetch_company_facts(cik: str, user_agent: str | None = None) -> dict:
    sess = _session(user_agent)
    return _get_json(sess, BASE_COMPANYFACTS.format(cik=cik))


def latest_filings(submissions: dict) -> dict[str, dict]:
    """
    Return the latest 10-K and latest 10-Q filing metadata from submissions.

    Structure returned:
        {
            "10-K": {"accession": "0000320193-24-000123", "filed": "2024-11-01",
                     "reportDate": "2024-09-28", "primaryDocument": "..."},
            "10-Q": {...},
        }
    """
    recent = submissions.get("filings", {}).get("recent", {})
    forms = recent.get("form", [])
    acc_nos = recent.get("accessionNumber", [])
    filed = recent.get("filingDate", [])
    report_dates = recent.get("reportDate", [])
    primary_docs = recent.get("primaryDocument", [])

    out: dict[str, dict] = {}
    for i, form in enumerate(forms):
        if form in ("10-K", "10-Q") and form not in out:
            out[form] = {
                "accession": acc_nos[i] if i < len(acc_nos) else "",
                "filed": filed[i] if i < len(filed) else "",
                "reportDate": report_dates[i] if i < len(report_dates) else "",
                "primaryDocument": primary_docs[i] if i < len(primary_docs) else "",
            }
        if "10-K" in out and "10-Q" in out:
            break
    return out


def filing_index_url(cik: str, accession: str) -> str:
    """Human filing index (document list) for one accession. Free EDGAR."""
    acc = (accession or "").strip()
    if not acc or not cik:
        return ""
    try:
        cik_n = str(int(str(cik).lstrip("0") or "0"))
    except (TypeError, ValueError):
        cik_n = str(cik).lstrip("0")
    acc_nodash = acc.replace("-", "")
    return (
        f"https://www.sec.gov/Archives/edgar/data/{cik_n}/"
        f"{acc_nodash}/{acc}-index.html"
    )


def filing_url(cik: str, accession: str, primary_doc: str = "") -> str:
    acc_nodash = accession.replace("-", "")
    if primary_doc:
        return f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc_nodash}/{primary_doc}"
    return f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}&type=10-K&dateb=&owner=include&count=40"


# ---------------------------------------------------------------------------
# Fact extraction
# ---------------------------------------------------------------------------
def _days(start: str, end: str) -> int:
    try:
        s = datetime.strptime(start, "%Y-%m-%d").date()
        e = datetime.strptime(end, "%Y-%m-%d").date()
        return (e - s).days
    except Exception:
        return -1


def _iter_facts(companyfacts: dict, tag: str, unit_preference: Iterable[str]) -> list[dict]:
    """Return flat list of fact entries for a us-gaap tag, annotated with unit.

    Money requested in USD stays in USD. A missing USD unit returns nothing
    rather than the first unit on the tag (ASML EUR and SONY JPY were stored
    as dollars).
    """
    us_gaap = companyfacts.get("facts", {}).get("us-gaap", {})
    entry = us_gaap.get(tag)
    if not entry:
        return []
    units = entry.get("units", {})
    prefs = [str(u) for u in unit_preference]
    for u in prefs:
        if u in units:
            return [{**row, "_unit": u, "_tag": tag} for row in units[u]]
    if any(p == "USD" or p.startswith("USD/") for p in prefs):
        return []
    # Non-money tags (shares) may still use the only unit the filer reported.
    for u, rows in units.items():
        return [{**row, "_unit": u, "_tag": tag} for row in rows]
    return []


_REVENUE_UNIT_TAGS = (
    "Revenues",
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "SalesRevenueNet",
    "Revenue",
)


def _annual_form_base(form: str) -> str | None:
    f = (form or "").upper().strip()
    if f.startswith("10-K"):
        return "10-K"
    if f.startswith("20-F"):
        return "20-F"
    if f.startswith("40-F"):
        return "40-F"
    return None


def latest_annual_filing(submissions: dict | None, *, asof: str | None = None,
                         max_age_days: int = 460) -> dict | None:
    """Newest 10-K / 20-F / 40-F in submissions.recent.

    SEC lists filings newest first, so the first annual form wins (SHOP's
    2026 10-K beats an older 40-F). ``fresh`` is false when that filing is
    older than ``max_age_days`` (about 15 months).
    """
    recent = ((submissions or {}).get("filings") or {}).get("recent") or {}
    forms = recent.get("form") or []
    dates = recent.get("filingDate") or []
    reports = recent.get("reportDate") or []
    accs = recent.get("accessionNumber") or []
    hit = None
    for i, form in enumerate(forms):
        base = _annual_form_base(str(form))
        if not base:
            continue
        hit = {
            "form": base,
            "raw_form": str(form),
            "filed": dates[i] if i < len(dates) else "",
            "reportDate": reports[i] if i < len(reports) else "",
            "accession": accs[i] if i < len(accs) else "",
        }
        break
    if not hit:
        return None
    fresh = True
    filed = str(hit.get("filed") or "")[:10]
    if filed:
        try:
            anchor = datetime.strptime((asof or date.today().isoformat())[:10], "%Y-%m-%d").date()
            filed_d = datetime.strptime(filed, "%Y-%m-%d").date()
            fresh = (anchor - filed_d).days <= int(max_age_days)
        except Exception:
            fresh = True
    hit["fresh"] = fresh
    return hit


def facts_are_foreign_non_usd(companyfacts: dict | None) -> bool:
    """True when companyfacts cannot be read as US-GAAP dollars.

    ifrs-full with no USD revenue, or a revenue tag whose only money unit is
    EUR/JPY/TWD/etc. A USD unit, even alongside another currency, is not itself
    the block — a 20-F/40-F on submissions still blocks the domestic store.
    """
    facts = (companyfacts or {}).get("facts") or {}
    us = facts.get("us-gaap") or {}
    ifrs = facts.get("ifrs-full") or {}
    saw_usd = False
    saw_other = False
    for tag in _REVENUE_UNIT_TAGS:
        units = ((us.get(tag) or {}).get("units") or {})
        if units.get("USD"):
            saw_usd = True
        for unit, rows in units.items():
            if unit != "USD" and rows:
                saw_other = True
    if ifrs and not saw_usd:
        return True
    if saw_other and not saw_usd:
        return True
    return False


def domestic_store_blocked(companyfacts: dict | None, submissions: dict | None) -> bool:
    """Companyfacts must not be written for a foreign filer or a non-USD unit."""
    filing = latest_annual_filing(submissions)
    if filing and filing.get("form") in ("20-F", "40-F"):
        return True
    return facts_are_foreign_non_usd(companyfacts)


def _pick_annual(facts: list[dict], fy: int) -> dict | None:
    """Pick a FY fact from a 10-K for the given fiscal year, ~365-day duration."""
    candidates: list[dict] = []
    for row in facts:
        if row.get("form") != "10-K":
            continue
        if row.get("fp") != "FY":
            continue
        if row.get("fy") != fy:
            continue
        dur = _days(row.get("start", ""), row.get("end", ""))
        # FY durations are ~360-371 days (leap years / 52/53 week filers).
        if 340 <= dur <= 380 or dur == -1:
            candidates.append(row)
    if not candidates:
        return None
    # Prefer the most recently-filed version (amended 10-Ks).
    candidates.sort(key=lambda r: r.get("filed", ""), reverse=True)
    return candidates[0]


def _pick_annual_instant(facts: list[dict], fy: int) -> dict | None:
    """Pick a balance-sheet instant for the target FY (latest end date in that FY)."""
    candidates = [
        r for r in facts
        if r.get("form") == "10-K" and r.get("fy") == fy and r.get("fp") == "FY"
    ]
    if not candidates:
        # Some filers only tag instants on 10-Qs in a given fiscal year.
        candidates = [
            r for r in facts if r.get("fy") == fy and r.get("fp") == "FY"
        ]
    if not candidates:
        return None
    candidates.sort(key=lambda r: (r.get("end", ""), r.get("filed", "")), reverse=True)
    return candidates[0]


def _pick_quarter_duration(
    facts: list[dict],
    fy: int,
    fp: str,
    *,
    max_duration_days: int = 100,
) -> dict | None:
    """Pick a 3-month duration for a specific quarter from a 10-Q."""
    candidates: list[dict] = []
    for row in facts:
        if row.get("form") != "10-Q":
            continue
        if row.get("fy") != fy or row.get("fp") != fp:
            continue
        dur = _days(row.get("start", ""), row.get("end", ""))
        if 80 <= dur <= max_duration_days:
            candidates.append(row)
    if not candidates:
        # Fallback: accept without form filter (some filers use 10-K/A for Q4).
        for row in facts:
            if row.get("fy") != fy or row.get("fp") != fp:
                continue
            dur = _days(row.get("start", ""), row.get("end", ""))
            if 80 <= dur <= max_duration_days:
                candidates.append(row)
    if not candidates:
        return None
    candidates.sort(key=lambda r: r.get("filed", ""), reverse=True)
    return candidates[0]


def _pick_ytd(facts: list[dict], fy: int, fp: str) -> dict | None:
    """Pick the YTD duration for a given quarter (6mo for Q2, 9mo for Q3, 3mo for Q1)."""
    target_days = {"Q1": 90, "Q2": 180, "Q3": 270}.get(fp, None)
    if target_days is None:
        return None
    best: dict | None = None
    best_delta = 10**9
    for row in facts:
        if row.get("form") != "10-Q":
            continue
        if row.get("fy") != fy or row.get("fp") != fp:
            continue
        dur = _days(row.get("start", ""), row.get("end", ""))
        if dur <= 0:
            continue
        delta = abs(dur - target_days)
        # Accept within ±15 days of target YTD duration.
        if delta <= 15 and delta < best_delta:
            best = row
            best_delta = delta
    return best


def _pick_instant_near(facts: list[dict], target_end: str) -> dict | None:
    """For balance-sheet items, find the instant whose end date is closest to target."""
    if not facts:
        return None
    try:
        t = datetime.strptime(target_end, "%Y-%m-%d").date()
    except Exception:
        return None
    best: dict | None = None
    best_delta = 10**9
    for row in facts:
        end = row.get("end", "")
        if not end:
            continue
        try:
            e = datetime.strptime(end, "%Y-%m-%d").date()
        except Exception:
            continue
        delta = abs((e - t).days)
        # Latest amendment wins on ties.
        if delta < best_delta or (delta == best_delta and row.get("filed", "") > (best or {}).get("filed", "")):
            best = row
            best_delta = delta
    return best


def _first_hit(
    companyfacts: dict,
    keys: list[str],
    picker,
    unit_pref: Iterable[str] = ("USD",),
) -> tuple[dict | None, str | None]:
    """Try each candidate tag until one yields a fact via `picker`."""
    for tag in keys:
        facts = _iter_facts(companyfacts, tag, unit_pref)
        if not facts:
            continue
        hit = picker(facts)
        if hit is not None:
            return hit, tag
    return None, None


# Traditional interest-bearing debt vs ASC 842 lease liabilities. A $0 revolver
# (LULU ShortTermBorrowings) must not hide current operating-lease liabilities.
_DEBT_NOTE_LT = ("LongTermDebtNoncurrent", "LongTermDebt", "LongTermNotesPayable")
_DEBT_NOTE_ST = (
    "ShortTermBorrowings", "LongTermDebtCurrent", "DebtCurrent",
    "LinesOfCreditCurrent", "CommercialPaper",
)
_DEBT_LEASE_LT = (
    "OperatingLeaseLiabilityNoncurrent", "LeaseLiabilityNoncurrent",
    "FinanceLeaseLiabilityNoncurrent",
)
_DEBT_LEASE_ST = (
    "OperatingLeaseLiabilityCurrent", "LeaseLiabilityCurrent",
    "FinanceLeaseLiabilityCurrent",
)
_DEBT_TOTAL_TAGS = (
    "LongTermDebtAndCapitalLeaseObligations",
    "DebtLongtermAndShorttermCombinedAmount",
)
_DEBT_LEASE_TOTAL = ("OperatingLeaseLiability", "LeaseLiability")


def _hit_val(companyfacts: dict, tags: tuple[str, ...] | list[str], picker):
    hit, tag = _first_hit(companyfacts, list(tags), picker)
    if hit is None:
        return None, None
    try:
        return float(hit["val"]), tag
    except (TypeError, ValueError, KeyError):
        return None, None


def _combine_note_and_lease(note_val, lease_val):
    """Notes (including an explicit $0 revolver) + operating/finance leases.

    Yahoo/GuruFocus "total debt" for lease-heavy names is the lease PV when
    there are no borrowings. When both exist, sum them (EV-style gross debt).
    """
    if note_val is None and lease_val is None:
        return None
    if note_val is None:
        return float(lease_val)
    if lease_val is None:
        return float(note_val)
    return float(note_val) + float(lease_val)


def _fill_debt_metrics(row: dict, companyfacts: dict, picker) -> None:
    """Write notes, lease liabilities, and TotalDebt (notes + leases) in place.

    LongTermDebt / ShortTermDebt are interest-bearing borrowings only (a $0
    revolver stays $0). Operating/finance lease PVs go on LeaseLiability*.
    TotalDebt is the EV/Yahoo-GF figure: borrowings + lease liabilities.
    """
    ltd_n, _ = _hit_val(companyfacts, _DEBT_NOTE_LT, picker)
    ltd_l, _ = _hit_val(companyfacts, _DEBT_LEASE_LT, picker)
    std_n, _ = _hit_val(companyfacts, _DEBT_NOTE_ST, picker)
    std_l, _ = _hit_val(companyfacts, _DEBT_LEASE_ST, picker)
    tot_tag_val, tot_tag = _hit_val(companyfacts, _DEBT_TOTAL_TAGS, picker)
    lease_tot, _ = _hit_val(companyfacts, _DEBT_LEASE_TOTAL, picker)
    notes = _combine_note_and_lease(ltd_n, std_n)
    leases = _combine_note_and_lease(ltd_l, std_l)
    if leases is None and lease_tot is not None:
        leases = lease_tot
    # Notes columns: keep an explicit $0 when leases exist so the sheet does
    # not look like debt is "missing" — it is borrowings of zero.
    if ltd_n is not None:
        row["LongTermDebt"] = ltd_n
    elif leases is not None:
        row["LongTermDebt"] = 0.0
    if std_n is not None:
        row["ShortTermDebt"] = std_n
    elif leases is not None:
        row["ShortTermDebt"] = 0.0
    if ltd_l is not None:
        row["LeaseLiabilityNoncurrent"] = ltd_l
    if std_l is not None:
        row["LeaseLiabilityCurrent"] = std_l
    if leases is not None:
        row["LeaseLiability"] = leases
    if notes is not None or leases is not None:
        row["TotalDebt"] = (notes or 0.0) + (leases or 0.0)
        row.setdefault("_tags", {})["TotalDebt"] = "notes+leases"
    elif tot_tag_val is not None:
        row["TotalDebt"] = tot_tag_val
        if tot_tag:
            row.setdefault("_tags", {})["TotalDebt"] = tot_tag


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def extract_financials(
    ticker: str,
    user_agent: str | None = None,
) -> dict[str, Any]:
    """
    Main entrypoint. Returns a structured dict used by the report builder:

        {
          "ticker": "AAPL",
          "cik": "0000320193",
          "entity_name": "Apple Inc.",
          "latest_filings": {...},
          "latest_filing_type": "10-Q",
          "annuals": [
              {"fy": 2024, "end": "2024-09-28", "revenue": 391.0e9, ...},
              ...
          ],
          "quarterly": {
              "current":  {"fy":2025,"fp":"Q1","end":"2024-12-28","revenue":..., ...},
              "prior_year_same_q": {...},
              "current_ytd": {...},
              "prior_ytd": {...},
          },
          "errors": [...],
        }
    """
    cik = resolve_cik(ticker, user_agent=user_agent)
    submissions = fetch_submissions(cik, user_agent=user_agent)
    if not isinstance(submissions, dict):
        raise ValueError(
            f"SEC submissions API returned {type(submissions).__name__} for {ticker} "
            f"(CIK {cik}); expected dict."
        )
    facts = fetch_company_facts(cik, user_agent=user_agent)
    if not isinstance(facts, dict):
        raise ValueError(
            f"SEC companyfacts API returned {type(facts).__name__} for {ticker} "
            f"(CIK {cik}); expected dict."
        )
    latest = latest_filings(submissions)

    # Determine most recent filing (by filed date).
    latest_filing_type = "10-K"
    if "10-Q" in latest and "10-K" in latest:
        latest_filing_type = (
            "10-Q" if latest["10-Q"]["filed"] > latest["10-K"]["filed"] else "10-K"
        )
    elif "10-Q" in latest:
        latest_filing_type = "10-Q"

    errors: list[str] = []

    # ---------- Annuals (last 3 FYs from latest 10-K) ----------
    annuals: list[dict[str, Any]] = []
    # Find the set of FYs we have annual Revenue data for.
    rev_facts_all = _iter_facts(facts, TAG_PRIORITIES["Revenue"][0], ("USD",))
    # Combine with every Revenue alt to find all FY years we can cover.
    all_rev_rows: list[dict] = []
    for tag in TAG_PRIORITIES["Revenue"]:
        all_rev_rows.extend(_iter_facts(facts, tag, ("USD",)))
    fys_with_data = sorted(
        {
            r["fy"]
            for r in all_rev_rows
            if r.get("form") == "10-K" and r.get("fp") == "FY" and r.get("fy")
        },
        reverse=True,
    )[:3]

    for fy in fys_with_data:
        row: dict[str, Any] = {"fy": fy}
        # Duration facts
        for metric in (
            "Revenue",
            "InterestIncome",
            "NetInterestIncome",
            "NoninterestIncome",
            "CostOfRevenue",
            "GrossProfit",
            "OperatingIncome",
            "NetIncome",
            "OperatingCashFlow",
            "CapEx",
            "Dividends",
            "BuybacksCash",
            "RnD",
            "DepreciationAmortization",
        ):
            if metric not in TAG_PRIORITIES:
                continue
            hit, tag = _first_hit(
                facts,
                TAG_PRIORITIES[metric],
                lambda f: _pick_annual(f, fy),
            )
            if hit:
                row[metric] = hit["val"]
                row.setdefault("_tags", {})[metric] = tag
                row["end"] = hit.get("end", row.get("end", ""))
                row["start"] = hit.get("start", row.get("start", ""))
                row["accession"] = hit.get("accn", row.get("accession", ""))
                row["filed"] = hit.get("filed", row.get("filed", ""))
        # Bank top-line: interest income + noninterest (never fee-only contract rev)
        interest = row.get("InterestIncome")
        nonint = row.get("NoninterestIncome")
        net_ii = row.get("NetInterestIncome")
        rev_tag = (row.get("_tags") or {}).get("Revenue") or ""
        if interest is not None:
            if nonint is not None:
                row["Revenue"] = float(interest) + float(nonint)
                row.setdefault("_tags", {})["Revenue"] = (
                    "InterestAndDividendIncomeOperating+NoninterestIncome"
                )
            else:
                row["Revenue"] = float(interest)
                row.setdefault("_tags", {})["Revenue"] = "InterestAndDividendIncomeOperating"
        elif "RevenueFromContract" in rev_tag and net_ii is not None and nonint is not None:
            row["Revenue"] = float(net_ii) + float(nonint)
            row.setdefault("_tags", {})["Revenue"] = "InterestIncomeExpenseNet+NoninterestIncome"
        if row.get("GrossProfit") is None and net_ii is not None:
            row["GrossProfit"] = float(net_ii)
        # Derive GrossProfit from Revenue - CostOfRevenue when the tag is absent.
        if "GrossProfit" not in row and row.get("Revenue") and row.get("CostOfRevenue"):
            row["GrossProfit"] = row["Revenue"] - row["CostOfRevenue"]
        # EPS (share units)
        eps_hit, eps_tag = _first_hit(
            facts,
            TAG_PRIORITIES["DilutedEPS"],
            lambda f: _pick_annual(f, fy),
            unit_pref=("USD/shares",),
        )
        if eps_hit:
            row["DilutedEPS"] = eps_hit["val"]
            row.setdefault("_tags", {})["DilutedEPS"] = eps_tag
        # Diluted share count
        ds_hit, _ = _first_hit(
            facts,
            TAG_PRIORITIES["DilutedShares"],
            lambda f: _pick_annual(f, fy),
            unit_pref=("shares",),
        )
        if ds_hit:
            row["DilutedShares"] = ds_hit["val"]
        # Balance-sheet items at fiscal-year end
        target_end = row.get("end", "")
        for metric in (
            "Cash",
            "ShortTermInvestments",
            "TotalAssets",
            "TotalLiabilities",
            "StockholdersEquity",
        ):
            hit, tag = _first_hit(
                facts,
                TAG_PRIORITIES[metric],
                lambda f: _pick_instant_near(f, target_end) if target_end else None,
            )
            if hit:
                row[metric] = hit["val"]
                row.setdefault("_tags", {})[metric] = tag
        if target_end:
            _fill_debt_metrics(
                row, facts,
                lambda f: _pick_instant_near(f, target_end),
            )
        # FCF = OCF - CapEx
        if "OperatingCashFlow" in row and "CapEx" in row:
            row["FreeCashFlow"] = row["OperatingCashFlow"] - row["CapEx"]
        # Margins
        rev = row.get("Revenue")
        if rev and row.get("GrossProfit") is not None:
            row["GrossMargin"] = row["GrossProfit"] / rev
        if rev and row.get("OperatingIncome") is not None:
            row["OperatingMargin"] = row["OperatingIncome"] / rev
        if rev and row.get("NetIncome") is not None:
            row["NetMargin"] = row["NetIncome"] / rev
        # EBITDA = OperatingIncome + D&A (derived; EBITDA is non-GAAP)
        if row.get("OperatingIncome") is not None and row.get("DepreciationAmortization"):
            row["EBITDA"] = row["OperatingIncome"] + row["DepreciationAmortization"]
            if rev:
                row["EBITDAMargin"] = row["EBITDA"] / rev
        # Align FY label with period-end year when SEC companyfacts fy is
        # wildly off (classic 2-year shift). For annuals, end.year is the
        # correct FY label for both calendar and Sep/Jun FY filers in practice.
        end = row.get("end") or ""
        if len(end) >= 4 and row.get("fy") is not None:
            try:
                end_y = int(end[:4])
                if abs(int(row["fy"]) - end_y) >= 2:
                    row["fy"] = end_y
            except (TypeError, ValueError):
                pass
        annuals.append(row)

    # ---------- Quarterly (latest 10-Q) ----------
    quarterly: dict[str, Any] = {}
    if latest_filing_type == "10-Q" and "10-Q" in latest:
        # We need to figure out fy/fp of the latest 10-Q. The simplest way:
        # look at Revenue facts filed in this accession.
        latest_q_accn = latest["10-Q"]["accession"]
        latest_q_end = latest["10-Q"]["reportDate"]
        cur_fy: int | None = None
        cur_fp: str | None = None
        for tag in TAG_PRIORITIES["Revenue"]:
            for row in _iter_facts(facts, tag, ("USD",)):
                if row.get("accn") == latest_q_accn and row.get("end") == latest_q_end:
                    dur = _days(row.get("start", ""), row.get("end", ""))
                    if 80 <= dur <= 100:
                        cur_fy = row.get("fy")
                        cur_fp = row.get("fp")
                        break
            if cur_fy and cur_fp:
                break
        if cur_fy and cur_fp:
            quarterly["current"] = _build_quarter_row(facts, cur_fy, cur_fp, is_ytd=False)
            # Prior-year same quarter
            quarterly["prior_year_same_q"] = _build_quarter_row(
                facts, cur_fy - 1, cur_fp, is_ytd=False
            )
            # YTD current + prior — populate for Q1, Q2, Q3 so the TTM bridge
            # formula (last_FY + cy_ytd − py_ytd) works year-round. For Q1,
            # YTD-at-Q1 is just the Q1 value itself (3 months = YTD-to-date
            # at end of Q1), and the bridge math is still correct:
            #   TTM = FY + Q1_current − Q1_prior
            # Without this, TTM at a Q1 filing fell back to last-FY values
            # verbatim (Tesla showed FY2025 numbers in the TTM column even
            # though Q1 2026 results were reported).
            if cur_fp in ("Q1", "Q2", "Q3"):
                quarterly["current_ytd"] = _build_quarter_row(
                    facts, cur_fy, cur_fp, is_ytd=True
                )
                quarterly["prior_ytd"] = _build_quarter_row(
                    facts, cur_fy - 1, cur_fp, is_ytd=True
                )
            quarterly["meta"] = {
                "fy": cur_fy,
                "fp": cur_fp,
                "reportDate": latest_q_end,
                "accession": latest_q_accn,
                "filed": latest["10-Q"]["filed"],
            }
        else:
            errors.append(
                "Could not determine fiscal period for latest 10-Q; "
                "quarterly section will be skipped."
            )

    # ---------- Latest price context (filled externally by caller) ----------
    return {
        "ticker": ticker.upper(),
        "cik": cik,
        "entity_name": submissions.get("name", ticker.upper()),
        "latest_filings": latest,
        "latest_filing_type": latest_filing_type,
        "annuals": annuals,
        "quarterly": quarterly,
        "errors": errors,
    }


def _build_quarter_row(facts: dict, fy: int, fp: str, *, is_ytd: bool) -> dict[str, Any]:
    row: dict[str, Any] = {"fy": fy, "fp": fp, "ytd": is_ytd}
    picker = (lambda f: _pick_ytd(f, fy, fp)) if is_ytd else (lambda f: _pick_quarter_duration(f, fy, fp))
    for metric in (
        "Revenue",
        "InterestIncome",
        "NetInterestIncome",
        "NoninterestIncome",
        "CostOfRevenue",
        "GrossProfit",
        "OperatingIncome",
        "NetIncome",
        "ComprehensiveIncome",
        "OtherComprehensiveIncome",
        "OperatingCashFlow",
        "CapEx",
        "DepreciationAmortization",
        "RnD",
        "Dividends",
        "BuybacksCash",
    ):
        if metric not in TAG_PRIORITIES:
            continue
        hit, tag = _first_hit(facts, TAG_PRIORITIES[metric], picker)
        if hit:
            row[metric] = hit["val"]
            row.setdefault("_tags", {})[metric] = tag
            row["end"] = hit.get("end", row.get("end", ""))
            row["start"] = hit.get("start", row.get("start", ""))
    interest = row.get("InterestIncome")
    nonint = row.get("NoninterestIncome")
    net_ii = row.get("NetInterestIncome")
    if interest is not None:
        row["Revenue"] = float(interest) + (float(nonint) if nonint is not None else 0.0)
        row.setdefault("_tags", {})["Revenue"] = (
            "InterestAndDividendIncomeOperating+NoninterestIncome"
            if nonint is not None
            else "InterestAndDividendIncomeOperating"
        )
    if row.get("GrossProfit") is None and net_ii is not None:
        row["GrossProfit"] = float(net_ii)
    if "GrossProfit" not in row and row.get("Revenue") and row.get("CostOfRevenue"):
        row["GrossProfit"] = row["Revenue"] - row["CostOfRevenue"]
    eps_hit, eps_tag = _first_hit(
        facts, TAG_PRIORITIES["DilutedEPS"], picker, unit_pref=("USD/shares",)
    )
    if eps_hit:
        row["DilutedEPS"] = eps_hit["val"]
    # Balance-sheet at period end (quarter-end)
    if row.get("end"):
        target_end = row["end"]
        for metric in ("Cash", "TotalAssets", "TotalLiabilities", "StockholdersEquity"):
            hit, tag = _first_hit(
                facts,
                TAG_PRIORITIES[metric],
                lambda f: _pick_instant_near(f, target_end),
            )
            if hit:
                row[metric] = hit["val"]
        _fill_debt_metrics(
            row, facts,
            lambda f: _pick_instant_near(f, target_end),
        )
    if "OperatingCashFlow" in row and "CapEx" in row:
        row["FreeCashFlow"] = row["OperatingCashFlow"] - row["CapEx"]
    rev = row.get("Revenue")
    if rev and row.get("GrossProfit") is not None:
        row["GrossMargin"] = row["GrossProfit"] / rev
    if rev and row.get("OperatingIncome") is not None:
        row["OperatingMargin"] = row["OperatingIncome"] / rev
    if rev and row.get("NetIncome") is not None:
        row["NetMargin"] = row["NetIncome"] / rev
    if row.get("OperatingIncome") is not None and row.get("DepreciationAmortization"):
        row["EBITDA"] = row["OperatingIncome"] + row["DepreciationAmortization"]
        if rev:
            row["EBITDAMargin"] = row["EBITDA"] / rev
    return row


# ---------------------------------------------------------------------------
# Multi-year history extraction (for the persistent financials store)
# ---------------------------------------------------------------------------
# Income-statement / comprehensive-income items: in 10-Qs these are reported as
# DISCRETE 3-month figures, so we read them straight from the 3-month duration
# fact. Q4 (no standalone 10-Q) is derived as FY − (Q1+Q2+Q3).
_INCOME_FLOW_METRICS = (
    "Revenue", "CostOfRevenue", "GrossProfit", "OperatingIncome", "NetIncome",
    "ComprehensiveIncome", "OtherComprehensiveIncome", "RnD",
)
# Cash-flow-statement items: in 10-Qs these are reported YEAR-TO-DATE
# (cumulative), so a discrete quarter = YTD(this quarter) − YTD(prior quarter).
# This differencing also yields Q4 directly (FY − 9-month YTD).
_CASHFLOW_METRICS = (
    "OperatingCashFlow", "CapEx", "Dividends", "BuybacksCash",
    "DepreciationAmortization",
)
# Balance-sheet instants carried over from the fiscal-year-end snapshot.
_INSTANT_METRICS = (
    "Cash", "ShortTermInvestments", "TotalAssets", "TotalLiabilities",
    "StockholdersEquity", "LongTermDebt", "ShortTermDebt", "TotalDebt",
)


def _derive_margins(row: dict) -> None:
    """Fill GrossMargin/OperatingMargin/NetMargin/EBITDA(+margin) in place."""
    rev = row.get("Revenue")
    if "GrossProfit" not in row and row.get("Revenue") and row.get("CostOfRevenue"):
        row["GrossProfit"] = row["Revenue"] - row["CostOfRevenue"]
    if "FreeCashFlow" not in row and "OperatingCashFlow" in row and "CapEx" in row:
        row["FreeCashFlow"] = row["OperatingCashFlow"] - row["CapEx"]
    if "TotalDebt" not in row and (
            row.get("LongTermDebt") is not None or row.get("ShortTermDebt") is not None):
        row["TotalDebt"] = (row.get("LongTermDebt") or 0) + (row.get("ShortTermDebt") or 0)
    if rev and row.get("GrossProfit") is not None:
        row["GrossMargin"] = row["GrossProfit"] / rev
    if rev and row.get("OperatingIncome") is not None:
        row["OperatingMargin"] = row["OperatingIncome"] / rev
    if rev and row.get("NetIncome") is not None:
        row["NetMargin"] = row["NetIncome"] / rev
    if row.get("OperatingIncome") is not None and row.get("DepreciationAmortization"):
        row["EBITDA"] = row["OperatingIncome"] + row["DepreciationAmortization"]
        if rev:
            row["EBITDAMargin"] = row["EBITDA"] / rev


def _cal_quarter(end: str) -> str:
    """Calendar quarter label from a period-end date (e.g. 2025-03-29 -> 'Q1')."""
    mo = int(end[5:7])
    return f"Q{(mo - 1) // 3 + 1}"


def _pick_duration_by_end(facts: list[dict], end: str, lo: int, hi: int) -> dict | None:
    """Latest-filed duration fact whose period END matches `end` and whose span
    is within [lo, hi] days. Keying on END (not the XBRL fy/fp, which reflect the
    FILING context and mislabel comparatives) is what makes the history accurate."""
    best: dict | None = None
    for r in facts:
        if r.get("end") != end:
            continue
        d = _days(r.get("start", ""), r.get("end", ""))
        if lo <= d <= hi and (best is None or r.get("filed", "") > best.get("filed", "")):
            best = r
    return best


def _metric_by_end(facts: dict, metric: str, end: str, lo: int, hi: int,
                   unit_pref: Iterable[str] = ("USD",)) -> tuple:
    """First metric tag yielding a duration fact ending on `end`. (val, tag)."""
    for tag in TAG_PRIORITIES[metric]:
        hit = _pick_duration_by_end(_iter_facts(facts, tag, unit_pref), end, lo, hi)
        if hit is not None:
            return hit["val"], tag
    return None, None


def _build_period_by_end(facts: dict, end: str, start: str, *, annual: bool,
                         filed: str = "", accession: str = "") -> dict[str, Any]:
    """Build one period row keyed by its END date — income statement + balance
    sheet + comprehensive income (NOT cash flow, which is filled separately via
    YTD differencing). Flow items use the matching duration (annual ~365d,
    quarter ~90d); balance-sheet items use the instant nearest the period end.
    Labels are CALENDAR-derived from the end date."""
    lo, hi = (340, 380) if annual else (80, 100)
    row: dict[str, Any] = {
        "period_type": "annual" if annual else "quarter",
        "fy": int(end[:4]), "fp": "FY" if annual else _cal_quarter(end),
        "end": end, "start": start, "filed": filed, "accession": accession,
        "derived": False,
    }
    for metric in _INCOME_FLOW_METRICS:
        val, tag = _metric_by_end(facts, metric, end, lo, hi)
        if val is not None:
            row[metric] = val
            row.setdefault("_tags", {})[metric] = tag
    eps_val, eps_tag = _metric_by_end(facts, "DilutedEPS", end, lo, hi, unit_pref=("USD/shares",))
    if eps_val is not None:
        row["DilutedEPS"] = eps_val
    ds_val, _ = _metric_by_end(facts, "DilutedShares", end, lo, hi, unit_pref=("shares",))
    if ds_val is not None:
        row["DilutedShares"] = ds_val
    for metric in _INSTANT_METRICS:
        if metric in ("LongTermDebt", "ShortTermDebt", "TotalDebt"):
            continue
        hit, _tag = _first_hit(facts, TAG_PRIORITIES[metric],
                               lambda f: _pick_instant_near(f, end))
        if hit:
            row[metric] = hit["val"]
    _fill_debt_metrics(row, facts, lambda f: _pick_instant_near(f, end))
    _derive_margins(row)
    return row


def _discrete_cashflow_by_end(facts: dict, metric: str) -> dict[str, dict]:
    """For a cash-flow-statement metric (reported YTD in 10-Qs), return
    {end: {"ytd": full-period value, "q": discrete-quarter value}}.

    Discrete quarter = YTD(this end) − YTD(prior end in the SAME fiscal year),
    where "same fiscal year" means the two YTD facts share a start date. The
    first quarter of a year has no same-start predecessor, so its discrete value
    equals its YTD. This also yields Q4 at the fiscal-year-end (FY − 9-mo YTD)."""
    # Keep the longest-duration (i.e. YTD, not 3-month) fact per end date.
    ytd: dict[str, tuple] = {}   # end -> (start, days, val, filed)
    for tag in TAG_PRIORITIES[metric]:
        for r in _iter_facts(facts, tag, ("USD",)):
            e, s = r.get("end", ""), r.get("start", "")
            d = _days(s, e)
            if not e or d <= 0:
                continue
            cur = ytd.get(e)
            if cur is None or d > cur[1] or (d == cur[1] and r.get("filed", "") > cur[3]):
                ytd[e] = (s, d, r["val"], r.get("filed", ""))
    ends = sorted(ytd)
    out: dict[str, dict] = {}
    for e in ends:
        s, d, v, _f = ytd[e]
        prev = None
        for p in ends:                       # latest earlier end sharing this start
            if p < e and ytd[p][0] == s:
                prev = p
        out[e] = {"ytd": v, "q": (v - ytd[prev][2]) if prev is not None else v}
    return out


def _duration_ends(facts: dict, metrics: tuple, lo: int, hi: int) -> dict[str, str]:
    """Map period-END -> START for every duration fact (across the given metric
    tags) whose span is within [lo, hi] days. Union across metrics so a period
    is captured even if one tag is missing."""
    ends: dict[str, str] = {}
    for metric in metrics:
        for tag in TAG_PRIORITIES[metric]:
            for r in _iter_facts(facts, tag, ("USD",)):
                e, s = r.get("end", ""), r.get("start", "")
                if e and lo <= _days(s, e) <= hi:
                    ends.setdefault(e, s)
    return ends


def extract_financials_history(
    ticker: str,
    years_back: int = 10,
    user_agent: str | None = None,
) -> dict[str, Any]:
    """Pull a multi-year history of financials from SEC XBRL, keyed by period
    END date (robust to the XBRL fy/fp filing-context quirk) and CALENDAR
    labeled.

    Returns {ticker, cik, entity_name, rows:[...], errors:[...]}. Each row is a
    flat dict: period_type ('annual'|'quarter'), fy, fp ('FY'|'Q1'..'Q4'),
    end, start, filed, accession, derived(bool), plus metric values (Revenue,
    NetIncome, ComprehensiveIncome, OtherComprehensiveIncome, … margins).
    Q1-Q3 come straight from 10-Qs; Q4 is derived as FY − (Q1+Q2+Q3)."""
    cik = resolve_cik(ticker, user_agent=user_agent)
    facts = fetch_company_facts(cik, user_agent=user_agent)
    if not isinstance(facts, dict):
        raise ValueError(f"SEC companyfacts API returned {type(facts).__name__} for {ticker}")
    entity_name = facts.get("entityName") or ticker.upper()
    submissions = None
    try:
        submissions = fetch_submissions(cik, user_agent=user_agent)
    except Exception:
        submissions = None
    if domestic_store_blocked(facts, submissions):
        return {
            "ticker": ticker.upper(), "cik": cik, "entity_name": entity_name,
            "rows": [], "errors": ["foreign_non_usd"], "foreign_non_usd": True,
        }

    from datetime import datetime as _dt
    cutoff = _dt.utcnow().year - max(1, int(years_back or 10))
    errors: list[str] = []

    rev_ni = ("Revenue", "NetIncome")
    annual_ends = {e: s for e, s in _duration_ends(facts, rev_ni, 340, 380).items()
                   if int(e[:4]) >= cutoff}
    quarter_ends = {e: s for e, s in _duration_ends(facts, rev_ni, 80, 100).items()
                    if int(e[:4]) >= cutoff and e not in annual_ends}

    # Pre-compute discrete cash-flow per end date (YTD differencing).
    cf = {m: _discrete_cashflow_by_end(facts, m) for m in _CASHFLOW_METRICS}

    rows: list[dict[str, Any]] = []
    annuals: list[dict] = []
    for end in sorted(annual_ends, reverse=True):
        ar = _build_period_by_end(facts, end, annual_ends[end], annual=True)
        for m in _CASHFLOW_METRICS:            # annual = full-year YTD value
            if end in cf[m]:
                ar[m] = cf[m][end]["ytd"]
        _derive_margins(ar)
        if ar.get("Revenue") is not None or ar.get("NetIncome") is not None:
            annuals.append(ar)
            rows.append(ar)
    for end in sorted(quarter_ends, reverse=True):
        qr = _build_period_by_end(facts, end, quarter_ends[end], annual=False)
        for m in _CASHFLOW_METRICS:            # discrete quarter = YTD differencing
            if end in cf[m]:
                qr[m] = cf[m][end]["q"]
        _derive_margins(qr)
        if qr.get("Revenue") is not None or qr.get("NetIncome") is not None:
            rows.append(qr)

    # Derive Q4 at each fiscal-year end: income = FY − (Q1+Q2+Q3 discrete);
    # cash flow = the differenced value at the FY end; balance sheet = FY-end
    # instant (already on the annual row).
    quarter_rows = [r for r in rows if r["period_type"] == "quarter"]
    for ar in annuals:
        e_fy, s_fy = ar.get("end", ""), ar.get("start", "")
        if not (e_fy and s_fy):
            continue
        interim = [q for q in quarter_rows if s_fy < q.get("end", "") < e_fy]
        if len(interim) < 3:
            continue   # incomplete year — can't derive a clean Q4
        q4: dict[str, Any] = {
            "period_type": "quarter", "fy": int(e_fy[:4]), "fp": _cal_quarter(e_fy),
            "end": e_fy, "start": (sorted(q.get("end", "") for q in interim)[-1]),
            "filed": ar.get("filed", ""), "accession": ar.get("accession", ""),
            "derived": True,
        }
        for metric in _INCOME_FLOW_METRICS:    # income Q4 = FY − interim
            fyv = ar.get(metric)
            parts = [q.get(metric) for q in interim if q.get(metric) is not None]
            if fyv is not None and len(parts) == len(interim):
                q4[metric] = fyv - sum(parts)
        for metric in _CASHFLOW_METRICS:       # cash-flow Q4 = differenced at FY end
            if e_fy in cf[metric]:
                q4[metric] = cf[metric][e_fy]["q"]
        if q4.get("Revenue") is None and q4.get("NetIncome") is None:
            continue
        for metric in _INSTANT_METRICS:        # Q4 instant = fiscal-year-end
            if ar.get(metric) is not None:
                q4[metric] = ar[metric]
        _derive_margins(q4)
        rows.append(q4)

    if not rows:
        errors.append(f"No XBRL periods found for {ticker} within {years_back}y window.")
    return {"ticker": ticker.upper(), "cik": cik, "entity_name": entity_name,
            "rows": rows, "errors": errors}


# ---------------------------------------------------------------------------
# Human-readable "verified data" block for the LLM system prompt
# ---------------------------------------------------------------------------
def _fmt_money(val) -> str:
    if val is None or val == "" or val == "N/A":
        return "N/A"
    try:
        m = float(val) / 1_000_000
        return f"{m:,.1f}"
    except Exception:
        return str(val)


def _fmt_pct(val) -> str:
    if val is None or val == "":
        return "N/A"
    try:
        return f"{float(val) * 100:.1f}%"
    except Exception:
        return "N/A"


def _fmt_eps(val) -> str:
    if val is None or val == "":
        return "N/A"
    try:
        return f"{float(val):.2f}"
    except Exception:
        return "N/A"


def format_history_block(history: dict, max_quarters: int = 10, max_annuals: int = 5) -> str:
    """Render the multi-year trend (from extract_financials_history) as a compact
    LLM-readable block. Quarters and annuals are listed oldest → newest so the
    trajectory reads naturally. Returns '' if there's no history."""
    rows = (history or {}).get("rows") or []
    if not rows:
        return ""
    qs = sorted([r for r in rows if r.get("period_type") == "quarter"],
                key=lambda r: r.get("end", ""))[-max_quarters:]
    ans = sorted([r for r in rows if r.get("period_type") == "annual"],
                 key=lambda r: r.get("end", ""))[-max_annuals:]
    L: list[str] = []
    L.append(f"=== MULTI-YEAR FINANCIAL TREND (SECONDARY) FOR {history.get('ticker','')} "
             f"(SEC XBRL, calendar-labeled, $ in millions, oldest → newest) ===")
    L.append(
        "SECONDARY ONLY — use for TRAJECTORY / narrative commentary (growth, margin "
        "direction, cash-flow trend). Do NOT copy these into the Key Metrics table if "
        "they conflict with the PRIMARY VERIFIED FINANCIAL DATA block above; the "
        "PRIMARY block always wins for tables. Cash flow is discrete per quarter; "
        "a '*' marks a derived Q4 (FY − Q1..Q3). Margins are percentages."
    )
    if ans:
        L.append("")
        L.append("[ANNUAL]")
        L.append("FY | End | Revenue | GrossM% | OpM% | NetInc | NetM% | CompInc | OCF | FCF | Assets | Equity | TotalDebt")
        for r in ans:
            L.append(" | ".join([
                f"FY{r.get('fy','')}", str(r.get("end", "")),
                _fmt_money(r.get("Revenue")), _fmt_pct(r.get("GrossMargin")),
                _fmt_pct(r.get("OperatingMargin")), _fmt_money(r.get("NetIncome")),
                _fmt_pct(r.get("NetMargin")), _fmt_money(r.get("ComprehensiveIncome")),
                _fmt_money(r.get("OperatingCashFlow")), _fmt_money(r.get("FreeCashFlow")),
                _fmt_money(r.get("TotalAssets")), _fmt_money(r.get("StockholdersEquity")),
                _fmt_money(r.get("TotalDebt")),
            ]))
    if qs:
        L.append("")
        L.append("[QUARTERLY]")
        L.append("Period | End | Revenue | GrossM% | OpM% | NetInc | NetM% | CompInc | DilEPS | OCF | FCF")
        for r in qs:
            tag = f"{r.get('fy','')}{r.get('fp','')}" + ("*" if r.get("derived") else "")
            L.append(" | ".join([
                tag, str(r.get("end", "")),
                _fmt_money(r.get("Revenue")), _fmt_pct(r.get("GrossMargin")),
                _fmt_pct(r.get("OperatingMargin")), _fmt_money(r.get("NetIncome")),
                _fmt_pct(r.get("NetMargin")), _fmt_money(r.get("ComprehensiveIncome")),
                _fmt_eps(r.get("DilutedEPS")), _fmt_money(r.get("OperatingCashFlow")),
                _fmt_money(r.get("FreeCashFlow")),
            ]))
    return "\n".join(L)


def format_verified_block(data: dict) -> str:
    """Produce the VERIFIED_FINANCIAL_DATA text block the LLM must use."""
    lines: list[str] = []
    lines.append(f"=== VERIFIED FINANCIAL DATA FOR {data['ticker']} ===")
    lines.append(f"Entity: {data['entity_name']} (CIK {data['cik']})")
    lines.append(f"LATEST_FILING_TYPE: {data['latest_filing_type']}")

    latest = data.get("latest_filings", {})
    if "10-K" in latest:
        k = latest["10-K"]
        lines.append(f"Latest 10-K: filed {k['filed']}, reportDate {k['reportDate']}, accession {k['accession']}")
        lines.append(f"  URL: {filing_url(data['cik'], k['accession'], k.get('primaryDocument',''))}")
    if "10-Q" in latest:
        q = latest["10-Q"]
        lines.append(f"Latest 10-Q: filed {q['filed']}, reportDate {q['reportDate']}, accession {q['accession']}")
        lines.append(f"  URL: {filing_url(data['cik'], q['accession'], q.get('primaryDocument',''))}")

    # Annual table
    lines.append("")
    lines.append("[ANNUAL DATA - from latest 10-K filings, $ in millions unless noted]")
    header = ["FY", "PeriodEnd", "Revenue", "GrossProfit", "GrossMargin%",
              "EBITDA", "EBITDAMargin%", "OpInc", "OpMargin%",
              "NetInc", "NetMargin%", "DilEPS", "OCF", "CapEx", "FCF",
              "Cash", "TotalDebt", "TotalAssets", "Equity"]
    lines.append(" | ".join(header))
    for row in data.get("annuals", []):
        lines.append(" | ".join([
            f"FY{row.get('fy','')}",
            str(row.get("end", "")),
            _fmt_money(row.get("Revenue")),
            _fmt_money(row.get("GrossProfit")),
            _fmt_pct(row.get("GrossMargin")),
            _fmt_money(row.get("EBITDA")),
            _fmt_pct(row.get("EBITDAMargin")),
            _fmt_money(row.get("OperatingIncome")),
            _fmt_pct(row.get("OperatingMargin")),
            _fmt_money(row.get("NetIncome")),
            _fmt_pct(row.get("NetMargin")),
            _fmt_eps(row.get("DilutedEPS")),
            _fmt_money(row.get("OperatingCashFlow")),
            _fmt_money(row.get("CapEx")),
            _fmt_money(row.get("FreeCashFlow")),
            _fmt_money(row.get("Cash")),
            _fmt_money(row.get("TotalDebt")),
            _fmt_money(row.get("TotalAssets")),
            _fmt_money(row.get("StockholdersEquity")),
        ]))

    # Quarterly table
    quarterly = data.get("quarterly", {})
    if quarterly.get("current"):
        lines.append("")
        lines.append("[QUARTERLY DATA - from latest 10-Q, $ in millions unless noted]")
        lines.append("Period | FY | FP | PeriodEnd | Revenue | GrossProfit | GrossMargin% | EBITDA | EBITDAMargin% | OpInc | OpMargin% | NetInc | NetMargin% | DilEPS | OCF | FCF")
        labels = [
            ("Latest Quarter (3mo)", quarterly.get("current")),
            ("Same Q Prior Year (3mo)", quarterly.get("prior_year_same_q")),
            ("Current YTD", quarterly.get("current_ytd")),
            ("Prior YTD", quarterly.get("prior_ytd")),
        ]
        for label, q in labels:
            if not q:
                continue
            lines.append(" | ".join([
                label,
                f"FY{q.get('fy','')}",
                q.get("fp", ""),
                str(q.get("end", "")),
                _fmt_money(q.get("Revenue")),
                _fmt_money(q.get("GrossProfit")),
                _fmt_pct(q.get("GrossMargin")),
                _fmt_money(q.get("EBITDA")),
                _fmt_pct(q.get("EBITDAMargin")),
                _fmt_money(q.get("OperatingIncome")),
                _fmt_pct(q.get("OperatingMargin")),
                _fmt_money(q.get("NetIncome")),
                _fmt_pct(q.get("NetMargin")),
                _fmt_eps(q.get("DilutedEPS")),
                _fmt_money(q.get("OperatingCashFlow")),
                _fmt_money(q.get("FreeCashFlow")),
            ]))

    if data.get("errors"):
        lines.append("")
        lines.append("NOTES / CAVEATS:")
        for e in data["errors"]:
            lines.append(f" - {e}")

    lines.append("")
    lines.append(
        "Instruction: use ONLY these numbers for all tables and calculations. "
        "GrossProfit may be derived (Revenue - CostOfRevenue) if not directly tagged. "
        "EBITDA is always derived (OperatingIncome + D&A) and is non-GAAP. "
        "If a cell is 'N/A', write 'N/A' — do NOT write a long disclaimer phrase."
    )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI smoke test
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("ticker")
    ap.add_argument(
        "--ua",
        default=None,
        help="SEC User-Agent override (defaults to SEC_USER_AGENT env var).",
    )
    ap.add_argument("--json-out", help="Write raw extracted dict to this path")
    args = ap.parse_args()

    result = extract_financials(args.ticker, user_agent=args.ua)
    print(format_verified_block(result))
    if args.json_out:
        def _default(o):
            if isinstance(o, (date, datetime)):
                return o.isoformat()
            return str(o)
        with open(args.json_out, "w") as f:
            json.dump(result, f, indent=2, default=_default)
        print(f"\nWrote extracted data to {args.json_out}")
