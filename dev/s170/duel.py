"""One S170 deal: two mirrors, seat-swapped, under the r2 rank-mixed round plan.

The protocol is `scripts/expert_labels/exploit_duel_s61.py`'s: deal index = seed - seed0 picks a first
round at rank 2 (index % 10 in 0, 3, 5, 8) or a fixed-banker round at RANKS[index % 13] with banker
index % 4; mirror 0 seats the exploiter on 0 + 2, mirror 1 on 1 + 3; a seat's bot seed is
seed * 16 + seat + 7 whatever the side or mirror.  The sides are built here through
`served_config` instead (`arms.side_envs`), and every bury and every admitted declaration keeps the
site receipt `site_evidence.project` makes from the bot's original record.
"""
import json
import random
import time
from contextlib import ExitStack
from hashlib import sha256
from unittest.mock import patch

from shengji.ai.env import observe_committed_play
from shengji.engine.cards import points, total_points
from shengji.engine.game import Game
from shengji.eval import served_config
from shengji.train.data import deal_key
from shengji.train.leaf_screen import RANKS, _game_factory_for

import site_evidence

SCHEMA = "s170-deal-v1"
SEAT_SEED_STRIDE = 16
FIRST_INDICES = (0, 3, 5, 8)
FALLBACK_SCHEMAS = ("pv-search-fallback-v1", "cwv-bury-fallback-v1")


def round_plan(index):
    if index % 10 in FIRST_INDICES:
        return ("first", "2", None)
    return ("fixed_banker", RANKS[index % 13], index % 4)


def seat_seed(deal_seed, seat):
    return deal_seed * SEAT_SEED_STRIDE + seat + 7


class Side:
    """One side's bots, each built under that side's environment as the server builds it."""

    def __init__(self, env):
        self.env = dict(env)
        self.name = self.env["SHENGJI_BOT"]
        with served_config.process_env(self.env):
            built, _ = served_config.build_served_bot(self.env, seed=0, expected_name=self.name)
        if built != self.name:
            raise ValueError(f"built {built!r}, not {self.name!r}")

    def make(self, seed):
        from shengji.ai import registry
        with served_config.process_env(self.env):
            bot = registry.make_bot(self.name, seed=seed)
        if bot.policy_name != self.name:
            raise ValueError(f"bot is {bot.policy_name!r}, not {self.name!r}")
        return bot


def _receipt(stage, record):
    """The site receipt, or the fault that kept it from being made (kept for the reader)."""
    try:
        receipt = site_evidence.project(stage, record)
        if stage == "bury" and receipt["fallback"] is None and "world_counts" in record:
            receipt["work"] = dict(candidate_count=record["candidate_count"],
                                   model_worlds=record["model_worlds"],
                                   sampled_model_worlds=record["world_counts"].get("model"),
                                   belief_fallbacks=record.get("bury_belief_fallbacks"),
                                   leaf_fallbacks=record.get("leaf_first_trick_fallbacks"))
            if isinstance(record.get("wide_value"), dict):
                receipt["work"]["candidate_cap"] = record["wide_value"].get("k")
        return receipt
    except Exception as exc:
        rec = record if isinstance(record, dict) else {}
        return dict(stage=stage, fault=f"{type(exc).__name__}: {exc}"[:300],
                    fallback=rec.get("fallback_reason"), evaluated=rec.get("evaluated"))


def _json_safe(value):
    return json.loads(json.dumps(value, allow_nan=False, default=str))


def declare_observer(bot, decide, side_of, calls, declares, *, details=None, profile=False,
                     comparison=None, receipt_for=_receipt, comparison_view=None):
    """``decide`` wrapped so that every declare call is logged in ``calls`` as ``[index, seat, final,
    admitted]``, ``admitted`` read from the serving gate (`declare_gate`, read-only) BEFORE the decision.
    Every admitted call, and any call that left a record, appends one ``declares`` entry carrying its
    call index; an admitted call without a record, or a record without an admission, carries a fault
    receipt instead of the site receipt."""
    def observe(rnd, s, final=False):
        heuristic, admitted = bot.declare_gate(rnd, s, final=final)
        if details is not None:
            has_option = bool(rnd.declare_options(s))
            expected_gate = bot._declare_gate_name(rnd, s, final, heuristic)
        if profile:
            options = sorted(rnd.declare_options(s))
            public_declares = len(rnd.declarations)
        index = len(calls)
        calls.append([index, s, bool(final), bool(admitted)])
        if comparison is not None:
            opportunity = bool(admitted or rnd.declare_options(s))
            view = (rnd.banker, rnd.trump_rank, rnd.trump_suit, rnd.trump_is_nt,
                    tuple(sorted(rnd.hands[s])), rnd.declarations)
            if opportunity and comparison_view is not None:
                view = comparison_view(rnd, s, final)
            state = sha256(json.dumps(view, sort_keys=True).encode()).hexdigest() if opportunity else None
        started = time.perf_counter()
        cards = decide(rnd, s, final=final)
        secs = time.perf_counter() - started
        if comparison is not None:
            comparison.append([index, state, sorted(cards) if cards else None])
        if details is not None:
            details.append(dict(call=index, seat=s, side=side_of[s], final=bool(final),
                                has_option=has_option, expected_gate=expected_gate, seconds=secs))
            if profile:
                details[-1].update(options=options, public_declares=public_declares,
                                   choice=sorted(cards) if cards else None)
        rec = bot.last_declare_record
        if admitted or rec is not None:
            if admitted and rec is None:
                receipt = dict(stage="declare", fault="admitted declaration left no record")
            elif rec is not None and not admitted:
                receipt = dict(stage="declare", fault="declaration record without a gate admission")
            else:
                receipt = receipt_for("declare", rec)
            rec = rec or {}
            declares.append(dict(call=index, seat=s, side=side_of[s], final=bool(final), seconds=round(secs, 4),
                                 evaluated=rec.get("evaluated"), worlds=rec.get("worlds"),
                                 completed=rec.get("worlds_completed"),
                                 fallback_reason=rec.get("fallback_reason"), receipt=_json_safe(receipt)))
            if details is not None:
                for key in ("gate", "leaf_first_trick", "leaf_first_trick_fallbacks", "served_bury"):
                    if key in rec:
                        declares[-1][key] = _json_safe(rec[key])
        return cards
    return observe


class PlayCapExceeded(RuntimeError):
    """A mirror's play phase passed its wall cap: the deal faults, so no capped deal enters a result."""


def _play_fault_fields(record):
    """Keep reason codes without cards, values, or free-text error messages."""
    fields = ("schema", "reason", "error_class", "error_stage", "belief_error", "belief_error_stage")
    result = {key: record[key][:96] for key in fields if type(record.get(key)) is str}
    stages = record.get("belief_fallback_by_stage")
    if isinstance(stages, dict):
        result["belief_fallback_by_stage"] = {
            stage: stages[stage] for stage in ("base", "lead_confirm", "adaptive_worlds")
            if type(stages.get(stage)) is int
        }
    return result


def play_mirror(deal_seed, seed0, mirror, defender, exploiter, play_cap=None, *,
                declare_details=False, declaration_only=False, record_tricks=False, record_deal=False,
                declare_profile=False, declare_compare=False, play_fault_observer=None, before_play=None):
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
    details = [] if declare_details or declaration_only or declare_profile else None
    comparison = [] if declare_compare else None

    def observer(seat):
        return declare_observer(bots[seat], bots[seat].decide_declare, side_of, calls, declares,
                                details=details, profile=declare_profile, comparison=comparison)

    with served_config.process_env(defender.env), ExitStack() as stack:
        for seat in range(4):
            stack.enter_context(patch.object(bots[seat], "decide_declare", observer(seat)))
        rnd = game.start_round()
        if rnd.trump_rank != rank or bool(rnd.first_round) != (kind == "first") \
                or (fixed is not None and rnd.banker != fixed):
            raise ValueError(f"round plan {kind, rank, fixed} not realized")
        dealt_key = deal_key(rnd.deck) if record_deal else None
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
        if declaration_only:
            row = dict(mirror=mirror, ex_team=ex_team, round_kind=kind, trump_rank=rnd.trump_rank,
                        planned_banker=fixed, banker=banker, declare_calls=calls, declares=declares,
                        declare_details=details,
                        declare_worlds={side: getattr(bot, "value_declare_worlds", None) for side, bot in
                                        (("ex", bots[ex_team]), ("def", bots[1 - ex_team]))},
                        names={"ex": bots[ex_team].policy_name, "def": bots[1 - ex_team].policy_name})
            if record_deal:
                row["deal_key"] = dealt_key
            return row
        started = time.perf_counter()
        buried = bots[banker].decide_bury(rnd, banker)
        bury_secs = time.perf_counter() - started
        brec = bots[banker].last_bury_record
        bury = dict(seat=banker, side=side_of[banker], seconds=round(bury_secs, 4),
                    fallback_reason=(brec or {}).get("fallback_reason", "missing record"),
                    buried=sorted(buried), receipt=_json_safe(_receipt("bury", brec)))
        if declare_details:
            for key in ("leaf_first_trick", "leaf_first_trick_fallbacks"):
                if key in (brec or {}):
                    bury[key] = brec[key]
        rnd.bury(banker, buried)
        plays = []
        play_started = time.perf_counter()
        while rnd.phase == "play":
            seat = rnd.turn
            if before_play is not None:
                before_play(seat)
                if play_cap is not None and time.perf_counter() - play_started > play_cap:
                    raise PlayCapExceeded(f"seed {deal_seed} mirror {mirror}: play phase passed {play_cap} s")
            started = time.perf_counter()
            cards = bots[seat].decide_play(rnd, seat)
            secs = time.perf_counter() - started
            rec = bots[seat].last_decision_record or {}
            fallback = rec.get("schema") in FALLBACK_SCHEMAS or not rec.get("work_complete", True)
            belief = rec.get("belief_fallback_any", rec.get("belief_fallback"))
            if play_fault_observer is not None and (fallback or belief):
                play_fault_observer(dict(
                    seed=deal_seed, mirror=mirror, ply=len(plays), side=side_of[seat],
                    fallback=fallback, belief_fallback=bool(belief),
                    elapsed_seconds=round(secs, 4), **_play_fault_fields(rec),
                ))
            plays.append([side_of[seat], "fallback" if fallback else "search",
                          None if fallback else rec.get("worlds"),
                          int(belief) if type(belief) in (bool, int) else belief, round(secs, 4)])
            rnd.play(seat, list(cards))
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
    row = dict(mirror=mirror, ex_team=ex_team, round_kind=kind, trump_rank=rnd.trump_rank,
                planned_banker=fixed, banker=banker, ex_role="attacker" if ex_attacks else "banker",
                attacker_points=ap, kitty_points=sum(points(c) for c in rnd.buried),
                kitty_bonus=result.kitty_points, last_trick_winner=rnd.last_trick_winner,
                winner_team=result.winner_team, level_change=result.level_change,
                ex_levels=result.level_change if won else -result.level_change,
                ex_attacker_points_signed=ap if ex_attacks else -ap,
                play_cap=play_cap, play_wall=round(play_wall, 3),
                declaration=_json_safe(rnd.declaration), declare_calls=calls, declares=declares,
                bury=bury, plays=plays,
                declare_worlds={side: getattr(b, "value_declare_worlds", None) for side, b in
                                (("ex", bots[ex_team]), ("def", bots[1 - ex_team]))},
                names={"ex": bots[ex_team].policy_name, "def": bots[1 - ex_team].policy_name})
    if hasattr(exploiter, "delivery"):
        row["capacity_delivery"] = exploiter.delivery([bots[seat] for seat in range(4) if side_of[seat] == "ex"])
    if record_deal:
        row["deal_key"] = dealt_key
    if record_tricks:
        row["committed_tricks"] = [
            [len(trick.plays[0].cards), trick.winner, total_points(card for play in trick.plays for card in play.cards)]
            for trick in rnd.history
        ]
    if declare_details or declare_profile:
        row["declare_details"] = details
    if comparison is not None:
        row["declare_comparison"] = comparison
    return row


def play_deal(deal_seed, seed0, defender, exploiter, play_cap=None, *,
              declare_details=False, record_tricks=False, record_deal=False,
              declare_compare=False, play_fault_observer=None, before_play=None):
    return [play_mirror(deal_seed, seed0, mirror, defender, exploiter, play_cap,
                        declare_details=declare_details, record_tricks=record_tricks, record_deal=record_deal,
                        declare_compare=declare_compare, play_fault_observer=play_fault_observer, before_play=before_play) for mirror in (0, 1)]
