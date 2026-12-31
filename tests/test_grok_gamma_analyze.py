"""Grok + Gamma analyze must not die on an unbounded live-search call."""
import time
from pathlib import Path

from DGA_analyst import _bounded_call, looks_like_unfinished_report

ROOT = Path(__file__).resolve().parents[1]


def test_bounded_call_returns_instead_of_hanging():
    t0 = time.time()
    val, err = _bounded_call(lambda: time.sleep(5), 0.3)
    elapsed = time.time() - t0
    assert val is None
    assert isinstance(err, TimeoutError)
    assert elapsed < 2.0


def test_adbe_preamble_is_not_a_report():
    stub = (
        "I will pull the last 90 days of ADBE news, M&A, and earnings "
        "before writing the report, then lock every financial table to "
        "the verified SEC block."
    )
    assert looks_like_unfinished_report(stub)
    assert not looks_like_unfinished_report(
        "## Investment thesis\n\nAdobe is a hold.\n\n## Price target\n\n$400\n" * 20
    )


def test_fresh_store_skips_live_sec():
    src = (ROOT / "DGA_analyst.py").read_text(encoding="utf-8")
    impl = src.split("def _analyze_ticker_impl")[1].split("def run_portfolio_summary")[0]
    assert "ANALYZE_STORE_FRESH_DAYS" in impl
    assert "_need_sec = not _store_ok" in impl
    assert "skipped live SEC" in impl


def test_equity_report_does_not_use_live_search():
    src = (ROOT / "DGA_analyst.py").read_text(encoding="utf-8")
    impl = src.split("def _analyze_ticker_impl")[1].split("def run_portfolio_summary")[0]
    assert "_live = False" in impl
    grok = src.split("def call_grok")[1].split("def call_claude")[0]
    assert 'GROK_REPORT_EFFORT' in src
    assert 'get_grok_report_effort()' in grok
    assert '"reasoning_effort": effort' in grok
    assert "max_completion_tokens" in grok
    assert 'cap_box["max_out"]' in grok
    assert "get_grok_report_effort()" in grok
    assert 'or "low"' not in grok
    assert "max_retries=0" in grok or "max_retries=0" in src
    assert "stream=True" in grok


def test_grok_47_bill_uses_list_price():
    import DGA_analyst as analyst
    # Under 200k tokens: $2 in / $6 out. 100k in + 10k out = $0.26.
    assert abs(analyst.estimate_grok_cost("grok-4.7", 100_000, 10_000) - 0.26) < 1e-9
    # Cached input is $0.50, not $2.
    assert abs(analyst.estimate_grok_cost(
        "grok-4.7", 100_000, 0, cached_input_tokens=100_000) - 0.05) < 1e-9
    # 200k prompt tokens and above are billed at twice the list rate.
    assert abs(analyst.estimate_grok_cost("grok-4.7", 200_000, 0) - 0.80) < 1e-9
    assert analyst.estimate_grok_cost("grok-4.7", 1_000_000, 1_000_000) == 16.0
    label = analyst.format_analyze_cost({
        "input_tokens": 71188, "output_tokens": 18402, "cost_usd": 0.2528,
    })
    assert label == "71,188 in · 18,402 out · $0.25"
    src = (ROOT / "DGA_analyst.py").read_text(encoding="utf-8")
    grok = src.split("def call_grok")[1].split("def call_claude")[0]
    assert "include_usage" in grok
    impl = src.split("def _analyze_ticker_impl")[1].split("def run_portfolio_summary")[0]
    assert impl.count("usage_capture=_bill") >= 3


def test_cutoff_report_is_not_complete():
    import DGA_analyst as analyst
    body = (
        "# SECTION 3 — WHERE WE DIFFER FROM CONSENSUS\n\n"
        "# SECTION 4 — BUSINESS OVERVIEW\n\n"
        "# SECTION 5 — FINANCIAL DEEP DIVE\n\n"
        "# SECTION 6 — GROWTH ANALYSIS\n\n"
        "# SECTION 7 — VALUATION\n" + ("comps table line\n" * 80)
    )
    assert analyst.report_tail_gap(body, "grok") == "missing the Munger section"
    partial = (
        body
        + "\n# SECTION 8 — The Verdict\nbase case.\n"
        + "### 8.5.1 Circle of Competence\nInside the circle.\n"
        + "### 8.5.2 Invert\nIt loses money if leverage breaks.\n"
        + "### 8.5.3 Moat, Incentives & Two-Track Analysis\n"
        + "The moat is the license. Incentives are mixed.\n"
    )
    gap = analyst.report_tail_gap(partial, "grok")
    assert gap is not None and "8.5.4" in gap and "8.5.7" in gap
    done = partial + (
        "### 8.5.4 Latticework\nModels interact.\n"
        "### 8.5.5 Psychology\nSocial proof.\n"
        "### 8.5.6 Labels\nSIT-ON-YOUR-ASS.\n"
        "### 8.5.7 What Munger Would Likely Do\n"
        + ("Pass. The price does not clear a margin of safety.\n" * 4)
    )
    assert analyst.report_tail_gap(done, "grok") is None
    assert analyst.report_tail_gap(body, "claude") == "missing the Munger section"
    assert analyst.report_tail_gap(done, "claude") is None
    jumped = (
        "# SECTION 1 — INVESTMENT SUMMARY\n\nThesis.\n\n"
        "# SECTION 2 — RECENT DEVELOPMENTS\n\n"
        + ("Headline.\n" * 40)
        + "\n# SECTION 8 — RISK-REWARD FRAMEWORK\nBase case.\n"
        + done.split("# SECTION 8", 1)[1]
    )
    assert analyst.report_tail_gap(jumped, "claude") == "missing sections 3–7"
    plan = analyst.continuation_plan(jumped, "claude")
    assert plan["mode"] == "splice"
    assert plan["sections"] == ["3", "4", "5", "6", "7"]
    filled = analyst.splice_before_section(
        jumped,
        "# SECTION 3 — WHERE WE DIFFER FROM CONSENSUS\nDebate.\n"
        "# SECTION 4 — BUSINESS OVERVIEW\nOverview.\n"
        "# SECTION 5 — FINANCIAL DEEP DIVE\nTables.\n"
        "# SECTION 6 — GROWTH ANALYSIS\nGrowth.\n"
        "# SECTION 7 — VALUATION\nDCF.\n"
        "# SECTION 8 — should not be duplicated\n",
    )
    assert filled.index("SECTION 5") < filled.index("SECTION 8 — RISK-REWARD")
    assert filled.count("SECTION 8 — RISK-REWARD") == 1
    early = "# SECTION 2 — RECENT DEVELOPMENTS\n" + ("Headline.\n" * 90)
    early_plan = analyst.continuation_plan(early, "claude")
    assert early_plan["mode"] == "append"
    assert early_plan["sections"][0] == "3"
    assert "8" not in early_plan["sections"]


def test_engine_prompts_match_the_model():
    """Grok is not told it is 4.20. Claude is not told to run Grok's search."""
    import DGA_analyst as analyst
    from api.domains.local_finance_llm import LOCAL_NOTE_SYSTEM, munger_section_instructions

    desk = (ROOT / "stocks" / "dga_system_prompt.txt").read_text(encoding="utf-8")
    assert "Grok 4.20" not in desk
    assert "You are Grok" not in desk
    assert "web_search" not in desk
    assert "x_search" not in desk
    assert "SECTION 8.5" in desk
    assert "holders table" in desk.lower() or "holders" in desk.lower()

    grok_news = analyst.engine_news_addendum("grok")
    claude_news = analyst.engine_news_addendum("claude")
    assert "does not attach those tools" in grok_news
    assert "do not say you will search" in grok_news.lower()
    assert "does not have web search" in claude_news
    assert "web_search" not in claude_news
    assert "x_search" not in claude_news

    munger = analyst.build_munger_system_appendix()
    assert "GROK ONLY" not in munger
    assert "Claude reports skip" not in munger
    assert "8.5.1" in munger and "8.5.7" in munger
    assert "MUNGER CORE CONTEXT" not in munger
    assert len(munger) < 8000

    local_munger = munger_section_instructions(standalone=True)
    assert "already written" in local_munger
    assert "8.5.7" in local_munger
    assert "Do not write a Munger section" in LOCAL_NOTE_SYSTEM
    assert "holders" in LOCAL_NOTE_SYSTEM.lower()
    assert "You are Grok" not in LOCAL_NOTE_SYSTEM

    block = analyst.format_catalyst_headlines_block("AAPL", [], days=90)
    assert "MANDATORY SEARCHES" not in block
    assert "no headlines were attached" in block
    filled = analyst.format_catalyst_headlines_block(
        "AAPL",
        [{"title": "Apple buys a studio", "published_at": "2026-09-01", "publisher": "Yahoo", "url": "https://example.test"}],
        days=90,
    )
    assert "web_search" not in filled
    assert "Apple buys a studio" in filled


def test_failed_analyze_files_an_auto_ticket():
    src = (ROOT / "api" / "server.py").read_text(encoding="utf-8")
    assert "def _analyze_auto_ticket" in src
    assert "clear_analyze_auto_log" in src
    tickets = (ROOT / "api" / "domains" / "support_tickets.py").read_text(encoding="utf-8")
    clear = tickets.split("def clear_analyze_auto_log")[1].split("def ")[0]
    assert "provider" in clear
    assert "context_json->>'provider'" in clear
    assert "file_analyze_auto_log" in src
    tickets = (ROOT / "api" / "domains" / "support_tickets.py").read_text(encoding="utf-8")
    assert "AUTO_ANALYZE_" in tickets
    assert "auto_analyze" in tickets


def test_analyze_does_not_blame_gamma_for_llm_timeout():
    src = (ROOT / "DGA_analyst.py").read_text(encoding="utf-8")
    hb = src.split("def call_llm_with_heartbeat")[1].split("def extract_thesis_snippet")[0]
    assert "disable Gamma" not in hb
    assert "idle_cap" in hb
    assert "grok_still_working" in hb
    assert "never started" not in hb
    assert "thought for" not in src.split("def call_llm_with_heartbeat")[1].split("def extract_thesis_snippet")[0]
    grok = src.split("def call_grok")[1].split("def call_claude")[0]
    assert "GROK_LIVE_SEARCH_TIMEOUT_S" in grok
    assert "_bounded_call" in grok
    gamma = src.split("def _gamma_generate")[1].split("def analyze_ticker")[0]
    assert '"folderIds"' not in gamma
    assert 'payload["folderIds"]' not in gamma
    assert 'payload["folderId"] = GAMMA_FOLDER_ID' in gamma


def test_grok_long_think_is_not_a_failed_report():
    import DGA_analyst as analyst

    class Delta:
        def __init__(self, content="", reasoning=""):
            self.content = content
            self.reasoning_content = reasoning

    content, reasoning = analyst.grok_delta_parts(Delta("", "checking the 10-Q"))
    assert content == ""
    assert reasoning == "checking the 10-Q"
    content, reasoning = analyst.grok_delta_parts(Delta("Intel is a hold."))
    assert content == "Intel is a hold."
    assert reasoning == ""
    # 480s of thinking, a reasoning pulse a second ago: keep waiting.
    assert analyst.grok_still_working(480, 0, 1, 480, 1080) is True
    # No pulse and no words for the whole cap: stop, but that is not the 480s wall.
    assert analyst.grok_still_working(480, 0, 480, 480, 1080) is True
    assert analyst.grok_still_working(1080, 0, 1080, 1080, 1080) is False
    # Words arriving: a live write does not stop.
    assert analyst.grok_still_working(200, 5000, 1, 5, 1080) is True
    # Report words paused, but reasoning pulsed a second ago: still writing.
    assert analyst.grok_still_working(200, 5000, 1, 130, 1080) is True
    # No new words and no reasoning pulse: the stream is done.
    assert analyst.grok_still_working(200, 5000, 130, 130, 1080) is False


def test_headlines_sort_newest_first():
    import DGA_analyst as analyst
    rows = [
        {"title": "MGM announces a merger", "published_at": "2026-09-24"},
        {"title": "MGM reports quarterly results", "published_at": "2026-10-28"},
        {"title": "MGM conference", "published_at": None},
    ]
    rows.sort(key=analyst._catalyst_headline_rank, reverse=True)
    assert rows[0]["published_at"] == "2026-10-28"
    assert rows[1]["published_at"] == "2026-09-24"
    assert rows[2]["published_at"] is None
    same_day = [
        {"title": "MGM to acquire a resort", "published_at": "2026-10-28"},
        {"title": "MGM traffic update", "published_at": "2026-10-28"},
    ]
    same_day.sort(key=analyst._catalyst_headline_rank, reverse=True)
    assert "acqui" in same_day[0]["title"]


def test_rerun_does_not_copy_the_prior_report_body():
    import DGA_analyst as analyst
    block = analyst.format_prior_thesis_block({
        "provider": "grok",
        "generated_hint": "2026-09-24",
        "rating": "Hold",
        "price_target": 40.0,
        "upside_pct": 5.0,
        "thesis": "Casinos are steady.",
        "report_excerpt": "Current Price: $28.10\n[HIGH] 2026-09-24 — old news",
    })
    assert "Prior report excerpt" not in block
    assert "2026-09-24 — old news" not in block
    assert "$28.10" not in block
    assert "CURRENT_PRICE" in block
    assert "FREE CATALYST HEADLINES" in block


def test_cover_price_is_replaced_with_the_live_last():
    import DGA_analyst as analyst
    src = (
        "**DGA CAPITAL RESEARCH** | **June 08, 2026**\n"
        "| **Current Price:** $28.10 (as of 2026-09-24) | 52-Week Range: $22–$45 |\n"
        "| **12-Month Price Target:** $40.00 | Implied Return: +42.3% |\n"
    )
    out = analyst.stamp_live_cover_price(src, 33.5, "2026-10-28")
    assert "$33.50" in out
    assert "as of 2026-10-28" in out
    assert "$28.10" not in out
    assert "+19.4%" in out
    assert "October 28, 2026" in out
    assert "June 08, 2026" not in out


def test_reading_a_saved_note_keeps_the_filed_price():
    import DGA_analyst as analyst
    src = (
        "**DGA CAPITAL RESEARCH** | May 22, 2026\n\n"
        "**12-Month Price Target:** $1,050 | Implied Return: +18.3%\n"
        "**Current Price:** $887.51 (as of 2026-05-22) | 52-Week Range: $336.24–$931.35\n\n"
        "We rate Caterpillar **BUY** with a 12-month price target of $1,050, "
        "representing 18.3% upside from the current $887.51 level.\n"
    )
    out = analyst.refresh_displayed_cover_price(src, 563.25, "2026-12-08")
    assert out == src
    assert "May 22, 2026" in out
    assert "$887.51" in out
    assert "as of 2026-05-22" in out
    assert "$563.25" not in out


def test_quote_endpoint_does_not_prefer_a_multi_day_store_price():
    src = (ROOT / "api/server.py").read_text(encoding="utf-8")
    fn = src.split("def get_quote(", 1)[1].split("\n# ── SPY YTD", 1)[0]
    assert "max_age_s=5 * 86400" not in fn
    assert fn.find("max_age_s=90") < fn.find("get_quotes")
    assert fn.find("get_quotes") < fn.find("max_age_s=4 * 86400")
    report = src.split("def get_report(", 1)[1].split("\ndef _iso(", 1)[0]
    assert "refresh_displayed_cover_price" not in report
    assert "The cover price stays the price from the day the note was written." in report
    page = (ROOT / "web/gp-app/src/pages/ReportPage.tsx").read_text(encoding="utf-8")
    modal = (ROOT / "web/gp-app/src/components/desk/ReportModal.tsx").read_text(encoding="utf-8")
    dash = (ROOT / "web/gp-app/src/pages/financials/CompanyDashboard.tsx").read_text(encoding="utf-8")
    assert "filedCoverPrice" in page
    assert "filedCoverPrice" in modal
    assert "Report Price" in page
    assert "Report Price" in modal
    assert "stampCoverPrice" not in page
    assert "stampCoverPrice" not in modal
    assert "reportPrice={reportPrice}" in page
    assert "Live upside" in dash
    assert "lbl=\"EBITDA\"" in dash
    assert "known?.price == null" not in page
    assert "known?.price == null" not in modal


def test_copied_cover_is_the_prior_run():
    import DGA_analyst as analyst
    prior = {"asof": "2026-06-08", "current_price": 110.27}
    copied = "**Current Price:** $110.27 (as of 2026-06-08)\n"
    fresh = "**Current Price:** $65.76 (as of 2026-10-30)\n"
    assert analyst.report_repeats_prior(copied, prior, today="2026-10-31")
    assert not analyst.report_repeats_prior(fresh, prior, today="2026-10-31")
    assert not analyst.report_repeats_prior(copied, prior, today="2026-06-08")


def test_prior_block_keeps_the_target_and_drops_the_old_last():
    import DGA_analyst as analyst
    block = analyst.format_prior_thesis_block({
        "provider": "grok",
        "generated_hint": "2026-06-08",
        "rating": "Buy",
        "price_target": 145.0,
        "upside_pct": 31.5,
        "current_price": 110.27,
        "thesis": "Upside from the current $110.27 level after the June order.",
    })
    assert "$145.00" in block
    assert "Buy" in block
    assert "$110.27" not in block
    assert "the prior market price" in block
    assert "prior report body is not attached" in block
    assert "report_repeats_prior" in (ROOT / "DGA_analyst.py").read_text(encoding="utf-8")
    server = (ROOT / "api/server.py").read_text(encoding="utf-8")
    assert "refusing cached report file" in server


def test_newer_edgar_period_forces_a_filing_pull():
    import DGA_analyst as analyst
    assert analyst.edgar_period_is_newer("2026-06-30", "2026-09-30")
    assert not analyst.edgar_period_is_newer("2026-09-30", "2026-09-30")
    assert not analyst.edgar_period_is_newer("2026-09-30", None)
    src = (ROOT / "DGA_analyst.py").read_text(encoding="utf-8")
    impl = src.split("def _analyze_ticker_impl")[1].split("def run_portfolio_summary")[0]
    assert "latest_edgar_period" in impl
    assert "cached user_msg is stale" in impl
    assert "stamp_live_cover_price" in impl
    snap = src.split("def fetch_market_snapshot")[1].split("def _attach_pct_change")[0]
    assert "_yahoo_chart_quote" in snap
    assert "get_quotes" not in snap
    server = (ROOT / "api/server.py").read_text(encoding="utf-8")
    assert '"commit_message"' in server
    assert "RAILWAY_GIT_COMMIT_MESSAGE" in server


def test_a_new_report_names_the_old_report_price():
    import DGA_analyst as analyst
    text = analyst.what_changed_section(
        {"rating": "Buy", "price_target": 545, "current_price": 380, "asof": "2026-05-18"},
        {"rating": "Buy", "price_target": 545, "current_price": 424.8},
        "The thesis is unchanged.",
    )
    assert "Report price: $380.00 → $424.80" in text
    src = (ROOT / "DGA_analyst.py").read_text(encoding="utf-8")
    assert "for _pass in (1, 2, 3)" in src
    assert "SECTION 8.5 is not finished" in src
    assert "### 8.5.7 must say buy, pass, or too-hard" in src
    server = (ROOT / "api/server.py").read_text(encoding="utf-8")
    assert '"current_price": {"from": _f(prior.get("current_price"))' in server


def test_annual_ebitda_needs_four_quarters():
    import ast
    from datetime import date
    src = (ROOT / "api/domains/_financials_body.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    names = {"_dash_f", "_dash_ebitda_of", "_annual_ebitda_from_quarters"}
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    ns: dict = {}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "fin", "exec"), ns)
    annual = [{"period_end": date(2026, 6, 30)}]
    quarters = [
        {"period_end": date(2025, 9, 30), "ebitda": 45e9},
        {"period_end": date(2025, 12, 31), "ebitda": 46e9},
        {"period_end": date(2026, 3, 31), "ebitda": None, "operating_income": 38e9},
        {"period_end": date(2026, 6, 30), "ebitda": 51e9},
    ]
    assert ns["_annual_ebitda_from_quarters"](annual, quarters) == {}
    quarters[2]["dep_amort"] = 8e9
    filled = ns["_annual_ebitda_from_quarters"](annual, quarters)
    assert filled[date(2026, 6, 30)] == 45e9 + 46e9 + (38e9 + 8e9) + 51e9
