"""``DEVICE_STORE``: what ``/api/auth/config`` tells the app about its own account."""
from __future__ import annotations

import pytest

from tests.test_accounts import accounts_on, keypair  # noqa: F401
from tests.test_server_ws import client  # noqa: F401

AGENTS = ["Mozilla/5.0 (Macintosh)", *(f"Mozilla/5.0 (iPhone) AppleWebKit/605.1.15 ShengjiApp/{v}" for v in ("1.0.2", "1.0.4", "1.0.7"))]


@pytest.fixture
def told(accounts_on, client, monkeypatch):  # noqa: F811
    for name in ("COLLECTION_ENABLED", "STORE_ENABLED", "SHENGJI_DEVICE_ACCOUNTS"):
        monkeypatch.setenv(name, "1")
    monkeypatch.setenv("BOARDS_ACCESS", "9,classic,app:1.0.7")
    monkeypatch.delenv("DEVICE_STORE", raising=False)
    return lambda agent: client.get("/api/auth/config", headers={"user-agent": agent}).content


@pytest.mark.parametrize("agent", AGENTS)
def test_off_the_answer_is_the_same_bytes_for_every_client(told, monkeypatch, agent):
    unset = told(agent)
    assert b"device_use" not in unset
    for off in ("", "0", "1", "all", "USE", "use,buy"):
        monkeypatch.setenv("DEVICE_STORE", off)
        assert told(agent) == unset


@pytest.mark.parametrize("agent", AGENTS)
def test_on_it_adds_its_fields_and_changes_nothing_else(told, monkeypatch, agent):
    unset = told(agent)
    monkeypatch.setenv("DEVICE_STORE", "use")
    assert told(agent) == unset[:-1] + b',"device_use":true}'
    monkeypatch.setenv("DEVICE_STORE", "buy")
    assert told(agent) == unset[:-1] + b',"device_use":true,"device_buy":true}'


def test_it_says_nothing_while_device_accounts_are_off(told, monkeypatch):
    monkeypatch.setenv("DEVICE_STORE", "use")
    monkeypatch.setenv("SHENGJI_DEVICE_ACCOUNTS", "0")
    assert b"device_use" not in told(AGENTS[-1])
    monkeypatch.setenv("DEVICE_STORE", "buy")
    assert b"device_" not in told(AGENTS[-1]).replace(b"device_accounts", b"")
