"""Record and compare complete R55 tapes at the named pre-change and flag-off heads.

Run from the tooling checkout with SHENGJI_FAST=1 and the same numerical thread
settings in both record processes. Each --source is an exact gameplay checkout
with its compiled extensions built. A single-deal --fixture comparison verifies
the capture path. The board's cohort requires at least 160 complete paired deals.
"""
import argparse
import json
from pathlib import Path
import subprocess

from dev.s177 import off_identity
from dev.s179.decision_trace import HEX_DIGEST, capture_deal, check_trace

FLAG = "SHENGJI_PV_BELIEF_PREP_TELEMETRY"
TRACE_PROTOCOL = "s179-flag-off-v1"
MIN_DEALS = 160


def capture_modules(source):
    from dev.s171 import census
    from shengji.engine import legal
    from shengji.train import pv_search_policy

    if (Path(census.__file__).resolve() != source / "dev/s171/census.py"
            or Path(pv_search_policy.__file__).resolve() != source / "server/shengji/train/pv_search_policy.py"):
        raise ValueError("the census and served bot must come from the selected checkout")
    if legal.validate_follow.__module__ != "shengji.engine._fast":
        raise ValueError("identity recording requires the compiled gameplay engine")
    return census, pv_search_policy


def _load_side(source, inputs, arm):
    census, pv_search_policy = capture_modules(source)
    from shengji import releases

    env = census.served_env(inputs)
    if float(env["SHENGJI_PV_SERVING_BUDGET_SECONDS"]) != off_identity.PLAY_BUDGET_SECONDS["normal"]:
        raise ValueError("the identity clock requires the canonical R55 play budget")
    if FLAG in env:
        raise ValueError("R55 control must omit the preparation telemetry flag")
    supported = "belief_prep_telemetry" in pv_search_policy.PVSearchConfig.__dataclass_fields__
    if supported != (arm == "off"):
        raise ValueError("control needs pre-change source and off needs the source supporting the flag")
    if supported:
        env[FLAG] = "0"
    side = census.Side(env)
    if supported and side.make(0).belief_prep_telemetry is not False:
        raise ValueError("the served factory did not build disabled preparation telemetry")
    packages = {name: entry["sha256"] for name, entry in releases.load(census.RELEASE)["packages"].items()}
    return census, side, pv_search_policy.PVSearchBot, packages


def record(out, source, head, arm, seed0, deals, inputs):
    off_identity._source(source, head)
    census, side, bot_type, packages = _load_side(source, inputs, arm)
    header = dict(schema=off_identity.SCHEMA, trace_protocol=TRACE_PROTOCOL, head=head, arm=arm,
                  seed0=seed0, deals=deals, policy=side.name, release=census.RELEASE, packages=packages,
                  **off_identity._clock_scope("normal"))
    with out.open("x") as stream:
        print(off_identity._canonical(header), file=stream, flush=True)
        for seed in range(seed0, seed0 + deals):
            tape = capture_deal(census, side, bot_type, seed, seed0, flag_off=True)
            print(off_identity._canonical(tape), file=stream, flush=True)


class _Capture:
    def __init__(self, stream):
        self.stream = stream
        self.first = stream.readline()
        self.header = json.loads(self.first)
        if not isinstance(self.header, dict) or self.header.get("trace_protocol") != TRACE_PROTOCOL:
            raise ValueError("capture is missing the S179 trace protocol")
        packages = self.header.get("packages")
        if (not isinstance(packages, dict) or not packages
                or any(not isinstance(sha, str) or not HEX_DIGEST.fullmatch(sha) for sha in packages.values())):
            raise ValueError("capture is missing package pins")

    def readline(self):
        if self.first is not None:
            first, self.first = self.first, None
            return first
        line = self.stream.readline()
        if line:
            check_trace(json.loads(line))
        return line


def compare(control, off, control_head, off_head, *, fixture=False):
    left, right = _Capture(control), _Capture(off)
    if left.header["packages"] != right.header["packages"]:
        raise ValueError("capture package pins disagree")
    if fixture and (left.header["deals"], right.header["deals"]) != (1, 1):
        raise ValueError("fixture comparison requires exactly one deal per arm")
    report = off_identity.compare(left, right, control_head, off_head, clock_mode="normal",
                                  minimum=1 if fixture else MIN_DEALS)
    return {**report, "trace_protocol": TRACE_PROTOCOL, "fixture": fixture}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    capture = modes.add_parser("record")
    capture.add_argument("--source", type=Path, required=True)
    capture.add_argument("--head", required=True)
    capture.add_argument("--arm", choices=("control", "off"), required=True)
    capture.add_argument("--seed0", type=int, required=True)
    capture.add_argument("--deals", type=int, required=True)
    capture.add_argument("--inputs", type=Path, action="append", required=True)
    capture.add_argument("--out", type=Path, required=True)
    check = modes.add_parser("compare")
    check.add_argument("--control", type=Path, required=True)
    check.add_argument("--off", type=Path, required=True)
    check.add_argument("--control-head", required=True)
    check.add_argument("--off-head", required=True)
    check.add_argument("--fixture", action="store_true")
    args = parser.parse_args()
    try:
        if args.mode == "record":
            if args.deals < 1 or args.seed0 < 0:
                parser.error("record requires a nonnegative seed and a positive deal count")
            record(args.out, args.source.resolve(), args.head, args.arm, args.seed0, args.deals, args.inputs)
        else:
            with args.control.open() as control, args.off.open() as off:
                print(json.dumps(compare(control, off, args.control_head, args.off_head, fixture=args.fixture)))
    except (KeyError, OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"REFUSED: {exc}\n")


if __name__ == "__main__":
    main()
