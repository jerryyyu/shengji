"""Compare recorded R55 singleton admissions against the same recipe without sc8."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from dev.s171 import census
from dev.s178 import lead_anchor as replay
from shengji.eval import served_config


def compare(side, root, historical):
    if side.env.get("SHENGJI_PV_SINGLETON_CHALLENGER") != "1" or side.env.get("SHENGJI_PV_SERVING_BUDGET_SECONDS"):
        raise ValueError("expected unbudgeted R55 with singleton admission")
    rec, _, logged_move = historical
    request, committed, control, worlds, inputs = replay._decision(side, root, 0, False, historical)
    replay._validate_replay(rec, control, logged_move, committed)
    replay._require_match(rec, control, ("singleton_challenger_added", "singleton_challenger_removed",
                                         "singleton_probe_worlds", "singleton_probe_evaluations"))
    env = dict(side.env, SHENGJI_PV_SINGLETON_CHALLENGER="0")
    env["SHENGJI_BOT"] = served_config.registry_name(env)
    alternative = census.Side(env)
    other_request, other_move, other, other_worlds, other_inputs = replay._decision(alternative, root, 0, False, historical)
    replay._match_draw(rec, other)
    if worlds != other_worlds or inputs != other_inputs:
        raise ValueError("intervention changed the draw or upstream admission inputs")
    added = rec["singleton_challenger_added"]
    removed = rec["singleton_challenger_removed"]
    if (not control.get("singleton_challenger_applied") or other.get("singleton_probe_worlds")
            or control["admitted"][-1] != added or other["admitted"] != [*control["admitted"][:-1], removed]
            or control["value_evaluations"] != other["value_evaluations"]):
        raise ValueError("expected a single last-slot replacement at equal scoring width")
    scores = None
    if request != other_request and max(map(len, root.hands)) <= census.DD_MAX_CARDS:
        # Price the requested actions so a refused throw incurs its engine penalty.
        scores = census.dd_scores(root, root.turn, {"served": list(request), "without": list(other_request)})
    return dict(served=committed, without=other_move, served_request=request, without_request=other_request,
                added=added, removed=removed, worlds=control["worlds"], exact=scores)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", required=True, type=Path)
    parser.add_argument("--round", required=True, type=int)
    parser.add_argument("--ply", required=True, type=int)
    parser.add_argument("--inputs", required=True, type=Path, action="append")
    args = parser.parse_args()
    root, historical = replay._logged_root(str(args.log), args.round, args.ply, singleton=True)
    side = census.Side(census.served_env(args.inputs, overrides=("teacher-unbudgeted",)))
    print(json.dumps(compare(side, root, historical), allow_nan=False))


if __name__ == "__main__":
    main()
