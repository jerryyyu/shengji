"""Research proposal respecting public copy caps from short-pair follows."""

from collections import Counter
from functools import partial

import numpy as np

from dev.s176.accepted_tractor_mask import AcceptedTractorProposal
from shengji.ai.belief_numpy import BeliefNumpyError
from shengji.ai.history_legality import follow_events
from shengji.engine.legal import pair_count
from shengji.rl.encode import CARD_INDEX
from shengji.train.belief_seq import BeliefSeqError, _SUBSETS, sample_worlds_faithful


def follow_copy_caps(rnd, seat, inp):
    """Translate short-pair evidence into upper bounds on free copies."""
    counts, known = inp["n_c"], inp["K"]
    caps = np.broadcast_to(counts[:, None], known.shape).copy()
    order = rnd.ordering
    suits = {}
    for code, row in CARD_INDEX.items():
        suits.setdefault(order.eff_suit(code), []).append((code, row))
    for event in follow_events(rnd, seat):
        led_pairs = pair_count(list(event.lead))
        if not led_pairs:
            continue
        suit = order.eff_suit(event.lead[0])
        shown = [code for code in event.cards if order.eff_suit(code) == suit]
        if pair_count(shown) >= led_pairs:
            continue
        # With fewer pairs shown than led, any pair available at the time
        # must have been played. A hand short in suit also had to play all of it.
        played = Counter(event.later)
        receiver = (event.seat - seat) % 4 - 1
        for code, row in suits[suit]:
            limit = max(0, 1 - played[code]) - known[row, receiver]
            caps[row, receiver] = min(caps[row, receiver], limit)
    if (caps < 0).any():
        raise BeliefNumpyError("known copies contradict a short-pair follow")
    return caps


_SUBSETS_INT = _SUBSETS.astype(np.int64)
_RECEIVER_DEBIT = _SUBSETS_INT.T[None, :, :]


def draw_capped_worlds(P, counts, mask, sizes, worlds, rng, *, caps, capacity=False):
    """Sequential weighted draws with exact residual feasibility checks.

    These are proposal draws. Completion guarantees the copy caps and hand
    sizes. The history validator still checks constraints outside these bounds.
    """
    remaining = np.asarray(counts, dtype=np.int64).copy()
    limits = np.broadcast_to(np.where(mask, caps, 0), (worlds, *caps.shape)).astype(np.int64).copy()
    demands = np.broadcast_to(sizes, (worlds, len(sizes))).astype(np.int64).copy()
    result = np.zeros_like(limits, dtype=np.int16)
    seats = np.arange(worlds)
    copies = rng.permutation(np.repeat(np.arange(len(remaining)), remaining))

    # For each receiver subset, each card can fill at most its residual
    # copies or its combined edge capacities into that subset, whichever is less.
    subset_fill = np.minimum(remaining[None, :, None], limits @ _SUBSETS_INT.T).sum(1)
    if demands[0].sum() != len(copies) or (demands @ _SUBSETS_INT.T > subset_fill).any():
        raise BeliefSeqError("infeasible capped world inputs")
    weights = np.where(mask, P, 0.0)
    if not np.isfinite(weights).all() or (weights < 0).any():
        raise BeliefSeqError("world probabilities must be finite and nonnegative")
    expected = remaining @ weights
    for card in copies:
        card_fill = limits[:, card] @ _SUBSETS_INT.T
        old_fill = np.minimum(remaining[card], card_fill)
        remaining[card] -= 1
        next_fill = np.minimum(remaining[card], card_fill[:, None, :] - _RECEIVER_DEBIT)
        after_fill = subset_fill[:, None, :] - old_fill[:, None, :] + next_fill
        after_demand = (demands @ _SUBSETS_INT.T)[:, None, :] - _RECEIVER_DEBIT
        eligible = ((after_fill >= after_demand).all(-1)
                    & (limits[:, card] > 0) & (demands > 0))
        if not eligible.any(-1).all():
            raise BeliefSeqError("capped draw found no completable receiver")
        weight = weights[card]
        if capacity:
            expected = np.maximum(0, expected - weight)
            weight = weight * (demands / np.maximum(expected, 1e-9))
        weight = np.where(eligible, weight, 0.0)
        peak = weight.max(-1, keepdims=True)
        weight = np.where(peak > 0, weight / np.where(peak > 0, peak, 1), eligible)
        cdf = np.cumsum(weight, -1)
        cdf /= cdf[:, -1:]
        receiver = (cdf <= rng.random(worlds)[:, None]).sum(-1)
        if (receiver >= len(sizes)).any() or not eligible[seats, receiver].all():
            raise BeliefSeqError("capped draw selected an infeasible receiver")
        result[seats, card, receiver] += 1
        demands[seats, receiver] -= 1
        limits[seats, card, receiver] -= 1
        subset_fill = after_fill[seats, receiver]
    return result


class ShortPairProposal(AcceptedTractorProposal):
    """Draw within short-pair caps before validating the full history."""

    DRAW_CONSTRAINTS_VERSION = "short-pair-copy-caps-v1"

    def __init__(self, *args, replay_receiver_exclusions=None, **kwargs):
        self._replay_mask = replay_receiver_exclusions is not None
        super().__init__(*args, replay_receiver_exclusions=replay_receiver_exclusions, **kwargs)

    def _draw_inputs(self, inp, mask):
        self.free_copy_caps = follow_copy_caps(self.rnd, self.seat, inp)
        blocked = (inp["n_c"][:, None] > 0) & (self.free_copy_caps == 0)
        if self._replay_mask:
            if (mask & blocked).any():
                raise BeliefNumpyError("replay receiver mask omits a zero copy cap")
        else:
            if self._unconditioned_mask is None:
                self._unconditioned_mask = mask.copy()
            inp, mask = super()._draw_inputs(inp, mask & ~blocked)
        self._active_copy_caps = mask & (self.free_copy_caps < inp["n_c"][:, None])
        return inp, mask

    def draw_constraints_receipt(self):
        return {
            "version": self.DRAW_CONSTRAINTS_VERSION,
            "copy_caps": [[int(row), int(receiver), int(self.free_copy_caps[row, receiver])]
                          for row, receiver in np.argwhere(self._active_copy_caps)],
        }

    def _draw_world_counts(self):
        if not self._active_copy_caps.any():
            return super()._draw_world_counts()
        draw = partial(draw_capped_worlds, caps=self.free_copy_caps, capacity=self.capacity)
        if self.faithful:
            draw = partial(sample_worlds_faithful, draw=draw)
        return draw(self.Q, self.inp["n_c"], self.M, self.inp["sizes"], self.batch, self.rng)
