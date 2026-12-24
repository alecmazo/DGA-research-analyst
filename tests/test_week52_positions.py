"""52-week range on Accounts Open Positions."""

from __future__ import annotations

import ast
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "web" / "gp-app" / "src" / "pages" / "fund" / "week52.ts"


def _fn_src(path: Path, name: str) -> str:
    text = path.read_text(encoding="utf-8")
    tree = ast.parse(text)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return ast.get_source_segment(text, node) or ""
    raise AssertionError(f"{name} not found in {path}")


def _call(fn: str, arg_js: str):
    script = f"""
import {{ {fn} }} from {json.dumps(str(HELPER))};
process.stdout.write(JSON.stringify({fn}({arg_js})));
"""
    out = subprocess.run(
        ["node", "--experimental-strip-types", "--input-type=module", "-e", script],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(out.stdout)


def test_marker_sits_on_the_range():
    assert _call("week52MarkerPct", "100, 200, 150") == 50
    assert _call("week52MarkerPct", "100, 200, 100") == 0
    assert _call("week52MarkerPct", "100, 200, 200") == 100
    # A new high or low stays on the line.
    assert _call("week52MarkerPct", "100, 200, 240") == 100
    assert _call("week52MarkerPct", "100, 200, 80") == 0
    assert _call("week52MarkerPct", "100, 100, 100") is None
    assert _call("week52MarkerPct", "null, 200, 150") is None


def test_positions_attach_store_range_without_yahoo():
    attach = _fn_src(ROOT / "api/server.py", "_attach_week52_ranges")
    lookup = _fn_src(ROOT / "api/server.py", "_positions_week52_ranges")
    positions = _fn_src(ROOT / "api/server.py", "fund_positions")
    assert "_attach_week52_ranges(cur, result)" in positions
    assert "price_history" in lookup
    assert "INTERVAL '370 days'" in lookup
    assert "_resolve_ticker_alias" in lookup
    assert "yf.Ticker" not in lookup
    assert "fiftyTwoWeek" not in lookup
    assert "batch_quotes(" not in lookup
    assert "week52_low" in attach
    assert "week52_high" in attach
    table = (ROOT / "web/gp-app/src/pages/fund/FundPositionsTable.tsx").read_text(
        encoding="utf-8"
    )
    assert "52-week range" in table
    assert "week52MarkerPct" in table
    managed = (ROOT / "web/gp-app/src/pages/fund/ManagedDetail.tsx").read_text(
        encoding="utf-8"
    )
    fund = (ROOT / "web/gp-app/src/pages/fund/LpDetail.tsx").read_text(encoding="utf-8")
    assert "<FundPositionsTable" in managed
    assert "<FundPositionsTable" in fund
    lp_body = fund.split("return (", 1)[1]
    assert lp_body.index("<FundPositionsTable") < lp_body.index("<RebalanceCard")
    assert "equalCards" not in fund
