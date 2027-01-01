"""A conflicting declaration pin invalidates one truth score in the room listing."""
import json

import numpy as np
import pytest

from scripts import belief_debug
from shengji.ai import belief_numpy as bn
from tests.test_ladder_view import _shown_pair_buried


def test_list_keeps_the_next_decision_after_a_buried_declaration(tmp_path, capsys):
    rnd = _shown_pair_buried(0).game.round
    assert rnd is not None
    events = [
        {"e": "round_start", "deck": rnd.deck, "banker": None, "trump_rank": rnd.trump_rank},
        {"e": "declare", "seat": 0, "cards": ["S2", "S2"]},
        {"e": "trump", "banker": 0},
        {"e": "bury", "cards": rnd.buried},
    ]
    for code in ("CA", "CJ", "C3", "C10", "D6"):
        seat = rnd.turn
        assert seat is not None
        play = {"e": "play", "seat": seat, "cards": [code]}
        if seat == 1 or len(rnd.history) == 1:
            mask = bn.decision_inputs(rnd, seat)["M"].astype(float)
            probs = mask / np.maximum(1, mask.sum(axis=1, keepdims=True))
            play.update(bot=True, decision={"belief_seed": 7, "belief_snapshot": bn.encode_snapshot(probs)})
        events.append(play)
        rnd.play(seat, [code])
    path = tmp_path / "room.jsonl"
    path.write_text("".join(json.dumps(dict(event, round=1)) + "\n" for event in events))
    assert belief_debug.main(["--log", str(path), "--list"]) == 1
    conflict, valid = capsys.readouterr().out.splitlines()
    assert "round 1 ply 1 seat 1" in conflict and "2 pinned copies" in conflict
    assert "p(truth)" not in conflict
    assert "round 1 ply 4 seat 0" in valid and "p(truth) 0." in valid
    with pytest.raises(belief_debug.BeliefDebugError, match="2 pinned copies"):
        belief_debug.main(["--log", str(path), "--round", "1", "--ply", "1"])


def test_copy_total_mismatch_still_stops_even_with_a_bad_pin():
    rnd = _shown_pair_buried(0).game.round
    assert rnd is not None
    inp = bn.decision_inputs(rnd, 1)
    with pytest.raises(belief_debug.PinConflict, match="2 pinned copies"):
        belief_debug.truth_counts(rnd, 1, inp)
    inp["n_c"] = inp["n_c"] + 1
    with pytest.raises(belief_debug.BeliefDebugError, match="hidden copies"):
        belief_debug.truth_counts(rnd, 1, inp)
