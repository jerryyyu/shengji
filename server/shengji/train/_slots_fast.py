"""Fast-path helpers for framed unified-readout play search."""
from __future__ import annotations

from typing import Any

import numpy as np


_VALID_INC_SUITS = frozenset(("S", "H", "D", "C", "T"))


def _valid_clone_header(clone: Any, trick: Any, *, pos: int, search: Any, fast: Any) -> bool:  # noqa: ANN401
    if (getattr(clone, "_trusted_rollout", False) is not True
            or type(trick) is not search.Trick
            or type(trick.plays) is not list or len(trick.plays) != pos):
        return False
    if (type(clone.ordering) is not fast.Ordering
            or type(clone.turn) is not int or type(trick.leader) is not int):
        return False
    if (not 0 <= trick.leader < 4 or clone.turn != (trick.leader + pos) % 4
            or type(clone.banker) is not int or not 0 <= clone.banker < 4):
        return False
    return type(clone.attacker_points) is int and type(clone.hands) is list and len(clone.hands) == 4


def _valid_trick_state(trick: Any, *, width: int, search: Any) -> bool:  # noqa: ANN401
    inc, points = trick.incumbent, trick.running_points
    if type(inc) is not tuple or len(inc) != 3 or type(points) is not int:
        return False
    if (type(inc[0]) is not int or not 0 <= inc[0] < 4
            or type(inc[1]) is not str or inc[1] not in _VALID_INC_SUITS):
        return False
    if type(inc[2]) is not int or not -1 <= inc[2] <= 15 or not 0 <= points <= 200:
        return False
    leader = trick.leader
    for i, play in enumerate(trick.plays):
        if (type(play) is not search.TrickPlay or play.seat != (leader + i) % 4
                or type(play.cards) is not list or len(play.cards) != width):
            return False
    return True


def projectable_reply_clone(clone: Any, pos: int, *, search: Any, fast: Any) -> bool:  # noqa: ANN401
    """True when ``clone`` admits projected reply features without full ``Round`` cloning."""
    trick = clone.trick
    if not _valid_clone_header(clone, trick, pos=pos, search=search, fast=fast):
        return False
    hand_cap = search.engine_round.HAND_SIZE
    for hand in clone.hands:
        if type(hand) is not list or len(hand) > hand_cap:
            return False
    first = trick.plays[0]
    if type(first) is not search.TrickPlay or type(first.cards) is not list or not first.cards:
        return False
    width = len(first.cards)
    leader = trick.leader
    for i in range(pos, 4):
        if len(clone.hands[(leader + i) % 4]) <= width:
            return False
    return _valid_trick_state(trick, width=width, search=search)


def prescore_reply_ply(
    frame: Any,  # noqa: ANN401
    model: Any,  # noqa: ANN401
    pending: list[int],
    *,
    features: tuple[Any, Any, Any],
) -> int:
    """Populate ``frame.reply_memo`` for all pending clones in one ply-wide forward; return new keys scored."""
    planes, scalars, keys = features
    memo = frame.reply_memo
    missing: dict[bytes, int] = {}
    for idx in pending:
        key = keys[idx]
        if key not in memo and key not in missing:
            missing[key] = idx
    if not missing:
        return 0
    rows = np.asarray(list(missing.values()), dtype=np.int64)
    logits = model.leaf_reply_logits_fused(frame.fused(model), planes[rows], scalars[rows])
    for key, row in zip(missing, logits, strict=True):
        memo[key] = row
    return len(missing)


def record_finished_values(
    frame: Any,  # noqa: ANN401
    clone_spans: list[tuple[int, int]],
    vals: Any,  # noqa: ANN401
    *,
    seat: int,
) -> None:
    """Store winning Ply-3 trick values (in ``frame.seat`` team sign) keyed by clone id."""
    if sum(n for _, n in clone_spans) != len(vals):
        return
    sign_team = 1.0 if (int(seat) - frame.seat) % 2 == 0 else -1.0
    finished: dict[int, float] = {}
    cursor = 0
    for cid, cnt in clone_spans:
        finished[cid] = sign_team * float(max(vals[cursor:cursor + cnt]))
        cursor += cnt
    frame.finished_values = finished


def _fourth_reply_entry(
    cards: list[str],
    clone: Any,  # noqa: ANN401
    rel: int,
    *,
    ctx: tuple[Any, ...],
) -> tuple[tuple[int, ...], int, int]:
    frame_seat, _, plane_maps, pts, legal_beats, actual, prior_points, _, _ = ctx
    incumbent, suit, top = actual
    won = suit is not None and legal_beats(cards, clone.trick.plays[0].cards, suit, top, clone.ordering)[0]
    winner = rel if won else (incumbent - frame_seat) % 4
    return (tuple(map(plane_maps[rel].__getitem__, cards)), prior_points + sum(map(pts.__getitem__, cards)), winner)


def project_fourth_ply(
    clone: Any,  # noqa: ANN401
    seat: int,
    candidates: list[list[str]],
    *,
    context: tuple[Any, ...],
) -> list[tuple[Any, ...]]:
    """Build projected Ply-3 child tuples and append ``(id(clone), len)`` to ``clone_spans``."""
    parent = context[1]
    replies = context[7]
    rel = (seat - context[0]) % 4
    result: list[tuple[Any, ...]] = []
    for cards in candidates:
        move = (rel, tuple(cards))
        if move not in replies:
            replies[move] = _fourth_reply_entry(cards, clone, rel, ctx=context)
        result.append((parent, *replies[move]))
    context[8].append((id(clone), len(result)))
    return result


def score_finished_values(
    frame: Any,  # noqa: ANN401
    positions: list[Any],
    seats: list[int],
    *,
    evaluator: Any,  # noqa: ANN401
    fallback: Any,  # noqa: ANN401
) -> np.ndarray | None:
    """Return values from Ply-3 finished cache, delegating uncached positions to ``fallback``."""
    res = lookup_finished_values(frame, positions, seats, evaluator=evaluator)
    if res is None:
        return None
    missing, values = res
    if missing:
        values[missing] = fallback([positions[i] for i in missing], [seats[i] for i in missing])
    return values


def lookup_finished_values(
    frame: Any,  # noqa: ANN401
    positions: list[Any],
    seats: list[int],
    *,
    evaluator: Any,  # noqa: ANN401
) -> tuple[list[int], np.ndarray] | None:
    """Split ``positions`` into cached Ply-3 finished values and remaining indices."""
    cache = getattr(frame, "finished_values", None)
    if not cache:
        return None
    expected_tricks = frame.tricks + 1
    hit_idx: list[int] = []
    hit_vals: list[float] = []
    missing: list[int] = []
    for i, pos in enumerate(positions):
        val = None
        if pos.phase == "play" and len(pos.history) == expected_tricks and not (pos.trick is not None and pos.trick.plays):
            val = cache.get(id(pos))
        if val is not None:
            hit_idx.append(i)
            hit_vals.append(val)
        else:
            missing.append(i)
    if not hit_idx:
        return None
    out = np.empty(len(positions), dtype=np.float64)
    sign = np.asarray(
        [1.0 if (int(seats[i]) - frame.seat) % 2 == 0 else -1.0 for i in hit_idx],
        dtype=np.float64,
    )
    out[hit_idx] = sign * np.asarray(hit_vals, dtype=np.float64)
    count = len(hit_idx)
    bot = evaluator.unified_bot
    evaluator.positions += count
    evaluator.model_rows += count
    bot.unified_value_rows += count
    bot.unified_value_memo += count
    return missing, out
