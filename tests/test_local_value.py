"""Local targets come from peer multiples. A rich name is not a buy."""

from api.domains.local_finance_llm import LOCAL_NOTE_SYSTEM
from api.domains.local_value import (
    apply_local_value,
    peer_value,
    reconcile_rating,
    valuation_block,
)


def _peer(ticker, pe=None, ev=None):
    return {"ticker": ticker, "pe": pe, "ev_ebitda": ev, "price": 100}


def test_a_rich_multiple_is_a_lower_target():
    subject = _peer("TSLA", pe=120, ev=None)
    subject["price"] = 300
    peers = [_peer("GM", pe=12), _peer("F", pe=8), _peer("TM", pe=10)]
    fair = peer_value(subject, peers)
    assert fair["upside_pct"] == -20.0
    assert fair["price"] == 240.0
    assert fair["method"] == "rich"
    view = apply_local_value({"rating": "Buy", "price_target": 450, "upside_pct": 50}, fair)
    assert view["rating"] == "Hold"
    assert view["price_target"] == 240.0


def test_a_cheap_multiple_is_capped_and_a_peak_multiple_is_not_a_bargain():
    subject = _peer("NXPI", pe=20)
    subject["price"] = 100
    peers = [_peer(f"P{i}", pe=pe) for i, pe in enumerate((28, 30, 32, 34))]
    fair = peer_value(subject, peers)
    assert fair["upside_pct"] == 30.0
    assert fair["price"] == 130.0
    peak = _peer("MU", pe=9)
    peak["price"] = 100
    wide = [_peer(f"P{i}", pe=pe) for i, pe in enumerate((30, 32, 34, 40))]
    assert peer_value(peak, wide)["upside_pct"] == 0.0
    assert "peak" in peer_value(peak, wide)["basis"].lower()


def test_methods_that_disagree_do_not_pick_the_bullish_one():
    subject = _peer("ORCL", pe=20, ev=8)
    subject["price"] = 50
    peers = [
        _peer("A", pe=24, ev=6),
        _peer("B", pe=24, ev=6),
        _peer("C", pe=24, ev=6),
        _peer("D", pe=24, ev=6),
    ]
    # P/E says slightly cheap. EV/EBITDA 8 vs 6 says rich. They disagree.
    fair = peer_value(subject, peers)
    assert fair["upside_pct"] == 0.0
    assert fair["price"] == 50.0


def test_no_price_does_not_invent_a_target():
    assert peer_value({"ticker": "X", "pe": 10}, []) is None
    kept = apply_local_value({"rating": "Buy", "price_target": 10, "upside_pct": 25}, None)
    assert kept["price_target"] == 10
    assert reconcile_rating("Strong Buy", 2) == "Hold"


def test_the_local_prompt_requires_the_fair_value():
    assert "FAIR_VALUE" in LOCAL_NOTE_SYSTEM
    assert "Do not raise FAIR_VALUE" in LOCAL_NOTE_SYSTEM
    block = valuation_block({"price": 80.0, "basis": "P/E 30.0x vs peers 20.0x", "upside_pct": -20})
    assert "FAIR_VALUE: 80.0" in block
    assert "negative" in block
    assert "CURRENT_PRICE" in valuation_block(None)
