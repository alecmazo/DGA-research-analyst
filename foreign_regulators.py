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


ESEF_API = "https://filings.xbrl.org"
_ESEF_CONCEPTS = {
    "ifrs-full:Revenue": "Revenue",
    "ifrs-full:RevenueFromContractsWithCustomers": "Revenue",
    "ifrs-full:ProfitLossAttributableToOwnersOfParent": "NetIncome",
}


def _inclusive_end(period: str) -> str | None:
    """xbrl-json durations end at the next midnight. Instants are one date."""
    if not period or "/" in period and period.count("/") != 1:
        return None
    end = period.split("/", 1)[-1]
    day = end[:10]
    if len(day) != 10:
        return None
    if "/" in period and end.endswith("T00:00:00"):
        from datetime import date, timedelta
        try:
            got = date.fromisoformat(day) - timedelta(days=1)
        except ValueError:
            return None
        return got.isoformat()
    return day


def esef_annual_facts(payload: dict | None) -> list[dict]:
    """Annual facts with no segment dimensions."""
    facts = (payload or {}).get("facts") or {}
    found: dict[tuple[str, str], dict] = {}
    for fact in facts.values():
        dims = fact.get("dimensions") or {}
        extra = [k for k in dims if k not in ("concept", "entity", "period", "unit")]
        if extra:
            continue
        metric = _ESEF_CONCEPTS.get(dims.get("concept") or "")
        end = _inclusive_end(str(dims.get("period") or ""))
        unit = str(dims.get("unit") or "")
        ccy = unit.split(":")[-1] if unit else ""
        if not metric or not end or len(ccy) != 3:
            continue
        # Keep the plainest annual duration. Skip a fact shorter than 300 days.
        start = str(dims.get("period") or "").split("/", 1)[0][:10]
        try:
            from datetime import date
            span = (date.fromisoformat(end) - date.fromisoformat(start)).days
        except ValueError:
            span = 0
        if span < 300:
            continue
        found[(metric, end)] = {"metric": metric, "end": end, "value": float(fact["value"]), "currency": ccy}
    return list(found.values())


def check_esef(rows: list[dict], payload: dict | None) -> tuple[list[dict], list[str]]:
    """Keep Yahoo when it already matches the ESEF annual. Fill only a blank."""
    notes: list[str] = []
    facts = esef_annual_facts(payload)
    if not facts:
        return rows, ["esef filing had no annual revenue or net income"]
    by_end: dict[str, dict] = {}
    for fact in facts:
        by_end.setdefault(fact["end"], {})[fact["metric"]] = fact
    for end, metrics in by_end.items():
        annuals = [r for r in rows if r.get("period_type") == "annual" and r.get("end") == end]
        if not annuals:
            notes.append(f"esef {end} not applied: no Yahoo annual to check")
            continue
        row = annuals[0]
        for metric, fact in metrics.items():
            current = _native(row, metric)
            if current is None:
                row[metric] = fact["value"]
                native = row.setdefault("metrics_json", {}).setdefault("native", {})
                native[metric] = fact["value"]
                row["metrics_json"]["esef_filled"] = True
                notes.append(f"esef filled {metric} at {end}")
            elif not _close(float(current), fact["value"]):
                notes.append(
                    f"esef {metric} {end} {fact['value']:.4g} does not match Yahoo {float(current):.4g}; Yahoo kept"
                )
            else:
                notes.append(f"esef confirmed {metric} {end}")
    return rows, notes


def lookup_esef_payload(name: str, get=None) -> tuple[dict | None, str]:
    """Exact entity name, then the newest filing that has a json_url."""
    import requests
    getter = get or requests.get
    try:
        found = getter(
            f"{ESEF_API}/api/entities",
            params={"filter[name]": name, "page[size]": 1},
            timeout=30,
            headers={"User-Agent": "dga-research-analyst research", "Accept": "application/json"},
        )
        entities = found.json().get("data") or []
        if not entities:
            return None, f"esef entity not found: {name}"
        lei = entities[0]["attributes"]["identifier"]
        filings = getter(
            f"{ESEF_API}/api/filings",
            params={"filter[entity.identifier]": lei, "sort": "-period_end", "page[size]": 5},
            timeout=30,
            headers={"User-Agent": "dga-research-analyst research", "Accept": "application/json"},
        )
        json_url = ""
        for row in filings.json().get("data") or []:
            json_url = (row.get("attributes") or {}).get("json_url") or ""
            if json_url:
                break
        if not json_url:
            return None, f"esef filing for {name} has no json_url"
        if json_url.startswith("/"):
            json_url = ESEF_API + json_url
        payload = getter(json_url, timeout=60, headers={"User-Agent": "dga-research-analyst research"})
        return payload.json(), ""
    except Exception as exc:
        return None, f"esef fetch: {exc!s:.160}"


def apply_esef(rows: list[dict], profile: dict | None, *,
               payload: dict | None = None, fetch=None) -> tuple[list[dict], list[str]]:
    if not adapters_enabled() and payload is None:
        return rows, []
    if payload is None:
        name = str((profile or {}).get("name") or "").strip()
        if not name:
            return rows, ["esef skipped: issuer has no name"]
        payload, err = (fetch or lookup_esef_payload)(name)
        if err:
            return rows, [err]
    return check_esef(rows, payload)


def apply_keyed_regulator(rows: list[dict], env_name: str, label: str) -> tuple[list[dict], list[str]]:
    """EDINET and OpenDART need a key Alec registers. Nothing is hard-coded.

    A present key does not rewrite Yahoo. The financial override stays off
    until a filing fixture has been checked against that feed.
    """
    if not adapters_enabled():
        return rows, []
    if not os.environ.get(env_name, "").strip():
        return rows, [f"{label} skipped: {env_name} is not set"]
    return rows, [f"{label} key is set; Yahoo rows were not changed"]


def apply_edinet(rows: list[dict], profile: dict | None = None) -> tuple[list[dict], list[str]]:
    return apply_keyed_regulator(rows, "EDINET_API_KEY", "edinet")


def apply_opendart(rows: list[dict], profile: dict | None = None) -> tuple[list[dict], list[str]]:
    return apply_keyed_regulator(rows, "OPENDART_API_KEY", "opendart")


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
