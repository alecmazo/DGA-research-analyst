"""Gamma presentation for one account's financial report.

The look follows the Annual Investment Performance Review on dgacapital.com.
The 2025 review is the template. Figures come from the account books.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

# 2025 Annual Investment Performance Review, the latest deck on the site.
ANNUAL_TEMPLATE_ID = "g_q930x3zqo0g5oyg"
GAMMA_START = "https://public-api.gamma.app/v1.0/agent/generations"
# Cloudflare answers Python's default urllib User-Agent with 403 "error code: 1010".
GAMMA_USER_AGENT = "DGA-Capital-Server/1.0"
GAMMA_OFF = (
    "Presentation path is waiting on the Gamma key this server uses for research decks. "
    "The Word report stands on its own."
)


def _gamma_headers(api_key: str, *, json_body: bool = False) -> dict:
    headers = {
        "X-API-KEY": api_key,
        "Accept": "application/json",
        "User-Agent": GAMMA_USER_AGENT,
    }
    if json_body:
        headers["Content-Type"] = "application/json"
    return headers


def gamma_connected() -> bool:
    return bool(os.environ.get("GAMMA_API_KEY", "").strip())


def _money(v) -> str:
    if v is None or v == "":
        return "—"
    try:
        return f"${float(v):,.0f}"
    except (TypeError, ValueError):
        return "—"


def _pct(v) -> str:
    if v is None or v == "":
        return "—"
    try:
        n = float(v)
    except (TypeError, ValueError):
        return "—"
    sign = "+" if n > 0 else ""
    return f"{sign}{n:.2f}%"


def presentation_prompt(books: dict, letter: str, notes: str) -> str:
    """Brief for a deck in the annual-review style. Do not invent figures."""
    rec = books.get("reconcile") or {}
    lines = [
        "Follow this template's structure and visual style exactly: the DGA Capital logo on the title card, "
        "the date and firm labels, the narrative cards, the performance stats, the metrics table, and the closing thank-you. "
        "Replace the content with this one account and this period. Do not invent figures, names, quotes, or events. "
        "Use only the letter, the important notes, and the books below.",
        "",
        "Card plan, in this order:",
        f"1. Title: {books.get('period_label') or 'Period'} Investment Performance Review. DGA logo. Date and DGA Capital Management LP labels. Open with the letter.",
        "2. The letter, in the first person, as written.",
        "3. Performance: period return, S&P 500, alpha, beginning and ending value.",
        "4. Month by month path from the books.",
        "5. Top holdings and why the material names are held, using only the theses below.",
        "6. Important notes, as written.",
        "7. Tax activity, sales, and cash.",
        "8. Outlook taken from the letter and the notes. If neither gives an outlook, omit the card.",
        "9. Performance metrics table: this account against the S&P 500 for the period.",
        "10. Thank you for the partnership, and the legal disclaimer.",
        "",
        f"Title: {books.get('period_label') or 'Period'} Investment Performance Review",
        f"Account: {books.get('name') or 'Account'} ({books.get('short_name') or ''})",
        f"Prepared: {books.get('prepared') or ''}",
        "Firm: DGA Capital Management LP",
        "",
        "Letter:",
        (letter or "").strip() or "No cover letter was written.",
        "",
        "Important notes:",
        (notes or "").strip() or "No important notes were imported.",
        "",
        "Performance:",
        f"Beginning value {_money(rec.get('begin'))}",
        f"Ending value {_money(rec.get('end'))}",
        f"Period return {_pct(rec.get('return_pct'))}",
        f"S&P 500 {_pct(books.get('spy_return_pct'))}",
        f"Alpha {_pct(books.get('alpha_pct'))}",
        "",
        "Months:",
    ]
    for month in books.get("months") or []:
        lines.append(
            f"{month.get('label') or month.get('month')}: "
            f"begin {_money(month.get('beg_balance') if month.get('beg_balance') is not None else month.get('start_value'))}, "
            f"end {_money(month.get('end_balance') if month.get('end_balance') is not None else month.get('end_value'))}, "
            f"return {_pct(month.get('return_pct'))}, "
            f"S&P 500 YTD {_pct(month.get('spy_ytd_pct'))}"
        )
    lines.append("")
    lines.append("Holdings:")
    for pos in (books.get("positions") or [])[:24]:
        lines.append(
            f"{pos.get('symbol') or ''} {pos.get('name') or ''}: "
            f"qty {pos.get('qty') or 0}, market value {_money(pos.get('mv'))}, "
            f"unrealized {_money(pos.get('pl'))}"
        )
    tax = books.get("tax") or {}
    lines.extend([
        "",
        "Tax activity:",
        f"Income {_money(tax.get('income'))}",
        f"Sell proceeds {_money(tax.get('sell_proceeds'))}",
        f"Fees {_money(tax.get('fees'))}",
        f"Tax withheld {_money(tax.get('tax_withheld'))}",
    ])
    holds = []
    try:
        from api.domains.investor_letter import material_holds
        holds = material_holds(books.get("positions") or [])
    except Exception:
        holds = []
    if holds:
        lines.append("")
        lines.append("Names at least 2% of the account:")
        for pos in holds[:12]:
            thesis = (pos.get("thesis") or "").strip()
            lines.append(
                f"{pos.get('symbol') or ''} is {pos.get('weight_pct'):.1f}% of the book. {thesis}".strip()
            )
    lines.extend([
        "",
        "Close with a thank-you for the partnership and the legal disclaimer that this is not an offer to sell.",
    ])
    return "\n".join(lines)[:120000]


def start_presentation(prompt: str, title: str, *, api_key: str, folder_id: str = "") -> str:
    if not (api_key or "").strip():
        raise RuntimeError(GAMMA_OFF)
    payload = {
        "prompt": prompt,
        "format": "presentation",
        "templateId": ANNUAL_TEMPLATE_ID,
        "title": title[:500],
        "numCards": 12,
        "additionalInstructions": (
            "Formal investor letter. Audience is the account owner. "
            "Keep the annual review look. Do not invent performance figures."
        ),
    }
    if folder_id:
        payload["folderId"] = folder_id
    data = json.dumps(payload).encode()
    req = urllib.request.Request(
        GAMMA_START,
        data=data,
        headers=_gamma_headers(api_key, json_body=True),
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            body = json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:300]
        raise RuntimeError(f"Gamma API {exc.code}: {detail}") from exc
    generation_id = str(body.get("generationId") or "").strip()
    if not generation_id:
        raise RuntimeError("Gamma did not return a generation id.")
    return generation_id


def poll_presentation(generation_id: str, api_key: str) -> dict:
    req = urllib.request.Request(
        f"{GAMMA_START}/{generation_id}",
        headers=_gamma_headers(api_key),
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:300]
        raise RuntimeError(f"Gamma API {exc.code}: {detail}") from exc
    gamma = body.get("gamma") if isinstance(body.get("gamma"), dict) else {}
    err = body.get("error")
    if isinstance(err, dict):
        err = err.get("message") or err.get("reason") or ""
    progress = body.get("progress") if isinstance(body.get("progress"), dict) else {}
    return {
        "status": body.get("status") or "",
        "gamma_url": gamma.get("gammaUrl") or body.get("gammaUrl") or "",
        "percent": progress.get("percent"),
        "error": str(err or "")[:240],
    }
