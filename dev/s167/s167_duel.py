"""One S167 deal: two mirrors, seat-swapped, under the r2 rank-mixed round plan.

The S170 protocol (`dev/s170/duel.py`: round plan, seat seeds, `Side`, the declare-call log and the
site receipts) with one change: each play decision keeps the belief and history fields S167 reads,

    [side, "search"|"fallback", worlds, belief_fallback_any, seconds,
     belief_proposal, belief_proposed, belief_error,
     history_unchecked_worlds_all_draws, history_fill_worlds_all_draws, history_resampled_worlds,
     history_valid_worlds, base_draws, seat, cards]

and the bury keeps ``bury_belief_fallbacks`` and ``bury_belief_error``; each mirror keeps the engine's count of
completed tricks (``tricks``), so the reader reconciles the decisions against the round.  The first five fields are
S170's play row, so S170's world and fault guards read it unchanged.
"""
import random
import time
from contextlib import ExitStack
from unittest.mock import patch

from shengji.ai.env import observe_committed_play
from shengji.engine.cards import points
from shengji.engine.game import Game
from shengji.eval import served_config
from shengji.train.leaf_screen import _game_factory_for

from duel import FALLBACK_SCHEMAS, PlayCapExceeded, Side, _json_safe, _receipt, declare_observer, round_plan, seat_seed

SCHEMA = "s167-deal-v1"
PLAY_FIELDS = ("side", "status", "worlds", "belief_fallback_any", "seconds", "belief_proposal", "belief_proposed",
               "belief_error", "unchecked", "fill", "resampled", "valid", "base_draws", "seat", "cards")

__all__ = ["Side", "PlayCapExceeded", "play_deal", "play_mirror", "play_row", "PLAY_FIELDS"]


def _count(rec, key):
    value = rec.get(key)
    return value if type(value) is int else (None if value is None else repr(value)[:40])


def play_row(side, rec, secs, seat, cards):
    """The persisted row of one play decision, from the bot's own record; ``base_draws`` is the record's
    ``world_draws_by_stage["base"]`` (0 is the producer's witness that the decision drew no worlds)."""
    draws = rec.get("world_draws_by_stage")
    base = draws.get("base") if isinstance(draws, dict) else None
    fallback = rec.get("schema") in FALLBACK_SCHEMAS or not rec.get("work_complete", True)
    belief = rec.get("belief_fallback_any", rec.get("belief_fallback"))
    proposal = rec.get("belief_proposal")
    return [side, "fallback" if fallback else "search", None if fallback else rec.get("worlds"),
            int(belief) if type(belief) in (bool, int) else belief, round(secs, 4),
            proposal if proposal is None or isinstance(proposal, str) else repr(proposal)[:60],
            _count(rec, "belief_proposed"), None if rec.get("belief_error") is None else str(rec["belief_error"])[:80],
            _count(rec, "history_unchecked_worlds_all_draws"), _count(rec, "history_fill_worlds_all_draws"),
            _count(rec, "history_resampled_worlds"), _count(rec, "history_valid_worlds"),
            base if type(base) is int or base is None else repr(base)[:40], seat, cards]


def play_mirror(deal_seed, seed0, mirror, defender, exploiter, play_cap=None, *, record_draws=False):
    index = deal_seed - seed0
    kind, rank, fixed = round_plan(index)
    ex_team = mirror
    side_of = ["ex" if seat % 2 == ex_team else "def" for seat in range(4)]
    bots = [(exploiter if side_of[s] == "ex" else defender).make(seat_seed(deal_seed, s)) for s in range(4)]
    if kind == "first":
        game = Game(random.Random(deal_seed))
    else:
        game = _game_factory_for(rank, fixed)(random.Random(deal_seed))
    declares, calls = [], []

    def observer(seat):
        return declare_observer(bots[seat], bots[seat].decide_declare, side_of, calls, declares)

    with served_config.process_env(defender.env), ExitStack() as stack:
        for seat in range(4):
            stack.enter_context(patch.object(bots[seat], "decide_declare", observer(seat)))
        rnd = game.start_round()
        if rnd.trump_rank != rank or bool(rnd.first_round) != (kind == "first") \
                or (fixed is not None and rnd.banker != fixed):
            raise ValueError(f"round plan {kind, rank, fixed} not realized")
        while rnd.phase == "deal":
            seat, _, _ = rnd.deal_next()
            cards = bots[seat].decide_declare(rnd, seat)
            if cards:
                rnd.declare(seat, cards)
        for seat in range(4):
            cards = bots[seat].decide_declare(rnd, seat, final=True)
            if cards:
                rnd.declare(seat, cards)
        stack.close()
        rnd.finalize_declare()
        banker = rnd.banker
        started = time.perf_counter()
        buried = bots[banker].decide_bury(rnd, banker)
        bury_secs = time.perf_counter() - started
        brec = bots[banker].last_bury_record
        bq = brec if isinstance(brec, dict) else {}
        bury = dict(seat=banker, side=side_of[banker], seconds=round(bury_secs, 4),
                    fallback_reason=(brec or {}).get("fallback_reason", "missing record"),
                    belief_fallbacks=_count(bq, "bury_belief_fallbacks"),
                    belief_error=None if bq.get("bury_belief_error") is None else str(bq["bury_belief_error"])[:80],
                    buried=sorted(buried), receipt=_json_safe(_receipt("bury", brec)))
        rnd.bury(banker, buried)
        plays = []
        draw_tallies = []
        tricks = 0
        play_started = time.perf_counter()
        while rnd.phase == "play":
            seat = rnd.turn
            started = time.perf_counter()
            cards = bots[seat].decide_play(rnd, seat)
            secs = time.perf_counter() - started
            rec = bots[seat].last_decision_record or {}
            before, held = rnd.last_trick, len(rnd.hands[seat])
            rnd.play(seat, list(cards))
            # the cards the engine took (a refused throw plays fewer than were decided)
            plays.append(play_row(side_of[seat], rec, secs, seat, held - len(rnd.hands[seat])))
            if record_draws:
                draw_tallies.append(_json_safe(rec.get("world_draws_by_stage")))
            tricks += rnd.last_trick is not before
            observe_committed_play(rnd, bots)
            if play_cap is not None and time.perf_counter() - play_started > play_cap:
                raise PlayCapExceeded(f"seed {deal_seed} mirror {mirror}: play phase passed {play_cap} s")
        play_wall = time.perf_counter() - play_started
        result = game.finish_round()
    if rnd.phase != "round_end" or not plays:
        raise ValueError("incomplete round")
    won = result.winner_team == ex_team
    ap = result.attacker_points
    ex_attacks = banker % 2 != ex_team
    return dict(**({"draw_tallies": draw_tallies} if record_draws else {}),
                mirror=mirror, ex_team=ex_team, round_kind=kind, trump_rank=rnd.trump_rank,
                planned_banker=fixed, banker=banker, ex_role="attacker" if ex_attacks else "banker",
                attacker_points=ap, kitty_points=sum(points(c) for c in rnd.buried),
                kitty_bonus=result.kitty_points, last_trick_winner=rnd.last_trick_winner,
                winner_team=result.winner_team, level_change=result.level_change,
                ex_levels=result.level_change if won else -result.level_change,
                ex_attacker_points_signed=ap if ex_attacks else -ap,
                play_cap=play_cap, play_wall=round(play_wall, 3),
                declaration=_json_safe(rnd.declaration), declare_calls=calls, declares=declares,
                bury=bury, plays=plays, tricks=tricks,
                declare_worlds={side: getattr(b, "value_declare_worlds", None) for side, b in
                                (("ex", bots[ex_team]), ("def", bots[1 - ex_team]))},
                names={"ex": bots[ex_team].policy_name, "def": bots[1 - ex_team].policy_name})


def play_deal(deal_seed, seed0, defender, exploiter, play_cap=None):
    return [play_mirror(deal_seed, seed0, mirror, defender, exploiter, play_cap) for mirror in (0, 1)]
