"""The canonical identity of a deal, apart from the training pipeline that also uses it.

Serving keys its exposure and sampling streams by `deal_key`; `train.data` re-exports these names,
so both sides hold one function.
"""
from __future__ import annotations

import hashlib
from collections.abc import Sequence

from ..engine.cards import make_deck
from ..rl.encode import CARD_INDEX

#: the deal identity recipe; MUST equal ``rl.value_afterstate.DEAL_KEY_SCHEMA``
#: (pinned by ``tests/test_deal_identity.py``): sha256 over the schema string and
#: the dealt deck's card codes, each length-prefixed (2 bytes, big endian)
DEAL_KEY_SCHEMA = "shengji-value-deal-key-v1"
DECK_SIZE = len(make_deck())


class TrainDataError(RuntimeError):
    """The data cannot be loaded as specified (fail closed)."""


def deal_key(deck: Sequence[str]) -> str:
    """The canonical identity of a deal: ``deck:<sha256>`` over the dealt
    108-card order (``DEAL_KEY_SCHEMA``; the recipe of
    ``rl.value_afterstate._deal_key``).  Independent of run id, policy,
    knobs, mirror and source: the same deal keys the same everywhere."""
    if (type(deck) is not list or len(deck) != DECK_SIZE
            or any(type(card) is not str or card not in CARD_INDEX for card in deck)):
        raise TrainDataError("deal key: the deck is not the dealt 108-card order")
    digest = hashlib.sha256(DEAL_KEY_SCHEMA.encode("ascii"))
    for card in deck:
        encoded = card.encode("ascii")
        digest.update(len(encoded).to_bytes(2, "big"))
        digest.update(encoded)
    return f"deck:{digest.hexdigest()}"
