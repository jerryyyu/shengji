from collections import Counter
from types import SimpleNamespace

import pytest

from dev.s176.degradation_census import capture_mirror, new_counts, observe_play_draws, summarize_mirrors
from dev.s176.test_legal_fallback import _bot, position
from shengji.ai import history_legality
from shengji.ai.belief_numpy import BeliefProposal
from shengji.ai.memory import Memory
from test_world_history_legal import MCBot, SEED, fixture, started


def test_both_arms_capture_sampled_and_valid_padded_ballots(position, monkeypatch):
    rnd, seat, _ = position
    sampler = _bot(position)
    sampler._make_belief_proposal = BeliefProposal
    worlds, _ = sampler._worlds(rnd, seat)
    hands, buried = worlds[0]

    class PartialProposal(BeliefProposal):
        def __call__(self, rnd, seat, mem):
            self.drawn += 1
            if self.drawn == 1:
                return {other: cards for other, cards in enumerate(hands) if other != seat}, buried
            return None

    monkeypatch.setattr(history_legality, "HISTORY_ATTEMPT_FACTOR", 1)

    def control_make(_):
        bot = _bot(position)
        bot.history_valid_fill = False
        bot._make_belief_proposal = BeliefProposal
        return bot

    def candidate_make(_):
        bot = _bot(position)
        bot._make_belief_proposal = PartialProposal
        return bot

    def play(seed, seed0, mirror, defender, candidate):
        control, _ = started(13)
        defender.make(seed)._worlds(control, control.turn)
        candidate.make(seed)._worlds(rnd, seat)
        return dict(mirror=mirror, ex_team=mirror, names={"def": defender.name, "ex": candidate.name})

    defender = SimpleNamespace(make=control_make, env={}, name="control")
    candidate = SimpleNamespace(make=candidate_make, env={}, name="candidate")
    mirror = capture_mirror(play, 23, 23, 0, defender, candidate)
    result = summarize_mirrors([mirror])
    assert result["def"]["counts"]["draws"] == 1
    assert result["def"]["zero_faults"] and result["def"]["below_ceiling"]
    counts = result["ex"]["counts"]
    assert (counts["draws"], counts["independent"], counts["padding"], counts["level2"]) == (1, 1, 3, 1)
    assert result["ex"]["zero_faults"] and not result["ex"]["below_ceiling"]
    assert result["def"]["fault_causes"] == result["ex"]["fault_causes"] == {}


def test_missing_or_unchecked_evidence_is_fault_below_degradation_ceiling():
    stats = dict(belief_fallback=0, history_unchecked_worlds=0)
    bot = SimpleNamespace(belief_worlds=True, world_history_legal=True, history_valid_fill=False,
                          worlds=4, _belief_worlds=lambda: ([None] * 4, 4, stats))
    counts = new_counts()
    observe_play_draws(bot, counts)
    bot._belief_worlds()
    control = dict(counts, delivered=4, faults=0, fault_worlds=0, independent=4)
    report = summarize_mirrors([dict(belief_draws={"def": control, "ex": dict(counts)})])
    assert report["ex"]["below_ceiling"] and not report["ex"]["zero_faults"]

    with pytest.raises(ValueError, match="reconcile"):
        summarize_mirrors([dict(belief_draws={"def": control,
                                             "ex": dict(counts, independent=4)})])


def test_exact_boundary_and_no_cross_arm_masking():
    counts = dict(new_counts(), draws=1000, delivered=4000, independent=4000)
    short = dict(counts, level2=1, degraded=1, padding=3, independent=3997)
    report = summarize_mirrors([dict(belief_draws={"def": counts, "ex": short})])
    assert report["def"]["below_ceiling"] and not report["ex"]["below_ceiling"]


@pytest.mark.parametrize("plain_fill,cause", [(False, "unchecked_history"), (True, "plain_history_fill")])
def test_legacy_history_sampler_reports_full_delivery_fault(monkeypatch, plain_fill, cause):
    _, rnd, seat = fixture()
    monkeypatch.setattr(history_legality, "HISTORY_ATTEMPT_FACTOR", 1)
    monkeypatch.setattr(history_legality, "first_violation", lambda *_: 0)
    n = 4
    bot = MCBot(seed=SEED)
    propose = (lambda *_: None) if plain_fill else None
    worlds, attempts, stats = history_legality.sample_worlds_history_legal(
        bot, rnd, seat, n, mem=Memory(rnd, seat, own_kitty=True), propose=propose,
    )
    draw = (worlds, attempts, dict(stats, belief_fallback=0))
    wrapped = SimpleNamespace(belief_worlds=True, world_history_legal=True, history_valid_fill=False,
                              worlds=n, _belief_worlds=lambda: draw)
    totals = new_counts()
    causes = Counter()
    observe_play_draws(wrapped, totals, causes)
    result = wrapped._belief_worlds()
    assert result[0] is worlds and result[2] is draw[2]
    assert totals["delivered"] == totals["fault_worlds"] == n
    assert totals["faults"] == 1
    assert causes == {cause: 1}
