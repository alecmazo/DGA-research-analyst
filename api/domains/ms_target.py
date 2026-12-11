"""Morgan Stanley's published 12-month target for the local saved-report card.

The card was showing a target this desk had calculated. Morgan Stanley's
number is the latest print in Yahoo's upgrade feed. A note that already
copied that row is the fallback when the feed has no print.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time

_TTL = 12 * 60 * 60
_KV = "ms.price_targets"
_LOCK = threading.Lock()
_CACHE: dict[str, dict] = {}
_LOADED = False

_NOTE_ROW = re.compile(
    r"Morgan Stanley\s*\|\s*([^|]*)\|\s*\$?\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*\|\s*([^|]*)",
    re.I,
)


def target_from_rows(rows: list[dict]) -> dict | None:
    """Newest Morgan Stanley row with a positive target. Rows are newest first."""
    for row in rows or []:
        firm = str(row.get("firm") or row.get("Firm") or "")
        if "morgan stanley" not in firm.lower():
            continue
        raw = row.get("currentPriceTarget", row.get("target"))
        try:
            price = float(str(raw).replace("$", "").replace(",", ""))
        except (TypeError, ValueError):
            continue
        if price <= 0:
            continue
        when = row.get("date") or row.get("GradeDate") or ""
        text = str(when)[:10]
        rating = str(row.get("rating") or row.get("ToGrade") or "").strip() or None
        return {"price": round(price, 2), "date": text or None, "rating": rating}
    return None


def target_from_note(markdown: str | None) -> dict | None:
    """The Morgan Stanley row the saved note already printed."""
    match = _NOTE_ROW.search(markdown or "")
    if not match:
        return None
    try:
        price = float(match.group(2).replace(",", ""))
    except ValueError:
        return None
    if price <= 0:
        return None
    rating = match.group(1).strip() or None
    if rating in {"—", "-", "Not available"}:
        rating = None
    date = match.group(3).strip()[:10] or None
    if date in {"—", "-"}:
        date = None
    return {"price": round(price, 2), "date": date, "rating": rating}


def _rows(frame) -> list[dict]:
    try:
        table = frame.reset_index()
    except Exception:
        table = frame
    rows = []
    for _, row in table.iterrows():
        rows.append({
            "firm": row.get("Firm"),
            "currentPriceTarget": row.get("currentPriceTarget"),
            "GradeDate": row.get("GradeDate"),
            "ToGrade": row.get("ToGrade"),
        })
    return rows


def _yahoo(ticker: str) -> dict | None:
    """The latest print, a confirmed miss, or None when the feed did not answer."""
    try:
        import yfinance as yf
    except Exception:
        return None
    for attempt in range(3):
        try:
            frame = yf.Ticker(ticker).upgrades_downgrades
        except Exception as exc:
            print(f"[ms-target] {ticker}: {exc!s:.120}", flush=True)
            frame = None
        if frame is not None and not getattr(frame, "empty", True):
            hit = target_from_rows(_rows(frame))
            return hit or {"price": None, "date": None, "rating": None, "confirmed": True}
        if attempt < 2:
            time.sleep(0.4 * (attempt + 1))
    return None


def _kv_load() -> dict:
    url = os.environ.get("DATABASE_URL")
    if not url:
        return {}
    try:
        import psycopg2
        with psycopg2.connect(url) as conn, conn.cursor() as cur:
            cur.execute("SELECT v FROM kv_store WHERE k = %s", (_KV,))
            row = cur.fetchone()
        blob = row[0] if row else None
        return blob if isinstance(blob, dict) else {}
    except Exception as exc:
        print(f"[ms-target] cache read: {exc!s:.120}", flush=True)
        return {}


def _kv_save(payload: dict) -> None:
    url = os.environ.get("DATABASE_URL")
    if not url:
        return
    try:
        import psycopg2
        with psycopg2.connect(url) as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO kv_store (k, v, updated_at)
                VALUES (%s, %s::jsonb, now())
                ON CONFLICT (k) DO UPDATE
                  SET v = EXCLUDED.v, updated_at = now()
                """,
                (_KV, json.dumps(payload)),
            )
            conn.commit()
    except Exception as exc:
        print(f"[ms-target] cache write: {exc!s:.120}", flush=True)


def _fresh(entry: dict | None, now: float) -> bool:
    if not entry:
        return False
    try:
        return now - float(entry.get("at") or 0) < _TTL
    except (TypeError, ValueError):
        return False


def targets_for(tickers: list[str], notes: dict[str, str] | None = None) -> dict[str, dict | None]:
    """One Morgan Stanley target per ticker. Yahoo first, then the saved note."""
    global _LOADED
    now = time.time()
    wanted = []
    for raw in tickers or []:
        key = (raw or "").strip().upper()
        if key and key not in wanted:
            wanted.append(key)
    notes = {((k or "").strip().upper()): v for k, v in (notes or {}).items()}
    with _LOCK:
        if not _LOADED:
            stored = _kv_load()
            if isinstance(stored, dict):
                for key, entry in stored.items():
                    if isinstance(entry, dict):
                        _CACHE[str(key).upper()] = entry
            _LOADED = True
        need = [key for key in wanted if not _fresh(_CACHE.get(key), now)]
    if need:
        from concurrent.futures import ThreadPoolExecutor, as_completed
        found: dict[str, dict | None] = {}
        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = {pool.submit(_yahoo, key): key for key in need}
            for fut in as_completed(futs):
                key = futs[fut]
                try:
                    found[key] = fut.result()
                except Exception:
                    found[key] = None
        with _LOCK:
            for key in need:
                hit = found.get(key)
                if not hit:
                    hit = target_from_note(notes.get(key))
                if not hit:
                    # The feed did not answer. Leave it uncached so the next
                    # open tries again instead of showing a blank for 12 hours.
                    _CACHE.pop(key, None)
                    continue
                entry = {
                    "price": hit.get("price"),
                    "date": hit.get("date"),
                    "rating": hit.get("rating"),
                    "at": now,
                }
                _CACHE[key] = entry
            _kv_save({key: value for key, value in _CACHE.items()})
    out: dict[str, dict | None] = {}
    for key in wanted:
        entry = _CACHE.get(key) or {}
        price = entry.get("price")
        if price is None:
            noted = target_from_note(notes.get(key))
            out[key] = noted
            continue
        out[key] = {
            "price": entry.get("price"),
            "date": entry.get("date"),
            "rating": entry.get("rating"),
        }
    return out
