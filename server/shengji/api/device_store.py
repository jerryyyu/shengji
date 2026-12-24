"""What the iOS app's own account may do in the Collection.

``DEVICE_STORE`` is the one switch: unset, empty or any other word, every
answer is what it was, and the app asks for a sign-in as it always has.
``use``: someone in the app who has not played yet may put a free companion in
use; that tap makes the app's own account, as the first online Play does.
``buy``: that, and the app's own account buys and restores with no Apple or
Google sign-in. Read per request.

Turned off again, an account keeps what it bought: only a new purchase and a
Restore ask for a sign-in once more.
"""
from __future__ import annotations

import os

SWITCH_ENV = "DEVICE_STORE"
USE = "use"
BUY = "buy"


def _switch() -> str:
    return os.environ.get(SWITCH_ENV, "").strip()


def use_makes_account() -> bool:
    """Whether a Use before the first Play makes the app's own account."""
    return _switch() in {USE, BUY}


def may_buy() -> bool:
    """Whether an account with no Apple or Google sign-in buys and restores."""
    return _switch() == BUY


def guest_fields(*, accounts_on: bool) -> dict[str, bool]:
    """What ``/api/auth/config`` adds, given whether device accounts are on:
    nothing while the switch is off."""
    if not accounts_on:
        return {}
    return {**({"device_use": True} if use_makes_account() else {}), **({"device_buy": True} if may_buy() else {})}
