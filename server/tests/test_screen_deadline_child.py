"""A deadline child survives ``DeadlineSession.reset``.

``reset`` drops every bot in the child, so a later registration never sees an
earlier one's bots, RNGs or receipts, while the interpreter and its imports
persist.  A child that died idle is reaped and respawned; a reset the child
cannot answer kills it.
"""
import ctypes
import random

import pytest

from shengji.train import screen_deadline
from shengji.train.screen_deadline import DeadlineSession, DecisionExpired
from shengji.train.search_screen import TimedPolicy
from tests.test_screen_deadline import ProbeBot, play_state


class ResetProbe(ProbeBot):
    """``stuck-reset``: dropping the bot blocks the child natively (no Python
    handler can run), so a reset that must drop it never answers."""

    def __del__(self):
        if getattr(self, "mode", None) == "stuck-reset":
            ctypes.PyDLL(None).sleep(10)


def probe_factory(mode):
    return TimedPolicy(ResetProbe(mode))


def test_reset_keeps_the_child_and_rebuilds_bots_from_scratch():
    session = DeadlineSession(probe_factory, 10)
    try:
        policy = session.register("fast")
        rnd = play_state()
        policy.decide_play(rnd, rnd.turn)
        pid = session.process.pid
        assert policy.calls == 1
        session.reset()
        assert session.process.pid == pid and session.process.is_alive()
        assert session.specs == [] and session.checkpoints == {}
        again = session.register("fast")
        assert again.index == 0
        assert again.calls == 0 and again.last_shortlist is None
        assert again.rng.getstate() == random.Random(19).getstate()
        assert session.process.pid == pid
        again.decide_play(rnd, rnd.turn)
        assert again.calls == 1
    finally:
        session.close()


def test_reset_reaps_a_child_that_died_idle_and_the_next_call_spawns_afresh():
    session = DeadlineSession(probe_factory, 10)
    try:
        session.register("fast")
        pid = session.process.pid
        session.process.kill()
        session.process.join(timeout=5)
        session.reset()
        assert session.process is None
        policy = session.register("fast")
        assert session.process.pid != pid
        rnd = play_state()
        policy.decide_play(rnd, rnd.turn)
        assert policy.calls == 1
    finally:
        session.close()


def test_reset_that_does_not_answer_kills_the_child_and_raises(monkeypatch):
    session = DeadlineSession(probe_factory, 10)
    try:
        # the cold start (imports) keeps the full budget; only the reset,
        # which the native block in ResetProbe.__del__ holds for 10 s, is bounded
        session.register("stuck-reset")
        monkeypatch.setattr(screen_deadline, "STARTUP_SECONDS", 1)
        with pytest.raises(DecisionExpired):
            session.reset()
        assert session.process is None
    finally:
        session.close()
