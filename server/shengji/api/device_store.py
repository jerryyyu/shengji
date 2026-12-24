"""What the iOS app's own account may do in the Collection.

``DEVICE_STORE`` is the one switch: unset, empty or any other word, nothing is
said and the app asks for a sign-in as it always has. ``use``: someone in the
app who has not played yet may put a free companion in use; that tap makes the
app's own account, as the first online Play does. Read per request.
"""
from __future__ import annotations

import os

STORE_ENV = "DEVICE_STORE"
USE = "use"


def use_makes_account() -> bool:
    """Whether a Use before the first Play makes the app's own account."""
    return os.environ.get(STORE_ENV, "").strip() == USE


def guest_fields(*, accounts_on: bool) -> dict[str, bool]:
    """What ``/api/auth/config`` adds, given whether device accounts are on:
    nothing while the switch is off."""
    return {"device_use": True} if accounts_on and use_makes_account() else {}
