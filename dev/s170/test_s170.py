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

import pytest

import arms
import readout
import sealed_reader
import site_evidence
import supervisor
import worker
from shengji.eval import served_config

REPO = Path(__file__).resolve().parents[2]
DIRS = [d for d in os.environ.get("S170_PACKAGE_DIRS", "").split(os.pathsep) if d]
NAME = "pv-search-r55"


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
    assert defender["SHENGJI_BOT"] == served_config.fly_env()["SHENGJI_BOT"]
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


def _mirror(mirror, arm, attacker_points=50, bury_seconds=0.2):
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
                declares=[dict(seat=0, side=side, final=False, seconds=0.1, evaluated=True, worlds=64, completed=64,
                               fallback_reason=None, receipt=site_evidence.project("declare", decl_rec))],
                bury=dict(seat=0, side=side, seconds=bury_seconds, fallback_reason=None, buried=["x"],
                          receipt=site_evidence.project("bury", bury_rec)),
                plays=[[s, "search", 64, 0, 0.05] for s in ("ex", "def") for _ in range(25)],
                declare_worlds={"ex": 64, "def": 64}, names={"ex": NAME + arms.ARMS[arm][1], "def": NAME})


def _slots(arm, kind, deals, gain_every=0, bury_seconds=0.2):
    seed0, _ = arms.reservation(arm, kind)
    out = {}
    for i in range(deals):
        m1_points = 80 if gain_every and i % gain_every == 0 else 50
        out[seed0 + i] = dict(schema="s170-seed-v1", seed=seed0 + i, arm=arm, kind=kind, status="complete",
                              names=dict(ex=NAME + arms.ARMS[arm][1], defender=NAME),
                              mirrors=[_mirror(0, arm, bury_seconds=bury_seconds),
                                       _mirror(1, arm, attacker_points=m1_points)])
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
    passing = readout.analyze(_slots("B", "duel", 1000, gain_every=4), arm="B", kind="duel", deals=1000, names=names)
    assert passing["verdict"] == "PASS" and passing["outcome"]["levels"]["mean"] == pytest.approx(0.125)
    flat = readout.analyze(_slots("B", "duel", 1000, gain_every=0), arm="B", kind="duel", deals=1000, names=names)
    assert flat["verdict"] == "FAIL" and flat["outcome"]["levels"]["mean"] == 0
    slow = readout.analyze(_slots("B", "duel", 1000, gain_every=4, bury_seconds=3.5), arm="B", kind="duel",
                           deals=1000, names=names)
    assert slow["verdict"] == "FAIL" and slow["bar"]["ex_bury_p99"] == 3.5
    pilot = readout.analyze(_slots("B", "pilot", 20, gain_every=4), arm="B", kind="pilot", deals=20, names=names)
    assert pilot["verdict"] == "PILOT_VALID" and "outcome" not in pilot


def _sealed_root(tmp_path, arm="B", kind="pilot", deals=20, dispatch="d" * 64):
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
    terminal = dict(schema="s170-terminal-v1", status="LANE DONE", root=str(root), arm=arm, kind=kind,
                    first_seed=seed0, deals=deals, reserved_deals=reserved, dispatch_sha256=dispatch,
                    exploiter_name=_names(arm)["ex"], defender_name=NAME,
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
