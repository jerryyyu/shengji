"""Real spawned workers and real engine continuation, with short test budgets."""
import copy
import ctypes
import os
import random
import time

import pytest

from shengji.ai.registry import make_bot
from shengji.ai.smart import SmartBot
from shengji.train.screen_deadline import DeadlineSession, latency_summary
from shengji.train.search_screen import TimedPolicy
from tests.game_state_helpers import play_state


class ProbeBot(SmartBot):
    def __init__(self, mode="fast"):
        self.mode = mode
        self.rng = random.Random(19)
        self.last_decision_record = None
        self.last_shortlist = None
        self.last_eval = None
        self.calls = 0

    def _candidates(self, rnd, seat):
        if self.mode == "enumeration":
            # PyDLL holds the GIL: no Python handler/thread inside this worker
            # can rescue it. The parent must kill the blocked process.
            ctypes.PyDLL(None).sleep(10)
        if self.mode == "total":
            time.sleep(.12)
        actions = [SmartBot().decide_play(rnd, seat)]
        self._sample_hands()
        self._means(rnd, seat, actions)
        return actions

    def _sample_hands(self):
        if self.mode == "sampling":
            ctypes.PyDLL(None).sleep(10)

    def _means(self, rnd, seat, actions):
        if self.mode == "ranking":
            ctypes.PyDLL(None).sleep(10)
        if self.mode == "total":
            time.sleep(.12)

    def _report_fold_gap(self):
        if self.mode == "report":
            ctypes.PyDLL(None).sleep(10)
        if self.mode == "total":
            time.sleep(.12)

    def decide_play(self, rnd, seat):
        if self.mode == "crash":
            os._exit(23)
        self.calls += 1
        self.rng.random()
        self.last_shortlist = {"complete": False, "partial_means": [999]}
        actions = self._candidates(rnd, seat)
        if self.mode == "selection":
            ctypes.PyDLL(None).sleep(10)
        self._report_fold_gap()
        self.last_shortlist = {"complete": True, "legal_count": 1}
        return actions[0]


class ShortlistTimedPolicy(TimedPolicy):
    """``TimedPolicy`` plus the probe's ``last_shortlist`` in its trace, so a test
    can see whether a partial shortlist crossed the deadline."""

    def decide_play(self, rnd, seat):
        before = len(self.decisions)
        try:
            return super().decide_play(rnd, seat)
        finally:
            detail = copy.deepcopy(getattr(self.bot, "last_shortlist", None))
            if detail is not None:
                if len(self.decisions) <= before:
                    self.decisions.append({"seat": seat, "trick": len(rnd.history), "forced": True})
                self.decisions[-1]["cwv_shortlist"] = detail


def probe_factory(mode):
    return ShortlistTimedPolicy(ProbeBot(mode))


@pytest.mark.parametrize("phase", ["enumeration", "sampling", "ranking", "selection", "report"])
def test_external_timeout_discards_partial_state_and_next_move_recovers(phase):
    session = DeadlineSession(probe_factory, .20)
    try:
        policy = session.register(phase)
        # Poll-free startup has completed before the short play deadline.
        old_pid = session.process.pid
        before = policy.rng.getstate()
        rnd = play_state()
        started = time.monotonic()
        result = policy.decide_play(rnd, rnd.turn)
        assert time.monotonic() - started < 2
        assert result == SmartBot().decide_play(rnd, rnd.turn)
        assert session.process is None  # kill + reap, not a background search
        assert policy.calls == 0 and policy.rng.getstate() == before
        assert policy.last_shortlist is None and policy.last_decision_record is None
        trace = policy.decisions[-1]
        assert trace["report"] is None and trace["selection_N"] is None
        assert trace["reason"] == "decision_deadline"
        assert "cwv_shortlist" not in trace
        assert trace["deadline"]["timed_out"] is True
        assert trace["deadline"]["phase"] == phase
        assert trace["deadline"]["work_accounting_complete"] is False
        # Make the next state/request fast. A late response cannot replace it.
        session.checkpoints[0]["state"]["mode"] = "fast"
        session.seconds = 10  # include cold restart in the next decision
        rnd.play(rnd.turn, result)  # fallback is accepted by the real engine
        result2 = policy.decide_play(rnd, rnd.turn)
        assert result2 == SmartBot().decide_play(rnd, rnd.turn)
        assert session.process.pid != old_pid
        assert policy.calls == 1
        assert not policy.decisions[-1]["deadline"]["timed_out"]
        assert policy.decisions[-1]["cwv_shortlist"]["complete"]
    finally:
        session.close()


def test_one_budget_not_one_budget_per_phase():
    session = DeadlineSession(probe_factory, .29)
    try:
        policy = session.register("total")
        rnd = play_state()
        policy.decide_play(rnd, rnd.turn)
        assert policy.timeout_count == 1  # three .12s phases each below .29
        assert policy.decisions[-1]["deadline"]["phase"] == "report"
    finally:
        session.close()


def real_factory():
    bot = make_bot("mc-s0-report-lcb", seed=713)
    bot.N_DETERMINIZATIONS = 1
    bot.REPORT_FOLD_WORLDS = 30
    return TimedPolicy(bot)


def without_times(value):
    if isinstance(value, dict):
        return {key: without_times(item) for key, item in value.items()
                if "secs" not in key and "seconds" not in key and key != "deadline"}
    if isinstance(value, list):
        return [without_times(item) for item in value]
    return value


def test_real_mc_success_preserves_action_rng_and_receipts():
    session = DeadlineSession(real_factory, 30)
    try:
        remote = session.register()
        direct = real_factory()
        rnd = play_state()
        for _ in range(2):
            expected = direct.decide_play(copy.deepcopy(rnd), rnd.turn)
            assert remote.decide_play(copy.deepcopy(rnd), rnd.turn) == expected
            assert remote.rng.getstate() == direct.rng.getstate()
            assert without_times(remote.last_decision_record) == without_times(direct.last_decision_record)
            assert remote.rollouts == direct.rollouts
            rnd.play(rnd.turn, expected)
    finally:
        session.close()


def test_latency_bins_exact_and_separate():
    def trace(side, seconds, timeout):
        return {"side": side, "decisions": [{"deadline": {
            "elapsed_seconds": seconds, "timed_out": timeout}}]}
    result = latency_summary([{"decision_traces": [trace("arm", 301, True),
        trace("arm", 10, False), trace("baseline", 61, False)]}])
    assert result["arm"]["timeout_fraction"] == .5
    assert result["arm"]["above_seconds"]["300"] == {"count": 1, "fraction": .5}
    assert result["arm"]["above_seconds"]["10"]["count"] == 1
    assert result["baseline"]["above_seconds"]["60"]["count"] == 1
    assert result["baseline"]["timeouts"] == 0
    assert result["arm"]["p95"] == result["arm"]["max"] == 301


def test_child_crash_is_not_mislabeled_timeout_or_success():
    session = DeadlineSession(probe_factory, 10)
    try:
        policy = session.register("crash")
        rnd = play_state()
        with pytest.raises(RuntimeError, match="^deadline worker transport-error:"):
            policy.decide_play(rnd, rnd.turn)
        assert session.process is None
        assert policy.timeout_count == 0 and policy.decisions == []
    finally:
        session.close()
