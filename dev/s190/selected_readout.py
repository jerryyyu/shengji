"""Score S190's selected polish checkpoints on reserved RT5 holdouts.

Run as python -m dev.s190.selected_readout from the checkout root. The scratch
root holds baseline/, wide/ and end-only/ outputs from the same fitted RT5 model
and cache. Outcome and feature payloads are opened only after the selected
artifacts and holdout pins agree.
"""

import argparse
import hashlib
import io
import json
from pathlib import Path
import re

import torch

from dev.s175 import heldout_loss as held
from dev.s175 import post_fit, reply_recall
from shengji.train import belief_seq as bs
from shengji.train import unified_readout as ur
from shengji.train import unified_seq as us


VARIANTS = {"baseline": (False, False), "wide": (True, False), "end-only": (False, True)}


COMBO_VARIANTS = {"baseline": VARIANTS["baseline"], "combo": (True, True)}
SEALED_BASELINE = "a293937cb30147e50ef8bae9c4a4590383d5b00124980e43b36f3cb63ee4c046"


def _metadata(path):
    if path.resolve() != path or not path.is_file() or path.stat().st_size > 2_000_000:
        raise ValueError(f"{path}: expected bounded canonical metadata")
    return path.read_bytes()


def _child_receipt(path):
    tail_bytes = 8192
    if path.resolve() != path or not path.is_file():
        raise ValueError(f"{path}: expected canonical child metadata")
    with path.open("rb") as stream:
        size = stream.seek(0, 2)
        if not 0 < size <= 16_000_000:
            raise ValueError(f"{path}: child receipt is empty or above its size cap")
        start = max(0, size - tail_bytes)
        stream.seek(start)
        tail = stream.read(tail_bytes).rstrip(b"\r\n")
    line_start = tail.rfind(b"\n")
    if start and line_start < 0:
        raise ValueError(f"{path}: final child record exceeds the tail limit")
    return json.loads(tail[line_start + 1:])


def _successful_attempt(events, launcher_sha):
    starts = [index for index, event in enumerate(events) if event.startswith("ARMS START ")]
    if not starts or not re.fullmatch(
            rf"ARMS START self={re.escape(launcher_sha)} pid=[1-9][0-9]*", events[starts[-1]]):
        raise ValueError("S190 combo lacks a matching final supervisor start")
    dispatch = ("ARM START ", "child combo ", "ARM DONE-WITNESS ", "ARMS DONE-WITNESS ")
    refusal = ("ARMS ABORT ", "CHAIN END: ")
    for start, stop in zip(starts, starts[1:]):
        earlier = events[start + 1:stop]
        if earlier and re.fullmatch(r"ARMS EXIT rc=[0-9]+", earlier[-1]):
            earlier = earlier[:-1]
        if earlier and earlier[-1].startswith("Darkbloom RESUMED: "):
            earlier = earlier[:-1]
        if (not earlier or not earlier[-1].startswith(refusal)
                or any(event.startswith(dispatch) for event in earlier)):
            raise ValueError("S190 combo earlier attempt was not a pre-dispatch refusal")
    if starts[0] != 0:
        raise ValueError("S190 combo status has unbound events before its first start")
    return events[starts[-1] + 1:]


def _combo_pins(lane, scratch, launcher_sha, fit_sha):
    if hashlib.sha256(_metadata(lane / "arms.r5.sh")).hexdigest() != launcher_sha:
        raise ValueError("S190 combo supervisor differs from the reviewed digest")
    status = _metadata(lane / "arms.r5.status").decode().splitlines()
    events = [line.partition(" ")[2] for line in status]
    events = _successful_attempt(events, launcher_sha)
    finish = "ARMS DONE-WITNESS all=combo"
    if (events.count(finish) != 1 or events[-1:] != ["ARMS EXIT rc=0"]
            or any(event.startswith("ARMS EXIT ") for event in events[:-1])):
        raise ValueError("S190 combo lacks the exact successful terminal")
    end = events.index(finish)
    if not any(event.startswith("Darkbloom RESUMED: ") for event in events[end + 1:-1]):
        raise ValueError("S190 combo lacks the ordered completion and restoration")
    completed = events[:end]
    if completed.count(f"sealed baseline selected={SEALED_BASELINE}") != 1:
        raise ValueError("S190 combo did not bind the sealed baseline")
    witnesses = [event for event in completed if event.startswith("ARM DONE-WITNESS ")]
    if len(witnesses) != 1 or not re.fullmatch(
            r"ARM DONE-WITNESS variant=combo selected=[0-9a-f]{64}", witnesses[0]):
        raise ValueError("S190 combo lacks one selected-checkpoint witness")
    combo_sha = witnesses[0].rsplit("=", 1)[1]
    receipt = _child_receipt(scratch / "combo.child.json")
    if (receipt["variant"], receipt["fit_sha256"], receipt["selected_sha256"]) != ("combo", fit_sha, combo_sha):
        raise ValueError("S190 combo child receipt differs from its reservation or witness")
    return {"baseline": SEALED_BASELINE, "combo": combo_sha}


def _checkpoint_bytes(path, expected_sha):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"{path}: expected a local checkpoint")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_sha:
        raise ValueError(f"{path}: checkpoint differs from the reserved digest")
    return raw


def _selected(directory, fit, recipe, fit_sha, fit_width, selected_sha, *, wide, end_only):
    epoch, terminal_sha = held._polish_selection(directory / "selected.pt", fit_sha)
    selected = directory / "selected.pt"
    use_polished_weights = bool(epoch or wide)
    if selected_sha != (terminal_sha if use_polished_weights else fit_sha):
        raise ValueError(f"{directory}: reserved checkpoint is not the terminal selection")

    selected_raw = _checkpoint_bytes(selected, selected_sha)
    model, saved = ur.load_checkpoint(io.BytesIO(selected_raw))
    if not use_polished_weights:
        # At narrow epoch zero the fit weights win. The separate best file
        # still records which polish objective competed for that selection.
        winner_raw = _checkpoint_bytes(directory / "best.pt", terminal_sha)
        saved = torch.load(io.BytesIO(winner_raw), weights_only=True, map_location="meta")

    run = saved.get("run") or {}
    settings = run.get("polish") or {}
    if (saved.get("schema") != ur.CKPT_SCHEMA
            or {k: v for k, v in run.items() if k != "polish"} != recipe
            or (saved.get("calib") or {}).get("polish_epoch") != epoch
            or settings.get("double_readout_width", False) is not wide
            or settings.get("end_of_trick_value_only", False) is not end_only
            or model.config["readout"]["width"] != fit_width * (2 if wide else 1)
            or Path(settings["ckpt"]).resolve() != fit
            or Path(settings["cache"]).resolve() != fit.parent / "cache"
            or Path(settings["out"]).resolve() != directory
            or settings.get("epochs") != post_fit.POLISH_EPOCHS):
        raise ValueError(f"{directory}: polish settings or width differ from the reserved variant")
    progress = directory / ur.POLISH_CHECKPOINT
    if progress.is_symlink() or not progress.is_file():
        raise ValueError(f"{directory}: expected completed resumable polish metadata")
    state = torch.load(progress, weights_only=True, map_location="meta", mmap=True)
    identity = state["identity"]
    if (state["epoch"] != post_fit.POLISH_EPOCHS
            or state["best"]["epoch"] != epoch
            or identity["checkpoint_sha256"] != fit_sha
            or identity["settings"] != settings):
        raise ValueError(f"{directory}: final epoch state differs from the polish selection")
    ignored = {"out", "double_readout_width", "end_of_trick_value_only"}
    common_settings = {k: v for k, v in settings.items() if k not in ignored}
    return model, saved, (common_settings, identity["cache"]), epoch


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fit", "--fit-b", type=Path, required=True)
    parser.add_argument("--fit-sha256", required=True)
    parser.add_argument("--fit-settings-sha256", required=True)
    parser.add_argument("--init-sha256", required=True)
    parser.add_argument("--scratch", type=Path, required=True)
    for name in VARIANTS:
        parser.add_argument(f"--{name}-sha256")
    parser.add_argument("--combo-lane", type=Path)
    parser.add_argument("--combo-supervisor-sha256")
    parser.add_argument("--holdout", action="append", nargs=4, required=True,
                        metavar=("LEG_ROOT", "EXTRACT_SHA256", "HISTORY_SHA256", "STORE_SHA256"))
    parser.add_argument("--max-rows", type=int, required=True)
    parser.add_argument("--reply-cap", type=int, required=True)
    parser.add_argument("--rounds-per-batch", type=int, default=16)
    parser.add_argument("--threads", type=int, default=1)
    args = parser.parse_args(argv)
    if min(args.max_rows, args.rounds_per_batch, args.threads) < 1 or args.reply_cap < reply_recall.TOP_K:
        parser.error("expected positive row, batch and thread limits and a reply cap of at least four")

    fit_root, scratch = (path.resolve(strict=True) for path in (args.fit, args.scratch))
    if fit_root.name not in ("A", "B") or post_fit.overlapping_directories(fit_root.parent, scratch):
        raise ValueError("expected an RT5 A or B fit and separate S190 scratch root")

    supplied = {name: getattr(args, name.replace("-", "_") + "_sha256") for name in VARIANTS}
    if args.combo_lane is not None or args.combo_supervisor_sha256 is not None:
        if (args.combo_lane is None or args.combo_supervisor_sha256 is None or any(supplied.values())):
            parser.error("combo requires its lane and supervisor SHA, without manual selected pins")
        variants = COMBO_VARIANTS
        selected_pins = _combo_pins(args.combo_lane, scratch, args.combo_supervisor_sha256, args.fit_sha256)
    else:
        if not all(supplied.values()):
            parser.error("baseline, wide and end-only selected pins are required")
        variants, selected_pins = VARIANTS, supplied

    sealed, pins = {}, {}
    for root, labels, history, store in args.holdout:
        root = Path(root).resolve(strict=True)
        if (str(root / "store") in pins
                or any(post_fit.overlapping_directories(root, path) for path in (fit_root.parent, scratch))):
            raise ValueError("held-out legs must be distinct and outside fit and scratch roots")
        sealed[str(root / "rt4-extract")] = {
            "rt4-extract/manifest.json": labels, "rt4-extract/hist/manifest.json": history,
        }
        pins[str(root / "store")] = store
    roots = [Path(root) for root in sealed]

    torch.set_num_threads(args.threads)
    fit, recipe, fit_sha = post_fit.fit_inputs(fit_root, args.fit_settings_sha256, args.init_sha256)
    if fit_sha != args.fit_sha256:
        raise ValueError("fit differs from its reserved checkpoint")
    fit_meta = torch.load(fit, weights_only=True, map_location="meta", mmap=True)
    fit_width = fit_meta["config"]["readout"]["width"]
    models, digests, epochs = {}, {}, {}
    common = None
    for name, (wide, end_only) in variants.items():
        directory = scratch / name
        if directory.is_symlink() or not directory.is_dir():
            raise ValueError(f"{directory}: expected a local polish directory")
        sha = selected_pins[name]
        model, saved, settings, epoch = _selected(directory, fit, recipe, fit_sha, fit_width, sha,
                                                   wide=wide, end_only=end_only)
        if common is not None and common != settings:
            raise ValueError("S190 arms disagree on the shared cache or matched polish settings")
        common = settings
        held._check_exposure(directory / "selected.pt", saved, roots)
        models[name], digests[name], epochs[name] = model, sha, epoch

    index = held._SealedOutcomeIndex([], pins, sidecar_only=True)
    entries, coverage = held._entries(list(sealed), sealed=sealed, index=index)
    if sum(entry["rows"] for entry in entries) > args.max_rows:
        raise ValueError("held-out extract exceeds the reserved row cap")
    verified = bs._Verified()
    parts = (us.load_unified_part(entry, verified, index) for entry in entries)
    comparison = reply_recall.compare(models.pop("baseline"), models, parts, reply_cap=args.reply_cap,
                                      rounds_per_batch=args.rounds_per_batch, score_end_value=True)
    cache_sha = hashlib.sha256(json.dumps(common[1], sort_keys=True).encode()).hexdigest()
    report = dict(schema="shengji-s190-selected-readout-v1", status="DIAGNOSTIC", cluster_unit="deal",
                  fit_sha256=fit_sha, cache_identity_sha256=cache_sha, checkpoint_sha256=digests,
                  selected_epochs=epochs, rows_by_extract=coverage,
                  holdout_manifests=sealed, outcome_manifest_sha256=pins,
                  external_exposure_clearance_required=True, **comparison)
    print(json.dumps(report, allow_nan=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
