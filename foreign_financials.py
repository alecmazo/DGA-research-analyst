"""Financials for foreign private issuers and non-SEC listings.

Annual figures come from the 20-F or 40-F iXBRL statement. Quarters come from
Yahoo. Rows use the same keys as sec_edgar_xbrl.extract_financials_history.
Amounts are presented in the currency of the ticker that was typed.
"""
from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any

import excel_financials as xf

FLOW_METRICS = (
    "Revenue", "CostOfRevenue", "GrossProfit", "OperatingIncome", "NetIncome",
    "RnD", "DepreciationAmortization", "OperatingCashFlow", "CapEx",
    "FreeCashFlow", "Dividends", "BuybacksCash",
)
INSTANT_METRICS = (
    "Cash", "ShortTermInvestments", "TotalAssets", "TotalLiabilities",
    "StockholdersEquity", "LongTermDebt", "ShortTermDebt", "TotalDebt",
)
SHARE_METRICS = ("DilutedShares", "SharesOutstanding")
PER_SHARE_METRICS = ("DilutedEPS",)

# standard_concept first, then explicit IFRS tags, then US-GAAP tags.
METRIC_TAGS: dict[str, dict[str, tuple[str, ...]]] = {
    "Revenue": {
        "standard": ("Revenue",),
        "ifrs": ("ifrs-full_Revenue",),
        "gaap": ("us-gaap_Revenues", "us-gaap_RevenueFromContractWithCustomerExcludingAssessedTax", "us-gaap_SalesRevenueNet"),
    },
    "NetIncome": {
        "standard": ("ProfitLossAttributableToOwnersOfParent", "NetIncomeLoss"),
        "ifrs": ("ifrs-full_ProfitLossAttributableToOwnersOfParent",),
        "gaap": ("us-gaap_NetIncomeLoss",),
    },
    "OperatingIncome": {
        "standard": ("OperatingIncomeLoss",),
        "ifrs": ("ifrs-full_ProfitLossFromOperatingActivities",),
        "gaap": ("us-gaap_OperatingIncomeLoss",),
    },
    "GrossProfit": {
        "standard": ("GrossProfit",),
        "ifrs": ("ifrs-full_GrossProfit",),
        "gaap": ("us-gaap_GrossProfit",),
    },
    "OperatingCashFlow": {
        "standard": ("NetCashFlowsFromUsedInOperatingActivities",),
        "ifrs": ("ifrs-full_CashFlowsFromUsedInOperatingActivities",),
        "gaap": ("us-gaap_NetCashProvidedByUsedInOperatingActivities",),
    },
    "CapEx": {
        "standard": ("PurchaseOfPropertyPlantAndEquipment",),
        "ifrs": ("ifrs-full_PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities",),
        "gaap": ("us-gaap_PaymentsToAcquirePropertyPlantAndEquipment",),
    },
    "Cash": {
        "standard": ("CashAndCashEquivalents",),
        "ifrs": ("ifrs-full_CashAndCashEquivalents",),
        "gaap": ("us-gaap_CashAndCashEquivalentsAtCarryingValue",),
    },
    "TotalAssets": {
        "standard": ("Assets",),
        "ifrs": ("ifrs-full_Assets",),
        "gaap": ("us-gaap_Assets",),
    },
    "StockholdersEquity": {
        "standard": ("EquityAttributableToOwnersOfParent",),
        "ifrs": ("ifrs-full_EquityAttributableToOwnersOfParent",),
        "gaap": ("us-gaap_StockholdersEquity",),
    },
    "DilutedEPS": {
        "standard": ("DilutedEarningsPerShare",),
        "ifrs": ("ifrs-full_DilutedEarningsLossPerShare",),
        "gaap": ("us-gaap_EarningsPerShareDiluted",),
    },
    "DilutedShares": {
        "standard": ("DilutedShares",),
        "ifrs": (),
        "gaap": ("us-gaap_WeightedAverageNumberOfDilutedSharesOutstanding",),
    },
}

YAHOO_LINES = {
    "Total Revenue": "Revenue",
    "Operating Income": "OperatingIncome",
    "Net Income": "NetIncome",
    "Gross Profit": "GrossProfit",
    "Operating Cash Flow": "OperatingCashFlow",
    "Capital Expenditure": "CapEx",
    "Cash And Cash Equivalents": "Cash",
    "Total Assets": "TotalAssets",
    "Stockholders Equity": "StockholdersEquity",
    "Diluted EPS": "DilutedEPS",
    "Diluted Average Shares": "DilutedShares",
}

SOURCE_RANK = {
    "sec_edgar_20f": 50,
    "sec_edgar_40f": 50,
    "sec_edgar_xbrl": 40,
    "esef": 30,
    "regulator": 30,
    "yahoo": 20,
    "llm_pdf": 10,
}


def source_rank(source: str | None) -> int:
    if not source:
        return SOURCE_RANK["sec_edgar_xbrl"]
    return SOURCE_RANK.get(source, 0)


def should_overwrite(existing: str | None, incoming: str | None, *, force: bool = False) -> bool:
    """Insert-only, unless the new source outranks what is already stored."""
    if force:
        return True
    if not existing:
        return False
    return source_rank(incoming) > source_rank(existing)


def shown_in_period_view(period_type: str, view: str) -> bool:
    """Quarter and annual screens ignore semiannual rows. The all-view keeps them."""
    if view in ("all", "", None):
        return True
    return (period_type or "") == view


def route_for(profile: dict | None) -> str:
    klass = ((profile or {}).get("issuer_class") or "domestic").lower()
    if klass in ("fpi_20f", "fpi_40f", "non_sec", "sec_stale"):
        return "foreign"
    return "domestic"


def presentation_currency(ticker: str, profile: dict | None) -> str:
    """The typed ticker's trading currency. TSM is USD per ADS. 2330.TW is TWD."""
    profile = profile or {}
    tk = (ticker or "").upper()
    home = str(profile.get("home_ticker") or "").upper()
    if tk and home and tk == home:
        return (profile.get("reporting_currency") or profile.get("quote_currency") or "USD").upper()
    return (profile.get("quote_currency") or profile.get("reporting_currency") or "USD").upper()


def _num(value) -> float | None:
    if value is None or value == "":
        return None
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    if n != n:
        return None
    return n


def _pick_frame(df, column: str, metric: str) -> float | None:
    if df is None or column is None:
        return None
    spec = METRIC_TAGS.get(metric) or {}
    if "standard_concept" in getattr(df, "columns", []):
        for name in spec.get("standard") or ():
            hit = df[df["standard_concept"] == name]
            if not hit.empty and column in hit.columns:
                for val in hit[column].tolist():
                    n = _num(val)
                    if n is not None:
                        return n
    concepts = list(spec.get("ifrs") or ()) + list(spec.get("gaap") or ())
    if concepts and "concept" in getattr(df, "columns", []):
        return xf._pick_value(df, concepts, column)
    return None


def _row_from_columns(is_df, bs_df, cf_df, *, end: str, fp: str, period_type: str,
                      fy: int | None, start: str = "") -> dict[str, Any]:
    row: dict[str, Any] = {
        "period_type": period_type,
        "fy": fy if fy is not None else int(end[:4]),
        "fp": fp,
        "end": end,
        "start": start,
        "filed": "",
        "accession": "",
        "derived": False,
    }
    is_col = _column_for(is_df, end, fp if period_type == "annual" else "")
    bs_col = _column_for(bs_df, end, "")
    cf_col = _column_for(cf_df, end, "FY" if period_type == "annual" else "")
    for metric in FLOW_METRICS:
        frame = cf_df if metric in ("OperatingCashFlow", "CapEx", "FreeCashFlow", "Dividends", "BuybacksCash") else is_df
        col = cf_col if frame is cf_df else is_col
        val = _pick_frame(frame, col, metric)
        if val is not None:
            if metric in ("CapEx", "Dividends", "BuybacksCash"):
                val = abs(val)
            row[metric] = val
    for metric in INSTANT_METRICS + SHARE_METRICS + PER_SHARE_METRICS:
        val = _pick_frame(bs_df if metric not in PER_SHARE_METRICS + SHARE_METRICS else is_df,
                          bs_col if metric in INSTANT_METRICS else is_col, metric)
        if val is not None:
            row[metric] = val
    if row.get("FreeCashFlow") is None and row.get("OperatingCashFlow") is not None and row.get("CapEx") is not None:
        row["FreeCashFlow"] = row["OperatingCashFlow"] - row["CapEx"]
    return row


def _column_for(df, end: str, fp: str) -> str | None:
    if df is None:
        return None
    want = f"{end} ({fp})" if fp else end
    cols = [str(c) for c in df.columns]
    if want in cols:
        return want
    for col in cols:
        parsed = xf._parse_period_column(col)
        if not parsed or parsed.get("end") != end:
            continue
        if fp and parsed.get("fp") not in (fp, ""):
            continue
        return col
    return None


def rows_from_statement_frames(is_df, bs_df, cf_df, *, form: str = "20-F") -> list[dict]:
    """One annual row per FY duration column on the income statement."""
    if is_df is None:
        return []
    rows = []
    seen = set()
    for col in is_df.columns:
        parsed = xf._parse_period_column(str(col))
        if not parsed or parsed.get("fp") != "FY" or parsed.get("kind") != "DURATION":
            continue
        end = parsed["end"]
        if end in seen:
            continue
        seen.add(end)
        row = _row_from_columns(
            is_df, bs_df, cf_df, end=end, fp="FY", period_type="annual",
            fy=int(end[:4]),
        )
        if row.get("Revenue") is None and row.get("NetIncome") is None:
            continue
        row["source"] = "sec_edgar_40f" if form == "40-F" else "sec_edgar_20f"
        rows.append(row)
    rows.sort(key=lambda r: r.get("end") or "", reverse=True)
    return rows


def _yahoo_period_type(end: str, peers: list[str]) -> tuple[str, str]:
    """Quarter unless the gap to the previous statement is about half a year."""
    dates = sorted(peers)
    if end not in dates:
        return "quarter", _fp_quarter(end)
    idx = dates.index(end)
    if idx == 0:
        return "quarter", _fp_quarter(end)
    prev = datetime.strptime(dates[idx - 1], "%Y-%m-%d").date()
    cur = datetime.strptime(end, "%Y-%m-%d").date()
    gap = (cur - prev).days
    if 150 <= gap <= 210:
        half = "H1" if cur.month <= 6 else "H2"
        return "semiannual", half
    return "quarter", _fp_quarter(end)


def _fp_quarter(end: str) -> str:
    month = int(end[5:7])
    return f"Q{(month - 1) // 3 + 1}"


def rows_from_yahoo_frames(income, balance, cashflow, *, source: str = "yahoo") -> list[dict]:
    """yfinance frames: index is the line item, columns are period ends."""
    if income is None:
        return []
    columns = []
    for col in getattr(income, "columns", []):
        end = _yahoo_end(col)
        if end:
            columns.append((end, col))
    ends = [end for end, _ in columns]
    rows = []
    for end, col in columns:
        period_type, fp = _yahoo_period_type(end, ends)
        row: dict[str, Any] = {
            "period_type": period_type,
            "fy": int(end[:4]),
            "fp": fp,
            "end": end,
            "start": "",
            "filed": "",
            "accession": "",
            "derived": False,
            "source": source,
        }
        for frame, mapping in ((income, YAHOO_LINES), (balance, YAHOO_LINES), (cashflow, YAHOO_LINES)):
            if frame is None or col not in getattr(frame, "columns", []):
                continue
            for label, metric in mapping.items():
                if label not in getattr(frame, "index", []):
                    continue
                val = _num(frame.loc[label, col] if col in frame.columns else None)
                if val is None or metric in row:
                    continue
                if metric == "CapEx":
                    val = abs(val)
                row[metric] = val
        if row.get("Revenue") is None and row.get("NetIncome") is None:
            continue
        rows.append(row)
    rows.sort(key=lambda r: r.get("end") or "", reverse=True)
    return rows


def _yahoo_end(col) -> str:
    if hasattr(col, "strftime"):
        return col.strftime("%Y-%m-%d")
    text = str(col)[:10]
    try:
        date.fromisoformat(text)
    except ValueError:
        return ""
    return text


def tie_out(sec_rows: list[dict], yahoo_rows: list[dict]) -> list[str]:
    """SEC wins. A revenue or net-income gap over 0.5% is an error string."""
    yahoo_by_end = {r.get("end"): r for r in yahoo_rows if r.get("fp") == "FY" or r.get("period_type") == "annual"}
    errors = []
    for sec in sec_rows:
        other = yahoo_by_end.get(sec.get("end"))
        if not other:
            continue
        for metric in ("Revenue", "NetIncome"):
            a, b = _num(sec.get(metric)), _num(other.get(metric))
            if a is None or b is None or a == 0:
                continue
            if abs(a - b) / abs(a) > 0.005:
                errors.append(
                    f"tie-out {metric} {sec.get('end')} SEC {a:.4g} vs Yahoo {b:.4g}"
                )
    return errors


def _fx_for(ccy: str, kind: str, start: str, end: str, fx) -> float | None:
    if (ccy or "USD").upper() == "USD":
        return 1.0
    if fx is None:
        return None
    if kind == "end":
        return fx.end_rate(ccy, end)
    return fx.avg_rate(ccy, start or end, end)


def convert_row(row: dict, profile: dict, *, present: str, fx=None) -> dict:
    """Rewrite one native row into the presentation currency. Native stays in metrics_json."""
    reported = (profile.get("reporting_currency") or present or "USD").upper()
    present = (present or reported).upper()
    native = {k: row.get(k) for k in list(FLOW_METRICS) + list(INSTANT_METRICS) + list(SHARE_METRICS) + list(PER_SHARE_METRICS) if row.get(k) is not None}
    out = dict(row)
    ratio = profile.get("adr_ratio")
    ratio_source = profile.get("adr_ratio_source") or ""
    unverified = ratio_source == "ratio_unverified" or ratio in (None, "", 0)
    home = str(profile.get("home_ticker") or "").upper()
    typed = str(profile.get("ticker") or "").upper()
    home_listing = bool(typed and home and typed == home)
    # Home listing keeps ordinary shares. An ADR converts per-share figures.
    use_ratio = (not home_listing) and (not unverified) and ratio not in (None, "", 0)
    avg = _fx_for(reported, "avg", row.get("start") or "", row.get("end") or "", fx) if reported != present else 1.0
    endr = _fx_for(reported, "end", row.get("start") or "", row.get("end") or "", fx) if reported != present else 1.0
    converted = reported == present or (avg not in (None, 0) and endr not in (None, 0))
    if not converted:
        out.update({
            "currency": reported,
            "reported_currency": reported,
            "fx_rate": None,
            "fx_basis": None,
            "converted": False,
            "metrics_json": {"native": native, "rates": {}, "present": reported},
        })
        return out
    scale_flow = 1.0 if reported == present else (1.0 / float(avg))
    scale_end = 1.0 if reported == present else (1.0 / float(endr))
    for metric in FLOW_METRICS:
        if out.get(metric) is not None:
            out[metric] = float(out[metric]) * scale_flow
    for metric in INSTANT_METRICS:
        if out.get(metric) is not None:
            out[metric] = float(out[metric]) * scale_end
    if use_ratio:
        mult = float(ratio)
        if out.get("DilutedEPS") is not None:
            out["DilutedEPS"] = float(out["DilutedEPS"]) * mult * scale_flow
        for metric in SHARE_METRICS:
            if out.get(metric) is not None:
                out[metric] = float(out[metric]) / mult
    elif unverified and not home_listing:
        for metric in PER_SHARE_METRICS + SHARE_METRICS:
            out.pop(metric, None)
        out["per_share_suppressed"] = True
    out.update({
        "currency": present,
        "reported_currency": reported,
        "fx_rate": None if reported == present else float(avg),
        "fx_basis": "identity" if reported == present else "avg",
        "converted": True,
        "adr_ratio": ratio,
        "accounting_standard": profile.get("accounting_standard"),
        "metrics_json": {
            "native": native,
            "rates": {"avg": avg, "end": endr, "pair": f"{reported}->{present}"},
            "present": present,
        },
    })
    return out


def merge_rows(sec_rows: list[dict], yahoo_rows: list[dict], errors: list[str]) -> list[dict]:
    """Keep the SEC annual row when Yahoo disagrees. Yahoo fills the other periods."""
    sec_ends = {r.get("end") for r in sec_rows}
    merged = list(sec_rows)
    for row in yahoo_rows:
        if row.get("end") in sec_ends and row.get("period_type") == "annual":
            continue
        if row.get("end") in sec_ends and any(e.startswith("tie-out") and row.get("end") in e for e in errors):
            continue
        merged.append(row)
    merged.sort(key=lambda r: (r.get("end") or "", r.get("period_type") or ""), reverse=True)
    return merged


class _Fx:
    def __init__(self, avg: dict | None = None, end: dict | None = None):
        self._avg = avg or {}
        self._end = end or {}

    def avg_rate(self, ccy, start, end):
        return self._avg.get((ccy, str(end)[:10]), self._avg.get(ccy))

    def end_rate(self, ccy, day):
        return self._end.get((ccy, str(day)[:10]), self._end.get(ccy))


def get_foreign_financials(ticker: str, profile: dict | None, *,
                           annual_frames: dict | None = None,
                           yahoo_frames: dict | None = None,
                           fx=None,
                           form: str | None = None) -> dict[str, Any]:
    """Build history rows. Pass frames in tests. Live callers load them here."""
    profile = dict(profile or {})
    profile.setdefault("ticker", (ticker or "").upper())
    tk = (ticker or "").upper()
    klass = profile.get("issuer_class") or ""
    if form is None:
        form = "40-F" if klass == "fpi_40f" else "20-F"
    errors: list[str] = []
    sec_rows: list[dict] = []
    if klass in ("fpi_20f", "fpi_40f") and annual_frames is not None:
        sec_rows = rows_from_statement_frames(
            annual_frames.get("income"), annual_frames.get("balance"),
            annual_frames.get("cashflow"), form=form,
        )
    elif klass in ("fpi_20f", "fpi_40f") and annual_frames is None:
        loaded = _load_edgar_frames(tk, form)
        if loaded.get("error"):
            errors.append(loaded["error"])
        sec_rows = rows_from_statement_frames(
            loaded.get("income"), loaded.get("balance"), loaded.get("cashflow"), form=form,
        )
    if yahoo_frames is None:
        yahoo_frames = _load_yahoo_frames(tk, profile)
        if yahoo_frames.get("error"):
            errors.append(yahoo_frames["error"])
    yahoo_rows = rows_from_yahoo_frames(
        yahoo_frames.get("income") if yahoo_frames else None,
        yahoo_frames.get("balance") if yahoo_frames else None,
        yahoo_frames.get("cashflow") if yahoo_frames else None,
    )
    # Compare native units. Yahoo for an ADR is already in the reporting currency.
    errors.extend(tie_out(sec_rows, yahoo_rows))
    merged = merge_rows(sec_rows, yahoo_rows, errors)
    twse_notes: list[str] = []
    import foreign_regulators as _reg
    if _reg.adapters_enabled():
        merged, twse_notes = _reg.apply_twse(merged, profile)
        errors.extend(n for n in twse_notes if "does not match" in n or n.startswith("twse fetch"))
        merged, esef_notes = _reg.apply_esef(merged, profile)
        _, edinet_notes = _reg.apply_edinet(merged, profile)
        _, dart_notes = _reg.apply_opendart(merged, profile)
        twse_notes = list(twse_notes) + list(esef_notes) + list(edinet_notes) + list(dart_notes)
        errors.extend(n for n in esef_notes if "does not match" in n or n.startswith("esef fetch"))
    present = presentation_currency(tk, profile)
    rows = [convert_row(r, profile, present=present, fx=fx) for r in merged]
    for row in rows:
        row["accounting_standard"] = profile.get("accounting_standard")
        if row.get("source") == "yahoo" and klass in ("non_sec", "sec_stale"):
            row["source"] = "yahoo"
    summary = {
        "annual": "sec_edgar_20f" if klass == "fpi_20f" else (
            "sec_edgar_40f" if klass == "fpi_40f" else "yahoo"),
        "interim": "yahoo" if yahoo_rows else "",
        "present": present,
        "reported": profile.get("reporting_currency"),
        "converted": all(r.get("converted") for r in rows) if rows else False,
        "tie_out": [e for e in errors if e.startswith("tie-out")],
        "ratio_unverified": profile.get("adr_ratio_source") == "ratio_unverified",
        "regulators": twse_notes,
        "yahoo_symbol": (yahoo_frames or {}).get("symbol") or "",
    }
    return {
        "ticker": tk,
        "cik": profile.get("cik"),
        "entity_name": profile.get("name") or tk,
        "rows": rows,
        "source_summary": summary,
        "errors": errors,
    }


def _load_edgar_frames(ticker: str, form: str) -> dict:
    try:
        import pull_sec_financials as pull
        paths = pull.download_financials(ticker, forms=(form,))
    except Exception as exc:
        return {"error": f"edgar {form}: {exc!s:.160}"}
    path = (paths or {}).get(form)
    if not path:
        return {"error": f"no {form} workbook for {ticker}"}
    try:
        import pandas as pd
        income = pd.read_excel(path, sheet_name="IncomeStatement")
        balance = pd.read_excel(path, sheet_name="BalanceSheet")
        cash = pd.read_excel(path, sheet_name="CashFlow")
    except Exception as exc:
        return {"error": f"read {form}: {exc!s:.160}"}
    return {"income": income, "balance": balance, "cashflow": cash}


def yahoo_symbol_order(ticker: str, profile: dict | None) -> list[str]:
    """Non-SEC names prefer the home listing. A 20-F ADR prefers the typed ticker."""
    tk = (ticker or "").upper()
    home = str((profile or {}).get("home_ticker") or "").upper()
    klass = ((profile or {}).get("issuer_class") or "")
    if klass in ("non_sec", "sec_stale"):
        ordered = [home, tk]
    else:
        ordered = [tk, home]
    out = []
    for sym in ordered:
        if sym and sym not in out:
            out.append(sym)
    return out


def _load_yahoo_frames(ticker: str, profile: dict | None = None) -> dict:
    try:
        import yfinance as yf
    except Exception as exc:
        return {"error": f"yfinance: {exc!s:.120}"}
    symbols = yahoo_symbol_order(ticker, profile if isinstance(profile, dict) else None)
    last = "empty"
    for sym in symbols:
        try:
            t = yf.Ticker(sym)
            income = t.quarterly_income_stmt
            if income is None or getattr(income, "empty", True):
                last = f"{sym} empty"
                continue
            return {
                "income": income,
                "balance": t.quarterly_balance_sheet,
                "cashflow": t.quarterly_cashflow,
                "symbol": sym,
            }
        except Exception as exc:
            last = f"{sym}: {exc!s:.120}"
    return {"error": last}


def to_verified_data(result: dict, profile: dict | None = None) -> dict:
    """Shape consumed by excel_financials.format_verified_block."""
    profile = profile or {}
    rows = result.get("rows") or []
    annuals = [r for r in rows if r.get("period_type") == "annual"]
    interims = [r for r in rows if r.get("period_type") in ("quarter", "semiannual")]
    annuals.sort(key=lambda r: r.get("end") or "", reverse=True)
    interims.sort(key=lambda r: r.get("end") or "", reverse=True)
    summary = result.get("source_summary") or {}
    klass = (profile.get("issuer_class") or "")
    if klass == "fpi_40f":
        filing = "40-F"
    elif klass == "fpi_20f":
        filing = "20-F" if not interims else "6-K (Yahoo)"
    else:
        filing = "Yahoo"
    head = annuals[0] if annuals else (interims[0] if interims else {})
    quarterly = {}
    if interims:
        quarterly["current"] = dict(interims[0])
    return {
        "ticker": result.get("ticker"),
        "entity_name": result.get("entity_name"),
        "cik": result.get("cik") or "",
        "latest_filing_type": filing,
        "latest_filings": {},
        "annuals": annuals,
        "quarterly": quarterly,
        "source": head.get("source") or summary.get("annual"),
        "currency": head.get("currency"),
        "reported_currency": head.get("reported_currency"),
        "accounting_standard": head.get("accounting_standard") or profile.get("accounting_standard"),
        "fx_rate": head.get("fx_rate"),
        "fx_basis": head.get("fx_basis"),
        "adr_ratio": profile.get("adr_ratio"),
        "adr_ratio_source": profile.get("adr_ratio_source"),
        "converted": head.get("converted"),
        "errors": result.get("errors") or [],
        "banners": banners_for(result, profile),
    }


def banners_for(result: dict, profile: dict | None = None) -> list[str]:
    profile = profile or {}
    summary = (result or {}).get("source_summary") or {}
    rows = (result or {}).get("rows") or []
    out = []
    if profile.get("issuer_class") in ("non_sec", "sec_stale") or summary.get("annual") == "yahoo":
        if not any((r.get("source") or "").startswith("sec_edgar") for r in rows):
            out.append("Yahoo feed, unaudited")
    if any(r.get("converted") is False for r in rows):
        out.append("FX unavailable — figures left in the reporting currency")
    if profile.get("adr_ratio_source") == "ratio_unverified" or summary.get("ratio_unverified"):
        out.append("ADR ratio unverified — per-share and valuation figures hidden")
    ties = summary.get("tie_out") or [e for e in (result.get("errors") or []) if str(e).startswith("tie-out")]
    if ties:
        out.append("SEC and Yahoo disagree on a full-year total — the filing number is shown")
    if any(r.get("source") == "llm_pdf" for r in rows):
        out.append("AI-extracted")
    return out


def source_label(source: str | None) -> str:
    return {
        "sec_edgar_20f": "SEC 20-F",
        "sec_edgar_40f": "SEC 40-F",
        "yahoo": "Yahoo",
        "llm_pdf": "AI-extracted",
        "sec_edgar_xbrl": "SEC 10-K/10-Q",
    }.get(source or "", source or "")


def where_lines(profile: dict | None, result: dict | None) -> list[str]:
    """Plain sentences for the Foreign tab: which filing, which feed, which currency."""
    profile = profile or {}
    result = result or {}
    summary = result.get("source_summary") or {}
    rows = result.get("rows") or []
    annuals = [r for r in rows if r.get("period_type") == "annual"]
    head = sorted(annuals, key=lambda r: r.get("end") or "")[-1] if annuals else {}
    klass = profile.get("issuer_class") or ""
    form = profile.get("latest_annual_form") or ""
    if klass == "domestic":
        return [f"{profile.get('ticker') or 'This name'} files a {form or '10-K'}. Use the dashboard."]
    lines: list[str] = []
    if klass in ("fpi_20f", "fpi_40f"):
        bit = f"Annual: {source_label(summary.get('annual'))} iXBRL"
        filed = str(head.get("filed") or profile.get("latest_annual_date") or "")[:10]
        if filed:
            bit += f", filed {filed}"
        acc = head.get("accession") or ""
        if acc:
            bit += f", accession {acc}"
        lines.append(bit)
        yahoo = summary.get("yahoo_symbol") or profile.get("ticker") or ""
        home = profile.get("home_ticker") or ""
        quarter = f"Quarters: Yahoo ({yahoo})" if yahoo else "Quarters: Yahoo"
        if home and home.upper() != str(yahoo).upper():
            quarter += f", home listing {home}"
        if not summary.get("interim"):
            quarter += " — none returned"
        lines.append(quarter)
    else:
        yahoo = summary.get("yahoo_symbol") or profile.get("home_ticker") or profile.get("ticker") or ""
        lines.append(f"No fresh SEC annual. Figures: Yahoo ({yahoo}), unaudited.")
    standard = profile.get("accounting_standard") or "accounting standard not set"
    reported = profile.get("reporting_currency") or ""
    present = (head.get("currency") or summary.get("present") or "")
    books = f"Books: {standard}."
    if reported and present and str(reported).upper() != str(present).upper():
        fx = head.get("fx_rate")
        basis = head.get("fx_basis") or "avg"
        rate = f"{fx:.4g}" if isinstance(fx, (int, float)) else "rate unavailable"
        books += f" Shown in {present}. Reported in {reported} @ {basis} {rate}."
    elif present:
        books += f" Shown in {present}."
    lines.append(books)
    ratio = profile.get("adr_ratio")
    if ratio not in (None, "", 0):
        lines.append(f"1 ADS = {float(ratio):g} ordinary shares.")
    elif profile.get("adr_ratio_source") == "ratio_unverified":
        lines.append("ADS ratio was not verified, so per-share figures are hidden.")
    return lines


def desk_view(ticker: str, profile: dict | None, result: dict | None) -> dict[str, Any]:
    """Rows and source lines for the Financials Foreign tab."""
    profile = profile or {}
    result = result or {}
    rows = []
    for row in sorted(result.get("rows") or [], key=lambda r: r.get("end") or "", reverse=True):
        rows.append({
            "period_type": row.get("period_type"),
            "fy": row.get("fy"),
            "fp": row.get("fp"),
            "end": row.get("end"),
            "source": row.get("source"),
            "source_label": source_label(row.get("source")),
            "currency": row.get("currency"),
            "reported_currency": row.get("reported_currency"),
            "revenue": row.get("Revenue"),
            "net_income": row.get("NetIncome"),
            "eps": row.get("DilutedEPS"),
            "fcf": row.get("FreeCashFlow"),
            "converted": row.get("converted"),
        })
    return {
        "ok": bool(rows),
        "ticker": (ticker or "").upper(),
        "entity_name": result.get("entity_name") or profile.get("name") or (ticker or "").upper(),
        "issuer_class": profile.get("issuer_class"),
        "where_lines": where_lines(profile, result),
        "banners": banners_for(result, profile),
        "errors": result.get("errors") or [],
        "rows": rows,
    }


def provenance_line(data: dict) -> str:
    ccy = data.get("currency") or ""
    reported = data.get("reported_currency") or ""
    standard = data.get("accounting_standard") or ""
    source = data.get("source") or ""
    fx = data.get("fx_rate")
    basis = data.get("fx_basis") or ""
    ratio = data.get("adr_ratio")
    parts = []
    if standard:
        parts.append(f"Accounting: {standard}")
    if reported and ccy and reported != ccy:
        fx_txt = f"{fx:.4g}" if isinstance(fx, (int, float)) else "n/a"
        parts.append(f"Currency: {reported}→{ccy} @ {basis or 'avg'} {fx_txt}")
    elif ccy:
        parts.append(f"Currency: {ccy}")
    if source:
        parts.append(f"Source: {source}")
    if ratio not in (None, "", 0):
        parts.append(f"1 ADS = {ratio:g} ordinary shares")
    return " | ".join(parts)
