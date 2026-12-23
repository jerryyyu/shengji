"""What ``/api/auth/config`` says of the store to someone signed out."""
from __future__ import annotations

import pytest

from tests.test_accounts import accounts_on, keypair  # noqa: F401
from tests.test_server_ws import client  # noqa: F401

APP = "Mozilla/5.0 (iPhone) AppleWebKit/605.1.15 ShengjiApp/"


@pytest.fixture
def told(accounts_on, client, monkeypatch):  # noqa: F811
    monkeypatch.setenv("COLLECTION_ENABLED", "1")
    monkeypatch.setenv("STORE_ENABLED", "1")
    monkeypatch.setenv("BOARDS_ACCESS", "9,classic,app:1.0.7")
    return lambda version="1.0.7": client.get("/api/auth/config", headers={"user-agent": APP + version}).json()


def test_a_guest_is_told_the_store_is_on_and_which_boards_are_coming(told):
    assert (told()["store"], told()["boards"], told()["boards_soon"]) == (True, True, ["parlour"])
    older = told("1.0.5")
    assert older["store"] is True and not {"boards", "boards_soon"} & set(older)


@pytest.mark.parametrize("name, value", [
    ("STORE_ENABLED", ""), ("STORE_ENABLED", "0"), ("COLLECTION_ENABLED", ""), ("GOOGLE_CLIENT_ID", "")])
def test_a_guest_is_told_nothing_of_a_store_that_is_off_or_has_no_sign_in(told, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    assert "store" not in told()


def test_a_store_on_for_some_accounts_is_not_told_to_guests(told, monkeypatch):
    monkeypatch.setenv("STORE_ENABLED", "")
    monkeypatch.setenv("STORE_ACCOUNTS", "1")
    assert "store" not in told()


def test_winter_is_on_sale_to_a_guest_once_its_moment_has_passed(told, monkeypatch):
    monkeypatch.setenv("WINTER_GIFT_AT", "2999-01-01T00:00:00Z")
    assert told()["boards_soon"] == ["parlour"]
    monkeypatch.setenv("WINTER_GIFT_AT", "2026-01-01T00:00:00Z")
    assert told()["boards"] is True and "boards_soon" not in told()
