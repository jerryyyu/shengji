"""Focused checks of the paired cadence probe's real room path."""
import asyncio
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

import fly_declare_timing as timing
from shengji.ai.heuristic import HeuristicBot


class Stub(HeuristicBot):
    value_declare = False
    value_declare_worlds = 64
    last_declare_record = None

    def __init__(self, name):
        self.policy_name = name

    def declare_gate(self, rnd, seat, final=False):
        return None, False

    def _declare_gate_name(self, rnd, seat, final, heuristic):
        return None


@pytest.mark.parametrize("index", [0, 1])
def test_room_publishes_every_card_then_commits_bury_and_play(monkeypatch, tmp_path, index):
    monkeypatch.setattr(timing.srv, "DEAL_DELAY", 0)
    monkeypatch.setattr(timing.srv, "BOT_DELAY", 0)
    defender = SimpleNamespace(name="r55", make=lambda seed: Stub("r55"))
    candidate = SimpleNamespace(name="candidate", make=lambda seed: Stub("candidate"))
    row = asyncio.run(timing.timed_mirror(timing.dev.SEED0 + index, 1, defender, candidate, tmp_path))
    assert len(row["card_gaps"]) == 99
    assert len(row["declare_calls"]) == 104
    assert len(row["declare_details"]) == 104
    assert sum(row["card_gaps"]) < row["first_card_to_declare_close"] < row["first_card_to_play"]
    assert row["names"] == {"def": "r55", "ex": "candidate"}
    assert list(Path(tmp_path).iterdir()) == []


@pytest.mark.parametrize("candidate_worlds", [64, 16])
def test_real_registry_rooms_feed_validated_paired_summary(monkeypatch, tmp_path, candidate_worlds):
    inputs = os.environ.get("S171_FLY_TEST_PACKAGES")
    if not inputs:
        pytest.skip("set S171_FLY_TEST_PACKAGES to the pinned R55 package directory")
    monkeypatch.setattr(timing.served_config, "fly_env", lambda: pytest.fail("the guest has no fly.toml"))
    monkeypatch.setattr(timing.srv, "DEAL_DELAY", 0)
    monkeypatch.setattr(timing.srv, "BOT_DELAY", 0)
    monkeypatch.setattr(timing.ultra, "DEALS", 2)
    baseline, variants = timing.build_arms(Path(inputs), candidate_worlds=candidate_worlds)
    names = {arm: timing.dev.names(baseline, candidate) for arm, candidate in variants.items()}
    sized_names = names if candidate_worlds == 16 else None
    slots = asyncio.run(timing.collect(baseline, variants, tmp_path, tmp_path / "HOLD"))
    result = timing.summarize(slots, sized_names=sized_names)
    assert result["candidate_fixed_gate_calls"] > 0
    assert result["declare_close_a_minus_bd"]["n"] == 4
    assert result["names"] == names
    for arm in timing.dev.DEV_ARMS:
        room = result["room_timing"][arm]
        assert room["card_gaps"]["n"] == 4 * 99
        assert room["max_card_gap_per_round"]["n"] == 4
        assert room["first_card_to_declare_close"]["p99"] < room["first_card_to_play"]["p99"]
    if candidate_worlds == 64:
        assert "declare_worlds" not in result
        assert "declare_p99_within_limit_by_arm" not in result
        return

    assert result["declare_worlds"] == {"def": 64, "ex": 16}
    assert set(result["declare_p99_within_limit_by_arm"]) == set(timing.dev.DEV_ARMS)
    assert result["declare_p99_limit"] == 0.6
    assert result["declare_close_p99_limit"] == 1.0
    assert names["BD"]["ex"] != timing.dev.expected_names()["BD"]["ex"]
    row = slots["BD"][timing.dev.SEED0][0]
    row["declare_worlds"] = {"def": 16, "ex": 64}
    with pytest.raises(ValueError, match="wrong declaration world budget"):
        timing.summarize(slots, sized_names=names)
    row["declare_worlds"] = {"def": 64, "ex": 16}
    row["names"] = timing.dev.expected_names()["BD"]
    with pytest.raises(ValueError, match="policy names differ"):
        timing.summarize(slots, sized_names=names)
    row["names"] = names["BD"]
    for side, worlds in (("def", 16), ("ex", 64)):
        declaration = next(item for mirrors in slots["BD"].values() for mirror in mirrors
                           for item in mirror["declares"] if item["side"] == side)
        old_worlds = declaration["worlds"], declaration["completed"]
        declaration.update(worlds=worlds, completed=worlds)
        with pytest.raises(ValueError, match="configured"):
            timing.summarize(slots, sized_names=names)
        declaration["worlds"], declaration["completed"] = old_worlds


def test_paired_excess_is_computed_on_matched_mirrors(monkeypatch):
    arm_report = {arm: {"ex": {"admitted": {"p99": 0.1}}} for arm in timing.dev.DEV_ARMS}
    monkeypatch.setattr(timing.ultra, "summarize", lambda slots: {"timing": arm_report})

    slots = {
        "BD": {5: [_cadence_row(20, 23), _cadence_row(25, 28)]},
        "A": {5: [_cadence_row(21.1, 22), _cadence_row(24.5, 27)]},
    }
    result = timing.summarize(slots)
    assert result["declare_close_a_minus_bd"]["median"] == pytest.approx(0.3)
    assert result["declare_close_p99_within_limit"] is False
    assert result["room_timing"]["BD"]["declare_close_excess_over_nominal"]["median"] == pytest.approx(2.7)
    assert result["room_timing"]["A"]["first_card_to_play"]["median"] == pytest.approx(24.5)

    slots["A"][5][0] = _cadence_row(21, 40)
    assert timing.summarize(slots)["declare_close_p99_within_limit"] is True


@pytest.mark.parametrize("arm_with_pause", timing.dev.DEV_ARMS)
def test_each_arm_gates_its_per_round_longest_card_gap(monkeypatch, arm_with_pause):
    arm_report = {arm: {"ex": {"admitted": {"p99": 0.1}}} for arm in timing.dev.DEV_ARMS}
    monkeypatch.setattr(timing.ultra, "summarize", lambda slots: {"timing": arm_report})
    slots = {arm: {5: [_cadence_row(21, 22), _cadence_row(21, 23)]}
             for arm in timing.dev.DEV_ARMS}
    slots[arm_with_pause][5][0]["card_gaps"][0] = 0.9

    result = timing.summarize(slots)
    assert result["declare_close_p99_within_limit"] is True
    assert result["max_card_gap_p99_limit"] == pytest.approx(0.8)
    for arm, room in result["room_timing"].items():
        assert room["card_gaps"]["p99"] == pytest.approx(0.2)
        assert room["max_card_gap_per_round"]["n"] == 2
        assert room["max_card_gap_p99_within_limit"] is (arm != arm_with_pause)


@pytest.mark.parametrize("change", [
    {"card_gaps": [0.2] * 98},
    {"first_card_to_declare_close": None},
    {"first_card_to_declare_close": 19.7},
    {"first_card_to_declare_close": 23.0},
])
def test_cadence_requires_ordered_card_frames_close_and_play(monkeypatch, change):
    monkeypatch.setattr(timing.ultra, "summarize", lambda slots: {})
    slots = {arm: {5: [_cadence_row(20, 22)]} for arm in timing.dev.DEV_ARMS}
    slots["A"][5][0].update(change)
    with pytest.raises(ValueError, match="cadence"):
        timing.summarize(slots)


def _cadence_row(close, play):
    return dict(first_card_to_declare_close=close, first_card_to_play=play,
                card_gaps=[0.2] * 99, declares=[], declare_details=[])


def test_admission_refuses_traffic_mounts_or_wrong_image():
    import copy

    from fly_declare_admission import GUEST, admit

    digest = "sha256:" + "a" * 64
    guest = {"id": "ab", "state": "started", "region": "ewr", "image_ref": {"digest": digest},
             "config": {"guest": GUEST, "auto_destroy": True, "restart": {"policy": "no"},
                        "init": {"cmd": ["/bin/sleep", "3600"]}}}
    assert admit([guest], "ab", digest)["machine"] == "ab"
    for key, value in (("services", [{}]), ("mounts", [{}]), ("init", {}), ("env", {"key": "value"})):
        wrong = copy.deepcopy(guest)
        wrong["config"][key] = value
        with pytest.raises(ValueError):
            admit([wrong], "ab", digest)
    with pytest.raises(ValueError):
        admit([guest], "ab", "sha256:" + "b" * 64)
    for auto_destroy in (False, "true"):
        wrong = copy.deepcopy(guest)
        wrong["config"]["auto_destroy"] = auto_destroy
        with pytest.raises(ValueError, match="auto-destroy"):
            admit([wrong], "ab", digest)
    del guest["config"]["auto_destroy"]
    with pytest.raises(ValueError, match="auto-destroy"):
        admit([guest], "ab", digest)
