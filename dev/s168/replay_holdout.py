"""Replay a pinned list of held-out R55 decisions and compare the belief packages."""

import argparse
import hashlib
import json
from pathlib import Path
import re

import numpy as np

from shengji import releases
from shengji.ai.unified_readout_numpy import load_unified_readout_numpy
from shengji.eval.served_config import process_env, registry_name
from shengji.train.belief_labels import iter_decisions
from shengji.train.belief_seq import is_belief_head
from shengji.train.data import deal_key

from holdout_spec import SCHEMA, verified_bytes
from score_gate import NoHiddenCopies, score_position, summarize


ARM_NAMES = ("nonbelief", "r55", "refresh")
REF = re.compile(r"(.+):([01]):([0-3]):(0|[1-9][0-9]*)")


def compare_packages(control, candidate):
    """The offline comparison changes only the outputs of the frozen belief trunk."""
    if (control.config != candidate.config or
            control.metadata["temperature"] != candidate.metadata["temperature"]):
        raise ValueError("candidate architecture or temperature differs from R55")
    tables = ((control.trunk.w, candidate.trunk.w, True),
              (control.h, candidate.h, False), (control.r, candidate.r, False))
    for before, after, trunk in tables:
        if before.keys() != after.keys():
            raise ValueError("candidate model keys differ from R55")
        for name in before:
            if trunk and is_belief_head(name):
                continue
            if not np.array_equal(before[name], after[name]):
                raise ValueError(f"candidate changes non-belief weights: {name}")


def arm_bots(directories, candidate_pair):
    """Build the served specification and the exported candidate through the serving registry."""
    manifest = releases.load(55)
    paths = {}
    for directory in directories:
        paths.update(releases.package_paths(manifest, directory))
    if paths.keys() != manifest["packages"].keys():
        raise ValueError("missing pinned release 55 packages")
    control_env = releases.local_env(manifest, paths)
    keys = {"SHENGJI_PV_UNIFIED_CKPT", "SHENGJI_PV_UNIFIED_SHA256",
            "SHENGJI_PV_BELIEF_CKPT", "SHENGJI_PV_BELIEF_SHA256"}
    if candidate_pair.keys() != keys:
        raise ValueError("candidate must supply only the unified and belief package pins")
    candidate_env = dict(control_env, **candidate_pair)

    def model(env):
        return load_unified_readout_numpy(env["SHENGJI_PV_UNIFIED_CKPT"], env["SHENGJI_PV_UNIFIED_SHA256"])

    compare_packages(model(control_env), model(candidate_env))
    candidate_env["SHENGJI_BOT"] = registry_name(candidate_env)
    bots = []
    for env in (control_env, control_env, candidate_env):
        with process_env(env):
            bots.append(releases._build(env, False, 168)[1])
    # The baseline follows the same world-history path without a belief proposal.
    bots[0].belief_worlds = False
    if bots[1].belief_model.temperature != bots[2].belief_model.temperature:
        raise ValueError("belief package temperature differs from R55")
    return bots, control_env


def identity(ref):
    match = REF.fullmatch(ref)
    if match is None:
        raise ValueError(f"invalid source_ref {ref!r}")
    cluster, mirror, seat, ply = match.groups()
    return cluster, int(mirror), int(seat), int(ply)


def _cluster_rows(records, spec, policy):
    if (type(spec["seed"]) is not int or not isinstance(spec["mirror_rows"], list)
            or len(spec["mirror_rows"]) != 2
            or any(type(n) is not int or n <= 0 for n in spec["mirror_rows"])):
        raise ValueError("invalid cluster reservation")
    if ("selected_plies" in spec) == ("decision_refs" in spec):
        raise ValueError("each cluster must select decisions or mirror plies")
    rows = [row for row in records if row.get("decision_kind") == "play"]
    if not rows or deal_key(rows[0]["deck"]) != spec["deal_key"]:
        raise ValueError("cluster deal key differs from reservation")
    mirrors = {0: {}, 1: {}}
    setups = {}
    seen = set()
    for row in rows:
        ref = row["source_ref"]
        cluster, mirror, seat, ply = identity(ref)
        if (cluster != spec["cluster"] or type(row["seat"]) is not int or row["seat"] != seat
                or len(row["plays_prefix"]) != ply or type(row["ply"]) is not int or row["ply"] != ply
                or ref in seen or ply in mirrors[mirror] or row["deck"] != rows[0]["deck"]
                or type(row["round_seed"]) is not int or row["round_seed"] != spec["seed"]
                or row["policy"] != policy or row["setup"] != setups.setdefault(mirror, row["setup"])):
            raise ValueError(f"play identity differs from reservation: {ref}")
        seen.add(ref)
        mirrors[mirror][ply] = row
    for mirror, length in enumerate(spec["mirror_rows"]):
        if set(mirrors[mirror]) != set(range(length)):
            raise ValueError("incomplete mirrored play sequence")
        prefix = []
        for ply in range(length):
            row = mirrors[mirror][ply]
            if row["plays_prefix"] != prefix:
                raise ValueError(f"play prefix disagrees with the logged sequence: {row['source_ref']}")
            prefix.append({"seat": row["seat"], "cards": row.get("engine_play") or row["action"]})
    if "selected_plies" in spec:
        groups = spec["selected_plies"]
        if not isinstance(groups, list) or len(groups) != 2:
            raise ValueError("ply selection needs both mirrors")
        selected = []
        for mirror, plies in enumerate(groups):
            if (not isinstance(plies, list) or not plies or any(
                    type(ply) is not int or ply not in mirrors[mirror] for ply in plies)):
                raise ValueError("invalid selected plies")
            selected.extend(mirrors[mirror][ply]["source_ref"] for ply in plies)
    else:
        selected = spec["decision_refs"]
    if not isinstance(selected, list) or not selected or len(selected) != len(set(selected)):
        raise ValueError("invalid selected decisions")
    if not set(selected) <= seen or {identity(ref)[1] for ref in selected} != {0, 1}:
        raise ValueError("selected decisions must exist in both mirrors")
    return rows, set(selected)


def _seed_position(bot, decision):
    """Start every arm from the same position-derived RNG and exact replayed refusals."""
    ref = decision.record["source_ref"]
    bot.sampler.rng.seed(int.from_bytes(hashlib.sha256(ref.encode()).digest()[:8], "big"))
    bot._refusals.key = tuple(decision.rnd.deck)
    bot._refusals.refusals = list(decision.refusals)


def _check_delivery(bots):
    unchecked_by_arm = {}
    for arm, bot in zip(ARM_NAMES, bots, strict=True):
        stats = bot._last_sampling
        zero_fields = ("history_fill_worlds",) if arm == "nonbelief" else ("history_fill_worlds", "belief_fallback")
        for name in zero_fields:
            if type(stats.get(name)) is not int or stats[name] != 0:
                raise ValueError(f"{arm} invalid {name}: {stats.get(name)!r}")
        if arm == "nonbelief" and stats.get("belief_proposed", 0) != 0:
            raise ValueError("non-belief baseline ran a belief proposal")
        if arm != "nonbelief":
            proposed = stats.get("belief_proposed")
            repeated = stats.get("history_resampled_worlds", 0)
            if type(repeated) is not int or not 0 <= repeated < bot.worlds:
                raise ValueError(f"{arm} invalid history_resampled_worlds: {repeated!r}")
            if type(proposed) is not int or proposed < bot.worlds - repeated:
                raise ValueError(f"{arm} invalid belief_proposed: {proposed!r}")
        unchecked = stats.get("history_unchecked_worlds")
        if type(unchecked) is not int or not 0 <= unchecked <= bot.worlds:
            raise ValueError(f"{arm} invalid history_unchecked_worlds: {unchecked!r}")
        unchecked_by_arm[arm] = unchecked
    return unchecked_by_arm


def replay_cluster(records, spec, policy, bots):
    rows, selected = _cluster_rows(records, spec, policy)
    points = {}
    rounds = {}
    for d in iter_decisions(rows):
        rounds[d.round_index] = d.rnd
        ref = d.record["source_ref"]
        if ref in selected:
            for bot in bots:
                _seed_position(bot, d)
            try:
                score = score_position(d.rnd, d.seat, d.refusals, *bots)
                points[ref] = (score, _check_delivery(bots))
            except NoHiddenCopies:
                points[ref] = None
            except ValueError as exc:
                raise ValueError(f"{ref}: {exc}") from exc
    if points.keys() != selected or set(rounds) != {0, 1} or not all(
            rnd.phase == "round_end" for rnd in rounds.values()):
        raise ValueError("incomplete paired replay")
    return points


def evaluate(cohort, policy, bots):
    specs = cohort["clusters"]
    if (cohort["schema"] != SCHEMA or len(specs) < 2
            or any(len({s[key] for s in specs}) != len(specs) for key in ("cluster", "deal_key", "seed"))):
        raise ValueError("invalid held-out cohort")
    metrics, deals = [], []
    zero_hidden = 0
    unchecked_counts = {arm: {"worlds": 0, "positions": 0} for arm in ARM_NAMES}
    for spec in specs:
        raw = verified_bytes(spec["path"], spec["sha256"])
        points = replay_cluster(map(json.loads, raw.splitlines()), spec, policy, bots)
        if not any(point is not None for point in points.values()):
            raise ValueError(f"cluster {spec['cluster']} contributed no scoreable positions")
        for point in points.values():
            if point is None:
                zero_hidden += 1
                continue
            score, unchecked = point
            metrics.append(score)
            deals.append(spec["deal_key"])
            for arm, count in unchecked.items():
                unchecked_counts[arm]["worlds"] += count
                unchecked_counts[arm]["positions"] += int(count > 0)
    return {"clusters": len(specs), "positions": len(metrics),
            "selected_positions": len(metrics) + zero_hidden, "zero_hidden_positions": zero_hidden,
            "worlds_per_position": bots[0].worlds, "history_unchecked": unchecked_counts,
            **summarize(deals, metrics)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cohort", required=True)
    parser.add_argument("--cohort-sha256", required=True)
    parser.add_argument("--package-dir", type=Path, action="append", required=True)
    parser.add_argument("--candidate-unified", required=True)
    parser.add_argument("--candidate-unified-sha256", required=True)
    parser.add_argument("--candidate-belief", required=True)
    parser.add_argument("--candidate-belief-sha256", required=True)
    args = parser.parse_args(argv)
    candidate = {
        "SHENGJI_PV_UNIFIED_CKPT": args.candidate_unified,
        "SHENGJI_PV_UNIFIED_SHA256": args.candidate_unified_sha256,
        "SHENGJI_PV_BELIEF_CKPT": args.candidate_belief,
        "SHENGJI_PV_BELIEF_SHA256": args.candidate_belief_sha256,
    }
    cohort = json.loads(verified_bytes(args.cohort, args.cohort_sha256))
    bots, env = arm_bots(args.package_dir, candidate)
    with process_env(env):
        result = evaluate(cohort, env["SHENGJI_BOT"], bots)
    result.update(cohort_sha256=args.cohort_sha256, r55_policy=env["SHENGJI_BOT"],
                  candidate_unified_sha256=args.candidate_unified_sha256,
                  candidate_belief_sha256=args.candidate_belief_sha256)
    print(json.dumps(result, allow_nan=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
