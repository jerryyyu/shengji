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
from .denoised_fit import MIN_CALLS, REGRET_CEILING
from .distill_student import DeclareHead
from .scale_teacher import MODEL_SHA
from .teacher_repeatability import iter_sealed_shards

REPORT_SCHEMA = "rt6-joint-declare-panel-v1"
MAX_HEAD_BYTES = 8 << 20


def measure(args, guard):
    guard()
    trunk = load_unified_numpy(args.package, sha256=args.package_sha)
    lineage = trunk.metadata.get("declare")
    if not isinstance(lineage, dict) or lineage.get("teacher_sha256") != MODEL_SHA:
        raise ValueError("package lacks the joint RT6 label lineage for this teacher")
    terminals = lineage.get("terminal_sha256")
    if (not isinstance(terminals, list) or not terminals
            or any(not isinstance(pin, str) or not re.fullmatch("[0-9a-f]{64}", pin) for pin in terminals)
            or len(set(terminals)) != len(terminals)):
        raise ValueError("invalid joint RT6 label terminal pins")
    kind = pilot.SUCCESSOR_PANEL
    excluded = read_excluded_keys(args.excluded_keys, lineage.get("excluded_keys_sha256"))
    key_digest = pilot.validate_keys(excluded, kind)
    if args.head.is_symlink() or not args.head.is_file() or args.head.stat().st_size > MAX_HEAD_BYTES:
        raise ValueError("expected a bounded joint head export")
    raw = args.head.read_bytes()
    if sha256(raw).hexdigest() != args.head_sha:
        raise ValueError("joint declaration head digest differs")
    head = DeclareHead.from_payload(json.loads(raw))
    config = trunk.config["trunk"]
    if (head.model_sha != trunk.package_sha256 or head.second_bias is None
            or head.hidden_bias.size != head.second_bias.size
            or head.center.size != int(config["x_hidden"]) + 3 * int(config["d"]) + 17):
        raise ValueError("joint declaration head does not match the exported trunk")

    packets = iter_sealed_shards(args.panel_dir, args.panel_manifest, args.panel_sha, kind,
                                 range(pilot.window_count(kind) // pilot.SHARD), exact=True, before_read=guard)
    panel_keys, rows = pilot.validate_window(packets, kind, MODEL_SHA)
    if excluded != panel_keys:
        raise ValueError("W64 panel differs from the training exclusion")
    metrics = pilot.evaluate_head(trunk, head, rows, before_row=guard)
    metrics["passed"] = (metrics["admitted"] >= MIN_CALLS
                         and metrics["mean_positive_w64_regret"] <= REGRET_CEILING)
    return dict(metrics, schema=REPORT_SCHEMA, invalid=0, model_sha=trunk.package_sha256,
                head_sha256=args.head_sha, teacher_sha256=MODEL_SHA, rt6_terminal_sha256=terminals,
                panel_window=pilot.WINDOWS[kind][0], panel_manifest_sha256=args.panel_sha,
                panel_deal_keys_sha256=key_digest, regret_ceiling=REGRET_CEILING)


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
