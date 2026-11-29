"""S170 BD confirmation: its reservation, the 95% bar, kind isolation and the S158 predecessor handoff."""
import hashlib
import json
from pathlib import Path

import pytest

import admission
import arms
import readout
import sealed_reader
import test_s170 as dev

REPO = Path(__file__).resolve().parents[2]
LANES = REPO / "server/scripts/lanes"
NAMES = dev._names("BD")


def test_confirmation_reservation_is_fresh():
    window = json.loads((REPO / "server/runs/seed_windows.d/s170-confirm-2721000000.json").read_text())
    assert (window["seed0"], window["clusters"]) == (arms.CONFIRM_SEED0, arms.CONFIRM_BLOCK_CLUSTERS)
    full, pilot = arms.reservation("BD", "confirmation"), arms.reservation("BD", "confirmation_pilot")
    assert full == (2721000000, 7840) and pilot == (2721007840, 20)
    covered = set(range(full[0], full[0] + full[1])) | set(range(pilot[0], pilot[0] + pilot[1]))
    assert covered == set(range(window["seed0"], window["seed0"] + window["clusters"]))
    others = set()
    for kind in ("pilot", "duel", "screen_pilot", "screen"):
        for arm in (("B", "D", "BD") if kind in ("pilot", "duel") else ("BD",)):
            s0, n = arms.reservation(arm, kind)
            others |= set(range(s0, s0 + n))
    assert not covered & others
    with pytest.raises(arms.ArmError):
        arms.reservation("B", "confirmation")
    assert arms.play_cap("confirmation") == arms.play_cap("confirmation_pilot") == 300
    assert arms.full_verdict_kind("confirmation") and not arms.full_verdict_kind("confirmation_pilot")


def _slots(pattern, kind="confirmation"):
    """Slots whose deal i has per-deal mean pattern[i] in {0, +0.5, -0.5} levels."""
    seed0, _ = arms.reservation("BD", kind)
    m0_points = {0: 50, 0.5: 50, -0.5: 80}
    m1_points = {0: 50, 0.5: 80, -0.5: 50}
    out = {}
    for i, d in enumerate(pattern):
        out[seed0 + i] = dict(schema="s170-seed-v1", seed=seed0 + i, arm="BD", kind=kind, status="complete",
                              names=dict(ex=NAMES["ex"], defender=NAMES["def"]),
                              mirrors=[dev._mirror(0, "BD", attacker_points=m0_points[d], kind=kind),
                                       dev._mirror(1, "BD", attacker_points=m1_points[d], kind=kind)])
    return {int(k): v for k, v in json.loads(json.dumps(out)).items()}


def _analyze(slots, kind="confirmation", rehearsal=False):
    return readout.analyze(slots, arm="BD", kind=kind, deals=len(slots), names=NAMES, rehearsal=rehearsal)


def test_confirmation_bar_is_the_two_sided_95_lower_bound():
    strong = _analyze(_slots([0.5 if i % 4 == 0 else 0 for i in range(7840)]))
    assert strong["verdict"] == "PASS" and strong["bar"]["lb95_two_sided"] == 0.0
    assert strong["outcome"]["levels"]["mean"] == pytest.approx(0.125)
    # mean +0.006: the screen's LB80 would clear, the confirmation's two-sided 95% bound does not
    weak = [0.5] * 3967 + [-0.5] * 3873
    result = _analyze(_slots(weak))
    levels = result["outcome"]["levels"]
    assert levels["mean"] == pytest.approx(47 / 7840) and levels["mean"] >= 0.005 and levels["lb80"] > 0 and levels["ci95"][0] <= 0
    assert result["verdict"] == "FAIL"
    assert _analyze(_slots([0] * 7840))["verdict"] == "FAIL"


def test_only_the_full_unmarked_confirmation_gets_a_verdict():
    pattern = [0.5 if i % 4 == 0 else 0 for i in range(7840)]
    assert _analyze(_slots(pattern), rehearsal=True)["verdict"] == "REHEARSAL_VALID"
    assert _analyze(_slots(pattern[:3920]), rehearsal=True)["verdict"] == "REHEARSAL_VALID"
    pilot = _analyze(_slots([0.5] * 20, kind="confirmation_pilot"), kind="confirmation_pilot")
    assert pilot["verdict"] == "PILOT_VALID" and "outcome" not in pilot


def test_screen_and_dev_results_cannot_satisfy_the_confirmation():
    screen = dev._slots("BD", "screen", 3920, gain_every=4)
    assert readout.analyze(screen, arm="BD", kind="confirmation", deals=3920, names=NAMES,
                           rehearsal=False)["verdict"] == "DEV_INVALID"
    duel = dev._slots("BD", "duel", 1000, gain_every=4)
    assert readout.analyze(duel, arm="BD", kind="confirmation", deals=1000, names=NAMES,
                           rehearsal=False)["verdict"] == "DEV_INVALID"
    confirmation = _slots([0.5 if i % 4 == 0 else 0 for i in range(7840)])
    assert readout.analyze(confirmation, arm="BD", kind="screen", deals=7840, names=NAMES,
                           rehearsal=False)["verdict"] == "DEV_INVALID"
    for m in confirmation[arms.CONFIRM_SEED0]["mirrors"]:
        m["play_cap"] = None                       # uncapped rows are another population
    assert _analyze(confirmation)["verdict"] == "DEV_INVALID"


def test_sealed_confirmation_terminal_binds_kind_cap_and_marker(tmp_path):
    root, tsha = dev._sealed_root(tmp_path, arm="BD", kind="confirmation_pilot", deals=20)
    terminal = json.loads((root / "terminal.json").read_text())
    assert terminal["play_cap_seconds"] == 300 and terminal["rehearsal"] is False
    with pytest.raises(ValueError, match="terminal does not match"):
        sealed_reader.read_once(root, arm="BD", kind="screen_pilot", dispatch_sha256="d" * 64, terminal_sha256=tsha)
    result = sealed_reader.read_once(root, arm="BD", kind="confirmation_pilot", dispatch_sha256="d" * 64,
                                     terminal_sha256=tsha)
    assert result["verdict"] == "PILOT_VALID"


PRED = "3c55374d4a95b57375fd882b0301d8b0b68f3eb274989a5440f0028749df7b4d"
STOP = "2026-11-29T21:40:12Z STOP codex-r55-tranche3-leg03-v1: admission gate rc=1"


@pytest.fixture
def s158(tmp_path):
    packet = tmp_path / "codex-s158-screen-v1"
    (packet / "output").mkdir(parents=True)
    (packet / "launcher.RELEASE").write_text(PRED + "\n")
    terminal = json.dumps(dict(schema="s158-screen-terminal", status="LANE DONE", dispatch_sha256=PRED,
                               first_seed=2719000000, deals=3920, workers=8), sort_keys=True).encode()
    (packet / "output" / "terminal.json").write_bytes(terminal)
    chain = tmp_path / "chain.status"
    chain.write_text("2026-11-29T20:21:29Z codex-r55-tranche3-leg02-v1 RELEASE written spec f; running\n" + STOP + "\n")

    def status(lines):
        (packet / "launcher.status").write_text("\n".join(lines) + "\n")
        return [str(packet), PRED, str(chain), "2719000000", "3920", "8"]
    done = (f"LANE DONE codex-s158-screen-v1 2026-11-29T23:31:00Z identity={PRED} "
            f"terminal_sha256={hashlib.sha256(terminal).hexdigest()} rc=0")
    head = [f"LANE START codex-s158-screen-v1 2026-11-29T22:26:55Z pid=29465 identity={PRED}",
            "LANE LOCKED codex-s158-screen-v1 2026-11-29T22:26:55Z /Users/jeryyu/fleet/.claude-host.lock after 0s"]
    return status, head, done, packet


def test_predecessor_admits_the_finished_s158_screen(s158):
    status, head, done, _ = s158
    digest, message = admission.predecessor(*status(head + [done, "LANE UNLOCKED codex-s158-screen-v1 2026-11-29T23:31:00Z x"]))
    assert done.endswith(f"terminal_sha256={digest} rc=0") and "done 2026-11-29T23:31:00Z" in message


@pytest.mark.parametrize("case", ["running", "abort", "paused", "before_stop", "other_identity", "release_token",
                                  "terminal_bytes", "terminal_deals", "terminal_dispatch", "terminal_status",
                                  "missing_terminal", "symlink_status", "other_packet_name"])
def test_predecessor_refuses(s158, case):
    status, head, done, packet = s158
    lines = head + [done]
    if case == "running":
        lines = head + ["LANE PRODUCER codex-s158-screen-v1 2026-11-29T22:26:55Z pgid=29644 ceiling=14400s"]
    elif case == "abort":
        lines = head + ["LANE ABORT codex-s158-screen-v1 2026-11-29T23:31:00Z rc=4 reason=supervisor"]
    elif case == "paused":
        lines = head + ["LANE PAUSED codex-s158-screen-v1 2026-11-29T23:31:00Z reason=HOLD present"]
    elif case == "before_stop":
        lines = head + [done.replace("2026-11-29T23:31:00Z", "2026-11-29T21:00:00Z")]
    elif case == "other_identity":
        lines = head + [done.replace(f"identity={PRED}", "identity=" + "e" * 64)]
    elif case == "other_packet_name":
        lines = head + [done.replace("codex-s158-screen-v1", "codex-s158-screen-v2", 1)]
    args = status(lines)
    if case == "release_token":
        (packet / "launcher.RELEASE").write_text("f" * 64 + "\n")
    elif case == "terminal_bytes":
        (packet / "output" / "terminal.json").write_text("{}")
    elif case in ("terminal_deals", "terminal_dispatch", "terminal_status"):
        key, value = {"terminal_deals": ("deals", 3919), "terminal_dispatch": ("dispatch_sha256", "e" * 64),
                      "terminal_status": ("status", "FAULT")}[case]
        terminal = json.loads((packet / "output" / "terminal.json").read_text())
        terminal[key] = value
        raw = json.dumps(terminal, sort_keys=True).encode()
        (packet / "output" / "terminal.json").write_bytes(raw)
        args = status(head + [done.rsplit("terminal_sha256=", 1)[0] + f"terminal_sha256={hashlib.sha256(raw).hexdigest()} rc=0"])
    elif case == "missing_terminal":
        (packet / "output" / "terminal.json").unlink()
    elif case == "symlink_status":
        real = packet / "real.status"
        (packet / "launcher.status").rename(real)
        (packet / "launcher.status").symlink_to(real)
    with pytest.raises(admission.Refused):
        admission.predecessor(*args)


def test_queue_kind_is_bound(tmp_path):
    import test_admission as ta
    entry = ta._entry(id="claude-s170c-v1", launcher="/Users/jeryyu/fleet/claude-s170c-v1/claude_s170c.sh")
    path = ta._snapshot(tmp_path, [entry])
    args = (path, ta.SOURCE, "claude-s170c-v1", "/Users/jeryyu/fleet/claude-s170c-v1/claude_s170c.sh", ta.IDENTITY)
    assert admission.queue(*args, "screen")[1].startswith("queue releases claude-s170c-v1 first")
    with pytest.raises(admission.Refused):
        admission.queue(*args, "confirmation")


def test_confirmation_launcher_wiring():
    text = (LANES / "s170c/claude_s170c.sh").read_text()
    cfg = (LANES / "s170c/s170c.cfg").read_text()
    assert 'run_step "$arm" confirmation_pilot\n  run_step "$arm" confirmation\n' in text
    assert "*:confirmation_pilot:PILOT_VALID|run:confirmation:PASS|run:confirmation:FAIL)" in text
    run = text[text.index("lane_arm; g=$?"):]
    assert run.index("admission before-lock") < run.index("lane_lock_acquire") < run.index("admission under-lock") \
        < run.index("admission record") < run.index("run_step")
    adm = text[text.index("admission() {"):text.index("if [ \"$MODE\" = check ]")]
    assert adm.index(" chain ") < adm.index(" predecessor ") < adm.index(" queue ")
    for line in ("BLOCK_SEED0=2721000000", "BLOCK_CLUSTERS=7860", "QUEUE_ID=claude-s170c-v1", "QUEUE_KIND=screen",
                 "PRED_PACKET=/Users/jeryyu/fleet/codex-s158-screen-v1", f"PRED_ID={PRED}", "PRED_SEED0=2719000000",
                 "PRED_DEALS=3920", "PRED_WORKERS=8", "CHAIN_SEALED_LEG=codex-r55-tranche3-leg02-v1",
                 "CHAIN_HELD_LEG=codex-r55-tranche3-leg03-v1", 'ARMS="BD"'):
        assert line in cfg, line


WRONG = {"def": "pv-search-synthetic-other-control", "ex": "pv-search-synthetic-other-control" + arms.ARMS["BD"][1]}


def _wrong_control_root(tmp_path, kind, deals):
    """A sealed root whose slots, wiring and terminal all consistently name a wrong control and its BD exploiter."""
    real = dev.NAME
    dev.NAME = WRONG["def"]
    try:
        root, tsha = dev._sealed_root(tmp_path, arm="BD", kind=kind, deals=deals)
    finally:
        dev.NAME = real
    terminal = json.loads((root / "terminal.json").read_text())
    assert (terminal["defender_name"], terminal["exploiter_name"]) == (WRONG["def"], WRONG["ex"])
    return root, tsha


@pytest.mark.parametrize("kind,deals", [("confirmation", 7840), ("confirmation_pilot", 20), ("screen", 3920)])
def test_a_consistent_wrong_control_is_refused_before_any_claim_or_slot_open(tmp_path, monkeypatch, kind, deals):
    root, tsha = _wrong_control_root(tmp_path, kind, deals)
    opened = []
    real = sealed_reader._verified

    def verified(path, expected):
        if path.parent.parent.name == "slots":
            opened.append(path)
        return real(path, expected)
    monkeypatch.setattr(sealed_reader, "_verified", verified)
    with pytest.raises(ValueError, match="not release 55 as served"):
        sealed_reader.read_once(root, arm="BD", kind=kind, dispatch_sha256="d" * 64, terminal_sha256=tsha)
    assert not (root / "readout").exists() and opened == []


@pytest.mark.parametrize("names", [WRONG, {"def": dev.NAME, "ex": dev.NAME + "-ubv"},
                                   {"def": dev.NAME + "-x", "ex": dev.NAME + "-x-ubv-udv"}])
def test_the_analyzer_refuses_a_consistent_wrong_pair(names):
    slots = _slots([0.5 if i % 4 == 0 else 0 for i in range(7840)])
    for rec in slots.values():
        rec["names"] = dict(ex=names["ex"], defender=names["def"])
        for m in rec["mirrors"]:
            m["names"] = dict(names)
    result = readout.analyze(slots, arm="BD", kind="confirmation", deals=7840, names=names, rehearsal=False)
    assert result["verdict"] == "DEV_INVALID" and "outcome" not in result


def test_the_expected_names_are_release_55s():
    from shengji import releases
    served = releases.load(55)["bot_name"]
    assert arms.expected_names("BD") == {"def": served, "ex": served + "-ubv-udv"}
    assert served.endswith("-ureplye2951d35-ufast")
