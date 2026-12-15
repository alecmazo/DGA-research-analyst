"""Dropbox identity is account_id. The same email is not the same account."""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dropbox_identity import (  # noqa: E402
    DropboxAccountError,
    DropboxAccountMismatch,
    account_id_of,
    require_account,
    same_account,
)


class _Account:
    def __init__(self, account_id: str, email: str, uid: str = "") -> None:
        self.account_id = account_id
        self._email = email
        self.uid = uid

    @property
    def email(self):
        raise AssertionError("email must not be read")


def test_account_id_ignores_email_and_uid():
    shared = "owner@example.com"
    first = {"account_id": "dbid:AAA", "uid": "1", "email": shared}
    second = {"account_id": "dbid:BBB", "uid": "2", "email": shared}
    assert account_id_of(first) == "dbid:AAA"
    assert account_id_of(second) == "dbid:BBB"
    assert not same_account(first, second)
    assert account_id_of({"email": shared, "uid": "9"}) == ""
    assert account_id_of(_Account("dbid:AAA", shared)) == "dbid:AAA"


def test_same_email_maps_to_different_records():
    """Two OAuth token responses with one email stay separate records."""
    shared = "owner@example.com"
    responses = (
        {"account_id": "dbid:AAA", "uid": "1", "email": shared, "refresh_token": "ra"},
        {"account_id": "dbid:BBB", "uid": "2", "email": shared, "refresh_token": "rb"},
    )
    store: dict[str, dict] = {}
    for resp in responses:
        store[account_id_of(resp)] = {"refresh_token": resp["refresh_token"]}
    assert list(store) == ["dbid:AAA", "dbid:BBB"]
    assert store["dbid:AAA"]["refresh_token"] != store["dbid:BBB"]["refresh_token"]
    with pytest.raises(DropboxAccountError):
        require_account({"email": shared, "uid": "1"})


def test_pin_rejects_the_other_account_with_the_same_email():
    pinned = _Account("dbid:AAA", "owner@example.com")
    other = _Account("dbid:BBB", "owner@example.com")
    assert require_account(pinned, expected="dbid:AAA") == "dbid:AAA"
    assert require_account(other, expected="") == "dbid:BBB"
    with pytest.raises(DropboxAccountMismatch) as raised:
        require_account(other, expected="dbid:AAA")
    assert raised.value.got == "dbid:BBB"
    assert raised.value.expected == "dbid:AAA"
    assert "owner@example.com" not in str(raised.value)


def test_client_caches_account_id_and_refuses_a_mismatch(monkeypatch):
    import DGA_analyst as analyst

    previous = dict(analyst._DROPBOX_CLIENT_CACHE)
    seen: dict = {}

    class FakeDropbox:
        def __init__(self, **kwargs):
            seen["kwargs"] = kwargs

        def users_get_current_account(self):
            return _Account(seen["account_id"], "owner@example.com", uid="99")

    fake_mod = types.ModuleType("dropbox")
    fake_mod.Dropbox = FakeDropbox
    monkeypatch.setitem(sys.modules, "dropbox", fake_mod)
    monkeypatch.setenv("DROPBOX_APP_KEY", "app-key")
    monkeypatch.setenv("DROPBOX_APP_SECRET", "app-secret")
    monkeypatch.setenv("DROPBOX_REFRESH_TOKEN", "refresh-token")
    monkeypatch.delenv("DROPBOX_ACCOUNT_ID", raising=False)

    try:
        analyst._DROPBOX_CLIENT_CACHE["client"] = None
        analyst._DROPBOX_CLIENT_CACHE["account_id"] = None
        seen["account_id"] = "dbid:AAA"
        client = analyst._dropbox_client()
        assert client is not None
        assert analyst._DROPBOX_CLIENT_CACHE["account_id"] == "dbid:AAA"
        assert seen["kwargs"]["oauth2_refresh_token"] == "refresh-token"
        assert "email" not in seen["kwargs"]
        # Cached client is reused. A later account change is not re-read.
        seen["account_id"] = "dbid:BBB"
        assert analyst._dropbox_client() is client
        assert analyst._DROPBOX_CLIENT_CACHE["account_id"] == "dbid:AAA"

        analyst._DROPBOX_CLIENT_CACHE["client"] = None
        analyst._DROPBOX_CLIENT_CACHE["account_id"] = None
        monkeypatch.setenv("DROPBOX_ACCOUNT_ID", "dbid:AAA")
        assert analyst._dropbox_client() is None
        assert analyst._DROPBOX_CLIENT_CACHE["client"] is None
        assert analyst._DROPBOX_CLIENT_CACHE["account_id"] is None
    finally:
        analyst._DROPBOX_CLIENT_CACHE.clear()
        analyst._DROPBOX_CLIENT_CACHE.update(previous)


def test_sliw_client_uses_the_same_account_id_rule(monkeypatch):
    sliw_root = ROOT / "apps" / "sliw-agent"
    if str(sliw_root) not in sys.path:
        sys.path.insert(0, str(sliw_root))
    from sliw_agent import master_deck

    previous = dict(master_deck._DROPBOX_CLIENT_CACHE)
    seen: dict = {}

    class FakeDropbox:
        def __init__(self, **kwargs):
            seen["kwargs"] = kwargs

        def users_get_current_account(self):
            return _Account("dbid:BBB", "owner@example.com")

    fake_mod = types.ModuleType("dropbox")
    fake_mod.Dropbox = FakeDropbox
    monkeypatch.setitem(sys.modules, "dropbox", fake_mod)
    monkeypatch.setenv("DROPBOX_APP_KEY", "app-key")
    monkeypatch.setenv("DROPBOX_APP_SECRET", "app-secret")
    monkeypatch.setenv("DROPBOX_REFRESH_TOKEN", "refresh-token")
    monkeypatch.setenv("DROPBOX_ACCOUNT_ID", "dbid:AAA")

    try:
        master_deck._DROPBOX_CLIENT_CACHE["client"] = None
        master_deck._DROPBOX_CLIENT_CACHE["failed"] = False
        master_deck._DROPBOX_CLIENT_CACHE["account_id"] = None
        assert master_deck._dropbox_client() is None
        assert master_deck._DROPBOX_CLIENT_CACHE["client"] is None
        assert master_deck._DROPBOX_CLIENT_CACHE["failed"] is True
        assert seen["kwargs"]["oauth2_refresh_token"] == "refresh-token"
    finally:
        master_deck._DROPBOX_CLIENT_CACHE.clear()
        master_deck._DROPBOX_CLIENT_CACHE.update(previous)
