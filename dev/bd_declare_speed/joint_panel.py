"""Qualify an exported RT6 declare head on the reserved RT5 W64 panel."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

from shengji.ai.unified_numpy import load_unified_numpy
from shengji.luna.atomic_io import publish_exclusive_bytes
from shengji.train.rt6_declare_labels import read_excluded_keys

from . import distill_pilot as pilot
from .joint_candidate import MIN_CALLS, MODEL_SHA, REGRET_CEILING, REPORT_SCHEMA, load_head
from .teacher_repeatability import iter_sealed_shards

def measure(args, guard):
    guard()
    trunk = load_unified_numpy(args.package, sha256=args.package_sha)
    lineage = trunk.metadata.get("declare")
    if (not isinstance(lineage, dict) or lineage.get("teacher_sha256") != MODEL_SHA
            or lineage.get("play_holdout_checked") is not True):
        raise ValueError("package lacks the joint RT6 label lineage for this teacher")
    terminals = lineage.get("terminal_sha256")
    if (not isinstance(terminals, list) or not terminals
            or any(not isinstance(pin, str) or not re.fullmatch("[0-9a-f]{64}", pin) for pin in terminals)
            or len(set(terminals)) != len(terminals)):
        raise ValueError("invalid joint RT6 label terminal pins")
    historical = lineage.get("r55_checkpoint_sha256")
    if historical is not None and (not isinstance(historical, str) or not re.fullmatch("[0-9a-f]{64}", historical)):
        raise ValueError("invalid joint historical R55 declaration checkpoint pin")
    kind = pilot.SUCCESSOR_PANEL
    excluded = read_excluded_keys(args.excluded_keys, lineage.get("excluded_keys_sha256"))
    key_digest = pilot.validate_keys(excluded, kind)
    head = load_head(args.head, args.head_sha, trunk)

    packets = iter_sealed_shards(args.panel_dir, args.panel_manifest, args.panel_sha, kind,
                                 range(pilot.window_count(kind) // pilot.SHARD), exact=True, before_read=guard)
    panel_keys, rows = pilot.validate_window(packets, kind, MODEL_SHA)
    if excluded != panel_keys:
        raise ValueError("W64 panel differs from the training exclusion")
    metrics = pilot.evaluate_head(trunk, head, rows, before_row=guard)
    metrics["passed"] = (metrics["admitted"] >= MIN_CALLS
                         and metrics["mean_positive_w64_regret"] <= REGRET_CEILING)
    report = dict(metrics, schema=REPORT_SCHEMA, invalid=0, model_sha=trunk.package_sha256,
                head_sha256=args.head_sha, teacher_sha256=MODEL_SHA, rt6_terminal_sha256=terminals,
                panel_window=pilot.WINDOWS[kind][0], panel_manifest_sha256=args.panel_sha,
                panel_deal_keys_sha256=key_digest, regret_ceiling=REGRET_CEILING)
    if historical is not None:
        report["r55_checkpoint_sha256"] = historical
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("package", "head", "excluded-keys", "panel-dir", "panel-manifest", "report"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("package-sha", "head-sha", "panel-sha"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--hold", type=Path, action="append", required=True)
    args = parser.parse_args(argv)
    if args.report.exists() or args.report.is_symlink():
        parser.error("joint panel report already exists")

    def guard():
        if any(path.exists() or path.is_symlink() for path in args.hold):
            raise ValueError("HOLD on joint declare panel")

    report = measure(args, guard)
    guard()
    publish_exclusive_bytes(args.report, (json.dumps(report, allow_nan=False) + "\n").encode())
    return 0 if report["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
