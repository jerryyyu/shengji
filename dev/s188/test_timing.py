from itertools import count
import sys
from types import SimpleNamespace

import pytest

from dev.s170 import duel, site_evidence
from dev.s188 import timing


class ReceiptBot:
    value_declare_worlds = 64
    bury_config = SimpleNamespace(model_worlds=64)

    def __init__(self, events, fault):
        self.events = events
        self.fault = fault
        self.last_declare_record = None
        self.last_bury_record = None

    def declare_gate(self, rnd, seat, final=False):
        self.events.append("gate")
        return None, final

    def decide_declare(self, rnd, seat, final=False):
        self.events.append("declare")
        self.last_declare_record = None
        if final:
            self.last_declare_record = dict(
                seat=seat, final=final, worlds=64, worlds_completed=64,
                evaluated=True, played="PASS", outcomes="PASS", outcome_means=[0.0],
                fallback_reason=None, leaf_first_trick_fallbacks=0,
                model_ids=dict(value=site_evidence.RT4), unified_value=self._unified_rows(64),
            )
            self.last_declare_record.update(self.fault)
        return None

    def decide_bury(self, rnd, seat):
        self.events.append("bury")
        cards = rnd.hands[seat][:8]
        self.last_bury_record = dict(
            candidates=[cards], picked_index=0, candidate_count=1,
            model_worlds=64, model_positions=64, fallback_reason=None,
            leaf_first_trick_fallbacks=0, model_ids=dict(value=site_evidence.RT4),
            unified_value=self._unified_rows(64),
        )
        return cards

    @staticmethod
    def _unified_rows(rows):
        return dict(package=site_evidence.RT4, rows=rows, trunk_forwards=rows, error=None)


class Side:
    env = {}

    def __init__(self, events, **fault):
        self.events = events
        self.fault = fault

    def make(self, seed):
        return ReceiptBot(self.events, self.fault)


@pytest.fixture
def timing_path(monkeypatch):
    monkeypatch.setitem(sys.modules, "duel", duel)
    monkeypatch.setitem(sys.modules, "site_evidence", site_evidence)
    events = []
    ticks = count(step=50)
    wall_ticks = iter([1_000_000, 2_000_000])
    loads = iter([(1.0, 2.0, 3.0), (2.0, 2.5, 3.5)])

    def clock():
        events.append("clock")
        return next(ticks)

    def wall_clock():
        events.append("wall")
        return next(wall_ticks)

    def load_average():
        events.append("load")
        return next(loads)

    validate = timing._check_receipt

    def check(*args):
        events.append("receipt")
        return validate(*args)

    monkeypatch.setattr(timing, "perf_counter_ns", clock)
    monkeypatch.setattr(timing, "time_ns", wall_clock)
    monkeypatch.setattr(timing.os, "getloadavg", load_average)
    monkeypatch.setattr(timing, "_check_receipt", check)
    return events


@pytest.mark.parametrize("index", [0, 1])
def test_timing_covers_actual_round_path_with_checks_outside_the_clock(timing_path, index):
    row = timing.time_deal(Side(timing_path), seed0=5, index=index, source_head="a" * 40, run_id="fixture")
    calls = row["decisions"]
    assert row["schema"] == timing.SCHEMA and row["run_id"] == "fixture"
    assert (row["start_ns"], row["end_ns"]) == (1_000_000, 2_000_000)
    assert row["load_start"] == [1.0, 2.0, 3.0] and row["load_end"] == [2.0, 2.5, 3.5]
    assert row["seed"] == 5 + index and row["index"] == index
    assert len(calls) == 105
    assert [call["seat"] for call in calls[:-1]] == list(range(4)) * 26
    assert [call["final"] for call in calls[:-1]] == [False] * 100 + [True] * 4
    assert [call["scored_rows"] for call in calls] == [0] * 100 + [64] * 5
    assert [call["admitted"] for call in calls] == [False] * 100 + [True] * 5
    assert {call["elapsed_ns"] for call in calls} == {50}
    bury = calls[-1]
    assert bury["site"] == "bury" and bury["seat"] == row["outcome"]["banker"]
    assert len(bury["choice"]) == 8 and row["outcome"]["kitty"] == bury["choice"]
    assert timing_path == (
        ["wall", "load"] + ["gate", "clock", "declare", "clock", "receipt"] * 104
        + ["clock", "bury", "clock", "receipt", "load", "wall"]
    )


@pytest.mark.parametrize(("fault", "reason"), [
    (dict(worlds_completed=63), "incomplete declaration"),
    (dict(fallback_reason="budget"), "fallback"),
    (dict(played="C5"), "choice"),
])
def test_timing_refuses_incomplete_fallback_or_inconsistent_decisions(timing_path, fault, reason):
    with pytest.raises(ValueError, match=reason):
        timing.time_deal(Side(timing_path, **fault), seed0=5, index=0, source_head="a" * 40, run_id="fixture")


@pytest.mark.parametrize("run_args", [[], ["--run-id", ""]])
def test_timing_cli_requires_run_id(run_args):
    with pytest.raises(SystemExit, match="2"):
        timing.main(["--checkout", ".", "--head", "a" * 40, "--inputs", ".", "--seed0", "5",
                     "--index", "0", *run_args])
