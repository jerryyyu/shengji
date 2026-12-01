"""Opt-in R55 play research for the banker hand or kitty declaration bound.

Build sides from the pinned R55 environment. Run one decision at a time per
process: the learned-input adjustment is scoped to the current root, but
the training module's actor-memory hook is shared within a process.
"""
from collections import Counter
from copy import copy
from unittest.mock import patch

from shengji.ai.belief_numpy import BeliefProposal
from shengji.ai.memory import Memory
from shengji.ai.refusal import pin_unplayed_attempt
from shengji.rl.encode import CARD_INDEX
from shengji.train import belief_labels
from shengji.train.banker_kitty_sampler import banker_kitty_bounds
from shengji.train.pv_search_policy import OracleWorldsError

RECIPE = "banker-kitty-union"


class BankerSupportError(OracleWorldsError):
    """A decision cannot certify the declaration evidence in its sampled worlds."""


def _without_declaration_pin(mem, banker, bounds):
    adjusted = copy(mem)
    adjusted.known = mem.known.copy()
    adjusted.known_by_holder = mem.known_by_holder.copy()
    for code, count in bounds.items():
        if adjusted.known.pop(code, None) != (banker, count):
            raise BankerSupportError("expected a banker declaration pin at the play root")
    return adjusted


def _matches(hands, buried, banker, bounds):
    available = Counter(hands[banker])
    available.update(buried)
    return all(available[code] >= count for code, count in bounds.items())


class _UnionProposal(BeliefProposal):
    def __init__(self, *args, banker, bounds, **kwargs):
        self.banker, self.bounds = banker, bounds
        super().__init__(*args, **kwargs)

    def _draw_inputs(self, inp, mask):
        banker = (self.banker - self.seat) % 4 - 1
        mask = mask.copy()
        for code, count in self.bounds.items():
            row = CARD_INDEX[code]
            required = count - inp["K"][row, banker] - inp["K"][row, 3]
            free = inp["n_c"][row]
            if required > free:
                raise BankerSupportError("too few hidden copies for the banker declaration")
            if 0 < required == free:
                # When all free copies must satisfy the bound, outside
                # receivers are impossible before drawing.
                for receiver in range(3):
                    if receiver != banker:
                        mask[row, receiver] = False
        return inp, mask

    def __call__(self, rnd, seat, mem):
        hands, buried = super().__call__(rnd, seat, mem)
        if _matches(hands, buried, self.banker, self.bounds):
            return hands, buried
        return None


class BankerSupportSide:
    """Wrap a pinned R55 side for the paired harness."""

    def __init__(self, base, *, enabled=False):
        self.base = base
        self.env = base.env
        self.enabled = enabled
        self.name = f"{base.name}-{RECIPE}" if enabled else base.name

    def make(self, seed):
        bot = self.base.make(seed)
        if not self.enabled:
            return bot
        if (bot.policy_name != self.base.name or not bot.belief_worlds
                or not bot.world_history_legal or bot.belief_declarations or bot._oracle_on()):
            raise BankerSupportError("expected a standard R55 belief-search bot")
        _bind_play(bot)
        bot.policy_name = self.name
        return bot


def _bind_play(bot):
    decide = bot.decide_play
    draw = bot._belief_worlds
    actor_memory = belief_labels.actor_memory

    def play(rnd, seat):
        if not rnd.declaration or rnd.declaration["seat"] != rnd.banker or seat == rnd.banker:
            return decide(rnd, seat)
        root_memory = Memory(rnd, seat)
        banker = rnd.banker
        bounds = banker_kitty_bounds(rnd, seat, root_memory)
        if not bounds:
            return decide(rnd, seat)

        def learned_memory(root, acting, refusals):
            if root is not rnd or acting != seat:
                return actor_memory(root, acting, refusals)
            mem = _without_declaration_pin(root_memory, banker, bounds)
            for refusal in refusals:
                pin_unplayed_attempt(mem, root, refusal, acting)
            return mem

        def proposal(*args, **kwargs):
            return _UnionProposal(*args, banker=banker, bounds=bounds, **kwargs)

        fault = None

        def constrained_draw(root, acting, mem, refusals, check_budget):
            nonlocal fault
            if root is not rnd or acting != seat:
                return draw(root, acting, mem, refusals, check_budget)
            try:
                mem = _without_declaration_pin(mem, banker, bounds)
            except BankerSupportError as exc:
                fault = exc
                raise
            with patch.object(bot, "_make_belief_proposal", proposal):
                worlds, attempts, stats = draw(root, acting, mem, refusals, check_budget)
            if (len(worlds) != bot.worlds or stats.get("belief_fallback") != 0
                    or stats.get("history_fill_worlds") != 0
                    or any(not _matches(hands, buried, banker, bounds)
                           for hands, buried in worlds)):
                fault = BankerSupportError("uncertified banker declaration draw")
                raise fault
            return worlds, attempts, stats

        with (patch.object(belief_labels, "actor_memory", learned_memory),
              patch.object(bot, "_belief_worlds", constrained_draw)):
            cards = decide(rnd, seat)
        if fault is not None:
            # Optional search stages may catch a draw fault before it reaches the caller.
            raise fault
        return cards

    bot.decide_play = play
