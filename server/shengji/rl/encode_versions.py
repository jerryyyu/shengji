"""Versioned observation encoding: v1 unchanged, later versions APPEND.

``encode.py`` is deliberately NOT edited by this module.  Its bytes are an
identity: ``encode.ENCODER_SOURCE_SHA256S`` hashes the file, the transitive
contract in ``encoder_identity`` hashes it again, and
``train.cwv_data.cwv_encoder_identity`` folds that digest into the
``implementation_sha256`` that ``ai.cwv_policy.verify_checkpoint_identity``
accepts archived complete-world checkpoints on.  Any edit to ``encode.py``
-- even a purely additive one -- orphans those checkpoints and the registry
bots built on them.  That is what made PR #283 a wrong-shape change, and it
is why encoder v2 lives here instead.

The contract:

* ``encode_obs(rnd, seat)`` is ``encode.encode_obs(rnd, seat)``, delegated,
  so v1 is byte-identical by construction rather than by inspection.
* ``encode_obs(rnd, seat, version=n)`` for ``n > 1`` returns the v1 vector
  followed by that version's extra columns -- a strict extension, so
  ``encode_obs(..., version=n)[:531] == encode_obs(..., version=1)``.
* A consumer picks its version from the WIDTH ITS OWN CHECKPOINT DECLARES
  (``encoder_version_for``), never from the ``ENC_VERSION`` global.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping

from ..engine.cards import SUITS, TRUMP, total_points
from ..engine.combos import decompose
from ..engine.legal import beats
from ..engine.round import Round
from ..ai.memory import Memory
from . import encode as _v1
from .encode import ENC_VERSION, N_CARDS, OBS_DIM, OBS_SCHEMA  # noqa: F401  (re-export)

#: the highest version ``encode_obs`` can emit
ENC_VERSION_MAX = 7
OBS_SCHEMA_BY_VERSION = {
    1: OBS_SCHEMA,
    2: "rl-observation-v2-trick-state",
    # 3 is RESERVED for Codex's own-hand control block (PR #336, archived
    # checkpoints runACDEF-v3 and the 768-cluster probes carry that number).
    # Version 4 is v2 plus the opponent-pair block and does NOT include 3;
    # the two blocks can be combined under a later number if both pay.
    4: "rl-observation-v4-opponent-pairs",
    # Version 5 is v2 plus the banker's own buried kitty and does NOT include
    # 3 or 4: v4's opponent-pair block was measured (ten windows, null in play)
    # and bundling it here would confound the one change under test.  The two
    # can still be combined under a later number if both pay.
    5: "rl-observation-v5-banker-kitty",
    # Version 6 is the ONE version that is not a strict extension: v2's columns with the
    # unseen plane CORRECTED (the banker's own burial removed) plus a kitty_known flag.
    6: "rl-observation-v6-banker-kitty-corrected",
    # Version 7 is v2 plus who acts next (``encode_next_actor``); like v5 it does
    # not include 3, 4, 5 or 6.
    7: "rl-observation-v7-next-actor",
}
#: v2 appends 16 trick-local, 5 points-regime and 8 hand-shape columns
_OBS_EXTRA_V2 = 16 + 5 + 8                                   # = 29
#: v4 appends the 75 opponent-pair columns of ``encode_opponent_pairs``
_OBS_EXTRA_V4 = 5 + 5 + 5 + 45 + 15                          # = 75
OBS_DIM_BY_VERSION = {1: OBS_DIM, 2: OBS_DIM + _OBS_EXTRA_V2}  # 531, 560
#: v5 appends the 56 banker-kitty columns of ``encode_banker_kitty``
_OBS_EXTRA_V5 = 1 + 54 + 1                                   # = 56
OBS_DIM_BY_VERSION[4] = OBS_DIM_BY_VERSION[2] + _OBS_EXTRA_V4  # 635
OBS_DIM_BY_VERSION[5] = OBS_DIM_BY_VERSION[2] + _OBS_EXTRA_V5  # 616
#: v6 is the ONE version that is not a strict extension of v1: it CORRECTS the unseen plane
#: (columns 432:486, inside the v1 block) by removing the banker's own burial, then appends a
#: single kitty_known flag.  561 is chosen because it is a width no other version claims --
#: dispatch is by width, and a corrected net emitted at v2's 560 would be served the
#: UNCORRECTED plane with nothing to catch it (measured: kitty-serve-mismatch-probe.txt).
_OBS_EXTRA_V6 = 1
OBS_DIM_BY_VERSION[6] = OBS_DIM_BY_VERSION[2] + _OBS_EXTRA_V6  # 561
#: v7 appends the 4 next-actor columns of ``encode_next_actor``
_OBS_EXTRA_V7 = 4
OBS_DIM_BY_VERSION[7] = OBS_DIM_BY_VERSION[2] + _OBS_EXTRA_V7  # 564
#: Widths that archived checkpoints of a reserved, unregistered version carry.
#: Dispatch is by width, so no registered version may produce one of these: an
#: archived v3 net (observation 568, complete-world public 569) would otherwise
#: be served that version's encoder without any width or identity mismatch.
RESERVED_OBS_DIMS = {3: 568}
assert not set(RESERVED_OBS_DIMS.values()) & set(OBS_DIM_BY_VERSION.values())
assert not {dim + 1 for dim in RESERVED_OBS_DIMS.values()} \
    & {dim + 1 for dim in OBS_DIM_BY_VERSION.values()}
#: Versions whose vector is ANOTHER version's vector with columns appended at its
#: end: ``encode_obs(..., version=v)[:OBS_DIM_BY_VERSION[base]]`` is the base
#: version's vector, byte for byte.  A net trained at ``base`` can therefore be
#: widened to ``v`` by giving the appended inputs zero weight.  v6 is absent: it
#: rewrites columns inside the v1 block.
APPENDS_TO = {2: 1, 4: 2, 5: 2, 7: 2}


def check_version(version: object) -> int:
    """The encoder version ``version`` names, or raise."""
    if isinstance(version, bool) or not isinstance(version, int) \
            or version not in OBS_DIM_BY_VERSION:
        raise ValueError(f"unknown encoder version {version!r}")
    return int(version)


def obs_dim(version: int = ENC_VERSION) -> int:
    """The observation width of encoder ``version``."""
    return OBS_DIM_BY_VERSION[check_version(version)]


def obs_schema(version: int = ENC_VERSION) -> str:
    return OBS_SCHEMA_BY_VERSION[check_version(version)]


def encoder_version_for(arch: object) -> int:
    """The encoder version a CHECKPOINT was trained with.

    Dispatch is by checkpoint, never by the ``ENC_VERSION`` global: a
    checkpoint states its own input width (``train.model.DEFAULT_ARCH``
    records ``arch['obs_dim']``; an exported net's first trunk weight
    carries it), and exactly one encoder version produces that width.
    Accepts an arch mapping or a bare observation width.
    """
    width = arch.get("obs_dim") if isinstance(arch, Mapping) else arch
    if isinstance(width, bool) or not isinstance(width, int):
        raise ValueError("encoder dispatch needs an integer obs_dim")
    for version, dim in OBS_DIM_BY_VERSION.items():
        if dim == width:
            return version
    for version, dim in RESERVED_OBS_DIMS.items():
        if dim == width:
            raise ValueError(f"obs_dim {width} is reserved encoder v{version}, which this tree "
                             "does not register")
    raise ValueError(f"no encoder version produces obs_dim {width}")


def trick_state(rnd: Round, seat: int) -> tuple[int | None, str | None, int]:
    """``(winning seat, lead effective suit, points on the table)`` for the
    trick in progress, or ``(None, None, 0)`` when ``seat`` is on lead.

    ``Round`` keeps a running incumbent only inside a trusted rollout; on the
    ordinary path the winner is resolved when the trick completes.  This
    recomputes it the same way ``Round`` does, so the observation can carry a
    fact the acting player plainly has and the v1 vector never stated.
    """
    del seat
    trick = rnd.trick
    if trick is None or not trick.plays:
        return None, None, 0
    o = rnd.ordering
    assert o is not None
    lead = trick.plays[0].cards
    winner = trick.plays[0].seat
    inc_suit = o.eff_suit(lead[0])
    inc_top = decompose(lead, o).top_level()
    for tp in trick.plays[1:]:
        won, top = beats(tp.cards, lead, inc_suit, inc_top, o)
        if won:
            winner, inc_top = tp.seat, top
            inc_suit = o.eff_suit(tp.cards[0])
    points = total_points(c for tp in trick.plays for c in tp.cards)
    return winner, o.eff_suit(lead[0]), points


def encode_obs_v2_columns(rnd: Round, seat: int, *, mem: Memory | None = None) -> list[float]:
    """The 29 columns encoder v2 APPENDS to the v1 vector.

    ``own_kitty=False`` is v1's historical setting and the v2 columns must see the same
    unseen set.  ``encode_obs`` builds that Memory once and passes it in; a direct caller
    that omits it gets the identical object built here.
    """
    o = rnd.ordering
    assert o is not None
    if mem is None:
        mem = Memory(rnd, seat, own_kitty=False)
    return _v2_columns_from_unseen(rnd, seat, mem.unseen)


def _v2_columns_from_unseen(rnd: Round, seat: int,
                            unseen: Counter[str], *, trump_fraction: float | None = None) -> list[float]:
    """Shared feature arithmetic after public unseen counts are available.

    The reference entry point obtains them from Memory. The inference-only
    static adapter can reuse its validated v1 observation's half-copy plane.
    Neither caller changes the 29 feature definitions or private-kitty rule.
    """
    o = rnd.ordering
    assert o is not None
    obs: list[float] = []

    # --- the trick in progress (16) -----------------------------------
    winner, lead_suit, trick_pts = trick_state(rnd, seat)
    winner_rel = [0.0] * 4
    if winner is not None:
        winner_rel[(winner - seat) % 4] = 1.0
    obs += winner_rel
    obs.append(1.0 if (winner is not None and winner != seat
                       and (winner - seat) % 2 == 0) else 0.0)
    obs.append(min(trick_pts, 80) / 80.0)
    lead_onehot = [0.0] * 5
    if lead_suit is not None:
        lead_onehot[(list(SUITS) + [TRUMP]).index(lead_suit)] = 1.0
    obs += lead_onehot
    played_here = 0 if rnd.trick is None else len(rnd.trick.plays)
    position = [0.0] * 4
    position[min(played_here, 3)] = 1.0
    obs += position
    obs.append(len(rnd.trick.plays[0].cards) / 6.0
               if (rnd.trick is not None and rnd.trick.plays) else 0.0)

    # --- the points regime (5) ----------------------------------------
    # A point near the 80 threshold decides the level; a point at 20 does not.
    # v1 gave only a linear fraction of 200 and never stated the kink.
    pts_now = min(rnd.attacker_points, 200)
    obs.append(max(-1.0, min(1.0, (pts_now - 80) / 80.0)))
    band = [0.0] * 4
    band[0 if pts_now < 40 else 1 if pts_now < 80 else 2 if pts_now < 120 else 3] = 1.0
    obs += band

    # --- what the hand is made of (8) ---------------------------------
    hand = rnd.hands[seat]
    eff = [o.eff_suit(c) for c in hand]
    for name in list(SUITS) + [TRUMP]:
        obs.append(eff.count(name) / 27.0)
    if trump_fraction is None:
        trump_fraction = sum(1 for c in unseen.elements() if o.eff_suit(c) == TRUMP) / 27.0
    obs.append(trump_fraction)
    counts = Counter(hand)
    obs.append(sum(1 for v in counts.values() if v >= 2) / 13.0)
    obs.append(len(hand) / 27.0)

    assert len(obs) == _OBS_EXTRA_V2
    return obs


def encode_obs(rnd: Round, seat: int, *, version: int = ENC_VERSION) -> list[float]:
    """The observation of ``seat`` in encoder ``version``.

    Version 1 IS ``encode.encode_obs`` -- the same call, not a copy -- so its
    bytes cannot drift.  Later versions append to it.
    """
    version = check_version(version)
    # ONE public Memory for every block below.  v1, the v2 columns and the v4 columns each
    # used to construct their own -- identical object, identical inputs -- so an encode paid
    # for Memory two or three times.  Memory.__init__ was 77% of a v2 encode.
    mem = Memory(rnd, seat, own_kitty=False)
    obs = _v1.encode_obs(rnd, seat, mem=mem)
    assert len(obs) == OBS_DIM
    if version == 4:
        from .encode_opponent_pairs import OPPONENT_PAIR_COLUMNS, opponent_pair_columns
        # Both blocks use the same public unseen counts and divide by 27.
        pairs = opponent_pair_columns(rnd, seat, mem)
        trump = pairs[OPPONENT_PAIR_COLUMNS.index(f"unseen_frac:{TRUMP}")]
        obs += _v2_columns_from_unseen(rnd, seat, mem.unseen, trump_fraction=trump)
        obs += pairs
    elif version >= 2:
        obs += encode_obs_v2_columns(rnd, seat, mem=mem)
    if version == 5:
        # The ONE block that adds a fact rather than restating one: the burial
        # the acting seat made itself.  Zero for every other seat.
        from .encode_banker_kitty import banker_kitty_columns
        obs += banker_kitty_columns(rnd, seat)
    if version == 6:
        # NOT an append: v6 CORRECTS the v1 unseen plane, then appends one flag.  This is the
        # only version that rewrites a v1 column, and it is why widen_to refuses it.
        from .encode_banker_kitty_corrected import (banker_kitty_corrected_columns,
                                                    corrected_unseen_plane, UNSEEN)
        obs[UNSEEN] = corrected_unseen_plane(rnd, seat)
        obs += banker_kitty_corrected_columns(rnd, seat)
    if version == 7:
        # Who acts next: the one Markov fact a trick-boundary state lacks.
        from .encode_next_actor import next_actor_columns
        obs += next_actor_columns(rnd, seat)
    assert len(obs) == OBS_DIM_BY_VERSION[version]
    return obs


def call_encode(encoder, rnd: Round, seat: int, version: int = ENC_VERSION) -> list[float]:
    """Call ``encoder`` for ``version``, using the HISTORICAL two-argument
    call shape for v1.

    Consumers pass their own module-level ``encode_obs`` name, so a caller
    that wraps or replaces it (the privacy witness, the leaf-encoding
    recorders in the suite) still sees exactly the call v1 always made.  A
    version keyword only appears when a later version is actually wanted.
    """
    return encoder(rnd, seat) if check_version(version) == ENC_VERSION \
        else encoder(rnd, seat, version=version)


__all__ = [
    "APPENDS_TO", "ENC_VERSION", "ENC_VERSION_MAX", "OBS_DIM", "OBS_DIM_BY_VERSION",
    "OBS_SCHEMA", "OBS_SCHEMA_BY_VERSION", "RESERVED_OBS_DIMS", "check_version", "encode_obs",
    "encode_obs_v2_columns", "encoder_version_for", "obs_dim", "obs_schema",
    "trick_state", "call_encode",
]
