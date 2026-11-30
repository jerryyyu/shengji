"""Check the smaller declaration budget against an Ultra timing proxy."""
import argparse
import json
from pathlib import Path
import socket

import declare_budget
import ultra_declare_timing as ultra

PROXY_P99_SECONDS = 0.15


def summarize(slots, names):
    """Require complete declarations from each arm before comparing latency."""
    result = ultra.timing_report(slots, names, expected_worlds=declare_budget.EXPECTED_WORLDS)
    p99_by_arm = {}
    for arm, timings in result["timing"].items():
        for side in ultra.dev.readout.SIDES:
            if timings[side]["admitted"] is None:
                raise ValueError(f"{arm}: no {side} declarations admitted")
        p99_by_arm[arm] = timings["ex"]["admitted"]["p99"]
    proxy_pass_by_arm = {arm: p99 <= PROXY_P99_SECONDS for arm, p99 in p99_by_arm.items()}
    # Both sides' declaration calls contribute to the time the table waits.
    totals = {
        arm: {(seed, row["mirror"]): sum(call["seconds"] for call in row["declare_details"])
              for seed, mirrors in arm_slots.items() for row in mirrors}
        for arm, arm_slots in slots.items()
    }
    paired_seconds = [a_seconds - totals["BD"][key] for key, a_seconds in totals["A"].items()]
    return dict(result, declare_worlds=declare_budget.EXPECTED_WORLDS,
                paired_round_declare_seconds_a_minus_bd=ultra.dev.readout.latency(paired_seconds),
                ultra_proxy_p99_limit=PROXY_P99_SECONDS,
                ultra_proxy_p99_by_arm=p99_by_arm,
                ultra_proxy_pass_by_arm=proxy_pass_by_arm,
                ultra_proxy_pass=all(proxy_pass_by_arm.values()))


def _verify_runtime(host):
    if host != ultra.ULTRA or not ultra.dev.fast.is_active():
        raise ValueError(f"timing requires {ultra.ULTRA} with the compiled engine")
    from shengji.ai import _cwv_math, belief_numpy, cwv_numpy
    from shengji.engine import _fast

    root = ultra.dev.ROOT / "server" / "shengji"
    if (Path(_fast.__file__).resolve().parent != root / "engine"
            or Path(_cwv_math.__file__).resolve().parent != root / "ai"
            or belief_numpy._native_erf is not _cwv_math.erf_array
            or cwv_numpy._native_erf is not _cwv_math.erf_array):
        raise ValueError("timing requires this checkout's native engine and GELU kernel")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", required=True, action="append", type=Path)
    args = parser.parse_args(argv)
    host = socket.gethostname()
    try:
        _verify_runtime(host)
    except (ImportError, ValueError) as exc:
        parser.error(str(exc))
    ultra.dev.check_seed_window(ultra.dev.SEED0)
    defender, candidates = declare_budget.side_envs(args.inputs)
    names = {arm: ultra.dev.names(defender, env) for arm, env in candidates.items()}
    result = summarize(ultra.collect(defender, candidates), names)
    print(json.dumps(dict(host=host, **result), allow_nan=False))
    return 0 if result["ultra_proxy_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
