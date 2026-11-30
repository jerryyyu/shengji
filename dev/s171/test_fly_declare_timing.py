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
    assert sum(row["card_gaps"]) < row["first_card_to_play"]
    assert row["names"] == {"def": "r55", "ex": "candidate"}
    assert list(Path(tmp_path).iterdir()) == []


def test_real_registry_reaches_declare_receipts_and_committed_first_play(monkeypatch, tmp_path):
    inputs = os.environ.get("S171_FLY_TEST_PACKAGES")
    if not inputs:
        pytest.skip("set S171_FLY_TEST_PACKAGES to the pinned R55 package directory")
    monkeypatch.setattr(timing.srv, "DEAL_DELAY", 0)
    monkeypatch.setattr(timing.srv, "BOT_DELAY", 0)
    baseline, variants = timing.build_arms(Path(inputs))
    defender, candidate = (timing.dev.duel.Side(env) for env in (baseline, variants["A"]))
    row = asyncio.run(timing.timed_mirror(timing.dev.SEED0 + 1, 1, defender, candidate, tmp_path))
    assert row["names"] == timing.dev.expected_names()["A"]
    assert timing.dev.readout._declare_accounting("fixture", row) == []
    assert list(timing.dev._declare_timing_reasons("A", "fixture", row)) == []
    assert any(declaration["side"] == "ex" and declaration["gate"] == "every"
               for declaration in row["declares"])
    assert all(declaration["evaluated"] and not declaration["fallback_reason"]
               for declaration in row["declares"])
    assert len(row["card_gaps"]) == 99


def test_paired_excess_is_computed_on_matched_mirrors(monkeypatch):
    arm_report = {arm: {"ex": {"admitted": {"p99": 0.1}}} for arm in timing.dev.DEV_ARMS}
    monkeypatch.setattr(timing.ultra, "summarize", lambda slots: {"timing": arm_report})

    def round_at(seconds):
        return dict(first_card_to_play=seconds, card_gaps=[0.2] * 99,
                    declares=[], declare_details=[])

    slots = {"BD": {5: [round_at(20), round_at(25)]},
             "A": {5: [round_at(21.1), round_at(24.5)]}}
    assert timing.summarize(slots)["first_play_a_minus_bd"]["median"] == pytest.approx(0.3)
    assert timing.summarize(slots)["first_play_p99_within_limit"] is False
    slots["A"][5][1]["card_gaps"].pop()
    with pytest.raises(ValueError, match="cadence"):
        timing.summarize(slots)


def test_admission_refuses_traffic_mounts_or_wrong_image():
    import copy

    from fly_declare_admission import GUEST, admit

    digest = "sha256:" + "a" * 64
    guest = {"id": "ab", "state": "started", "region": "ewr", "image_ref": {"digest": digest},
             "config": {"guest": GUEST, "restart": {"policy": "no"},
                        "init": {"cmd": ["/bin/sleep", "3600"]}}}
    assert admit([guest], "ab", digest)["machine"] == "ab"
    for key, value in (("services", [{}]), ("mounts", [{}]), ("init", {}), ("env", {"key": "value"})):
        wrong = copy.deepcopy(guest)
        wrong["config"][key] = value
        with pytest.raises(ValueError):
            admit([wrong], "ab", digest)
    with pytest.raises(ValueError):
        admit([guest], "ab", "sha256:" + "b" * 64)
