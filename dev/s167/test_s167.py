"""S167 kit: arm wiring, the S167 play evidence and its fallbacks, the sealed reader and its bar, the load gate and
the Mini admission.

Run from server/ with PYTHONPATH=.:../dev/s167:../dev/s170.  The real-package tests need the release 55 packages:
S167_PACKAGE_DIRS (os.pathsep-separated directories holding them by basename); without it they skip, and under
SHENGJI_REQUIRE_PV_PACKAGE=1 they fail instead.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess

import pytest

import s167_admission as admission
import s167_arms as arms
import s167_duel
import s167_reader
import s167_readout as readout
import s167_supervisor as supervisor
import s167_worker
import site_evidence
import worker
from shengji import releases
from shengji.eval import served_config

REPO = Path(__file__).resolve().parents[2]
DIRS = [d for d in os.environ.get("S167_PACKAGE_DIRS", "").split(os.pathsep) if d]
DEF = releases.load(55)["bot_name"]
EX = arms.EXPLOITER_NAME
NAMES = {"ex": EX, "def": DEF}
CALLS = [[i, i % 4, False, i == 0] for i in range(100)] + [[100 + s, s, True, False] for s in range(4)]
FAITHFUL = arms.FAITHFUL_PROPOSAL


@pytest.fixture
def package_dirs():
    if not DIRS:
        if os.environ.get("SHENGJI_REQUIRE_PV_PACKAGE") == "1":
            pytest.fail("SHENGJI_REQUIRE_PV_PACKAGE=1 but S167_PACKAGE_DIRS is unset")
        pytest.skip("set S167_PACKAGE_DIRS to the release 55 package directories")
    return DIRS


def test_reservations_tile_the_registered_window():
    window = json.loads((REPO / "server/runs/seed_windows.d/s167-dev-2916700000.json").read_text())
    assert (window["seed0"], window["clusters"], window["purpose"]) == (arms.BLOCK_SEED0, arms.BLOCK_CLUSTERS, "screen")
    assert arms.reservation("F", "duel") == (2916700000, 1000)
    assert arms.reservation("F", "pilot") == (2916701000, 20)
    fixture = json.loads((REPO / "server/runs/seed_windows.d/s167-fixture-2916800000.json").read_text())
    assert (fixture["seed0"], fixture["clusters"]) == arms.reservation("F", "fixture") == (2916800000, 8)
    assert fixture["seed0"] >= window["seed0"] + window["clusters"] and "fixture" not in arms.LANE_KINDS
    assert arms.play_cap("duel") is None and arms.play_cap("pilot") is None
    assert arms.full_verdict_kind("duel") and not arms.full_verdict_kind("pilot")
    for bad in (("X", "duel"), ("F", "screen")):
        with pytest.raises(arms.ArmError):
            arms.reservation(*bad)


def test_the_overrides_are_named_and_off_in_fly_toml():
    fly = served_config.fly_env()
    assert served_config.NAMED_OVERRIDES["bwf"] == {"SHENGJI_PV_BELIEF_FAITHFUL": "1"}
    assert served_config.NAMED_OVERRIDES["hvf"] == {"SHENGJI_PV_HISTORY_VALID_FILL": "1"}
    assert not {"SHENGJI_PV_BELIEF_FAITHFUL", "SHENGJI_PV_HISTORY_VALID_FILL", "SHENGJI_PV_PROPOSAL_CAPS"} & set(fly)
    assert arms.TREATMENT_TOKENS in EX and arms.TREATMENT_TOKENS not in DEF


def test_sides_differ_by_exactly_the_overrides(package_dirs):
    defender, exploiter, receipt = arms.side_envs("F", package_dirs)
    assert served_config.env_diff(exploiter, defender) == sorted(
        {"SHENGJI_PV_BELIEF_FAITHFUL", "SHENGJI_PV_HISTORY_VALID_FILL", "SHENGJI_BOT"})
    assert receipt["unexplained_diff"] == {"defender": [], "exploiter": []}
    assert defender["SHENGJI_BOT"] == served_config.fly_env()["SHENGJI_BOT"] == DEF
    assert exploiter["SHENGJI_BOT"] == EX and "SHENGJI_PV_PROPOSAL_CAPS" not in exploiter


def test_sides_refuse_missing_packages(tmp_path):
    with pytest.raises(arms.ArmError, match="missing release 55 packages"):
        arms.side_envs("F", [tmp_path])


def _receipt(stage):
    if stage == "bury":
        rec = dict(candidate_count=64, model_worlds=32, model_positions=2048, fallback_reason=None,
                   model_ids=dict(value=site_evidence.G3))
    else:
        rec = dict(evaluated=True, worlds=64, worlds_completed=64, outcome_means=[0.1, 0.2], fallback_reason=None,
                   model_ids=dict(value=site_evidence.G3))
    return site_evidence.project(stage, rec)


def _play(side, seat, secs=0.05, resampled=0):
    if side == "ex":
        return ["ex", "search", 64, 0, secs, FAITHFUL, 64, None, 0, 0, resampled, 64 - resampled, 1, seat, 1]
    return ["def", "search", 64, 0, secs, None, 64, None, 0, 0, None, None, 1, seat, 1]


def _plays(mirror):
    """25 tricks, seats 0-3 in turn, one card each: the round the reader reconciles against."""
    return [_play("ex" if seat % 2 == mirror else "def", seat) for _ in range(25) for seat in range(4)]


def _mirror(mirror, attacker_points=50, bury_seconds=0.2):
    side = "ex" if mirror == 0 else "def"
    ap = attacker_points
    winner, change = (1, (ap - 80) // 40) if ap >= 80 else (0, 1 if ap >= 40 else 2)
    ex_attacks = mirror != 0
    return dict(mirror=mirror, ex_team=mirror, round_kind="fixed_banker", trump_rank="5", planned_banker=0,
                banker=0, ex_role="attacker" if ex_attacks else "banker", attacker_points=ap, kitty_points=10,
                kitty_bonus=0, last_trick_winner=0, winner_team=winner, level_change=change,
                ex_levels=change if winner == mirror else -change,
                ex_attacker_points_signed=ap if ex_attacks else -ap, declaration={"seat": 0},
                declare_calls=CALLS, declares=[dict(call=0, seat=0, side=side, final=False, seconds=0.1, evaluated=True,
                                                    worlds=64, completed=64, fallback_reason=None,
                                                    receipt=_receipt("declare"))],
                bury=dict(seat=0, side=side, seconds=bury_seconds, fallback_reason=None, belief_fallbacks=0,
                          belief_error=None, buried=["x"], receipt=_receipt("bury")),
                plays=_plays(mirror), tricks=25,
                play_cap=None, play_wall=12.5, declare_worlds={"ex": 64, "def": 64}, names=dict(NAMES))


def _slots(kind, deals, gain_every=0, seed0=None):
    seed0 = arms.reservation("F", kind)[0] if seed0 is None else seed0
    out = {}
    for i in range(deals):
        m1_points = 80 if gain_every and i % gain_every == 0 else 50
        out[seed0 + i] = dict(schema="s167-seed-v1", seed=seed0 + i, arm="F", kind=kind, status="complete",
                              names=dict(ex=EX, defender=DEF), mirrors=[_mirror(0), _mirror(1, attacker_points=m1_points)])
    return {int(k): v for k, v in json.loads(json.dumps(out)).items()}


def _validate(slots, kind="pilot", deals=4):
    return readout.validate(slots, arm="F", kind=kind, deals=deals, names=NAMES)


def test_valid_evidence_passes_and_repeats_are_reported_not_gated():
    slots = _slots("pilot", 4)
    m = slots[arms.reservation("F", "pilot")[0]]["mirrors"][0]
    m["plays"][0] = _play("ex", 0, resampled=3)
    check, rows = _validate(slots)
    assert check["verdict"] == "VALID", check["reasons"]
    assert check["witnessed_draws"] == {"ex": 4 * 2 * 50, "def": 4 * 2 * 50}
    assert rows is not None and not any(check["fallbacks"].values())
    assert check["repeats"]["ex"] == dict(worlds=3, decisions=1, fill_worlds=0)


def _set(p, i, v):
    p[i] = v


EX_FALLBACKS = {
    "play": lambda p: (_set(p, 1, "fallback"), _set(p, 2, None)),
    "belief": lambda p: _set(p, 3, 1),
    "belief_error": lambda p: _set(p, 7, "ValueError"),
    "proposal": lambda p: _set(p, 5, None),
    "unchecked": lambda p: _set(p, 8, 2),
}


@pytest.mark.parametrize("key", sorted(EX_FALLBACKS))
def test_each_exploiter_play_fallback_fails_the_arm(key):
    slots = _slots("pilot", 4)
    p = slots[arms.reservation("F", "pilot")[0]]["mirrors"][1]["plays"][1]
    assert p[0] == "ex"
    EX_FALLBACKS[key](p)
    check, rows = _validate(slots)
    assert check["verdict"] == "DEV_INVALID" and rows is None
    assert check["fallbacks"][key] == 1 and any("S167 fallbacks" in r for r in check["reasons"])


@pytest.mark.parametrize("mutation", ["bury_reason", "bury_belief", "bury_belief_error", "declare"])
def test_each_exploiter_bury_or_declare_fallback_fails_the_arm(mutation):
    slots = _slots("pilot", 4)
    m = slots[arms.reservation("F", "pilot")[0]]["mirrors"][0]
    assert m["bury"]["side"] == "ex"
    if mutation == "bury_reason":
        m["bury"]["fallback_reason"] = "budget"
    elif mutation == "bury_belief":
        m["bury"]["belief_fallbacks"] = 1
    elif mutation == "bury_belief_error":
        m["bury"]["belief_error"] = "BeliefNumpyError"
    else:
        m["declares"][0]["evaluated"] = False
    check, rows = _validate(slots)
    assert check["verdict"] == "DEV_INVALID" and rows is None and sum(check["fallbacks"].values()) >= 1


@pytest.mark.parametrize("mutation", ["def_proposal", "def_resampled", "def_fallback", "def_belief", "ex_no_counts",
                                      "short_row", "bad_seconds", "unchecked_not_int", "names", "missing_seed"])
def test_each_evidence_defect_fails_validity(mutation):
    slots = _slots("pilot", 4)
    first = arms.reservation("F", "pilot")[0]
    m = slots[first]["mirrors"][0]
    ex = next(p for p in m["plays"] if p[0] == "ex")
    de = next(p for p in m["plays"] if p[0] == "def")
    names = dict(NAMES)
    if mutation == "def_proposal":
        de[5] = FAITHFUL
    elif mutation == "def_resampled":
        de[10] = 0
    elif mutation == "def_fallback":
        de[1], de[2] = "fallback", None
    elif mutation == "def_belief":
        de[3] = 1
    elif mutation == "ex_no_counts":
        ex[10] = None
    elif mutation == "short_row":
        m["plays"][0] = m["plays"][0][:5]
    elif mutation == "bad_seconds":
        ex[4] = -1
    elif mutation == "unchecked_not_int":
        ex[8] = True
    elif mutation == "names":
        names["ex"] = DEF + "-bwf"
    else:
        del slots[first]
    check, rows = readout.validate(slots, arm="F", kind="pilot", deals=4, names=names)
    assert check["verdict"] == "DEV_INVALID" and rows is None


def test_bar_pass_and_fail():
    passing = readout.analyze(_slots("duel", 1000, gain_every=4), arm="F", kind="duel", deals=1000, names=NAMES,
                              rehearsal=False)
    assert passing["verdict"] == "PASS" and passing["outcome"]["levels"]["mean"] == pytest.approx(0.125)
    flat = readout.analyze(_slots("duel", 1000), arm="F", kind="duel", deals=1000, names=NAMES, rehearsal=False)
    assert flat["verdict"] == "FAIL" and flat["outcome"]["levels"]["mean"] == 0
    # one +0.5-level deal in 40 is +0.0125, under the +0.015 bar
    under = readout.analyze(_slots("duel", 1000, gain_every=40), arm="F", kind="duel", deals=1000, names=NAMES,
                            rehearsal=False)
    assert under["outcome"]["levels"]["mean"] == pytest.approx(0.0125) and under["verdict"] == "FAIL"
    pilot = readout.analyze(_slots("pilot", 20, gain_every=4), arm="F", kind="pilot", deals=20, names=NAMES,
                            rehearsal=False)
    assert pilot["verdict"] == "PILOT_VALID" and "outcome" not in pilot
    rehearsal = readout.analyze(_slots("duel", 1000, gain_every=4), arm="F", kind="duel", deals=1000, names=NAMES,
                                rehearsal=True)
    assert rehearsal["verdict"] == "REHEARSAL_VALID" and "outcome" not in rehearsal


def test_a_fallback_withholds_the_outcome_even_with_a_gain():
    slots = _slots("duel", 1000, gain_every=4)
    slots[arms.reservation("F", "duel")[0]]["mirrors"][1]["plays"][1][8] = 1   # seat 1, the treatment
    out = readout.analyze(slots, arm="F", kind="duel", deals=1000, names=NAMES, rehearsal=False)
    assert out["verdict"] == "DEV_INVALID" and "outcome" not in out


def test_describe_counts_slow_decisions_per_side():
    slots = _slots("pilot", 2)
    m = slots[arms.reservation("F", "pilot")[0]]["mirrors"][0]
    m["plays"][0] = _play("ex", 0, secs=2.6)
    d = readout.describe(slots)
    assert d["slow_decisions"]["ex"]["n"] == 1 and d["slow_decisions"]["def"]["n"] == 0
    assert d["latency"]["ex_play"]["max"] == 2.6


def _sealed_root(tmp_path, kind="pilot", deals=20, dispatch="d" * 64, rehearsal=None):
    root = (tmp_path / "run").resolve()
    (root / "slots").mkdir(parents=True)
    seals = {}
    for seed, rec in _slots(kind, deals).items():
        d = root / "slots" / str(seed)
        d.mkdir()
        seals[str(seed)] = worker.publish(d, json.dumps(rec))
    manifest = json.dumps(seals, sort_keys=True).encode()
    (root / "slot-seals.json").write_bytes(manifest)
    wiring = json.dumps(dict(arm="F", overrides=["bwf", "hvf"], exploiter_name=EX, defender_name=DEF,
                             unexplained_diff={"defender": [], "exploiter": []}), sort_keys=True).encode()
    (root / "wiring.json").write_bytes(wiring)
    seed0, reserved = arms.reservation("F", kind)
    rehearsal = deals != reserved if rehearsal is None else rehearsal
    terminal = dict(schema="s167-terminal-v1", status="LANE DONE", root=str(root), arm="F", kind=kind,
                    rehearsal=rehearsal, first_seed=seed0, deals=deals, reserved_deals=reserved,
                    dispatch_sha256=dispatch, exploiter_name=EX, defender_name=DEF, play_cap_seconds=None,
                    wiring_sha256=hashlib.sha256(wiring).hexdigest(),
                    manifest_sha256=hashlib.sha256(manifest).hexdigest(), load_pauses=0, load_paused_seconds=0.0)
    (root / "terminal.json").write_text(json.dumps(terminal, sort_keys=True) + "\n")
    return root, hashlib.sha256((root / "terminal.json").read_bytes()).hexdigest()


def test_sealed_reader_reads_once_and_binds_both_analysis_files(tmp_path):
    root, tsha = _sealed_root(tmp_path)
    kw = dict(arm="F", kind="pilot", dispatch_sha256="d" * 64, terminal_sha256=tsha)
    first = s167_reader.read_once(root, **kw)
    assert first["verdict"] == "PILOT_VALID"
    receipt = json.loads((root / "readout" / "receipt.json").read_text())
    assert receipt["schema"] == "s167-receipt-v1" and receipt["terminal_sha256"] == tsha
    assert receipt["base_analysis_sha256"] == hashlib.sha256((REPO / "dev/s170/readout.py").read_bytes()).hexdigest()
    (root / "slots" / str(arms.reservation("F", "pilot")[0]) / "result.json").write_text("{}\n")
    assert s167_reader.read_once(root, **kw) == first


@pytest.mark.parametrize("change", [dict(kind="duel"), dict(dispatch_sha256="e" * 64), dict(terminal_sha256="0" * 64),
                                    dict(deals=10)])
def test_sealed_reader_refuses_a_wrong_reservation(tmp_path, change):
    root, tsha = _sealed_root(tmp_path)
    kw = dict(arm="F", kind="pilot", dispatch_sha256="d" * 64, terminal_sha256=tsha)
    kw.update(change)
    with pytest.raises(ValueError):
        s167_reader.read_once(root, **kw)
    assert not (root / "readout").exists()


def test_a_short_rehearsal_needs_the_marker_and_never_gets_a_verdict(tmp_path):
    root, tsha = _sealed_root(tmp_path, kind="pilot", deals=4)
    kw = dict(arm="F", kind="pilot", dispatch_sha256="d" * 64, terminal_sha256=tsha, deals=4)
    with pytest.raises(ValueError, match="rehearsal"):
        s167_reader.read_once(root, **kw)
    assert s167_reader.read_once(root, rehearsal=True, **kw)["verdict"] == "PILOT_VALID"


def test_a_hold_stops_the_read_before_the_claim(tmp_path):
    root, tsha = _sealed_root(tmp_path)
    hold = tmp_path / "lane.HOLD"
    hold.write_text("x")
    with pytest.raises(s167_reader.ReadoutHold):
        s167_reader.read_once(root, arm="F", kind="pilot", dispatch_sha256="d" * 64, terminal_sha256=tsha,
                              holds=[str(hold)])
    assert not (root / "readout").exists()


class _Load:
    def __init__(self, values):
        self.values = list(values)

    def __call__(self):
        v = self.values.pop(0) if len(self.values) > 1 else self.values[0]
        return (v, v, v)


def test_load_gate_starts_no_deal_above_the_admission_limit(tmp_path):
    clock = iter(range(0, 1000, 10))
    gate = supervisor.LoadGate(tmp_path / "load.log", load=_Load([5.0, 6.0, 6.01, 7.0, 8.0, 6.0, 5.9, 6.01]),
                               clock=lambda: next(clock))
    gate.start()
    assert [gate() for _ in range(7)] == [True, False, False, False, True, True, False]
    lines = (tmp_path / "load.log").read_text().splitlines()
    assert [" ".join(l.split()[1:3]) for l in lines] == ["LOAD START", "LOAD PAUSE", "LOAD RESUME", "LOAD PAUSE"]
    assert gate.record()["load_pauses"] == 2 and gate.record()["load_deal_max"] == 6.0
    assert supervisor.DEAL_MAX == 6.0
    for bad in (float("nan"), 0, -1.0, True):
        with pytest.raises(ValueError):
            supervisor.LoadGate(tmp_path / "x", deal_max=bad)


def test_load_gate_boundary_is_the_admission_boundary():
    for load5, starts in ((6.0, True), (6.01, False), (7.0, False), (8.0, False)):
        gate = supervisor.LoadGate(os.devnull, load=lambda v=load5: (1.0, v, 1.0))
        assert gate() is starts, load5
        refused = False
        try:
            admission.load(6.0, getloadavg=lambda v=load5: (1.0, v, 1.0))
        except admission.Refused:
            refused = True
        assert refused is not starts, load5


class _Future:
    def __init__(self, value):
        self.value = value

    def result(self):
        return self.value

    def cancel(self):
        pass


def test_collect_starts_no_deal_while_paused(tmp_path, monkeypatch):
    loads = [5.0, 9.0, 9.0, 9.0, 5.0, 5.0, 5.0, 5.0]
    gate = supervisor.LoadGate(tmp_path / "load.log", load=_Load(loads), poll=0)
    assert gate.deal_max == 6.0
    submitted, events = [], []

    def submit(pool, seed):
        submitted.append(seed)
        events.append(("submit", seed, gate.paused_since is None))
        return _Future((seed, "a" * 64))
    monkeypatch.setattr(supervisor, "wait", lambda pending, timeout, return_when: (set(pending), set()))
    seals = supervisor._collect(None, submit, range(10, 14), 2, open(os.devnull, "w"), gate, sleep=lambda s: None)
    assert sorted(seals) == [10, 11, 12, 13] and submitted == [10, 11, 12, 13]
    assert all(unpaused for _, _, unpaused in events)
    assert gate.record()["load_pauses"] == 1


def test_supervisor_refuses_before_claiming(tmp_path):
    for kw in (dict(dispatch_sha256="nothex", workers=4), dict(dispatch_sha256="a" * 64, workers=11),
               dict(dispatch_sha256="a" * 64, workers=4, deals=21), dict(dispatch_sha256="a" * 64, workers=4, deals=4)):
        with pytest.raises(ValueError):
            supervisor.run_reserved(tmp_path / "r", "F", "pilot", [], **kw)
    assert not (tmp_path / "r").exists()


def test_worker_refuses_a_seed_outside_the_reservation(tmp_path):
    with pytest.raises(ValueError, match="outside"):
        s167_worker.write_seed(arms.reservation("F", "duel")[0], tmp_path, dict(arm="F", kind="pilot", directories=[]))
    assert list(tmp_path.iterdir()) == []


ID = "a" * 64
LAUNCHER = "/Users/jerryyu/fleet/claude-s167d-v1/claude_s167d.sh"


def _queue(tmp_path, mini, ultra=()):
    path = tmp_path / "fleet_queue.json"
    path.write_text(json.dumps(dict(hosts=dict(mini=list(mini), ultra=list(ultra)), history=[], updated="x")))
    return path


def _entry(**kw):
    return dict(dict(id="claude-s167d-v1", state="released", kind="screen", sha=ID), **kw)


@pytest.mark.parametrize("mini", [[_entry()], [_entry(launcher="")], [_entry(launcher=LAUNCHER)],
                                  [dict(id="fill", filler=True, state="released"), _entry()]])
def test_queue_admits_the_one_released_entry(tmp_path, mini):
    digest, message = admission.queue(_queue(tmp_path, mini, ultra=[dict(id="u", state="running")]), "mini",
                                      "claude-s167d-v1", LAUNCHER, ID)
    assert digest == hashlib.sha256((tmp_path / "fleet_queue.json").read_bytes()).hexdigest() and "mini" in message


@pytest.mark.parametrize("mini", [[], [_entry(state="blocked", blocked_on="x")], [_entry(blocked_on="leg")],
                                  [_entry(), _entry()], [_entry(), dict(id="other", sha=ID)],
                                  [dict(id="other", state="released"), _entry()], [_entry(), dict(id="r", state="running")],
                                  [_entry(state="prepared")], [_entry(kind="training")], [_entry(launcher="/x.sh")],
                                  [_entry(sha="b" * 64)], "notalist", ["notadict"]])
def test_queue_refuses_anything_else(tmp_path, mini):
    with pytest.raises(admission.Refused):
        admission.queue(_queue(tmp_path, mini), "mini", "claude-s167d-v1", LAUNCHER, ID)


def test_queue_refuses_a_symlink_missing_or_garbage(tmp_path):
    real = _queue(tmp_path, [_entry()])
    link = tmp_path / "link.json"
    link.symlink_to(real)
    garbage = tmp_path / "garbage.json"
    garbage.write_text("{")
    for path in (link, tmp_path / "missing.json", garbage):
        with pytest.raises(admission.Refused):
            admission.queue(path, "mini", "claude-s167d-v1", LAUNCHER, ID)


def test_load_admission():
    assert "load5=5.00" in admission.load(6.0, getloadavg=lambda: (9.0, 5.0, 4.0))
    assert admission.load(6.0, getloadavg=lambda: (9.0, 6.0, 4.0))
    for bad in (6.01, float("nan")):
        with pytest.raises(admission.Refused):
            admission.load(6.0, getloadavg=lambda b=bad: (1.0, b, 1.0))


def test_admission_cli_runs_isolated(tmp_path):
    script = REPO / "dev/s167/s167_admission.py"
    path = _queue(tmp_path, [_entry()])
    ok = subprocess.run(["python3", "-I", "-B", str(script), "queue", str(path), "mini", "claude-s167d-v1", LAUNCHER, ID],
                        capture_output=True, text=True)
    assert ok.returncode == 0 and "queue_sha256=" in ok.stdout
    empty = _queue(tmp_path, [])
    no = subprocess.run(["python3", "-I", "-B", str(script), "queue", str(empty), "mini", "claude-s167d-v1", LAUNCHER, ID],
                        capture_output=True, text=True)
    assert no.returncode == 1 and no.stdout.startswith("REFUSED")
    load = subprocess.run(["python3", "-I", "-B", str(script), "load", "1000"], capture_output=True, text=True)
    assert load.returncode == 0 and "load5=" in load.stdout


def test_launcher_sanitizes_and_orders_admission():
    text = (REPO / "server/scripts/lanes/s167d/claude_s167d.sh").read_text()
    assert text.index("# BEGIN SANITIZE") < text.index('. "$W/lanes/lane_lib.sh"')
    run = text[text.index('lane_init "mode=run'):]
    order = [run.index(s) for s in ("admission before-lock", "lane_lock_acquire", "admission under-lock",
                                    "lane_admit after-wait", "admission record", "run_step \"$arm\" pilot")]
    assert order == sorted(order)
    cfg = (REPO / "server/scripts/lanes/s167d/s167d.cfg").read_text()
    for line in ("WORKERS=4", "LANE_MIN_FREE_GIB=10", "LOAD_ADMIT_MAX=6.0", "LOAD_DEAL_MAX=6.0", "QUEUE_HOST=mini",
                 "LANE_LOCK=/Users/jerryyu/fleet/.claude-host.lock", "LANE_HOSTNAME=Jerrys-Mac-mini.local"):
        assert line in cfg.splitlines()
    assert "nice -n 10" in text and '--deal-max "$LOAD_DEAL_MAX"' in text


def test_one_real_fixture_deal_persists_valid_s167_evidence(tmp_path, package_dirs):
    seed, _ = arms.reservation("F", "fixture")
    assert seed == arms.FIXTURE_SEED0
    _, digest = s167_worker.write_seed(seed, tmp_path, dict(arm="F", kind="fixture", directories=package_dirs))
    raw = (tmp_path / str(seed) / "result.json").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == digest
    rec = json.loads(raw)
    names = {"ex": rec["names"]["ex"], "def": rec["names"]["defender"]}
    assert names == NAMES
    check, rows = readout.validate({seed: rec}, arm="F", kind="fixture", deals=1, names=names)
    assert check["verdict"] == "VALID", check["reasons"]
    assert not any(check["fallbacks"].values())
    plays = [p for m in rec["mirrors"] for p in m["plays"]]
    ex = [p for p in plays if p[0] == "ex" and p[1] == "search"]
    de = [p for p in plays if p[0] == "def" and p[1] == "search"]
    assert ex and de and len(ex) + len(de) == len(plays)
    assert all(p[5] == FAITHFUL and p[3] == 0 and p[7] is None and p[8] == 0 and type(p[10]) is int for p in ex)
    assert all(p[5] is None and p[10] is None and p[11] is None for p in de)
    assert check["witnessed_draws"]["ex"] == len(ex) and check["witnessed_draws"]["def"] == len(de)
    for m in rec["mirrors"]:
        assert len(m["plays"]) == 4 * m["tricks"]
    assert all(len(p) == len(s167_duel.PLAY_FIELDS) for p in plays)


def test_legal_world_census_uses_both_real_seat_mirrors(package_dirs, tmp_path, monkeypatch, capsys):
    from dev.s176 import reliability_census, reliability_lane, reliability_readout

    seed, _ = arms.reservation("F", "fixture")
    ctx = dict(seed0=seed, deals=1, kind="fixture", directories=package_dirs)
    with pytest.raises(ValueError, match="outside the recovery reservation"):
        reliability_census.write_seed(seed + 1, tmp_path, ctx)
    assert not list(tmp_path.iterdir())
    root = tmp_path / "run"
    dispatch = dict(seed0=seed, deals=1, kind="fixture", dispatch_sha256="1" * 64)
    monkeypatch.setattr(reliability_lane, "LoadGate", lambda path, **kwargs:
                        supervisor.LoadGate(path, load=lambda: (0, 0, 0), **kwargs))
    monkeypatch.setattr(reliability_lane.seeds, "load", lambda: {"windows": [
        dict(name="recovery-fixture", purpose="screen", seed0=seed, clusters=1, span=[seed, seed + 1])],
    })
    reader = Path(reliability_lane.__file__).resolve()
    packet = tmp_path / "dispatch.json"
    packet.write_text(json.dumps(dict(root=str(root), window="recovery-fixture", seed0=seed,
                                     deals=1, kind="fixture", holds=[], workers=1, deal_max=6,
                                     host=reliability_lane.socket.gethostname(), package_dirs=package_dirs,
                                     reader=dict(name="codex", path=str(reader),
                                                 sha256=hashlib.sha256(reader.read_bytes()).hexdigest()))))
    pin = hashlib.sha256(packet.read_bytes()).hexdigest()
    dispatch["dispatch_sha256"] = pin
    argv = ["--dispatch", str(packet), "--dispatch-sha256", pin]
    with pytest.raises(ValueError, match="seal mismatch"):
        reliability_lane.main([*argv[:-1], "0" * 64, "--capture"])
    assert not root.exists()
    assert reliability_lane.main([*argv, "--capture"]) == 0
    terminal = json.loads(capsys.readouterr().out)
    assert terminal["status"] == "LANE DONE"
    terminal_sha = hashlib.sha256((root / "terminal.json").read_bytes()).hexdigest()
    path = root / "slots" / str(seed) / "result.json"
    manifest = json.loads((root / "slot-seals.json").read_text())
    slot = json.loads(s167_reader._verified(path, manifest[str(seed)]))
    with pytest.raises(FileExistsError):
        reliability_census.write_seed(seed, root / "slots", ctx)
    with pytest.raises(ValueError, match="seal mismatch"):
        s167_reader._verified(path, "0" * 64)
    with pytest.raises(ValueError, match="differs from the reserved"):
        reliability_lane.read_once(root, **{**dispatch, "deals": 2}, terminal_sha256=terminal_sha)
    hold = root / "READOUT.HOLD"
    hold.touch()
    with pytest.raises(s167_reader.ReadoutHold):
        reliability_lane.read_once(root, **dispatch, terminal_sha256=terminal_sha)
    assert not (root / "readout").exists()
    hold.unlink()
    with pytest.raises(ValueError, match="wrong named recovery reader"):
        reliability_lane.main([*argv, "--read", terminal_sha, "other"])
    assert not (root / "readout").exists()
    assert reliability_lane.main([*argv, "--read", terminal_sha, "codex"]) == 0
    result = json.loads(capsys.readouterr().out)
    original = reliability_lane._verified

    def verified(path, digest):
        assert not path.is_relative_to(root / "slots")
        return original(path, digest)

    with monkeypatch.context() as scope:
        scope.setattr(reliability_lane, "_verified", verified)
        assert result == reliability_lane.read_once(root, **dispatch, terminal_sha256=terminal_sha)
    mirrors = slot["mirrors"]
    def read():
        return reliability_readout.summarize_slots({seed: slot}, seed0=seed, deals=1, kind="fixture")

    assert result == read()
    assert result["verdict"] == "VALID", result["reasons"]
    assert result["solver_draw_rate"] == result["solver_census"]["solver_draws"] / result["solver_census"]["draws"]
    assert not result["clears_recovery_bar"]
    monkeypatch.setattr(reliability_readout, "MIN_RELIABILITY_DEALS", 1)
    assert result["solver_census"]["solver_draws"] == 0
    assert read()["clears_recovery_bar"]
    counts = mirrors[0]["solver_census"]
    original_counts = counts.copy()
    draws_below_limit = 1_001 - mirrors[1]["solver_census"]["draws"]
    counts.update(draws=draws_below_limit, solver_draws=1, independent_worlds=draws_below_limit,
                  delivered_worlds=draws_below_limit + counts["repeated_worlds"])
    assert read()["clears_recovery_bar"]
    counts["draws"] -= 1
    at_limit = read()
    assert at_limit["solver_draw_rate"] == 0.001 and not at_limit["clears_recovery_bar"]
    counts.update(original_counts)
    for side in ("ex", "def"):
        play = next(play for play in mirrors[0]["plays"] if play[0] == side and play[1] == "search")
        play[3] = 1
        faulted = read()
        assert faulted["verdict"] == "DEV_INVALID"
        assert faulted["paired_validity"]["counts"][side]["belief_fallback"] == 1
        play[3] = 0
        delivered = play[2]
        play[2] -= 1
        assert read()["verdict"] == "DEV_INVALID"
        play[2] = delivered
    declaration = mirrors[0]["declares"][0]
    declaration["completed"] -= 1
    assert read()["verdict"] == "DEV_INVALID"
    declaration["completed"] += 1
    mirrors[0]["ex_levels"] += 1
    assert read()["verdict"] == "DEV_INVALID"
    mirrors[0]["ex_levels"] -= 1
    names = dict(recovery_name=f"{EX}-legal-world-fallback", defender_name=DEF)
    census = reliability_census.summarize_recovery(mirrors, **names)
    assert census["draws"] == sum(row["solver_census"]["draws"] for row in mirrors)
    with pytest.raises(ValueError, match="expected two recovery mirrors"):
        reliability_census.summarize_recovery(mirrors[:1], **names)
    with pytest.raises(ValueError, match="expected seats"):
        reliability_census.summarize_recovery(mirrors[::-1], **names)
    for row in mirrors:
        counts = row["solver_census"]
        assert row["names"]["ex"] == f"{EX}-legal-world-fallback"
        assert counts["draws"] > 0
        assert counts["belief_faults"] == 0
        assert counts["solver_draws"] <= counts["draws"]
        assert counts["delivered_worlds"] == counts["independent_worlds"] + counts["repeated_worlds"]
    counts["delivered_worlds"] += 1
    with pytest.raises(ValueError, match="do not reconcile"):
        reliability_census.summarize_recovery(mirrors, **names)
    counts["belief_faults"] += 1
    counts["fault_worlds"] += 1
    assert reliability_census.summarize_recovery(mirrors, **names)["belief_faults"] == 1


def test_legal_world_worker_seals_fault_instead_of_a_complete_slot(tmp_path, monkeypatch):
    from dev.s176 import reliability_census

    def missing_package(*args):
        raise ValueError("missing package")

    monkeypatch.setattr(s167_worker, "sides", missing_package)
    ctx = dict(seed0=17, deals=1, kind="fixture", directories=[])
    with pytest.raises(ValueError, match="missing package"):
        reliability_census.write_seed(17, tmp_path, ctx)
    fault = json.loads((tmp_path / "17" / "result.json").read_text())
    assert fault == dict(schema=reliability_census.SLOT_SCHEMA, seed=17, arm="F",
                         kind="fixture", status="fault", error="ValueError", detail="missing package")


def test_supervisor_cli_refuses_a_bad_threshold_before_claiming(tmp_path):
    with pytest.raises(ValueError):
        supervisor.main(["--root", str(tmp_path / "r"), "--arm", "F", "--kind", "pilot", "--package-dir", str(tmp_path),
                         "--dispatch-sha256", "a" * 64, "--workers", "4", "--deal-max", "nan"])
    assert not (tmp_path / "r").exists()


def _sealed_from(tmp_path, slots, kind, names=None):
    """Seal ``slots`` as a run root the reader accepts (names: the terminal's and the wiring's)."""
    names = names or dict(ex=EX, defender=DEF)
    root = (tmp_path / "sealed").resolve()
    (root / "slots").mkdir(parents=True)
    seals = {}
    for seed, rec in slots.items():
        d = root / "slots" / str(seed)
        d.mkdir()
        seals[str(seed)] = worker.publish(d, json.dumps(rec))
    manifest = json.dumps(seals, sort_keys=True).encode()
    (root / "slot-seals.json").write_bytes(manifest)
    wiring = json.dumps(dict(arm="F", overrides=["bwf", "hvf"], exploiter_name=names["ex"],
                             defender_name=names["defender"], unexplained_diff={"defender": [], "exploiter": []}),
                        sort_keys=True).encode()
    (root / "wiring.json").write_bytes(wiring)
    seed0, reserved = arms.reservation("F", kind)
    terminal = dict(schema="s167-terminal-v1", status="LANE DONE", root=str(root), arm="F", kind=kind, rehearsal=False,
                    first_seed=seed0, deals=len(slots), reserved_deals=reserved, dispatch_sha256="d" * 64,
                    exploiter_name=names["ex"], defender_name=names["defender"], play_cap_seconds=None,
                    wiring_sha256=hashlib.sha256(wiring).hexdigest(),
                    manifest_sha256=hashlib.sha256(manifest).hexdigest())
    (root / "terminal.json").write_text(json.dumps(terminal, sort_keys=True) + "\n")
    tsha = hashlib.sha256((root / "terminal.json").read_bytes()).hexdigest()
    return root, dict(arm="F", kind=kind, dispatch_sha256="d" * 64, terminal_sha256=tsha)


def _mutate_rows(slots, side, fn, mirrors=(0, 1)):
    for rec in slots.values():
        for m in rec["mirrors"]:
            if m["mirror"] in mirrors:
                for p in m["plays"]:
                    if p[0] == side:
                        fn(p)
    return slots


def _strip(p):
    p[5], p[6], p[10], p[11] = None, 0, 0, 0


def _inflate(p):
    p[10], p[11] = 900, 900


TREATMENT_DEFECTS = {
    "stripped_ids": lambda p: _strip(p),
    "id_only_removed": lambda p: _set(p, 5, None),
    "proposed_zero": lambda p: _set(p, 6, 0),
    "impossible_900_900": lambda p: _inflate(p),
    "retained_short": lambda p: (_set(p, 11, 60), _set(p, 10, 0)),
    "proposed_bool": lambda p: _set(p, 6, True),
    "base_draws_missing": lambda p: _set(p, 12, None),
    "valid_float": lambda p: _set(p, 11, 64.0),
}


@pytest.mark.parametrize("defect", sorted(TREATMENT_DEFECTS))
def test_a_full_duel_without_witnessed_treatment_gets_no_verdict(tmp_path, defect):
    slots = _mutate_rows(_slots("duel", 1000, gain_every=1), "ex", TREATMENT_DEFECTS[defect])
    root, kw = _sealed_from(tmp_path, slots, "duel")
    out = s167_reader.read_once(root, **kw)
    assert out["verdict"] == "DEV_INVALID" and "outcome" not in out and "bar" not in out


def test_a_witnessed_no_draw_decision_is_valid_but_cannot_claim_worlds():
    slots = _slots("pilot", 4)
    m = slots[arms.reservation("F", "pilot")[0]]["mirrors"][0]
    no_draw = ["ex", "search", 64, 0, 0.01, None, 0, None, 0, 0, 0, 0, 0, 0, 1]
    m["plays"][0] = list(no_draw)
    check, _ = _validate(slots)
    assert check["verdict"] == "VALID", check["reasons"]
    for i, v in ((5, FAITHFUL), (6, 64), (11, 64), (8, 1)):
        bad = list(no_draw)
        bad[i] = v
        m["plays"][0] = bad
        assert _validate(slots)[0]["verdict"] == "DEV_INVALID", i


def test_a_mirror_whose_draws_are_all_no_draw_has_no_exposure():
    slots = _slots("pilot", 4)
    m = slots[arms.reservation("F", "pilot")[0]]["mirrors"][1]
    m["plays"] = [p if p[0] == "def" else ["ex", "search", 64, 0, 0.01, None, 0, None, 0, 0, 0, 0, 0, p[13], 1]
                  for p in m["plays"]]
    check, _ = _validate(slots)
    assert check["verdict"] == "DEV_INVALID" and any("no witnessed ex draw" in r for r in check["reasons"])


@pytest.mark.parametrize("fault", ["def_bury_belief", "def_bury_error", "def_play_error", "def_play_fallback"])
def test_defender_model_faults_fail_validity_through_the_reader(tmp_path, fault):
    slots = _slots("duel", 1000, gain_every=1)
    first = slots[arms.reservation("F", "duel")[0]]
    m = first["mirrors"][1]                       # the defender banks mirror 1 (banker seat 0, ex_team 1)
    assert m["bury"]["side"] == "def"
    de = next(p for p in m["plays"] if p[0] == "def")
    if fault == "def_bury_belief":
        m["bury"]["belief_fallbacks"] = 1
    elif fault == "def_bury_error":
        m["bury"]["belief_error"] = "BeliefNumpyError"
    elif fault == "def_play_error":
        de[7] = "BeliefNumpyError"
    else:
        de[3] = 1
    root, kw = _sealed_from(tmp_path, slots, "duel")
    out = s167_reader.read_once(root, **kw)
    assert out["verdict"] == "DEV_INVALID" and "outcome" not in out
    assert out["validity"]["model_faults"]["def"] >= 1 or fault == "def_play_fallback"


def test_the_comparators_unchecked_worlds_are_reported_not_faulted():
    slots = _slots("pilot", 4)
    de = next(p for p in slots[arms.reservation("F", "pilot")[0]]["mirrors"][0]["plays"] if p[0] == "def")
    de[8] = 8
    check, _ = _validate(slots)
    assert check["verdict"] == "VALID", check["reasons"]
    assert check["repeats"]["def"]["unchecked_worlds"] == 8


@pytest.mark.parametrize("drop", ["defender_m0", "treatment_m1", "one_play", "extra_play", "wrong_side", "short_hand"])
def test_dropped_or_inconsistent_plays_fail_through_the_reader(tmp_path, drop):
    slots = _slots("duel", 1000, gain_every=1)
    for rec in slots.values():
        m0, m1 = rec["mirrors"]
        if drop == "defender_m0":
            m0["plays"] = [p for p in m0["plays"] if p[0] != "def"]
        elif drop == "treatment_m1":
            m1["plays"] = [p for p in m1["plays"] if p[0] != "ex"]
    rec = slots[arms.reservation("F", "duel")[0]]
    m0 = rec["mirrors"][0]
    if drop == "one_play":
        del m0["plays"][7]
    elif drop == "extra_play":
        m0["plays"].append(_play("ex", 0))
    elif drop == "wrong_side":
        m0["plays"][1][0] = "ex"
    elif drop == "short_hand":
        m0["plays"][0][14] = 2
    root, kw = _sealed_from(tmp_path, slots, "duel")
    out = s167_reader.read_once(root, **kw)
    assert out["verdict"] == "DEV_INVALID" and "outcome" not in out


@pytest.mark.parametrize("drift", ["ex_is_defender", "def_is_treatment", "foreign_defender", "overrides"])
def test_name_drift_stops_before_the_claim_and_any_raw_slot(tmp_path, monkeypatch, drift):
    names = dict(ex=EX, defender=DEF)
    if drift == "ex_is_defender":
        names["ex"] = DEF
    elif drift == "def_is_treatment":
        names["defender"] = EX
    elif drift == "foreign_defender":
        names["defender"] = DEF.replace("ufast", "uslow")
    slots = _slots("pilot", 20)
    for rec in slots.values():
        rec["names"] = dict(names)
        for m in rec["mirrors"]:
            m["names"] = {"ex": names["ex"], "def": names["defender"]}
    root, kw = _sealed_from(tmp_path, slots, "pilot", names=names)
    if drift == "overrides":
        wiring = json.loads((root / "wiring.json").read_text())
        wiring["overrides"] = ["bwf"]
        raw = json.dumps(wiring, sort_keys=True).encode()
        (root / "wiring.json").write_bytes(raw)
        terminal = json.loads((root / "terminal.json").read_text())
        terminal["wiring_sha256"] = hashlib.sha256(raw).hexdigest()
        (root / "terminal.json").write_text(json.dumps(terminal, sort_keys=True) + "\n")
        kw["terminal_sha256"] = hashlib.sha256((root / "terminal.json").read_bytes()).hexdigest()
    opened = []
    real = s167_reader._verified
    monkeypatch.setattr(s167_reader, "_verified", lambda path, expected: (opened.append(path.name), real(path, expected))[1])
    with pytest.raises(ValueError):
        s167_reader.read_once(root, **kw)
    assert not (root / "readout").exists()
    assert "result.json" not in opened and "slot-seals.json" not in opened


@pytest.mark.parametrize("side", ["ex", "def"])
def test_a_no_draw_row_with_a_belief_error_fails_through_the_reader(tmp_path, side):
    slots = _slots("duel", 1000, gain_every=1)
    for rec in slots.values():
        m = rec["mirrors"][0]
        i = next(k for k, p in enumerate(m["plays"]) if p[0] == side)
        seat = m["plays"][i][13]
        valid = 0 if side == "ex" else None
        m["plays"][i] = [side, "search", 64, 0, 0.01, None, 0, "BeliefNumpyError", 0, 0, valid, valid, 0, seat, 1]
    root, kw = _sealed_from(tmp_path, slots, "duel")
    out = s167_reader.read_once(root, **kw)
    assert out["verdict"] == "DEV_INVALID" and "outcome" not in out and "bar" not in out
    assert out["validity"]["model_faults"][side] == 1000


@pytest.mark.parametrize("defect", ["one_proposal_64_retained", "ordinary_fill", "fill_with_repeats"])
def test_treatment_worlds_must_come_from_the_proposal_through_the_reader(tmp_path, defect):
    def corrupt(p):
        if defect == "one_proposal_64_retained":
            p[6] = 1
        elif defect == "ordinary_fill":
            p[9] = 64
        else:
            p[9], p[10], p[11] = 4, 4, 60
    slots = _mutate_rows(_slots("duel", 1000, gain_every=1), "ex", corrupt)
    root, kw = _sealed_from(tmp_path, slots, "duel")
    out = s167_reader.read_once(root, **kw)
    assert out["verdict"] == "DEV_INVALID" and "outcome" not in out and "bar" not in out


def test_comparator_fill_and_legitimate_treatment_repeats_stay_valid():
    slots = _slots("pilot", 4)
    m = slots[arms.reservation("F", "pilot")[0]]["mirrors"][0]
    de = next(p for p in m["plays"] if p[0] == "def")
    de[9] = 5                                      # the served draw's ordinary fill is reported
    m["plays"][0] = _play("ex", 0, resampled=4)   # 60 retained from 64 proposed, 4 repeated
    check, _ = _validate(slots)
    assert check["verdict"] == "VALID", check["reasons"]
    assert check["repeats"]["def"]["fill_worlds"] == 5 and check["repeats"]["ex"]["worlds"] == 4
