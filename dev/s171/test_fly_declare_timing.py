"""Focused checks of the Fly cadence probe through the real room path."""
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


def test_bd_only_requires_reduced_worlds_at_the_cli(tmp_path, capsys):
    with pytest.raises(SystemExit) as exc:
        timing.main(["--inputs", str(tmp_path), "--scratch", str(tmp_path), "--bd-only"])
    assert exc.value.code == 2
    assert "--candidate-worlds 16" in capsys.readouterr().err


def test_bd_only_registry_rooms_feed_single_arm_summary(monkeypatch, tmp_path):
    import copy

    inputs = os.environ.get("S171_FLY_TEST_PACKAGES")
    if not inputs:
        pytest.skip("set S171_FLY_TEST_PACKAGES to the pinned R55 package directory")
    monkeypatch.setattr(timing.served_config, "fly_env", lambda: pytest.fail("the guest has no fly.toml"))
    monkeypatch.setattr(timing.ultra, "DEALS", 2)
    apply_overrides = timing.served_config.apply_overrides

    def bd_overrides(env, overrides):
        assert overrides == timing.dev.ARMS["BD"]
        return apply_overrides(env, overrides)

    monkeypatch.setattr(timing.served_config, "apply_overrides", bd_overrides)
    baseline, variants = timing.build_arms(Path(inputs), candidate_worlds=16, bd_only=True)
    assert set(variants) == {"BD"}
    names = {"BD": timing.dev.names(baseline, variants["BD"])}
    assert names["BD"] == timing.dev.s170_arms.expected_names(timing.dev.s170_arms.BD16_ARM)
    with monkeypatch.context() as accelerated:
        accelerated.setattr(timing.srv, "DEAL_DELAY", 0)
        accelerated.setattr(timing.srv, "BOT_DELAY", 0)
        slots = asyncio.run(timing.collect(baseline, variants, tmp_path, tmp_path / "HOLD"))

    assert set(slots) == {"BD"}
    report = timing.summarize(slots, sized_names=names, bd_only=True)
    assert report["names"] == names
    assert report["declare_worlds"] == {"def": 64, "ex": 16}
    assert set(report["declare_p99_within_limit_by_arm"]) == {"BD"}
    assert set(report["timing"]) == {"BD"}
    assert set(report["room_timing"]) == {"BD"}
    assert "declare_close_a_minus_bd" not in report
    assert "declare_close_p99_within_limit" not in report
    assert "candidate_fixed_gate_calls" not in report
    assert report["declare_p99_limit"] == pytest.approx(0.6)
    assert report["max_card_gap_p99_limit"] == pytest.approx(0.8)
    room = report["room_timing"]["BD"]
    assert room["card_gaps"]["n"] == 4 * 99
    assert room["max_card_gap_per_round"]["n"] == 4
    for side in ("def", "ex"):
        assert report["declares"]["BD"][side]["admitted"] > 0
        assert report["declares"]["BD"][side]["abandoned"] == 0

    with pytest.raises(ValueError, match="arm|BD"):
        timing.summarize(slots | {"A": slots["BD"]}, sized_names=names, bd_only=True)
    with pytest.raises(ValueError, match="arm|BD"):
        timing.summarize({"A": slots["BD"]}, sized_names=names, bd_only=True)

    for side in ("def", "ex"):
        altered = copy.deepcopy(slots)
        declaration = next(item for mirrors in altered["BD"].values() for mirror in mirrors
                           for item in mirror["declares"] if item["side"] == side)
        declaration["completed"] -= 1
        with pytest.raises(ValueError, match="complet"):
            timing.summarize(altered, sized_names=names, bd_only=True)
        del declaration["completed"]
        with pytest.raises(ValueError, match="complet"):
            timing.summarize(altered, sized_names=names, bd_only=True)

    altered = copy.deepcopy(slots)
    row = altered["BD"][timing.dev.SEED0][0]
    row["card_gaps"][0] = 0.9
    row["first_card_to_declare_close"] += 0.9
    row["first_card_to_play"] += 0.9
    report = timing.summarize(altered, sized_names=names, bd_only=True)
    assert report["room_timing"]["BD"]["max_card_gap_p99_within_limit"] is False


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


def test_student_wave_requires_opt_in_and_exact_owned_guests():
    from fly_declare_admission import GUEST, STUDENT_WAVE, admit

    digest = "sha256:" + "a" * 64
    guests = [dict(id=f"{i:02x}", state="started", region="ewr", image_ref=dict(digest=digest),
                   config=dict(guest=GUEST, auto_destroy=True, restart={"policy": "no"},
                               init={"cmd": ["/bin/sleep", "3600"]})) for i in range(9)]
    ids = [guest["id"] for guest in guests]
    wave = dict(schema=STUDENT_WAVE, owned_ids=ids[:8], machines=guests[:8])
    assert admit(wave, ids[0], digest, student_wave=True)["machine"] == ids[0]
    with pytest.raises(ValueError, match="expected one machine"):
        admit(wave, ids[0], digest)
    with pytest.raises(ValueError, match="cap"):
        admit(dict(wave, owned_ids=ids, machines=guests), ids[0], digest, student_wave=True)
    with pytest.raises(ValueError, match="owned guests"):
        admit(dict(wave, owned_ids=[*ids[:7], ids[8]]), ids[0], digest, student_wave=True)


def test_scored_room_retains_first_play_through_round_end(monkeypatch, tmp_path):
    monkeypatch.setattr(timing.srv, "DEAL_DELAY", 0)
    monkeypatch.setattr(timing.srv, "BOT_DELAY", 0)
    defender = SimpleNamespace(name="r57", make=lambda seed: Stub("r57"))
    candidate = SimpleNamespace(name="candidate", make=lambda seed: Stub("candidate"))
    events = []

    def observe(kind, fields, bot):
        events.append(kind)

    # Give each continuation event a distinct timestamp without changing the server clock.
    monkeypatch.setattr(timing, "time", SimpleNamespace(perf_counter=lambda: float(len(events))))
    row = asyncio.run(timing.timed_mirror(timing.dev.SEED0, 1, defender, candidate, tmp_path,
                                          continuation=observe))
    assert events[-1] == "round_end" and events.count("play") > 1
    assert row["first_card_to_play"] == events.index("play") + 1
