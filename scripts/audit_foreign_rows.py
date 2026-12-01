"""List stored financials whose CIK's latest annual form is 20-F or 40-F.

Read-only. Prints ticker, CIK, form, and filing date. Does not delete rows.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import sec_edgar_xbrl as edgar


def foreign_annual_hit(ticker: str, cik: str, submissions: dict | None) -> dict | None:
    """Return a printable row when the latest annual form is 20-F or 40-F."""
    filing = edgar.latest_annual_filing(submissions)
    if not filing or filing.get("form") not in ("20-F", "40-F"):
        return None
    return {
        "ticker": (ticker or "").upper(),
        "cik": str(cik or ""),
        "form": filing.get("form"),
        "filed": filing.get("filed") or "",
        "fresh": bool(filing.get("fresh")),
    }


def stored_ticker_ciks(conn) -> list[tuple[str, str]]:
    cur = conn.cursor()
    cur.execute("""
        SELECT ticker, max(cik) AS cik
          FROM company_financials
         GROUP BY ticker
         ORDER BY ticker
    """)
    out = []
    for ticker, cik in cur.fetchall() or []:
        if ticker:
            out.append((str(ticker).upper(), str(cik or "")))
    return out


def audit(pairs: list[tuple[str, str]], submissions_for) -> list[dict]:
    hits = []
    for ticker, cik in pairs:
        if not cik:
            continue
        try:
            subs = submissions_for(cik)
        except Exception as exc:
            print(f"{ticker}\t{cik}\tlookup_failed\t{exc!s:.80}", flush=True)
            continue
        hit = foreign_annual_hit(ticker, cik, subs)
        if hit:
            hits.append(hit)
    return hits


def main() -> int:
    url = (os.environ.get("DATABASE_URL") or "").strip()
    if not url:
        print("DATABASE_URL is not set. Nothing to list.", flush=True)
        return 0
    try:
        import psycopg2
    except Exception as exc:
        print(f"psycopg2 unavailable: {exc!s:.80}", flush=True)
        return 0
    try:
        ua = edgar._resolve_user_agent(None)
    except Exception:
        ua = (os.environ.get("SEC_USER_AGENT") or "").strip()
    conn = psycopg2.connect(url)
    try:
        pairs = stored_ticker_ciks(conn)
    finally:
        conn.close()

    cache: dict[str, dict] = {}

    def _subs(cik: str):
        # One download per CIK, paced under the SEC ten-request guidance.
        if cik not in cache:
            time.sleep(0.15)
            cache[cik] = edgar.fetch_submissions(cik, user_agent=ua or None)
        return cache[cik]

    hits = audit(pairs, _subs)
    if not hits:
        print("No stored tickers whose latest annual form is 20-F or 40-F.", flush=True)
        return 0
    print("ticker\tcik\tform\tfiled\tfresh", flush=True)
    for hit in hits:
        print(
            f"{hit['ticker']}\t{hit['cik']}\t{hit['form']}\t{hit['filed']}\t{hit['fresh']}",
            flush=True,
        )
    print(f"{len(hits)} stored ticker(s) with a 20-F or 40-F as the latest annual form.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
