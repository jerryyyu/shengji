"""`shengji.native_check`: a run entry point refuses a checkout missing a compiled extension.

The refusal names every missing module and the build command, refuses an inactive compiled
engine, and the `SHENGJI_ALLOW_PURE=1` opt-out skips it with a stderr line.  The import is
stubbed so each case runs in both engine modes; one case checks the real build in compiled mode.
"""
import importlib
import os
import re

import pytest

from shengji import native_check
from shengji.engine import fast


@pytest.fixture
def check(monkeypatch):
    monkeypatch.delenv(native_check.OPT_OUT_ENV, raising=False)
    monkeypatch.setattr(native_check, "_state", {"passed": False, "logged": False})
    return native_check


def hide(monkeypatch, *hidden):
    real = importlib.import_module

    def fake(name, *args, **kwargs):
        if name in hidden:
            raise ImportError(f"No module named {name!r}")
        if name in native_check.NATIVE_MODULES:
            return object()
        return real(name, *args, **kwargs)

    monkeypatch.setattr(native_check.importlib, "import_module", fake)


def test_passes_with_all_five_and_the_engine_active(check, monkeypatch):
    hide(monkeypatch)
    monkeypatch.setattr(fast, "is_active", lambda: True)
    check.require_all_native("test")
    assert check._state["passed"]


@pytest.mark.parametrize("hidden", [
    ("shengji.train._reply_fast",),
    ("shengji.ai._endgame_fast", "shengji.train._pv_fast"),
    native_check.NATIVE_MODULES,
])
def test_names_every_missing_extension_and_the_fix(check, monkeypatch, hidden):
    hide(monkeypatch, *hidden)
    monkeypatch.setattr(fast, "is_active", lambda: True)
    with pytest.raises(check.NativeExtensionsMissing) as caught:
        check.require_all_native("y_trajectory")
    message = str(caught.value)
    assert "y_trajectory" in message and check.BUILD_HINT in message
    for name in check.NATIVE_MODULES:
        assert (name in message) == (name in hidden)
    assert not check._state["passed"]


def test_refuses_an_inactive_compiled_engine(check, monkeypatch):
    hide(monkeypatch)
    monkeypatch.setattr(fast, "is_active", lambda: False)
    with pytest.raises(check.NativeExtensionsMissing, match=re.escape("SHENGJI_FAST=1")):
        check.require_all_native()


def test_opt_out_skips_and_logs_once(check, monkeypatch, capsys):
    hide(monkeypatch, *native_check.NATIVE_MODULES)
    monkeypatch.setattr(fast, "is_active", lambda: False)
    monkeypatch.setenv(check.OPT_OUT_ENV, "1")
    check.require_all_native("screen")
    check.require_all_native("screen")
    err = capsys.readouterr().err
    assert err.count("native check skipped in screen: SHENGJI_ALLOW_PURE=1") == 1
    assert not check._state["passed"]
    monkeypatch.setenv(check.OPT_OUT_ENV, "0")
    with pytest.raises(check.NativeExtensionsMissing):
        check.require_all_native()


def test_served_bot_factory_refuses_before_building(check, monkeypatch):
    from shengji.eval import served_config

    hide(monkeypatch, "shengji.ai._cwv_math")
    monkeypatch.setattr(fast, "is_active", lambda: True)
    with pytest.raises(check.NativeExtensionsMissing, match=r"build_served_bot.*_cwv_math"):
        served_config.build_served_bot({"SHENGJI_BOT": "unregistered"})


@pytest.mark.skipif(os.environ.get("SHENGJI_FAST") != "1",
                    reason="the real build is checked in the compiled engine mode")
def test_real_checkout_has_every_extension(check):
    assert check.missing_native() == []
    check.require_all_native("compiled test session")
