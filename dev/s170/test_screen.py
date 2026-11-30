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
    assert [arms.play_cap(k) for k in arms.KINDS] == [None, None, 300, 300, 300, 300, 300]
    assert [arms.full_verdict_kind(k) for k in arms.KINDS] == [False, True, False, True, False, True, True]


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
                                     deals=2, rehearsal=True)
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
                                terminal_sha256=hashlib.sha256(raw.encode()).hexdigest(), deals=2,
                                rehearsal=True)
    assert not (root / "readout").exists()


def test_the_play_cap_faults_the_deal(tmp_path, package_dirs, monkeypatch):
    monkeypatch.setattr(arms, "PLAY_CAP_SECONDS", 0.001)
    seed = arms.reservation("BD", "screen_pilot")[0]
    with pytest.raises(duel.PlayCapExceeded):
        worker.write_seed(seed, tmp_path, dict(arm="BD", kind="screen_pilot", directories=package_dirs))
    rec = json.loads((tmp_path / str(seed) / "result.json").read_text())
    assert rec["status"] == "fault" and rec["error"] == "PlayCapExceeded"


package_dirs = dev.package_dirs


def test_a_full_size_rehearsal_never_gets_a_verdict(tmp_path):
    """The explicit marker, not the count, makes a rehearsal: a full 3,920-deal rehearsal stays REHEARSAL_VALID."""
    root, tsha = dev._sealed_root(tmp_path, arm="BD", kind="screen", deals=3920, rehearsal=True)
    kw = dict(arm="BD", kind="screen", dispatch_sha256="d" * 64, terminal_sha256=tsha)
    with pytest.raises(ValueError, match="terminal does not match"):
        sealed_reader.read_once(root, **kw)              # the terminal says rehearsal; the caller did not
    assert not (root / "readout").exists()
    result = sealed_reader.read_once(root, rehearsal=True, **kw)
    assert result["verdict"] == "REHEARSAL_VALID" and "outcome" not in result


def test_a_short_count_needs_the_marker(tmp_path):
    root, tsha = dev._sealed_root(tmp_path, arm="BD", kind="screen", deals=2)
    with pytest.raises(ValueError, match="must be marked"):
        sealed_reader.read_once(root, arm="BD", kind="screen", dispatch_sha256="d" * 64, terminal_sha256=tsha, deals=2)
    assert not (root / "readout").exists()
    import supervisor
    with pytest.raises(ValueError, match="must be marked"):
        supervisor.run_reserved(tmp_path / "r", "BD", "screen", [], "a" * 64, workers=1, deals=2)
    assert not (tmp_path / "r").exists()


def test_a_full_screen_is_a_verdict_only_unmarked(tmp_path):
    root, tsha = dev._sealed_root(tmp_path, arm="BD", kind="screen", deals=3920)
    result = sealed_reader.read_once(root, arm="BD", kind="screen", dispatch_sha256="d" * 64, terminal_sha256=tsha)
    assert result["verdict"] in ("PASS", "FAIL") and result["rehearsal"] is False


def _hold_at(monkeypatch, root, hold, after_opens):
    """Create ``hold`` once ``after_opens`` raw slot files have been opened by the reader."""
    real = sealed_reader._verified
    opened = []

    def verified(path, expected):
        if path.name == "result.json" and path.parent.parent.name == "slots":
            if len(opened) == after_opens:
                hold.write_text("held\n")
            opened.append(path)
        return real(path, expected)
    monkeypatch.setattr(sealed_reader, "_verified", verified)
    return opened


@pytest.mark.parametrize("where", ["root", "readout", "lane"])
def test_a_hold_before_the_claim_stops_the_read_without_claiming(tmp_path, monkeypatch, where):
    root, tsha = dev._sealed_root(tmp_path, arm="BD", kind="screen_pilot", deals=20)
    lane_hold = tmp_path / "claude_s170s.HOLD"
    hold = {"root": root / "HOLD", "readout": root / "READOUT.HOLD", "lane": lane_hold}[where]
    real = sealed_reader._verified

    def verified(path, expected):         # the HOLD lands while wiring.json is verified (metadata, before any slot)
        out = real(path, expected)
        if path.name == "wiring.json":
            hold.write_text("held\n")
        return out
    monkeypatch.setattr(sealed_reader, "_verified", verified)
    with pytest.raises(sealed_reader.ReadoutHold, match="before the claim"):
        sealed_reader.read_once(root, arm="BD", kind="screen_pilot", dispatch_sha256="d" * 64, terminal_sha256=tsha,
                                holds=[lane_hold])
    assert not (root / "readout").exists()


def test_a_hold_mid_read_stops_before_the_next_slot_and_keeps_the_partial_claim(tmp_path, monkeypatch):
    root, tsha = dev._sealed_root(tmp_path, arm="BD", kind="screen_pilot", deals=20)
    lane_hold = tmp_path / "claude_s170s.HOLD"
    opened = _hold_at(monkeypatch, root, lane_hold, after_opens=5)
    kw = dict(arm="BD", kind="screen_pilot", dispatch_sha256="d" * 64, terminal_sha256=tsha, holds=[lane_hold])
    with pytest.raises(sealed_reader.ReadoutHold, match="before slot"):
        sealed_reader.read_once(root, **kw)
    assert len(opened) == 6
    claim = root / "readout"
    assert claim.is_dir() and not (claim / "result.json").exists() and not (claim / "receipt.json").exists()
    lane_hold.unlink()
    with pytest.raises(ValueError, match="already claimed; no completed receipt"):
        sealed_reader.read_once(root, **kw)              # the partial claim waits for a disposition
    assert len(list((root / "slots").iterdir())) == 20


@pytest.mark.parametrize("moment", ["before the analysis", "before publication"])
def test_a_hold_after_the_last_slot_publishes_nothing(tmp_path, monkeypatch, moment):
    root, tsha = dev._sealed_root(tmp_path, arm="BD", kind="screen_pilot", deals=20)
    hold = root / "READOUT.HOLD"
    if moment == "before the analysis":
        _hold_at(monkeypatch, root, hold, after_opens=19)
        real_verified = sealed_reader._verified

        def late(path, expected):
            out = real_verified(path, expected)
            if path.parent.name == str(arms.reservation("BD", "screen_pilot")[0] + 19):
                hold.write_text("held\n")
            return out
        monkeypatch.setattr(sealed_reader, "_verified", late)
    else:
        real = sealed_reader.readout.analyze

        def analyze(*a, **k):
            out = real(*a, **k)
            hold.write_text("held\n")
            return out
        monkeypatch.setattr(sealed_reader.readout, "analyze", analyze)
    with pytest.raises(sealed_reader.ReadoutHold, match=moment):
        sealed_reader.read_once(root, arm="BD", kind="screen_pilot", dispatch_sha256="d" * 64, terminal_sha256=tsha)
    assert not (root / "readout" / "result.json").exists() and not (root / "readout" / "receipt.json").exists()
