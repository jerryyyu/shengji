"""Export the matched fit's selection or verify its packages for the paired screen."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

import torch

from shengji import releases
from shengji.ai.unified_readout_numpy import load_unified_readout_numpy

if __package__:
    from . import heldout_loss, r55_fit_inputs
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import heldout_loss
    import r55_fit_inputs

from sz2_duel_exports import verified_pair
from sz2_export_arm import PARITY_DATA, PARITY_REQUEST, PARITY_ROWS, TEMPERATURE, export_selected

RT6_WAIVER_AUTHORITY = "https://github.com/jerryyyu/shengji/issues/2202#issuecomment-7572127381"
RT6_WAIVER_WINDOW = "rt6-r56-screen-3010000000"
RT6_CONFIRM_WINDOW = "rt6-r56-confirm-3010010000"
RT6_CONFIRM_AUTHORITY = "https://github.com/jerryyyu/shengji/issues/2202#issuecomment-7586644130"
RT6_WAIVER_REPORT_SHA = "194567b8771871c967c9ea4cd1327061b2d5b30cd5bcb31cc57e53b4b74b82d2"
RT6_WAIVER_SELECTED_SHA = "b9fc1037e7e70e19451e18f9b5ce8734ffa327bca0803624d24dba2470fb16fd"


def _checked_selection(root, arm, r55_inputs_sha256, fit_settings_sha256, init_sha256,
                       baseline_sha256=None, *, source_root=None, initializer_path=None, arm_a_only=False, arm_b_only=False,
                       heldout_source_root=None, r56_initializer_package: Path | None = None,
                       rt6_screen_waiver: str | None = None, confirmation: bool = False):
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
    waiver_sha = None
    if rt6_screen_waiver is not None:
        scope = (rt6_screen_waiver, arm, arm_a_only, arm_b_only, selected_sha, epoch)
        if (scope != (waiver_identity(confirmation=confirmation)["window"], "A", True, False, RT6_WAIVER_SELECTED_SHA, 0)
                or r56_initializer_package is None or baseline_sha256 is None):
            raise ValueError("waiver is limited to the named RT6 A stage and checkpoint")
        waiver_sha = RT6_WAIVER_REPORT_SHA
    if baseline_sha256 is not None:
        selection = heldout_loss.selection_identity(selected, selected_sha, epoch, fit_settings_sha256, init_sha256)
        report_selected = (None if heldout_source_root is None
                           else heldout_source_root / arm / "polish" / selected.name)
        heldout_loss.require_passing_report(root, arm, selection, r55_inputs_sha256, baseline_sha256,
                                            arm_a_only=arm_a_only, arm_b_only=arm_b_only,
                                            report_selected=report_selected, waived_report_sha256=waiver_sha)
    initializer = Path(saved["run"]["init_readout_ckpt"]) if initializer_path is None else initializer_path
    _check_initializer(initializer, init_sha256, r56_initializer_package)
    return selected, selected_sha, epoch


def _check_initializer(initializer: Path, init_sha256: str, r56_initializer_package: Path | None) -> None:
    if initializer.is_symlink() or not initializer.is_file():
        raise ValueError("expected a regular fit initializer")
    with initializer.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != init_sha256:
            raise ValueError("initializer differs from the pinned fit initializer")
        stream.seek(0)
        metadata = torch.load(stream, weights_only=True, map_location="meta").get("initialization", {})
    recorded_temperature = metadata.get("belief_temperature")
    if r56_initializer_package is not None:
        pin = releases.load(56)["env"]["SHENGJI_PV_UNIFIED_SHA256"]
        package = load_unified_readout_numpy(r56_initializer_package, sha256=pin)
        if package.metadata.get("source_checkpoint_sha256") != init_sha256:
            raise ValueError("R56 package was exported from a different initializer")
        served_temperature = package.metadata.get("temperature")
        if recorded_temperature is not None and recorded_temperature != served_temperature:
            raise ValueError("R56 package and initializer temperatures differ")
        recorded_temperature = served_temperature
    if recorded_temperature != TEMPERATURE:
        raise ValueError("export temperature differs from the fitted initializer")


def verified_duel_env(root, arm, r55_inputs_sha256, fit_settings_sha256, init_sha256,
                      baseline_sha256, *, source_root=None, initializer_path=None, arm_a_only=False, arm_b_only=False,
                      heldout_source_root=None, r56_initializer_package: Path | None = None,
                      rt6_screen_waiver: str | None = None, confirmation: bool = False):
    """Return the two eligible serving package pins and their paths."""
    if not baseline_sha256:
        raise ValueError("a paired duel requires the matched baseline pin")
    root = root.resolve()
    _, selected_sha, epoch = _checked_selection(
        root, arm, r55_inputs_sha256, fit_settings_sha256, init_sha256, baseline_sha256,
        source_root=source_root, initializer_path=initializer_path, arm_a_only=arm_a_only,
        arm_b_only=arm_b_only, heldout_source_root=heldout_source_root,
        r56_initializer_package=r56_initializer_package, rt6_screen_waiver=rt6_screen_waiver, confirmation=confirmation,
    )
    note = _export_note(arm, r56_initializer_package)
    unified, unified_sha, belief, belief_sha = verified_pair(
        root / arm / "export", selected_sha, epoch, note, _parity_rows(r56_initializer_package), root_heads=True,
    )
    return dict(SHENGJI_PV_UNIFIED_CKPT=unified, SHENGJI_PV_UNIFIED_SHA256=unified_sha,
                SHENGJI_PV_BELIEF_CKPT=belief, SHENGJI_PV_BELIEF_SHA256=belief_sha)


def _export_note(arm: str, r56_initializer_package: Path | None) -> str:
    return f"RT6-{arm}" if r56_initializer_package is not None else f"RT5-{arm}"


def _parity_rows(r56_initializer_package: Path | None) -> int:
    return PARITY_REQUEST if r56_initializer_package is not None else PARITY_ROWS


def _parity_data(path: Path, manifests: list[str], store_sha256: str) -> Path:
    if path.resolve(strict=True) != path.absolute() or not path.is_dir():
        raise ValueError("expected a canonical RT6 parity extract")
    manifest, extract_sha = r55_fit_inputs._read(path / "manifest.json")
    _, history_sha = r55_fit_inputs._read(path / "hist/manifest.json")
    if [extract_sha, history_sha] != manifests:
        raise ValueError("RT6 parity manifest differs")
    stores = manifest.get("stores")
    if not isinstance(stores, list) or len(stores) != 1:
        raise ValueError("RT6 parity extract requires one local outcome store")
    store = Path(stores[0])
    if not store.is_absolute() or store.resolve(strict=True) != store:
        raise ValueError("expected a canonical RT6 parity outcome store")
    _, actual = r55_fit_inputs._read(store / "manifest.json")
    if actual != store_sha256:
        raise ValueError("RT6 parity outcome manifest differs")
    return path


def _export(args: argparse.Namespace, identity: tuple[Path, str, str, str, str],
            parser: argparse.ArgumentParser) -> int:
    local_parity = (args.parity_data, args.parity_manifest_sha256)
    if any(local_parity) and args.r56_initializer_package is None:
        parser.error("local parity inputs require an RT6 export")
    rt6_export = args.r56_initializer_package is not None
    if rt6_export and not all((*local_parity, args.parity_store_manifest_sha256)):
        parser.error("RT6 export requires pinned parity extract, history, and outcome manifest")
    parity_data = _parity_data(*local_parity, args.parity_store_manifest_sha256) if rt6_export else PARITY_DATA

    selected, selected_sha, epoch = _checked_selection(
        *identity, args.baseline_sha256 if args.rt6_screen_waiver else None,
        source_root=args.source_root, initializer_path=args.initializer_path, arm_a_only=args.arm_a_only,
        r56_initializer_package=args.r56_initializer_package, rt6_screen_waiver=args.rt6_screen_waiver,
    )
    if args.rt6_screen_waiver:
        _log_waiver()
    options = {} if args.parity_store_manifest_sha256 is None else {
        "store_manifest_sha256": args.parity_store_manifest_sha256,
    }
    note = _export_note(args.arm, args.r56_initializer_package)
    return export_selected(selected, selected_sha, epoch, identity[0] / args.arm / "export", note,
                           parity_data, _parity_rows(args.r56_initializer_package), root_heads=True, **options)


def waiver_identity(*, confirmation: bool = False) -> dict[str, str | bool]:
    authority, window = ((RT6_CONFIRM_AUTHORITY, RT6_CONFIRM_WINDOW) if confirmation
                         else (RT6_WAIVER_AUTHORITY, RT6_WAIVER_WINDOW))
    return {"authority": authority, "window": window,
            "report_sha256": RT6_WAIVER_REPORT_SHA, "offline_pass": False,
            "selected_sha256": RT6_WAIVER_SELECTED_SHA}


def _log_waiver() -> None:
    print(json.dumps(waiver_identity(), sort_keys=True), file=sys.stderr)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-root", required=True, type=Path)
    parser.add_argument("--arm", required=True, choices=("A", "B"))
    parser.add_argument("--r55-inputs-sha256", required=True)
    parser.add_argument("--fit-settings-sha256", required=True)
    parser.add_argument("--init-sha256", required=True)
    parser.add_argument("--source-root", type=Path, help="original arm root recorded on another host")
    parser.add_argument("--heldout-source-root", type=Path, help="fit root recorded in the held-out report")
    parser.add_argument("--r56-initializer-package", type=Path,
                        help="served R56 unified package exported from the fit initializer")
    parser.add_argument("--initializer-path", type=Path, help="local byte-matched initializer checkpoint")
    parser.add_argument("--parity-data", type=Path, help="pinned local RT6 parity extract")
    parser.add_argument("--parity-manifest-sha256", nargs=2, metavar=("EXTRACT", "HISTORY"),
                        help="digests of the local RT6 extract and history manifests")
    parser.add_argument("--parity-store-manifest-sha256", help="pin for a local sidecar-only parity store")
    parser.add_argument("--arm-a-only", action="store_true", help="require a passing matched A-only report")
    parser.add_argument("--arm-b-only", action="store_true", help="require a passing matched B-only report")
    parser.add_argument("--duel-words", action="store_true")
    parser.add_argument("--baseline-sha256", help="pinned checkpoint used as the held-out baseline")
    parser.add_argument("--rt6-screen-waiver", choices=(RT6_WAIVER_WINDOW,))
    args = parser.parse_args(argv)
    if args.duel_words and not args.baseline_sha256:
        parser.error("--duel-words requires --baseline-sha256")

    if args.duel_words and (args.parity_data or args.parity_manifest_sha256):
        parser.error("local parity inputs require an RT6 export")

    if args.arm_a_only and args.arm != "A":
        parser.error("--arm-a-only requires arm A")
    if args.arm_b_only and args.arm != "B":
        parser.error("--arm-b-only requires arm B")
    root = args.out_root.resolve()
    identity = (root, args.arm, args.r55_inputs_sha256, args.fit_settings_sha256, args.init_sha256)
    if not args.duel_words:
        return _export(args, identity, parser)
    env = verified_duel_env(*identity, args.baseline_sha256, source_root=args.source_root,
                            initializer_path=args.initializer_path, arm_a_only=args.arm_a_only, arm_b_only=args.arm_b_only,
                            heldout_source_root=args.heldout_source_root,
                            r56_initializer_package=args.r56_initializer_package,
                            rt6_screen_waiver=args.rt6_screen_waiver)
    if args.rt6_screen_waiver:
        _log_waiver()
    words = [f"{key}={value}" for key, value in env.items()]
    if any("," in word for word in words):
        raise ValueError("export path cannot be represented by the duel adapter")
    print(json.dumps(words))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
