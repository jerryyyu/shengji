from collections import Counter
from copy import deepcopy

import pytest

from dev.s176 import legal_fallback, reliability_census
from shengji.ai import history_legality
from shengji.ai.belief_numpy import BeliefProposal
from shengji.ai.memory import Memory
from shengji.ai.refusal import refusal_consistent
from shengji.harvest.legal import enumerate_legal
from shengji.train import pv_exact_follow
from shengji.train.pv_search_policy import OracleWorldsError, PVSearchBudgetExceeded
from shengji.train.search_screen import exact_follow_summary, trace_fields
from test_pv_belief_faithful import _single_refusal_position
from test_world_history_legal import served, started


class EmptyProposal(BeliefProposal):
    def __call__(self, rnd, seat, mem):
        self.drawn += 1
        return None


class FlatBelief:
    def marginals(self, inp):
        mask = inp["M"].astype(float)
        return mask / mask.sum(axis=1, keepdims=True).clip(min=1)


@pytest.fixture
def position():
    rnd, refusal = _single_refusal_position()
    return rnd, rnd.turn, [refusal]


def _bot(position, *, worlds=4, **search):
    rnd, _, refusals = position
    bot = served(worlds=worlds, belief_worlds=True, belief_sha256="a" * 64,
                 belief_faithful=True, history_valid_fill=True, refusal_constraints=True,
                 world_history_legal=True, world_history_draw=True, world_history_throws=True,
                 proposal_caps=True, **search)
    bot.belief_model = FlatBelief()
    bot._refusals.key = tuple(rnd.deck)
    bot._refusals.refusals = refusals
    bot._make_belief_proposal = EmptyProposal
    bot.policy_name = "fixture"
    return bot


def test_exhausted_learned_draw_reaches_policy_with_one_legal_witness(position, monkeypatch):
    rnd, seat, refusals = position
    bot = _bot(position)
    totals = Counter()
    reliability_census.observe_recovery(bot, totals)
    monkeypatch.setattr(history_legality, "HISTORY_ATTEMPT_FACTOR", 1)
    captured = []
    draw = bot._worlds

    def observed(*args, **kwargs):
        worlds, attempts = draw(*args, **kwargs)
        captured.extend(worlds)
        return worlds, attempts

    bot._worlds = observed
    cards = bot.decide_play(rnd, seat)
    assert cards in enumerate_legal(rnd, seat).actions
    record = bot.last_decision_record
    assert record["policy"] == "fixture-legal-world-fallback"
    assert record["history_solver_worlds"] == record["history_solver_worlds_all_draws"] == 1
    assert record["history_proposal_worlds"] == record["history_fill_worlds"] == 0
    assert record["belief_fallback"] == record["belief_fallback_any"] == 0
    assert record["history_resampled_worlds"] == record["worlds"] - 1 == 3
    assert record["belief_proposed"] == 4
    assert totals["draws"] == totals["solver_draws"] == totals["independent_worlds"] == 1
    assert totals["delivered_worlds"] == 4 and totals["repeated_worlds"] == 3
    assert totals["belief_faults"] == 0
    assert len(captured) == 4 and captured == [captured[0]] * 4
    for hands, buried in captured:
        assert hands[3].count("H8") == 1 and "H8" not in buried
        assert all(refusal_consistent(rnd, hands, refusal) for refusal in refusals)
        assert history_legality.first_violation(
            history_legality.follow_events(rnd, seat), hands, rnd.ordering) is None
        assert history_legality.first_throw_violation(
            history_legality.throw_events(rnd), hands, rnd.ordering) is None
    assert len({id(hands[3]) for hands, _ in captured}) == 4
    assert len({id(buried) for _, buried in captured}) == 4


@pytest.fixture
def eight_card_banker_follow():
    rnd, heuristic = started(0)
    while rnd.phase == "play":
        seat = rnd.turn
        if seat == rnd.banker and rnd.trick.plays and max(map(len, rnd.hands)) == 8:
            break
        rnd.play(seat, heuristic.decide_play(rnd, seat))
    else:
        pytest.fail("the fixture no longer reaches an eight-card banker follow")
    return rnd, seat, []


def _eight_card_bot(position):
    return _bot(position, worlds=64, exact_follow=True, exact_follow_max_cards=7,
                exact_follow_solver="compact-level", exact_follow_anytime_eight=True)


def test_eight_card_follow_abandons_with_one_recovered_witness(eight_card_banker_follow, monkeypatch):
    rnd, seat, _ = eight_card_banker_follow
    bot = _eight_card_bot(eight_card_banker_follow)
    legal_fallback.bind_legal_fallback(bot)

    def unexpected(*args):
        pytest.fail("the exact stage priced worlds below its evidence floor")

    monkeypatch.setattr(pv_exact_follow, "_world_scores", unexpected)
    cards = bot.decide_play(rnd, seat)
    record = bot.last_decision_record
    assert record["history_solver_worlds"] == 1
    assert record["worlds"] == 64 and record["history_resampled_worlds"] == 63
    assert record["exact_follow_attempted"]
    assert record["exact_follow_completed"] == ()
    assert record["exact_follow_completed_count"] == 0
    assert record["exact_follow_abandoned"] == "insufficient_evidence"
    assert record["exact_follow_error"] == "InsufficientIndependentWorlds"
    assert not record["exact_follow_applied"]
    assert "exact_follow_scores" not in record
    assert cards == record["admitted"][record["exact_follow_baseline_index"]]

    trace = trace_fields(record)
    traces = [{"decision_traces": [{"side": "arm", "decisions": [trace]}]}]
    summary = exact_follow_summary(traces)
    assert summary["valid"]
    counts = summary["sides"]["arm"]
    assert counts["insufficient_evidence"] == 1
    assert counts["complete"] == counts["soft_budget"] == counts["other_error"] == 0
    del trace["history_solver_worlds"]
    assert not exact_follow_summary(traces)["valid"]


@pytest.mark.parametrize("genuine,opt_in,priced", [(1, True, 0), (11, True, 0),
                                                   (12, True, 12), (1, False, 64)])
def test_eight_card_follow_prices_the_validated_prefix(
        eight_card_banker_follow, monkeypatch, genuine, opt_in, priced):
    rnd, seat, _ = eight_card_banker_follow
    bot = _eight_card_bot(eight_card_banker_follow)
    sampler = _eight_card_bot(eight_card_banker_follow)
    sampler._make_belief_proposal = BeliefProposal
    validated, _ = sampler._worlds(rnd, seat)

    def world_key(hands, buried):
        return tuple(tuple(sorted(hand)) for hand in hands), tuple(sorted(buried))

    distinct = list({world_key(hands, buried): (hands, buried) for hands, buried in validated}.values())
    assert len(distinct) >= genuine
    prefix = distinct[:genuine]

    class PartialProposal(BeliefProposal):
        def __call__(self, rnd, seat, mem):
            self.drawn += 1
            if self.drawn > genuine:
                return None
            hands, buried = prefix[self.drawn - 1]
            return {s: list(hands[s]) for s in range(4) if s != seat}, list(buried)

    bot._make_belief_proposal = PartialProposal
    if opt_in:
        legal_fallback.bind_legal_fallback(bot)

    scored = []

    def record_score(rnd, seat, actions, world, *args):
        scored.append(world_key(*world))
        return [0.0] * len(actions), 1

    monkeypatch.setattr(pv_exact_follow, "_world_scores", record_score)
    cards = bot.decide_play(rnd, seat)
    record = bot.last_decision_record
    assert record["belief_fallback"] == 0
    assert record["history_valid_worlds"] == genuine
    assert record["history_resampled_worlds"] == 64 - genuine
    assert record["exact_follow_completed_count"] == priced
    assert scored == [world_key(*prefix[i % genuine]) for i in range(priced)]
    assert cards == record["admitted"][record["exact_follow_baseline_index"]]
    trace = trace_fields(record)
    result = [{"decision_traces": [{"side": "arm", "decisions": [trace]}]}]
    counts = exact_follow_summary(result)
    assert counts["valid"]
    if priced:
        assert record["exact_follow_abandoned"] is None
        assert record["exact_follow_worlds"] == priced
        assert counts["sides"]["arm"]["complete"] == 1
        if opt_in:
            trace.update(exact_follow_worlds=64, exact_follow_completed_count=64)
            assert not exact_follow_summary(result)["valid"]
    else:
        assert record["history_proposal_worlds"] == genuine
        assert record["history_solver_worlds"] == 0
        assert record["exact_follow_abandoned"] == "insufficient_evidence"
        assert counts["sides"]["arm"]["insufficient_evidence"] == 1
        trace["exact_follow_abandoned"] = "soft_budget"
        assert not exact_follow_summary(result)["valid"]


def test_impossible_completed_assignment_is_refused_by_sampler(position):
    rnd, seat, refusals = position
    bot = _bot(position)
    hands = {other: list(hand) for other, hand in enumerate(rnd.hands) if other != seat}
    buried = list(rnd.buried)
    hands[3][hands[3].index("H8")], buried[0] = buried[0], "H8"
    completed = bot.sampler._complete_determinized_hands(rnd, seat, hands, buried=buried)
    assert not refusal_consistent(rnd, completed, refusals[0])
    with pytest.raises(history_legality.HistoryRecoveryUnavailable, match="invalid witness"):
        history_legality.sample_worlds_history_legal(
            bot.sampler, rnd, seat, 1, refusals, mem=Memory(rnd, seat),
            propose=lambda *_: None, valid_fill=True, throws=True,
            recover=lambda *_: (hands, buried))


def test_unsupported_recovery_propagates_without_plain_draw(position, monkeypatch):
    rnd, seat, _ = position
    bot = _bot(position)
    bot.serving_budget_seconds = 10
    legal_fallback.bind_legal_fallback(bot)
    monkeypatch.setattr(legal_fallback, "MAX_RESIDUAL_COPIES", 0)

    def unexpected(*args):
        pytest.fail("the unsupported solver fell through to plain sampling")

    monkeypatch.setattr(bot.sampler, "_sample_hands", unexpected)
    with pytest.raises(OracleWorldsError, match="too many residual copies") as exc:
        bot.decide_play(rnd, seat)
    assert exc.value.stage == "history_recovery"


def test_solver_respects_node_and_serving_deadlines(position):
    rnd, seat, refusals = position
    proposal = EmptyProposal(FlatBelief(), rnd, seat, refusals, seed=0, batch=4, faithful=True)
    with pytest.raises(history_legality.HistoryRecoveryUnavailable, match="node budget"):
        legal_fallback.solve_world(proposal, lambda *_: False, None, max_nodes=1)
    with pytest.raises(history_legality.HistoryRecoveryUnavailable, match="no legal assignment"):
        legal_fallback.solve_world(proposal, lambda *_: False, None)

    def expired():
        raise PVSearchBudgetExceeded("expired")

    with pytest.raises(PVSearchBudgetExceeded, match="expired"):
        legal_fallback.solve_world(proposal, lambda *_: False, expired)


def test_witness_ignores_private_opponent_and_kitty_contents(position):
    rnd, seat, _ = position
    bot = _bot(position)
    legal_fallback.bind_legal_fallback(bot)
    before, _ = bot._worlds(rnd, seat)
    fabricated = deepcopy(rnd)
    seats = [s for s in range(4) if s != seat]
    hidden = [card for other in seats for card in fabricated.hands[other]] + fabricated.buried
    hidden.reverse()
    for other in seats:
        size = len(fabricated.hands[other])
        fabricated.hands[other], hidden = hidden[:size], hidden[size:]
    fabricated.buried = hidden
    assert fabricated.hands != rnd.hands and fabricated.buried != rnd.buried
    after, _ = bot._worlds(fabricated, seat)
    assert before == after



def test_unrelated_model_failure_remains_a_belief_fault(position, monkeypatch):
    rnd, seat, _ = position
    bot = _bot(position)
    legal_fallback.bind_legal_fallback(bot)

    def model_error(*args, **kwargs):
        raise ValueError("broken model preparation")

    def public_world(rnd, seat, mem):
        return {s: list(rnd.hands[s]) for s in range(4) if s != seat}, list(rnd.buried)

    bot._make_belief_proposal = model_error
    monkeypatch.setattr(bot.sampler, "_sample_hands", public_world)
    worlds, _ = bot._worlds(rnd, seat)
    assert len(worlds) == bot.worlds
    assert bot._last_sampling["belief_fallback"] == 1
    assert bot._last_sampling["history_solver_worlds"] == 0
    assert bot._last_sampling["history_proposal_worlds"] == 0
