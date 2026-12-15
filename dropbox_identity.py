"""Dropbox account identity.

One email address can own more than one Dropbox account once Multi-Workspace
OAuth is on (Dropbox enables it for every app on June 10, 2027). The stable
key is account_id (``dbid:…``). Email is a display value only. It is never a
lookup key, cache key, file-path key, or token-storage key.

This portal keeps a single app-owned refresh token in the environment. That
token is already bound to one account. ``DROPBOX_ACCOUNT_ID``, when set, makes
a token for any other account fail closed.
"""

from __future__ import annotations

import os


class DropboxAccountError(Exception):
    """The Dropbox account object cannot be used as an identity."""


class DropboxAccountMismatch(DropboxAccountError):
    """The token's account_id is not the pinned DROPBOX_ACCOUNT_ID."""

    def __init__(self, got: str, expected: str) -> None:
        self.got = got
        self.expected = expected
        super().__init__(
            f"Dropbox account_id {got} does not match DROPBOX_ACCOUNT_ID {expected}"
        )


def account_id_of(account) -> str:
    """Return the account_id, or '' when the object has none.

    Reads only account_id. Email, uid, and display name are ignored.
    """
    if account is None:
        return ""
    if isinstance(account, dict):
        raw = account.get("account_id") or ""
    else:
        raw = getattr(account, "account_id", "") or ""
    return str(raw).strip()


def same_account(left, right) -> bool:
    """True when both objects carry the same non-empty account_id."""
    left_id = account_id_of(left)
    right_id = account_id_of(right)
    return bool(left_id) and left_id == right_id


def expected_account_id(env: dict | None = None) -> str:
    """Pinned account_id, or '' when the app should accept the token's account."""
    source = os.environ if env is None else env
    return str(source.get("DROPBOX_ACCOUNT_ID") or "").strip()


def require_account(account, expected: str | None = None) -> str:
    """Return account_id, or raise when it is missing or not the pinned id.

    ``expected`` None means read DROPBOX_ACCOUNT_ID. An empty pin accepts the
    account that owns the token. Email is not consulted.
    """
    account_id = account_id_of(account)
    if not account_id:
        raise DropboxAccountError(
            "Dropbox account has no account_id; email and uid are not keys"
        )
    pin = expected_account_id() if expected is None else str(expected).strip()
    if pin and account_id != pin:
        raise DropboxAccountMismatch(account_id, pin)
    return account_id
