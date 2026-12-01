from types import SimpleNamespace

import numpy as np
import pytest

from dev.s176.pair_witness import unique_pair_pin
from shengji.ai.refusal import Refusal
from shengji.engine.cards import Ordering
from shengji.rl.encode import CARD_INDEX


@pytest.fixture
def case():
    # Only the big joker can beat a little-joker pair.
    hands = [[], [], [], []]
    rnd = SimpleNamespace(ordering=Ordering("S", "2"), history=[], trick=None, hands=hands)
    refusal = Refusal(0, ("LJ", "LJ", "S3"), ("LJ", "LJ"), 0)
    row = CARD_INDEX["BJ"]
    inp = dict(n_c=np.zeros(54, dtype=int), sizes=[3, 3, 3, 2],
               K=np.zeros((54, 4), dtype=int))
    inp["K"][row, 1] = 1
    inp["n_c"][row] = 1
    mask = np.ones((54, 4), dtype=bool)
    return rnd, refusal, row, inp, mask


def test_prior_pin_requires_the_remaining_copy(case):
    rnd, refusal, row, inp, mask = case
    assert unique_pair_pin(rnd, 1, refusal, inp, mask) == (row, 1)


def test_two_possible_holders_do_not_pin_either(case):
    rnd, refusal, row, inp, mask = case
    inp["K"][row, 1] = 0
    inp["n_c"][row] = 2
    assert unique_pair_pin(rnd, 1, refusal, inp, mask) is None
    mask[row, 0] = False
    assert unique_pair_pin(rnd, 1, refusal, inp, mask) == (row, 1)


def test_public_pair_already_explains_refusal(case):
    rnd, refusal, row, inp, mask = case
    inp["K"][row, 1] = 0
    inp["n_c"][row] = 0
    rnd.hands[1] = ["BJ", "BJ"]
    assert unique_pair_pin(rnd, 1, refusal, inp, mask) is None


def test_later_play_and_hidden_twin_explain_throw_time_pair(case):
    rnd, refusal, row, inp, mask = case
    inp["K"][row, 1] = 0
    rnd.trick = SimpleNamespace(plays=[SimpleNamespace(seat=2, cards=["BJ"])])
    assert unique_pair_pin(rnd, 1, refusal, inp, mask) == (row, 0)


def test_production_pair_refusals_feed_exact_follow(monkeypatch):
    """Fixed production hand; the replay needs the local log and R55 assets."""
    from pathlib import Path

    from dev.s171 import census
    from server.scripts import belief_debug
    from shengji.ai.refusal import RefusalLedger
    from shengji.ai import history_legality
    from shengji.engine import fast
    from shengji.eval import served_config
    from dev.s176.pair_witness import PairWitnessProposal

    home = Path.home()
    log = home / "Projects/shengji/logs/9ZY7.jsonl"
    packages = [home / "model-vault" / name for name in ("prod-r52", "rt4-r55", "unified-winner")]
    if not fast.is_active() or not log.exists() or not all(p.is_dir() for p in packages):
        pytest.skip("requires compiled engine, production log and locally pinned R55 packages")
    rnd, seat, record = belief_debug.room_log_decision(log, 40, 61)
    env = census.served_env(packages)
    assert record["policy"] == env["SHENGJI_BOT"] and record["history_fill_worlds"] == 41
    bot = census.Side(env).make(0)
    ledger = RefusalLedger()
    ledger.key = tuple(rnd.deck)
    ledger.refusals = belief_debug.refusals_of(record)
    bot._refusals = ledger
    monkeypatch.setattr(bot, "_make_belief_proposal", PairWitnessProposal)
    getrandbits = bot.sampler.rng.getrandbits
    seeds = []

    def seeded(bits):
        if bits == 63 and not seeds:
            seeds.append(record["belief_seed"])
            return seeds[0]
        return getrandbits(bits)

    monkeypatch.setattr(bot.sampler.rng, "getrandbits", seeded)
    draw = bot._worlds

    captured = []

    def capture_worlds(*args, **kwargs):
        worlds, attempts = draw(*args, **kwargs)
        captured.extend(worlds)
        return worlds, attempts

    monkeypatch.setattr(bot, "_worlds", capture_worlds)
    with served_config.process_env(env):
        played = bot.decide_play(rnd, seat)
    follows = history_legality.follow_events(rnd, seat)
    throws = history_legality.throw_events(rnd)
    assert len(captured) == 64
    for hands, _ in captured:
        assert hands[2].count("LJ") == 1 and hands[3].count("BJ") == 2
        assert all(history_legality.refusal_consistent(rnd, hands, r) for r in ledger.refusals)
        assert history_legality.first_violation(follows, hands, rnd.ordering) is None
        assert history_legality.first_throw_violation(throws, hands, rnd.ordering) is None
    result = bot.last_decision_record
    assert seeds and result["work_complete"] and result["belief_fallback"] == 0
    assert result["belief_snapshot"] == record["belief_snapshot"]
    assert result["belief_proposed"] == 64 and result["history_fill_worlds"] == 0
    assert result["exact_follow_attempted"] and result["admitted"] == record["admitted"]
    chosen = result["admitted"].index(played)
    assert result["exact_follow_scores"][chosen] == max(result["exact_follow_scores"]) == -1.5
