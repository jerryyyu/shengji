import json

import numpy as np
import pytest

from dev.s177 import fallback_draw, fallback_protocol as protocol
from dev.s177.test_fallback_draw import fallback, room
from shengji.ai.heuristic import HeuristicBot
from shengji.train.data import deal_key


def _key(n):
    return f"deck:{n:064x}"


def _deal(n, deltas, plays=50):
    key = _key(n)
    return {
        "deal_key": key,
        "plays": plays,
        "post_policy_timeouts": [
            {"ply": ply, "seat": 0, "price": {
                "deal_key": key, "ply": ply, "seat": 0,
                "draw_seed": protocol.proposal_seed(key, ply, 0), "reason": "budget", "worlds": 64,
                "heuristic_value": 0.0, "policy_value": delta, "policy_minus_heuristic": delta,
            }}
            for ply, delta in enumerate(deltas)
        ],
    }


def test_seed_uses_big_endian_prefix_slashes_and_clears_high_bit():
    assert protocol.proposal_seed(_key(0), 9, 3) == 269735862404074083
    assert protocol.proposal_seed("deck:" + "a" * 64, 9, 3) == 1928432189379539975
    with pytest.raises(ValueError, match="lowercase deck key"):
        protocol.proposal_seed("deck:" + "A" * 64, 9, 3)
    with pytest.raises(ValueError, match="zero-based"):
        protocol.proposal_seed(_key(0), -1, 3)
    with pytest.raises(ValueError, match="zero-based"):
        protocol.proposal_seed(_key(0), 9, 4)


def test_deal_bootstrap_keeps_zero_deals_and_pools_decisions_not_deal_means():
    samples = [[], [0.25, 0], [0.625] * 5, [0.5], [0.75], [0.125, 0.25], [0.2, 0.3]]
    deals = [_deal(n, deltas, plays=50 + n) for n, deltas in enumerate(samples)]
    report = protocol.summarize(deals[::-1])
    counts = np.array([len(row) for row in samples])
    sums = np.array([sum(row) for row in samples])
    generator = np.random.Generator(np.random.PCG64(177))
    sample = generator.integers(len(deals), size=(10_000, len(deals)))
    expected = sums[sample].sum(1) / counts[sample].sum(1)
    assert report["verdict"] == "DEV_PASS"
    assert report["mean_delta"] == pytest.approx(sums.sum() / counts.sum())
    assert report["lower_bound"] == np.percentile(expected, 5, method="linear")
    assert report["contributing_deals"] == 6
    assert report["affected_play_fraction"] == counts.sum() / sum(row["plays"] for row in deals)
    tie = protocol.summarize([_deal(0, [0]), _deal(1, [0])])
    assert (tie["verdict"], tie["lower_bound"]) == ("DEV_FAIL", 0.0)


@pytest.mark.parametrize(("deltas", "reason"), [
    ([[], []], "zero_observed_denominator"),
    ([[0.5], []], "fewer_than_two_contributing_deals"),
    ([[0.5], [1.0], []], "zero_bootstrap_denominator"),
])
def test_bootstrap_withholds_for_unsupported_denominators(deltas, reason):
    report = protocol.summarize([_deal(n, row) for n, row in enumerate(deltas)])
    assert (report["verdict"], report["withheld_reason"], report["lower_bound"]) == (
        "WITHHELD", reason, None)


def test_refused_position_remains_in_the_affected_census_and_withholds_verdict():
    first, second = _deal(0, [0.5]), _deal(1, [1.0])
    notice = {"ply": 1, "seat": 2, "price": None, "refusal": "R55 draw was incomplete"}
    first["post_policy_timeouts"].append(notice)
    report = protocol.summarize([first, second])
    assert report["verdict"] == "WITHHELD"
    assert report["withheld_reason"] == "unpriced_timeout"
    assert report["post_policy_timeouts"] == 3
    assert report["affected_play_fraction"] == 0.03
    assert report["unpriced_timeouts"] == 1
    assert report["mean_delta"] is report["lower_bound"] is None
    assert first["post_policy_timeouts"][-1] is notice


@pytest.mark.parametrize(("field", "bad"), [("draw_seed", -1), ("reason", "search-error"), ("worlds", 63)])
def test_priced_position_requires_the_frozen_draw_and_timeout(field, bad):
    first, second = _deal(0, [0.5]), _deal(1, [1.0])
    second["post_policy_timeouts"][0]["price"][field] = bad
    with pytest.raises(ValueError, match="frozen draw"):
        protocol.summarize([first, second])


def test_duplicate_deal_cannot_add_an_independent_cluster():
    deal = _deal(0, [0.5])
    with pytest.raises(ValueError, match="distinct deal"):
        protocol.summarize([deal, deal])


def test_real_fallback_cli_default_seed_reaches_the_pooled_consumer(fallback, room, capsys):
    log, paths, capture_policy, position = fallback
    bot = HeuristicBot()
    rnd = room.round
    while rnd.phase == "play":
        room.commit(bot.decide_play(rnd, rnd.turn))
    room.write(log)
    plays = sum(event["e"] == "play" for event in room.events)

    argv = ["--log", str(log), "--round", "1", "--ply", "52", "--policy", capture_policy]
    for path in paths:
        argv.extend(["--inputs", path])
    assert fallback_draw.main(argv) == 0
    price = json.loads(capsys.readouterr().out)
    key, seat = deal_key(position.round.deck), position.round.turn
    assert price["deal_key"] == key and price["seat"] == seat
    assert price["draw_seed"] == protocol.proposal_seed(key, 52, seat)
    assert price["root_value_rows"] == 128
    row = {"deal_key": key, "plays": plays, "post_policy_timeouts": [
        {"ply": 52, "seat": seat, "price": price},
    ]}
    report = protocol.summarize([_deal(0, []), row])
    assert report["mean_delta"] == price["policy_minus_heuristic"]
    assert report["withheld_reason"] == "fewer_than_two_contributing_deals"
    assert report["post_policy_timeouts"] == 1 and report["plays"] == plays + 50

    assert fallback_draw.main(argv + ["--seed", "177"]) == 0
    explicit = json.loads(capsys.readouterr().out)
    assert explicit["draw_seed"] == 177 and explicit["deal_key"] == key
