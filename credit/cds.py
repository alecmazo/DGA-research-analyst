"""Single-name CDS settlements.

The public ICE Clear Credit file is one official end-of-day cleared price.
It is not a live Bloomberg CMAN spread, and it is not a twenty-year history.
A live print is stored only when a licensed feed posts one.
"""

from __future__ import annotations

import json
import re
import time
import urllib.request
from decimal import Decimal, InvalidOperation

ICE_URL = "https://www.ice.com/api/cds-settlement-prices/icc-single-names"
ICE_PAGE = "https://www.ice.com/cds-settlement-prices/icc/single-name-instruments"
CACHE_SECONDS = 3 * 60 * 60

LIVE_SOURCES = ("bloomberg_cman", "ice_data", "sp_global")

FEED_NOTE = (
    "This column is the ICE Clear Credit end-of-day settlement price, in points. "
    "It is the cleared mark used for margin. It is not a live quote and it is not the "
    "Bloomberg CMAN spread. A real-time single-name spread is a licensed print: "
    "Bloomberg CMAN on the terminal, or a streaming contract from ICE Data or S&P Global CDS. "
    "None of those is connected, so the live cell stays empty. "
    "The public file is the current settlement day. The chart keeps each day this desk has saved."
)

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_COUPON = re.compile(r"^\d+(?:\.\d+)?$")
_RED = re.compile(r"^[A-Z0-9](?:[A-Z0-9+-]{0,40}[A-Z0-9])?$")

_TIERS = {
    "SNRFOR": "Senior",
    "SNRLAC": "Senior loss-absorbing",
    "SUBLT2": "Subordinated",
    "SECDOM": "Senior domestic",
    "PREFT1": "Preferred",
}

_DOCS = {
    "XR14": "No restructuring, 2014",
    "XR": "No restructuring",
    "MR14": "Modified restructuring, 2014",
    "MR": "Modified restructuring",
    "MM14": "Modified-modified, 2014",
    "MM": "Modified-modified",
    "CR14": "Full restructuring, 2014",
    "CR": "Full restructuring",
}

_DOC_RANK = {code: index for index, code in enumerate(_DOCS)}

_PRINTS: dict[tuple[str, str, str], dict] = {}
_LIVE: dict[str, dict] = {}
_CACHE: dict[str, object] = {"at": 0.0, "rows": []}

PRINTS_SQL = """
CREATE TABLE IF NOT EXISTS credit_cds_prints (
    instrument_name TEXT NOT NULL,
    clearing_date DATE NOT NULL,
    red TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    price NUMERIC NOT NULL,
    currency TEXT NOT NULL DEFAULT '',
    coupon TEXT NOT NULL DEFAULT '',
    tier TEXT NOT NULL DEFAULT '',
    doc_clause TEXT NOT NULL DEFAULT '',
    maturity DATE,
    source TEXT NOT NULL DEFAULT 'ice_settlement',
    PRIMARY KEY (instrument_name, clearing_date, source)
)
"""

LIVE_SQL = """
CREATE TABLE IF NOT EXISTS credit_cds_live (
    red TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    spread_bp NUMERIC,
    price NUMERIC,
    as_of TIMESTAMPTZ NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    entered_by TEXT NOT NULL DEFAULT ''
)
"""


def reset_books() -> None:
    _PRINTS.clear()
    _LIVE.clear()
    _CACHE["at"] = 0.0
    _CACHE["rows"] = []


def parse_contract(raw: dict) -> dict | None:
    """One ICE row. A row that is not a cleared contract is dropped."""
    if not isinstance(raw, dict):
        return None
    instrument = str(raw.get("instrumentName") or raw.get("instrument_name") or "").strip()
    parts = instrument.split(".")
    if len(parts) < 6:
        return None
    tier, currency, doc, coupon, maturity = parts[-5:]
    red = ".".join(parts[:-5]).upper()
    if not _DATE.match(maturity) or not _COUPON.match(coupon):
        return None
    if len(currency) != 3 or not currency.isalpha() or not tier or not _RED.match(red):
        return None
    clearing = str(raw.get("clearingDate") or raw.get("clearing_date") or "")[:10]
    if clearing and not _DATE.match(clearing):
        return None
    try:
        price = Decimal(str(raw.get("eodPrice", raw.get("price"))))
    except (InvalidOperation, TypeError):
        return None
    if price <= 0 or price > Decimal("250"):
        return None
    return {
        "instrument": instrument,
        "red": red,
        "name": str(raw.get("name") or "").strip(),
        "tier": tier,
        "tier_label": _TIERS.get(tier, tier),
        "currency": currency.upper(),
        "doc": doc,
        "doc_label": _DOCS.get(doc, doc),
        "coupon": str(Decimal(coupon)),
        "maturity": maturity,
        "price": format(price, "f"),
        "clearing_date": clearing,
        "source": "ice_settlement",
        "source_name": "ICE Clear Credit settlement",
    }


def on_the_run(rows: list[dict], currency: str = "USD", coupon: str = "100", tier: str = "SNRFOR") -> list[dict]:
    """One contract per name: latest maturity, then the North American doc clause."""
    wanted = str(Decimal(coupon))
    grouped: dict[str, list[dict]] = {}
    for row in rows:
        if row["currency"] != currency or row["tier"] != tier or row["coupon"] != wanted:
            continue
        grouped.setdefault(row["red"], []).append(row)
    chosen = []
    for items in grouped.values():
        items.sort(key=lambda row: (row["maturity"], -_DOC_RANK.get(row["doc"], 99)))
        chosen.append(items[-1])
    chosen.sort(key=lambda row: (row["name"].lower(), row["red"]))
    return chosen


def remember(rows: list[dict]) -> None:
    for row in rows:
        if not row.get("clearing_date"):
            continue
        _PRINTS[(row["instrument"], row["clearing_date"], "ice_settlement")] = dict(row)


def history(instrument: str) -> list[dict]:
    points = [
        dict(row)
        for (name, _date, source), row in _PRINTS.items()
        if name == instrument and source == "ice_settlement"
    ]
    points.sort(key=lambda row: row["clearing_date"])
    return points


def series_stats(points: list[dict]) -> dict:
    """High, low, and the day change across saved settlements. One day has no change."""
    if not points:
        return {"last": None, "change": None, "high": None, "low": None, "high_on": None, "low_on": None, "days": 0}
    parsed = [(row["clearing_date"], Decimal(row["price"])) for row in points]
    last_on, last = parsed[-1]
    previous = parsed[-2][1] if len(parsed) > 1 else None
    high_on, high = max(parsed, key=lambda item: (item[1], item[0]))
    low_on, low = min(parsed, key=lambda item: (item[1], item[0]))
    return {
        "last": format(last, "f"),
        "last_on": last_on,
        "change": None if previous is None else format(last - previous, "f"),
        "high": format(high, "f"),
        "high_on": high_on,
        "low": format(low, "f"),
        "low_on": low_on,
        "days": len(parsed),
    }


def accept_live(body: dict, entered_by: str = "") -> dict:
    """A snap from a licensed feed. Settlement prices cannot be posted as live."""
    if not isinstance(body, dict):
        raise ValueError("A live snap is a JSON object.")
    red = re.sub(r"[^A-Za-z0-9+-]", "", str(body.get("red") or "")).upper()
    if not _RED.match(red):
        raise ValueError("Name the RED code.")
    source = str(body.get("source") or "").strip().lower()
    if source not in LIVE_SOURCES:
        raise ValueError("Live source must be bloomberg_cman, ice_data, or sp_global.")
    spread = _optional_decimal(body.get("spread_bp"), "spread", Decimal("0"), Decimal("100000"))
    price = _optional_decimal(body.get("price"), "price", Decimal("0"), Decimal("250"))
    if spread is None and price is None:
        raise ValueError("A live snap needs a spread in basis points or a price.")
    as_of = str(body.get("as_of") or "").strip()
    if as_of and not re.match(r"^\d{4}-\d{2}-\d{2}", as_of):
        raise ValueError("as_of must be a date.")
    if not as_of:
        from datetime import datetime, timezone
        as_of = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    snap = {
        "red": red,
        "source": source,
        "spread_bp": None if spread is None else format(spread, "f"),
        "price": None if price is None else format(price, "f"),
        "as_of": as_of,
        "note": str(body.get("note") or "")[:240],
        "entered_by": entered_by[:120],
        "kind": "live",
    }
    _LIVE[red] = snap
    return dict(snap)


def live_map() -> dict[str, dict]:
    return {red: dict(snap) for red, snap in _LIVE.items()}


def live_for(red: str) -> dict | None:
    snap = _LIVE.get(red.upper())
    return dict(snap) if snap else None


def _optional_decimal(value, label: str, low: Decimal, high: Decimal) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError):
        raise ValueError(f"That {label} is not a number this desk will store.")
    if number <= low or number > high:
        raise ValueError(f"That {label} is not a number this desk will store.")
    return number


def fetch_ice() -> list:
    request = urllib.request.Request(
        ICE_URL,
        headers={"User-Agent": "DGA-research-desk", "Accept": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, list):
        raise ValueError("ICE did not return a settlement list.")
    return payload


def load_settlements(fetcher=None, now: float | None = None) -> tuple[list[dict], str, bool]:
    """Cached official file. The third value is true only when this call fetched."""
    clock = time.time() if now is None else now
    cached = _CACHE["rows"]
    if isinstance(cached, list) and cached and clock - float(_CACHE["at"]) < CACHE_SECONDS:
        return list(cached), "", False
    fetch = fetcher or fetch_ice
    try:
        raw = fetch()
    except Exception as exc:
        if isinstance(cached, list) and cached:
            return list(cached), "ICE did not refresh. Showing the last saved file.", False
        raise ValueError("ICE Clear Credit did not return a settlement file.") from exc
    rows = []
    for item in raw:
        parsed = parse_contract(item)
        if parsed:
            rows.append(parsed)
    if not rows:
        if isinstance(cached, list) and cached:
            return list(cached), "ICE returned no contracts. Showing the last saved file.", False
        raise ValueError("ICE Clear Credit did not return a settlement file.")
    _CACHE["rows"] = rows
    _CACHE["at"] = clock
    remember(rows)
    return list(rows), "", True


def board_rows(rows: list[dict], query: str = "", scope: str = "run") -> list[dict]:
    chosen = rows if scope == "all" else on_the_run(rows)
    needle = query.strip().lower()
    if not needle:
        return chosen
    return [row for row in chosen if needle in f"{row['name']} {row['red']}".lower()]


def name_packet(rows: list[dict], red: str) -> dict | None:
    code = red.strip().upper()
    contracts = [row for row in rows if row["red"] == code]
    if not contracts:
        return None
    run = on_the_run(contracts)
    focus = run[0] if run else sorted(contracts, key=lambda row: row["maturity"])[-1]
    points = history(focus["instrument"])
    return {
        "red": code,
        "name": focus["name"],
        "focus": focus,
        "contracts": contracts,
        "history": points,
        "stats": series_stats(points),
        "live": live_for(code),
    }


def persist_prints(connect, rows: list[dict]) -> None:
    if connect is None or not rows:
        return
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute(PRINTS_SQL)
            for row in rows:
                cur.execute(
                    """
                    INSERT INTO credit_cds_prints (
                        instrument_name, clearing_date, red, name, price,
                        currency, coupon, tier, doc_clause, maturity, source
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'ice_settlement')
                    ON CONFLICT (instrument_name, clearing_date, source) DO UPDATE SET
                        price = EXCLUDED.price,
                        name = EXCLUDED.name
                    """,
                    (
                        row["instrument"], row["clearing_date"], row["red"], row["name"], row["price"],
                        row["currency"], row["coupon"], row["tier"], row["doc"], row["maturity"],
                    ),
                )
            conn.commit()
    except Exception:
        return


def persist_live(connect, snap: dict) -> None:
    if connect is None:
        return
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute(LIVE_SQL)
            cur.execute(
                """
                INSERT INTO credit_cds_live (red, source, spread_bp, price, as_of, note, entered_by)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (red) DO UPDATE SET
                    source = EXCLUDED.source,
                    spread_bp = EXCLUDED.spread_bp,
                    price = EXCLUDED.price,
                    as_of = EXCLUDED.as_of,
                    note = EXCLUDED.note,
                    entered_by = EXCLUDED.entered_by
                """,
                (
                    snap["red"], snap["source"], snap["spread_bp"], snap["price"],
                    snap["as_of"], snap["note"], snap["entered_by"],
                ),
            )
            conn.commit()
    except Exception:
        return


def read_history(connect, instrument: str) -> list[dict]:
    if connect is None:
        return []
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT clearing_date, price, instrument_name, red, name, currency, coupon, tier, doc_clause, maturity
                  FROM credit_cds_prints
                 WHERE instrument_name = %s AND source = 'ice_settlement'
                 ORDER BY clearing_date
                """,
                (instrument,),
            )
            found = cur.fetchall()
        points = []
        for clearing, price, name, red, label, currency, coupon, tier, doc, maturity in found:
            points.append({
                "instrument": name,
                "red": red,
                "name": label,
                "price": format(Decimal(str(price)), "f"),
                "clearing_date": clearing.isoformat() if hasattr(clearing, "isoformat") else str(clearing),
                "currency": currency,
                "coupon": str(coupon),
                "tier": tier,
                "tier_label": _TIERS.get(tier, tier),
                "doc": doc,
                "doc_label": _DOCS.get(doc, doc),
                "maturity": maturity.isoformat() if hasattr(maturity, "isoformat") else str(maturity or ""),
                "source": "ice_settlement",
                "source_name": "ICE Clear Credit settlement",
            })
        return points
    except Exception:
        return []


def read_live_map(connect) -> dict[str, dict]:
    if connect is None:
        return {}
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT red, source, spread_bp, price, as_of, note, entered_by FROM credit_cds_live"
            )
            found = cur.fetchall()
        snaps = {}
        for red, source, spread, price, as_of, note, who in found:
            snaps[red] = {
                "red": red,
                "source": source,
                "spread_bp": None if spread is None else format(Decimal(str(spread)), "f"),
                "price": None if price is None else format(Decimal(str(price)), "f"),
                "as_of": as_of.isoformat() if hasattr(as_of, "isoformat") else str(as_of),
                "note": note or "",
                "entered_by": who or "",
                "kind": "live",
            }
        return snaps
    except Exception:
        return {}


def merge_history(memory: list[dict], stored: list[dict]) -> list[dict]:
    by_date = {row["clearing_date"]: row for row in stored}
    for row in memory:
        by_date[row["clearing_date"]] = row
    return [by_date[key] for key in sorted(by_date)]
