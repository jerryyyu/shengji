"""History-legal world sampling: every earlier follow must be legal in the world.

A sampled world gives each hidden seat a hand NOW.  The seat's hand at any
earlier play of the round is that hand plus every card the seat has played
from that play on (cards leave a hand only by being played).  The world is
HISTORY-LEGAL when, for every earlier FOLLOW by a seat other than the acting
one, the engine's own `validate_follow` accepts the cards that seat played,
from the hand the world gives it at that moment, against the trick's lead.

The true deal passes by construction (the engine accepted every one of those
plays from the true hands), so rejecting a world that fails never discards the
truth.  The test is exactly as strong as the engine's follow rule and no
stronger: it restates nothing.

Why the sampler alone lets such worlds through: `Memory` turns a follow that
showed fewer pairs than were led into ``pair_cap = 0`` (and a short tractor
answer into ``run_cap``) on the seat's CURRENT hand.  The obligation applied to
the hand at the time of the follow, which also held every card the seat
played later.  A world that gives the seat one copy of a card whose twin the
seat played afterwards satisfies the cap today and still means the seat held
a pair it was obliged to play.  Follow-suit itself is already sound through
the public voids (a seat that showed out holds none of the suit now and,
truthfully, never plays it later), so in practice only the pair and tractor
obligations reject. The sampler omits singleton checks whose result is
fixed by public cards or an earlier void check for the same seat and suit.

Leads are not tested here: a lead is legal for any hand that holds its cards,
which every world does, and a refused throw is the refusal rule's subject
(`ai.refusal`).

ACCEPTED THROWS (``throws=True``, OFF BY DEFAULT).  A multi-component lead
that stood tells the table that no other hand at that moment could beat any of
its components in suit (the engine's `validate_lead`).  With ``throws=True``
the history test also asks, of every accepted throw on record, whether
`validate_lead` would have let it stand against the hands the world gives the
other seats at that moment (each hand now plus every card that seat played from
that trick on).  A world in which it would have been refused is rejected, under
the same attempt budget as the follow test.  The true deal passes by
construction, as for follows.  `Memory` encodes no part of this inference, so
without the option such worlds are kept.

`sample_worlds_history_legal` is production's draw (`cwv_policy.sample_worlds`
through ``bot._sample_hands`` and ``_complete_determinized_hands``) with this
test between the draw and the world, combined with the refusal test when the
round has refusals on record.  The history test runs for at most
``n * HISTORY_ATTEMPT_FACTOR`` attempts; after that the remaining worlds are
drawn exactly as today (refusal test only, then the plain fill), so the search
never stalls or runs short because of this rule, and the shortfall is
recorded.  The engine, `Memory` and the encoder closure are untouched.

THE DRAW-TIME FORM (``constrain=True``).  For the pair obligation the test has
a closed form.  Let seat ``t`` follow a lead carrying ``n`` pairs in effective
suit ``S`` and show ``shown < n`` pairs in ``S`` (exactly `Memory`'s
``pair_cap = 0`` condition).  The rule then says ``t`` held no more than
``shown`` pairs in ``S`` at that moment, and the ``shown`` pairs are among the
cards it played from then on, so its hand now may add NO pair in ``S`` to
those cards.  The current hand alone holding a pair is `Memory`'s cap; the
remaining way is a card whose single twin ``t`` played at or after the
earliest such follow.  `draw_constraints` lists those twins per ``(t, S)``,
and the constrained draw seeds them into the sampler's own per-seat pair
count (``MCBot._deal_suit``'s ``already``), so the existing ``pair_cap = 0``
check never deals the second copy.  The constraint is exact for the pair
obligation, so no rejection is needed for it; the tractor obligation (no
``k``-run held then) has no such closed form and stays with the oracle, which
still tests every drawn world.  The constrained draw is a different proposal
from rejection: the sampler chooses suit counts without seeing the twins, so
its distribution differs from the rejection-accepted set in how counts are
weighted (measured, not assumed equal).
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass

from ..engine import combos as _combos
from ..engine import legal as _legal
from ..engine.legal import IllegalPlay
from .memory import iter_known
from .refusal import pin_unplayed_attempt, refusal_consistent

#: attempts per requested world during which the history test applies; the
#: remaining attempts (up to the sampler's own ``SAMPLE_ATTEMPT_FACTOR``) draw
#: without it, so a state the sampler can rarely satisfy costs a bounded amount
HISTORY_ATTEMPT_FACTOR = 8


class HistoryRecoveryUnavailable(ValueError):
    """The research recovery hook cannot certify a legal world."""


@dataclass(frozen=True)
class FollowEvent:
    """One earlier follow by another seat, with what it needs for the test."""
    seat: int
    cards: tuple[str, ...]
    lead: tuple[str, ...]
    #: every card this seat played from this play on, this play included
    later: tuple[str, ...]
    #: index of the trick (``len(rnd.history)`` for the current one)
    trick: int


def follow_events(rnd, seat: int) -> list[FollowEvent]:
    """Every follow of this round by a seat other than ``seat``, in table order."""
    tricks = list(rnd.history)
    if rnd.trick is not None and rnd.trick.plays:
        tricks.append(rnd.trick)
    flat = [(index, position, play) for index, trick in enumerate(tricks)
            for position, play in enumerate(trick.plays)]
    later: dict[int, tuple[str, ...]] = {s: () for s in range(4)}
    events: list[FollowEvent] = []
    for index, position, play in reversed(flat):
        later[play.seat] = tuple(play.cards) + later[play.seat]
        if position > 0 and play.seat != seat:
            events.append(FollowEvent(play.seat, tuple(play.cards),
                                      tuple(tricks[index].plays[0].cards),
                                      later[play.seat], index))
    events.reverse()
    return events


@dataclass(frozen=True)
class ThrowEvent:
    """One accepted multi-component lead of this round."""
    seat: int
    cards: tuple[str, ...]
    #: per seat, every card it played from this trick on (this trick included)
    later: tuple[tuple[str, ...], ...]
    #: index of the trick (``len(rnd.history)`` for the current one)
    trick: int


def throw_events(rnd) -> list[ThrowEvent]:
    """Every lead of this round that is a throw the engine let stand: a lead
    of more than one component (a refused throw is recorded as its forced
    component, a single one, so it never appears here)."""
    tricks = list(rnd.history)
    if rnd.trick is not None and rnd.trick.plays:
        tricks.append(rnd.trick)
    ordering = rnd.ordering
    later: list[tuple[str, ...]] = [() for _ in range(4)]
    events: list[ThrowEvent] = []
    for index in range(len(tricks) - 1, -1, -1):
        for play in reversed(tricks[index].plays):
            later[play.seat] = tuple(play.cards) + later[play.seat]
        lead = tricks[index].plays[0]
        if len(lead.cards) > 1 and len(_combos.decompose(list(lead.cards), ordering).components) > 1:
            events.append(ThrowEvent(lead.seat, tuple(lead.cards), tuple(later), index))
    events.reverse()
    return events


def accepted_throw_forbidden(rnd, seat: int, codes: Collection[str]) -> dict[int, set[str]]:
    """Cards excluded from an opponent's current hand by accepted throws.

    A higher single beats a singleton component. For a pair component, a
    higher card played once at or after the throw excludes its remaining twin
    from that same hand in a two-deck game. The same twin cannot complete
    a beating tractor with pairs the seat subsequently played. Hidden
    combinations involving more than one unknown card still need replay.
    """
    ordering = rnd.ordering
    forbidden = {other: set() for other in range(4) if other != seat}
    for event in throw_events(rnd):
        components = _combos.decompose(list(event.cards), ordering).components
        single_floor = min((c.top for c in components if c.pair_len == 0), default=None)
        pair_floor = min((c.top for c in components if c.pair_len == 1), default=None)
        tractors = [c for c in components if c.pair_len > 1]
        suit = ordering.eff_suit(event.cards[0])
        higher_singles = {code for code in codes if single_floor is not None
                          and ordering.eff_suit(code) == suit and ordering.level(code) > single_floor}
        for other, excluded in forbidden.items():
            if other == event.seat:
                continue
            excluded.update(higher_singles)
            if pair_floor is None and not tractors:
                continue
            public = [code for code in event.later[other] if ordering.eff_suit(code) == suit]
            played = Counter(public)
            known_pairs = sum(count // 2 for count in played.values())
            possible_tractors = [c for c in tractors if c.pair_len <= known_pairs + 1]
            for code, count in played.items():
                if count != 1:
                    continue
                if pair_floor is not None and ordering.level(code) > pair_floor:
                    excluded.add(code)
                    continue
                for comp in possible_tractors:
                    runs = _combos.find_tractor_runs(public + [code], ordering, comp.pair_len)
                    if any(ordering.level(run[-1]) > comp.top for run in runs):
                        excluded.add(code)
                        break
    return forbidden


def first_throw_violation(throws, hands, ordering) -> int | None:
    """The index into ``throws`` of the first accepted throw the world's hands
    would have refused, else None.  ``hands`` are the world's four current hands."""
    for i, ev in enumerate(throws):
        then = [list(hands[s]) + list(ev.later[s]) for s in range(4)]
        try:
            actual, message = _legal.validate_lead(
                list(ev.cards), then[ev.seat], [then[s] for s in range(4) if s != ev.seat],
                ordering)
        except IllegalPlay:
            return i
        if message is not None or sorted(actual) != sorted(ev.cards):
            return i
    return None


def _world_dependent_follows(events, ordering):
    """Keep committed follows that can be the first violation in a sampled world."""
    checks = []
    voids = set()
    for event in events:
        if len(event.lead) == len(event.cards) == 1:
            suit = ordering.eff_suit(event.lead[0])
            # The committed card is in the reconstructed hand in every world.
            if ordering.eff_suit(event.cards[0]) == suit:
                continue
            # If this seat could show out earlier, its later hand (a subset)
            # is also void. If it couldn't, the earlier check fails first.
            key = (event.seat, suit)
            if key in voids:
                continue
            voids.add(key)
        checks.append(event)
    return checks


def first_violation(events, hands, ordering) -> int | None:
    """The index into ``events`` of the first follow the world's hands make
    illegal, else None.  ``hands`` are the world's four current hands."""
    for i, ev in enumerate(events):
        held = list(hands[ev.seat])
        held.extend(ev.later)
        try:
            _legal.validate_follow(list(ev.cards), held, list(ev.lead), ordering)
        except IllegalPlay:
            return i
    return None


def history_legal(rnd, seat: int, hands) -> bool:
    """Is every earlier follow by another seat legal in this world?"""
    return first_violation(follow_events(rnd, seat), hands, rnd.ordering) is None


def draw_constraints(rnd, seat: int, events=None) -> dict[tuple[int, str], Counter]:
    """``{(other seat, effective suit): Counter of codes}``: the cards whose
    single twin that seat played at or after its earliest follow that showed
    fewer pairs than were led in that suit (the draw-time form above).  Codes
    the seat played twice are absent (both copies are seen)."""
    if events is None:
        events = follow_events(rnd, seat)
    ordering = rnd.ordering
    out: dict[tuple[int, str], Counter] = {}
    for ev in events:
        if len(ev.lead) < 2:
            continue
        led = _legal.pair_count(list(ev.lead))
        if not led:
            continue
        suit = ordering.eff_suit(ev.lead[0])
        key = (ev.seat, suit)
        if key in out:
            continue
        shown = _legal.pair_count([c for c in ev.cards if ordering.eff_suit(c) == suit])
        if shown >= led:
            continue
        later = Counter(c for c in ev.later if ordering.eff_suit(c) == suit)
        out[key] = Counter({c: 1 for c, k in later.items() if k == 1})
    return {k: v for k, v in out.items() if v}


def constrained_draw(bot, constraints):
    """``propose(rnd, seat, mem)``: ``bot._sample_hands`` with each
    constrained seat's twins counted as already held in that suit, so its
    ``pair_cap = 0`` check never deals the second copy.  The bot's own rng and
    counters are used; the override lives only for the duration of one draw."""
    base = type(bot)._deal_suit

    def deal_suit(remaining, n, r, suit, mem, already=None):
        extra = constraints.get((r, suit)) if isinstance(r, int) else None
        if extra:
            if mem.max_pairs(r, suit) != 0:
                raise AssertionError(f"draw constraint on seat {r} suit {suit} without pair_cap 0")
            already = Counter(already or ()) + extra
        return base(bot, remaining, n, r, suit, mem, already)

    def propose(rnd, seat, mem):
        if not constraints:
            return bot._sample_hands(rnd, seat, mem)
        bot._deal_suit = deal_suit
        try:
            return bot._sample_hands(rnd, seat, mem)
        finally:
            del bot._deal_suit
    return propose


def _current_caps_hold(world, seat, mem, ordering):
    """Belief proposals must retain current-hand caps after full history checks stop."""
    for other, hand in enumerate(world):
        if other == seat:
            continue
        suits = {}
        for card in hand:
            suits.setdefault(ordering.eff_suit(card), []).append(card)
        for suit, cards in suits.items():
            pairs = mem.max_pairs(other, suit)
            if pairs is not None and sum(n // 2 for n in Counter(cards).values()) > pairs:
                return False
            run = mem.max_run(other, suit)
            if run is not None and _combos.decompose(cards, ordering).max_pair_run() > run:
                return False
    return True


def sample_worlds_history_legal(bot, rnd, seat: int, n: int, refusals=(), *, mem,
                                check_budget=None, propose=None, constrain=False,
                                complete=None, throws=False, proposal_caps=False,
                                valid_fill=False, recover=None):
    """``n`` worlds by production's draw, each history-legal while the history
    test's attempt budget lasts and consistent with every refusal in
    ``refusals`` (`ai.refusal`, the same test and pinning as
    `refusal.sample_worlds_refusal_aware`).

    Returns ``(worlds, attempts, stats)``.  ``stats`` carries the record
    fields: the follow events tested, the history rejections (also by how many
    tricks back the first violated follow lies), the worlds accepted after the
    history budget ran out (``history_fallback_worlds``: drawn as today) and,
    with refusals, the refusal rule's own fields.  ``history_fallback_worlds``
    sums two kinds: ``history_unchecked_worlds``, drawn by ``draw`` (a belief
    proposal when one is passed) and kept without full history validation once
    its budget is spent. With ``proposal_caps`` on, these proposals still obey
    current-hand pair/run caps.
    ``history_fill_worlds``, the shortfall after the attempt cap
    filled by plain `cwv_policy.sample_worlds` (never a proposal).

    ``propose(rnd, seat, mem) -> (hands, buried) | None`` replaces
    ``bot._sample_hands`` as the source of drawn hands (a belief proposal plugs
    in here; served play passes None).  Its hands go through the same
    completion, refusal test and history test; the plain fill after the
    attempt cap stays production's draw.

    ``constrain=True`` (and no ``propose``) draws through `constrained_draw`
    with `draw_constraints`; the history test still runs on every world.  A
    proposal passed as ``propose`` is responsible for its own constraints
    (`draw_constraints` is the list to honour).

    ``complete``, when given, stands for ``bot._complete_determinized_hands``
    (`train.pv_native.world_completion`: the same hands and refusals).

    ``valid_fill=True`` keeps the attempt bounds but fills any shortfall by
    cycling over copied, validated worlds. Without a recovery hook, zero
    accepted worlds raise ValueError. Repeated worlds are counted separately
    from validated worlds. Off preserves the original draw stream.

    ``recover(propose, accepts, check_budget)`` is an optional source of one
    witness after zero validated worlds. It returns sampled hands and burial
    in the same format as a proposal. The witness must pass completion and
    the history checks before it can be copied. A successful witness adds
    ``history_solver_worlds=1``. ``history_proposal_worlds`` counts accepted
    proposal worlds only, and padding still counts as resampling.

    ``throws=True`` also rejects a world in which an accepted throw on record
    would have been refused (module docstring), under the same attempt budget;
    ``stats`` then gains ``history_throw_events`` and
    ``history_throw_rejections``.  Off, nothing about the draw or its record
    changes."""
    from .cwv_policy import sample_worlds
    if recover is not None and not valid_fill:
        raise ValueError("world recovery requires history-valid fill")
    events = follow_events(rnd, seat)
    checks = _world_dependent_follows(events, rnd.ordering)
    thrown = throw_events(rnd) if throws else []
    ordering = rnd.ordering
    current = len(rnd.history)
    pinned = sum(pin_unplayed_attempt(mem, rnd, r, seat) for r in refusals)
    worlds = []
    attempts = 0
    refusal_rejected = 0
    rejected = 0
    throw_rejected = 0
    unchecked = 0
    cap_rejected = 0
    by_age: Counter[int] = Counter()
    constraints = draw_constraints(rnd, seat, events) if constrain and propose is None else {}
    if propose is not None:
        draw = propose
    elif constraints:
        draw = constrained_draw(bot, constraints)
    else:
        draw = bot._sample_hands
    cap = n * bot.SAMPLE_ATTEMPT_FACTOR
    history_cap = n * HISTORY_ATTEMPT_FACTOR if events or thrown else 0
    # In the opt-in repair mode, stop at the history-check budget.  Continuing
    # would admit unchecked worlds once that budget is exhausted.
    attempt_cap = min(cap, history_cap) if valid_fill and (events or thrown) else cap
    while len(worlds) < n and attempts < attempt_cap:
        if check_budget is not None:
            check_budget()
        attempts += 1
        sampled = draw(rnd, seat, mem)
        if sampled is None:
            continue
        hands, buried = sampled
        world = (bot._complete_determinized_hands if complete is None else complete)(
            rnd, seat, hands, buried=buried)
        if refusals and not all(refusal_consistent(rnd, world, r) for r in refusals):
            refusal_rejected += 1
            continue
        if attempts <= history_cap:
            bad = first_violation(checks, world, ordering)
            if bad is not None:
                rejected += 1
                by_age[current - checks[bad].trick] += 1
                continue
            if thrown and first_throw_violation(thrown, world, ordering) is not None:
                throw_rejected += 1
                continue
        elif events or thrown:
            if valid_fill:
                break
            if proposal_caps and propose is not None and not _current_caps_hold(world, seat, mem, ordering):
                cap_rejected += 1
                continue
            unchecked += 1
        if valid_fill and proposal_caps and propose is not None and not _current_caps_hold(
                world, seat, mem, ordering):
            cap_rejected += 1
            continue
        worlds.append((world, sorted(buried)))
    fill = 0
    resampled = 0
    solved = 0
    if len(worlds) < n and valid_fill:
        if not worlds:
            if recover is None:
                raise ValueError("history-valid fill has no validated worlds")

            known_kitty = sorted(rnd.buried) if mem.own_kitty_known else None
            known_pins = tuple(iter_known(mem))
            finish = bot._complete_determinized_hands if complete is None else complete

            def accepted(hands, buried):
                if check_budget is not None:
                    check_budget()
                candidate = finish(rnd, seat, hands, buried=buried)
                if (known_kitty is not None and sorted(buried) != known_kitty
                        or any(candidate[holder].count(code) < count
                               for code, (holder, count) in known_pins)
                        or not _current_caps_hold(candidate, seat, mem, ordering)
                        or first_violation(events, candidate, ordering) is not None
                        or first_throw_violation(thrown, candidate, ordering) is not None
                        or not all(refusal_consistent(rnd, candidate, r) for r in refusals)):
                    return None
                return candidate

            hands, buried = recover(propose, lambda h, b: accepted(h, b) is not None, check_budget)
            world = accepted(hands, buried)
            if world is None:
                raise HistoryRecoveryUnavailable("world recovery returned an invalid witness")
            worlds.append((world, sorted(buried)))
            solved = 1
        # Reuse only worlds that passed every enabled validator. Copy each
        # hand and kitty so consumers cannot mutate another returned world.
        validated = list(worlds)
        while len(worlds) < n:
            if check_budget is not None:
                check_budget()
            world, buried = validated[resampled % len(validated)]
            worlds.append(([list(hand) for hand in world], list(buried)))
            resampled += 1
    elif len(worlds) < n:
        extra, more = sample_worlds(bot, rnd, seat, n - len(worlds), mem=mem,
                                    check_budget=check_budget)
        attempts += more
        fill = len(extra)
        worlds.extend(extra)
    elif check_budget is not None:
        check_budget()
    stats = {"history_follow_events": len(events), "history_rejections": rejected,
             "history_fallback_worlds": unchecked + fill,
             "history_unchecked_worlds": unchecked, "history_fill_worlds": fill,
             "history_rejections_by_age": {str(k): v for k, v in sorted(by_age.items())}}
    if proposal_caps:
        stats["history_cap_rejected"] = cap_rejected
    if throws:
        stats.update(history_throw_events=len(thrown), history_throw_rejections=throw_rejected)
    if constrain:
        stats["history_draw_constraints"] = len(constraints)
        stats["history_draw_forbidden"] = sum(sum(c.values()) for c in constraints.values())
    if refusals:
        stats.update(refusal_observations=len(refusals), refusal_rejections=refusal_rejected,
                     refusal_fallback_worlds=fill, refusal_pinned_codes=pinned)
    if valid_fill:
        stats["history_resampled_worlds"] = resampled
        stats["history_valid_worlds"] = len(worlds) - resampled
        if recover is not None:
            stats["history_solver_worlds"] = solved
            stats["history_proposal_worlds"] = (
                len(worlds) - resampled - solved if propose is not None else 0)
    return worlds, attempts, stats
