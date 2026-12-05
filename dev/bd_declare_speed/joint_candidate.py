"""Load a qualified joint declaration scorer without importing training tooling."""

from hashlib import sha256
import json
import re

from shengji.ai.unified_numpy import load_unified_numpy

from .distill_student import DeclareHead
from .rt5_pair import RT5_A_SHA256

MODEL_SHA = RT5_A_SHA256["UNIFIED"]
REPORT_SCHEMA = "rt6-joint-declare-panel-v1"
MAX_HEAD_BYTES = 8 << 20
REGRET_CEILING = 0.0090
MIN_CALLS = 256
SUCCESSOR_RESERVATION = (
    "udv-successor-panel-2941430000", "screen", 2941430000,
    "a1b54f7b90be291abcf3e24cb6eb0c21bc37a2669851104451b9cccbc8b94708",
)
PACKAGE_MEMBER = "models/joint-declare.npz"
HEAD_MEMBER = "joint-declare-head.json"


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
    window, _, _, keys_sha = SUCCESSOR_RESERVATION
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
            or lineage.get("play_holdout_checked") is not True
            or lineage["terminal_sha256"] != evidence.get("rt6_terminal_sha256")
            or lineage.get("r55_checkpoint_sha256") != evidence.get("r55_checkpoint_sha256")):
        raise ValueError("joint candidate report and package lineage differ")
    return trunk, load_head(head_path, evidence["head_sha256"], trunk)
