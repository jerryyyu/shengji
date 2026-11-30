"""Play an R55 deal unchanged and price each eligible fourth-seat nine-card ballot."""
import argparse
import json
import os
from pathlib import Path
from time import perf_counter
from tempfile import NamedTemporaryFile
from unittest.mock import patch

from shengji import releases
from shengji.eval.served_config import registry_name
from dev.s158b import seed_worker
from dev.s174 import stage_a

FIXTURE_SEED = 625091990


def observe_play(bot, rnd, seat):
    if len(rnd.trick.plays) != 3 or len(rnd.hands[seat]) != 9:
        cards = bot.decide_play(rnd, seat)
        if not (bot.last_decision_record or {}).get("work_complete"):
            raise ValueError("incomplete served decision")
        return cards, None

    captured = []
    value_pass = bot._value_means

    def capture(root, acting, actions, worlds, check_budget=None):
        captured.append((root, acting, actions, worlds))
        return value_pass(root, acting, actions, worlds, check_budget)

    if bot.serving_budget_seconds != 3:
        raise ValueError("expected R55 three-second hard deadline")
    hard_deadline = perf_counter() + bot.serving_budget_seconds
    with patch.object(bot, "_value_means", capture):
        cards = bot.decide_play(rnd, seat)
    rec = bot.last_decision_record or {}
    if not rec.get("work_complete") or rec.get("fallback"):
        raise ValueError("incomplete fourth-seat decision")
    actions = rec["admitted"]
    if len(actions) == 1 and sorted(actions[0]) == sorted(cards):
        return cards, None
    root, acting, ballot, worlds = captured[0] if len(captured) == 1 else (None,) * 4
    if root is not rnd or acting != seat or list(ballot) != actions or len(worlds) != 64:
        raise ValueError("missing complete matched R55 ballot")
    served = rec["admitted_indices"].index(rec["selected_index"])
    if sorted(actions[served]) != sorted(cards):
        raise ValueError("served selection differs from committed cards")
    from dev.s174.ballot import evaluate
    measured = evaluate(rnd, seat, actions, worlds, baseline_index=served,
                        value_means=rec["value_means"], max_nodes=bot.exact_follow_max_nodes,
                        hard_deadline=hard_deadline)
    return cards, dict(measured, seat=seat, attacker=rnd.is_attacker(seat), admitted=actions, served=served,
                       worlds=len(worlds), hand_cards=len(rnd.hands[seat]), prior_plays=len(rnd.trick.plays))


def play(seed, directories, fixture):
    def play_round(rnd, bots):
        from dev.s158b.paired import play_deal
        return play_deal(rnd, bots, choose_play=observe_play)

    first = FIXTURE_SEED if fixture else stage_a.FIRST_SEED
    if not first <= seed < first + (12 if fixture else stage_a.DEALS):
        raise ValueError("seed outside the requested reservation")
    manifest = releases.load(55)
    paths = {}
    for directory in directories:
        paths.update(releases.package_paths(manifest, directory))
    if set(paths) != set(manifest["packages"]):
        raise ValueError("missing pinned R55 packages")
    env = releases.local_env(manifest, paths)
    if env["SHENGJI_BOT"] != registry_name(env) or env["SHENGJI_BOT"] != manifest["bot_name"]:
        raise ValueError("expected the R55 served policy")
    record = seed_worker.play_seed(seed, env, first_seed=first, play_round=play_round)
    return dict(record, schema=stage_a.SCHEMA, status="complete", seed=seed, release=55,
                arm_name=manifest["bot_name"], fixture=fixture)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--package-dir", action="append", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--fixture", action="store_true")
    args = parser.parse_args()
    if args.out.exists():
        raise FileExistsError(args.out)
    record = play(args.seed, args.package_dir, args.fixture)
    with NamedTemporaryFile(dir=args.out.parent, mode="w") as tmp:
        json.dump(record, tmp, allow_nan=False)
        tmp.flush()
        os.link(tmp.name, args.out)


if __name__ == "__main__":
    main()
