"""12-month value for a local note.

The market price is the base case. A peer multiple moves it up or down.
A trailing multiple far below the peer median is peak earnings, not a bargain.
A multiple too high to be an earnings yield is rich. When the packet has no
peer edge, the target is the price and the upside is zero.
"""

from __future__ import annotations

import statistics
import time

PE_BAND = (8.0, 60.0)
EV_BAND = (5.0, 22.0)
RICH_GAP = -0.20
CAP = 0.30
MIN_PEERS = 4
_TTL = 15 * 60
_MISS = object()
_CACHE: dict[str, tuple[float, dict | None]] = {}


def _median(values: list[float]) -> float:
    return float(statistics.median(values))


def _clip(gap: float) -> float:
    return max(-CAP, min(CAP, gap))


def _method_gap(subject: float | None, peers: list[float], band: tuple[float, float]) -> tuple[float, str] | None:
    """One multiple versus the in-band peer median. None means this method is silent."""
    lo, hi = band
    usable = [value for value in peers if lo <= value <= hi]
    if subject is None:
        return None
    if subject > hi:
        if len(usable) < 1:
            return None
        return RICH_GAP, "rich"
    if subject < lo or len(usable) < MIN_PEERS:
        return None
    mid = _median(usable)
    if mid > 2 * subject:
        return 0.0, "peak"
    return _clip(mid / subject - 1.0), "peer"


def peer_value(subject: dict, peers: list[dict]) -> dict | None:
    """Fair price from trailing multiples. Needs the subject's own price."""
    price = subject.get("price")
    try:
        price_n = float(price)
    except (TypeError, ValueError):
        return None
    if price_n <= 0:
        return None
    others = [row for row in peers if row.get("ticker") != subject.get("ticker")]
    pe = _method_gap(
        _num(subject.get("pe")),
        [v for row in others if (v := _num(row.get("pe"))) is not None],
        PE_BAND,
    )
    ev = _method_gap(
        _num(subject.get("ev_ebitda")),
        [v for row in others if (v := _num(row.get("ev_ebitda"))) is not None],
        EV_BAND,
    )
    chosen = _choose(pe, ev)
    gap = 0.0 if chosen is None else chosen[0]
    kind = "flat" if chosen is None else chosen[1]
    fair = round(price_n * (1.0 + gap), 2)
    if chosen is pe:
        basis = _basis(kind, subject, others, "P/E", "pe", PE_BAND)
    elif chosen is ev:
        basis = _basis(kind, subject, others, "EV/EBITDA", "ev_ebitda", EV_BAND)
    else:
        basis = _basis(kind, subject, others, "", "", PE_BAND)
    return {
        "price": fair,
        "upside_pct": round(gap * 100.0, 1),
        "method": kind,
        "basis": basis,
    }


def _choose(pe, ev):
    live = [item for item in (pe, ev) if item is not None]
    if not live:
        return None
    if len(live) == 1:
        return live[0]
    left, right = live
    if left[0] == 0:
        return right
    if right[0] == 0:
        return left
    if (left[0] > 0) != (right[0] > 0):
        return (0.0, "flat")
    return left if abs(left[0]) <= abs(right[0]) else right


def _basis(kind: str, subject: dict, peers: list[dict], label: str, key: str, band: tuple[float, float]) -> str:
    if kind == "rich":
        return "Earnings don't carry the price"
    if kind == "peak":
        return "Low multiple looks like peak earnings"
    if kind != "peer":
        return "No peer edge, so the target is the price"
    return _multiple_basis(label, subject.get(key), peers, key, band)


def _multiple_basis(label: str, own, peers: list[dict], key: str, band: tuple[float, float]) -> str:
    lo, hi = band
    usable = [v for row in peers if (v := _num(row.get(key))) is not None and lo <= v <= hi]
    own_n = _num(own)
    if not usable or own_n is None:
        return "No peer edge, so the target is the price"
    return f"{label} {own_n:.1f}x vs peers {_median(usable):.1f}x"


def _num(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number:
        return None
    return number


def reconcile_rating(rating: str | None, upside: float | None) -> str | None:
    """A bullish word does not survive a target below the price."""
    text = (rating or "").strip()
    if upside is None:
        return text or None
    low = text.lower()
    bullish = low in {"buy", "strong buy"}
    bearish = low in {"sell", "strong sell"}
    if upside <= -8 and bullish:
        return "Hold"
    if upside >= 15 and bearish:
        return "Hold"
    if abs(upside) < 8 and low in {"strong buy", "sell", "strong sell"}:
        return "Hold"
    return text or None


def apply_local_value(view: dict, fair: dict | None) -> dict:
    if not fair or fair.get("price") is None:
        return view
    out = dict(view)
    out["price_target"] = fair["price"]
    out["upside_pct"] = fair["upside_pct"]
    out["value_basis"] = fair.get("basis")
    out["rating"] = reconcile_rating(out.get("rating"), fair.get("upside_pct"))
    return out


def valuation_block(fair: dict | None) -> str:
    """Instructions appended to a local run. The number is already decided."""
    if not fair or fair.get("price") is None:
        return (
            "\n\n=== VALUATION ===\n"
            "No peer value is in the packet. The 12-month target is CURRENT_PRICE. "
            "The rating is Hold. Upside is 0. Do not invent a higher target.\n"
        )
    return (
        "\n\n=== VALUATION ===\n"
        f"FAIR_VALUE: {fair['price']}\n"
        f"BASIS: {fair.get('basis')}\n"
        "The 12-month target is FAIR_VALUE. Copy it onto the cover. Do not raise it. "
        "Upside is (FAIR_VALUE - CURRENT_PRICE) / CURRENT_PRICE and is negative when "
        "FAIR_VALUE is below the price. Hold is the ordinary rating. "
        "Buy only if FAIR_VALUE is at least 15% above CURRENT_PRICE. "
        "If FAIR_VALUE is below CURRENT_PRICE, the rating is Hold or Sell. "
        "The bear price is below CURRENT_PRICE. "
        "Bull, base, and bear may not all sit above CURRENT_PRICE. "
        "Their probability-weighted value equals FAIR_VALUE.\n"
    )


def fair_for(ticker: str) -> dict | None:
    key = (ticker or "").strip().upper()
    if not key:
        return None
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < _TTL:
        return hit[1]
    found = _load_many([key]).get(key)
    _CACHE[key] = (time.time(), found)
    return found


def warm(tickers: list[str]) -> None:
    """Fill the cache for a list in one query, so the saved-report card is not N+1."""
    now = time.time()
    need = []
    for raw in tickers or []:
        key = (raw or "").strip().upper()
        if not key:
            continue
        hit = _CACHE.get(key)
        if hit and now - hit[0] < _TTL:
            continue
        if key not in need:
            need.append(key)
    if not need:
        return
    found = _load_many(need)
    stamped = time.time()
    for key in need:
        _CACHE[key] = (stamped, found.get(key))


def _load_many(tickers: list[str]) -> dict[str, dict | None]:
    try:
        import research_comps as comps
    except Exception:
        return {}
    conn = comps._conn()
    if conn is None:
        return {}
    try:
        from psycopg2.extras import RealDictCursor
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT symbol, sector, industry FROM security_meta WHERE symbol = ANY(%s)",
                (tickers,),
            )
            meta = {(row.get("symbol") or "").upper(): dict(row) for row in cur.fetchall() or []}
            industries = sorted({(row.get("industry") or "").strip() for row in meta.values() if row.get("industry")})
            sectors = sorted({(row.get("sector") or "").strip() for row in meta.values() if row.get("sector")})
            peers_meta: list[dict] = []
            if industries or sectors:
                cur.execute(
                    """
                    SELECT symbol, sector, industry FROM security_meta
                     WHERE industry = ANY(%s) OR sector = ANY(%s)
                     LIMIT 500
                    """,
                    (industries, sectors),
                )
                peers_meta = [dict(row) for row in cur.fetchall() or []]
            symbols = list({*tickers, *((row.get("symbol") or "").upper() for row in peers_meta)})
            cur.execute(
                """
                SELECT DISTINCT ON (ticker)
                       ticker, entity_name, revenue, net_income, ebitda,
                       operating_income, free_cash_flow, diluted_eps,
                       diluted_shares, shares_outstanding, total_debt,
                       long_term_debt, short_term_debt, cash,
                       short_term_investments, stockholders_equity,
                       net_margin, ebitda_margin, period_end, fy,
                       currency, converted
                  FROM company_financials
                 WHERE ticker = ANY(%s) AND period_type = 'annual'
                 ORDER BY ticker, period_end DESC
                """,
                (symbols,),
            )
            fins = {}
            for row in cur.fetchall() or []:
                if comps._comps_skip_reason(row):
                    continue
                fins[(row.get("ticker") or "").upper()] = dict(row)
        quotes = comps._quotes(list(fins.keys()) or tickers)
        by_industry: dict[str, list[str]] = {}
        by_sector: dict[str, list[str]] = {}
        for row in peers_meta:
            symbol = (row.get("symbol") or "").upper()
            if not symbol or symbol not in fins:
                continue
            industry = (row.get("industry") or "").strip()
            sector = (row.get("sector") or "").strip()
            if industry:
                by_industry.setdefault(industry, []).append(symbol)
            if sector:
                by_sector.setdefault(sector, []).append(symbol)
        out: dict[str, dict | None] = {}
        for ticker in tickers:
            info = meta.get(ticker) or {}
            industry = (info.get("industry") or "").strip()
            sector = (info.get("sector") or "").strip()
            pool = list(by_industry.get(industry) or [])
            if len(pool) < MIN_PEERS + 1:
                for symbol in by_sector.get(sector) or []:
                    if symbol not in pool:
                        pool.append(symbol)
            pool = [symbol for symbol in pool if symbol != ticker][:12]
            subject_fin = fins.get(ticker) or {}
            subject = comps._row(ticker, subject_fin, quotes.get(ticker), is_subject=True)
            peer_rows = [
                comps._row(symbol, fins[symbol], quotes.get(symbol), is_subject=False)
                for symbol in pool if symbol in fins
            ]
            out[ticker] = peer_value(subject, peer_rows)
        return out
    except Exception as exc:
        print(f"[local-value] {exc!s:.160}", flush=True)
        return {}
    finally:
        try:
            conn.close()
        except Exception:
            pass
