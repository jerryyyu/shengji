"""Locate a recorded eight-card singleton lead's true-deal loss inside or outside its ballot."""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
from pathlib import Path

from dev.s171 import census
from dev.s178.lead_anchor import _action, _logged_root
from shengji.engine.round import actual_play_after
from shengji.harvest.legal import enumerate_legal


def price(root, record, committed):
    seat = root.turn
    if (root.phase != "play" or root.trick is None or root.trick.plays
            or max(map(len, root.hands)) > census.DD_MAX_CARDS):
        raise ValueError("expected an exact-size open lead")
    admitted = [_action(a) for a in record["admitted"]]
    legal = enumerate_legal(root, seat, cap=None, must_include=record["admitted"])
    moves = [_action(a) for a in legal.actions]
    indices = record["admitted_indices"]
    if (not legal.complete or record.get("legal_complete") is not True
            or len(moves) != record["actions"] or len(moves) != len(set(moves))
            or any(type(i) is not int or not 0 <= i < len(moves) for i in indices)
            or not admitted or len(set(admitted)) != len(admitted) or [moves[i] for i in indices] != admitted):
        raise ValueError("recorded shortlist does not match the legal inventory")
    request = _action(record["played"])
    if request not in admitted:
        raise ValueError("played request falls outside the recorded shortlist")
    branch = deepcopy(root)
    previous = branch.last_trick
    branch.play(seat, list(request))
    if _action(actual_play_after(branch, seat, previous)) != _action(committed):
        raise ValueError("recorded request does not reproduce the committed lead")
    scores = census.dd_scores(root, seat, {m: list(m) for m in moves})
    if "error" in scores:
        raise ValueError(f'exact solve withheld: {scores["error"]}')
    nodes = scores.pop("nodes")
    best, best_admitted = max(scores.values()), max(scores[m] for m in admitted)
    return dict(legal=len(moves), admitted=len(admitted), requested=request, committed=_action(committed),
                served=scores[request], best_legal=best, best_admitted=best_admitted,
                shortlist_loss=best - best_admitted, selection_loss=best_admitted - scores[request],
                optimal=[m for m in moves if scores[m] == best],
                ballot=[dict(cards=m, exact=scores[m], predicted=v) for m, v in
                        zip(admitted, record["value_means"], strict=True)], nodes=nodes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--round", type=int, required=True)
    parser.add_argument("--ply", type=int, required=True)
    args = parser.parse_args()
    root, (record, _, commit) = _logged_root(str(args.log), args.round, args.ply, singleton=True)
    print(json.dumps(price(root, record, commit), allow_nan=False))


if __name__ == "__main__":
    main()
