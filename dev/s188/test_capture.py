from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from dev.s188 import capture
from dev.s170 import site_evidence


def leaf(card):
    trick = SimpleNamespace(leader=0, winner=2, points=10,
                            plays=[SimpleNamespace(seat=0, cards=[card])])
    return SimpleNamespace(
        phase="play", history=[trick], banker=0, trump_rank="2", trump_suit="H",
        trump_is_nt=False, declaration=None, hands=[[], [card], [], []],
        buried=["C3"], turn=2, attacker_points=10,
    )


def test_leaf_digest_keeps_order_batch_boundaries_candidates_and_scoring_seat():
    a, b = leaf("C4"), leaf("C5")
    digest, scores = capture._pack_calls([([a, b], [0, 1], np.array([.25, .5]))], "X")
    assert scores == [.25, .5]
    alternatives = [
        ([([b, a], [0, 1], np.array([.25, .5]))], "X"),
        ([([a], [0], np.array([.25])), ([b], [1], np.array([.5]))], "X"),
        ([([a, b], [0, 1], np.array([.25, .5]))], "Y"),
        ([([a, b], [1, 0], np.array([.25, .5]))], "X"),
    ]
    for calls, candidates in alternatives:
        assert capture._pack_calls(calls, candidates)[0] != digest
    assert capture._pack_calls([([a, b], [0, 1], np.array([.26, .5]))], "X")[0] == digest


@pytest.mark.parametrize("scores", [np.array([np.nan]), np.array([[1.]]), np.array([])])
def test_malformed_or_nonfinite_leaf_values_refused(scores):
    with pytest.raises(ValueError, match="non-finite|coverage"):
        capture._pack_calls([([leaf("C4")], [0], scores)], None)


def test_admission_refuses_hidden_fallback_and_unadmitted_scoring(monkeypatch):
    monkeypatch.setitem(sys.modules, "site_evidence", site_evidence)
    bot = SimpleNamespace(last_declare_record=None, value_declare_worlds=64)
    assert capture._check_receipt(bot, "declare", 2, False, [], False, []) == (None, 0)
    with pytest.raises(ValueError, match="unadmitted"):
        capture._check_receipt(bot, "declare", 2, False, [], False, [object()])
    bot.last_declare_record = dict(
        evaluated=True, worlds=64, worlds_completed=64, outcome_means=[0.], outcomes="2:D=PASS",
        fallback_reason=None, model_ids={"value": "e2951d35"}, seat=2, final=False, played="PASS",
        leaf_first_trick_fallbacks=0, unified_value=dict(package="e2951d35", rows=64,
                                                       trunk_forwards=64, error=None),
    )
    assert capture._check_receipt(bot, "declare", 2, False, [], True, []) == ("2:D=PASS", 64)
    bot.last_declare_record["leaf_first_trick_fallbacks"] = 1
    with pytest.raises(ValueError, match="fallback"):
        capture._check_receipt(bot, "declare", 2, False, [], True, [])
    bot.last_declare_record["worlds_completed"] = 63
    with pytest.raises(ValueError, match="incomplete declaration"):
        capture._check_receipt(bot, "declare", 2, False, [], True, [])


def test_wrong_checkout_head_refused_before_package_access(tmp_path):
    cmd = [
        sys.executable, str(Path(capture.__file__).resolve()),
        "--checkout", str(Path(capture.__file__).resolve().parents[2]), "--head", "a" * 40,
        "--inputs", str(tmp_path / "absent"), "--seed0", "5", "--index", "0",
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    assert result.returncode != 0
    assert "checkout must be clean at the expected full commit SHA" in result.stderr
    assert result.stdout == ""
