import copy
import json
from pathlib import Path
import sys

import pytest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.with_name("s170"))]
import paired_probe as probe

SEED = 625091990


@pytest.fixture(scope="module")
def pair():
    vault = Path.home() / "model-vault"
    directories = [vault / d for d in ("prod-r52", "rt4-r55", "unified-winner")]
    try:
        side = probe.release_side(directories)
    except probe.OracleProbeError as exc:
        pytest.skip(str(exc))
    return json.loads(json.dumps(probe.play_pair(side, "kitty", SEED, SEED), allow_nan=False))


def test_real_fixed_seed_pair_passes_through_consumer_and_swaps_treatment(pair, monkeypatch):
    monkeypatch.setattr(probe, "ARM_DEALS", 1)
    result = probe.analyze({SEED: pair}, "kitty", SEED)
    assert result["verdict"] in ("PRIORITIZE", "PARK", "INCONCLUSIVE"), result
    assert result["levels_per_round"]["mean"] == sum(r["ex_levels"] for r in pair["mirrors"]) / 2
    assert result["draws"]["treated"] == result["draws"]["control"]
    expected = [
        {r["seat"] for r in m["draws_by_play"] if r["draws"]} for m in pair["mirrors"]
    ]
    assert expected == [{0, 2}, {1, 3}]
    assert all(m["names"]["ex"] == m["names"]["def"] for m in pair["mirrors"])
    assert result["draws"]["treated_with_pins"] > 0
    assert result["draws"]["treated_draws"] == result["draws"]["treated"]
    assert result["draws"]["control_draws"] == result["draws"]["control"]
    assert result["draws"]["treated_fill"] == 0
    for m in pair["mirrors"]:
        assert all(a["sampling"]["draws"] >= 1 for a in m["draws_by_play"][-4:])


@pytest.mark.parametrize("side", ["ex", "def"])
@pytest.mark.parametrize("fault", ["play_fallback", "belief_fallback", "short_worlds", "declare_abandon", "bury_fallback"])
def test_symmetric_guard_withholds_effect_on_either_side(pair, monkeypatch, side, fault):
    monkeypatch.setattr(probe, "ARM_DEALS", 1)
    deal = copy.deepcopy(pair)
    mirrors = deal["mirrors"]
    if fault == "bury_fallback":
        row = next(m["bury"] for m in mirrors if m["bury"]["side"] == side)
        row["fallback_reason"] = "budget"
    elif fault == "declare_abandon":
        row = next(d for m in mirrors for d in m["declares"] if d["side"] == side)
        row["evaluated"] = False
    else:
        row = next(p for m in mirrors for p in m["plays"] if p[0] == side)
        if fault == "play_fallback":
            row[1:4] = ["fallback", None, 0]
        elif fault == "belief_fallback":
            row[3] = 1
        else:
            row[2] -= 1
    result = probe.analyze({SEED: deal}, "kitty", SEED)
    assert result["verdict"] == "DEV_INVALID" and "levels_per_round" not in result


@pytest.mark.parametrize("fault", ["omitted", "opponent", "short_receipt", "wrong_holder"])
def test_drifted_treatment_receipts_fail_before_outcomes(pair, monkeypatch, fault):
    monkeypatch.setattr(probe, "ARM_DEALS", 1)
    deal = copy.deepcopy(pair)
    m = deal["mirrors"][0]
    row = next(r for r in m["draws_by_play"] if r["draws"] and r["seat"] != m["banker"])
    if fault == "omitted":
        row["draws"].clear()
    elif fault == "opponent":
        control = next(r for r in m["draws_by_play"] if not r["draws"])
        control["draws"] = row["draws"]
    elif fault == "short_receipt":
        row["draws"][0]["worlds"] -= 1
    else:
        row["draws"][0]["pins_by_receiver"] = [8, 0, 0, 0]
    result = probe.analyze({SEED: deal}, "kitty", SEED)
    assert result["verdict"] == "DEV_INVALID" and "levels_per_round" not in result


def test_one_pair_cannot_receive_a_full_probe_verdict(pair):
    result = probe.analyze({SEED: pair}, "kitty", SEED)
    assert result["verdict"] == "DEV_INVALID" and "levels_per_round" not in result


@pytest.mark.parametrize("side", ["ex", "def"])
def test_malformed_sampling_log_refuses_either_side(pair, monkeypatch, side):
    monkeypatch.setattr(probe, "ARM_DEALS", 1)
    deal = copy.deepcopy(pair)
    m = deal["mirrors"][0]
    row = next(a for p, a in zip(m["plays"], m["draws_by_play"], strict=True) if p[0] == side)
    row["sampling"]["unchecked"] = 65
    result = probe.analyze({SEED: deal}, "kitty", SEED)
    assert result["verdict"] == "DEV_INVALID" and "levels_per_round" not in result


def test_fill_and_unchecked_report_counts_and_treatment_integrity(pair, monkeypatch):
    monkeypatch.setattr(probe, "ARM_DEALS", 1)
    deal = copy.deepcopy(pair)
    m = deal["mirrors"][0]
    treated = next(r for r in m["draws_by_play"] if r["draws"] and r["draws"][0]["pins"])
    control = next(r for r in m["draws_by_play"] if not r["draws"])
    control["sampling"].update(fill=1, unchecked=2)
    result = probe.analyze({SEED: deal}, "kitty", SEED)
    assert result["draws"]["control_fill"] == 1
    assert result["draws"]["control_unchecked"] >= 2
    assert result["draws"]["treated_fill"] == 0
    assert result["fill_plays"]["control"]["filled"] == 1
    # Pure and compiled may play different trick widths in this fixed fixture.
    accepts_one_fill = result["fill_plays"]["control"]["plays"] >= 50
    assert ("levels_per_round" in result) == accepts_one_fill
    before = result["pins_per_treated_play"]
    treated["sampling"]["fill"] = 2
    result = probe.analyze({SEED: deal}, "kitty", SEED)
    assert result["verdict"] == "DEV_INVALID" and "conditional draws disagree" in result["reason"]

    treated["draws"][0]["fill_worlds"] = 2
    result = probe.analyze({SEED: deal}, "kitty", SEED)
    assert ("levels_per_round" in result) == accepts_one_fill
    assert result["draws"]["treated_fill"] == 2
    assert result["fill_plays"]["treated"]["filled"] == 1
    assert result["pins_per_treated_play"] < before


def test_missing_last_trick_on_both_play_logs_fails_before_scoring(pair, monkeypatch):
    monkeypatch.setattr(probe, "ARM_DEALS", 1)
    deal = copy.deepcopy(pair)
    mirror = deal["mirrors"][0]
    assert len(mirror["plays"]) == 4 * mirror["completed_tricks"]
    del mirror["plays"][-4:]
    del mirror["draws_by_play"][-4:]
    result = probe.analyze({SEED: deal}, "kitty", SEED)
    assert result["verdict"] == "DEV_INVALID" and "coverage" in result["reason"]
    assert "levels_per_round" not in result


def test_pair_failure_keeps_reservation_and_mirror(monkeypatch):
    side = type("Side", (), {"env": {}})()

    def fail(*args):
        raise probe.OracleProbeError("synthetic conditional draw failure")

    monkeypatch.setattr(probe.mirrored, "play_mirror", fail)
    with pytest.raises(probe.OracleProbeError) as error:
        probe.play_pair(side, "opponents", SEED, SEED)
    assert error.value.__notes__ == [f"S169 pair arm=opponents seed={SEED} mirror=0"]


@pytest.mark.parametrize("receipts,logged,fill", [(0, 1, 0), (1, 2, 0), (1, 1, 1), (2, 2, 0)])
def test_recorded_sampling_before_pair_completion(monkeypatch, receipts, logged, fill):
    from contextlib import contextmanager
    from types import SimpleNamespace

    @contextmanager
    def capture(bot, arm, draws):
        yield
        draws.extend({"unchecked_worlds": 0, "fill_worlds": 0} for _ in range(receipts))

    def make(seed):
        record = dict.fromkeys(probe.SAMPLING_FIELDS.values(), 0)
        record["world_draws_by_stage"] = {"root": 1, "extra": logged - 1}
        record[probe.SAMPLING_FIELDS["fill"]] = fill
        return SimpleNamespace(decide_play=lambda rnd, seat: [], last_decision_record=record)

    def mirror(seed, seed0, index, ordinary, treated):
        rnd = SimpleNamespace(history=[], trick=SimpleNamespace(plays=[]))
        treated.make(seed).decide_play(rnd, 1)
        ordinary.make(seed).decide_play(rnd, 2)
        return {}

    monkeypatch.setattr(probe, "oracle_play", capture)
    monkeypatch.setattr(probe.mirrored, "play_mirror", mirror)
    side = SimpleNamespace(make=make, name="stub", env={})
    if receipts == logged and not fill:
        result = probe.play_pair(side, "opponents", SEED, SEED)
        for row in result["mirrors"]:
            treated, ordinary = row["draws_by_play"]
            assert len(treated["draws"]) == logged
            assert ordinary["draws"] == []
        return
    with pytest.raises(probe.OracleProbeError, match="conditional draws disagree") as error:
        probe.play_pair(side, "opponents", SEED, SEED)
    assert f"seat=1 trick=0 position=0 logged={logged} receipts={receipts}" in str(error.value)
    assert error.value.__notes__ == [f"S169 pair arm=opponents seed={SEED} mirror=0"]
