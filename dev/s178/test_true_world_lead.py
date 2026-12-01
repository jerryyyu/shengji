import json

import pytest

from dev.s178 import lead_anchor, true_world_lead as probe
from dev.s178.test_reply_inventory import _r55_package_paths
from shengji.ai.refusal import RefusalLedger


@pytest.fixture
def baseline():
    listed = (("BJ",), ("HK",), ("H10",), ("H10", "HK"))
    ballot = (listed[1], listed[0], listed[2])
    exact = dict(legal=4, picked=["HK"], served=-1.5, best_admitted=0.5,
                 best_legal=0.5, best_actions=[["BJ"]], best_admitted_actions=[["BJ"]])
    return exact, listed, ballot, ("HK",)


def test_exact_optimum_can_pass_played_without_reaching_the_top(baseline):
    exact, listed, ballot, played = baseline
    optima = probe._exact_optima(exact, listed, ballot, played)
    assert optima == {("BJ",)}
    before = probe._ranking(ballot, [-0.875, -1.076, -0.894], optima, played)
    after = probe._ranking(ballot, [-0.353, -0.343, -0.294], optima, played)
    assert before == dict(top_actions=[("HK",)], best_exact_optimum_rank=3,
                          best_exact_optimum_minus_played=pytest.approx(-0.201))
    assert after == dict(top_actions=[("H10",)], best_exact_optimum_rank=2,
                         best_exact_optimum_minus_played=pytest.approx(0.010))
    tied = probe._ranking(ballot, [0.0, 0.1, 0.1], optima, played)
    assert tied["top_actions"] == [("BJ",), ("H10",)]
    assert tied["best_exact_optimum_rank"] == 1


@pytest.mark.parametrize(("field", "value"), [
    ("picked", ["H10"]),
    ("legal", 3),
    ("served", float("nan")),
    ("best_admitted", -0.5),
    ("best_actions", [["BJ"], ["D2"]]),
    ("best_admitted_actions", [["H10"]]),
])
def test_exact_baseline_refuses_drift(baseline, field, value):
    exact, listed, ballot, played = baseline
    exact[field] = value
    with pytest.raises(ValueError, match="exact baseline does not match"):
        probe._exact_optima(exact, listed, ballot, played)


def test_exact_receipt_requires_one_row_per_matched_case(tmp_path):
    path = tmp_path / "prior.jsonl"
    rows = [json.dumps([*key, {"picked": ["HK"]}]) + "\n" for key in probe.CASES]
    path.write_text(rows[0])
    with pytest.raises(ValueError, match="missing a matched exact result"):
        probe._prior_exact(path)
    path.write_text("".join(rows))
    assert set(probe._prior_exact(path)) == set(probe.CASES)
    path.write_text("".join([*rows, rows[0]]))
    with pytest.raises(ValueError, match="duplicate exact result"):
        probe._prior_exact(path)


def test_r55_replays_the_original_ballot_and_scores_the_actual_deal_once(monkeypatch):
    census = lead_anchor.census
    env = census.served_env(_r55_package_paths(), overrides=("teacher-unbudgeted",))
    side = census.Side(env)
    root = lead_anchor.fixture()
    played, committed, record, _, _ = lead_anchor._decision(side, root, 0, False)
    record = json.loads(json.dumps(record))
    assert played == committed
    ballot = record["admitted"]
    optimum = next(a for a in ballot if tuple(a) != played)
    exact = dict(legal=record["actions"], picked=list(played), served=-0.5, best_admitted=0.5,
                 best_legal=0.5, best_actions=[optimum], best_admitted_actions=[optimum])
    history = record, RefusalLedger(), committed
    bot_type = type(side.make(0))
    value_pass = bot_type._value_means
    calls = []

    def trace(bot, rnd, seat, actions, worlds, check_budget=None):
        assert bot.unified_frame.rnd is rnd and bot.unified_frame.seat == seat == root.turn
        assert [tuple(a) for a in actions] == [tuple(a) for a in ballot]
        calls.append(len(worlds))
        if len(worlds) == 1:
            assert worlds == [(root.hands, root.buried)]
        return value_pass(bot, rnd, seat, actions, worlds, check_budget)

    monkeypatch.setattr(bot_type, "_value_means", trace)
    report = probe.measure_root(side, root, history, exact)
    assert calls == [64, 1]
    assert report["historical_replay"]["ordered_ballot_matches"]
    assert report["unified_package"] == "e2951d35"
    assert report["actual_world_coverage"]["root_value_rows"] == 8
    assert report["actual_world_coverage"]["reply_plays"] == 24
    assert [list(row["cards"]) for row in report["ballot"]] == ballot
    assert [row["historical_value"] for row in report["ballot"]] == record["value_means"]
    assert sum(row["exact_level"] is None for row in report["ballot"]) == 6
    assert not root.trick.plays

    record["value_means"][0] += 0.01
    calls.clear()
    with pytest.raises(ValueError, match="historical control score mismatch for value_means"):
        probe.measure_root(side, root, history, exact)
    assert calls == [64]
