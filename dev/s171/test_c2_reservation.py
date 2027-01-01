import json
import os
from hashlib import sha256
from pathlib import Path

import c2_busy
import c2_fly as fly
import c2_remote as remote
import pytest
from test_c2_fly import PLAN


@pytest.fixture
def link(tmp_path, monkeypatch):
    binary = tmp_path / "fly"
    binary.write_bytes(b"fixture")
    cli = fly.FlyCLI.bind(binary, tmp_path / "cli", "shengji-c2-load-" + PLAN.token, pin=sha256(b"fixture").hexdigest())
    archive = tmp_path / "guest.tar"
    archive.touch()
    session = fly.Session(PLAN, tmp_path / "out", cli, guest=(archive, "b" * 40))
    models = os.environ.get("S217_PACKAGES")
    if not models:
        monkeypatch.setattr(remote, "arm_inputs", lambda _: ({}, ("block", "pooled")))
    return remote.PrivateLink(session, Path(models or "."))


def test_frozen_binding_reaches_inventory(link, tmp_path, monkeypatch):
    session = link.session
    path = tmp_path / "packet"
    raw = session.proposal(link.policies)
    path.write_bytes(raw)
    pin = sha256(raw).hexdigest()
    packet = json.loads(raw)
    assert packet["binding"]["policies"] == list(link.policies)
    assert packet["binding"]["pairs"] == 54
    assert packet["compute"]["region"] == "iad"
    assert "IAD" in packet["scope"] and "EWR" in packet["scope"]
    calibration = packet["saved_ladder_off_control_calibration"]
    assert calibration["windows"] == 12 and calibration["phase_samples"]["bury"] == 88
    for case in calibration["rates"].values():
        assert sum(case["either"].values()) == pytest.approx(1.0)
    workload = packet["workload"]
    assert workload["read_attempts_max"] == 3 and workload["upload_before_arms_s"] == 240
    assert workload["read_retry_delay_s"] == 3
    assert "1.5x" in packet["bar"]["bury_power"]
    assert workload["order"] == fly.arm_ids(PLAN.token, 54)
    assert packet["bar"]["bootstrap"]["draws"] == 10_000
    monkeypatch.setattr(fly, "verify_guest", lambda *_: None)
    monkeypatch.setattr(fly, "check_guest_inputs", lambda *_: None)

    def inventory(self, *args, **kwargs):
        assert args == ("platform", "regions", "--json")
        assert session.binding == packet["binding"]
        assert session.reservation_pin == pin
        raise RuntimeError("inventory reached")

    monkeypatch.setattr(fly.FlyCLI, "__call__", inventory)
    with pytest.raises(RuntimeError, match="inventory reached"):
        link.measure(reservation=(path, pin))
    assert not session.root.exists()
    assert session.reservation_pin is None


@pytest.mark.parametrize("fault", ["missing", "pin", "reader", "scoring", "policy", "bar", "root", "hold"])
def test_refuse_before_guest(link, tmp_path, monkeypatch, fault):
    session = link.session
    monkeypatch.setattr(session, "run", lambda *_: pytest.fail("entered lifecycle"))
    path = tmp_path / "packet"
    packet = json.loads(session.proposal(link.policies))
    if fault == "reader":
        packet["binding"]["reader"]["sha256"] = "a" * 64
    if fault == "scoring":
        packet["binding"]["scoring"]["c2_busy"]["path"] += ".old"
    if fault == "bar":
        packet["bar"]["candidate_mid_min"] -= 1
    if fault == "policy":
        link.policies = link.policies[::-1]
    if fault == "root":
        session.root.mkdir()
    if fault == "hold":
        (tmp_path / "READOUT.HOLD").touch()
    path.write_text(json.dumps(packet, sort_keys=True, indent=2) + "\n")
    pin = "0" * 64 if fault == "pin" else sha256(path.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match=r"reservation|fresh timing root|HOLD"):
        link.measure(reservation=None if fault == "missing" else (path, pin))


def test_reserved_limits_match_scoring(link):
    bar = json.loads(link.session.proposal(link.policies))["bar"]
    samples = {
        "mid": [bar["mid_and_all_max_s"]] * bar["candidate_mid_min"],
        "all": [0.15],
        "play": [0.1],
        "bury": [0.01],
    }
    arms = {"baseline": samples, "candidate": samples}
    result = c2_busy._evaluate(arms, {})
    assert result["timing_bars_met"]
    assert result["phase_limits_s"] == pytest.approx({"play": 0.11, "bury": 0.015})
    samples["mid"].pop()
    assert not c2_busy._evaluate(arms, {})["sufficient_sample"]


@pytest.mark.parametrize("fault", ["none", "dirty", "head", "cli", "budget", "packet", "directory", "occupied", "hold"])
def test_offline_stage_to_dispatch(link, tmp_path, monkeypatch, fault):
    session = link.session
    cli = session.transport
    archive, revision = session.guest
    head = "d" * 40
    stage = remote.TimingStage(
        PLAN, session.root, Path(os.environ.get("S217_PACKAGES", ".")), cli.binary,
        "0" * 64 if fault == "cli" else cli.pin, archive, revision, head,
    )

    def git(args, **kwargs):
        if args[1] == "status":
            return b" M file" if fault == "dirty" else b""
        assert args[1:] == ["rev-parse", "HEAD"]
        return "e" * 40 if fault == "head" else head

    monkeypatch.setattr(remote.subprocess, "check_output", git)
    monkeypatch.setattr(fly, "verify_guest", lambda *_: None)
    monkeypatch.setattr(fly, "check_guest_inputs", lambda *_: None)
    if fault == "budget":
        monkeypatch.setattr(fly, "CAP_NANO_USD", 1)
    if fault == "hold":
        (tmp_path / "READOUT.HOLD").touch()
    packet = stage.root if fault == "packet" else tmp_path / "review.json"
    directory = stage.root if fault == "directory" else tmp_path / "review-cli"
    if fault == "occupied":
        packet.write_bytes(b"original")
    if fault != "none":
        with pytest.raises(FileExistsError if fault == "occupied" else ValueError):
            stage.freeze(directory, packet)
        assert not stage.root.exists()
        assert packet.read_bytes() == b"original" if fault == "occupied" else not packet.exists()
        return

    reservation = stage.freeze(directory, packet)
    assert json.loads(packet.read_bytes())["controller_revision"] == head
    assert not stage.root.exists()
    fresh = stage.bind(tmp_path / "dispatch-cli")
    assert fresh.session.transport.directory != directory
    assert fresh.session.proposal(fresh.policies) == packet.read_bytes()
    assert reservation == (packet, sha256(packet.read_bytes()).hexdigest())
