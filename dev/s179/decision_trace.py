"""Ordered model calls and sampled-world evidence for the S179 deal tape."""
from collections import Counter
from contextlib import ExitStack
from functools import wraps
from hashlib import sha256
import json
import math
import re
import sys
import time
from unittest.mock import patch

import numpy as np

from dev.s177 import off_identity


PREPARATION_TIMINGS = {"belief_prep_ms", "belief_prep_slow", "bury_belief_prep_ms", "bury_belief_prep_slow"}
PREPARATION_FIELDS = PREPARATION_TIMINGS | {"belief_error_stage", "bury_belief_error_stage"}
HEX_DIGEST = re.compile("[0-9a-f]{64}")


def _json_value(value):
    """Preserve numerical type, shape and bits without retaining the arrays."""
    if isinstance(value, (np.ndarray, np.generic)):
        array = np.asarray(value)
        if array.dtype.hasobject:
            raise TypeError("object arrays cannot provide model evidence")
        return {"dtype": array.dtype.str, "shape": array.shape,
                "sha256": sha256(array.tobytes(order="C")).hexdigest()}
    if isinstance(value, float) and not math.isfinite(value):
        return {"float": value.hex()}
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_value(item) for item in value]
    return value


def _digest(value):
    encoded = json.dumps(_json_value(value), sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(encoded.encode()).hexdigest()


class DecisionTrace:
    """Capture calls in a single-threaded replay process."""

    def __init__(self, *, flag_off=False, collect_preparation=False):
        self.flag_off = flag_off
        self.collect_preparation = collect_preparation
        self.rows = []
        self.preparation = []
        self._events = None
        self._error = None

    def _digest(self, value):
        try:
            return _digest(value)
        except (TypeError, ValueError) as exc:
            # A search fallback must not turn a witness failure into a matching tape.
            self._error = exc
            return None

    def _observe(self, kind, name, inputs, call, output):
        if self._events is None:
            return call()
        event = [kind, name, self._digest(inputs), None]
        self._events.append(event)
        try:
            result = call()
        except Exception as exc:
            event[3] = {"error": type(exc).__name__}
            raise
        else:
            event[3] = self._digest(output(result))
            return result

    def _model(self, method, name):
        @wraps(method)
        def observe(receiver, *args, **kwargs):
            return self._observe("model", name, (args, kwargs),
                                 lambda: method(receiver, *args, **kwargs), lambda value: value)

        return observe

    def _worlds(self, draw, name, worlds):
        @wraps(draw)
        def observe(*args, **kwargs):
            return self._observe("worlds", name, None,
                                 lambda: draw(*args, **kwargs), worlds)

        return observe

    def observe_bot(self, bot):
        for kind, record in (("declare", "last_declare_record"), ("bury", "last_bury_record"),
                             ("play", "last_decision_record")):
            name = f"decide_{kind}"
            setattr(bot, name, self._decision(getattr(bot, name), kind, bot, record))
        return bot

    def _decision(self, decide, kind, bot, record):
        @wraps(decide)
        def observe(rnd, seat, *args, **kwargs):
            if self._events is not None:
                raise ValueError("nested decisions cannot share an S179 trace")
            self._events = []
            self._error = None
            try:
                result = decide(rnd, seat, *args, **kwargs)
                if self._error is not None:
                    raise ValueError(f"{kind}: model/world evidence could not be encoded") from self._error
                receipt = getattr(bot, record, None)
                if isinstance(receipt, dict) and self.flag_off and PREPARATION_FIELDS.intersection(receipt):
                    raise ValueError(f"{kind}: the disabled preparation telemetry emitted fields")
                if self.collect_preparation:
                    receipt = self._record_preparation(kind, receipt)
                counts = Counter(f"{group}.{name}" for group, name, *_ in self._events)
                self.rows.append({"kind": kind, "seat": seat, "calls": dict(counts),
                                  "calls_sha256": _digest(self._events),
                                  "record_sha256": _digest(receipt)})
                return result
            finally:
                self._events = None

        return observe

    def _record_preparation(self, kind, receipt):
        sample = None
        if isinstance(receipt, dict):
            if any(receipt.get(key) for key in ("belief_fallback", "belief_fallback_any", "bury_belief_fallbacks")):
                raise ValueError(f"{kind}: the proposal fell back during the preparation comparison")
            if kind in ("play", "bury"):
                prefix = "belief" if kind == "play" else "bury_belief"
                milliseconds = receipt.get(f"{prefix}_prep_ms")
                slow = receipt.get(f"{prefix}_prep_slow")
                if milliseconds is not None or slow is not None:
                    sample = {"ms": milliseconds, "slow": slow}
            receipt = {key: value for key, value in receipt.items() if key not in PREPARATION_TIMINGS}
        self.preparation.append(sample)
        return receipt

    def instrument(self, stack):
        from shengji.ai.belief_numpy import BeliefNumpy
        from shengji.ai.cwv_numpy import CWVNumpyMLP
        from shengji.ai.unified_numpy import UnifiedNumpy
        from shengji.ai.unified_readout_numpy import UnifiedReadoutNumpy
        from shengji.train import bury_wide_value, declare_pass_worlds, unified_slots, value_declare
        from shengji.train.pv_search_policy import PVSearchBot

        for target, names in (
            (BeliefNumpy, ("marginals",)),
            (CWVNumpyMLP, ("policy_log_odds", "probabilities")),
            (UnifiedNumpy, ("policy_logits",)),
            (UnifiedReadoutNumpy, ("leaf_value_probs", "leaf_value_probs_grouped",
                                  "leaf_value_probs_fused", "leaf_reply_logits", "leaf_reply_logits_fused")),
            (unified_slots, ("policy_from_states",)),
        ):
            for name in names:
                stack.enter_context(patch.object(target, name, self._model(getattr(target, name), name)))
        for target, name, worlds in (
            (PVSearchBot, "_worlds", lambda result: result[0]),
            (bury_wide_value, "_model_worlds", lambda result: result[0]),
            (value_declare, "sample_declare_world", lambda result: result),
            (declare_pass_worlds, "sample_pass_world", lambda result: result),
        ):
            stack.enter_context(patch.object(target, name, self._worlds(getattr(target, name), name, worlds)))


def _isolate_preparation(play_deal, preparation_clock):
    from shengji.ai.belief_numpy import BeliefProposal

    preparation_code = BeliefProposal.__init__.__code__

    def clock():
        # The proposal imports time locally. Give only its direct clock reads the preparation time.
        if sys._getframe(1).f_code is preparation_code:
            return preparation_clock()
        return 0.0

    def play(*args, **kwargs):
        with patch.object(time, "perf_counter", clock):
            return play_deal(*args, **kwargs)

    return play


def capture_deal(census, side, bot_type, seed, seed0, *, flag_off=False, preparation_clock=None):
    """Attach the model/world trace to the existing deterministic full-deal producer."""
    trace = DecisionTrace(flag_off=flag_off, collect_preparation=preparation_clock is not None)
    make = side.make

    def make_observed(seed):
        return trace.observe_bot(make(seed))

    with ExitStack() as stack:
        if preparation_clock is not None:
            # All decision deadlines see a stationary clock. Only proposal preparation sees wall time.
            stack.enter_context(patch.object(off_identity, "CLOCK_STEP_SECONDS", 0))
            stack.enter_context(patch.object(time, "thread_time", lambda: 0))
            play = _isolate_preparation(census.play_deal, preparation_clock)
            stack.enter_context(patch.object(census, "play_deal", play))
        trace.instrument(stack)
        stack.enter_context(patch.object(side, "make", make_observed))
        tape = off_identity._capture(census, side, bot_type, seed, seed0, "normal")
    for play in tape["plays"]:
        play.pop("seconds", None)
    off_identity._check_tape(tape, seed)
    tape["decision_trace"] = trace.rows
    if preparation_clock is not None:
        tape["preparation"] = trace.preparation
    check_trace(tape)
    return tape


def check_trace(tape):
    """Require one valid trace row for every recorded declare, bury and play."""
    trace = tape.get("decision_trace")
    if (not isinstance(trace, list) or len(trace) != len(tape["moves"])
            or len(trace) <= off_identity.DECLARE_CALLS + 1):
        raise ValueError("missing model/world trace rows")
    empty_calls, no_record = _digest([]), _digest(None)
    for row, move in zip(trace, tape["moves"], strict=True):
        if not isinstance(row, dict) or (row.get("kind"), row.get("seat")) != tuple(move[:2]):
            raise ValueError("model/world trace disagrees with the decision tape")
        calls = row["calls"]
        if not isinstance(calls, dict) or any(type(count) is not int or count < 1 for count in calls.values()):
            raise ValueError("invalid model/world call counts")
        for key in ("calls_sha256", "record_sha256"):
            if not isinstance(row[key], str) or not HEX_DIGEST.fullmatch(row[key]):
                raise ValueError(f"invalid model/world trace {key}")
        if bool(calls) == (row["calls_sha256"] == empty_calls):
            raise ValueError("call counts disagree with the model/world digest")
        if row["kind"] != "declare" and row["record_sha256"] == no_record:
            raise ValueError(f"{row['kind']}: decision record is missing")
    if not trace[off_identity.DECLARE_CALLS]["calls"].get("worlds._model_worlds"):
        raise ValueError("bury is missing its world evidence")
    plays = tape["plays"]
    for row, play in zip(trace[off_identity.DECLARE_CALLS + 1:], plays, strict=True):
        if play["forced"] or play["fallback"]:
            continue
        if not row["calls"].get("worlds._worlds") or not row["calls"].get("model.marginals"):
            raise ValueError("competitive play is missing its belief or world evidence")
