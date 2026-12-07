"""The greedy trick finish and its reply helpers, shared by the served value leaf.

`greedy_finish_current_trick` finishes the CURRENT trick of a set of clones (all
at the same ply) by greedy reply plies, never further.  In each ply the seat to
act replies by ONE-STEP VALUE GREED inside its sampled world: its candidates are
the policy's top ``keep`` legal follows plus production's heuristic follow when
that is not among them; each candidate is applied, the rest of the trick is
finished by production's heuristic (`finish_current_trick`), and the value head
is read at that trick boundary from THAT seat's team; the seat plays its
highest-valued candidate (ties: policy order, the heuristic's last).  This is
perfect-information play inside a determinised world.  The served
``leaf_greedy_finish`` value leaf (`policy_value_search`) and the unified
readout (`unified_slots`) call it; `pv_reroot` uses `single_component_leads`
and `depth_override`; `pv_two_trick` uses `legal_replies` and `shallow_round`.

A follower's legal replies are the capped legal enumeration the admission
scores; a leader's are its single-component leads (a single, a pair or a
tractor), ranked by mean card log-odds.  The fast clones
(`child_position_fast`, `reply_children_fast`) and the compact listings
(`legal_replies_compact`, `pv_native`) build the same children and listings as
the Python references, and run only while those references are intact.
"""
from __future__ import annotations

import math
from collections import Counter
from itertools import islice

from functools import partial

import numpy as np

from ..ai.cwv_policy import afterstate, child_position, default_finisher, finish_current_trick
from ..engine import round as engine_round
from ..engine.round import Round, Trick, TrickPlay
from ..engine.combos import find_tractor_runs
from ..harvest.legal import MAX_TRACTOR, _lead_groups, iter_follow_actions
from . import pv_native
try:
    from . import _reply_fast
except ImportError:      # not built: the reply children take the Python reference
    _reply_fast = None
from .pv_search_policy import PVSearchPolicyError

#: the references the fast clones stand for, frozen at import
#: (`pv_native.ReferenceSnapshot`): the fast twins run only while they are
#: intact and the names in use are those very objects
import copy as _copy_module  # noqa: E402
import copyreg as _copyreg_module
# copy.copy's registries are shared with every library that registers a
# reducer; only their entries for Round bear on cloning a Round
_CLONE_REFERENCES = pv_native.ReferenceSnapshot(
    afterstate, child_position, _copy_module.copy,
    keyed={"dispatch_table": (Round,), "_copy_atomic_types": (Round,),
           "_copy_builtin_containers": (Round,), "_copy_dispatch": (Round,)})


def clone_references_intact(*functions) -> bool:
    """`afterstate`, `child_position` and ``copy.copy`` as captured, and
    ``functions`` (the names the caller resolves) are those objects."""
    return (_copy_module.copy is _CLONE_REFERENCES.entries[2][0]
            and _CLONE_REFERENCES.intact(*functions))

#: the stop-fraction deadline is also checked every this-many clones inside a ply
TREE_BUDGET_STRIDE = 16


def depth_override(d, a: int, b: int, zmin: float) -> dict:
    """The paired override gate (`pv_reroot`): is the DEPTH evidence alone in
    favour of column ``a`` over column ``b``?  ``d`` is the ``(V, n)``
    depth-correction matrix; ``y_w = d[w, a] - d[w, b]`` over the V visited
    worlds, ``delta = mean(y)``, ``se = sd(y, ddof=1) / sqrt(V)``,
    ``z = delta / se``.  Override only with ``V >= 2``, ``delta > 0`` and
    ``z >= zmin``.  The v0 gap between the two candidates is never evidence.

    Returns ``delta``, ``se`` (``inf`` when V < 2), ``z`` and ``override``."""
    d = np.asarray(d, dtype=np.float64)
    y = d[:, a] - d[:, b]
    delta = float(y.mean())
    if len(y) < 2:
        return {"delta": delta, "se": math.inf, "z": 0.0, "override": False}
    se = float(y.std(ddof=1) / math.sqrt(len(y)))
    if se > 0:
        z = delta / se
    elif delta != 0:
        z = math.copysign(math.inf, delta)     # the same difference in every world
    else:
        z = 0.0
    return {"delta": delta, "se": se, "z": z, "override": bool(delta > 0 and z >= zmin)}


def single_component_leads(hand, ordering) -> list[list[str]]:
    """The legal leads of one component -- singles, pairs, tractors -- in
    `harvest.legal.iter_lead_actions`' own order (they are its first three
    sections, before any throw, so its cap never truncates them).  A single
    component always stands: the engine cannot refuse one."""
    groups = list(_lead_groups(list(hand), ordering))
    out, seen = [], set()

    def emit(key):
        if key not in seen:
            seen.add(key)
            out.append(list(key))
    for _, cards in groups:
        for code in sorted(set(cards)):
            emit((code,))
    for _, cards in groups:
        counts = Counter(cards)
        for code in sorted(counts):
            if counts[code] >= 2:
                emit((code, code))
    for _, cards in groups:
        for length in range(2, MAX_TRACTOR + 1):
            runs = find_tractor_runs(cards, ordering, length)
            if not runs:
                break
            for run in sorted(tuple(sorted(r)) for r in runs):
                emit(run)
    return out


# -- the greedy trick finish of the served ``leaf_greedy_finish`` value leaf
# (`policy_value_search`) -----------------------------------------------------

#: the work counters one greedy finish accumulates (record keys readers consume)
GREEDY_STATS = ("tree_policy_rows", "tree_forced_plays", "tree_value_batches", "tree_reply_plays",
                "tree_reply_evaluations", "tree_reply_differs_heuristic",
                "tree_reply_differs_policy")


def greedy_stats() -> dict:
    return {key: 0 for key in GREEDY_STATS}


def trick_open(clone, target: int) -> bool:
    """True while ``clone``'s current trick is unresolved: the round is in play
    and its history is shorter than ``target`` (the root's history plus one)."""
    return clone.phase == "play" and len(clone.history) < target


def legal_replies(bot, clone, seat, cache):
    """``(actions, scoring matrix)`` of the seat to act.  A follower: the
    capped legal enumeration the admission scores (`enumerate_legal`'s
    listing, ``bot.cap``) and the card multiplicities (score = summed
    log-odds).  A leader: the single-component leads and their multiplicities
    divided by the action length (score = mean log-odds).
    The legal set is a function of the seat's hand and the trick's lead under
    one trump ordering, so within a decision it is computed once per distinct
    (hand, lead) -- contenders share worlds, hence most hands."""
    from .prior_rows import CARD_INDEX, N_CARDS
    plays = clone.trick.plays
    key = (tuple(sorted(clone.hands[seat])), tuple(plays[0].cards) if plays else None)
    hit = None if cache is None else cache.get(key)
    if hit is None:
        if plays:
            # `enumerate_legal`'s own follow listing (its first ``cap`` actions),
            # without its second pass that only counts them
            legal = [list(a) for a in islice(
                iter_follow_actions(list(clone.hands[seat]), plays[0].cards, clone.ordering),
                bot.cap)]
        else:
            # a continuation LEAD (``cont == "policy"``): one component only
            legal = single_component_leads(clone.hands[seat], clone.ordering)
        if not legal:
            raise PVSearchPolicyError("lookahead reached a seat with no legal action")
        multiplicity = None
        if len(legal) > 1:
            multiplicity = np.zeros((len(legal), N_CARDS), dtype=np.float64)
            np.add.at(multiplicity,
                      ([i for i, action in enumerate(legal) for _ in action],
                       [CARD_INDEX[card] for action in legal for card in action]), 1.0)
            if not plays:
                # leads differ in length: rank by the MEAN card log-odds
                multiplicity /= multiplicity.sum(axis=1, keepdims=True)
        hit = (legal, multiplicity)
        if cache is not None:
            cache[key] = hit
    return hit


def _card_names():
    from .prior_rows import CARD_INDEX
    names = [None] * len(CARD_INDEX)
    for card, index in CARD_INDEX.items():
        names[index] = card
    return names


class CompactReplies:
    """`legal_replies`' listing stored as int8 card indices in listing order:
    ``len`` and ``[i]`` (a fresh card list, equal to the listing's ``i``-th
    action) read as the listing does.  A capped follow listing holds up to
    ``cap`` actions; as lists plus a dense float64 scoring matrix that is
    about 2 MB per distinct (hand, lead), against a few tens of kB here."""

    __slots__ = ("cards", "offsets", "leads")
    _names = None

    def __init__(self, legal, leads: bool):
        from .prior_rows import CARD_INDEX
        self.cards = np.fromiter((CARD_INDEX[card] for action in legal for card in action),
                                 dtype=np.int8)
        self.offsets = np.zeros(len(legal) + 1, dtype=np.int32)
        np.cumsum([len(action) for action in legal], out=self.offsets[1:])
        self.leads = leads

    @classmethod
    def from_arrays(cls, cards, offsets, leads: bool):
        """The listing whose int8 ``cards`` and int32 ``offsets`` are given
        (`pv_native.follow_listing`'s output: the arrays ``__init__`` builds)."""
        replies = cls.__new__(cls)
        replies.cards, replies.offsets, replies.leads = cards, offsets, leads
        return replies

    def __len__(self):
        return len(self.offsets) - 1

    def __getitem__(self, i):
        names = CompactReplies._names
        if names is None:
            names = CompactReplies._names = _card_names()
        return [names[j] for j in self.cards[self.offsets[i]:self.offsets[i + 1]].tolist()]

    def multiplicity(self) -> np.ndarray:
        """The matrix `legal_replies` builds for this listing, by the same
        operations (integer counts accumulated into float64 zeros; leads
        divided by their row sums), so its products are the same floats."""
        from .prior_rows import N_CARDS
        n = len(self)
        multiplicity = np.zeros((n, N_CARDS), dtype=np.float64)
        rows = np.repeat(np.arange(n), np.diff(self.offsets))
        np.add.at(multiplicity, (rows, self.cards.astype(np.intp)), 1.0)
        if self.leads:
            multiplicity /= multiplicity.sum(axis=1, keepdims=True)
        return multiplicity


_LISTING_REFERENCES = pv_native.ReferenceSnapshot(legal_replies, CompactReplies.__init__,
                                                  CompactReplies.multiplicity)


class _DenseSlot:
    """The one materialized scoring matrix of a ply: clones of one world that
    share a (hand, lead) are consecutive, so they reuse it."""

    __slots__ = ("owner", "dense")

    def __init__(self):
        self.owner = self.dense = None


class LazyScoring:
    """``scoring @ row`` for a `CompactReplies`: the dense matrix is built at
    the product and kept only in the ply's single `_DenseSlot`."""

    __slots__ = ("replies", "slot", "native")

    def __init__(self, replies: CompactReplies, slot: _DenseSlot, native=False):
        self.replies, self.slot, self.native = replies, slot, native

    def __matmul__(self, row):
        slot = self.slot
        if slot.owner is not self:
            slot.owner, slot.dense = None, None
            if self.native and not self.replies.leads:
                slot.dense = pv_native.reply_multiplicity(self.replies.cards, self.replies.offsets)
            if slot.dense is None:
                slot.dense = self.replies.multiplicity()
            slot.owner = self
        return slot.dense @ row


def _top_replies(scoring, row, keep):
    if (type(scoring) is LazyScoring and scoring.native and not scoring.replies.leads
            and row.flags.c_contiguous and 1 <= keep <= 4):
        rank = getattr(pv_native._pv_fast, "top_short_follows", None)
        if rank is not None:
            replies = scoring.replies
            order = rank(replies.cards, replies.offsets, row, keep)
            if order is not None:
                return order
    return np.argsort(-(scoring @ row), kind="stable")[:keep]


def legal_replies_compact(bot, clone, seat, cache, slot, native=False):
    """`legal_replies` with the listing held as `CompactReplies` and the
    scoring as `LazyScoring`: the same actions in the same order, the same
    scores, without the per-key lists and dense matrix.  ``native`` builds a
    follow listing with `pv_native.follow_listing` (the same actions; the
    Python listing where the compiled module is absent)."""
    plays = clone.trick.plays
    key = (tuple(sorted(clone.hands[seat])), tuple(plays[0].cards) if plays else None)
    hit = cache.get(key)
    if hit is None:
        listing = None
        if native and plays:
            listing = pv_native.follow_listing(list(clone.hands[seat]), plays[0].cards, clone.ordering,
                                     bot.cap)
        if listing is not None:
            cards, offsets = listing
            if len(offsets) < 2:
                raise PVSearchPolicyError("lookahead reached a seat with no legal action")
            replies = CompactReplies.from_arrays(cards, offsets, leads=False)
            if len(replies) == 1:
                hit = ([replies[0]], None)
            else:
                hit = (replies, LazyScoring(replies, slot, native=True))
        else:
            legal, multiplicity = legal_replies(bot, clone, seat, None)
            if multiplicity is None:
                hit = (legal, None)
            else:
                replies = CompactReplies(legal, leads=not plays)
                hit = (replies, LazyScoring(replies, slot))
        cache[key] = hit
    return hit


_COPY_HOOKS = ("__copy__", "__reduce_ex__", "__reduce__", "__getstate__", "__setstate__",
               "__slots__", "__new__")


def _round_default_copy(rnd) -> bool:
    """True when ``copy.copy(rnd)`` is ``Round.__new__(Round)`` with ``rnd``'s
    ``__dict__``: an exact `Round` (whose only base is ``object``) with no
    copy hook on the class or the instance and no ``copyreg`` reducer.
    Checked on every call, against the objects themselves."""
    if type(rnd) is not Round or Round.__bases__ != (object,):
        return False
    names = Round.__dict__
    if any(hook in names for hook in _COPY_HOOKS):
        return False
    # copy.copy reads __reduce_ex__ / __reduce__ through the instance
    held = rnd.__dict__
    if "__reduce_ex__" in held or "__reduce__" in held:
        return False
    return Round not in _copyreg_module.dispatch_table \
        and Round not in getattr(_copy_module, "_copy_dispatch", {})


def shallow_round(rnd):
    """``copy.copy(rnd)``: under the default protocol (`_round_default_copy`)
    the same new object built without the reduce machinery, else
    ``copy.copy``."""
    if _round_default_copy(rnd):
        clone = object.__new__(Round)
        clone.__dict__.update(rnd.__dict__)
        return clone
    import copy
    return copy.copy(rnd)


def child_position_fast(clone, seat, cards):
    """`cwv_policy.child_position` with `shallow_round` for its ``copy.copy``:
    the same child, attribute for attribute."""
    child = shallow_round(clone)
    child.hands = [list(hand) for hand in clone.hands]
    child.buried = list(clone.buried)
    assert clone.trick is not None
    child.trick = Trick(
        leader=clone.trick.leader,
        plays=[TrickPlay(p.seat, list(p.cards)) for p in clone.trick.plays])
    child.trick.running_points = clone.trick.running_points
    child.trick.incumbent = clone.trick.incumbent
    child.history = list(clone.history)
    child.last_trick = clone.last_trick
    child.message = None
    child._trusted_rollout = True
    child._determinized_world = True
    child.play(seat, list(cards))
    return child


#: the attributes `child_position_fast` assigns on a child, in its order
_CHILD_ATTRIBUTES = ("hands", "buried", "trick", "history", "last_trick", "message",
                     "_trusted_rollout", "_determinized_world")
#: the references `reply_children_fast` stands for, frozen at import
_REPLY_REFERENCES = pv_native.ReferenceSnapshot(child_position_fast, shallow_round,
                                                finish_current_trick)


def _round_plain_attributes() -> bool:
    """True when assigning a child's attributes stores them in its
    ``__dict__``: `Round` keeps ``object``'s ``__setattr__`` and has no data
    descriptor under any name `child_position_fast` assigns."""
    if Round.__setattr__ is not object.__setattr__:
        return False
    names = Round.__dict__
    return not any(name in names and hasattr(type(names[name]), "__set__")
                   for name in _CHILD_ATTRIBUTES)


def reply_children_intact() -> bool:
    """True when `reply_children_fast` may take the compiled builder: the
    module is built, the references it stands for (`child_position_fast`,
    `shallow_round`, ``finish_current_trick``) are the captured objects, the
    finisher it asks is the one ``finish_current_trick`` asks, and `Round`'s
    attributes are plain."""
    return (_reply_fast is not None
            and _REPLY_REFERENCES.intact(child_position_fast, shallow_round, finish_current_trick)
            and finish_current_trick.__globals__.get("default_finisher") is default_finisher
            and _round_plain_attributes())


def reply_children_fast(clone, seat, candidates):
    """The children ``child_position_fast(clone, seat, c)`` of ``candidates``,
    in order, each finished by ``finish_current_trick``.  The compiled `_reply_fast.reply_children` builds
    them when the clone copies by the default protocol
    (`_round_default_copy`), holds an open trick and no instance ``play``;
    otherwise the reference runs.  Callers check `reply_children_intact`."""
    if (_reply_fast is None or not _round_default_copy(clone) or clone.trick is None
            or "play" in clone.__dict__):
        children = []
        for candidate in candidates:
            child = child_position_fast(clone, seat, candidate)
            finish_current_trick(child)
            children.append(child)
        return children
    return _reply_fast.reply_children(clone, seat, list(candidates), Round, Trick, TrickPlay,
                                      default_finisher().decide_play)


def afterstate_fast(rnd, seat, hands, buried, candidate):
    """`cwv_policy.afterstate` (no lead validation context, no finish) with
    `shallow_round` for its ``copy.copy``: the same clone, attribute for
    attribute."""
    clone = shallow_round(rnd)
    clone.hands = [list(hand) for hand in hands]
    clone.buried = list(buried)
    assert rnd.trick is not None
    clone.trick = Trick(
        leader=rnd.trick.leader,
        plays=[TrickPlay(p.seat, list(p.cards)) for p in rnd.trick.plays])
    clone.history = list(rnd.history)
    clone.last_trick = rnd.last_trick
    clone.message = None
    clone._trusted_rollout = True
    clone._determinized_world = True
    clone.play(seat, list(candidate))
    return clone


def seed_trick_caches(clone) -> None:
    """Give a trusted clone whose open trick carries no caches the incumbent
    and running points `Round.play` keeps inside the trusted rollout, as if
    every play of the trick had been made there: the lead's uniform suit and
    top level, folded over the later plays by ``beats`` exactly as
    `Round.play` and `Round._resolve_trick` fold them, and the trick's points.
    A trick whose lead has no uniform suit keeps no incumbent, as there.  The
    engine's functions are `engine.round`'s own (the compiled ones when
    ``SHENGJI_FAST`` routed them)."""
    trick = clone.trick
    if (getattr(clone, "_trusted_rollout", False) is not True or trick is None
            or not trick.plays or trick.incumbent is not None
            or trick.running_points is not None):
        return
    ordering = clone.ordering
    plays = trick.plays
    lead = plays[0].cards
    running = engine_round.total_points(lead)
    suit = engine_round.uniform_suit(lead, ordering)
    incumbent = None
    if suit is not None:
        incumbent = (plays[0].seat, suit, engine_round.decompose(lead, ordering).top_level())
    for play in plays[1:]:
        running += engine_round.total_points(play.cards)
        if incumbent is not None:
            won, top = engine_round.beats(play.cards, lead, incumbent[1], incumbent[2], ordering)
            if won:
                incumbent = (play.seat, ordering.eff_suit(play.cards[0]), top)
    trick.running_points = running
    trick.incumbent = incumbent


def team_values(bot, leaves, seat, gate=None, prefix=None):
    """Root-team (``seat``'s team) values of ``leaves``: ``(values, batches)``.
    With ``prefix`` (a `pv_encode_prefix.HistoryPrefix` of the decision root)
    each batch is encoded on it (`pv_encode_prefix.score_leaves`: the
    reference's tensors, rows, forward pass and counters)."""
    if prefix is None:
        score = bot.evaluator.score
    else:
        from .pv_encode_prefix import score_leaves

        def score(chunk, seat):
            return score_leaves(bot.evaluator, chunk, seat, prefix)
    return value_batches(leaves, seat, bot.batch_size, gate, score)


def value_batches(leaves, seat, batch_size, gate, score):
    """Score each search batch under its budget, requiring one finite value per input."""
    values = np.empty(len(leaves), dtype=np.float64)
    batches = 0
    for start in range(0, len(leaves), batch_size):
        if gate is not None:
            gate()
        chunk = leaves[start:start + batch_size]
        scores = score(chunk, seat)
        scores = np.asarray(scores, dtype=np.float64)
        if scores.shape != (len(chunk),) or not np.isfinite(scores).all():
            raise ValueError("value evaluator requires one finite root-team score per leaf")
        values[start:start + len(chunk)] = scores
        batches += 1
    return values, batches


_STANDARD_TEAM_VALUES = team_values
_STANDARD_REPLY_CHILDREN = reply_children_fast


def greedy_reply_ply(bot, active, gate, cache, stats, keep, version, legal_fn, values_fn,
                     rows_fn=None, guard=None, child_fn=child_position, children_fn=None):
    """One reply ply of the greedy finish: every clone in ``active`` has the
    SAME seat to act (turn order inside one trick is fixed); that seat plays
    its highest-valued candidate in each clone (module docstring: the policy's
    top-``keep`` follows plus the heuristic's, each heuristic-finished and
    valued from the replying seat's team, under ``gate``).  ``version`` is the
    policy rows' encoder version; ``legal_fn`` / ``values_fn`` are
    `legal_replies` / `team_values` or the caller's hooks.  ``rows_fn(clones,
    seat)``, when given, builds the policy rows of the non-forced clones in
    one call (`pv_encode_prefix.reply_rows`: the same rows).  ``guard``, when
    given, is called before every clone's listing and child expansion (the
    served finish's deadline; it raises to stop the ply).  ``child_fn`` builds
    each (clone, candidate) child (`child_position` or `child_position_fast`);
    ``children_fn(clone, seat, candidates)``, when given, builds and finishes
    all of one clone's children in one call (`reply_children_fast`: the same
    children) in its place."""
    from .prior_rows import N_CARDS, flat_input, root_tensors
    seat = active[0].turn
    if any(clone.turn != seat for clone in active):
        raise PVSearchPolicyError("greedy ply: the clones disagree on the seat to act")
    heuristic = default_finisher()
    plans = [None] * len(active)       # (candidates in policy order [+ heuristic], heuristic)
    rows, pending = [], []
    for index, clone in enumerate(active):
        if gate is not None and index and index % TREE_BUDGET_STRIDE == 0:
            gate()
        if guard is not None:
            guard()
        legal, scoring = legal_fn(clone, seat, cache)
        if len(legal) == 1:
            plans[index] = ([list(legal[0])], list(legal[0]))
            continue
        if rows_fn is None:
            rows.append(flat_input(root_tensors(clone, seat, version), version))
        pending.append((index, legal, scoring))
    if rows_fn is not None and pending:
        rows = rows_fn([active[index] for index, _, _ in pending], seat)
    for start in range(0, len(rows), bot.batch_size):
        if gate is not None:
            gate()
        chunk = np.stack(rows[start:start + bot.batch_size]).astype(np.float32)
        logits = np.asarray(bot.predict(chunk), dtype=np.float64)
        if logits.shape != (len(chunk), N_CARDS) or not np.isfinite(logits).all():
            raise ValueError("policy requires finite rows x 54 log-odds")
        for row, (index, legal, scoring) in zip(logits, pending[start:start + bot.batch_size]):
            # the policy's top-R follows; a stable sort keeps enumeration order on ties
            order = _top_replies(scoring, row, keep)
            candidates = [list(legal[int(i)]) for i in order]
            follow = sorted(heuristic.decide_play(active[index], seat))
            if follow not in candidates:
                candidates.append(follow)
            plans[index] = (candidates, follow)
    stats["tree_policy_rows"] += len(rows)
    stats["tree_forced_plays"] += len(active) - len(rows)
    # every (clone, candidate): apply it, let the heuristic finish the trick,
    # read the value head from the ACTING seat's team
    leaves, owners = [], []
    for index, (candidates, _follow) in enumerate(plans):
        if len(candidates) == 1:
            continue
        if gate is not None and index and index % TREE_BUDGET_STRIDE == 0:
            gate()
        if guard is not None:
            guard()
        if children_fn is not None:
            children = children_fn(active[index], seat, candidates)
            leaves.extend(children)
            owners.extend((index, k) for k in range(len(children)))
            continue
        for k, candidate in enumerate(candidates):
            child = child_fn(active[index], seat, candidate)
            finish_current_trick(child)
            leaves.append(child)
            owners.append((index, k))
    best = [0] * len(active)
    if leaves:
        values, batches = values_fn(leaves, seat, gate)
        stats["tree_value_batches"] += batches
        stats["tree_reply_evaluations"] += len(leaves)
        top = {}
        for (index, k), value in zip(owners, values):
            if index not in top or value > top[index]:     # first maximum: policy order
                top[index], best[index] = value, k
    for index, clone in enumerate(active):
        candidates, follow = plans[index]
        choice = candidates[best[index]]
        stats["tree_reply_plays"] += 1
        stats["tree_reply_differs_heuristic"] += choice != follow
        stats["tree_reply_differs_policy"] += choice != candidates[0]
        clone.play(seat, choice)


def greedy_finish_current_trick(bot, clones, target, gate, keep, version, stats=None,
                                compact=False, prefix=None, guard=None, native=False,
                                fast_clone=False) -> dict:
    """Finish the CURRENT trick of every clone in ``clones`` (all at the same
    ply) by greedy reply plies, never further; returns the `greedy_stats`
    (accumulated into ``stats`` when given).  ``bot`` supplies the policy
    (``predict``, rows encoded at ``version``), the value head (``evaluator``),
    ``batch_size`` and ``cap``; ``gate`` is the deadline callback (None:
    unbudgeted).

    ``compact`` holds the reply listings as `legal_replies_compact` does and
    keeps them for one ply only (a key is the acting seat's hand, so no later
    ply of the trick can hit it); the plies, their batches and every value are
    the same.  ``native`` (with ``compact``) builds the follow listings with
    `pv_native.follow_listing`: the same listings.  ``fast_clone`` builds the
    reply children with `child_position_fast`, each clone's in one compiled
    call where `reply_children_intact`: the same children.  ``prefix`` encodes the reply valuations (`team_values`) and the
    reply policy rows (`pv_encode_prefix.reply_rows`) on the decision root's
    history.  ``guard`` (the served finish's deadline) is called before each
    ply, each value batch and every clone of a ply; it raises to stop."""
    stats = greedy_stats() if stats is None else stats
    cache = {}
    rows_fn = None
    if prefix is not None:
        from .pv_encode_prefix import reply_rows

        def rows_fn(clones_, seat):
            return reply_rows(clones_, seat, version, prefix)
    # the native listing stands for this module's Python listing: decided
    # once per finish, from the references as they are now
    native = bool(native and compact and _LISTING_REFERENCES.intact(legal_replies)
                  and pv_native.listing_intact())
    if compact:
        def legal_fn(clone, seat, cache_):
            return legal_replies_compact(bot, clone, seat, cache_, slot, native)
    else:
        def legal_fn(clone, seat, cache_):
            return legal_replies(bot, clone, seat, cache_)
    ply_gate = gate
    if guard is not None:
        # the deadline is checked wherever the budget is, and before the budget
        def ply_gate():
            guard()
            if gate is not None:
                gate()
    child_fn = (child_position_fast if fast_clone and clone_references_intact(child_position)
                else child_position)
    # with the fast clones, each clone's children are built in one compiled call
    # while the references it stands for are intact
    children_fn = (reply_children_fast if child_fn is child_position_fast and reply_children_intact()
                   else None)
    active = [c for c in clones if trick_open(c, target)]
    while active:
        if ply_gate is not None:
            ply_gate()
        if compact:
            cache, slot = {}, _DenseSlot()
        greedy_reply_ply(bot, active, ply_gate, cache, stats, keep, version, legal_fn,
                         partial(team_values, bot, prefix=prefix),
                         rows_fn, guard, child_fn,
                         **({'children_fn': children_fn} if children_fn is not None else {}))
        active = [c for c in active if trick_open(c, target)]
    return stats
