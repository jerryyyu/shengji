"""The stack screen and its capacity fixture remain separate at each entry point."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import arms
import sealed_reader
import supervisor
import worker
from dev.r55stack import stack_readout, stack_round
from shengji import seeds
from test_s170 import _mirror
from test_stack_round import FIRST_SEED, mirrors, package_sides


def test_screen_and_fixture_reservations_do_not_overlap():
    lo, n = arms.reservation("STACK", "capacity")
    screen, deals = arms.reservation("STACK", "screen")
    entry = json.loads((Path(__file__).resolve().parents[2] /
                        "server/runs/seed_windows.d/r55-stack-screen-2731000000.json").read_text())
    assert (lo, n) == (FIRST_SEED, 8)
    assert lo + n < screen and deals == entry["clusters"] == 3920
    assert entry["span"] == [screen, screen + deals]
    with pytest.raises(ValueError):
        arms.reservation("STACK", "confirmation")


def test_rescreen_has_its_own_numeric_reservation():
    seed0, deals = arms.reservation("STACK", "screen_v2")
    assert (seed0, deals) == (2732000000, 3920)
    registry = seeds.load(Path(__file__).resolve().parents[2] / "server/runs/seed_windows.json")
    [reservation] = seeds.overlaps(registry, seed0, deals)
    assert reservation["name"] == "r55-stack-screen-2732000000"
    assert reservation["purpose"] == "screen"
    assert reservation["span"] == [seed0, seed0 + deals]
    with pytest.raises(arms.ArmError):
        arms.reservation("BD", "screen_v2")


def test_served_belief_stack_owns_a_fresh_screen_and_separate_rehearsal(tmp_path):
    arm = arms.REDUCED_STACK_ARM
    seed0, deals = arms.reservation(arm, "screen")
    assert (seed0, deals) == (2733000000, 3920)
    registry = seeds.load(Path(__file__).resolve().parents[2] / "server/runs/seed_windows.json")
    [entry] = seeds.overlaps(registry, seed0, deals)
    assert (entry["name"], entry["purpose"], entry["span"]) == (
        "r55-served-belief-stack-2733000000", "screen", [seed0, seed0 + deals])
    confirm_seed, confirm_deals = arms.reservation(arm, "confirmation")
    assert (confirm_seed, confirm_deals) == (2735000000, 7840)
    assert seed0 + deals <= confirm_seed
    with pytest.raises(arms.ArmError):
        arms.reservation(arm, arms.STACK_RESCREEN_KIND)
    with pytest.raises(arms.ArmError):
        arms.reservation(arm, "confirmation_pilot")
    with pytest.raises(ValueError, match="separate capacity"):
        supervisor.run_reserved(tmp_path / "run", arm, "screen", [], "a" * 64, workers=1, deals=2, rehearsal=True)
    assert not (tmp_path / "run").exists()


@pytest.mark.parametrize(("arm", "kind", "count_key", "bar", "verdict"), [
    (arms.STACK_ARM, arms.STACK_RESCREEN_KIND, "SCREEN_DEALS", {"mean": 0.005, "lb80": 0}, "PASS"),
    (arms.REDUCED_STACK_ARM, "confirmation", "CONFIRM_DEALS", {"mean": 0.005, "lb95_two_sided": 0}, "FAIL"),
])
def test_stack_reservation_runs_through_sealed_producer_and_reader(tmp_path, monkeypatch,
                                                                  arm, kind, count_key, bar, verdict):
    monkeypatch.setattr(arms, count_key, 3)
    seed0, deals = arms.reservation(arm, kind)
    names = stack_round.arm_names(arm)
    wiring = dict(arm=arm, defender_name=names["def"], exploiter_name=names["ex"],
                  unexplained_diff={"defender": [], "exploiter": []})
    monkeypatch.setattr(arms, "side_envs", lambda _arm, _directories: ({}, {}, wiring))
    sides = SimpleNamespace(name=names["def"]), SimpleNamespace(name=names["ex"])
    monkeypatch.setattr(worker, "sides", lambda _arm, _directories: sides)
    monkeypatch.setattr(supervisor, "ProcessPoolExecutor",
                        lambda **kw: ThreadPoolExecutor(max_workers=kw["max_workers"]))
    monkeypatch.setattr(supervisor, "_bounded_seed", lambda write, seed, slots, ctx, _: write(seed, slots, ctx))
    called = []

    def fixture_pair(seed, first_seed, _defender, _exploiter):
        called.append((seed, first_seed))
        attacker_points = 50 if seed == first_seed else 120
        rows = [_mirror(0, "BD", kind=kind), _mirror(1, "BD", attacker_points=attacker_points, kind=kind)]
        for row in rows:
            row.update(names=names, declare_details=[dict(expected_gate="every")])
        return rows

    monkeypatch.setattr(stack_round, "play_pair", fixture_pair)
    monkeypatch.setattr(stack_round, "validate_diagnostics", lambda _r, _seed, _first, **_options: {
        side: dict(stack_round._timing_stats(), belief_sampling={}) for side in ("def", "ex")})
    root = (tmp_path / "run").resolve()
    dispatch = "a" * 64
    args = ["--arm", arm, "--dispatch-sha256", dispatch]
    supervisor.main([*args, "--root", str(root), "--kind", kind, "--workers", "1",
                     "--package-dir", str(tmp_path)])
    assert called == [(seed, seed0) for seed in range(seed0, seed0 + deals)]
    terminal_raw = (root / "terminal.json").read_bytes()
    terminal = json.loads(terminal_raw)
    assert terminal["status"] == "LANE DONE"
    assert terminal["first_seed"] == seed0 and terminal["kind"] == kind
    assert terminal["play_cap_seconds"] == 300
    assert terminal["deals"] == terminal["reserved_deals"] == deals
    assert terminal["rehearsal"] is False
    read_args = [str(root), *args, "--terminal-sha256", hashlib.sha256(terminal_raw).hexdigest()]
    with pytest.raises(ValueError, match="terminal does not match the reservation"):
        sealed_reader.main([*read_args, "--kind", "screen"])
    assert not (root / "readout").exists()
    assert sealed_reader.main([*read_args, "--kind", kind]) == 0
    result = json.loads((root / "readout" / "result.json").read_bytes())
    assert (result["kind"], result["verdict"], result["deals"]) == (kind, verdict, deals)
    assert result["bar"] == bar
    levels = result["outcome"]["levels"]
    assert levels["mean"] >= 0.005 and levels["lb80"] > 0 and levels["ci95"][0] == 0
    (root / "slots" / str(seed0) / "result.json").write_text("{}")
    assert sealed_reader.main([*read_args, "--kind", kind, "--saved-only"]) == 0


def test_streaming_reader_refuses_bad_round_before_emitting_strength(mirrors):
    names = stack_round.arm_names()
    raw = json.loads(json.dumps(mirrors))
    raw[1]["level_change"] = -1
    record = dict(seed=FIRST_SEED, status="complete", arm="STACK", kind="capacity",
                  names=dict(ex=names["ex"], defender=names["def"]), mirrors=raw)
    result = stack_readout.analyze([(FIRST_SEED, record)], first_seed=FIRST_SEED, deals=1,
                                   names=names, kind="capacity", rehearsal=True)
    assert result["verdict"] == "DEV_INVALID" and "outcome" not in result
    assert "outcome_consistency" in str(result["validity"]["reasons"])


@pytest.mark.parametrize(("arm", "kind"), [
    (arms.STACK_ARM, "screen"),
    (arms.STACK_ARM, arms.STACK_RESCREEN_KIND),
    (arms.REDUCED_STACK_ARM, "confirmation"),
])
def test_stack_strength_refuses_a_rehearsal_before_creating_or_opening_a_root(tmp_path, arm, kind):
    with pytest.raises(ValueError, match="separate capacity"):
        supervisor.run_reserved(tmp_path / "run", arm, kind, [], "a" * 64,
                                workers=1, deals=2, rehearsal=True)
    assert not (tmp_path / "run").exists()
    with pytest.raises(ValueError, match="separate capacity"):
        sealed_reader.read_once(tmp_path.resolve(), arm=arm, kind=kind, rehearsal=True,
                                deals=2, dispatch_sha256="a" * 64, terminal_sha256="b" * 64)


def _synthetic_stack_slot(seed):
    names = stack_round.arm_names()
    rows = [_mirror(mirror, "BD", kind="screen") for mirror in (0, 1)]
    for row in rows:
        row.update(round_kind="first", trump_rank="2", planned_banker=None, names=names)
        row["bury"].update(model_worlds=32, belief_fallbacks=0, belief_error=None,
                           leaf_first_trick="heuristic", leaf_first_trick_fallbacks=0)
        row["declares"][0].update(gate="heuristic", leaf_first_trick="heuristic", leaf_first_trick_fallbacks=0)
        row["declare_details"] = [
            dict(call=index, seat=seat, side="ex" if seat % 2 == row["ex_team"] else "def",
                 final=final, has_option=admitted, seconds=0.1, expected_gate="heuristic" if admitted else None)
            for index, seat, final, admitted in row["declare_calls"]
        ]
        row.update(plays=[], exact_by_play=[], play_stages=[])
        for trick in range(25):
            hand = 25 - trick
            for seat in range(4):
                treated = seat % 2 == row["ex_team"]
                proposal = stack_round.s167_readout.s167_arms.FAITHFUL_PROPOSAL if treated else None
                row["plays"].append(["ex" if treated else "def", "search", 64, 0, .05])
                row["exact_by_play"].append([seat, trick, seat, hand, 1, 1, False, None])
                row["play_stages"].append(dict(
                    belief=[proposal, 64, None, 0, 0, 0 if treated else None, 64 if treated else None, 1],
                    lead=["single_candidate" if seat == 0 and hand <= 7 else "ineligible", None, 0, None],
                ))
    return dict(seed=seed, status="complete", arm="STACK", kind="capacity",
                names=dict(ex=names["ex"], defender=names["def"]), mirrors=rows)


@pytest.mark.parametrize(("error", "expected"), [
    (None, None),
    ("BeliefHistoryError", "BeliefHistoryError"),
    ("BeliefHistoryError\nraw card data", "redacted"),
    ("X" * 65, "redacted"),
])
def test_streaming_reader_reports_first_belief_fault_and_missing_exposure(error, expected):
    seed, _ = arms.reservation("STACK", "capacity")
    record = _synthetic_stack_slot(seed)
    row = record["mirrors"][0]
    for index, play in enumerate(row["plays"]):
        if play[0] == "def":
            row["play_stages"][index]["belief"] = [None, 0, None, 0, 0, None, None, 0]
    if error is not None:
        row["play_stages"][0]["belief"][0] = None
        row["plays"][2][3] = 1
        row["play_stages"][2]["belief"][2] = error
    result = stack_readout.analyze([(seed, record)], first_seed=seed, deals=1,
                                   names=stack_round.arm_names(), kind="capacity", rehearsal=True)
    assert result["verdict"] == "DEV_INVALID" and "outcome" not in result
    reason = result["reason"]
    assert "def model_faults=0, witnessed_draws=0" in reason
    if expected is None:
        assert "first_affected_play" not in reason
    else:
        assert "ex model_faults=1, witnessed_draws=48, fallback_belief=1, fallback_belief_error=1" in reason
        assert "fallback_proposal=1" in reason
        assert f"first_affected_play=0, first_error_play=2, error_class={expected}" in reason
        if error != expected:
            assert error not in reason


def test_streaming_reader_reports_defender_belief_fallback_with_exposure():
    seed, _ = arms.reservation("STACK", "capacity")
    record = _synthetic_stack_slot(seed)
    record["mirrors"][0]["plays"][1][3] = 1

    result = stack_readout.analyze([(seed, record)], first_seed=seed, deals=1,
                                   names=stack_round.arm_names(), kind="capacity", rehearsal=True)

    assert result["verdict"] == "DEV_INVALID" and "outcome" not in result
    assert "def model_faults=1, witnessed_draws=49, fallback_belief=1, first_affected_play=1" in result["reason"]


def test_rescreen_worker_refuses_the_legacy_first_seed(tmp_path):
    old_seed, _ = arms.reservation("STACK", "screen")
    with pytest.raises(ValueError, match="outside the STACK screen_v2 reservation"):
        worker.write_seed(old_seed, tmp_path, dict(arm="STACK", kind=arms.STACK_RESCREEN_KIND))
    assert list(tmp_path.iterdir()) == []
