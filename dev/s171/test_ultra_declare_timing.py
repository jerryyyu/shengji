from collections import Counter
import itertools
import json
from types import SimpleNamespace

import pytest

import sized_declare_timing as sized
import ultra_declare_timing as timing
from shengji.engine.cards import make_deck
from shengji.engine.round import Round
from test_s170 import _declare_record

dev = timing.dev


@pytest.fixture
def scenario(monkeypatch):
    names = dev.expected_names()
    defender = {"SHENGJI_BOT": names["BD"]["def"]}
    candidates = {arm: {"SHENGJI_BOT": names[arm]["ex"]} for arm in dev.DEV_ARMS}
    deals = []
    started = {}

    class FixtureBot:
        def __init__(self, env):
            self.policy_name = env["SHENGJI_BOT"]
            self.value_declare_worlds = int(env.get("SHENGJI_PV_VALUE_DECLARE_WORLDS", "64"))
            self.last_declare_record = None

        def _declare_gate_name(self, rnd, seat, final, heuristic):
            if not rnd.declare_options(seat):
                return None
            if final:
                return "final"
            if rnd.first_round:
                return "every_first"
            if self.policy_name == names["A"]["ex"]:
                return "every"
            return None

        def declare_gate(self, rnd, seat, final=False):
            return None, self._declare_gate_name(rnd, seat, final, None) is not None

        def decide_declare(self, rnd, seat, final=False):
            count = sum(map(len, rnd.hands))
            started.setdefault(rnd, []).append((count, seat, final))
            gate = self._declare_gate_name(rnd, seat, final, None)
            self.last_declare_record = None
            if gate:
                enabled = self.policy_name != defender["SHENGJI_BOT"]
                record = _declare_record(enabled)
                worlds = self.value_declare_worlds
                record.update(worlds=worlds, worlds_completed=worlds, gate=gate,
                              leaf_first_trick="heuristic", leaf_first_trick_fallbacks=0)
                if enabled:
                    rows = worlds * len(record["outcome_means"])
                    record["unified_value"].update(rows=rows, trunk_forwards=rows)
                self.last_declare_record = record
            return rnd.declare_options(seat)[0] if gate and final else None

    class FixtureSide:
        def __init__(self, env):
            self.env = env

        def make(self, seed):
            return FixtureBot(self.env)

    finalize = Round.finalize_declare

    def finalize_declare(rnd):
        visits = started.pop(rnd)
        assert visits == [(i + 1, i % 4, False) for i in range(100)] + [
            (100, seat, True) for seat in range(4)]
        assert all(len(hand) == 25 for hand in rnd.hands)
        assert rnd.declarations
        assert Counter(card for hand in rnd.hands for card in hand) + Counter(rnd.kitty) == Counter(make_deck())
        deals.append((rnd.first_round, tuple(tuple(hand) for hand in rnd.hands), tuple(rnd.kitty)))
        finalize(rnd)
        assert rnd.phase == "bury"

    monkeypatch.setattr(Round, "finalize_declare", finalize_declare)
    monkeypatch.setattr(dev.duel, "Side", FixtureSide)
    monkeypatch.setattr(dev, "control_env", lambda _: (defender, {}))
    monkeypatch.setattr(dev, "candidate_env", lambda arm, *_: candidates[arm])
    monkeypatch.setattr(dev.fast, "is_active", lambda: True)
    monkeypatch.setattr(timing.socket, "gethostname", lambda: timing.ULTRA)

    def set_duration(seconds):
        clock = itertools.count(step=seconds)
        monkeypatch.setattr(dev.duel, "time", SimpleNamespace(perf_counter=lambda: next(clock)))

    set_duration(0.05)
    return SimpleNamespace(defender=defender, candidates=candidates, deals=deals, set_duration=set_duration)


def test_ultra_cli_uses_the_paired_deal_phase_and_summarizes(scenario, capsys):
    assert timing.main(["--inputs", "unused"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["host"] == timing.ULTRA and result["executors"] == 1
    assert result["round_counts"] == dict.fromkeys(dev.DEV_ARMS, {"first": 8, "fixed_banker": 12})
    assert len(scenario.deals) == 40
    assert scenario.deals[:20:2] == scenario.deals[1:20:2] == scenario.deals[20::2] == scenario.deals[21::2]
    assert result["candidate_fixed_gate_calls"] > 0
    for arm in dev.DEV_ARMS:
        for side in dev.readout.SIDES:
            values = result["timing"][arm][side]
            assert values["calls"]["n"] == 1040 and values["per_round"]["n"] == 20
            assert values["per_round"]["median"] == pytest.approx(2.6)
            assert values["admitted"]["n"] > 0 and values["admitted"]["p99"] == pytest.approx(0.05)
    assert result["declare_p99_within_limit"] is True and "outcome" not in result
    assert "paired_round_declare_seconds_a_minus_bd" not in result


@pytest.mark.parametrize("timing_host,compiled", [("mini", True), (timing.ULTRA, False)])
def test_ultra_cli_refuses_unmeasurable_host_or_engine(timing_host, compiled, monkeypatch):
    monkeypatch.setattr(timing.socket, "gethostname", lambda: timing_host)
    monkeypatch.setattr(dev.fast, "is_active", lambda: compiled)

    def fail_if_started(*_):
        pytest.fail("package resolver reached before the host and engine check")

    monkeypatch.setattr(dev, "control_env", fail_if_started)
    with pytest.raises(SystemExit) as exc:
        timing.main(["--inputs", "unused"])
    assert exc.value.code == 2


def test_ultra_cli_returns_failure_at_an_excessive_p99(scenario, capsys):
    scenario.set_duration(0.8)
    assert timing.main(["--inputs", "unused"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["timing"]["A"]["ex"]["admitted"]["p99"] == pytest.approx(0.8)
    assert result["declare_p99_within_limit"] is False


@pytest.mark.parametrize(("fault", "message"), [
    ("mirror", "expected two mirrors"),
    ("missing", "missing timing"),
    ("corrupt", "malformed declaration call detail"),
    ("short", "completed"),
    ("fallback_ex", "fell back or abandoned"),
    ("fallback_def", "fell back or abandoned"),
    ("wrong_model", "wrong stage model"),
])
def test_reader_refuses_invalid_timing(scenario, fault, message):
    slots = timing.collect(scenario.defender, scenario.candidates)
    mirrors = slots["A"][dev.SEED0]
    row = mirrors[0]
    if fault == "mirror":
        mirrors.pop()
    elif fault == "missing":
        del row["declare_details"]
    elif fault == "corrupt":
        row["declare_details"][0]["seconds"] = float("nan")
    else:
        side = "def" if fault == "fallback_def" else "ex"
        entry = next(d for d in row["declares"] if d["side"] == side)
        if fault == "short":
            entry["completed"] = 63
        elif fault == "wrong_model":
            entry["receipt"]["model"] = "other-model"
        else:
            entry["fallback_reason"] = "deadline"
    with pytest.raises(ValueError, match=message):
        timing.summarize(slots)


@pytest.fixture
def sized_scenario(scenario, monkeypatch):
    for env in scenario.candidates.values():
        env[sized.declare_budget.BUDGET_KEY] = "16"
    monkeypatch.setattr(sized.declare_budget, "side_envs", lambda _: (scenario.defender, scenario.candidates))
    return scenario


def test_sized_ultra_cli_verifies_each_arm(sized_scenario, monkeypatch, capsys):
    monkeypatch.setattr(sized, "_verify_runtime", lambda _: None)
    assert sized.main(["--inputs", "unused"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["host"] == timing.ULTRA
    assert result["declare_worlds"] == {"def": 64, "ex": 16}
    assert result["ultra_proxy_p99_by_arm"] == pytest.approx({"BD": 0.05, "A": 0.05})
    assert result["ultra_proxy_p99_limit"] == 0.15
    assert result["ultra_proxy_pass_by_arm"] == {"BD": True, "A": True}
    assert result["ultra_proxy_pass"] is True
    paired = result["paired_round_declare_seconds_a_minus_bd"]
    assert paired["n"] == 20 and paired["p99"] == pytest.approx(0, abs=1e-9)


def test_sized_summary_exposes_slow_BD_when_A_fits(sized_scenario):
    slots = timing.collect(sized_scenario.defender, sized_scenario.candidates)
    for mirrors in slots["BD"].values():
        for row in mirrors:
            for entry in row["declares"]:
                if entry["side"] == "ex":
                    entry["seconds"] = 0.2
                    row["declare_details"][entry["call"]]["seconds"] = 0.2
    result = sized.summarize(slots, dev.expected_names())
    assert result["ultra_proxy_pass_by_arm"] == {"BD": False, "A": True}
    assert result["ultra_proxy_pass"] is False


@pytest.mark.parametrize(("side", "worlds"), [("def", 16), ("ex", 64)])
def test_sized_summary_refuses_mismatched_delivered_worlds(sized_scenario, side, worlds):
    slots = timing.collect(sized_scenario.defender, sized_scenario.candidates)
    row = slots["BD"][dev.SEED0][0]
    entry = next(d for d in row["declares"] if d["side"] == side)
    entry.update(worlds=worlds, completed=worlds)
    with pytest.raises(ValueError, match="configured"):
        sized.summarize(slots, dev.expected_names())


def test_sized_summary_refuses_a_short_unified_leaf_receipt(sized_scenario):
    slots = timing.collect(sized_scenario.defender, sized_scenario.candidates)
    row = slots["BD"][dev.SEED0][0]
    entry = next(d for d in row["declares"] if d["side"] == "ex")
    entry["receipt"]["value"]["rows"] -= 1
    with pytest.raises(ValueError, match="incomplete unified scoring"):
        sized.summarize(slots, dev.expected_names())


def test_sized_summary_pairs_rounds_by_seed_and_mirror(sized_scenario):
    slots = timing.collect(sized_scenario.defender, sized_scenario.candidates)
    slots["BD"] = dict(reversed(list(slots["BD"].items())))
    for arm, arm_slots in slots.items():
        for seed, mirrors in arm_slots.items():
            for row in mirrors:
                # Vary both keys across rounds. Add cost on the control side so
                # the table-wide total must count it too.
                call = next(d for d in row["declare_details"]
                            if d["side"] == "def" and d["expected_gate"] is None)
                round_index = 2 * (seed - dev.SEED0) + row["mirror"]
                extra = 0.01 * (2 * timing.DEALS - 1 - round_index) if arm == "A" else 0
                call["seconds"] += 0.1 * round_index + extra
    result = sized.summarize(slots, dev.expected_names())
    paired = result["paired_round_declare_seconds_a_minus_bd"]
    assert paired["n"] == 20
    assert paired["p99"] == pytest.approx(0.1881)
    assert paired["max"] == pytest.approx(0.19)


def test_sized_summary_refuses_swapped_mirror_rows(sized_scenario):
    slots = timing.collect(sized_scenario.defender, sized_scenario.candidates)
    slots["A"][dev.SEED0].reverse()
    with pytest.raises(ValueError, match="mirror or policy names"):
        sized.summarize(slots, dev.expected_names())
