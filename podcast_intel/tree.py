"""Folder labels for the transcript library. No network and no database."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

_SOURCE_LABELS = {
    "motley_fool": "Motley Fool",
    "fool": "Motley Fool",
    "fmp": "FMP",
    "alpha_vantage": "Alpha Vantage",
    "av": "Alpha Vantage",
    "huggingface": "Hugging Face",
    "grok": "Grok",
    "youtube": "YouTube",
    "unknown": "",
}


def enabled() -> bool:
    import os
    return os.environ.get("PODCAST_INTEL_ENABLED", "true").strip().lower() != "false"


def _day(row: dict) -> str:
    for key in ("published_at", "created_at", "call_date"):
        raw = str(row.get(key) or "").strip()
        if len(raw) >= 10 and raw[4] == "-" and raw[7] == "-":
            return raw[:10]
    return ""


def source_label(source: str | None) -> str:
    raw = (source or "").strip()
    if not raw:
        return ""
    return _SOURCE_LABELS.get(raw.lower(), raw.replace("_", " "))


def interview_folder(row: dict) -> str:
    channel = str(row.get("channel") or "").strip()
    if channel:
        return channel
    person = str(row.get("person") or "").strip()
    if person:
        return person
    source = source_label(row.get("source"))
    return source or "Unlabeled"


def interview_label(row: dict, folder: str) -> str:
    title = str(row.get("title") or "").strip() or "Untitled"
    day = _day(row)
    person = str(row.get("person") or "").strip()
    head = f"{day} · {title}" if day else title
    if person and person.lower() != folder.lower():
        return f"{head} · {person}"
    return head


def call_label(row: dict) -> str:
    quarter = str(row.get("quarter") or "").strip() or "Undated"
    bits = [quarter]
    day = _day(row)
    if day:
        bits.append(day)
    source = source_label(row.get("source"))
    if source:
        bits.append(source)
    return " · ".join(bits)


def group_interviews(rows: list[dict]) -> list[dict]:
    buckets: dict[str, list[dict]] = {}
    for row in rows or []:
        folder = interview_folder(row)
        buckets.setdefault(folder, []).append({
            "id": row.get("id"),
            "label": interview_label(row, folder),
            "person": str(row.get("person") or "").strip(),
            "channel": str(row.get("channel") or "").strip(),
            "words": row.get("word_count"),
            "url": row.get("video_url") or "",
            "day": _day(row),
        })
    folders = []
    for name in sorted(buckets, key=str.casefold):
        items = sorted(buckets[name], key=lambda item: item.get("day") or "", reverse=True)
        folders.append({"label": name, "count": len(items), "items": items})
    return folders


def group_calls(rows: list[dict]) -> list[dict]:
    buckets: dict[str, list[dict]] = {}
    for row in rows or []:
        ticker = str(row.get("ticker") or "").strip().upper() or "—"
        item = {
            "ticker": ticker,
            "quarter": str(row.get("quarter") or "").strip() or "Undated",
            "label": call_label(row),
            "call_date": _day(row),
            "source": source_label(row.get("source")),
            "chunks": int(row.get("chunks") or 0),
        }
        buckets.setdefault(ticker, []).append(item)
    folders = []
    for ticker in sorted(buckets, key=str.casefold):
        items = sorted(
            buckets[ticker],
            key=lambda item: (item.get("call_date") or "", item.get("quarter") or ""),
            reverse=True,
        )
        folders.append({"label": ticker, "count": len(items), "items": items})
    return folders


def split_calls(folders: list[dict], watchlist: list[str]) -> tuple[list[dict], list[dict]]:
    """Watchlist companies first, in watchlist order. Everyone else stays as given.

    `group_calls` already sorts the full list A–Z, so the remainder stays
    alphabetical. A watchlist name with no indexed call is left out.
    """
    order: list[str] = []
    seen: set[str] = set()
    for raw in watchlist or []:
        ticker = str(raw or "").strip().upper()
        if not ticker or ticker in seen:
            continue
        seen.add(ticker)
        order.append(ticker)
    by_label: dict[str, dict] = {}
    for folder in folders or []:
        label = str(folder.get("label") or "").strip().upper()
        if label and label not in by_label:
            by_label[label] = folder
    watch = [by_label[ticker] for ticker in order if ticker in by_label]
    rest = [
        folder for folder in (folders or [])
        if str(folder.get("label") or "").strip().upper() not in seen
    ]
    return watch, rest


# A call older than this has usually been followed by a newer one.
CALL_CURRENT_DAYS = 150
CALL_MIN_YEAR = 2023
_QUARTER_TAG = re.compile(r"(20\d{2})Q([1-4])")


def recent_quarters(now, n: int, *, include_current: bool = False,
                    min_year: int | None = None) -> list[tuple[int, int]]:
    """Newest calendar quarters first. Stops before `min_year` when set."""
    y, q = int(now.year), (int(now.month) - 1) // 3 + 1
    if not include_current:
        q -= 1
        if q == 0:
            q, y = 4, y - 1
    out: list[tuple[int, int]] = []
    floor = int(min_year) if min_year else None
    for _ in range(max(1, int(n or 1))):
        if floor is not None and y < floor:
            break
        out.append((y, q))
        q -= 1
        if q == 0:
            q, y = 4, y - 1
    return out


def _as_date(value) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    raw = str(value or "")[:10]
    if len(raw) == 10 and raw[4] == "-" and raw[7] == "-":
        try:
            return date.fromisoformat(raw)
        except ValueError:
            return None
    return None


def _quarter_proxy(quarter: str) -> date | None:
    tag = re.sub(r"\s+", "", str(quarter or "")).upper()
    match = _QUARTER_TAG.search(tag)
    if not match:
        flipped = re.search(r"Q([1-4])(20\d{2})", tag)
        if not flipped:
            return None
        year, quart = int(flipped.group(2)), int(flipped.group(1))
    else:
        year, quart = int(match.group(1)), int(match.group(2))
    month = quart * 3
    return date(year, month, 28)


def _call_day(item: dict) -> date | None:
    found = _as_date(item.get("call_date"))
    if found:
        return found
    return _quarter_proxy(str(item.get("quarter") or ""))


def call_is_current(items: list[dict] | None, *, today: date | None = None,
                    window_days: int = CALL_CURRENT_DAYS) -> bool:
    """True when the newest indexed call is from 2023 on and still the latest."""
    today = today or date.today()
    latest: date | None = None
    for item in items or []:
        day = _call_day(item)
        if day is None or day.year < CALL_MIN_YEAR:
            continue
        if latest is None or day > latest:
            latest = day
    if latest is None:
        return False
    age = (today - latest).days
    return 0 <= age <= int(window_days)


def followed_calls(folders: list[dict], tickers: list[str], *,
                   today: date | None = None) -> tuple[list[dict], list[dict]]:
    """Desk watchlist and saved reports, in that order, including names with no calls.

    `current` is the checkmark: the latest indexed call is the one on file.
    """
    watch, rest = split_calls(folders, tickers)
    by_label = {
        str(folder.get("label") or "").strip().upper(): folder
        for folder in watch
    }
    ordered: list[dict] = []
    seen: set[str] = set()
    for raw in tickers or []:
        ticker = str(raw or "").strip().upper()
        if not ticker or ticker in seen:
            continue
        seen.add(ticker)
        source = by_label.get(ticker) or {"label": ticker, "count": 0, "items": []}
        folder = dict(source)
        items = list(folder.get("items") or [])
        folder["items"] = items
        folder["count"] = len(items)
        folder["current"] = call_is_current(items, today=today)
        ordered.append(folder)
    return ordered, rest


def refresh_due(record, now: datetime, *, interval_days: int = 90,
                claim_hours: int = 6, retry_days: int = 7) -> bool:
    """Whether the quarterly earnings-call check should run.

    A finished run waits `interval_days`. A run still marked in progress can
    be claimed again after `claim_hours`. A failed run retries after `retry_days`.
    """
    rec = record if isinstance(record, dict) else {}
    raw = str(rec.get("ts") or "").strip()
    if not raw:
        return True
    try:
        last = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return True
    if last.tzinfo is not None:
        last = last.astimezone(timezone.utc).replace(tzinfo=None)
    moment = now
    if moment.tzinfo is not None:
        moment = moment.astimezone(timezone.utc).replace(tzinfo=None)
    age = moment - last
    if age.total_seconds() < 0:
        return False
    ok = rec.get("ok")
    if ok is None:
        return age >= timedelta(hours=claim_hours)
    if ok is False:
        return age >= timedelta(days=retry_days)
    return age >= timedelta(days=interval_days)
