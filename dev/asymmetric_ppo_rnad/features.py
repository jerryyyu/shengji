"""Strict asymmetric observation/state encoders for PerfectDou-style Actor-Critic.

- ``encode_actor_obs(rnd, seat)`` encodes ONLY deployment-legal information:
  own hand + public history (``encode_obs``) plus a 54-card ``own_kitty`` block
  populated strictly when ``seat == rnd.banker`` and zeroed for all non-banker
  seats. Hidden opponent hands and non-banker kitty never touch the actor.
- ``encode_critic_state(rnd, seat)`` appends the exact 4-hand + kitty world
  block used strictly during training to compute low-variance GAE advantages.
"""
from __future__ import annotations

from typing import Sequence

import numpy as np

from shengji.engine.round import Round
from shengji.rl.encode import CARD_INDEX, N_CARDS, encode_obs
from shengji.rl.value_afterstate import WORLD_RECEIVERS

CRITIC_WORLD_DIM = WORLD_RECEIVERS * N_CARDS


def encode_actor_obs(rnd: Round, seat: int) -> np.ndarray:
    """Strictly deployment-legal actor observation (own hand, public history,
    and banker's own buried kitty iff ``seat == rnd.banker``)."""
    base = np.asarray(encode_obs(rnd, seat), dtype=np.float32).ravel()
    own_kitty = np.zeros(N_CARDS, dtype=np.float32)
    if rnd.banker is not None and int(seat) == int(rnd.banker):
        for card in rnd.buried:
            own_kitty[CARD_INDEX[card]] += 0.5
    return np.concatenate([base, own_kitty]).astype(np.float32)


def encode_critic_state(rnd: Round, seat: int) -> np.ndarray:
    """Privileged full-world critic state: ``[actor_obs, 4_hands_plus_kitty]``."""
    obs = encode_actor_obs(rnd, seat)
    world = np.zeros((WORLD_RECEIVERS, N_CARDS), dtype=np.float32)
    for rel in range(4):
        for card in rnd.hands[(seat + rel) % 4]:
            world[rel, CARD_INDEX[card]] += 0.5
    for card in rnd.buried:
        world[4, CARD_INDEX[card]] += 0.5
    return np.concatenate([obs, world.ravel()]).astype(np.float32)


def encode_action_candidates(actions: Sequence[Sequence[str]]) -> np.ndarray:
    """Encode ``K`` legal candidate actions as a ``(K, 54)`` multi-hot matrix."""
    out = np.zeros((len(actions), N_CARDS), dtype=np.float32)
    for idx, act in enumerate(actions):
        for card in act:
            out[idx, CARD_INDEX[card]] += 0.5
    return out
