"""Exercise the reduced stack's sealed producer and validity reader."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import json
import os

import pytest

import arms
import s167_readout
import sealed_reader
import supervisor
from dev.r55stack import stack_readout
from shengji.engine import fast


@pytest.mark.parametrize("kind", ("capacity", "confirmation"))
def test_served_belief_stack_uses_both_pinned_samplers(tmp_path, monkeypatch, kind):
    package_dirs = [part for part in os.environ.get("S170_PACKAGE_DIRS", "").split(os.pathsep) if part]
    if not package_dirs:
        if os.environ.get("SHENGJI_REQUIRE_PV_PACKAGE") == "1":
            pytest.fail("S170_PACKAGE_DIRS is required")
        pytest.skip("set S170_PACKAGE_DIRS to the R55 package directories")
    if not fast.is_active():
        pytest.skip("eight-card stack requires the compiled engine")

    arm = arms.REDUCED_STACK_ARM
    rehearsal = kind == "capacity"
    if not rehearsal:
        # Run the full producer/reader path on two non-reserved test deals.
        monkeypatch.setattr(arms, "REDUCED_STACK_CONFIRM_SEED0", arms.STACK_CAPACITY_SEED0)
        monkeypatch.setattr(arms, "CONFIRM_DEALS", 2)
    seed, _ = arms.reservation(arm, kind)
    root = tmp_path / kind
    dispatch = "a" * 64
    monkeypatch.setattr(supervisor, "ProcessPoolExecutor",
                        lambda **kw: ThreadPoolExecutor(max_workers=kw["max_workers"]))
    monkeypatch.setattr(supervisor, "_bounded_seed", lambda write, s, slots, ctx, _: write(s, slots, ctx))
    terminal = supervisor.run_reserved(root, arm, kind, package_dirs, dispatch,
                                       workers=1, deals=2, rehearsal=rehearsal)
    assert (terminal["status"], terminal["first_seed"], terminal["arm"]) == ("LANE DONE", seed, arm)
    wiring = json.loads((root / "wiring.json").read_bytes())
    assert wiring["overrides"] == ["ubv", "udv", "vde", "xf8any", "pfs"]
    read_args = dict(arm=arm, kind=kind, deals=2, rehearsal=rehearsal, dispatch_sha256=dispatch,
                     terminal_sha256=hashlib.sha256((root / "terminal.json").read_bytes()).hexdigest())
    result = sealed_reader.read_once(root, **read_args)
    if rehearsal:
        assert result["verdict"] == "REHEARSAL_VALID", result
        assert "outcome" not in result
    else:
        assert result["verdict"] in ("PASS", "FAIL"), result
        assert result["outcome"]["levels"]["n"] == 2
        assert result["bar"] == {"mean": 0.005, "lb95_two_sided": 0}
    for side in ("def", "ex"):
        sampling = result["counts"][side]["belief_sampling"]
        assert sampling["model_faults"] == 0 and sampling["witnessed_draws"] > 0
        assert sampling["unchecked_worlds"] >= sampling["decisions_unchecked"] >= 0
        assert sampling["fill_worlds"] >= 0
    assert sealed_reader.read_once(root, saved_only=True, **read_args) == result

    records = [(deal, json.loads((root / "slots" / str(deal) / "result.json").read_bytes()))
               for deal in range(seed, seed + 2)]
    for side in ("def", "ex"):
        faulted = deepcopy(records)
        row = faulted[0][1]["mirrors"][0]
        index = next(i for i, (play, stage) in enumerate(zip(row["plays"], row["play_stages"], strict=True))
                     if play[0] == side and stage["belief"][-1] > 0)
        row["plays"][index][3] = 1
        row["play_stages"][index]["belief"][2] = "ValueError"
        invalid = stack_readout.analyze(faulted, first_seed=seed, deals=2, names=arms.expected_names(arm),
                                        kind=kind, rehearsal=rehearsal, arm=arm)
        assert invalid["verdict"] == "DEV_INVALID" and "outcome" not in invalid
        assert f"{side} model_faults=1, witnessed_draws=" in invalid["reason"]
        assert f"first_error_play={index}, error_class=ValueError" in invalid["reason"]


@pytest.mark.parametrize("side", ["def", "ex"])
def test_served_belief_evidence_distinguishes_unchecked_worlds_from_faults(side):
    fallbacks = Counter()
    repeats = {side: Counter()}
    faults = Counter()
    exposure = Counter()

    def check(*, belief=0, proposal=None, proposed=64, error=None, unchecked=3, fill=0, valid=None):
        play = [side, "search", 64, belief, 0.05, proposal, proposed, error, unchecked, fill,
                0 if valid is not None else None, valid, 1, 0, 1]
        return s167_readout._play_reasons("mirror", 2, play, side, fallbacks,
                                         repeats, faults, exposure, faithful_exploiter=False)

    assert check(proposed=61, fill=3) == []
    assert exposure[side] == 1
    assert repeats[side] == {"unchecked_worlds": 3, "decisions_unchecked": 1, "fill_worlds": 3}
    assert not fallbacks and not faults
    assert "history-valid counts" in check(valid=64)[0]
    assert "proposal ID" in check(proposal="faithful")[0]
    assert "proposed no worlds" in check(proposed=0)[0]
    assert "cannot supply the base draw" in check(proposed=61)[0]
    assert check(belief=1, proposed=0, error="ValueError") == []
    assert faults[side] == fallbacks["belief_error"] == exposure[side] == 1
