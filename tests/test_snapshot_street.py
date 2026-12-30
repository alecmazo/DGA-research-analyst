"""Stock snapshot keeps the existing card and adds the Street graphic."""
from pathlib import Path

import market_data as md

ROOT = Path(__file__).resolve().parents[1]


def test_street_from_quote_summary_maps_buy_hold_sell():
    out = md.street_from_quote_summary({
        "financialData": {
            "targetMeanPrice": {"raw": 8.7115},
            "targetHighPrice": {"raw": 12.65},
            "targetLowPrice": {"raw": 4.2},
            "numberOfAnalystOpinions": {"raw": 20},
            "recommendationKey": "hold",
        },
        "recommendationTrend": {
            "trend": [{
                "period": "0m",
                "strongBuy": 3,
                "buy": 3,
                "hold": 13,
                "sell": 4,
                "strongSell": 3,
            }],
        },
        "upgradeDowngradeHistory": {
            "history": [{
                "epochGradeDate": 1794323545,
                "firm": "Wells Fargo",
                "toGrade": "Underweight",
                "fromGrade": "Underweight",
                "action": "main",
                "currentPriceTarget": 8.0,
                "priorPriceTarget": 7.0,
            }],
        },
    })
    assert out["buy"] == 6
    assert out["hold"] == 13
    assert out["sell"] == 7
    assert out["ratings"] == 26
    assert out["consensus"] == "Hold"
    assert out["target_mean"] == 8.7115
    assert out["target_high"] == 12.65
    assert out["target_low"] == 4.2
    assert out["target_analysts"] == 20
    assert out["actions"][0]["firm"] == "Wells Fargo"
    assert out["actions"][0]["action"] == "Reiterated"
    assert out["actions"][0]["target"] == 8.0
    zero = md.street_from_quote_summary({
        "financialData": {"targetMeanPrice": {"raw": 10}},
        "upgradeDowngradeHistory": {
            "history": [{
                "epochGradeDate": 1794323545,
                "firm": "JP Morgan",
                "toGrade": "Neutral",
                "action": "up",
                "currentPriceTarget": 9.0,
                "priorPriceTarget": 0,
            }],
        },
    })
    assert zero["actions"][0]["prior_target"] is None
    assert zero["actions"][0]["target"] == 9.0


def test_street_from_quote_summary_empty_is_blank():
    assert md.street_from_quote_summary({}) == {}
    assert md.street_from_quote_summary(None) == {}


def test_monthly_closes_keeps_last_print_of_each_month():
    rows = md.monthly_closes([
        ("2025-12-02", 10),
        ("2025-12-31", 11),
        {"date": "2026-01-15", "close": 12},
        {"d": "2026-01-30", "c": 13},
    ])
    assert rows == [
        {"d": "2025-12-31", "c": 11.0},
        {"d": "2026-01-30", "c": 13.0},
    ]


def test_stock_info_attaches_street_and_history():
    src = (ROOT / "api/server.py").read_text(encoding="utf-8")
    start = src.index("def get_stock_info")
    body = src[start:src.index("\ndef ", start + 1)]
    helper = src[src.index("def _attach_stock_street"):src.index("def get_stock_info")]
    assert "_attach_stock_street" in body
    assert "yahoo_street_dashboard" in helper
    assert "monthly_closes" in helper or "monthly_closes" in body
    assert 'out["history"]' in body or 'out["history"]' in helper


def test_snapshot_keeps_existing_sections_and_adds_graphic():
    peek = (ROOT / "web/gp-app/src/components/layout/StockPeek.tsx").read_text(encoding="utf-8")
    css = (ROOT / "web/gp-app/src/components/layout/StockPeek.module.css").read_text(encoding="utf-8")
    assert "StreetDashboard" in peek
    assert "Analyst Ratings" in peek
    assert "Stock 12 Month Forecast" in peek
    assert "Highest Price Target" in peek
    assert "52-week range" in peek
    assert 'title="Market"' in peek
    assert 'title="Capital"' in peek
    assert "Run analysis" in peek
    assert "min(860px, 96vw)" in css
    assert "min(440px, 94vw)" not in css
