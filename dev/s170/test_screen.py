"""S170 BD screen: its reservation, the play cap, the screen bar and the kind isolation from the DEV reads."""
import json
from pathlib import Path

import pytest

import arms
import duel
import readout
import sealed_reader
import test_s170 as dev
import worker

REPO = Path(__file__).resolve().parents[2]


def test_screen_reservation_tiles_its_window_and_avoids_the_dev_block():
    window = json.loads((REPO / "server/runs/seed_windows.d/s170-screen-2718000000.json").read_text())
    assert (window["seed0"], window["clusters"]) == (arms.SCREEN_SEED0, arms.SCREEN_BLOCK_CLUSTERS)
    screen, pilot = arms.reservation("BD", "screen"), arms.reservation("BD", "screen_pilot")
    assert screen == (2718000000, 3920) and pilot == (2718003920, 20)
    covered = list(range(screen[0], screen[0] + screen[1])) + list(range(pilot[0], pilot[0] + pilot[1]))
    assert covered == list(range(window["seed0"], window["seed0"] + window["clusters"]))
    dev_block = set(range(arms.BLOCK_SEED0, arms.BLOCK_SEED0 + arms.BLOCK_CLUSTERS))
    assert not dev_block & set(covered)
    for arm in ("B", "D"):
        with pytest.raises(arms.ArmError):
            arms.reservation(arm, "screen")
    assert [arms.play_cap(k) for k in arms.KINDS] == [None, None, 300, 300]
    assert [arms.full_verdict_kind(k) for k in arms.KINDS] == [False, True, False, True]


def _screen_slots(deals, gain_every=0, kind="screen"):
    return dev._slots("BD", kind, deals, gain_every=gain_every)


def test_screen_bar():
    names = dev._names("BD")
    passing = readout.analyze(_screen_slots(3920, gain_every=4), arm="BD", kind="screen", deals=3920, names=names,
                              rehearsal=False)
    assert passing["verdict"] == "PASS" and passing["bar"]["mean"] == 0.005 and passing["bar"]["play_cap_seconds"] == 300
    assert passing["outcome"]["levels"]["mean"] == pytest.approx(0.125)
    flat = readout.analyze(_screen_slots(3920), arm="BD", kind="screen", deals=3920, names=names, rehearsal=False)
    assert flat["verdict"] == "FAIL"
    short = readout.analyze(_screen_slots(1000, gain_every=4), arm="BD", kind="screen", deals=1000, names=names,
                            rehearsal=True)
    assert short["verdict"] == "REHEARSAL_VALID" and "outcome" not in short
    flagged = readout.analyze(_screen_slots(3920, gain_every=4), arm="BD", kind="screen", deals=3920, names=names,
                              rehearsal=True)
    assert flagged["verdict"] == "REHEARSAL_VALID"
    pilot = readout.analyze(_screen_slots(20, gain_every=4, kind="screen_pilot"), arm="BD", kind="screen_pilot",
                            deals=20, names=names, rehearsal=False)
    assert pilot["verdict"] == "PILOT_VALID" and "outcome" not in pilot


def test_a_dev_read_cannot_satisfy_the_screen_and_vice_versa():
    names = dev._names("BD")
    dev_slots = dev._slots("BD", "duel", 1000, gain_every=4)
    assert readout.analyze(dev_slots, arm="BD", kind="screen", deals=1000, names=names,
                           rehearsal=False)["verdict"] == "DEV_INVALID"
    screen_slots = _screen_slots(3920, gain_every=4)
    assert readout.analyze(screen_slots, arm="BD", kind="duel", deals=3920, names=names,
                           rehearsal=False)["verdict"] == "DEV_INVALID"
    # a screen-seeded slot played uncapped is another population
    for m in screen_slots[arms.SCREEN_SEED0]["mirrors"]:
        m["play_cap"] = None
    assert readout.analyze(screen_slots, arm="BD", kind="screen", deals=3920, names=names,
                           rehearsal=False)["verdict"] == "DEV_INVALID"


@pytest.mark.parametrize("cap,wall", [(300, 300.5), (300.0, 10.0), (None, 10.0), (300, -1), (300, True), ("300", 1),
                                      (300, "missing"), ("missing", 1.0)])
def test_screen_rows_carry_exactly_the_cap(cap, wall):
    slots = _screen_slots(20, kind="screen_pilot")
    m = slots[arms.reservation("BD", "screen_pilot")[0]]["mirrors"][1]
    for key, value in (("play_cap", cap), ("play_wall", wall)):
        if value == "missing":
            del m[key]
        else:
            m[key] = value
    check, rows = readout.validate(slots, arm="BD", kind="screen_pilot", deals=20, names=dev._names("BD"))
    assert check["verdict"] == "DEV_INVALID" and rows is None


def test_sealed_screen_rehearsal_is_never_a_verdict(tmp_path):
    root, tsha = dev._sealed_root(tmp_path, arm="BD", kind="screen", deals=2)
    result = sealed_reader.read_once(root, arm="BD", kind="screen", dispatch_sha256="d" * 64, terminal_sha256=tsha,
                                     deals=2)
    assert result["verdict"] == "REHEARSAL_VALID" and result["rehearsal"] is True


def test_sealed_reader_refuses_a_screen_terminal_without_the_cap(tmp_path):
    root, _ = dev._sealed_root(tmp_path, arm="BD", kind="screen", deals=2)
    terminal = json.loads((root / "terminal.json").read_text())
    terminal["play_cap_seconds"] = None
    raw = json.dumps(terminal, sort_keys=True) + "\n"
    (root / "terminal.json").write_text(raw)
    import hashlib
    with pytest.raises(ValueError, match="terminal does not match"):
        sealed_reader.read_once(root, arm="BD", kind="screen", dispatch_sha256="d" * 64,
                                terminal_sha256=hashlib.sha256(raw.encode()).hexdigest(), deals=2)
    assert not (root / "readout").exists()


def test_the_play_cap_faults_the_deal(tmp_path, package_dirs, monkeypatch):
    monkeypatch.setattr(arms, "PLAY_CAP_SECONDS", 0.001)
    seed = arms.reservation("BD", "screen_pilot")[0]
    with pytest.raises(duel.PlayCapExceeded):
        worker.write_seed(seed, tmp_path, dict(arm="BD", kind="screen_pilot", directories=package_dirs))
    rec = json.loads((tmp_path / str(seed) / "result.json").read_text())
    assert rec["status"] == "fault" and rec["error"] == "PlayCapExceeded"


package_dirs = dev.package_dirs
