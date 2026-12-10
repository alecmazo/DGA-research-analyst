"""Credit page routes. A paid model runs only when the request names it."""

from __future__ import annotations

import os
import re

from decimal import Decimal

from fastapi import APIRouter, HTTPException, Request

from credit.cds import (
    FEED_NOTE,
    ICE_PAGE,
    accept_live,
    board_rows,
    load_settlements,
    live_map,
    merge_history,
    name_packet,
    persist_live,
    series_stats,
    persist_prints,
    read_history,
    read_live_map,
)
from credit.filing import filing_view, load_filing
from credit.fixture import CIK, build_fixture
from credit.present import build_view
from credit.prices import priced_packet_body
from credit.screen import book_rows
from credit.store import MemoryStore, PostgresStore
from credit.universe import by_cik

_STORE = None
_FIXTURE_MEMORY = None


def _fixture_store() -> MemoryStore:
    global _FIXTURE_MEMORY
    if _FIXTURE_MEMORY is None:
        store = MemoryStore()
        packet = build_fixture()
        store.save_issuer(packet["issuer"], packet)
        _FIXTURE_MEMORY = store
    return _FIXTURE_MEMORY


def get_store():
    global _STORE
    if _STORE is not None:
        return _STORE
    url = os.environ.get("DATABASE_URL") or ""
    if url:
        def connect():
            import psycopg2
            return psycopg2.connect(url)
        _STORE = PostgresStore(connect)
    else:
        _STORE = _fixture_store()
    return _STORE


def _plain(value):
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_plain(item) for item in value]
    return value


def _cik(value: str) -> str:
    digits = re.sub(r"\D", "", value or "")
    if not digits:
        raise HTTPException(400, "A CIK is required")
    return digits.zfill(10)[-10:]


def _saved_packet(cik: str) -> dict | None:
    store = get_store()
    if isinstance(store, MemoryStore) and cik not in store.versions:
        return None
    saved = store.latest(cik)
    if saved and (saved.get("packet_meta") or {}).get("stage") == "fixture":
        return None
    return saved


def _connect():
    store = get_store()
    if isinstance(store, PostgresStore):
        return store._connect
    return None


def _view_for(cik: str, body: dict | None = None, entered_by: str = "") -> dict:
    saved = _saved_packet(cik)
    if saved:
        return build_view(saved, priced_packet_body(get_store(), saved, body, entered_by))
    if cik == CIK:
        packet = build_fixture()
        return build_view(packet, priced_packet_body(get_store(), packet, body, entered_by))
    row = by_cik(cik)
    if row:
        loaded = load_filing(cik)
        note = "" if loaded.get("ok") else (loaded.get("note") or "SEC companyfacts did not load.")
        return filing_view(row, loaded.get("parsed"), body, note)
    raise HTTPException(404, "Issuer not found")


def create_router(claims_fn) -> APIRouter:
    router = APIRouter(prefix="/api/credit", tags=["credit"])

    def gp(request: Request) -> dict:
        claims = claims_fn(request)
        if claims.get("role") not in ("gp", "admin"):
            raise HTTPException(403, "GP only")
        if request.method != "GET" and claims.get("demo_mode"):
            raise HTTPException(403, "Demo cannot change credit")
        return claims

    @router.get("/issuers")
    def issuers(request: Request):
        gp(request)
        extra = [] if isinstance(get_store(), MemoryStore) else get_store().list_issuers()
        return {
            "ok": True,
            "book": "high_yield",
            "floor_pct": "6",
            "issuers": _plain(book_rows(extra)),
        }

    @router.get("/issuers/{cik}")
    def issuer(cik: str, request: Request):
        gp(request)
        return {"ok": True, **_plain(_view_for(_cik(cik)))}

    @router.post("/issuers/{cik}/compute")
    def compute(cik: str, request: Request):
        claims = gp(request)
        from api.server import _request_json_sync
        body = _request_json_sync(request) or {}
        if not isinstance(body, dict):
            body = {}
        who = str(claims.get("email") or claims.get("sub") or "")
        return {"ok": True, **_plain(_view_for(_cik(cik), body, who))}

    @router.get("/cds")
    def cds_board(request: Request, q: str = "", scope: str = "run"):
        gp(request)
        if scope not in {"run", "all"}:
            raise HTTPException(400, "Scope is run or all.")
        try:
            rows, stale, fresh = load_settlements()
        except ValueError as exc:
            raise HTTPException(502, str(exc)) from exc
        if fresh:
            persist_prints(_connect(), rows)
        shown = board_rows(rows, q, scope)
        live = {**read_live_map(_connect())}
        live.update(live_map())
        payload = []
        for row in shown:
            item = dict(row)
            snap = live.get(row["red"])
            item["live_spread_bp"] = None if not snap else snap.get("spread_bp")
            item["live_source"] = None if not snap else snap.get("source")
            payload.append(item)
        as_of = payload[0]["clearing_date"] if payload else (rows[0]["clearing_date"] if rows else "")
        return {
            "ok": True,
            "live": False,
            "as_of": as_of,
            "source": "ICE Clear Credit settlement",
            "source_url": ICE_PAGE,
            "note": FEED_NOTE,
            "stale": bool(stale),
            "stale_note": stale,
            "count": len(payload),
            "rows": _plain(payload),
        }

    @router.get("/cds/{red}")
    def cds_name(red: str, request: Request):
        gp(request)
        try:
            rows, stale, _fresh = load_settlements()
        except ValueError as exc:
            raise HTTPException(502, str(exc)) from exc
        packet = name_packet(rows, red)
        if not packet:
            raise HTTPException(404, "That name is not in the ICE settlement file.")
        connect = _connect()
        points = merge_history(packet["history"], read_history(connect, packet["focus"]["instrument"]))
        packet["history"] = points
        packet["stats"] = series_stats(points)
        stored = read_live_map(connect).get(packet["red"])
        if stored and not packet["live"]:
            packet["live"] = stored
        packet["ok"] = True
        packet["live_connected"] = packet["live"] is not None
        packet["source"] = "ICE Clear Credit settlement"
        packet["source_url"] = ICE_PAGE
        packet["note"] = FEED_NOTE
        packet["stale"] = bool(stale)
        packet["stale_note"] = stale
        return _plain(packet)

    @router.post("/cds/live")
    def cds_live(request: Request):
        """Store one licensed snap. This does not read Bloomberg or invent a spread."""
        claims = gp(request)
        from api.server import _request_json_sync
        body = _request_json_sync(request) or {}
        who = str(claims.get("email") or claims.get("sub") or "")
        try:
            snap = accept_live(body, who)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        persist_live(_connect(), snap)
        return {"ok": True, "live": _plain(snap)}

    @router.post("/issuers/{cik}/deep-dive")
    def deep_dive(cik: str, request: Request):
        """Run only the provider in the body. There is no fallback to the other provider."""
        gp(request)
        from api.server import _request_json_sync
        body = _request_json_sync(request) or {}
        provider = str(body.get("provider") or "").strip().lower()
        if provider not in {"grok", "claude"}:
            raise HTTPException(400, "Choose Grok or Claude. Credit will not pick one for you.")
        raise HTTPException(501, "Deep dive is not turned on yet. The page math does not call a model.")

    return router
