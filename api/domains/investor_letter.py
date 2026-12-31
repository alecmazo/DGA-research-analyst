"""Investor letter for one account and one period.

The numbers are the desk books: the monthly performance series, SnapTrade
tax activity, and the open lots. A Fidelity statement is the secondary
check. Sale rows are proceeds. Realized gain is not computed, because the
sale cost basis is not in that feed.
"""
from __future__ import annotations

import calendar
import re
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

PERIODS = {
    "Q1": (1, 3, "Q1"),
    "Q2": (4, 6, "Q2"),
    "H1": (1, 6, "Semi-annual"),
    "Q3": (7, 9, "Q3"),
    "Q4": (10, 12, "Q4"),
    "FY": (1, 12, "Full Year"),
}

_LOGO = Path(__file__).resolve().parents[2] / "branding" / "dga_logo.png"
_ACTIVITY_CAP = 28
_CASH = {
    "SPAXX", "FDRXX", "SPRXX", "FZFXX", "FZDXX", "FDLXX", "VMFXX",
    "CASH", "USD", "FCASH",
}
_THESIS_FLOOR = 2.0


def period_key(raw: str) -> str:
    key = (raw or "").strip().upper().replace(" ", "").replace("-", "")
    if key in ("FULL", "FULLYEAR", "YEAR", "YTD"):
        return "FY"
    if key in ("H1", "1H", "SEMI", "SEMIANNUAL", "SA"):
        return "H1"
    if key not in PERIODS:
        raise ValueError("period must be Q1, Q2, Q3, Q4, H1, or FY")
    return key


def _num(v):
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _month_num(row: dict) -> int:
    raw = row.get("month")
    if isinstance(raw, int):
        return raw
    text = str(raw or "")
    if "-" in text:
        text = text.split("-")[-1]
    try:
        return int(text)
    except ValueError:
        return 0


def slice_months(monthly: list, period: str) -> list:
    start, end, _label = PERIODS[period]
    out = []
    for row in monthly or []:
        m = _month_num(row)
        if start <= m <= end and not row.get("skip"):
            out.append(row)
    out.sort(key=_month_num)
    return out


def quarter_rows(months: list, spy_before=None) -> list:
    """One row per quarter in this period. Return is the months compounded."""
    groups: dict[int, list] = {}
    for row in months or []:
        month = _month_num(row)
        if month < 1 or month > 12:
            continue
        groups.setdefault((month - 1) // 3 + 1, []).append(row)
    out = []
    prior = 0.0 if spy_before is None else _num(spy_before)
    for quarter in sorted(groups):
        rows = sorted(groups[quarter], key=_month_num)
        prod = 1.0
        saw_return = False
        for row in rows:
            ret = _num(row.get("return_pct"))
            if ret is None:
                continue
            prod *= 1.0 + ret / 100.0
            saw_return = True
        begin = _num(rows[0].get("beg_balance"))
        if begin is None:
            begin = _num(rows[0].get("start_value"))
        end = _num(rows[-1].get("end_balance"))
        if end is None:
            end = _num(rows[-1].get("end_value"))
        spy_end = None
        for row in reversed(rows):
            spy_end = _num(row.get("spy_ytd_pct"))
            if spy_end is not None:
                break
        spy_q = None
        if spy_end is not None and prior is not None:
            spy_q = ((1.0 + spy_end / 100.0) / (1.0 + prior / 100.0) - 1.0) * 100.0
        if spy_end is not None:
            prior = spy_end
        out.append({
            "label": f"Q{quarter}",
            "quarter": quarter,
            "beg_balance": begin,
            "end_balance": end,
            "return_pct": ((prod - 1.0) * 100.0) if saw_return else None,
            "spy_return_pct": spy_q,
        })
    return out


def prior_spy(monthly: list, period: str):
    """SPY year-to-date at the month before this period. January starts at zero."""
    start, _end, _label = PERIODS[period]
    if start <= 1:
        return 0.0
    best = None
    best_m = 0
    for row in monthly or []:
        m = _month_num(row)
        if 0 < m < start and row.get("spy_ytd_pct") is not None and m >= best_m:
            best = _num(row.get("spy_ytd_pct"))
            best_m = m
    return best


def reconcile(months: list) -> dict | None:
    """Beginning value, flows, and market change must add to the ending value."""
    if not months:
        return None
    begin = _num(months[0].get("beg_balance"))
    if begin is None:
        begin = _num(months[0].get("start_value"))
    end = _num(months[-1].get("end_balance"))
    if end is None:
        end = _num(months[-1].get("end_value"))
    deposits = 0.0
    withdrawals = 0.0
    gain = 0.0
    for row in months:
        detail = row.get("perf_detail") or {}
        deposits += _num(detail.get("deposits")) or 0.0
        withdrawals += _num(detail.get("withdrawals")) or 0.0
        # market_change on the monthly row does not add back to the ending
        # value. The gain that ties is ending minus beginning minus net flow.
        b = _num(row.get("beg_balance"))
        if b is None:
            b = _num(row.get("start_value")) or 0.0
        e = _num(row.get("end_balance"))
        if e is None:
            e = _num(row.get("end_value")) or 0.0
        net = _num(detail.get("net_flow"))
        if net is None:
            net = (_num(detail.get("deposits")) or 0.0) - (_num(detail.get("withdrawals")) or 0.0)
        gain += e - b - net
    begin = begin or 0.0
    end = end or 0.0
    expected = begin + deposits - withdrawals + gain
    residual = end - expected
    prod = 1.0
    for row in months:
        r = _num(row.get("return_pct"))
        if r is None:
            continue
        prod *= 1.0 + r / 100.0
    return {
        "begin": begin,
        "end": end,
        "deposits": deposits,
        "withdrawals": withdrawals,
        "gain": gain,
        "residual": residual,
        "ties": abs(residual) < 1.0,
        "return_pct": (prod - 1.0) * 100.0,
        "months": [_month_num(r) for r in months],
    }


def _plain(text: str) -> str:
    text = re.sub(r"\[\[[0-9]+\]\]\([^)]*\)", "", text or "")
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"https?://\S+", "", text)
    text = re.split(r"SECTION\s+\d+\b|RECENT DEVELOPMENTS", text, maxsplit=1, flags=re.I)[0]
    text = re.sub(r"[*_`#>━─]+", "", text)
    text = re.sub(r"\s+", " ", text).strip(" \t\"'")
    return text


def _ends_thesis(line: str) -> bool:
    """A rule or the next section. The pitch stops there."""
    s = (line or "").strip()
    if not s:
        return False
    if re.match(r"^\s{0,3}#{1,4}\s+\S", line):
        return True
    if re.match(r"^\s*\*\*[^*].{6,}\*\*:?\s*$", line):
        return True
    if re.match(r"^section\s+\d+\b", s, re.I):
        return True
    if re.search(r"recent developments", s, re.I):
        return True
    if len(s) >= 8 and set(s) <= set("━─—-_=~*| "):
        return True
    return False


def _block_after(md: str, label: str) -> str:
    """Prose under a bold label, including text on the label's own line."""
    lines = (md or "").splitlines()
    pat = re.compile(label, re.I)
    body = []
    started = False
    for line in lines:
        if not started:
            if not pat.search(line):
                continue
            started = True
            rest = pat.split(line, maxsplit=1)[-1]
            rest = re.sub(r"^[\s:*—\-]+", "", rest)
            rest = rest.replace("*", "").strip()
            if rest and not _ends_thesis(rest):
                body.append(rest)
            continue
        if _ends_thesis(line):
            break
        s = line.strip()
        if not s or s.startswith("|"):
            continue
        body.append(s)
        if sum(len(x) for x in body) >= 900:
            break
    return _plain(" ".join(body))[:700]


def _thesis_from_report(md: str) -> str:
    """The short recap of why the note owns the name."""
    if not md:
        return ""
    for label in (
        r"30-second pitch",
        r"our view in one paragraph",
        r"why we (?:rate|own|hold|buy)",
        r"investment thesis",
        r"bull case",
    ):
        got = _block_after(md, label)
        if len(got) >= 40:
            return got
    paras = []
    for line in md.splitlines():
        s = line.strip()
        if _ends_thesis(line) or not s or s.startswith("#") or s.startswith("|") or s.startswith(">"):
            if paras:
                break
            continue
        if re.match(r"^(DATE|TICKER|ENTITY|CURRENT_PRICE|MARKET_CAP)\b", s, re.I):
            continue
        paras.append(s)
        if sum(len(x) for x in paras) >= 700:
            break
    return _plain(" ".join(paras))[:700]


def _is_cash(row: dict) -> bool:
    sym = (row.get("symbol") or "").upper().rstrip("*")
    if sym in _CASH:
        return True
    return (row.get("asset_class") or "").lower() == "cash"


def _position_base(row: dict) -> float:
    mv = _num(row.get("mv"))
    if mv is not None and mv > 0:
        return mv
    cost = _num(row.get("cost"))
    if cost is not None and cost > 0:
        return cost
    return 0.0


def material_holds(positions: list) -> list:
    """Names that are at least 2% of the account. Cash is in the denominator only."""
    rows = list(positions or [])
    total = sum(_position_base(p) for p in rows)
    if total <= 0:
        return []
    out = []
    for p in rows:
        if _is_cash(p):
            continue
        weight = _position_base(p) / total * 100.0
        if weight + 1e-9 < _THESIS_FLOOR:
            continue
        item = dict(p)
        item["weight_pct"] = weight
        out.append(item)
    out.sort(key=lambda p: p["weight_pct"], reverse=True)
    return out


def _upside_line(row: dict) -> str:
    """Saved target against the live price on this report."""
    price = _num(row.get("price"))
    target = _num(row.get("price_target"))
    source = "Grok"
    stored = _num(row.get("upside_pct"))
    if target is None:
        target = _num(row.get("claude_price_target"))
        stored = _num(row.get("claude_upside_pct"))
        source = "Claude"
    upside = None
    if target is not None and price and price > 0:
        upside = (target - price) / price * 100.0
    elif stored is not None:
        upside = stored
    if target is None and upside is None:
        return "Upside is not on a saved report."
    if target is not None and upside is not None:
        return f"{source} target {_money(target)}, {upside:+.1f}% upside."
    if upside is not None:
        return f"{upside:+.1f}% upside."
    return f"{source} target {_money(target)}."


def _attach_reports(cur, positions: list) -> None:
    symbols = [(p.get("symbol") or "").upper() for p in positions if p.get("symbol")]
    if not symbols:
        return
    rows = _rows(
        cur,
        """
        SELECT DISTINCT ON (upper(ticker))
               ticker, report_md, report_md_claude,
               price_target, upside_pct, claude_price_target, claude_upside_pct
          FROM analyst_reports
         WHERE upper(ticker) = ANY(%s)
         ORDER BY upper(ticker),
                  CASE WHEN archived IS NOT TRUE THEN 0 ELSE 1 END,
                  generated_at DESC NULLS LAST
        """,
        (symbols,),
    )
    by = {}
    for r in rows or []:
        row = dict(r) if not isinstance(r, dict) else r
        by[(row.get("ticker") or "").upper()] = row
    for p in positions:
        rep = by.get((p.get("symbol") or "").upper()) or {}
        thesis = _thesis_from_report(rep.get("report_md") or "")
        if not thesis:
            thesis = _thesis_from_report(rep.get("report_md_claude") or "")
        p["thesis"] = thesis
        p["price_target"] = _num(rep.get("price_target"))
        p["upside_pct"] = _num(rep.get("upside_pct"))
        p["claude_price_target"] = _num(rep.get("claude_price_target"))
        p["claude_upside_pct"] = _num(rep.get("claude_upside_pct"))


def _xml(text: str) -> str:
    return (
        (text or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _money(v) -> str:
    n = _num(v)
    if n is None:
        return "—"
    sign = "-" if n < 0 else ""
    return f"{sign}${abs(n):,.2f}"


def _pct(v) -> str:
    n = _num(v)
    if n is None:
        return "—"
    return f"{n:+.2f}%"


def _today() -> date:
    return datetime.now(ZoneInfo("America/Los_Angeles")).date()


def _rows(cur, sql: str, params: tuple):
    """One query. A missing table does not abort the rest of the letter."""
    try:
        cur.execute("SAVEPOINT letter_q")
        cur.execute(sql, params)
        rows = cur.fetchall()
        cur.execute("RELEASE SAVEPOINT letter_q")
        return rows
    except Exception:
        try:
            cur.execute("ROLLBACK TO SAVEPOINT letter_q")
        except Exception:
            pass
        return []


def _bounds(period: str, year: int) -> tuple[date, date]:
    start_m, end_m, _label = PERIODS[period]
    start = date(year, start_m, 1)
    end = date(year, end_m, calendar.monthrange(year, end_m)[1])
    return start, end


def load_letter_books(cur, fund_id: str, period: str, prices: dict | None = None) -> dict:
    """Read one account's books for the letter. Prices are filled by the caller."""
    period = period_key(period)
    prices = prices or {}
    cur.execute(
        """
        SELECT name, short_name, inception_date, status, fund_type,
               mgmt_fee_pct, carry_pct, hurdle_pct
          FROM funds WHERE id = %s
        """,
        (fund_id,),
    )
    fund = cur.fetchone()
    if not fund:
        raise LookupError("account not found")
    fund = dict(fund)
    result = {}
    cached = _rows(
        cur,
        "SELECT result_json FROM managed_account_ytd_cache WHERE fund_id = %s",
        (fund_id,),
    )
    if cached:
        import json
        row = cached[0]
        raw = row["result_json"] if isinstance(row, dict) else row[0]
        if isinstance(raw, str):
            result = json.loads(raw) if raw else {}
        elif isinstance(raw, dict):
            result = raw
    year = int(result.get("year") or _today().year)
    monthly = ((result.get("monthly_chart") or {}).get("monthly")) or []
    months = slice_months(monthly, period)
    rec = reconcile(months)
    spy_base = prior_spy(monthly, period)
    spy_last = _num(months[-1].get("spy_ytd_pct")) if months else None
    spy = (spy_last - spy_base) if spy_last is not None and spy_base is not None else None
    ret = rec["return_pct"] if rec else None
    start, end = _bounds(period, year)

    tax = {"income": 0.0, "sell_proceeds": 0.0, "fees": 0.0, "tax_withheld": 0.0, "months": []}
    tax_rows = _rows(
        cur,
        """
        SELECT t.by_month
          FROM snaptrade_tax_ytd t
          JOIN snaptrade_accounts a ON a.account_id = t.account_id
         WHERE a.fund_id = %s AND t.year = %s
        """,
        (fund_id, year),
    )
    if tax_rows:
        import json
        for row in tax_rows:
            blob = row["by_month"] if isinstance(row, dict) else row[0]
            if isinstance(blob, str):
                blob = json.loads(blob)
            for item in blob or []:
                text = str(item.get("month") or "")
                try:
                    month_n = int(text.split("-")[1])
                except (IndexError, ValueError):
                    continue
                lo, hi, _name = PERIODS[period]
                if not (lo <= month_n <= hi):
                    continue
                tax["income"] += _num(item.get("income")) or 0.0
                tax["sell_proceeds"] += _num(item.get("sell_proceeds")) or 0.0
                tax["fees"] += _num(item.get("fees")) or 0.0
                tax["tax_withheld"] += _num(item.get("tax_withheld")) or 0.0
                if text not in tax["months"]:
                    tax["months"].append(text)

    activity = []
    activity_more = 0
    act_rows = _rows(
        cur,
        """
        SELECT a.trade_date, a.type, a.symbol, a.units, a.price, a.amount
          FROM snaptrade_activities a
          JOIN snaptrade_accounts sa ON sa.account_id = a.account_id
         WHERE sa.fund_id = %s
           AND a.trade_date >= %s AND a.trade_date <= %s
           AND UPPER(COALESCE(a.type, '')) IN ('SELL', 'DIVIDEND', 'INTEREST', 'FEE', 'TAX', 'REI')
         ORDER BY a.trade_date, a.symbol
        """,
        (fund_id, start, end),
    )
    if act_rows:
        rows = [dict(r) if not isinstance(r, dict) else r for r in act_rows]
        activity_more = max(0, len(rows) - _ACTIVITY_CAP)
        for r in rows[:_ACTIVITY_CAP]:
            activity.append({
                "date": str(r.get("trade_date") or "")[:10],
                "type": r.get("type") or "",
                "symbol": r.get("symbol") or "",
                "units": _num(r.get("units")),
                "price": _num(r.get("price")),
                "amount": _num(r.get("amount")),
            })

    cur.execute(
        """
        SELECT s.symbol, s.name AS sec_name, s.asset_class,
               SUM(tl.quantity) AS qty,
               SUM(tl.quantity * tl.cost_basis_per_unit)
                 / NULLIF(SUM(tl.quantity), 0) AS avg_cost,
               SUM(tl.quantity * tl.cost_basis_per_unit) AS cost_basis
          FROM tax_lots tl
          JOIN securities s ON s.id = tl.security_id
         WHERE tl.fund_id = %s AND tl.closed_at IS NULL
         GROUP BY s.symbol, s.name, s.asset_class
         ORDER BY SUM(tl.quantity * tl.cost_basis_per_unit) DESC NULLS LAST
        """,
        (fund_id,),
    )
    positions = []
    for r in cur.fetchall():
        row = dict(r) if not isinstance(r, dict) else r
        sym = row.get("symbol") or ""
        qty = _num(row.get("qty")) or 0.0
        cost = _num(row.get("cost_basis"))
        price = _num(prices.get(sym))
        mv = qty * price if price is not None else None
        positions.append({
            "symbol": sym,
            "name": row.get("sec_name") or "",
            "asset_class": row.get("asset_class") or "",
            "qty": qty,
            "avg_cost": _num(row.get("avg_cost")),
            "cost": cost,
            "price": price,
            "mv": mv,
            "pl": (mv - cost) if mv is not None and cost is not None else None,
        })
    _attach_reports(cur, positions)

    flows = []
    for f in result.get("flows") or []:
        day = str(f.get("date") or "")[:10]
        if len(day) < 10:
            continue
        try:
            got = date.fromisoformat(day)
        except ValueError:
            continue
        if start <= got <= end:
            flows.append({
                "date": day,
                "action": f.get("action") or f.get("type") or "",
                "symbol": f.get("symbol") or "",
                "amount": _num(f.get("amount")),
            })
    flows.sort(key=lambda f: f["date"], reverse=True)

    lps = []
    if (fund.get("fund_type") or "") != "managed_account":
        lp_rows = _rows(
            cur,
            """
            SELECT l.legal_name,
                   COALESCE(SUM(c.commitment_amount), 0) AS commitment
              FROM lps l
              LEFT JOIN commitments c ON c.lp_id = l.id AND c.superseded_by IS NULL
             WHERE l.fund_id = %s AND l.status = 'active'
             GROUP BY l.id, l.legal_name
            HAVING COALESCE(SUM(c.commitment_amount), 0) > 0
             ORDER BY commitment DESC
            """,
            (fund_id,),
        )
        for r in lp_rows:
            row = dict(r) if not isinstance(r, dict) else r
            lps.append({
                "name": row.get("legal_name") or "",
                "commitment": _num(row.get("commitment")) or 0.0,
            })

    _lo, _hi, nice = PERIODS[period]
    return {
        "name": fund.get("name") or "Account",
        "short_name": fund.get("short_name") or "",
        "fund_type": fund.get("fund_type") or "",
        "status": fund.get("status") or "",
        "inception": str(fund.get("inception_date") or "")[:10],
        "fee_pct": _num(fund.get("mgmt_fee_pct")),
        "carry_pct": _num(fund.get("carry_pct")),
        "hurdle_pct": _num(fund.get("hurdle_pct")),
        "fund_id": str(fund_id),
        "period": period,
        "period_label": f"{nice} {year}",
        "year": year,
        "months": months,
        "quarters": quarter_rows(months, prior_spy(monthly, period)),
        "spy_before_pct": prior_spy(monthly, period),
        "reconcile": rec,
        "spy_return_pct": spy,
        "alpha_pct": (ret - spy) if ret is not None and spy is not None else None,
        "tax": tax,
        "activity": activity,
        "activity_more": activity_more,
        "positions": positions,
        "flows": flows[:40],
        "flows_more": max(0, len(flows) - 40),
        "lps": lps,
        "as_of": _today().isoformat(),
        "prepared": _today().strftime("%B %d, %Y"),
    }


def apply_prices(books: dict, prices: dict) -> dict:
    out = dict(books)
    rows = []
    for p in books.get("positions") or []:
        row = dict(p)
        price = _num((prices or {}).get(row.get("symbol")))
        if price is not None:
            qty = _num(row.get("qty")) or 0.0
            cost = _num(row.get("cost"))
            mv = qty * price
            row["price"] = price
            row["mv"] = mv
            row["pl"] = (mv - cost) if cost is not None else None
        rows.append(row)
    out["positions"] = rows
    return out


_LETTER_HEADS = {"letter", "cover letter", "the letter"}
_NOTES_HEADS = {"notes", "important notes", "important note", "note"}
_BOOK_HEADS = {
    "performance", "quarterly book", "monthly book", "holdings",
    "why we hold these", "tax activity",
    "sales, dividends, and fees", "external cash", "dga capital",
}


def blocks_plain(blocks: list | None) -> str:
    lines = []
    for block in blocks or []:
        text = "".join(str(run.get("text") or "") for run in (block.get("runs") or []))
        text = " ".join(text.split())
        if text:
            lines.append(text)
    return "\n\n".join(lines)


def clean_blocks(raw) -> list:
    """Keep imported Word runs. Anything else is dropped."""
    out = []
    if not isinstance(raw, list):
        return out
    for item in raw[:80]:
        if not isinstance(item, dict):
            continue
        runs = []
        for run in item.get("runs") or []:
            if not isinstance(run, dict):
                continue
            text = str(run.get("text") or "")
            if not text:
                continue
            runs.append({
                "text": text[:2000],
                "bold": bool(run.get("bold")),
                "italic": bool(run.get("italic")),
                "underline": bool(run.get("underline")),
            })
        if not runs:
            continue
        kind = str(item.get("kind") or "p")
        if kind not in ("p", "h", "li"):
            kind = "p"
        out.append({"kind": kind, "runs": runs})
    return out


def parse_letter_docx(data: bytes) -> dict:
    """Read a Word file into the letter and the important notes, keeping bold, italic, and underline."""
    import io
    from docx import Document

    doc = Document(io.BytesIO(data))
    section = "letter"
    letter, notes = [], []
    for para in doc.paragraphs:
        text = (para.text or "").strip()
        style = ""
        if para.style is not None:
            style = str(para.style.name or "")
        key = text.lower().rstrip(":")
        is_head = style.lower().startswith("heading") or style.lower() == "title"
        if key in _NOTES_HEADS or key.startswith("important note"):
            section = "notes"
            continue
        if key in _LETTER_HEADS:
            section = "letter"
            continue
        if key in _BOOK_HEADS and (is_head or key != "dga capital"):
            if key == "dga capital":
                continue
            section = "skip"
            continue
        if section == "skip" or not text:
            continue
        runs = []
        for run in para.runs:
            if not run.text:
                continue
            runs.append({
                "text": run.text,
                "bold": bool(run.bold),
                "italic": bool(run.italic),
                "underline": bool(run.underline),
            })
        if not runs:
            runs = [{"text": text, "bold": False, "italic": False, "underline": False}]
        kind = "li" if "list" in style.lower() else ("h" if is_head else "p")
        block = {"kind": kind, "runs": runs}
        (notes if section == "notes" else letter).append(block)
    return {
        "letter": blocks_plain(letter),
        "notes": blocks_plain(notes),
        "letter_blocks": letter,
        "notes_blocks": notes,
    }


def _runs_markup(runs: list) -> str:
    parts = []
    for run in runs or []:
        text = _xml(str(run.get("text") or ""))
        if run.get("bold"):
            text = f"<b>{text}</b>"
        if run.get("italic"):
            text = f"<i>{text}</i>"
        if run.get("underline"):
            text = f"<u>{text}</u>"
        parts.append(text)
    return "".join(parts)


def render_investor_letter(books: dict, cover_letter: str = "", notes: str = "",
                           letter_blocks: list | None = None,
                           notes_blocks: list | None = None) -> bytes:
    """One PDF. The cover letter is the text Alec wrote for this period."""
    import io
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_JUSTIFY, TA_RIGHT
    from reportlab.lib.pagesizes import letter as page_size
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import inch
    from reportlab.platypus import (
        SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle,
        HRFlowable, Image as RLImage,
    )

    navy = colors.HexColor("#0a1628")
    gold = colors.HexColor("#c4a35a")
    green = colors.HexColor("#166534")
    red = colors.HexColor("#991b1b")
    ink = colors.HexColor("#1e293b")
    mute = colors.HexColor("#64748b")
    line = colors.HexColor("#e2e8f0")
    paper = colors.white
    band = colors.HexColor("#f8fafc")

    styles = getSampleStyleSheet()
    kicker = ParagraphStyle(
        "kicker", parent=styles["Normal"], fontName="Times-Bold",
        fontSize=9, textColor=gold, tracking=1.2, spaceAfter=2,
    )
    title = ParagraphStyle(
        "title", parent=styles["Normal"], fontName="Times-Bold",
        fontSize=22, leading=26, textColor=navy, spaceAfter=2,
    )
    sub = ParagraphStyle(
        "sub", parent=styles["Normal"], fontName="Times-Roman",
        fontSize=10, leading=13, textColor=mute, spaceAfter=8,
    )
    letter = ParagraphStyle(
        "letter", parent=styles["Normal"], fontName="Times-Roman",
        fontSize=11, leading=15, textColor=ink, alignment=TA_JUSTIFY, spaceAfter=8,
    )
    h = ParagraphStyle(
        "h", parent=styles["Normal"], fontName="Times-Bold",
        fontSize=13, leading=16, textColor=navy, spaceBefore=12, spaceAfter=4,
    )
    note = ParagraphStyle(
        "note", parent=styles["Normal"], fontName="Times-Italic",
        fontSize=8.5, leading=11, textColor=mute, spaceBefore=3, spaceAfter=6,
    )
    right = ParagraphStyle(
        "right", parent=styles["Normal"], fontName="Times-Roman",
        fontSize=9, leading=12, textColor=navy, alignment=TA_RIGHT,
    )

    def table(data, widths, header=True):
        t = Table(data, colWidths=widths, repeatRows=1 if header else 0)
        style = [
            ("FONTNAME", (0, 0), (-1, 0), "Times-Bold") if header else ("FONTNAME", (0, 0), (-1, 0), "Times-Roman"),
            ("FONTNAME", (0, 1), (-1, -1), "Times-Roman"),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white if header else navy),
            ("BACKGROUND", (0, 0), (-1, 0), navy if header else paper),
            ("TEXTCOLOR", (0, 1), (-1, -1), ink),
            ("BACKGROUND", (0, 1), (-1, -1), paper),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [paper, band]),
            ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ("LINEBELOW", (0, 0), (-1, 0), 0.4, gold),
            ("LINEBELOW", (0, 1), (-1, -2), 0.2, line),
        ]
        t.setStyle(TableStyle(style))
        return t

    usable = 7.1 * inch
    story = []
    logo = None
    if _LOGO.exists():
        img = RLImage(str(_LOGO))
        aspect = img.imageWidth / float(img.imageHeight or 1)
        height = 0.72 * inch
        logo = RLImage(str(_LOGO), width=height * aspect, height=height)
    who = _xml(books.get("name") or "Account")
    short = _xml(books.get("short_name") or "")
    kind = "Managed account" if books.get("fund_type") == "managed_account" else "Limited partnership"
    head_left = [logo] if logo else [Paragraph("DGA CAPITAL", title)]
    head_right = Paragraph(
        f"DGA CAPITAL<br/>Confidential<br/>{_xml(books.get('prepared') or '')}",
        right,
    )
    head = Table([[head_left[0], head_right]], colWidths=[usable - 1.8 * inch, 1.8 * inch])
    head.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("BACKGROUND", (0, 0), (-1, -1), paper),
    ]))
    story.append(head)
    story.append(Spacer(1, 4))
    story.append(HRFlowable(width="100%", thickness=2.2, color=navy, spaceAfter=1))
    story.append(HRFlowable(width="100%", thickness=1.1, color=gold, spaceBefore=1, spaceAfter=8))
    story.append(Paragraph("INVESTOR LETTER", kicker))
    story.append(Paragraph(_xml(books.get("period_label") or ""), title))
    story.append(Paragraph(
        f"{who}" + (f"  ·  {short}" if short else "") + f"  ·  {kind}",
        sub,
    ))

    terms = []
    if books.get("inception"):
        terms.append(f"Inception {_xml(books['inception'])}")
    if books.get("fee_pct") is not None:
        terms.append(f"Management fee {books['fee_pct'] * 100:.2f}%")
    if books.get("carry_pct") is not None:
        terms.append(f"Carry {books['carry_pct'] * 100:.0f}%")
    if books.get("hurdle_pct") is not None:
        terms.append(f"Hurdle {books['hurdle_pct'] * 100:.0f}%")
    if terms:
        story.append(Paragraph("  ·  ".join(terms), note))

    _append_performance(story, books, h, letter, note, table, usable, navy, gold, band, green, red)

    story.append(Paragraph("Letter", h))
    formatted = clean_blocks(letter_blocks)
    body = (cover_letter or "").strip()
    if formatted:
        for block in formatted:
            markup = _runs_markup(block.get("runs") or [])
            if not markup:
                continue
            if block.get("kind") == "li":
                markup = "• " + markup
            story.append(Paragraph(markup, letter))
    elif not body:
        story.append(Paragraph("No cover letter was written for this report.", letter))
    else:
        for block in body.replace("\r\n", "\n").split("\n\n"):
            line_text = " ".join(part.strip() for part in block.split("\n") if part.strip())
            if line_text:
                story.append(Paragraph(_xml(line_text), letter))

    note_blocks = clean_blocks(notes_blocks)
    note_text = (notes or "").strip()
    if note_blocks or note_text:
        story.append(Paragraph("Important notes", h))
        if note_blocks:
            for block in note_blocks:
                markup = _runs_markup(block.get("runs") or [])
                if not markup:
                    continue
                if block.get("kind") == "li":
                    markup = "• " + markup
                story.append(Paragraph(markup, letter))
        else:
            for block in note_text.replace("\r\n", "\n").split("\n\n"):
                line_text = " ".join(part.strip() for part in block.split("\n") if part.strip())
                if line_text:
                    story.append(Paragraph(_xml(line_text), letter))

    positions = books.get("positions") or []
    if positions:
        story.append(Paragraph("Holdings", h))
        story.append(Paragraph(
            f"Open lots marked with the live price on { _xml(books.get('prepared') or 'the report date') }. "
            "This is not a freeze of the book at the period end.",
            note,
        ))
        pos_rows = [["Symbol", "Name", "Qty", "Avg cost", "Price", "Market value", "Unrealized"]]
        for p in positions:
            pos_rows.append([
                p.get("symbol") or "",
                (p.get("name") or "")[:22],
                f"{p.get('qty') or 0:,.2f}",
                _money(p.get("avg_cost")),
                _money(p.get("price")),
                _money(p.get("mv")),
                _money(p.get("pl")),
            ])
        story.append(table(
            pos_rows,
            [0.7 * inch, 1.7 * inch, 0.8 * inch, 0.9 * inch, 0.9 * inch, 1.15 * inch, 0.95 * inch],
        ))

    holds = material_holds(positions)
    if holds:
        story.append(Paragraph("Why we hold these", h))
        story.append(Paragraph(
            "Each name is at least 2% of this account. The recap is the saved research note. "
            "Upside is that note's target against the live price on this report.",
            note,
        ))
        for p in holds:
            sym = p.get("symbol") or ""
            thesis = (p.get("thesis") or "").strip() or "No saved thesis is on file."
            story.append(Paragraph(
                f"<b>{_xml(sym)}</b> is {p['weight_pct']:.1f}% of the book. "
                f"{_xml(_upside_line(p))} {_xml(thesis)}",
                letter,
            ))

    flows = books.get("flows") or []
    if flows:
        story.append(Paragraph("External cash", h))
        flow_rows = [["Date", "Action", "Symbol", "Amount"]]
        for f in flows:
            flow_rows.append([
                f.get("date") or "",
                str(f.get("action") or "")[:22],
                str(f.get("symbol") or "—")[:12],
                _money(f.get("amount")),
            ])
        story.append(table(flow_rows, [1.2 * inch, 2.2 * inch, 1.3 * inch, 2.4 * inch]))
        if books.get("flows_more"):
            story.append(Paragraph(
                f"{books['flows_more']} earlier cash lines in this period are not printed here.",
                note,
            ))

    tax = books.get("tax") or {}
    story.append(Paragraph("Tax activity", h))
    story.append(Paragraph(
        "SnapTrade activity for the months in this period. A Fidelity statement is the secondary reconciliation. "
        "Sell proceeds are cash received on sales. This letter does not compute realized gain, because the cost basis of those sales is not in this feed.",
        note,
    ))
    tax_rows = [
        ["", "Amount"],
        ["Income (dividends and interest)", _money(tax.get("income"))],
        ["Sell proceeds", _money(tax.get("sell_proceeds"))],
        ["Fees", _money(tax.get("fees"))],
        ["Tax withheld", _money(tax.get("tax_withheld"))],
    ]
    story.append(table(tax_rows, [4.6 * inch, 2.5 * inch]))
    if tax.get("months"):
        story.append(Paragraph("Months in the tax book: " + ", ".join(tax["months"]) + ".", note))

    activity = books.get("activity") or []
    if activity:
        story.append(Paragraph("Sales, dividends, and fees", h))
        act_rows = [["Date", "Type", "Symbol", "Units", "Price", "Amount"]]
        for a in activity:
            act_rows.append([
                a.get("date") or "",
                str(a.get("type") or "")[:16],
                str(a.get("symbol") or "")[:12],
                f"{a['units']:,.4f}".rstrip("0").rstrip(".") if a.get("units") is not None else "—",
                _money(a.get("price")) if a.get("price") else "—",
                _money(a.get("amount")),
            ])
        story.append(table(
            act_rows,
            [0.95 * inch, 1.15 * inch, 0.9 * inch, 1.15 * inch, 1.15 * inch, 1.8 * inch],
        ))
        if books.get("activity_more"):
            story.append(Paragraph(
                f"{books['activity_more']} more lines are in the activity book and are not printed here.",
                note,
            ))

    lps = books.get("lps") or []
    if lps:
        story.append(Paragraph("Limited partners", h))
        total = sum(_num(lp.get("commitment")) or 0 for lp in lps) or 0
        lp_rows = [["Partner", "Commitment", "Share"]]
        for lp in lps:
            comm = _num(lp.get("commitment")) or 0
            share = (comm / total * 100.0) if total else 0
            lp_rows.append([
                (lp.get("name") or "")[:42],
                _money(comm),
                f"{share:.1f}%",
            ])
        story.append(table(lp_rows, [3.6 * inch, 1.8 * inch, 1.7 * inch]))

    story.append(Spacer(1, 10))
    story.append(HRFlowable(width="100%", thickness=0.4, color=gold, spaceAfter=4))
    story.append(Paragraph(
        "DGA Capital  ·  Prepared for the account holder  ·  "
        "Figures are the desk books. Fidelity reports are the secondary reconciliation.  ·  "
        f"Prepared {_xml(books.get('prepared') or '')}.",
        note,
    ))

    buf = io.BytesIO()
    account = books.get("short_name") or books.get("name") or "Account"

    def _page(canvas, doc):
        canvas.saveState()
        width, height = page_size
        canvas.setFillColor(navy)
        canvas.rect(0, height - 28, width, 28, fill=1, stroke=0)
        canvas.setFillColor(colors.white)
        canvas.setFont("Times-Bold", 9)
        canvas.drawString(0.7 * inch, height - 18, "DGA CAPITAL")
        canvas.setFont("Times-Roman", 8)
        canvas.drawRightString(width - 0.7 * inch, height - 18, "Confidential")
        canvas.setFillColor(gold)
        canvas.rect(0, 0, width, 18, fill=1, stroke=0)
        canvas.setFillColor(navy)
        canvas.setFont("Times-Roman", 8)
        canvas.drawString(0.7 * inch, 6, str(account)[:40])
        canvas.drawRightString(width - 0.7 * inch, 6, f"Page {doc.page}")
        canvas.restoreState()

    doc = SimpleDocTemplate(
        buf, pagesize=page_size,
        leftMargin=0.7 * inch, rightMargin=0.7 * inch,
        topMargin=0.62 * inch, bottomMargin=0.42 * inch,
        title=f"DGA Capital {books.get('period_label') or ''} {account}",
        author="DGA Capital",
    )
    doc.pageCompression = 0
    doc.build(story, onFirstPage=_page, onLaterPages=_page)
    return buf.getvalue()


def _quarters(books: dict) -> list:
    if books.get("quarters"):
        return list(books.get("quarters") or [])
    return quarter_rows(books.get("months") or [], books.get("spy_before_pct"))


def _append_performance(story, books, h, letter, note, table, usable, navy, gold, band, green, red):
    from reportlab.lib.units import inch
    from reportlab.platypus import Paragraph, Spacer, Table, TableStyle

    rec = books.get("reconcile") or None
    story.append(Paragraph("Performance", h))
    if not rec:
        story.append(Paragraph(
            "This period is not in the monthly performance book yet.",
            letter,
        ))
        return
    alpha = books.get("alpha_pct")
    metrics = [[
        "Beginning value", "Ending value", "Period return", "S&P 500", "Alpha",
    ], [
        _money(rec["begin"]), _money(rec["end"]), _pct(rec["return_pct"]),
        _pct(books.get("spy_return_pct")), _pct(alpha),
    ]]
    metric = Table(metrics, colWidths=[usable / 5.0] * 5)
    metric.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), navy),
        ("TEXTCOLOR", (0, 0), (-1, 0), gold),
        ("BACKGROUND", (0, 1), (-1, 1), band),
        ("TEXTCOLOR", (0, 1), (-1, 1), navy),
        ("FONTNAME", (0, 0), (-1, -1), "Times-Bold"),
        ("FONTSIZE", (0, 0), (-1, 0), 7.5),
        ("FONTSIZE", (0, 1), (-1, 1), 10),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("BOX", (0, 0), (-1, -1), 0.6, navy),
    ]))
    story.append(metric)
    story.append(Spacer(1, 8))
    quarters = _quarters(books)
    story.append(_bars(quarters, usable, 148, navy, green, red))
    story.append(Spacer(1, 6))
    tie = (
        "The identity ties to the ending value."
        if rec.get("ties")
        else f"The identity is off by {_money(rec.get('residual'))}. That residual is shown, not dropped."
    )
    rows = [
        ["", "Amount"],
        ["Beginning value", _money(rec["begin"])],
        ["Deposits", _money(rec["deposits"])],
        ["Withdrawals", _money(-abs(rec["withdrawals"]))],
        ["Investment gain", _money(rec["gain"])],
        ["Ending value", _money(rec["end"])],
    ]
    story.append(table(rows, [4.6 * inch, 2.5 * inch]))
    story.append(Paragraph(tie + " Ending value is the book for the last month in this period.", note))

    quarter_table = [["Quarter", "Begin", "End", "Return", "S&P 500"]]
    for q in quarters:
        quarter_table.append([
            str(q.get("label") or ""),
            _money(q.get("beg_balance")),
            _money(q.get("end_balance")),
            _pct(q.get("return_pct")),
            _pct(q.get("spy_return_pct")),
        ])
    story.append(Paragraph("Quarterly book", h))
    story.append(table(quarter_table, [1.1 * inch, 1.5 * inch, 1.5 * inch, 1.5 * inch, 1.5 * inch]))


def _bars(quarters: list, width: float, height: float, navy, green, red):
    from reportlab.graphics.shapes import Drawing, Rect, String, Line
    from reportlab.lib import colors
    drawing = Drawing(width, height)
    vals = [_num(q.get("return_pct")) or 0.0 for q in quarters]
    if not vals:
        return drawing
    peak = max(abs(v) for v in vals) or 1.0
    n = len(vals)
    left, right, bottom, top = 8, 8, 16, 12
    plot_h = height - bottom - top
    zero_y = bottom + plot_h / 2.0
    drawing.add(Line(left, zero_y, width - right, zero_y, strokeColor=colors.HexColor("#94a3b8"), strokeWidth=0.5))
    gap = (width - left - right) / n
    bar_w = max(gap * 0.55, 4)
    for i, (q, v) in enumerate(zip(quarters, vals)):
        h = (abs(v) / peak) * (plot_h / 2.0 - 2)
        x = left + i * gap + (gap - bar_w) / 2.0
        y = zero_y if v >= 0 else zero_y - h
        col = green if v >= 0 else red
        drawing.add(Rect(x, y, bar_w, max(h, 0.8), fillColor=col, strokeColor=col, strokeWidth=0))
        label = str(q.get("label") or "")[:3]
        drawing.add(String(x, 3, label, fontName="Times-Roman", fontSize=7, fillColor=navy))
    drawing.add(String(left, height - 10, "Period return by quarter", fontName="Times-Italic", fontSize=8, fillColor=navy))
    return drawing


DROPBOX_FOLDER = "Financial Report"


def letter_filename(books: dict) -> str:
    """ANAT-DEF_Q1_2026_Financial_Report.docx"""
    short = re.sub(r"[^A-Za-z0-9._-]+", "", str(books.get("short_name") or "Account")).strip("._-")
    short = short or "Account"
    period = re.sub(r"[^A-Za-z0-9]+", "", str(books.get("period") or "FY")) or "FY"
    year = re.sub(r"[^0-9]", "", str(books.get("year") or ""))[:4]
    tail = f"{period}_{year}" if year else period
    return f"{short}_{tail}_Financial_Report.docx"


def _docx_table(doc, rows: list):
    if not rows:
        return
    width = max(len(r) for r in rows)
    table = doc.add_table(rows=len(rows), cols=width)
    table.style = "Table Grid"
    for i, row in enumerate(rows):
        for j in range(width):
            val = row[j] if j < len(row) else ""
            cell = table.rows[i].cells[j]
            cell.text = "" if val is None else str(val)
            if i == 0:
                for p in cell.paragraphs:
                    for run in p.runs:
                        run.bold = True


def _docx_blocks(doc, blocks: list, fallback: str, empty: str) -> None:
    formatted = clean_blocks(blocks)
    if formatted:
        for block in formatted:
            para = doc.add_paragraph()
            if block.get("kind") == "li":
                try:
                    para.style = "List Bullet"
                except Exception:
                    pass
            for run in block.get("runs") or []:
                piece = para.add_run(str(run.get("text") or ""))
                piece.bold = bool(run.get("bold"))
                piece.italic = bool(run.get("italic"))
                piece.underline = bool(run.get("underline"))
        return
    body = (fallback or "").strip()
    if not body:
        if empty:
            doc.add_paragraph(empty)
        return
    for block in body.replace("\r\n", "\n").split("\n\n"):
        line = " ".join(part.strip() for part in block.split("\n") if part.strip())
        if line:
            doc.add_paragraph(line)


def render_investor_letter_docx(books: dict, cover_letter: str = "", notes: str = "",
                                letter_blocks: list | None = None,
                                notes_blocks: list | None = None) -> bytes:
    """Editable Word copy of the letter. The cover note is ordinary paragraphs."""
    import io
    from docx import Document
    from docx.shared import Inches, Pt

    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(11)
    for section in doc.sections:
        section.left_margin = Inches(0.85)
        section.right_margin = Inches(0.85)
        section.top_margin = Inches(0.8)
        section.bottom_margin = Inches(0.75)

    who = books.get("name") or "Account"
    short = books.get("short_name") or ""
    doc.add_heading("DGA Capital", level=0)
    kind = "Managed account" if books.get("fund_type") == "managed_account" else "Limited partnership"
    subtitle = f"{books.get('period_label') or ''}  ·  {who}"
    if short:
        subtitle += f"  ·  {short}"
    subtitle += f"  ·  {kind}"
    doc.add_paragraph(subtitle)
    if books.get("prepared"):
        doc.add_paragraph(f"Prepared {books.get('prepared')}")

    rec = books.get("reconcile") or None
    doc.add_heading("Performance", level=1)
    if not rec:
        doc.add_paragraph("This period is not in the monthly performance book yet.")
    else:
        _docx_table(doc, [
            ["Beginning value", "Ending value", "Period return", "S&P 500", "Alpha"],
            [
                _money(rec.get("begin")), _money(rec.get("end")), _pct(rec.get("return_pct")),
                _pct(books.get("spy_return_pct")), _pct(books.get("alpha_pct")),
            ],
        ])
        tie = (
            "The identity ties to the ending value."
            if rec.get("ties")
            else f"The identity is off by {_money(rec.get('residual'))}."
        )
        doc.add_paragraph(tie)
        doc.add_heading("Quarterly book", level=2)
        quarter_table = [["Quarter", "Begin", "End", "Return", "S&P 500"]]
        for q in _quarters(books):
            quarter_table.append([
                str(q.get("label") or ""),
                _money(q.get("beg_balance")),
                _money(q.get("end_balance")),
                _pct(q.get("return_pct")),
                _pct(q.get("spy_return_pct")),
            ])
        _docx_table(doc, quarter_table)

    doc.add_heading("Letter", level=1)
    _docx_blocks(doc, letter_blocks or [], cover_letter, "No cover letter was written for this report.")
    if clean_blocks(notes_blocks) or (notes or "").strip():
        doc.add_heading("Important notes", level=1)
        _docx_blocks(doc, notes_blocks or [], notes, "")

    positions = books.get("positions") or []
    if positions:
        doc.add_heading("Holdings", level=1)
        pos_rows = [["Symbol", "Name", "Qty", "Avg cost", "Price", "Market value", "Unrealized"]]
        for p in positions:
            pos_rows.append([
                p.get("symbol") or "",
                p.get("name") or "",
                f"{p.get('qty') or 0:,.2f}",
                _money(p.get("avg_cost")),
                _money(p.get("price")),
                _money(p.get("mv")),
                _money(p.get("pl")),
            ])
        _docx_table(doc, pos_rows)

    holds = material_holds(positions)
    if holds:
        doc.add_heading("Why we hold these", level=1)
        doc.add_paragraph(
            "Each name is at least 2% of this account. The recap is the saved research note. "
            "Upside is that note's target against the live price on this report."
        )
        for p in holds:
            sym = p.get("symbol") or ""
            thesis = (p.get("thesis") or "").strip() or "No saved thesis is on file."
            doc.add_paragraph(
                f"{sym} is {p['weight_pct']:.1f}% of the book. {_upside_line(p)} {thesis}"
            )

    flows = books.get("flows") or []
    if flows:
        doc.add_heading("External cash", level=1)
        flow_rows = [["Date", "Action", "Symbol", "Amount"]]
        for f in flows:
            flow_rows.append([
                f.get("date") or "",
                str(f.get("action") or ""),
                str(f.get("symbol") or ""),
                _money(f.get("amount")),
            ])
        _docx_table(doc, flow_rows)

    tax = books.get("tax") or {}
    doc.add_heading("Tax activity", level=1)
    _docx_table(doc, [
        ["", "Amount"],
        ["Income (dividends and interest)", _money(tax.get("income"))],
        ["Sell proceeds", _money(tax.get("sell_proceeds"))],
        ["Fees", _money(tax.get("fees"))],
        ["Tax withheld", _money(tax.get("tax_withheld"))],
    ])

    activity = books.get("activity") or []
    if activity:
        doc.add_heading("Sales, dividends, and fees", level=1)
        act_rows = [["Date", "Type", "Symbol", "Units", "Price", "Amount"]]
        for a in activity:
            act_rows.append([
                a.get("date") or "",
                str(a.get("type") or ""),
                str(a.get("symbol") or ""),
                f"{a['units']:,.4f}".rstrip("0").rstrip(".") if a.get("units") is not None else "—",
                _money(a.get("price")) if a.get("price") else "—",
                _money(a.get("amount")),
            ])
        _docx_table(doc, act_rows)

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def publish_letter_docx(data: bytes, filename: str) -> dict:
    """Write the Word file into Dropbox folder Financial Report. Creates the folder."""
    import tempfile
    try:
        import DGA_analyst as analyst
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:200]}
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / filename
        path.write_bytes(data)
        result = analyst.push_to_dropbox([path], dest_subfolder=DROPBOX_FOLDER)
    if isinstance(result, dict):
        result["folder"] = DROPBOX_FOLDER
        return result
    return {"ok": False, "error": "Dropbox returned nothing", "folder": DROPBOX_FOLDER}


def delete_dropbox_file(path: str) -> None:
    if not path:
        return
    try:
        import DGA_analyst as analyst
        dbx = analyst._dropbox_client()
        if dbx is None:
            return
        dbx.files_delete_v2(path)
    except Exception as exc:
        msg = str(exc).lower()
        if "not_found" in msg or "not found" in msg:
            return
        print(f"[investor-letter] dropbox delete: {exc!s:.160}", flush=True)


def _ensure_financial_reports(cur) -> None:
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS financial_reports (
            id TEXT PRIMARY KEY,
            fund_id TEXT NOT NULL,
            short_name TEXT,
            account_name TEXT,
            period TEXT NOT NULL,
            year INT NOT NULL,
            period_label TEXT,
            cover_letter TEXT,
            filename TEXT,
            dropbox_path TEXT,
            web_url TEXT,
            docx BYTEA,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    cur.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS financial_reports_book
            ON financial_reports (fund_id, period, year)
        """
    )


def _stamp(value) -> str | None:
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        text = value.isoformat()
        return text.replace("+00:00", "Z")
    return str(value)


def upsert_financial_report(cur, books: dict, cover: str, filename: str,
                            docx: bytes, dropbox_path: str, web_url: str) -> dict:
    import uuid
    _ensure_financial_reports(cur)
    cur.execute(
        """
        INSERT INTO financial_reports (
            id, fund_id, short_name, account_name, period, year, period_label,
            cover_letter, filename, dropbox_path, web_url, docx
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (fund_id, period, year) DO UPDATE SET
            short_name = EXCLUDED.short_name,
            account_name = EXCLUDED.account_name,
            period_label = EXCLUDED.period_label,
            cover_letter = EXCLUDED.cover_letter,
            filename = EXCLUDED.filename,
            dropbox_path = EXCLUDED.dropbox_path,
            web_url = EXCLUDED.web_url,
            docx = EXCLUDED.docx,
            updated_at = now()
        RETURNING id, filename, web_url, dropbox_path, period_label, updated_at
        """,
        (
            "fr_" + uuid.uuid4().hex[:16],
            str(books.get("fund_id") or ""),
            books.get("short_name") or "",
            books.get("name") or "",
            books.get("period") or "",
            int(books.get("year") or 0),
            books.get("period_label") or "",
            cover or "",
            filename,
            dropbox_path or "",
            web_url or "",
            docx,
        ),
    )
    row = cur.fetchone()
    out = dict(row) if row and not isinstance(row, dict) else dict(row or {})
    out["updated_at"] = _stamp(out.get("updated_at"))
    return out


def list_financial_reports(cur, fund_id: str) -> list:
    _ensure_financial_reports(cur)
    cur.execute(
        """
        SELECT id, fund_id, short_name, account_name, period, year, period_label,
               cover_letter, filename, web_url, updated_at
          FROM financial_reports
         WHERE fund_id = %s
         ORDER BY updated_at DESC
        """,
        (str(fund_id),),
    )
    rows = []
    for raw in cur.fetchall() or []:
        row = dict(raw) if not isinstance(raw, dict) else dict(raw)
        row["updated_at"] = _stamp(row.get("updated_at"))
        rows.append(row)
    return rows


def list_all_financial_reports(cur) -> list:
    """Every saved account report, newest first. Same rows the Accounts card lists."""
    _ensure_financial_reports(cur)
    cur.execute(
        """
        SELECT id, fund_id, short_name, account_name, period, year, period_label,
               cover_letter, filename, web_url, updated_at
          FROM financial_reports
         ORDER BY updated_at DESC
        """
    )
    rows = []
    for raw in cur.fetchall() or []:
        row = dict(raw) if not isinstance(raw, dict) else dict(raw)
        row["updated_at"] = _stamp(row.get("updated_at"))
        rows.append(row)
    return rows


def delete_financial_report(cur, report_id: str) -> dict | None:
    _ensure_financial_reports(cur)
    cur.execute(
        """
        DELETE FROM financial_reports
         WHERE id = %s
        RETURNING id, filename, dropbox_path
        """,
        (report_id,),
    )
    row = cur.fetchone()
    if not row:
        return None
    return dict(row) if not isinstance(row, dict) else dict(row)


def load_financial_report_docx(cur, report_id: str) -> dict | None:
    _ensure_financial_reports(cur)
    cur.execute(
        "SELECT filename, docx FROM financial_reports WHERE id = %s",
        (report_id,),
    )
    row = cur.fetchone()
    if not row:
        return None
    return dict(row) if not isinstance(row, dict) else dict(row)
