import json
from types import SimpleNamespace

import pytest

import declare_duel as dev
from test_s170 import _declare_record, _mirror


def _environment(name):
    return {"SHENGJI_BOT": name, "SHENGJI_FAST": "1" if dev.fast.is_active() else "0"}


@pytest.fixture
def cohort(tmp_path, monkeypatch):
    monkeypatch.setattr(dev, "DEALS", 2)
    monkeypatch.setattr(dev, "_SIDES", {})
    monkeypatch.setattr(dev.duel, "Side", lambda env: env)
    monkeypatch.setattr(dev.duel, "round_plan", lambda _index: ("fixed_banker", "5", 0))

    def mirror(index, arm, points, seed, seed0):
        row = _mirror(index, "BD", attacker_points=points, kind="duel")
        kind, rank, banker = dev.duel.round_plan(seed - seed0)
        row.update(round_kind=kind, trump_rank=rank, planned_banker=banker)
        row["bury"].update(leaf_first_trick="heuristic", leaf_first_trick_fallbacks=0)
        calls, declares, details = [], [], []
        side_of = ["ex" if seat % 2 == index else "def" for seat in range(4)]
        bot = SimpleNamespace(last_declare_record=None)
        bot.declare_gate = lambda rnd, seat, final: (None, rnd.gate is not None)
        bot._declare_gate_name = lambda rnd, seat, final, heuristic: rnd.gate

        def decide(rnd, seat, final):
            bot.last_declare_record = None
            if rnd.gate:
                bot.last_declare_record = dict(
                    _declare_record(side_of[seat] == "ex"), gate=rnd.gate, leaf_first_trick="heuristic",
                    leaf_first_trick_fallbacks=0)

        observe = dev.duel.declare_observer(bot, decide, side_of, calls, declares, details=details)
        for call, seat, final, admitted in row["declare_calls"]:
            gate = None
            if admitted:
                gate = "every" if arm == "A" and side_of[seat] == "ex" else "heuristic"
            clock = iter((0.0, 0.100019 if admitted else 0.010021))
            rnd = SimpleNamespace(gate=gate, declare_options=lambda seat: [["S2"]] if admitted else [])
            with monkeypatch.context() as patch:
                patch.setattr(dev.duel.time, "perf_counter", lambda: next(clock))
                observe(rnd, seat, final=final)
        row.update(declare_calls=calls, declares=declares, declare_details=details)
        return row

    def play_deal(seed, seed0, defender, candidate, *, declare_details):
        assert declare_details
        arm = next(a for a, pair in dev.expected_names().items() if pair["ex"] == candidate["SHENGJI_BOT"])
        rows = [mirror(0, arm, 50, seed, seed0),
                mirror(1, arm, 80 if arm == "A" else 50, seed, seed0)]
        for row in rows:
            row["names"] = dev.names(defender, candidate)
        return rows
    monkeypatch.setattr(dev.duel, "play_deal", play_deal)
    environments = {arm: (_environment(pair["def"]), _environment(pair["ex"]))
                    for arm, pair in dev.expected_names().items()}
    for arm, (defender, candidate) in environments.items():
        for seed in range(dev.SEED0, dev.SEED0 + dev.DEALS):
            dev.write_deal(arm, seed, defender, candidate, tmp_path)
    return tmp_path, environments


def _analyze(out, environments):
    slots = {arm: {int(p.stem): json.loads(p.read_text()) for p in (out / arm).glob("*.json")}
             for arm in dev.DEV_ARMS}
    return dev.analyze(slots, {arm: dev.names(*envs) for arm, envs in environments.items()}, dev.SEED0)


def test_persisted_paired_mirrors_reach_the_dev_comparison(cohort):
    out, environments = cohort
    result = _analyze(out, environments)
    assert result["verdict"] == "VALID"
    assert result["strength_bar_met"] and result["declare_p99_within_limit"]
    assert result["outcome"]["BD_minus_R55"]["mean"] == 0
    assert result["outcome"]["A_minus_R55"]["mean"] == result["outcome"]["A_minus_BD"]["mean"] == 0.5
    assert result["timing"]["A"]["ex"]["calls"]["n"] == 208
    assert result["timing"]["A"]["ex"]["admitted"]["n"] == 2
    assert result["timing"]["A"]["ex"]["per_round"]["n"] == 4
    assert result["timing"]["A"]["ex"]["per_round"]["max"] == pytest.approx(0.100019 + 51 * 0.010021)
    assert dev.write_deal("A", dev.SEED0, *environments["A"], out) == dev.SEED0


@pytest.mark.parametrize("fault", ("gate", "worlds", "missing"))
def test_invalid_arms_never_report_outcomes(cohort, fault):
    out, environments = cohort
    path = out / "A" / f"{dev.SEED0 + 1}.json"
    row = json.loads(path.read_text())
    if fault == "missing":
        path.unlink()
    else:
        if fault == "gate":
            row["mirrors"][0]["declare_details"][2]["has_option"] = True
        else:
            row["mirrors"][0]["declares"][0]["completed"] = 63
        path.write_text(json.dumps(row))
    result = _analyze(out, environments)
    assert result["verdict"] == "DEV_INVALID"
    assert "outcome" not in result


def test_wrong_recipe_digest_refuses_before_outcomes(cohort):
    out, environments = cohort
    environments["A"][1]["SHENGJI_BOT"] = dev.A_NAME.replace("r3cc711a7", "reac0a771")
    result = _analyze(out, environments)
    assert result["verdict"] == "DEV_INVALID" and "outcome" not in result
