from hashlib import sha256
import json
import os
from pathlib import Path

import pytest

from s167_worker import sides
from test_s167 import DEF, EX, _mirror

from dev.s176 import degradation_readout as readout
from dev.s176.degradation_census import new_counts


def paired_slot():
    slot = dict(schema=readout.SCHEMA, arm=readout.ARM, status="complete",
                kind="pilot", seed=23, names={"defender": DEF, "ex": EX}, mirrors=[])
    kind, rank, banker = readout.round_plan(0)
    for index in (0, 1):
        room = _mirror(index)
        room.update(round_kind=kind, trump_rank=rank, planned_banker=banker)
        room["draw_tallies"] = [dict(base=1, lead_confirm=0, adaptive_worlds=0) for _ in room["plays"]]
        room["belief_draws"] = {side: dict(new_counts(), draws=50, independent=3200, delivered=3200)
                                for side in ("def", "ex")}
        slot["mirrors"].append(room)
    return slot


def summarize(slot):
    return readout.summarize_slots({23: slot}, seed0=23, deals=1, kind="pilot", names={"def": DEF, "ex": EX})


def test_complete_pair_is_valid_but_under_the_minimum():
    result = summarize(paired_slot())
    assert result["verdict"] == "VALID", result["reasons"]
    assert result["draw_degradation"]["ex"]["counts"]["draws"] == 100
    assert not result["clears_degradation_bar"]


def test_missing_mirror_cannot_clear():
    slot = paired_slot()
    slot["mirrors"].pop()
    assert summarize(slot)["verdict"] == "DEV_INVALID"


@pytest.mark.parametrize("mirror,side", [(0, "ex"), (1, "def")])
def test_bury_belief_fault_invalidates_either_arm(mirror, side):
    slot = paired_slot()
    slot["mirrors"][mirror]["bury"]["belief_fallbacks"] = 1
    result = summarize(slot)
    assert result["verdict"] == "DEV_INVALID"
    assert result["phase_faults_by_side"][side]["bury"] == 1


def test_extra_sampler_attempt_cannot_inflate_the_denominator():
    slot = paired_slot()
    counts = slot["mirrors"][0]["belief_draws"]["ex"]
    counts.update(draws=51, independent=3264, delivered=3264)
    result = summarize(slot)
    assert result["verdict"] == "DEV_INVALID"
    assert any("recorded draws differ" in reason for reason in result["reasons"])


def test_full_delivery_fault_retains_reason_and_invalidates_control():
    slot = paired_slot()
    for room in slot["mirrors"]:
        room["belief_draw_fault_causes"] = {"def": {}, "ex": {}}
    room = slot["mirrors"][0]
    room["belief_draws"]["def"].update(independent=3136, faults=1, fault_worlds=64)
    room["belief_draw_fault_causes"]["def"]["plain_history_fill"] = 1
    result = summarize(slot)
    assert result["verdict"] == "DEV_INVALID"
    assert result["draw_degradation"]["def"]["fault_causes"] == {"plain_history_fill": 1}
    assert result["draw_degradation"]["ex"]["fault_causes"] == {}
    room["belief_draw_fault_causes"]["def"].clear()
    with pytest.raises(ValueError, match="fault causes do not reconcile"):
        summarize(slot)


def test_padding_above_ceiling_cannot_clear(monkeypatch):
    monkeypatch.setattr(readout, "MIN_DEALS", 1)
    slot = paired_slot()
    assert summarize(slot)["clears_degradation_bar"]
    counts = slot["mirrors"][0]["belief_draws"]["ex"]
    counts.update(independent=3199, padding=1, level2=1, degraded=1)
    result = summarize(slot)
    assert result["verdict"] == "VALID"
    assert not result["clears_degradation_bar"]


@pytest.mark.skipif("S182_PACKAGE_DIR" not in os.environ, reason="requires a local release-55 package")
def test_real_room_sampler_and_reader_agree(tmp_path, monkeypatch, capsys):
    from dev.s176 import reliability_lane as lane
    from s167_supervisor import LoadGate

    packages = os.environ["S182_PACKAGE_DIR"]
    defender, candidate = sides("F", [Path(packages)])
    root = tmp_path / "run"
    reader = Path(lane.__file__).resolve()
    window = lane.DEGRADATION_WINDOW
    names = {"def": defender.name, "ex": candidate.name}
    dispatch = dict(root=str(root), window=window, seed0=23, deals=1, kind="pilot",
                    holds=[], workers=1, deal_max=6, host=lane.socket.gethostname(), package_dirs=[packages],
                    degradation_names=names, reader=dict(name="codex", path=str(reader),
                                                         sha256=sha256(reader.read_bytes()).hexdigest()))
    monkeypatch.setattr(lane.seeds, "load", lambda: {"windows": [
        dict(name=window, purpose="screen", seed0=23, clusters=1, span=[23, 24])]})
    monkeypatch.setattr(lane, "LoadGate", lambda path, **kwargs: LoadGate(path, load=lambda: (0, 0, 0), **kwargs))
    packet = tmp_path / "dispatch.json"
    body = json.dumps(dispatch).encode()
    packet.write_bytes(body)
    argv = ["--dispatch", str(packet), "--dispatch-sha256", sha256(body).hexdigest()]
    assert lane.main([*argv, "--capture"]) == 0
    terminal = json.loads(capsys.readouterr().out)
    assert terminal["status"] == "LANE DONE" and terminal["schema"] == lane.DEGRADATION_SCHEMA
    digest = sha256((root / "terminal.json").read_bytes()).hexdigest()
    with pytest.raises(ValueError, match="wrong named recovery reader"):
        lane.main([*argv, "--read", digest, "someone-else"])
    assert not (root / "readout").exists()
    assert lane.main([*argv, "--read", digest, "codex"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["verdict"] == "VALID", result["reasons"]
    assert all(item["counts"]["draws"] > 0 and item["fault_causes"] == {}
               for item in result["draw_degradation"].values())
    assert not result["clears_degradation_bar"]
    (root / "slots/23/result.json").unlink()
    assert lane.main([*argv, "--read", digest, "codex"]) == 0
    assert json.loads(capsys.readouterr().out) == result
