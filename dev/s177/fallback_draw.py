"""Price one logged fallback using an explicitly seeded R55 belief draw.

The sampler receives the actor's information at the replayed decision. The
ordinary R55 proposal and attempt limits apply. A short draw, belief fallback,
unchecked world or fill refuses the entire draw. The default seed comes from
the logged deal, play index and seat. An explicit seed remains available for
diagnostics.
"""

from __future__ import annotations

import argparse
from copy import deepcopy
from dataclasses import dataclass
import json
from pathlib import Path
from unittest.mock import patch

from dev.s171 import census
from dev.s177.fallback_price import _checked_worlds, price_pair
from dev.s177.fallback_protocol import proposal_seed
from dev.s177.fallback_replay import replay_fallback
from shengji import releases
from shengji.engine.cards import make_deck
from shengji.eval.served_config import process_env
from shengji.train.data import deal_key


@dataclass(frozen=True)
class CommonDraw:
    worlds: list
    seed: int
    attempts: int
    belief_sha256: str


def _actor_view(position):
    rnd = deepcopy(position.round)
    seat = rnd.turn
    if rnd.phase != "play" or rnd.trick is None or seat is None:
        raise ValueError("drawing requires the checked pre-play position")
    ledger = deepcopy(position.refusals)
    ledger.observe(rnd)
    # The sampler needs the deck multiset and receiver sizes. Neither reveals
    # which hidden cards were dealt to those receivers.
    rnd.deck = sorted(make_deck())
    rnd.hands = [hand if s == seat else [None] * len(hand) for s, hand in enumerate(rnd.hands)]
    rnd.kitty = [None] * len(rnd.kitty)
    if seat != rnd.banker:
        rnd.buried = [None] * len(rnd.buried)
    ledger.key = tuple(rnd.deck)
    return rnd, ledger


def draw_r55(side, position, *, seed):
    """Reproduce one ordered common draw from an exact 63-bit proposal seed."""
    if type(seed) is not int or not 0 <= seed < 2**63:
        raise ValueError("the R55 belief seed must be a 63-bit nonnegative integer")
    rnd, ledger = _actor_view(position)
    bot = side.make(0)
    manifest = releases.load(census.RELEASE)
    stage = "follow" if rnd.trick.plays else "lead"
    kind, name = manifest["stages"][stage]["worlds"].split(":")
    sha = manifest["packages"][name]["sha256"]
    expected = int(manifest["env"]["SHENGJI_PV_WORLDS"])
    if (kind != "belief" or getattr(bot.belief_model, "package_sha256", None) != sha
            or bot.worlds != expected or not bot.belief_worlds or bot._oracle_on()
            or not bot.refusal_constraints or not bot.refusal_event_complete
            or not bot.world_history_legal or not bot.world_history_draw or not bot.world_history_throws
            or not bot.world_fast or bot.belief_capacity or bot.belief_declarations
            or bot.belief_faithful or bot.history_valid_fill or bot.proposal_caps):
        raise ValueError("expected the R55 history-checked belief draw")

    used_seed = False

    def proposal_seed(bits):
        nonlocal used_seed
        if used_seed or bits != 63:
            raise ValueError("expected one request for the supplied belief seed")
        used_seed = True
        return seed

    def refuse_plain_fill(*args, **kwargs):
        raise ValueError("R55 belief draw requested a replacement world")

    bot._refusals = ledger
    with (process_env(side.env),
          patch.object(bot.sampler.rng, "getrandbits", proposal_seed),
          patch.object(bot.sampler, "_sample_hands", refuse_plain_fill)):
        worlds, attempts = bot._worlds(rnd, rnd.turn)
    stats = bot._last_sampling
    if (not used_seed or len(worlds) != expected or type(attempts) is not int or attempts < expected
            or stats.get("belief_proposed", 0) < expected
            or any(stats.get(key) != 0 for key in
                   ("belief_fallback", "history_unchecked_worlds", "history_fill_worlds"))
            or stats.get("history_resampled_worlds", 0) or stats.get("refusal_fallback_worlds", 0)):
        raise ValueError("R55 draw was incomplete or used fallback, unchecked or filled worlds")
    checked = _checked_worlds(bot.sampler, rnd, worlds, ledger.refusals)
    return CommonDraw(checked, seed, attempts, sha)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--round", type=int, required=True, dest="round_no")
    parser.add_argument("--ply", type=int, required=True)
    parser.add_argument("--policy", required=True, help="exact opt-in policy name in the logged fallback")
    parser.add_argument("--seed", type=int, help="override the deal-derived R55 belief proposal seed")
    parser.add_argument("--inputs", type=Path, required=True, action="append",
                        help="local directory holding R55 model packages, repeatable")
    args = parser.parse_args(argv)
    position = replay_fallback(args.log, args.round_no, args.ply, expected_policy=args.policy)
    if position.policy_top is None:
        raise ValueError("the fallback has no completed policy move to price")
    side = census.Side(census.served_env(args.inputs, overrides=("teacher-unbudgeted",)))
    seat = position.round.turn
    key = deal_key(position.round.deck)
    seed = proposal_seed(key, args.ply, seat) if args.seed is None else args.seed
    draw = draw_r55(side, position, seed=seed)
    prices = price_pair(side, position, draw.worlds)
    print(json.dumps({"deal_key": key, "round": args.round_no, "ply": args.ply, "seat": seat,
                      "reason": position.reason, "draw_seed": draw.seed,
                      "draw_attempts": draw.attempts, "belief_sha256": draw.belief_sha256,
                      **prices}, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
