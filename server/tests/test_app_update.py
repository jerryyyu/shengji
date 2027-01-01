"""The update prompt's two settings, and the check made before setting them."""
from __future__ import annotations

import pytest

from scripts import check_app_update
from shengji.api import app_update
from tests.test_server_ws import client  # noqa: F401


@pytest.fixture(autouse=True)
def unset(monkeypatch):
    monkeypatch.delenv("APP_UPDATE", raising=False)
    monkeypatch.delenv("APP_LEAST", raising=False)


def test_nothing_is_said_until_a_version_is_set(client, monkeypatch):  # noqa: F811
    assert "app_update" not in client.get("/api/auth/config").json()
    monkeypatch.setenv("APP_LEAST", "1.0.2")
    assert "app_update" not in client.get("/api/auth/config").json()
    monkeypatch.setenv("APP_UPDATE", "1.0.8:15.0")
    assert client.get("/api/auth/config").json()["app_update"] == {"to": "1.0.8", "ios": "15.0", "least": "1.0.2"}


@pytest.mark.parametrize("value", ["", "1.0.8", "1.0.8:", "v1.0.8:15.0", "1.0.8:15.0,1.0.9:15.0", "all"])
def test_an_unreadable_setting_is_off(monkeypatch, value):
    monkeypatch.setenv("APP_UPDATE", value)
    assert app_update.fields() == {}


@pytest.mark.parametrize(("least", "kept"), [("1.0.8", True), ("1.0", True), ("1.0.9", False), ("1.1", False), ("x", False)])
def test_nobody_is_held_for_a_version_above_the_one_on_offer(monkeypatch, least, kept):
    monkeypatch.setenv("APP_UPDATE", "1.0.8:15.0")
    monkeypatch.setenv("APP_LEAST", least)
    assert ("least" in app_update.fields()["app_update"]) is kept


def _stores(version="1.0.8", **over):
    answers = {"cn": None, **over}
    def ask(country):
        found = answers.get(country, version)
        if isinstance(found, Exception):
            raise found
        return found and {"version": found, "minimumOsVersion": "15.0"}
    return ask


def test_the_version_is_ready_once_every_country_that_sells_the_app_has_it():
    ok, lines = check_app_update.check("1.0.8", _stores(us="1.0.10"), pause=0)
    assert ok and lines[-1] == "APP_UPDATE=1.0.8:15.0"
    ok, lines = check_app_update.check("1.0.8", _stores(tw="1.0.7"), pause=0)
    assert not ok and "not there yet: tw (1.0.7)" in lines
    ok, lines = check_app_update.check("1.0.8", _stores(sg=OSError()), pause=0)
    assert not ok and "no answer: sg (OSError)" in lines
    assert not check_app_update.check("1.0.8", lambda _: None, pause=0)[0]
