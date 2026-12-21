"""S170 kit: arm wiring, site-evidence persistence and validation, the sealed reader and its bar.

Run from server/ with PYTHONPATH=.:../dev/s170.  The real-package tests need the release 55
packages: S170_PACKAGE_DIRS (os.pathsep-separated directories holding them by basename); without
it they skip, and under SHENGJI_REQUIRE_PV_PACKAGE=1 they fail instead.
"""
import copy
import hashlib
import json
import os
from pathlib import Path

import numpy as np
import pytest

import arms
import readout
import sealed_reader
import site_evidence
import supervisor
import worker
from shengji import releases
from shengji.eval import served_config

REPO = Path(__file__).resolve().parents[2]
DIRS = [d for d in os.environ.get("S170_PACKAGE_DIRS", "").split(os.pathsep) if d]
NAME = arms.expected_names("B")["def"]
#: every dealt card's call (25 per seat), then one final call per seat; only call 0 (seat 0) is admitted
CALLS = [[i, i % 4, False, i == 0] for i in range(100)] + [[100 + s, s, True, False] for s in range(4)]


@pytest.fixture
def package_dirs():
    if not DIRS:
        if os.environ.get("SHENGJI_REQUIRE_PV_PACKAGE") == "1":
            pytest.fail("SHENGJI_REQUIRE_PV_PACKAGE=1 but S170_PACKAGE_DIRS is unset")
        pytest.skip("set S170_PACKAGE_DIRS to the release 55 package directories")
    return DIRS


def test_reservations_tile_the_registered_window():
    window = json.loads((REPO / "server/runs/seed_windows.d/s170-dev-2717000000.json").read_text())
    assert (window["seed0"], window["clusters"]) == (arms.BLOCK_SEED0, arms.BLOCK_CLUSTERS)
    spans = sorted(arms.reservation(a, k) for a in arms.ARMS for k in ("pilot", "duel"))
    covered = []
    for seed0, deals in spans:
        covered += range(seed0, seed0 + deals)
    assert covered == list(range(arms.BLOCK_SEED0, arms.BLOCK_SEED0 + arms.BLOCK_CLUSTERS))
    assert [arms.reservation(a, "duel")[0] for a in ("B", "D", "BD")] == [2717000000, 2717001000, 2717002000]
    assert [arms.reservation(a, "pilot")[0] for a in ("B", "D", "BD")] == [2717003000, 2717003020, 2717003040]
    assert arms.enabled_sites("B") == {"bury"} and arms.enabled_sites("D") == {"declare"}
    assert arms.enabled_sites("BD") == {"bury", "declare"}
    with pytest.raises(arms.ArmError):
        arms.reservation("X", "duel")


@pytest.mark.parametrize("arm", sorted(arms.ARMS))
def test_sides_differ_by_exactly_the_override(arm, package_dirs):
    defender, exploiter, receipt = arms.side_envs(arm, package_dirs)
    overrides = arms.ARMS[arm][0]
    assert served_config.env_diff(exploiter, defender) == sorted(
        served_config.override_keys(overrides) | {"SHENGJI_BOT"})
    assert all(exploiter[k] == "1" for k in served_config.override_keys(overrides))
    assert receipt["unexplained_diff"] == {"defender": [], "exploiter": []}
    assert defender["SHENGJI_BOT"] == releases.load(55)["bot_name"]
    assert exploiter["SHENGJI_BOT"] == defender["SHENGJI_BOT"] + arms.ARMS[arm][1]


def test_sides_refuse_missing_packages(tmp_path):
    with pytest.raises(arms.ArmError, match="missing release 55 packages"):
        arms.side_envs("B", [tmp_path])


def _bury_record(enabled, fallback=None, error=None):
    rec = dict(candidate_count=64, model_worlds=32, model_positions=2048, fallback_reason=fallback,
               model_ids=dict(value=site_evidence.RT4 if enabled else site_evidence.G3))
    if enabled:
        rec["unified_value"] = dict(package=site_evidence.RT4, rows=2048, trunk_forwards=64, error=error)
    return rec


def _declare_record(enabled):
    rec = dict(evaluated=True, worlds=64, worlds_completed=64, outcome_means=[0.1, 0.2], fallback_reason=None,
               model_ids=dict(value=site_evidence.RT4 if enabled else site_evidence.G3))
    if enabled:
        rec["unified_value"] = dict(package=site_evidence.RT4, rows=128, trunk_forwards=128, error=None)
    return rec


def _mirror(mirror, arm, attacker_points=50, bury_seconds=0.2, kind="pilot"):
    """One outcome-consistent mirror: banker seat 0, the bury and one declaration by seat 0."""
    sites = arms.enabled_sites(arm)
    side = "ex" if mirror == 0 else "def"
    ap = attacker_points
    winner, change = (1, (ap - 80) // 40) if ap >= 80 else (0, 1 if ap >= 40 else 2)
    ex_attacks = mirror != 0
    bury_rec = _bury_record(side == "ex" and "bury" in sites)
    decl_rec = _declare_record(side == "ex" and "declare" in sites)
    return dict(mirror=mirror, ex_team=mirror, round_kind="fixed_banker", trump_rank="5", planned_banker=0,
                banker=0, ex_role="attacker" if ex_attacks else "banker", attacker_points=ap, kitty_points=10,
                kitty_bonus=0, last_trick_winner=0, winner_team=winner, level_change=change,
                ex_levels=change if winner == mirror else -change,
                ex_attacker_points_signed=ap if ex_attacks else -ap, declaration={"seat": 0},
                declare_calls=CALLS, declares=[dict(call=0, seat=0, side=side, final=False, seconds=0.1, evaluated=True, worlds=64, completed=64,
                               fallback_reason=None, receipt=site_evidence.project("declare", decl_rec))],
                bury=dict(seat=0, side=side, seconds=bury_seconds, fallback_reason=None, buried=["x"],
                          receipt=site_evidence.project("bury", bury_rec)),
                plays=[[s, "search", 64, 0, 0.05] for s in ("ex", "def") for _ in range(25)],
                play_cap=arms.play_cap(kind), play_wall=12.5,
                declare_worlds={"ex": 64, "def": 64}, names={"ex": NAME + arms.ARMS[arm][1], "def": NAME})


def _slots(arm, kind, deals, gain_every=0, bury_seconds=0.2):
    seed0, _ = arms.reservation(arm, kind)
    out = {}
    for i in range(deals):
        m1_points = 80 if gain_every and i % gain_every == 0 else 50
        out[seed0 + i] = dict(schema="s170-seed-v1", seed=seed0 + i, arm=arm, kind=kind, status="complete",
                              names=dict(ex=NAME + arms.ARMS[arm][1], defender=NAME),
                              mirrors=[_mirror(0, arm, bury_seconds=bury_seconds, kind=kind),
                                       _mirror(1, arm, attacker_points=m1_points, kind=kind)])
    return {int(k): v for k, v in json.loads(json.dumps(out)).items()}


def _names(arm):
    return {"ex": NAME + arms.ARMS[arm][1], "def": NAME}


@pytest.mark.parametrize("arm", sorted(arms.ARMS))
def test_valid_receipts_pass_on_both_sides(arm):
    check, rows = readout.validate(_slots(arm, "pilot", 4), arm=arm, kind="pilot", deals=4, names=_names(arm))
    assert check["verdict"] == "VALID", check["reasons"]
    assert rows is not None and check["fallbacks"] == dict(bury=0, declare=0, unified_error=0)


@pytest.mark.parametrize("mutation", ["wrong_arm_site", "fault", "fallback", "unified_error", "short_rows",
                                      "missing_receipt", "wrong_side", "abandoned", "missing_seed", "names",
                                      "belief", "outcome"])
def test_each_site_or_guard_defect_fails_validity(mutation):
    arm = "B"
    slots = _slots(arm, "pilot", 4)
    m = slots[arms.reservation(arm, "pilot")[0]]["mirrors"][0]
    names = _names(arm)
    if mutation == "wrong_arm_site":       # the declaration was moved although the arm moves only the bury
        m["declares"][0]["receipt"] = site_evidence.project("declare", _declare_record(True))
    elif mutation == "fault":
        m["bury"]["receipt"] = dict(stage="bury", fault="KeyError: 'model_worlds'", fallback="hard_budget")
    elif mutation == "fallback":
        m["bury"]["fallback_reason"] = "hard_budget"
        m["bury"]["receipt"]["fallback"] = "hard_budget"
    elif mutation == "unified_error":
        m["bury"]["receipt"]["value"]["error"] = "ValueError"
    elif mutation == "short_rows":
        m["bury"]["receipt"]["value"]["rows"] = 2047
    elif mutation == "missing_receipt":
        del m["bury"]["receipt"]
    elif mutation == "wrong_side":
        m["bury"]["side"] = "def"
    elif mutation == "abandoned":
        m["declares"][0].update(evaluated=False, completed=10)
    elif mutation == "missing_seed":
        del slots[max(slots)]
    elif mutation == "names":
        names = {"ex": NAME + "-udv", "def": NAME}
    elif mutation == "belief":
        m["plays"][0][3] = 1
    elif mutation == "outcome":
        m["ex_levels"] = -m["ex_levels"]
    check, rows = readout.validate(slots, arm=arm, kind="pilot", deals=4, names=names)
    assert check["verdict"] == "DEV_INVALID" and rows is None


def test_bar_pass_and_fail():
    names = _names("B")
    passing = readout.analyze(_slots("B", "duel", 1000, gain_every=4), arm="B", kind="duel", deals=1000, names=names,
                              rehearsal=False)
    assert passing["verdict"] == "PASS" and passing["outcome"]["levels"]["mean"] == pytest.approx(0.125)
    flat = readout.analyze(_slots("B", "duel", 1000, gain_every=0), arm="B", kind="duel", deals=1000, names=names,
                           rehearsal=False)
    assert flat["verdict"] == "FAIL" and flat["outcome"]["levels"]["mean"] == 0
    slow = readout.analyze(_slots("B", "duel", 1000, gain_every=4, bury_seconds=3.5), arm="B", kind="duel",
                           deals=1000, names=names, rehearsal=False)
    assert slow["verdict"] == "FAIL" and slow["bar"]["ex_bury_p99"] == 3.5
    pilot = readout.analyze(_slots("B", "pilot", 20, gain_every=4), arm="B", kind="pilot", deals=20, names=names,
                             rehearsal=False)
    assert pilot["verdict"] == "PILOT_VALID" and "outcome" not in pilot


def _sealed_root(tmp_path, arm="B", kind="pilot", deals=20, dispatch="d" * 64, rehearsal=None):
    root = (tmp_path / "run").resolve()
    (root / "slots").mkdir(parents=True)
    seals = {}
    for seed, rec in _slots(arm, kind, deals).items():
        d = root / "slots" / str(seed)
        d.mkdir()
        seals[str(seed)] = worker.publish(d, json.dumps(rec))
    manifest = json.dumps(seals, sort_keys=True).encode()
    (root / "slot-seals.json").write_bytes(manifest)
    wiring = json.dumps(dict(arm=arm, exploiter_name=_names(arm)["ex"], defender_name=NAME,
                             unexplained_diff={"defender": [], "exploiter": []}), sort_keys=True).encode()
    (root / "wiring.json").write_bytes(wiring)
    seed0, reserved = arms.reservation(arm, kind)
    rehearsal = deals != reserved if rehearsal is None else rehearsal
    terminal = dict(schema="s170-terminal-v1", status="LANE DONE", root=str(root), arm=arm, kind=kind, rehearsal=rehearsal,
                    first_seed=seed0, deals=deals, reserved_deals=reserved, dispatch_sha256=dispatch,
                    exploiter_name=_names(arm)["ex"], defender_name=NAME,
                    play_cap_seconds=arms.play_cap(kind),
                    wiring_sha256=hashlib.sha256(wiring).hexdigest(),
                    manifest_sha256=hashlib.sha256(manifest).hexdigest())
    (root / "terminal.json").write_text(json.dumps(terminal, sort_keys=True) + "\n")
    return root, hashlib.sha256((root / "terminal.json").read_bytes()).hexdigest()


def test_sealed_reader_reads_once(tmp_path):
    root, tsha = _sealed_root(tmp_path)
    kw = dict(arm="B", kind="pilot", dispatch_sha256="d" * 64, terminal_sha256=tsha)
    first = sealed_reader.read_once(root, **kw)
    assert first["verdict"] == "PILOT_VALID" and first["rehearsal"] is False
    receipt = json.loads((root / "readout" / "receipt.json").read_text())
    assert receipt["terminal_sha256"] == tsha
    (root / "slots" / str(arms.reservation("B", "pilot")[0]) / "result.json").write_text("{}\n")
    assert sealed_reader.read_once(root, **kw) == first     # saved, never re-analysed


@pytest.mark.parametrize("change", [dict(arm="D"), dict(kind="duel"), dict(dispatch_sha256="e" * 64),
                                    dict(terminal_sha256="0" * 64), dict(deals=10)])
def test_sealed_reader_refuses_a_wrong_reservation(tmp_path, change):
    root, tsha = _sealed_root(tmp_path)
    kw = dict(arm="B", kind="pilot", dispatch_sha256="d" * 64, terminal_sha256=tsha)
    kw.update(change)
    with pytest.raises(ValueError):
        sealed_reader.read_once(root, **kw)
    assert not (root / "readout").exists()


def test_sealed_reader_refuses_a_tampered_slot(tmp_path):
    root, tsha = _sealed_root(tmp_path)
    slot = root / "slots" / str(arms.reservation("B", "pilot")[0]) / "result.json"
    slot.write_text(slot.read_text().replace('"complete"', '"complete" '))
    with pytest.raises(ValueError, match="seal mismatch"):
        sealed_reader.read_once(root, arm="B", kind="pilot", dispatch_sha256="d" * 64, terminal_sha256=tsha)


def test_supervisor_refuses_before_claiming(tmp_path):
    with pytest.raises(ValueError):
        supervisor.run_reserved(tmp_path / "r", "B", "pilot", [], "nothex", workers=1)
    with pytest.raises(ValueError):
        supervisor.run_reserved(tmp_path / "r", "B", "pilot", [], "a" * 64, workers=1, deals=21)
    assert not (tmp_path / "r").exists()


def test_worker_refuses_a_seed_outside_the_reservation(tmp_path):
    with pytest.raises(ValueError, match="outside"):
        worker.write_seed(arms.reservation("B", "duel")[0], tmp_path, dict(arm="B", kind="pilot", directories=[]))
    assert list(tmp_path.iterdir()) == []


def test_one_real_deal_persists_valid_receipts(tmp_path, package_dirs):
    arm, kind = "BD", "pilot"
    seed = arms.reservation(arm, kind)[0]
    _, digest = worker.write_seed(seed, tmp_path, dict(arm=arm, kind=kind, directories=package_dirs))
    raw = (tmp_path / str(seed) / "result.json").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == digest
    rec = json.loads(raw)
    names = {"ex": rec["names"]["ex"], "def": rec["names"]["defender"]}
    check, rows = readout.validate({seed: rec}, arm=arm, kind=kind, deals=1, names=names)
    assert check["verdict"] == "VALID", check["reasons"]
    for m in rec["mirrors"]:
        assert m["bury"]["receipt"]["model"] == (site_evidence.RT4 if m["bury"]["side"] == "ex" else site_evidence.G3)
        for d in m["declares"]:
            assert d["receipt"]["model"] == (site_evidence.RT4 if d["side"] == "ex" else site_evidence.G3)


@pytest.mark.parametrize("defect", ["dropped", "seat4", "no_log", "not_list", "extra", "short_log", "final_flag"])
def test_declaration_accounting_rejects_a_persisted_defect(defect):
    slots = _slots("D", "pilot", 4)
    m = slots[arms.reservation("D", "pilot")[0]]["mirrors"][0]
    if defect == "dropped":            # a declaration row removed after persistence
        m["declares"] = []
    elif defect == "seat4":
        m["declares"][0]["seat"] = 4
    elif defect == "no_log":
        del m["declare_calls"]
    elif defect == "not_list":
        m["declares"] = {"0": m["declares"][0]}
    elif defect == "extra":
        m["declares"].append(dict(m["declares"][0], call=5, seat=1))
    elif defect == "short_log":
        m["declare_calls"] = m["declare_calls"][:-1]
    elif defect == "final_flag":
        m["declares"][0]["final"] = True
    check, rows = readout.validate(slots, arm="D", kind="pilot", deals=4, names=_names("D"))
    assert check["verdict"] == "DEV_INVALID" and rows is None
    assert any("declar" in r for r in check["reasons"])


class _FakeBot:
    def __init__(self, admit, emit):
        self.admit, self.emit, self.last_declare_record = admit, emit, None

    def declare_gate(self, rnd, seat, final=False):
        return None, self.admit

    def decide_declare(self, rnd, seat, final=False):
        self.last_declare_record = _declare_record(True) if self.emit else None
        return None


@pytest.mark.parametrize("admit,emit,fault", [(True, False, "left no record"), (False, True, "without a gate admission"),
                                              (True, True, None), (False, False, None)])
def test_live_observer_logs_the_gate_independently_of_the_record(admit, emit, fault):
    from duel import declare_observer
    bot = _FakeBot(admit, emit)
    calls, declares = [], []
    observe = declare_observer(bot, bot.decide_declare, ["ex", "def", "ex", "def"], calls, declares)
    observe(None, 2, final=True)
    assert calls == [[0, 2, True, admit]]
    if not admit and not emit:
        assert declares == []
        return
    (d,) = declares
    assert (d["call"], d["seat"], d["side"], d["final"]) == (0, 2, "ex", True)
    if fault:
        assert fault in d["receipt"]["fault"]
    else:
        site_evidence.validate(d["receipt"], "declare", True)


def test_a_suppressed_record_fails_the_read():
    """An admitted call whose record the live observer never saw is a fault receipt, and the read refuses it."""
    from duel import declare_observer
    slots = _slots("D", "pilot", 4)
    m = slots[arms.reservation("D", "pilot")[0]]["mirrors"][0]
    bot = _FakeBot(True, False)
    declares = []
    declare_observer(bot, bot.decide_declare, ["ex", "def", "ex", "def"], [], declares)(None, 0)
    m["declares"][0]["receipt"] = declares[0]["receipt"]
    check, _ = readout.validate(slots, arm="D", kind="pilot", deals=4, names=_names("D"))
    assert check["verdict"] == "DEV_INVALID" and any("left no record" in r for r in check["reasons"])


def test_only_the_full_reservation_gets_a_strength_verdict():
    names = _names("B")
    short = readout.analyze(_slots("B", "duel", 2, gain_every=1), arm="B", kind="duel", deals=2, names=names,
                            rehearsal=True)
    assert short["verdict"] == "REHEARSAL_VALID" and "outcome" not in short and "bar" not in short
    flagged = readout.analyze(_slots("B", "duel", 1000, gain_every=4), arm="B", kind="duel", deals=1000, names=names,
                              rehearsal=True)
    assert flagged["verdict"] == "REHEARSAL_VALID"


def test_sealed_reader_rehearsal_duel_is_never_pass(tmp_path):
    root, tsha = _sealed_root(tmp_path, kind="duel", deals=2)
    result = sealed_reader.read_once(root, arm="B", kind="duel", dispatch_sha256="d" * 64, terminal_sha256=tsha, deals=2,
                                     rehearsal=True)
    assert result["verdict"] == "REHEARSAL_VALID" and result["rehearsal"] is True


@pytest.mark.parametrize("tamper", ["reader_sha256", "analysis_sha256", "result_kind", "result_deals", "schema"])
def test_saved_result_is_reused_only_with_matching_code_and_reservation(tmp_path, tamper):
    root, tsha = _sealed_root(tmp_path)
    kw = dict(arm="B", kind="pilot", dispatch_sha256="d" * 64, terminal_sha256=tsha)
    sealed_reader.read_once(root, **kw)
    assert sealed_reader.read_once(root, saved_only=True, **kw)["verdict"] == "PILOT_VALID"
    receipt_path = root / "readout" / "receipt.json"
    receipt = json.loads(receipt_path.read_text())
    if tamper in ("reader_sha256", "analysis_sha256"):
        receipt[tamper] = "0" * 64
    elif tamper == "schema":
        receipt[tamper] = "other"
    else:
        result_path = root / "readout" / "result.json"
        result = json.loads(result_path.read_text())
        result[tamper.split("_")[1]] = "duel" if tamper == "result_kind" else 19
        raw = json.dumps(result, sort_keys=True).encode()
        result_path.write_bytes(raw)
        receipt["result_sha256"] = hashlib.sha256(raw).hexdigest()
    receipt_path.write_text(json.dumps(receipt))
    with pytest.raises(ValueError):
        sealed_reader.read_once(root, saved_only=True, **kw)
    with pytest.raises(ValueError):
        sealed_reader.read_once(root, **kw)
    assert len(list((root / "slots").iterdir())) == 20      # completed slots are kept


def test_saved_only_never_claims(tmp_path):
    root, tsha = _sealed_root(tmp_path)
    with pytest.raises(ValueError, match="no saved result"):
        sealed_reader.read_once(root, arm="B", kind="pilot", dispatch_sha256="d" * 64, terminal_sha256=tsha,
                                saved_only=True)
    assert not (root / "readout").exists()


def _read_mutated(tmp_path, mutate, kind="pilot", deals=20):
    """Seal ``_slots`` after ``mutate`` and read them through the sealed reader."""
    real = _slots

    def mutated(arm, k, n, **kw):
        slots = real(arm, k, n, **kw)
        mutate(slots[arms.reservation(arm, k)[0]]["mirrors"][0])
        return slots
    globals()["_slots"] = mutated
    try:
        root, tsha = _sealed_root(tmp_path, kind=kind, deals=deals)
    finally:
        globals()["_slots"] = real
    return sealed_reader.read_once(root, arm="B", kind=kind, dispatch_sha256="d" * 64, terminal_sha256=tsha,
                                   deals=deals, rehearsal=deals != arms.reservation("B", kind)[1])


@pytest.mark.parametrize("value", [-1, -0.5, True, float("nan"), float("inf"), "0.2", None, "missing"])
@pytest.mark.parametrize("where", ["bury", "declare"])
def test_invalid_timing_is_invalid_through_the_sealed_result(tmp_path, where, value):
    def mutate(m):
        target = m["bury"] if where == "bury" else m["declares"][0]
        if value == "missing":
            del target["seconds"]
        else:
            target["seconds"] = value
    result = _read_mutated(tmp_path, mutate)
    assert result["verdict"] == "DEV_INVALID" and "descriptive" not in result
    assert any("seconds" in r for r in result["validity"]["reasons"])


def test_negative_bury_time_cannot_pass_a_full_duel(tmp_path):
    result = _read_mutated(tmp_path, lambda m: m["bury"].update(seconds=-1.0), kind="duel", deals=1000)
    assert result["verdict"] == "DEV_INVALID" and "outcome" not in result


@pytest.mark.parametrize("value", [False, 0.0])
@pytest.mark.parametrize("where", ["bury", "declare", "call", "banker"])
def test_seat_and_call_ids_are_exact_integers(tmp_path, where, value):
    def mutate(m):
        if where == "bury":
            m["bury"]["seat"] = value
        elif where == "declare":
            m["declares"][0]["seat"] = value
        elif where == "call":
            m["declares"][0]["call"] = value
            m["declare_calls"][0][0] = value
        else:
            m["banker"] = value
    result = _read_mutated(tmp_path, mutate)
    assert result["verdict"] == "DEV_INVALID" and "descriptive" not in result


def test_declare_details_keep_skipped_calls_and_the_original_stage_evidence():
    from types import SimpleNamespace
    from duel import declare_observer

    bot = _FakeBot(False, False)
    bot._declare_gate_name = lambda rnd, seat, final, heuristic: "final" if final else None
    rnd = SimpleNamespace(declare_options=lambda seat: [["S2"]])
    calls, declares, details = [], [], []

    def decide(rnd, seat, final=False):
        cards = bot.decide_declare(rnd, seat, final)
        if bot.last_declare_record:
            bot.last_declare_record.update(gate="final", served_bury={"applied": False},
                                           leaf_first_trick="policy", leaf_first_trick_fallbacks=0)
        return cards

    observe = declare_observer(bot, decide, ["ex"] * 4, calls, declares, details=details)
    observe(rnd, 1)
    bot.admit = bot.emit = True
    observe(rnd, 1, final=True)
    assert [r["expected_gate"] for r in details] == [None, "final"]
    assert all(r["seconds"] >= 0 and r["has_option"] for r in details)
    assert [r["call"] for r in details] == [0, 1]
    assert len(declares) == 1
    assert declares[0]["call"] == 1 and declares[0]["gate"] == "final"
    assert declares[0]["served_bury"] == {"applied": False}
    assert declares[0]["leaf_first_trick"] == "policy" and declares[0]["leaf_first_trick_fallbacks"] == 0


@pytest.mark.parametrize("deals,reps", [(1, 3), (37, 257), (3920, 129)])
def test_bootstrap_preserves_every_resample(deals, reps):
    values = np.arange(deals, dtype=float) / 7 - 2
    indices = np.random.default_rng(1).integers(0, deals, size=(reps, deals))
    expected = values[indices].mean(axis=1)
    np.testing.assert_array_equal(readout._bootstrap_means(values, reps), expected)
