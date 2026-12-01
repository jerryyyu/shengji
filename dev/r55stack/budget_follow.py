"""Compare capped and full exact follows at one explicitly supplied root.

The log supplies the state before the decision. A fresh bot uses the supplied
seed for both arms, without replaying the historical bot's RNG or private
refusal ledger.
"""
import argparse
import json
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

import arms
from dev.s158b.paired import paired_play
from shengji import releases
from shengji.eval import served_config


EXACT_FLAGS = {
    "SHENGJI_PV_EXACT_FOLLOW_ANYTIME_EIGHT": "1",
    "SHENGJI_PV_EXACT_FOLLOW_EIGHT_WALL": "1",
}
PFS_KEY = "SHENGJI_PV_PUBLIC_FORCED_SINGLETON"
DRAW_FIELDS = ("worlds", "belief_seed", "belief_snapshot", "belief_proposed",
               "history_rejections", "refusal_rejections", "history_fill_worlds",
               "history_unchecked_worlds")


def environments(directories, *, isolated=False):
    """Return served R55 and either the exact-only or the budget stack arm."""
    control, bd16, _ = arms.side_envs(arms.BD16_ARM, directories)
    base = control if isolated else bd16
    flags = EXACT_FLAGS if isolated else {**EXACT_FLAGS, PFS_KEY: "1"}
    arm = base | flags
    arm["SHENGJI_BOT"] = served_config.registry_name(arm)
    if served_config.env_diff(arm, base) != sorted([*flags, "SHENGJI_BOT"]):
        raise ValueError("unexpected exact-follow recipe")
    return control, arm


def diagnose(bot, rnd, seat, *, control=None):
    """Label one fixed root without committing a play or including reference time in play latency."""
    if rnd.phase != "play" or rnd.turn != seat or not rnd.trick or not rnd.trick.plays \
            or max(map(len, rnd.hands)) != 8:
        raise ValueError("expected an active eight-card follow")
    if not bot.exact_follow_eight_wall:
        raise ValueError("expected the capped wall-clock arm")

    decide = bot.decide_play
    worlds = []
    value_pass = bot._value_means
    seconds = None

    def record_worlds(root, actor, actions, drawn, check_budget=None):
        worlds.append(drawn)
        return value_pass(root, actor, actions, drawn, check_budget)

    def timed_play(root, actor):
        nonlocal seconds
        start = perf_counter()
        cards = decide(root, actor)
        seconds = perf_counter() - start
        return cards

    with patch.object(bot, "decide_play", timed_play), patch.object(bot, "_value_means", record_worlds):
        base, result = paired_play(bot, rnd, seat)
    arm_record = bot.last_decision_record
    if arm_record.get("belief_fallback_any", 0):
        raise ValueError("capped decision used a belief fallback")
    if control is not None:
        control_worlds = []
        control_pass = control._value_means

        def record_control_worlds(root, actor, actions, drawn, check_budget=None):
            control_worlds.append(drawn)
            return control_pass(root, actor, actions, drawn, check_budget)

        with patch.object(control, "_value_means", record_control_worlds):
            cards = control.decide_play(rnd, seat)
        record = control.last_decision_record or {}
        if (not record.get("work_complete") or record.get("fallback") or record.get("belief_fallback_any")
                or sorted(cards) != sorted(base) or record.get("admitted") != arm_record["admitted"]
                or record.get("worlds") != 64 or type(record.get("belief_seed")) is not int
                or any(record.get(key) != arm_record.get(key) for key in DRAW_FIELDS)
                or control_worlds != worlds):
            raise ValueError("served R55 did not reproduce the isolated arm's draw, value ballot and pick")

    baseline = "r55_verified" if control is not None else "same_stack_without_eight_card_rerank"
    if result is None:
        return dict(eligible=False, baseline=baseline, follow_seconds=seconds)
    result["without_exact"] = result.pop("served")
    return dict(eligible=True, baseline=baseline, follow_seconds=seconds, **result)


def main(argv=None):
    from scripts.belief_debug import room_log_decision

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--round", type=int, required=True, dest="round_no")
    parser.add_argument("--ply", type=int, required=True)
    parser.add_argument("--package-dir", type=Path, action="append", required=True)
    parser.add_argument("--bot-seed", type=int, required=True, help="fresh shared seed for both arm factories")
    parser.add_argument("--isolated", action="store_true", help="use only the capped reranker on served R55")
    args = parser.parse_args(argv)

    rnd, seat, logged = room_log_decision(args.log, args.round_no, args.ply)
    if logged.get("policy") != releases.load(55)["bot_name"]:
        raise ValueError("expected a logged served R55 decision")
    control_env, arm_env = environments(args.package_dir, isolated=args.isolated)
    arm_name, bot = served_config.build_served_bot(arm_env, seed=args.bot_seed)
    control = None
    if args.isolated:
        _, control = served_config.build_served_bot(control_env, seed=args.bot_seed)
    row = diagnose(bot, rnd, seat, control=control)
    print(json.dumps(dict(arm_name=arm_name, round_no=args.round_no, ply=args.ply,
                          bot_seed=args.bot_seed, **row), allow_nan=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
