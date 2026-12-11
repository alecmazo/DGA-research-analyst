"""Local targets are a Morgan Stanley base case. Bull and bear sit around it."""

from api.domains.local_finance_llm import LOCAL_NOTE_SYSTEM
from api.domains.local_value import (
    apply_local_value,
    reconcile_rating,
    risk_reward,
    valuation_block,
)


def _history():
    return [(2021, 8e8), (2022, 8.6e8), (2023, 9.2e8), (2024, 9.6e8), (2025, 1e9)]


def test_the_base_dcf_can_sit_below_the_price():
    fair = risk_reward({
        "price": 70,
        "revenue": 1e9,
        "free_cash_flow": 2.2e8,
        "shares": 1e8,
        "cash": 4e7,
        "debt": 8e7,
        "eps": 1.8,
        "history": _history(),
    })
    assert fair["method"] == "dcf"
    assert fair["price"] < 40
    assert fair["upside_pct"] < 0
    assert fair["bull"] > fair["price"]
    assert fair["bear"] < fair["price"]
    assert "Base DCF" in fair["basis"]
    assert "WACC" in fair["basis"]
    view = apply_local_value({"rating": "Buy", "price_target": 55, "upside_pct": 40}, fair)
    assert view["rating"] == "Hold"
    assert view["price_target"] == fair["price"]
    assert view["bull_price"] == fair["bull"]
    assert view["bear_price"] == fair["bear"]


def test_thin_free_cash_flow_uses_year_ahead_earnings():
    fair = risk_reward({
        "price": 80,
        "revenue": 1e9,
        "free_cash_flow": 2e7,
        "eps": 2,
        "shares": 1e8,
        "cash": 1e7,
        "debt": 1e7,
        "history": _history(),
    })
    assert fair["method"] == "earnings"
    assert fair["price"] < 80
    assert "year-ahead earnings" in fair["basis"]
    assert fair["bull"] > fair["bear"]


def test_a_missing_price_does_not_invent_a_target():
    assert risk_reward({"revenue": 100, "free_cash_flow": 20, "shares": 10}) is None
    kept = apply_local_value({"rating": "Buy", "price_target": 10, "upside_pct": 25}, None)
    assert kept["price_target"] == 10
    assert reconcile_rating("Strong Buy", 2) == "Hold"


def test_negative_free_cash_flow_without_earnings_stays_unset():
    assert risk_reward({
        "price": 20,
        "revenue": 1e8,
        "free_cash_flow": -3e7,
        "shares": 1e7,
        "cash": 5e6,
        "debt": 5e6,
        "history": _history(),
    }) is None


def test_a_bank_is_valued_on_book_and_roe_not_free_cash_flow():
    fair = risk_reward({
        "price": 110,
        "revenue": 1.6e11,
        "free_cash_flow": 2e10,
        "net_income": 1.4e10,
        "equity": 2.12e11,
        "operating_income": 4e10,
        "shares": 1.9e9,
        "eps": 7,
        "cash": 1e10,
        "debt": 4e11,
        "bank": True,
        "history": _history(),
        "equity_history": [(2022, 2.0e11), (2023, 2.05e11), (2024, 2.08e11), (2025, 2.12e11)],
    })
    assert fair["method"] == "bank"
    assert fair["price"] < 110
    assert "Free cash flow is not used" in fair["basis"]
    assert "ROE" in fair["basis"]
    assert "Efficiency ratio" in fair["basis"]
    assert fair["bull"] > fair["price"] > fair["bear"]


def test_the_local_prompt_copies_the_base_case_dcf():
    assert "FAIR_VALUE" in LOCAL_NOTE_SYSTEM
    assert "Do not raise FAIR_VALUE" in LOCAL_NOTE_SYSTEM
    assert "This section is the model in the VALUATION block" in LOCAL_NOTE_SYSTEM
    assert "A bank is never valued" in LOCAL_NOTE_SYSTEM
    assert "Do not average the three prices" in LOCAL_NOTE_SYSTEM
    block = valuation_block({
        "price": 80.0,
        "bull": 110.0,
        "bear": 50.0,
        "method": "dcf",
        "basis": "Base DCF.",
        "upside_pct": -20,
    })
    assert "FAIR_VALUE: 80.0" in block
    assert "BULL: 110.0" in block
    assert "BEAR: 50.0" in block
    assert "Do not raise FAIR_VALUE" in block
    assert "CURRENT_PRICE" in valuation_block(None)
