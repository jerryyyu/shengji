"""Condition the R55 play-world proposal on one selected class of true cards.

The evaluator and the belief model still read the ordinary position. Turn a
selected card's actual holder into a draw constraint, then fill the remaining
slots using the same marginal scores and the usual proposal. This is a
partial-information diagnostic and its result depends on that completion rule.
"""

from contextlib import contextmanager
from unittest.mock import patch

import numpy as np

from shengji.ai.belief_numpy import BeliefProposal
from shengji.engine.cards import card_rank
from shengji.rl.encode import CARD_INDEX
from shengji.train.belief_labels import belief_labels
from shengji.train.pv_search_policy import OracleWorldsError, PVSearchBot

ARMS = ("partner", "opponents", "kitty", "trumps", "aces-kings-pairs")


class OracleProbeError(OracleWorldsError):
    pass


def selective_pins(arm, rnd, seat, inp, mask):
    """New pins in actor-relative next, partner, previous, and kitty order."""
    truth = belief_labels(rnd, seat).astype(np.int64)
    public = inp["K"]
    free = truth - public
    if (free < 0).any():
        raise OracleProbeError("public holder pins exceed true hand or kitty counts")
    if (not np.array_equal(free.sum(1), inp["n_c"])
            or not np.array_equal(free.sum(0), inp["sizes"])
            or np.any((free > 0) & ~mask)):
        raise OracleProbeError("true deal contradicts the draw constraints")
    pins = np.zeros_like(free)
    if arm == "partner":
        pins[:, 1] = free[:, 1]
    elif arm == "opponents":
        pins[:, [0, 2]] = free[:, [0, 2]]
    elif arm == "kitty":
        pins[:, 3] = free[:, 3]
    elif arm in ("trumps", "aces-kings-pairs"):
        for code, card in CARD_INDEX.items():
            if arm == "trumps" and rnd.ordering.is_trump(code):
                pins[card] = free[card]
            elif arm == "aces-kings-pairs":
                if card_rank(code) in ("A", "K"):
                    pins[card] = free[card]
                else:
                    pins[card] = np.where(truth[card] == 2, free[card], 0)
    else:
        raise OracleProbeError(f"unknown information arm {arm!r}")
    return pins


class SelectiveProposal(BeliefProposal):
    def __init__(self, *args, arm, **kwargs):
        self.arm = arm
        super().__init__(*args, **kwargs)

    def __call__(self, *args, **kwargs):
        try:
            return super().__call__(*args, **kwargs)
        except Exception as exc:
            self.draw_error = exc
            raise

    def _draw_inputs(self, inp, mask):
        pins = selective_pins(self.arm, self.rnd, self.seat, inp, mask)
        self.oracle_pins = pins
        residual = {
            **inp,
            "K": inp["K"] + pins,
            "n_c": inp["n_c"] - pins.sum(1),
            "sizes": inp["sizes"] - pins.sum(0),
        }
        active = (residual["n_c"] > 0)[:, None] & (residual["sizes"] > 0)[None, :]
        return residual, mask & active


def _verify_worlds(rnd, seat, worlds, proposal):
    known = proposal.inp["K"]
    residual_counts = proposal.inp["n_c"]
    residual_sizes = proposal.inp["sizes"]
    for hands, buried in worlds:
        if sorted(hands[seat]) != sorted(rnd.hands[seat]):
            raise OracleProbeError("a delivered world changed the actor's hand")
        if not proposal.kitty_hidden and sorted(buried) != sorted(rnd.buried):
            raise OracleProbeError("a delivered world changed the known kitty")
        counts = np.zeros_like(known)
        for index, hand in enumerate([hands[(seat + i) % 4] for i in (1, 2, 3)] + [buried]):
            if index == 3 and not proposal.kitty_hidden:
                break
            for code in hand:
                counts[CARD_INDEX[code], index] += 1
        residual = counts - known
        if ((residual < 0).any() or not np.array_equal(residual.sum(1), residual_counts)
                or not np.array_equal(residual.sum(0), residual_sizes)
                or np.any((residual > 0) & ~proposal.M)):
            raise OracleProbeError("delivered worlds violated conditioned draw constraints")


@contextmanager
def oracle_play(bot, arm, receipts):
    """Bind to a research harness's exploiter bot for its play decisions only."""
    if arm not in ARMS:
        raise OracleProbeError(f"unknown information arm {arm!r}")
    if (not isinstance(bot, PVSearchBot) or not bot.belief_worlds
            or not bot.world_history_legal or bot._oracle_on()):
        raise OracleProbeError("expected a standard history-legal belief search bot")
    original = bot._belief_worlds
    fault = None

    def conditional(rnd, seat, mem, refusals, check_budget):
        nonlocal fault
        proposal = None
        proposal_error = None

        def make(*args, **kwargs):
            nonlocal proposal, proposal_error
            try:
                proposal = SelectiveProposal(*args, arm=arm, **kwargs)
            except Exception as exc:
                proposal_error = exc
                raise
            return proposal

        with patch.object(bot, "_make_belief_proposal", make):
            worlds, attempts, stats = original(rnd, seat, mem, refusals, check_budget)
        try:
            if proposal is None or stats["belief_fallback"] or len(worlds) != bot.worlds:
                if proposal is not None:
                    proposal_error = getattr(proposal, "draw_error", None)
                raise OracleProbeError(
                    f"conditional draw failed its full-world contract: arm={arm} seat={seat} "
                    f"trick={len(rnd.history)} position={len(rnd.trick.plays)} "
                    f"proposal_built={proposal is not None} belief_fallback={stats['belief_fallback']} "
                    f"belief_error={stats.get('belief_error')} worlds={len(worlds)}/{bot.worlds}"
                ) from proposal_error
            fill = stats["history_fill_worlds"]
            if type(fill) is not int or not 0 <= fill <= len(worlds):
                raise OracleProbeError("invalid history-fill count")
            # The history sampler appends ordinary R55 fill worlds after its proposals.
            _verify_worlds(rnd, seat, worlds[:len(worlds) - fill], proposal)
        except OracleProbeError as exc:
            fault = exc
            raise
        receipts.append({"arm": arm, "seat": seat, "worlds": len(worlds),
                         "pins": int(proposal.oracle_pins.sum()),
                         "pins_by_receiver": proposal.oracle_pins.sum(0).tolist(),
                         "fill_worlds": fill, "unchecked_worlds": stats["history_unchecked_worlds"]})
        return worlds, attempts, stats

    with patch.object(bot, "_belief_worlds", conditional):
        yield
    if fault is not None:
        # An optional stage can abandon before the fault reaches decide_play.
        raise fault
