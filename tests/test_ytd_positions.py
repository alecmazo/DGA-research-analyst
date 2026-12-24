"""YTD column on Accounts Open Positions."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _fn_src(path: Path, name: str) -> str:
    text = path.read_text(encoding="utf-8")
    tree = ast.parse(text)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return ast.get_source_segment(text, node) or ""
    raise AssertionError(f"{name} not found in {path}")


def test_ytd_math():
    import api.server as server

    assert server._ytd_pct(100, 110) == 10.0
    assert server._ytd_pct(100, 90) == -10.0
    assert server._ytd_pct(0, 110) is None
    assert server._ytd_pct(100, None) is None


def test_positions_attach_store_ytd_without_yahoo():
    attach = _fn_src(ROOT / "api/server.py", "_attach_position_ytd")
    lookup = _fn_src(ROOT / "api/server.py", "_positions_ytd_bases")
    positions = _fn_src(ROOT / "api/server.py", "fund_positions")
    assert "_attach_position_ytd(cur, result)" in positions
    assert "price_history" in lookup
    assert "date_trunc('year', CURRENT_DATE)" in lookup
    assert "_resolve_ticker_alias" in lookup
    assert "yf.Ticker" not in lookup
    assert "batch_quotes(" not in lookup
    assert "_watchlist_ytd_pcts" not in lookup
    assert "ytd_pct" in attach
    table = (ROOT / "web/gp-app/src/pages/fund/FundPositionsTable.tsx").read_text(
        encoding="utf-8"
    )
    weight = table.index(">Weight</th>")
    ytd = table.index("\n                YTD\n")
    week = table.index(">52-week range</th>")
    assert weight < ytd < week
    managed = (ROOT / "web/gp-app/src/pages/fund/ManagedDetail.tsx").read_text(
        encoding="utf-8"
    )
    fund = (ROOT / "web/gp-app/src/pages/fund/LpDetail.tsx").read_text(encoding="utf-8")
    assert "<FundPositionsTable" in managed
    assert "<FundPositionsTable" in fund
