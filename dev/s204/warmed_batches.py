"""Count actual fused play batches separately from warmed serving timings."""

import argparse
from collections import defaultdict
from hashlib import file_digest
import json
from math import isfinite
from pathlib import Path
from statistics import median
import sys

from dev.s176.capacity_search import _metrics, _run
from shengji.ai.unified_readout_numpy import UnifiedReadoutNumpy
from shengji.train.pv_tree_search import greedy_finish_current_trick
from shengji.train.unified_slots import _projected_reply_features, leaf_features_fast

_GREEDY = greedy_finish_current_trick.__code__
_ENCODE = leaf_features_fast.__code__
_PROJECTED = _projected_reply_features.__code__
_FORWARDS = {
    UnifiedReadoutNumpy.leaf_value_probs_fused.__code__: "value",
    UnifiedReadoutNumpy.leaf_reply_logits_fused.__code__: "reply",
}
_AHEAD = "readout_evaluator.<locals>.ReadoutEvaluator.readout_ahead"


def trace_batches(run):
    """Observe arguments without replacing methods checked by native dispatch guards."""
    if sys.getprofile() is not None:
        raise RuntimeError("another profiler is active")
    batches = defaultdict(list)
    greedy = ahead = None

    def collect(frame, event, _arg):
        nonlocal greedy, ahead
        code = frame.f_code
        if event == "return":
            if frame is ahead:
                ahead = None
            if frame is greedy:
                greedy = None
            return
        if event != "call":
            return
        if code is _GREEDY:
            greedy = frame
        section = "greedy_finish" if greedy is not None else "other_play"
        if code.co_qualname == _AHEAD and frame.f_globals.get("__name__") == leaf_features_fast.__module__:
            ahead = frame
            batches[f"{section}.ahead_leaves"].append(len(frame.f_locals["leaves"]))
        elif code is _PROJECTED:
            batches[f"{section}.projected_items"].append(len(frame.f_locals["items"]))
        elif code is _ENCODE:
            batches[f"{section}.encode_leaves"].append(len(frame.f_locals["leaves"]))
        elif name := _FORWARDS.get(code):
            site = "ahead" if ahead is not None else "direct"
            batches[f"{section}.{site}_{name}_forward"].append(len(frame.f_locals["planes"]))

    sys.setprofile(collect)
    try:
        result = run()
    finally:
        sys.setprofile(None)
    return result, dict(batches)


def analyze(run, recorded):
    """Warm lazy imports once, take untraced times, then trace a separate identity-matched run."""
    def check(result, reference=None):
        played, record, _, snapshot = result
        metrics = _metrics(record)
        seconds = metrics.pop("seconds")
        if (played != recorded["played"] or record.get("played") != played
                or record.get("admitted") != recorded.get("admitted")
                or snapshot.get("snapshot_match") is not True
                or not metrics["work_complete"] or metrics.get("worlds") != 64
                or metrics["deadline_hit"] or metrics["deadline_reasons"]
                or metrics.get("belief_fallback") or metrics.get("belief_fallback_any")
                or not isinstance(seconds, (int, float)) or not isfinite(seconds) or seconds <= 0):
            raise ValueError("replay changed the recorded decision, draw snapshot, or complete 64-world work")
        if reference is not None and metrics != reference:
            raise ValueError("warmed replay changed its decision evidence")
        return metrics, seconds

    reference, _ = check(run())
    timings = [check(run(), reference)[1] for _ in range(3)]
    observed, batches = trace_batches(run)
    check(observed, reference)
    if not any(key.endswith("_forward") for key in batches):
        raise ValueError("matched replay exercised no fused play forward")
    return dict(schema="s204-warmed-play-batches-v1", worlds=64,
                warm_seconds=timings, warm_median_seconds=median(timings), batches=batches)


def main(argv=None):
    from dev.s171 import census
    from server.scripts.belief_debug import room_log_decision
    from shengji.engine import fast

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--log-sha256", required=True)
    parser.add_argument("--round", type=int, required=True)
    parser.add_argument("--ply", type=int, required=True)
    parser.add_argument("--package-dir", type=Path, action="append", required=True)
    args = parser.parse_args(argv)
    if not fast.is_active():
        parser.error("the compiled engine is required")
    if not args.log.is_file() or args.log.is_symlink():
        parser.error("expected a regular recorded room snapshot")
    before = args.log.stat()
    with args.log.open("rb") as source:
        if file_digest(source, "sha256").hexdigest() != args.log_sha256:
            parser.error("room snapshot SHA-256 differs")
    rnd, seat, recorded = room_log_decision(args.log, args.round, args.ply)
    if args.log.stat() != before:
        parser.error("room snapshot changed while reading")
    side = census.Side(census.served_env(args.package_dir))
    result = analyze(lambda: _run(side, rnd, seat, recorded), recorded)
    print(json.dumps(dict(result, log_sha256=args.log_sha256, round=args.round, ply=args.ply),
                     allow_nan=False, sort_keys=True))


if __name__ == "__main__":
    main()
