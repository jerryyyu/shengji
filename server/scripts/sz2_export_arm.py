"""Export and check the selected checkpoint of one SZ2 arm."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys

from sz2_cache_arm import FLEET, JOINT, RECIPE, RECIPE_SHA, arm_inputs
from sz2_export_parity import TOLERANCE

POLISH = FLEET / "codex-sz2-polish-v1"
EXPORT = FLEET / "codex-sz2-export-v1"
PARITY_SCRIPT = Path(__file__).resolve().with_name("sz2_export_parity.py")
PARITY_DATA = FLEET / "cloud-archive/codex-20261106/root/codex-g2-belief-cloud-v1/partitions/part-00of32"
PARITY_ROWS = 124
PARITY_REQUEST = 150
TEMPERATURE = 1.0189738579997958


def file_sha(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def selected_checkpoint(polish, checkpoint, joint_sha, *, epochs=2, double_readout_width=False):
    status = (polish / "status.log").read_text().splitlines()
    done = re.fullmatch(r"\S+ POLISH DONE best_epoch=([0-9]+) calib .+ sha256=([0-9a-f]{64})",
                        status[-1]) if status else None
    if not done or int(done[1]) > epochs:
        raise ValueError("missing polish terminal")
    epoch = int(done[1])
    selected = polish / "selected.pt"
    use_best = epoch > 0 or double_readout_width
    winner = polish / "best.pt" if use_best else checkpoint
    if double_readout_width and (winner.is_symlink() or not winner.is_file()):
        raise ValueError("expected a regular double-width polish winner")
    if selected.is_symlink() or not selected.is_file() or not selected.samefile(winner):
        raise ValueError("selected checkpoint does not match the polish winner")
    expected = done[2] if use_best else joint_sha
    if use_best and file_sha(selected) != expected:
        raise ValueError("selected checkpoint differs from the polish terminal")
    if double_readout_width:
        from shengji.train.unified_readout import load_checkpoint

        starts = [line for line in status if " POLISH START " in line]
        if len(starts) != 1 or f" ckpt={joint_sha} " not in starts[0]:
            raise ValueError("wide polish started from a different joint checkpoint")
        original, _ = load_checkpoint(checkpoint)
        wide, saved = load_checkpoint(selected)
        if (saved["run"]["polish"].get("double_readout_width") is not True
                or saved["calib"]["polish_epoch"] != epoch
                or wide.config["readout"]["width"] != 2 * original.config["readout"]["width"]):
            raise ValueError("selected checkpoint does not match the requested double-width polish")
    return selected, expected, epoch


def check_parity(report, package_sha, rows, *, root_heads=False):
    if (not isinstance(report, dict) or report.get("parity") != "OK"
            or report.get("package") != package_sha
            or type(report.get("rows")) is not int or report["rows"] != rows):
        raise ValueError("parity does not identify the exported package and full sample")
    metrics = report.get("max_abs_diff")
    heads = {"belief", "value", "reply"}
    if root_heads:
        heads.update(("outcome", "policy"))
    if (not isinstance(metrics, dict) or set(metrics) != heads
            or any(type(delta) not in (int, float) or not math.isfinite(delta)
                   or not 0 <= delta < TOLERANCE for delta in metrics.values())):
        raise ValueError("parity errors exceed tolerance or are missing")


def export_arm(joint, arm, polish_root, output, recipe_path, recipe_sha,
               parity_data, parity_rows, *, double_readout_width=False):
    checkpoint, identity, _ = arm_inputs(joint, arm, polish_root, recipe_path, recipe_sha)
    selected, selected_sha, epoch = selected_checkpoint(
        identity, checkpoint, identity.name.split("-", 1)[0], double_readout_width=double_readout_width)
    return export_selected(selected, selected_sha, epoch, output / arm / identity.name,
                           f"SZ2 {arm}", parity_data, parity_rows)


def export_selected(selected, selected_sha, epoch, out, note, parity_data, parity_rows, *, root_heads=False,
                    store_manifest_sha256=None):
    from shengji.ai import unified_readout_numpy as rn
    from shengji.train import unified_readout

    if not parity_data.is_dir():
        raise ValueError("missing parity data")

    out.mkdir(parents=True, exist_ok=False)
    package = out / "cand.npz"
    rc = unified_readout.main(["export", "--ckpt", str(selected), "--out", str(package),
                               "--temperature", str(TEMPERATURE), "--note", note])
    if rc:
        return rc
    model = rn.load_unified_readout_numpy(package)
    if model.metadata.get("source_checkpoint_sha256") != selected_sha:
        raise ValueError("export package differs from the selected checkpoint")
    belief_sha = rn.belief_package(model, out / "cand-belief.npz")
    env = {**os.environ, "OMP_NUM_THREADS": "2"}
    command = [sys.executable, "-B", str(PARITY_SCRIPT), str(selected), str(package),
               str(parity_data), str(PARITY_REQUEST)]
    if root_heads:
        command.append("--root-heads")
    if store_manifest_sha256 is not None:
        command.extend(("--store-manifest-sha256", store_manifest_sha256))
    with (out / "parity.err").open("wb") as stderr:
        result = subprocess.run(command,
                                cwd=out, env=env, check=True, stdout=subprocess.PIPE, stderr=stderr,
                                timeout=600)
    parity = json.loads(result.stdout)
    check_parity(parity, model.package_sha256, parity_rows, root_heads=root_heads)
    parity.update(belief_sha256=belief_sha, selected_checkpoint_sha256=selected_sha, best_epoch=epoch)
    pending = out / "parity.json.tmp"
    pending.write_text(json.dumps(parity, allow_nan=False) + "\n")
    os.replace(pending, out / "parity.json")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arm", choices=("S", "M"))
    parser.add_argument("--double-readout-width", action="store_true")
    args = parser.parse_args()
    try:
        return export_arm(JOINT, args.arm, POLISH, EXPORT, RECIPE, RECIPE_SHA,
                          PARITY_DATA, PARITY_ROWS, double_readout_width=args.double_readout_width)
    except (ValueError, KeyError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"export refused: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
