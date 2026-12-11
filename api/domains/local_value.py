"""12-month target for a local note.

Morgan Stanley's published target is the base case. Bull and bear are the
other two paths for the same drivers, over the next twelve months. The base
case is a five-year free-cash-flow discount when the cash margin can carry
it. When free cash flow is too thin, the base case is next year's earnings
times a justified multiple. The cover number is the base case.
"""

from __future__ import annotations

import time

YEARS = 5
KE = 0.09
KD_AT = 0.043
G_TERM = 0.025
G_LO = -0.08
G_HI = 0.15
FCF_DCF_MIN = 0.08
FCF_DCF_MAX = 0.70
PE_LO = 10.0
PE_HI = 30.0
_TTL = 15 * 60
_CACHE: dict[str, tuple[float, dict | None]] = {}


def _num(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number:
        return None
    return number


def _clip_growth(rate: float) -> float:
    return max(G_LO, min(G_HI, rate))


def _cagr(history: list[tuple[float, float]] | None) -> float | None:
    points = []
    seen: set[float] = set()
    for fy, revenue in history or []:
        year = _num(fy)
        sales = _num(revenue)
        if year is None or sales is None or sales <= 0 or year in seen:
            continue
        seen.add(year)
        points.append((year, sales))
    points.sort()
    if len(points) < 2:
        return None
    last = points[-1][0]
    window = [row for row in points if row[0] >= last - 5]
    span = window[-1][0] - window[0][0]
    if span <= 0 or window[0][1] <= 0:
        return None
    rate = (window[-1][1] / window[0][1]) ** (1.0 / span) - 1.0
    if rate != rate:
        return None
    return rate


def _shares(raw: float | None, price: float) -> float | None:
    count = _num(raw)
    if count is None or count <= 0 or price <= 0:
        return None
    cap = price * count
    if 5e7 <= cap <= 1.5e13:
        return count
    if 5e7 <= cap * 1e6 <= 1.5e13:
        return count * 1e6
    if 5e7 <= cap / 1e6 <= 1.5e13:
        return count / 1e6
    return None


def _wacc(price: float, shares: float, debt: float) -> float:
    equity = price * shares
    borrowed = max(debt, 0.0)
    capital = equity + borrowed
    if capital <= 0:
        return KE
    return KE * (equity / capital) + KD_AT * (borrowed / capital)


def _fcff(revenue: float, growth: float, margin: float, wacc: float, terminal: float, net_debt: float, shares: float) -> float | None:
    if not (wacc > terminal) or shares <= 0 or revenue <= 0:
        return None
    explicit = 0.0
    cash = 0.0
    for year in range(1, YEARS + 1):
        cash = revenue * ((1.0 + growth) ** year) * margin
        explicit += cash / ((1.0 + wacc) ** year)
    terminal_value = cash * (1.0 + terminal) / (wacc - terminal)
    per_share = (explicit + terminal_value / ((1.0 + wacc) ** YEARS) - net_debt) / shares
    if per_share != per_share or per_share <= 0:
        return None
    return per_share


def _justified_pe(growth: float) -> float:
    spread = KE - growth
    raw = PE_HI if spread <= 0.01 else (1.0 + growth) / spread
    return max(PE_LO, min(PE_HI, raw))


def _round_px(value: float) -> float:
    return round(value, 2)


def _pack(price: float, base: float, bull: float | None, bear: float | None, method: str, basis: str) -> dict:
    upside = (base / price - 1.0) * 100.0
    return {
        "price": _round_px(base),
        "upside_pct": round(upside, 1),
        "method": method,
        "basis": basis,
        "bull": None if bull is None else _round_px(bull),
        "bear": None if bear is None else _round_px(bear),
    }


def _is_bank(industry: str | None) -> bool:
    return "bank" in (industry or "").lower()


def _bank_value(subject: dict, price: float, shares: float) -> dict | None:
    """Book value and ROE. Free cash flow is not a bank valuation."""
    equity = _num(subject.get("equity"))
    income = _num(subject.get("net_income"))
    if equity is None or equity <= 0 or income is None or shares <= 0:
        return None
    bvps = equity / shares
    roe = income / equity
    growth_raw = _cagr(subject.get("equity_history"))
    growth = _clip_growth(growth_raw if growth_raw is not None else 0.03)
    if growth >= KE - 0.01:
        growth = KE - 0.015
    growth_note = (
        f"Book grew {growth_raw * 100:.1f}% a year, used at {growth * 100:.1f}%"
        if growth_raw is not None
        else "Book growth is not in the store, so the fade is 3%"
    )

    def multiple(rate: float, fade: float) -> float:
        fade = _clip_growth(fade)
        if fade >= KE - 0.01:
            fade = KE - 0.015
        raw = (rate - fade) / (KE - fade) if rate > fade else max(rate, 0.0) / KE
        return max(0.2, min(3.5, raw))

    pb = multiple(roe, growth)
    base = bvps * pb
    bull = bvps * multiple(roe + 0.015, growth + 0.01)
    bear = bvps * multiple(roe - 0.02, growth - 0.01)
    if base <= 0:
        return None
    revenue = _num(subject.get("revenue"))
    operating = _num(subject.get("operating_income"))
    efficiency = ""
    if revenue is not None and revenue > 0 and operating is not None:
        ratio = (revenue - operating) / revenue
        efficiency = f" Efficiency ratio {ratio * 100:.1f}%."
    basis = (
        f"Bank. Book value per share ${bvps:.2f}. Net income ${income / 1e9:.2f}bn. "
        f"ROE {roe * 100:.1f}%. Justified {pb:.2f}x book at a {KE * 100:.0f}% cost of equity. "
        f"{growth_note}.{efficiency} Free cash flow is not used. "
        f"Bull ${_round_px(bull):.2f}. Bear ${_round_px(bear):.2f}."
    )
    return _pack(price, base, bull, bear, "bank", basis)


def risk_reward(subject: dict) -> dict | None:
    """Base, bull, and bear. The published target is the base case."""
    price = _num(subject.get("price"))
    if price is None or price <= 0:
        return None
    shares = _shares(subject.get("shares"), price)
    if subject.get("bank") and shares:
        bank = _bank_value(subject, price, shares)
        if bank is not None:
            return bank
    revenue = _num(subject.get("revenue"))
    fcf = _num(subject.get("free_cash_flow"))
    eps = _num(subject.get("eps"))
    if eps is None or eps <= 0:
        income = _num(subject.get("net_income"))
        if income is not None and income > 0 and shares:
            eps = income / shares
    growth_raw = _cagr(subject.get("history"))
    growth = _clip_growth(growth_raw if growth_raw is not None else 0.04)
    growth_note = (
        f"{growth_raw * 100:.1f}% five-year revenue CAGR, used at {growth * 100:.1f}%"
        if growth_raw is not None
        else "4% growth, because the store has one annual revenue"
    )

    margin = None
    if revenue is not None and revenue > 0 and fcf is not None:
        margin = fcf / revenue
    cash = _num(subject.get("cash"))
    debt = _num(subject.get("debt"))
    dcf_base = dcf_bull = dcf_bear = None
    wacc = None
    if (
        not subject.get("bank")
        and margin is not None
        and FCF_DCF_MIN <= margin <= FCF_DCF_MAX
        and shares
        and revenue
        and cash is not None
        and debt is not None
    ):
        net_debt = debt - cash
        wacc = _wacc(price, shares, debt)
        dcf_base = _fcff(revenue, growth, margin, wacc, G_TERM, net_debt, shares)
        dcf_bull = _fcff(
            revenue,
            min(0.20, growth + 0.03),
            margin,
            max(0.06, wacc - 0.01),
            0.030,
            net_debt,
            shares,
        )
        dcf_bear = _fcff(
            revenue,
            max(-0.12, growth - 0.05),
            margin,
            wacc + 0.015,
            0.0,
            net_debt,
            shares,
        )
    if dcf_base is not None and wacc is not None and margin is not None:
        bull_txt = f"${_round_px(dcf_bull):.2f}" if dcf_bull else "n/a"
        bear_txt = f"${_round_px(dcf_bear):.2f}" if dcf_bear else "n/a"
        basis = (
            f"Base DCF. {growth_note}. FCF margin {margin * 100:.1f}%. "
            f"WACC {wacc * 100:.1f}%. Terminal growth {G_TERM * 100:.1f}% for {YEARS} years. "
            f"Bull {bull_txt}. Bear {bear_txt}."
        )
        return _pack(price, dcf_base, dcf_bull, dcf_bear, "dcf", basis)

    if eps is None or eps <= 0:
        return None
    pe = _justified_pe(growth)
    forward = eps * (1.0 + growth)
    base = forward * pe
    bull_g = min(0.20, growth + 0.03)
    bear_g = max(-0.12, growth - 0.05)
    bull = eps * (1.0 + bull_g) * min(PE_HI, pe + 3.0)
    bear = eps * (1.0 + bear_g) * max(PE_LO, pe - 4.0)
    if base <= 0:
        return None
    basis = (
        f"Base case is year-ahead earnings ${forward:.2f} at {pe:.0f}x. "
        f"{growth_note}. Free cash flow is too thin for the DCF. "
        f"Bull ${_round_px(bull):.2f}. Bear ${_round_px(bear):.2f}."
    )
    return _pack(price, base, bull, bear, "earnings", basis)


def reconcile_rating(rating: str | None, upside: float | None) -> str | None:
    """A bullish word does not survive a base case below the price."""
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
    out["bull_price"] = fair.get("bull")
    out["bear_price"] = fair.get("bear")
    out["rating"] = reconcile_rating(out.get("rating"), fair.get("upside_pct"))
    return out


def valuation_block(fair: dict | None) -> str:
    """Instructions appended to a local run. The number is already decided."""
    if not fair or fair.get("price") is None:
        return (
            "\n\n=== VALUATION ===\n"
            "No base-case model is in the packet. The 12-month target is CURRENT_PRICE. "
            "The rating is Hold. Upside is 0. Section 7 says the DCF inputs are missing. "
            "Do not invent a DCF or a higher target.\n"
        )
    return (
        "\n\n=== VALUATION ===\n"
        f"FAIR_VALUE: {fair['price']}\n"
        f"BULL: {fair.get('bull')}\n"
        f"BEAR: {fair.get('bear')}\n"
        f"METHOD: {fair.get('method')}\n"
        f"BASIS: {fair.get('basis')}\n"
        "The 12-month target is FAIR_VALUE, the base case. Copy it onto the cover. "
        "Do not raise FAIR_VALUE. Do not replace it with the average of bull, base, and bear. "
        "Upside is (FAIR_VALUE - CURRENT_PRICE) / CURRENT_PRICE and is negative when "
        "FAIR_VALUE is below the price. Hold is the ordinary rating. "
        "Buy only if FAIR_VALUE is at least 15% above CURRENT_PRICE. "
        "If FAIR_VALUE is below CURRENT_PRICE, the rating is Hold or Sell. "
        "Section 7 is this model. When METHOD is bank, show book value per share, "
        "net income, ROE, the efficiency ratio when BASIS includes one, and the "
        "justified price-to-book. Do not discount free cash flow for a bank. "
        "When METHOD is dcf, show the drivers, WACC, terminal growth, and the "
        "base, bull, and bear values. "
        "Probabilities are 25% bull, 50% base, 25% bear. "
        "The bear price is BEAR. The bull price is BULL.\n"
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


def _usable_row(row: dict) -> bool:
    try:
        import research_comps as comps
    except Exception:
        return True
    return not comps._comps_skip_reason(row)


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
                """
                SELECT ticker, fy, revenue, net_income, operating_income, diluted_eps,
                       free_cash_flow, diluted_shares, shares_outstanding, cash,
                       short_term_investments, stockholders_equity, total_debt,
                       long_term_debt, short_term_debt, currency, converted
                  FROM company_financials
                 WHERE ticker = ANY(%s) AND period_type = 'annual'
                 ORDER BY ticker, period_end DESC
                """,
                (tickers,),
            )
            grouped: dict[str, list[dict]] = {}
            for row in cur.fetchall() or []:
                key = (row.get("ticker") or "").upper()
                grouped.setdefault(key, []).append(dict(row))
            cur.execute(
                """
                SELECT symbol, industry
                  FROM security_meta
                 WHERE symbol = ANY(%s)
                """,
                (tickers,),
            )
            industries = {
                (row.get("symbol") or "").upper(): row.get("industry")
                for row in cur.fetchall() or []
            }
        quotes = comps._quotes(tickers)
        out: dict[str, dict | None] = {}
        for ticker in tickers:
            subject = _subject(grouped.get(ticker) or [], quotes.get(ticker))
            subject["bank"] = _is_bank(industries.get(ticker))
            out[ticker] = risk_reward(subject)
        return out
    except Exception as exc:
        print(f"[local-value] {exc!s:.160}", flush=True)
        return {}
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _subject(rows: list[dict], price) -> dict:
    usable = [row for row in rows if _usable_row(row)]
    latest = next((row for row in usable if (_num(row.get("revenue")) or 0) > 0), None)
    history = []
    equity_history = []
    for row in usable:
        year = _num(row.get("fy"))
        sales = _num(row.get("revenue"))
        if year is not None and sales is not None and sales > 0:
            history.append((year, sales))
        book = _num(row.get("stockholders_equity"))
        if year is not None and book is not None and book > 0:
            equity_history.append((year, book))
    if latest is None:
        return {"price": price, "history": history}
    cash = _num(latest.get("cash"))
    sti = _num(latest.get("short_term_investments"))
    if cash is None and sti is None:
        cash_total = None
    else:
        cash_total = (cash or 0.0) + (sti or 0.0)
    debt = _num(latest.get("total_debt"))
    if debt is None:
        long_debt = _num(latest.get("long_term_debt"))
        short_debt = _num(latest.get("short_term_debt"))
        if long_debt is None and short_debt is None:
            debt = None
        else:
            debt = (long_debt or 0.0) + (short_debt or 0.0)
    shares = _num(latest.get("diluted_shares")) or _num(latest.get("shares_outstanding"))
    return {
        "price": price,
        "revenue": latest.get("revenue"),
        "free_cash_flow": latest.get("free_cash_flow"),
        "net_income": latest.get("net_income"),
        "eps": latest.get("diluted_eps"),
        "shares": shares,
        "cash": cash_total,
        "debt": debt,
        "equity": latest.get("stockholders_equity"),
        "operating_income": latest.get("operating_income"),
        "history": history,
        "equity_history": equity_history,
    }
