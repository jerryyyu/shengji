"""The policy prior's NumPy root rows, apart from its trainer (`train.policy_prior`).

The served search builds prior inputs with `root_tensors` and `flat_input`; `policy_prior`
re-exports every name here, so the trainer and serving hold one definition.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from ..rl.encode import CARD_INDEX, N_CARDS, encode_obs
from ..rl.public_history import HISTORY_EVENT_DIM      # torch-free (douzero_micro imports torch)
from ..rl.value_afterstate import WORLD_RECEIVERS, ValueAfterstateError, ValueAfterstateTensors
from ..rl.value_afterstate_v2 import public_dim, widen_to
from ..rl.value_afterstate_v2 import tensors_from_round as tensors_at

if TYPE_CHECKING:
    from ..engine.round import Round

__all__ = ["CARD_INDEX", "ENC_VERSION", "INPUT_DIM", "N_CARDS", "WORLD_RECEIVERS", "PolicyPriorError",
           "flat_input", "input_dim", "root_tensors"]

ENC_VERSION = 2


def input_dim(version: int = ENC_VERSION) -> int:
    """Width of a flat root row for encoder ``version``: public block + world + perspective."""
    return public_dim(version) + WORLD_RECEIVERS * N_CARDS + 2


INPUT_DIM = input_dim(ENC_VERSION)      # v2 public 561 + world 270 + perspective 2 = 833
assert INPUT_DIM == 833, "the published v2 root-row layout is 833 wide"


class PolicyPriorError(ValueError):
    """A record, tensor or checkpoint the prior refuses."""


# ----------------------------------------------------------------- root tensors

def root_tensors(rnd: Round, seat: int, version: int = ENC_VERSION) -> ValueAfterstateTensors:
    """Tensors of a ROOT state at encoder ``version`` (v2 by default: the published
    prior and every archived extraction).  The frozen afterstate builder refuses an
    empty history (the opening lead), so that case is built by hand with a one-event
    placeholder history and widened to ``version``; every other root goes through
    the builder unchanged."""
    try:
        return tensors_at(rnd, seat, version=version)
    except ValueAfterstateError:
        public = np.asarray([*encode_obs(rnd, seat), float(rnd.phase == "round_end")], dtype=np.float32)
        world = np.zeros((WORLD_RECEIVERS, N_CARDS), dtype=np.float32)
        for rel in range(4):
            for card in rnd.hands[(seat + rel) % 4]:
                world[rel, CARD_INDEX[card]] += 0.5
        for card in rnd.buried:
            world[4, CARD_INDEX[card]] += 0.5
        attacker = rnd.is_attacker(seat)
        v1 = ValueAfterstateTensors(public, np.zeros((1, HISTORY_EVENT_DIM), np.float32), world,
                                    np.asarray([float(attacker), float(not attacker)], np.float32))
        return widen_to(v1, rnd, seat, version)


def flat_input(t: ValueAfterstateTensors, version: int = ENC_VERSION) -> np.ndarray:
    x = np.concatenate([t.public.ravel(), t.world.ravel(), t.perspective.ravel()]).astype(np.float32)
    if x.shape != (input_dim(version),):
        raise PolicyPriorError(f"root input width {x.shape[0]} != {input_dim(version)} (encoder v{version})")
    return x
