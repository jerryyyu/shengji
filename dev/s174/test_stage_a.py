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
