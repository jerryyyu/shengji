"""The stack screen and its capacity fixture remain separate at each entry point."""
import json
from pathlib import Path

import pytest

import arms
import sealed_reader
from dev.r55stack import stack_readout, stack_round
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


def test_stack_reader_refuses_a_screen_rehearsal_before_open(tmp_path):
    with pytest.raises(ValueError, match="separate capacity"):
        sealed_reader.read_once(tmp_path.resolve(), arm="STACK", kind="screen", rehearsal=True,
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
