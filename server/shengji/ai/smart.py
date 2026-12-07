"""Memory-aware bot: HeuristicBot + card counting, boss detection, void
inference, and safer point feeding. Uses only public information (see
memory.py)."""

from __future__ import annotations

from collections import Counter

from ..engine.cards import TRUMP, points
from ..engine.combos import decompose
from ..engine.legal import suit_cards, uniform_suit
from ..engine.round import Round
from .heuristic import PLAIN_SUITS, HeuristicBot
from .memory import Memory


class SmartBot(HeuristicBot):
    CONTEST_PTS = 10        # trump-spend threshold when the win isn't guaranteed
    BANKER_KITTY = True     # count the banker's OWN buried cards as known
    #   (its own information). Off = the pre-2026-08-03 behaviour, where a
    #   banker that buried the other ace did not know its K was boss.
    BURY_VOID = True        # bury toward emptying 1-3 card suits (ruff setup)
    DECLARE_MIN = 8         # slightly more eager declarer than baseline (9)
    DECLARE_FINAL = 6

    # ------------------------------------------------------------------- bury
    def _bury_points_mult(self, trump_count: int, has_big_joker: bool) -> float:
        # bury points only when trump can defend the kitty
        if trump_count >= 11 and has_big_joker:
            return 1.5   # strong trump: loose points in the kitty are safe
        if trump_count < 9 or not has_big_joker:
            return 6.0   # can't defend the kitty: never bury points
        return 2.5

    def _bury_short_bonus(self, suit_len: int) -> float:
        if self.BURY_VOID and suit_len <= 3:
            return {1: 15.0, 2: 12.0, 3: 8.0}[suit_len]
        return super()._bury_short_bonus(suit_len)

    def near_boss_throws(self, rnd: Round, seat: int, mem: Memory) -> list[list[str]]:
        """Candidate throws whose pair components are boss OR near-boss
        (beatable only if one opponent holds BOTH copies of a higher rank)
        and whose singles are boss. Not provably safe — meant for MCBot's
        ballot, where sampled worlds price the risk (e.g. A+QQ: AA blocked
        by the held ace, KK possible but ~25-30% likely)."""
        o = rnd.ordering
        assert o is not None
        opps = [s for s in range(4) if s % 2 != seat % 2]
        out: list[list[str]] = []
        for s in PLAIN_SUITS:
            cards = suit_cards(rnd.hands[seat], s, o)
            if not cards or mem.ruff_risk(s, opps):
                continue
            comps = decompose(cards, o).components
            ok, has_near = [], False
            for comp in comps:
                top_code = max(comp.cards, key=o.level)
                if comp.pair_len:
                    if mem.pair_is_boss(top_code):
                        ok.append(comp)
                    else:
                        # near-boss: no single unseen rank above with 2 copies
                        # is required to be absent — allow exactly one such
                        # threat rank (the "KK over QQ" case)
                        lvl = o.level(top_code)
                        threats = sum(1 for c, n in mem.unseen.items()
                                      if o.eff_suit(c) == s and o.level(c) > lvl
                                      and n >= 2)
                        if threats == 1:
                            ok.append(comp)
                            has_near = True
                        else:
                            ok = []
                            break
                else:
                    if mem.is_boss(top_code):
                        ok.append(comp)
                    else:
                        ok = []
                        break
            if len(ok) >= 2 and has_near:
                out.append([c for comp in ok for c in comp.cards])
        return out

    # ---------------------------------------------------------------- helpers
    def _boss_components(self, rnd: Round, seat: int, mem: Memory) -> dict[str, list]:
        """Boss components per ruff-safe plain suit."""
        o = rnd.ordering
        assert o is not None
        opps = [s for s in range(4) if s % 2 != seat % 2]
        out: dict[str, list] = {}
        for s in PLAIN_SUITS:
            cards = suit_cards(rnd.hands[seat], s, o)
            if not cards or mem.ruff_risk(s, opps):
                continue
            comps = []
            for comp in decompose(cards, o).components:
                top_code = max(comp.cards, key=o.level)
                boss = (mem.pair_is_boss(top_code) if comp.pair_len
                        else mem.is_boss(top_code))
                if boss:
                    comps.append(comp)
            if comps:
                out[s] = comps
        return out

    # ------------------------------------------------------------------- lead
    def _lead(self, rnd: Round, seat: int) -> list[str]:
        o = rnd.ordering
        assert o is not None
        mem = Memory(rnd, seat, own_kitty=getattr(self, 'BANKER_KITTY', True))
        hand = rnd.hands[seat]
        opps = [s for s in range(4) if s % 2 != seat % 2]
        by_suit = {s: suit_cards(hand, s, o) for s in list(PLAIN_SUITS) + [TRUMP]}

        boss = self._boss_components(rnd, seat, mem)

        def entry(comp) -> tuple[tuple, list[str]]:
            pts = sum(points(c) for c in comp.cards)
            # list(): comp.cards aliases the decompose cache — never let it
            # escape as a play the caller might mutate (cache-poison class)
            return ((comp.pair_len, pts, comp.top), list(comp.cards))

        # 0) Safe throw: several boss components in one suit, led together.
        #    Every part is unbeatable in-suit, so the throw can never fail.
        best_throw: list[str] | None = None
        for comps in boss.values():
            if len(comps) >= 2:
                cards = [c for comp in comps for c in comp.cards]
                if best_throw is None or len(cards) > len(best_throw):
                    best_throw = cards
        if best_throw:
            return best_throw

        # 1) Longest tractor in a ruff-safe suit: only an equal-length higher
        #    tractor answers (rarest holding), and it sheds the most cards.
        #    Led right after boss pairs.
        best_tr: list[str] | None = None
        for s in PLAIN_SUITS:
            if mem.ruff_risk(s, opps):
                continue
            for comp in decompose(by_suit[s], o).components:
                if comp.pair_len >= 2 and (best_tr is None or comp.size > len(best_tr)):
                    best_tr = list(comp.cards)  # decouple from decompose cache

        # 2) Boss pairs: guaranteed winners that also dump cards.
        boss_paired = [entry(c) for comps in boss.values() for c in comps if c.pair_len]
        boss_single = [entry(c) for comps in boss.values() for c in comps
                       if not c.pair_len]
        if boss_paired:
            return max(boss_paired, key=lambda c: c[0])[1]
        if best_tr:
            return best_tr

        # 3) Boss singles.
        if boss_single:
            return max(boss_single, key=lambda c: c[0])[1]

        # 4) Low card from the longest plain suit no opponent has shown void in.
        safe = [(len(by_suit[s]), s) for s in PLAIN_SUITS
                if by_suit[s] and not any(s in mem.voids[op] for op in opps)]

        # User-specified leader hierarchy (54% of in-control bot leads
        # were weak junk): non-boss PAIRS first (only a rarer higher
        # pair or ruff answers), then forcing high non-point singles;
        # weak singles only when they FINISH a short suit.
        # Disagreement mining (2026-08-02, 884 human decisions): LATE
        # trump-pair leads were humans' strongest edge over the bot
        # (+7.3/decision, 8/8) — depleted opponents can't answer pairs.
        if len(hand) <= 12:
            tp = [(o.level(c), c) for c, k in
                  Counter(by_suit[TRUMP]).items() if k >= 2]
            if tp:
                _, c = max(tp)
                return [c, c]
        ruff_safe = [s for s in PLAIN_SUITS
                     if by_suit[s] and not mem.ruff_risk(s, opps)]
        pairs = []
        for s in ruff_safe:
            for c, k in Counter(by_suit[s]).items():
                if k >= 2:
                    pairs.append((o.level(c), c, s))
        if pairs:
            lv, c, _ = max(pairs)
            if lv >= len(o.plain_ranks) - 5:  # J-ish or better
                return [c, c]
        for s in ruff_safe:
            if len(by_suit[s]) <= 2:  # emptying a short suit is fine
                return [self._lowest(by_suit[s], o, avoid_points=True)]
        if safe:
            _, s2 = max(safe)
            nonpoint = [c for c in by_suit[s2] if points(c) == 0]
            if nonpoint:
                return [max(nonpoint, key=o.level)]
        if safe:
            _, s = max(safe)
            return [self._lowest(by_suit[s], o, avoid_points=True)]
        plain = [(len(by_suit[s]), s) for s in PLAIN_SUITS if by_suit[s]]
        if plain:
            _, s = max(plain)
            return [self._lowest(by_suit[s], o, avoid_points=True)]
        return [self._lowest(by_suit[TRUMP], o, avoid_points=True)]

    # ----------------------------------------------------------------- follow
    def _follow(self, rnd: Round, seat: int) -> list[str]:
        o = rnd.ordering
        assert o is not None and rnd.trick is not None
        mem = Memory(rnd, seat, own_kitty=getattr(self, 'BANKER_KITTY', True))
        hand = rnd.hands[seat]
        trick = rnd.trick
        lead = trick.plays[0].cards
        n_played = len(trick.plays)
        to_act = [(trick.leader + i) % 4 for i in range(n_played + 1, 4)]
        opp_to_act = [s for s in to_act if s % 2 != seat % 2]

        win_seat, inc_suit, inc_top = self._current_winner(rnd)
        partner_winning = win_seat % 2 == seat % 2
        trick_pts = sum(points(c) for tp in trick.plays for c in tp.cards)

        if partner_winning:
            # Feed points only when the partner's play can't be beaten by
            # anyone still to act; otherwise keep points home.
            secure = not mem.beat_risk(inc_suit, inc_top, opp_to_act)
            return self._forced_follow(hand, lead, o, prefer_points=secure)

        winning = self._cheapest_winning(hand, lead, inc_suit, inc_top, o)
        if winning is not None:
            w_suit = o.eff_suit(winning[0])
            uses_trump = w_suit == TRUMP and uniform_suit(lead, o) != TRUMP
            if not uses_trump:
                # in-suit wins are cheap tempo — contest, UNLESS the trick is
                # pointless and winning burns a premium trump (rank cards /
                # jokers): prod XCYB spent BJ on a 0-point trick this way.
                premium = (w_suit == TRUMP and
                           min(o.level(c) for c in winning) >= len(o.plain_ranks))
                if not (premium and trick_pts == 0):
                    return winning
            # Spending trump: memory decides whether it's worth it.
            w_top = decompose(winning, o).top_level()
            holds = not mem.beat_risk(w_suit, w_top, opp_to_act)
            contest_at = self.CONTEST_PTS
            if len(hand) <= 6:
                contest_at = 0  # endgame: every trick controls the finish
            if trick_pts >= contest_at or (holds and trick_pts > 0):
                return winning
        return self._forced_follow(hand, lead, o, prefer_points=False)
