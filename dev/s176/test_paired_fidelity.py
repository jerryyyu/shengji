from copy import deepcopy
from hashlib import sha256
import json
from random import Random

import numpy as np
import pytest

from dev.s176 import paired_fidelity as fidelity
from shengji.ai import belief_numpy as bn
from shengji.ai.env import prepare_round
from shengji.ai.heuristic import HeuristicBot
from shengji.engine.game import Game


@pytest.fixture
def decision():
    bots = [HeuristicBot() for _ in range(4)]
    rnd = prepare_round(Game(rng=Random(181)), bots)
    snapshot = bn.encode_snapshot(np.full((54, 4), 0.25))
    return rnd, rnd.turn, dict(belief_seed=181, belief_snapshot=snapshot)


def test_paired_root_scores_both_delivered_populations_on_same_Q(decision):
    report = fidelity.compare(*decision, 64, worlds=8)
    control, candidate = report["faithful"], report["capacity"]
    for arm in (control, candidate):
        assert arm["delivered"] == arm["independent"] == 8
        assert arm["padding"] == arm["invalid"] == arm["shortfall"] == 0
        assert arm["distinct_valid_worlds"] > 0
    assert control["metrics"]["projected_true_mass"] == candidate["metrics"]["projected_true_mass"]
    assert report["faithful_minus_capacity_copy_weighted_tv"] == (
        control["metrics"]["copy_weighted_tv"] - candidate["metrics"]["copy_weighted_tv"]
    )


def test_short_capacity_draw_stays_in_report_without_a_delta(decision):
    report = fidelity.compare(*decision, 1, worlds=8)
    arm = report["capacity"]
    assert arm["shortfall"] == 7
    assert arm["draw_status"] == "short"
    assert arm["delivered"] == arm["independent"] == 1
    assert arm["padding"] == 0 and arm["metrics"] is None
    assert report["faithful_minus_capacity_copy_weighted_tv"] is None


def test_oracle_rejects_changed_own_hand(decision):
    rnd, seat, recorded = decision
    inp = fidelity.debug._inputs_for_fields(*decision)
    hands = deepcopy(rnd.hands)
    hands[seat].pop()
    assert fidelity._validity(rnd, seat, [], inp, [(hands, rnd.buried)]) == (1, 0)


def test_pinned_cli_reaches_real_samplers(decision, monkeypatch, tmp_path, capsys):
    log = tmp_path / "fixture.jsonl"
    log.write_bytes(b"saved fixture identity\n")
    args = ["--log", str(log), "--round", "2", "--ply", "0", "--max-attempts", "64", "--log-sha256"]
    calls = []
    def load(path, round_no, ply):
        calls.append((path, round_no, ply))
        return decision
    monkeypatch.setattr(fidelity.debug, "room_log_decision", load)
    with pytest.raises(ValueError, match="pinned input"):
        fidelity.main(args + ["0" * 64])
    assert calls == []
    assert fidelity.main(args + [sha256(log.read_bytes()).hexdigest()]) == 0
    report = json.loads(capsys.readouterr().out)
    assert calls == [(log, 2, 0)]
    assert report["round"] == 2 and report["ply"] == 0
    assert report["deal_key"].startswith("deck:") and len(report["projected_q_sha256"]) == 64
    assert report["capacity"]["delivered"] == report["faithful"]["delivered"] == 64
