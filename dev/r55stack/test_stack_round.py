"""Focused stack producer checks against the common screen and diagnostic readers."""

from collections import Counter
from copy import deepcopy
import json
import os

import pytest

import readout
from dev.r55stack import stack_round as stack
from shengji.engine import fast
from shengji.train import pv_exact_follow
from scripts.expert_labels import validity

FIXTURE_SEED = 1011400000
FIRST_SEED = FIXTURE_SEED - 1


@pytest.fixture(scope="module")
def package_sides():
    package_dirs = tuple(p for p in os.environ.get("S170_PACKAGE_DIRS", "").split(os.pathsep) if p)
    if not package_dirs:
        if os.environ.get("SHENGJI_REQUIRE_PV_PACKAGE") == "1":
            pytest.fail("S170_PACKAGE_DIRS is required")
        pytest.skip("set S170_PACKAGE_DIRS to the R55 package directories")
    if not fast.is_active():
        pytest.skip("eight-card stack requires the compiled engine")
    return stack.sides(package_dirs)


@pytest.fixture(scope="module")
def mirrors(tmp_path_factory, package_sides):
    result = stack.play_pair(FIXTURE_SEED, FIRST_SEED, *package_sides)
    path = tmp_path_factory.mktemp("stack-round") / "mirrors.json"
    path.write_text(json.dumps(dict(seed=FIXTURE_SEED, first_seed=FIRST_SEED, mirrors=result), allow_nan=False))
    return json.loads(path.read_text())["mirrors"]


def validate_slot(seed, mirrors, **kwargs):
    names = stack.arm_names()
    slots = {seed: dict(schema="s170-seed-v1", status="complete", arm="STACK", kind="screen_pilot",
                       seed=seed, names={"ex": names["ex"], "defender": names["def"]}, mirrors=mirrors)}
    return readout.validate_mirrors(
        slots, arm="STACK", kind="screen_pilot", seed0=seed, deals=1, names=names,
        sites={"bury", "declare"}, suffix=None, play_cap=300, **kwargs)


def test_real_stack_mirrors_pass_common_and_treatment_guards(mirrors):
    result, rows = validate_slot(FIXTURE_SEED, mirrors)
    assert result["verdict"] == "VALID", result
    assert len(rows) == 2
    assert [row["round_kind"] for row in mirrors] == ["fixed_banker", "fixed_banker"]
    assert [row["mirror"] for row in mirrors] == [0, 1]
    assert {row["bury"]["side"] for row in mirrors} == {"ex", "def"}
    timings = [stack.validate_diagnostics(row, FIXTURE_SEED, FIRST_SEED) for row in mirrors]
    for side in ("def", "ex"):
        for stage in ("follow", "exact_lead", "exact_follow_solve", "declare", "bury", "declare_total"):
            assert any(t[side]["seconds"][stage] for t in timings), (side, stage)
        assert all(not any(t[side]["fallbacks"].values()) for t in timings)
    assert any(t["ex"]["seconds"]["exact_eight"] for t in timings)
    assert all(not t["def"]["seconds"]["exact_eight"] for t in timings)
    assert any(detail["expected_gate"] == "every" for row in mirrors for detail in row["declare_details"])


@pytest.mark.parametrize("change, message", [
    ("stage", "missing play stage"), ("bury", "bury belief"),
    ("declare", "missing timing"), ("follow_clock", "malformed timing"),
    ("faithful", "belief draw faults"), ("exact_worlds", "incomplete legacy"),
])
def test_round_diagnostics_fail_closed(mirrors, change, message):
    row = deepcopy(mirrors[0])
    if change == "stage":
        row["play_stages"].pop()
    elif change == "bury":
        row["bury"]["belief_fallbacks"] = 1
    elif change == "declare":
        row["declare_details"].pop()
    elif change == "follow_clock":
        row["plays"][0][4] = False
    elif change == "faithful":
        for play, stage in zip(row["plays"], row["play_stages"], strict=True):
            if play[0] == "ex" and stage["belief"][-1] == 1:
                stage["belief"][0] = None
                break
    else:
        stage = next(s["legacy_follow"] for s in row["play_stages"]
                     if "legacy_follow" in s and s["legacy_follow"][2] is None)
        stage[1] -= 1
    with pytest.raises(ValueError, match=message):
        stack.validate_diagnostics(row, FIXTURE_SEED, FIRST_SEED)


def test_legacy_clock_measures_a_solver_that_refuses(monkeypatch):
    def refuses(*_args, **_kwargs):
        raise ValueError("solver refused")

    monkeypatch.setattr(pv_exact_follow, "rerank_follow", refuses)
    clock = stack.LegacyFollowClock()
    with pytest.raises(ValueError, match="solver refused"):
        clock()
    assert clock.seconds >= 0


def test_pooled_fault_ceilings_accept_a_deal_without_control_declarations(mirrors, package_sides):
    seed = 1011400001
    first_seed = seed - 1
    unbalanced = stack.play_pair(seed, first_seed, *package_sides)
    assert all(d["side"] == "ex" for row in unbalanced for d in row["declares"])
    counts = {side: Counter() for side in readout.SIDES}
    partial, rows = validate_slot(seed, unbalanced, cohort_counts=counts)
    assert partial["verdict"] == "VALID", partial
    assert counts["def"]["declares"] == 0
    assert len(rows) == 2
    for row in unbalanced:
        stack.validate_diagnostics(row, seed, first_seed)
    populated, _ = validate_slot(FIXTURE_SEED, mirrors, cohort_counts=counts)
    assert populated["verdict"] == "VALID", populated
    assert counts["def"]["declares"] > 0
    assert validity.arm_fault_ceilings(counts, readout.CEILINGS, arms=readout.SIDES)["verdict"] == "VALID"


def test_budget_can_skip_solver_and_still_counts_the_abandonment():
    summary = stack._timing_stats()
    stack._exact_stages(summary, {"lead": ["skipped_budget", None, 0, None]},
                        [0, 12, 0, 7, 1, 2, False, None])
    stack._exact_stages(summary, {"lead": ["ineligible", None, 0, None],
                                 "legacy_follow": [None, None, "soft_budget", 0, 64]},
                        [1, 12, 1, 7, 1, 2, True, None])
    assert summary["abandoned"]["exact_lead"] == summary["abandoned"]["exact_follow"] == 1
    assert summary["seconds"]["exact_lead"] == summary["seconds"]["exact_follow_solve"] == []
    with pytest.raises(ValueError, match="invalid legacy exact follow abandonment"):
        stack._exact_stages(summary, {"lead": ["ineligible", None, 0, None],
                                     "legacy_follow": [None, None, "soft_budget", 1, 64]},
                            [1, 12, 1, 7, 1, 2, True, None])


@pytest.mark.parametrize("entry, audit, message", [
    ({"lead": ["abandoned", .1, None, "error"]},
     [0, 12, 0, 7, 1, 2, False, None], "invalid exact lead abandonment"),
    ({"lead": ["ineligible", None, 0, None], "legacy_follow": [.1, None, "error", 0, 64]},
     [1, 12, 1, 7, 1, 2, True, None], "invalid legacy exact follow abandonment"),
])
def test_exact_solver_exceptions_are_not_budget_abandonments(entry, audit, message):
    with pytest.raises(ValueError, match=message):
        stack._exact_stages(stack._timing_stats(), entry, audit)
