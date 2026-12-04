"""Export the matched fit's selection or verify its packages for the paired screen."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

import torch

if __package__:
    from . import heldout_loss, r55_fit_inputs
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import heldout_loss
    import r55_fit_inputs

from sz2_duel_exports import verified_pair
from sz2_export_arm import PARITY_DATA, PARITY_ROWS, TEMPERATURE, export_selected


def _checked_selection(root, arm, r55_inputs_sha256, fit_settings_sha256, init_sha256,
                       baseline_sha256=None, *, source_root=None, initializer_path=None, arm_a_only=False, arm_b_only=False,
                       heldout_source_root=None):
    if arm not in ("A", "B"):
        raise ValueError(f"unknown matched fit arm {arm!r}")
    r55_fit_inputs.require_bound_fit(root, r55_inputs_sha256)
    selected = root / arm / "polish" / "selected.pt"
    source_fit = None if source_root is None else source_root / arm
    if source_fit is None:
        _, saved, selected_sha, epoch = heldout_loss.load_matched_candidate(selected, fit_settings_sha256, init_sha256)
    else:
        _, saved, selected_sha, epoch = heldout_loss.load_matched_candidate(
            selected, fit_settings_sha256, init_sha256, source_fit=source_fit,
        )
    if baseline_sha256 is not None:
        selection = heldout_loss.selection_identity(selected, selected_sha, epoch, fit_settings_sha256, init_sha256)
        report_selected = (None if heldout_source_root is None
                           else heldout_source_root / arm / "polish" / selected.name)
        heldout_loss.require_passing_report(root, arm, selection, r55_inputs_sha256, baseline_sha256,
                                            arm_a_only=arm_a_only, arm_b_only=arm_b_only,
                                            report_selected=report_selected)
    initializer = Path(saved["run"]["init_readout_ckpt"]) if initializer_path is None else initializer_path
    if initializer.is_symlink() or not initializer.is_file():
        raise ValueError("expected a regular fit initializer")
    with initializer.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != init_sha256:
            raise ValueError("initializer differs from the pinned fit initializer")
        stream.seek(0)
        metadata = torch.load(stream, weights_only=True, map_location="meta").get("initialization", {})
    if metadata.get("belief_temperature") != TEMPERATURE:
        raise ValueError("export temperature differs from the fitted R55 initializer")
    return selected, selected_sha, epoch


def verified_duel_env(root, arm, r55_inputs_sha256, fit_settings_sha256, init_sha256,
                      baseline_sha256, *, source_root=None, initializer_path=None, arm_a_only=False, arm_b_only=False,
                      heldout_source_root=None):
    """Return the two eligible serving package pins and their paths."""
    if not baseline_sha256:
        raise ValueError("a paired duel requires the matched baseline pin")
    root = root.resolve()
    _, selected_sha, epoch = _checked_selection(
        root, arm, r55_inputs_sha256, fit_settings_sha256, init_sha256, baseline_sha256,
        source_root=source_root, initializer_path=initializer_path, arm_a_only=arm_a_only,
        arm_b_only=arm_b_only, heldout_source_root=heldout_source_root,
    )
    unified, unified_sha, belief, belief_sha = verified_pair(
        root / arm / "export", selected_sha, epoch, f"RT5-{arm}", PARITY_ROWS, root_heads=True,
    )
    return dict(SHENGJI_PV_UNIFIED_CKPT=unified, SHENGJI_PV_UNIFIED_SHA256=unified_sha,
                SHENGJI_PV_BELIEF_CKPT=belief, SHENGJI_PV_BELIEF_SHA256=belief_sha)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-root", required=True, type=Path)
    parser.add_argument("--arm", required=True, choices=("A", "B"))
    parser.add_argument("--r55-inputs-sha256", required=True)
    parser.add_argument("--fit-settings-sha256", required=True)
    parser.add_argument("--init-sha256", required=True)
    parser.add_argument("--source-root", type=Path, help="original arm root recorded on another host")
    parser.add_argument("--heldout-source-root", type=Path, help="fit root recorded in the held-out report")
    parser.add_argument("--initializer-path", type=Path, help="local byte-matched initializer checkpoint")
    parser.add_argument("--parity-store-manifest-sha256", help="pin for a local sidecar-only parity store")
    parser.add_argument("--arm-a-only", action="store_true", help="require a passing matched A-only report")
    parser.add_argument("--arm-b-only", action="store_true", help="require a passing matched B-only report")
    parser.add_argument("--duel-words", action="store_true")
    parser.add_argument("--baseline-sha256", help="pinned RT4 checkpoint used in the held-out comparison")
    args = parser.parse_args(argv)
    if args.duel_words and not args.baseline_sha256:
        parser.error("--duel-words requires --baseline-sha256")

    if args.arm_a_only and args.arm != "A":
        parser.error("--arm-a-only requires arm A")
    if args.arm_b_only and args.arm != "B":
        parser.error("--arm-b-only requires arm B")
    root = args.out_root.resolve()
    identity = (root, args.arm, args.r55_inputs_sha256, args.fit_settings_sha256, args.init_sha256)
    if not args.duel_words:
        selected, selected_sha, epoch = _checked_selection(
            *identity, source_root=args.source_root, initializer_path=args.initializer_path,
        )
        options = {} if args.parity_store_manifest_sha256 is None else {
            "store_manifest_sha256": args.parity_store_manifest_sha256,
        }
        return export_selected(selected, selected_sha, epoch, root / args.arm / "export", f"RT5-{args.arm}",
                               PARITY_DATA, PARITY_ROWS, root_heads=True, **options)
    env = verified_duel_env(*identity, args.baseline_sha256, source_root=args.source_root,
                            initializer_path=args.initializer_path, arm_a_only=args.arm_a_only, arm_b_only=args.arm_b_only,
                            heldout_source_root=args.heldout_source_root)
    words = [f"{key}={value}" for key, value in env.items()]
    if any("," in word for word in words):
        raise ValueError("export path cannot be represented by the duel adapter")
    print(json.dumps(words))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
