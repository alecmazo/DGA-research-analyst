"""Stress from the public ICE Clear Credit settlement file.

The file is one end-of-day cleared price. On the standard USD senior
100-coupon contract, par is 100. A price under 100 is a mark wider than
that coupon. A price that is also under 100 on the 500 coupon is the
stressed situation. This module does not convert the price into a spread.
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
PAR = Decimal("100")

NOTE = (
    "ICE Clear Credit publishes one end-of-day settlement price. "
    "On the standard USD senior contract the coupon is 100 and par is 100. "
    "A price under 100 means the clearing mark is wider than that coupon. "
    "A name under 100 on the 500 coupon is the stressed situation, including a name that has no 100-coupon contract, and those rows lead the list. "
    "The median name in this file sits above par. "
    "This is not a live CDS spread."
)

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_COUPON = re.compile(r"^\d+(?:\.\d+)?$")
_RED = re.compile(r"^[A-Z0-9](?:[A-Z0-9+-]{0,40}[A-Z0-9])?$")
_DOC_RANK = {"XR14": 0, "XR": 1, "MR14": 2, "MR": 3, "MM14": 4, "MM": 5, "CR14": 6, "CR": 7}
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

_CACHE: dict[str, object] = {"at": 0.0, "rows": []}


def reset_cache() -> None:
    _CACHE["at"] = 0.0
    _CACHE["rows"] = []


def parse_contract(raw: dict) -> dict | None:
    if not isinstance(raw, dict):
        return None
    instrument = str(raw.get("instrumentName") or "").strip()
    parts = instrument.split(".")
    if len(parts) < 6:
        return None
    tier, currency, doc, coupon, maturity = parts[-5:]
    red = ".".join(parts[:-5]).upper()
    if not _DATE.match(maturity) or not _COUPON.match(coupon):
        return None
    if len(currency) != 3 or not currency.isalpha() or not tier or not _RED.match(red):
        return None
    clearing = str(raw.get("clearingDate") or "")[:10]
    if not _DATE.match(clearing):
        return None
    try:
        price = Decimal(str(raw.get("eodPrice")))
    except (InvalidOperation, TypeError):
        return None
    if price <= 0 or price > Decimal("250"):
        return None
    return {
        "instrument": instrument,
        "red": red,
        "name": str(raw.get("name") or "").strip(),
        "tier": tier,
        "currency": currency.upper(),
        "doc": doc,
        "doc_label": _DOCS.get(doc, doc),
        "coupon": format(Decimal(coupon), "f"),
        "maturity": maturity,
        "price": price,
        "clearing_date": clearing,
    }


def _on_the_run(rows: list[dict], coupon: str) -> list[dict]:
    wanted = format(Decimal(coupon), "f")
    grouped: dict[str, list[dict]] = {}
    for row in rows:
        if row["currency"] != "USD" or row["tier"] != "SNRFOR" or row["coupon"] != wanted:
            continue
        grouped.setdefault(row["red"], []).append(row)
    chosen = []
    for items in grouped.values():
        items.sort(key=lambda row: (row["maturity"], -_DOC_RANK.get(row["doc"], 99)))
        chosen.append(items[-1])
    return chosen


def _median(prices: list[Decimal]) -> Decimal | None:
    if not prices:
        return None
    ordered = sorted(prices)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2


def _row(base: dict, price_100: Decimal | None, price_500: Decimal | None) -> tuple[tuple, dict]:
    through_500 = price_500 is not None and price_500 < PAR
    below = price_100 is not None and price_100 < PAR
    if through_500:
        band = "through_500"
        rank = (0, price_500)
    elif below:
        band = "through_100"
        rank = (1, price_100)
    else:
        band = "inside"
        rank = (2, price_100 if price_100 is not None else PAR)
    return rank, {
        "red": base["red"],
        "name": base["name"],
        "doc": base["doc"],
        "doc_label": base["doc_label"],
        "maturity": base["maturity"],
        "clearing_date": base["clearing_date"],
        "price": None if price_100 is None else format(price_100, "f"),
        "points_below_par": None if price_100 is None else format(PAR - price_100, "f"),
        "price_500": None if price_500 is None else format(price_500, "f"),
        "band": band,
    }


def stress_board(rows: list[dict]) -> dict:
    """One row per name. Marks through the 500 coupon lead, including names with no 100 coupon."""
    standard = _on_the_run(rows, "100")
    high = {row["red"]: row for row in _on_the_run(rows, "500")}
    seen = set()
    built = []
    for row in standard:
        seen.add(row["red"])
        other = high.get(row["red"])
        built.append(_row(row, row["price"], other["price"] if other else None))
    for red, other in high.items():
        if red in seen or other["price"] >= PAR:
            continue
        built.append(_row(other, None, other["price"]))
    built.sort(key=lambda item: (item[0][0], item[0][1], item[1]["name"].lower()))
    board = [item[1] for item in built]
    prices = [row["price"] for row in standard]
    median = _median(prices)
    as_of = board[0]["clearing_date"] if board else ""
    return {
        "as_of": as_of,
        "source": "ICE Clear Credit settlement",
        "source_url": ICE_PAGE,
        "note": NOTE,
        "standard_count": len(standard),
        "below_par": sum(1 for row in board if row["band"] != "inside"),
        "through_500": sum(1 for row in board if row["band"] == "through_500"),
        "median_price": None if median is None else format(median, "f"),
        "rows": board,
    }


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


def load_board(fetcher=None, now: float | None = None) -> tuple[dict, str]:
    """Cached settlement board. A failed refresh keeps the last good board."""
    clock = time.time() if now is None else now
    cached = _CACHE["rows"]
    if isinstance(cached, dict) and cached.get("rows") and clock - float(_CACHE["at"]) < CACHE_SECONDS:
        return cached, ""
    fetch = fetcher or fetch_ice
    try:
        raw = fetch()
    except Exception as exc:
        if isinstance(cached, dict) and cached.get("rows"):
            return cached, "ICE did not refresh. Showing the last saved file."
        raise ValueError("ICE Clear Credit did not return a settlement file.") from exc
    parsed = [row for item in raw if (row := parse_contract(item))]
    board = stress_board(parsed)
    if not board["rows"]:
        if isinstance(cached, dict) and cached.get("rows"):
            return cached, "ICE returned no standard contracts. Showing the last saved file."
        raise ValueError("ICE Clear Credit did not return a settlement file.")
    _CACHE["rows"] = board
    _CACHE["at"] = clock
    return board, ""
