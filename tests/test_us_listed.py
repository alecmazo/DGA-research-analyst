"""Menu runs keep companies listed on a US exchange."""
import issuer_profile as ip


def test_sec_exchange_keeps_a_us_listing():
    index = {
        "AAPL": {"exchange": "Nasdaq"},
        "TSM": {"exchange": "NYSE"},
        "BRK-B": {"exchange": "NYSE"},
        "AIBRF": {"exchange": "OTC"},
        "BLANK": {"exchange": ""},
    }
    kept, skipped = ip.partition_us_listed(
        ["aapl", "TSM", "AIBRF", "AAVMY", "2330.TW", "BRK-B", "AAPL", "BLANK"],
        index,
    )
    assert kept == ["AAPL", "TSM", "BRK-B"]
    assert skipped == ["AIBRF", "AAVMY", "2330.TW", "BLANK"]


def test_missing_exchange_file_still_drops_an_obvious_foreign_symbol():
    kept, skipped = ip.partition_us_listed(
        ["AAPL", "AAVMY", "BRK.B", "SHEL.L"],
        {},
        index_ok=False,
    )
    assert kept == ["AAPL", "BRK.B"]
    assert skipped == ["AAVMY", "SHEL.L"]
