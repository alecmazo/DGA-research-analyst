"""Grok Analyze must hand the OpenAI SDK a timeout class it accepts."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_grok_client_does_not_pass_httpx_timeout():
    src = (ROOT / "DGA_analyst.py").read_text(encoding="utf-8")
    assert "def openai_http_timeout" in src
    assert "import httpx2" in src
    client = src.split("def _client():", 1)[1].split("\ndef ", 1)[0]
    provider = src.split("def _provider_client", 1)[1].split("\ndef ", 1)[0]
    assert "openai_http_timeout" in client
    assert "openai_http_timeout" in provider
    assert "httpx.Timeout" not in client
    assert "httpx.Timeout" not in provider


def test_openai_sdk_accepts_the_grok_timeout():
    import DGA_analyst as analyst

    timeout = analyst.openai_http_timeout(300.0, connect=15.0, write=30.0, read=180.0)
    try:
        import httpx2
    except ImportError:
        assert isinstance(timeout, float)
        return
    assert isinstance(timeout, httpx2.Timeout)
    try:
        from openai import OpenAI
    except ImportError:
        return
    client = OpenAI(api_key="test", timeout=timeout)
    assert client is not None
