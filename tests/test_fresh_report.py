"""A second Analyze starts from this run. The prior note is compared after."""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load(path: str, name: str, extra: dict | None = None):
    src = (ROOT / path).read_text()
    tree = ast.parse(src)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            ns: dict = dict(extra or {})
            exec(compile(ast.Module(body=[node], type_ignores=[]), name, "exec"), ns)
            return ns[name]
    raise AssertionError(f"{name} missing from {path}")


def test_prior_note_is_not_pasted_into_the_prompt():
    src = (ROOT / "DGA_analyst.py").read_text()
    assert "format_prior_thesis_block(" not in src.split("def format_prior_thesis_block", 1)[-1].split("def what_changed_section", 1)[0]
    impl = src.split("def _analyze_ticker_impl", 1)[1].split("\ndef ", 1)[0]
    assert "format_prior_thesis_block" not in impl
    assert "prior note kept out of the prompt" in impl
    assert "insert_thesis_continuity" in impl


def test_what_changed_compares_rating_and_target_only():
    fn = _load("DGA_analyst.py", "what_changed_section")
    text = fn(
        {"rating": "Buy", "price_target": 1050, "asof": "2026-05-22", "thesis": "old news"},
        {"rating": "Hold", "price_target": 735},
        "This run's cash flow does not support the old target.",
    )
    assert "Thesis Continuity vs Prior DGA Report" in text
    assert "Thesis status: UPDATED" in text
    assert "Buy → Hold" in text
    assert "1,050.00" in text
    assert "735.00" in text
    assert "old news" not in text
    assert "cash flow" in text
    assert fn(None, {"rating": "Buy"}) == ""
    same = fn(
        {"rating": "Buy", "price_target": 10},
        {"rating": "Buy", "price_target": 10},
    )
    assert "Thesis status: CONSISTENT" in same


def test_thesis_continuity_sits_before_section_2():
    import re
    fn = _load("DGA_analyst.py", "insert_thesis_continuity", {"re": re})
    body = "Thesis here.\n\n# SECTION 2 — RECENT DEVELOPMENTS\n\n- news\n"
    out = fn(body, "## Thesis Continuity vs Prior DGA Report\n\n**Thesis status: UPDATED**\n")
    assert out.index("Thesis Continuity") < out.index("SECTION 2")
    assert fn(out, "## Thesis Continuity vs Prior DGA Report\n\nagain\n") == out


def test_gamma_deck_uses_the_claude_report():
    src = (ROOT / "api/server.py").read_text()
    assert 'generate_gamma=(bool(generate_gamma) and p == "claude")' in src
    assert 'generate_gamma=(generate_gamma and provider == "claude")' in src
    assert "def _gamma_from_saved_claude" in src
    analyst = (ROOT / "DGA_analyst.py").read_text()
    assert '_existing_fresh_gamma(ticker, source="claude")' in analyst


def test_report_names_are_dga_c_and_dga_g():
    fmt = (ROOT / "web/gp-app/src/lib/format.ts").read_text()
    assert "return 'DGA-C'" in fmt
    assert "return 'DGA-G'" in fmt
    assert "Laudia" not in fmt.split("scrubPrintEngineNames", 1)[0].split("printEngineName", 1)[1]
    server = (ROOT / "api/server.py").read_text()
    assert 'return "DGA-C"' in server
    assert 'return "DGA-G"' in server


def test_version_count_is_per_engine():
    src = (ROOT / "api/server.py").read_text()
    assert "max(prov_vc, shared_vc" not in src
    assert '"version_count": prov_vc' in src
    assert "grok_version_count" in src
    assert "claude_version_count" in src


def test_opus_5_6_is_the_default_engine():
    analyst = (ROOT / "DGA_analyst.py").read_text()
    start = analyst.index("_STALE_CLAUDE_OPUS")
    end = analyst.index("CLAUDE_MODEL_PIN", start)
    ns: dict = {"os": __import__("os")}
    exec(analyst[start:end], ns)
    assert ns["resolve_claude_model"]("claude-opus-5") == "claude-opus-5-6"
    assert ns["resolve_claude_model"]("") == "claude-opus-5-6"
    assert ns["resolve_claude_model"]("claude-opus-5-5") == "claude-opus-5-6"
    assert ns["resolve_claude_model"]("claude-opus-5-6") == "claude-opus-5-6"
    assert ns["resolve_claude_model"]("claude-sonnet-5") == "claude-sonnet-5"
    assert ns["resolve_agentic_model"]("claude-opus-5", "claude-opus-5") == "claude-opus-5-6"
    assert ns["resolve_agentic_model"]("claude-opus-5-5", "claude-opus-5-5") == "claude-opus-5-6"
    assert '"claude-opus-5-6":' in analyst
    assert '"claude-opus-5-5":' in analyst
    assert "(4.0, 20.0)" in analyst
    assert "def set_claude_model" in analyst
    assert "SELECTABLE_CLAUDE_MODELS" in analyst
    assert "https://platform.claude.com/usage" in analyst
    assert "https://console.x.ai/" in analyst
    assert "https://platform.deepseek.com/usage" in analyst
    server = (ROOT / "api/server.py").read_text()
    assert "get_agentic_model" in server
    assert '"type": "adaptive"' in server
    assert '"prefix_mismatch_behavior": "drop_block"' in server
    assert '"opus-5-6" in m' in server
    assert "claude_model" in server
    dec = server.index('@app.get("/api/reports")')
    window = server[dec:dec + 80]
    assert "def list_reports" in window
    assert server.index("def _engine_version_count") < dec
    one = server.index('@app.get("/api/report/{ticker}")')
    assert "def get_report" in server[one:one + 160]
    assert "_latest_archived_prior" not in server[one:one + 160]
    body = server.split("def get_report(", 1)[1].split("\ndef ", 1)[0]
    assert body.index("_read_local_report") < body.index("_fund_conn")
