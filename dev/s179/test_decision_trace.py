from contextlib import ExitStack
from itertools import count
import os
from pathlib import Path
import time
from unittest.mock import patch

import numpy as np
import pytest

from dev.s171 import census
from dev.s179.decision_trace import DecisionTrace, _digest


def test_digest_preserves_array_type_shape_bits_and_world_order():
    a = np.arange(8, dtype=np.float32).reshape((2, 4))
    assert _digest(a) == _digest(np.asfortranarray(a))
    assert _digest(a) != _digest(a.astype(np.float64))
    assert _digest(a) != _digest(a.reshape((4, 2)))
    assert _digest(a) != _digest(np.nextafter(a, np.float32(np.inf)))
    worlds = [([["AS"], ["KS"], ["QS"], ["JS"]], ["TS"]),
              ([["AS"], ["KS"], ["JS"], ["QS"]], ["TS"])]
    assert _digest(worlds) != _digest(worlds[::-1])
    assert _digest(worlds) != _digest([worlds[0], worlds[0]])


def test_r55_play_trace_preserves_action_and_record():
    from test_pv_search_serving import _play_state

    directory = os.environ.get("S179_TEST_PACKAGE_DIR")
    if not directory:
        pytest.skip("set S179_TEST_PACKAGE_DIR to a local release 55 package directory")
    side = census.Side(census.served_env((Path(directory),)))
    trace = DecisionTrace()

    def decide(bot):
        rnd = _play_state()
        ticks = count()
        with patch.object(time, "perf_counter", lambda: next(ticks) * 2 ** -20):
            return bot.decide_play(rnd, rnd.turn)

    plain = side.make(7)
    observed = side.make(7)
    expected = decide(plain)
    with ExitStack() as stack:
        trace.instrument(stack)
        trace.observe_bot(observed)
        assert decide(observed) == expected
    row, = trace.rows
    assert row["record_sha256"] == _digest(plain.last_decision_record)
    assert row["record_sha256"] == _digest(observed.last_decision_record)
    assert observed.last_decision_record["work_complete"]
    assert observed.last_decision_record["worlds"] == 64
    assert observed.last_decision_record["belief_fallback_any"] == 0
    assert row["calls"]["worlds._worlds"] == 1
    assert row["calls"]["model.marginals"] == 1
    assert row["calls"]["model.policy_from_states"] == 1
    assert row["calls"]["model.leaf_value_probs_fused"] > 0
    assert row["calls"]["model.leaf_reply_logits_fused"] > 0


def test_traced_deal_carries_every_decision_to_existing_identity_reader():
    import copy
    import io
    import json

    from dev.s177 import off_identity
    from dev.s179 import flag_off
    from dev.s179.decision_trace import capture_deal
    from shengji.train.pv_search_policy import PVSearchBot

    directory = os.environ.get("S179_TEST_PACKAGE_DIR")
    if not directory:
        pytest.skip("set S179_TEST_PACKAGE_DIR to a local release 55 package directory")
    side = census.Side(census.served_env((Path(directory),)))
    tape = capture_deal(census, side, PVSearchBot, seed=7, seed0=7)
    assert len(tape["decision_trace"]) == len(tape["moves"])
    assert len(tape["plays"]) > 0
    assert tape["decision_trace"][104]["kind"] == "bury"
    assert tape["decision_trace"][104]["calls"]["worlds._model_worlds"] >= 1

    def stream(arm, head, row, **metadata):
        header = dict(schema=off_identity.SCHEMA, release=census.RELEASE, policy=side.name,
                      deals=1, seed0=7, arm=arm, head=head, packages={"fixture": "c" * 64},
                      trace_protocol=flag_off.TRACE_PROTOCOL, **off_identity._clock_scope("normal"))
        header.update(metadata)
        return io.StringIO(json.dumps(header) + "\n" + json.dumps(row) + "\n")

    def compare(candidate, *, fixture=True, control=tape, **metadata):
        return flag_off.compare(stream("control", "a" * 40, control),
                                stream("off", "b" * 40, candidate, **metadata),
                                "a" * 40, "b" * 40, fixture=fixture)

    assert compare(tape)["verdict"] == "IDENTICAL"
    modified = copy.deepcopy(tape)
    first_play = modified["decision_trace"][105]
    first_play["calls_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="identity failed in decision_trace"):
        compare(modified)

    without_trace = {k: v for k, v in tape.items() if k != "decision_trace"}
    with pytest.raises(ValueError, match="missing model/world trace rows"):
        compare(without_trace, control=without_trace)
    with pytest.raises(ValueError, match="wrong deal identity"):
        compare({**tape, "seed": 8})
    with pytest.raises(ValueError, match="capture scopes disagree"):
        compare(tape, seed0=8)
    with pytest.raises(ValueError, match="capture package pins disagree"):
        compare(tape, packages={"fixture": "e" * 64})
    with pytest.raises(ValueError, match="160 complete deals"):
        compare(tape, fixture=False)


def test_flag_off_refuses_a_preparation_field_leaked_into_the_record():
    class Bot:
        def decide_declare(self, rnd, seat):
            return None

        def decide_bury(self, rnd, seat):
            return []

        def decide_play(self, rnd, seat):
            self.last_decision_record = {"belief_prep_slow": 0}
            return ["AS"]

    trace = DecisionTrace(flag_off=True)
    bot = trace.observe_bot(Bot())
    with pytest.raises(ValueError, match="disabled preparation telemetry emitted fields"):
        bot.decide_play(None, 0)
    assert trace.rows == []
