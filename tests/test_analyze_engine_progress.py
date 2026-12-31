"""Analyze keeps each engine on its own labeled bar and does not save a stub."""
from pathlib import Path

import DGA_analyst as analyst

ROOT = Path(__file__).resolve().parents[1]


def test_short_claude_stub_is_not_saved():
    stub = (
        "| DGA CAPITAL RESEARCH | December 31, 2026 |\n"
        "| Palantir Technologies Inc. (PLTR: NASDAQ) | Equity Research |\n"
        "| Rating: SELL | 12-Month Price Target: $163.00 |\n"
        "## Thesis Continuity vs Prior DGA Report\n"
        "Thesis status: UPDATED\n"
        + ("cover line with the prior thesis and the new rating\n" * 20)
    )
    assert len(stub) > 800
    assert analyst.report_save_gap(stub, "claude") == "report too short to save"
    assert analyst.report_save_gap(stub, "grok") == "report too short to save"


def test_full_note_without_munger_is_not_saved():
    body = (
        "# SECTION 3 — WHERE WE DIFFER FROM CONSENSUS\n\n"
        "# SECTION 4 — BUSINESS OVERVIEW\n\n"
        "# SECTION 5 — FINANCIAL DEEP DIVE\n\n"
        "# SECTION 6 — GROWTH ANALYSIS\n\n"
        "# SECTION 7 — VALUATION\n" + ("comps table line with figures\n" * 400)
    )
    assert len(body) > 8000
    assert analyst.report_save_gap(body, "grok") == "missing the Munger section"


def test_complete_note_can_be_saved():
    done = (
        "# SECTION 3 — WHERE WE DIFFER FROM CONSENSUS\n\n"
        "# SECTION 4 — BUSINESS OVERVIEW\n\n"
        "# SECTION 5 — FINANCIAL DEEP DIVE\n\n"
        "# SECTION 6 — GROWTH ANALYSIS\n\n"
        "# SECTION 7 — VALUATION\n" + ("comps table line with figures\n" * 400)
        + "\n# SECTION 8 — The Verdict\nbase case.\n"
        + "### 8.5.1 Circle of Competence\nInside the circle.\n"
        + "### 8.5.2 Invert\nIt loses money if leverage breaks.\n"
        + "### 8.5.3 Moat, Incentives & Two-Track Analysis\nThe moat is the license.\n"
        + "### 8.5.4 Latticework\nModels interact.\n"
        + "### 8.5.5 Psychology\nSocial proof.\n"
        + "### 8.5.6 Labels\nSIT-ON-YOUR-ASS.\n"
        + "### 8.5.7 What Munger Would Likely Do\n"
        + ("Pass. The price does not clear a margin of safety.\n" * 4)
    )
    assert analyst.report_save_gap(done, "claude") is None


def test_report_token_budgets_leave_room_for_the_munger_tail():
    src = (ROOT / "DGA_analyst.py").read_text(encoding="utf-8")
    assert 'GROK_REPORT_MAX_TOKENS") or "48000"' in src
    assert "min(max_out, 64000)" in src
    assert "grok_output_cap_rejected" in src
    assert "output cap" in src
    assert 'CLAUDE_REPORT_MAX_TOKENS") or "64000"' in src
    assert "short text with stop=max_tokens" in src
    assert "retrying with max_tokens=28000" in src
    assert "draft is only" in src


def test_grok_output_cap_rejection_reads_the_allowed_limit():
    assert analyst.grok_output_cap_rejected(
        RuntimeError("max_tokens must be at most 32768")
    ) == 32768
    assert analyst.grok_output_cap_rejected(
        RuntimeError("Field max_completion_tokens is invalid")
    ) == 0
    assert analyst.grok_output_cap_rejected(
        RuntimeError("This model's maximum context length is 500000 tokens")
    ) == 0
    assert analyst.grok_output_cap_rejected(RuntimeError("rate limit")) is None
    src = (ROOT / "DGA_analyst.py").read_text(encoding="utf-8")
    assert "max_completion_tokens" in src


def test_failed_engine_keeps_the_api_error():
    src = (ROOT / "api/server.py").read_text(encoding="utf-8")
    assert '_engine_errors' in src
    assert "fail_text" in src
    card = (ROOT / "web/gp-app/src/components/desk/AnalyzeCard.tsx").read_text(encoding="utf-8")
    assert "bar.label !== 'Failed'" in card


def test_job_status_exposes_engine_progress():
    src = (ROOT / "api/server.py").read_text(encoding="utf-8")
    assert "engine_progress: dict | None = None" in src
    assert "def _analyze_stage" in src
    assert "refusing incomplete" in src
    model = src.split("class JobStatus")[1].split("class PortfolioJobStatus")[0]
    assert "engine_progress" in model
    assert "providers" in model
