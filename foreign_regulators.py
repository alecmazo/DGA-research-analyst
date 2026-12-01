"""Optional checks against local filing feeds.

FOREIGN_REGULATOR_ADAPTERS must be set. These functions never replace a
Yahoo row with a number that fails the check.
"""
from __future__ import annotations

import os
from typing import Any

TWSE_INCOME_URL = "https://openapi.twse.com.tw/v1/opendata/t187ap06_L_ci"
TWSE_BALANCE_URL = "https://openapi.twse.com.tw/v1/opendata/t187ap07_L_ci"
# Confirmed against Yahoo 2330.TW: the published figures are NT$ thousands,
# and the income figures are year-to-date. Q1–Q3 2026 revenue and net income
# attributable to the parent, and total assets at 2026-09-30, matched exactly.
_TWSE_THOUSANDS = 1000
_TOL = 0.005
_QUARTER_ENDS = {1: "03-31", 2: "06-30", 3: "09-30", 4: "12-31"}


def adapters_enabled() -> bool:
    return os.environ.get("FOREIGN_REGULATOR_ADAPTERS", "").strip().lower() in ("1", "true", "yes")


def twse_code(profile: dict | None) -> str:
    profile = profile or {}
    for raw in (profile.get("home_ticker") or "", profile.get("ticker") or ""):
        head = str(raw).split(".", 1)[0]
        digits = "".join(ch for ch in head if ch.isdigit())
        if len(digits) == 4:
            return digits
    return ""


def _money(text: Any) -> float | None:
    if text in (None, ""):
        return None
    try:
        return float(str(text).replace(",", "")) * _TWSE_THOUSANDS
    except (TypeError, ValueError):
        return None


def _period_end(roc_year: Any, quarter: Any) -> str | None:
    try:
        year = int(str(roc_year)) + 1911
        q = int(str(quarter))
    except (TypeError, ValueError):
        return None
    tail = _QUARTER_ENDS.get(q)
    if tail is None or year < 1990:
        return None
    return f"{year}-{tail}"


def _native(row: dict, metric: str):
    native = ((row.get("metrics_json") or {}).get("native") or {})
    if metric in native:
        return native.get(metric)
    return row.get(metric)


def _close(a: float, b: float) -> bool:
    if a == 0 and b == 0:
        return True
    base = abs(b) if b else abs(a)
    return abs(a - b) / base <= _TOL


def check_twse(rows: list[dict], income: dict | None, balance: dict | None) -> tuple[list[dict], list[str]]:
    """Confirm Yahoo quarters against the TWSE year-to-date income.

    A match leaves the quarters in place and fills a missing total-assets
    figure from the balance sheet. A miss leaves every Yahoo number alone.
    """
    notes: list[str] = []
    if not income:
        return rows, notes
    end = _period_end(income.get("年度"), income.get("季別"))
    ytd_rev = _money(income.get("營業收入"))
    ytd_ni = _money(income.get("淨利（淨損）歸屬於母公司業主"))
    if not end or ytd_rev is None:
        return rows, ["twse income row has no period or revenue"]
    year = int(end[:4])
    q = int(income.get("季別"))
    ends = {f"{year}-{_QUARTER_ENDS[i]}" for i in range(1, q + 1)}
    quarters = [r for r in rows if r.get("period_type") == "quarter" and r.get("end") in ends]
    if len(quarters) < q:
        notes.append(f"twse {end} not applied: Yahoo is missing a quarter in the year-to-date")
        return rows, notes
    rev_sum = sum(_native(r, "Revenue") or 0 for r in quarters)
    if not _close(rev_sum, ytd_rev):
        notes.append(
            f"twse revenue {end} {ytd_rev:.4g} does not match Yahoo quarters {rev_sum:.4g}; Yahoo kept"
        )
        return rows, notes
    if ytd_ni is not None:
        ni_sum = sum(_native(r, "NetIncome") or 0 for r in quarters)
        if not _close(ni_sum, ytd_ni):
            notes.append(
                f"twse net income {end} {ytd_ni:.4g} does not match Yahoo quarters {ni_sum:.4g}; Yahoo kept"
            )
            return rows, notes
    notes.append(f"twse confirmed {income.get('公司代號')} through {end}")
    assets = _money((balance or {}).get("資產總計")) if balance else None
    if assets is None:
        return rows, notes
    for row in rows:
        if row.get("end") != end or row.get("period_type") != "quarter":
            continue
        current = _native(row, "TotalAssets")
        if current is None:
            row["TotalAssets"] = assets
            native = (row.setdefault("metrics_json", {}).setdefault("native", {}))
            native["TotalAssets"] = assets
            row["metrics_json"]["twse_assets"] = True
            notes.append(f"twse filled total assets at {end}")
        elif not _close(float(current), assets):
            notes.append(f"twse assets {end} disagree with Yahoo; Yahoo kept")
    return rows, notes


def fetch_twse(code: str, get=None) -> tuple[dict | None, dict | None, str]:
    """Download the latest income and balance rows for one company code."""
    import requests
    getter = get or requests.get

    def one(url: str) -> dict | None:
        res = getter(url, timeout=30, headers={"User-Agent": "dga-research-analyst research"})
        payload = res.json() if hasattr(res, "json") else res
        for row in payload or []:
            if str(row.get("公司代號")) == str(code):
                return row
        return None

    try:
        return one(TWSE_INCOME_URL), one(TWSE_BALANCE_URL), ""
    except Exception as exc:
        return None, None, f"twse fetch: {exc!s:.160}"


def apply_twse(rows: list[dict], profile: dict | None, *,
               income: dict | None = None, balance: dict | None = None,
               fetch=None) -> tuple[list[dict], list[str]]:
    if not adapters_enabled() and income is None and balance is None:
        return rows, []
    code = twse_code(profile)
    if not code:
        return rows, []
    if income is None and balance is None:
        income, balance, err = (fetch or fetch_twse)(code)
        if err:
            return rows, [err]
    if income and str(income.get("公司代號")) not in ("", str(code)):
        return rows, []
    return check_twse(rows, income, balance)
