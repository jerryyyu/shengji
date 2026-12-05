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
    head = load_head(args.head, args.head_sha, trunk)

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


def load_head(path, digest, trunk):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_HEAD_BYTES:
        raise ValueError("expected a bounded joint head export")
    with path.open("rb") as stream:
        raw = stream.read(MAX_HEAD_BYTES + 1)
    if len(raw) > MAX_HEAD_BYTES or sha256(raw).hexdigest() != digest:
        raise ValueError("joint declaration head digest differs")
    head = DeclareHead.from_payload(json.loads(raw))
    config = trunk.config["trunk"]
    if (head.model_sha != trunk.package_sha256 or head.second_bias is None
            or head.hidden_bias.size != head.second_bias.size
            or head.center.size != int(config["x_hidden"]) + 3 * int(config["d"]) + 17):
        raise ValueError("joint declaration head does not match the exported trunk")
    return head


def load_qualified(evidence, package, head_path):
    if not isinstance(evidence, dict):
        raise ValueError("expected a joint W64 report")
    kind = pilot.SUCCESSOR_PANEL
    window, _, _, keys_sha = pilot.WINDOWS[kind]
    admitted, agreement = evidence.get("admitted"), evidence.get("agreement")
    regret = evidence.get("mean_positive_w64_regret")
    if (evidence.get("schema") != REPORT_SCHEMA or evidence.get("passed") is not True
            or evidence.get("invalid") != 0 or evidence.get("teacher_sha256") != MODEL_SHA
            or evidence.get("panel_window") != window or evidence.get("panel_deal_keys_sha256") != keys_sha
            or type(admitted) is not int or admitted < MIN_CALLS
            or type(agreement) not in (float, int) or not 0 <= agreement <= 1
            or type(regret) not in (float, int) or not 0 <= regret <= REGRET_CEILING
            or evidence.get("regret_ceiling") != REGRET_CEILING):
        raise ValueError("joint candidate requires a passing reserved W64 report")
    for key in ("model_sha", "head_sha256", "panel_manifest_sha256"):
        if not isinstance(evidence.get(key), str) or not re.fullmatch("[0-9a-f]{64}", evidence[key]):
            raise ValueError("joint candidate report lacks exact artifact pins")
    trunk = load_unified_numpy(package, sha256=evidence["model_sha"])
    lineage = trunk.metadata.get("declare") or {}
    if (lineage.get("teacher_sha256") != MODEL_SHA or not lineage.get("terminal_sha256")
            or lineage["terminal_sha256"] != evidence.get("rt6_terminal_sha256")):
        raise ValueError("joint candidate report and package lineage differ")
    return trunk, load_head(head_path, evidence["head_sha256"], trunk)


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
