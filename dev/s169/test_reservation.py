import json
from pathlib import Path
import sys

import pytest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.with_name("s170"))]
import reservation as reserved


def test_registry_and_ten_arm_windows_agree():
    root = HERE.parents[1]
    entry = json.loads((root / "server/runs/seed_windows.d/s169-dev-2720000000.json").read_text())
    pairs = [
        reserved.window(arm, kind)
        for kind in ("duel", "pilot")
        for arm in reserved.ARMS
    ]
    seeds = [seed for first, count in pairs for seed in range(first, first + count)]
    assert entry["purpose"] == "screen"
    assert entry["clusters"] == len(seeds)
    assert seeds == list(range(*entry["span"]))
    for kind in ("duel", "pilot"):
        for arm in reserved.ARMS:
            first, count = reserved.window(arm, kind)
            assert reserved.require_seed(arm, kind, first) == first
            assert reserved.require_seed(arm, kind, first + count - 1) == first
            with pytest.raises(reserved.OracleProbeError, match="outside"):
                reserved.require_seed(arm, kind, first + count)


@pytest.mark.parametrize("side", ["control", "treated"])
@pytest.mark.parametrize("filled", [0, 1, 2, 3])
def test_pilot_returns_validity_only_with_symmetric_fill_limit(monkeypatch, side, filled):
    payload = {}

    def valid(slots, arm, first, count, kind):
        assert slots is payload
        assert (arm, first, count, kind) == ("kitty", 2720003040, 20, "pilot")
        return dict(verdict="VALID", fill_plays={
            s: dict(plays=100, filled=filled if s == side else 0) for s in ("control", "treated")
        })

    monkeypatch.setattr(reserved, "validate_probe", valid)
    summary = reserved.read_reservation(payload, "kitty", "pilot")
    assert summary["verdict"] == ("PILOT_HOLD" if filled > 2 else "PILOT_VALID")
    assert "levels_per_round" not in summary


def test_missing_reserved_pairs_refuse_in_both_modes():
    for kind in ("duel", "pilot"):
        assert reserved.read_reservation({}, "kitty", kind)["verdict"] == "DEV_INVALID"


@pytest.mark.parametrize("side", ["control", "treated"])
@pytest.mark.parametrize("filled", [2, 3])
def test_full_reservation_applies_same_fill_play_limit(monkeypatch, side, filled):
    fill_plays = {s: dict(plays=100, filled=filled if s == side else 0)
                  for s in ("control", "treated")}
    monkeypatch.setattr(reserved, "validate_probe", lambda *args: dict(verdict="VALID", fill_plays=fill_plays))
    summary = reserved.read_reservation({0: {"mirrors": [{"ex_levels": 1}, {"ex_levels": 1}]}},
                                        "kitty", "duel")
    if filled <= 2:
        assert summary["verdict"] == "PRIORITIZE"
        assert summary["levels_per_round"]["mean"] == 1
    else:
        assert summary["verdict"] == "DEV_INVALID"
        assert "levels_per_round" not in summary


def test_reserved_producer_binds_kind_and_window_origin(monkeypatch):
    received = []

    def play(side, arm, seed, seed0):
        received.append((side, arm, seed, seed0))
        return dict(kind="duel", seed=seed)

    monkeypatch.setattr(reserved, "play_pair", play)
    with pytest.raises(reserved.OracleProbeError, match="outside"):
        reserved.play_reserved_pair("side", "kitty", "pilot", 2720001200)
    assert not received
    row = reserved.play_reserved_pair("side", "kitty", "pilot", 2720003041)
    assert received == [("side", "kitty", 2720003041, 2720003040)]
    assert row == dict(kind="pilot", seed=2720003041)
