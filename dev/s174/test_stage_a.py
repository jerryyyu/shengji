import pytest

from dev.s158b.synthetic_slots import clean_slot
from dev.s174 import stage_a
from shengji import releases


def slots():
    first = stage_a.FIRST_SEED
    result = {}
    for i in range(stage_a.DEALS):
        rec = clean_slot(i)
        rec.update(seed=first + i, schema=stage_a.SCHEMA, arm_name=releases.load(55)["bot_name"], fixture=False)
        rec["eligible"][0].update(hand_cards=9, prior_plays=3)
        result[first + i] = rec
    return result


def test_stage_a_pairs_both_sides_and_enforces_strict_improvement():
    records = slots()
    result = stage_a.analyze(records)
    assert result["verdict"] == "PASS"
    assert result["regret"]["served"]["upper95"] == -5
    for rec in records.values():
        rec["eligible"][0]["served"] = 1
    assert stage_a.analyze(records)["verdict"] == "FAIL"


@pytest.mark.parametrize("change", [
    {"hand_cards": 10}, {"prior_plays": 2}, {"full": None, "full_censored": True},
])
def test_reader_rejects_contaminated_or_unpriced_roots(change):
    records = slots()
    records[stage_a.FIRST_SEED]["eligible"][0].update(change)
    assert stage_a.analyze(records)["verdict"] == "INVALID"


def test_fixture_and_partial_run_cannot_pass():
    records = slots()
    one = records[stage_a.FIRST_SEED]
    one["fixture"] = True
    assert stage_a.analyze(records)["verdict"] == "INVALID"
    subset = {one["seed"]: one}
    assert stage_a.analyze(subset)["verdict"] == "INVALID"
    assert stage_a.analyze(subset, first_seed=one["seed"], deals=1, fixture=True)["verdict"] == "FIXTURE"


def test_full_reference_retains_abandons_without_promoting_the_arm():
    records = slots()
    for record in records.values():
        row, = record["eligible"]
        row.update(arm=row["served"], abandoned="soft_budget", completed_worlds=11)
    result = stage_a.analyze(records)
    assert result["verdict"] == "FAIL"
    assert result["abandoned"] == result["eligible"] == stage_a.DEALS
    assert result["regret"]["served"]["mean"] == 0
    assert result["regret"]["full_vs_served"] == dict(mean=-5, lower95=-5, upper95=-5)


def test_full_reference_interval_resamples_paired_deals_with_all_their_decisions():
    first = stage_a.FIRST_SEED
    records = slots()
    for i, record in enumerate(records.values()):
        row, = record["eligible"]
        if i == 0:
            record["eligible"].append(dict(row, play_index=1))
        elif i == 1:
            row["pi_attacker_points"].reverse()
        else:
            record["eligible"] = []
    result = stage_a.analyze(records)
    expected = stage_a.shared._interval({first: [-10, 2], first + 1: [5, 1]})
    assert result["eligible_deals"] == 2
    assert result["regret"]["full_vs_served"] == expected
    assert expected == dict(mean=-5/3, lower95=-5, upper95=5)
