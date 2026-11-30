"""Export the matched fit's selection or verify its packages for the paired screen."""
import argparse
import hashlib
import json
from pathlib import Path

import torch

if __package__:
    from . import heldout_loss, r55_fit_inputs
else:
    import heldout_loss
    import r55_fit_inputs

from sz2_duel_exports import verified_pair
from sz2_export_arm import PARITY_DATA, PARITY_ROWS, TEMPERATURE, export_selected


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-root", required=True, type=Path)
    parser.add_argument("--arm", required=True, choices=("A", "B"))
    parser.add_argument("--r55-inputs-sha256", required=True)
    parser.add_argument("--fit-settings-sha256", required=True)
    parser.add_argument("--init-sha256", required=True)
    parser.add_argument("--duel-words", action="store_true")
    parser.add_argument("--baseline-sha256", help="pinned RT4 checkpoint used in the held-out comparison")
    args = parser.parse_args(argv)
    if args.duel_words and not args.baseline_sha256:
        parser.error("--duel-words requires --baseline-sha256")

    root = args.out_root.resolve()
    r55_fit_inputs.require_bound_fit(root, args.r55_inputs_sha256)
    fit = root / args.arm
    selected = fit / "polish" / "selected.pt"
    _, saved, selected_sha, epoch = heldout_loss.load_matched_candidate(
        selected, args.fit_settings_sha256, args.init_sha256,
    )
    if args.duel_words:
        selection = heldout_loss.selection_identity(
            selected, selected_sha, epoch, args.fit_settings_sha256, args.init_sha256,
        )
        heldout_loss.require_passing_report(root, args.arm, selection, args.r55_inputs_sha256, args.baseline_sha256)
    initializer = Path(saved["run"]["init_readout_ckpt"])
    with initializer.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != args.init_sha256:
            raise ValueError("initializer differs from the pinned fit initializer")
        stream.seek(0)
        metadata = torch.load(stream, weights_only=True, map_location="meta").get("initialization", {})
    if metadata.get("belief_temperature") != TEMPERATURE:
        raise ValueError("export temperature differs from the fitted R55 initializer")

    out = fit / "export"
    note = f"RT5-{args.arm}"
    if not args.duel_words:
        return export_selected(selected, selected_sha, epoch, out, note,
                               PARITY_DATA, PARITY_ROWS, root_heads=True)

    unified, unified_sha, belief, belief_sha = verified_pair(
        out, selected_sha, epoch, note, PARITY_ROWS, root_heads=True,
    )
    words = [f"SHENGJI_PV_UNIFIED_CKPT={unified}", f"SHENGJI_PV_UNIFIED_SHA256={unified_sha}",
             f"SHENGJI_PV_BELIEF_CKPT={belief}", f"SHENGJI_PV_BELIEF_SHA256={belief_sha}"]
    if any("," in word for word in words):
        raise ValueError("export path cannot be represented by the duel adapter")
    print(json.dumps(words))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
