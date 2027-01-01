"""Settings Claude pin and GPT 6.3 Astra Analyze wiring."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_claude_pin_reads_both_railway_spellings():
    src = (ROOT / "DGA_analyst.py").read_text(encoding="utf-8")
    assert 'os.environ.get("CLAUDE_MODEL")' in src
    assert 'os.environ.get("claude_model")' in src
    assert "def _claude_pin_note" in src
    assert "claude-opus-5-5" in src
    settings = (ROOT / "web/gp-app/src/pages/settings/ModelsSection.tsx").read_text(
        encoding="utf-8"
    )
    assert "Claude model on the Claude card" in settings
    assert "claude-opus-5-5" in settings
    assert "claude-opus-5-6" in settings
    routing_at = settings.find("setRouting(r)")
    auto_at = settings.find("/api/automation/settings")
    assert routing_at != -1 and auto_at != -1 and routing_at < auto_at


def test_analyze_uses_astra_instead_of_kimi():
    card = (ROOT / "web/gp-app/src/components/desk/AnalyzeCard.tsx").read_text(
        encoding="utf-8"
    )
    assert "GPT-Astra" in card
    assert "id: 'kimi'" not in card
    assert "['claude', 'grok', 'astra', 'deepseek']" in card
    analyst = (ROOT / "DGA_analyst.py").read_text(encoding="utf-8")
    assert 'ASTRA_MODEL' in analyst
    assert "gpt-6.3-astra" in analyst
    assert "https://platform.openai.com/usage" in analyst
    assert '"astra"' in analyst
    server = (ROOT / "api/server.py").read_text(encoding="utf-8")
    assert 'allowed = ("grok", "claude", "deepseek", "astra", "local", "both")' in server
    assert "report_md_astra" in server
    assert 'WEB_BUILD_VERSION = "ui913-20270101-analyze-disclaimer"' in server
