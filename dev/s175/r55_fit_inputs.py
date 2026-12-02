"""Check the sealed R55 legs and pin the manifests consumed by the matched fits."""
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

from shengji.train import belief_history, belief_labels, unified_seq


TRANCHE_SEEDS = (2675000000, 2675250000, 2675300000, 2675350000, 2675400000)
LEG_DEALS = 5000
LEG_ROUNDS = 2 * LEG_DEALS
SPLITS = ("train", "calib", "test")


def legs(fleet):
    for tranche, first_seed in enumerate(TRANCHE_SEEDS, start=1):
        for leg in range(1, 11):
            root = fleet / f"codex-r55-tranche{tranche}-leg{leg:02}-v1"
            yield root, leg, first_seed + (leg - 1) * LEG_DEALS, tranche == 5 and leg >= 9


def digest(data):
    return hashlib.sha256(data).hexdigest()


def _read(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"{path}: expected sealed input metadata")
    raw = path.read_bytes()
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError(f"{path}: expected metadata object")
    return value, digest(raw)


def _split_coverage(labels, history):
    splits = {split: {"chunks": 0, "rows": 0} for split in SPLITS}
    names = set()
    for chunk in labels["chunks"]:
        for split, entry in chunk["files"].items():
            name = entry["file"]
            if (split not in splits or Path(name).name != name or name in names
                    or entry["rows"] <= 0):
                raise ValueError("invalid or repeated label chunk")
            names.add(name)
            splits[split]["chunks"] += 1
            splits[split]["rows"] += entry["rows"]
    if names != history["files"].keys():
        raise ValueError("label/history chunk inventories differ")
    return splits


def _leg_pins(root, number, seed, outcome_index):
    store, extract = root / "store", root / "rt4-extract"
    for directory in (root, store, extract, extract / "hist"):
        if directory.is_symlink():
            raise ValueError(f"{directory}: linked leg directory")
    spec_path = root / f"leg{number:02}.json"
    witness_path = root / "extract.out"
    if root.name == "codex-r55-tranche1-leg02-v1":
        spec_path = root / "leg02.merged.json"
    elif root.name == "codex-r55-tranche1-leg09-v1":
        spec_path = root / "leg09-resume1.json"
        witness_path = root / "post1/extract.out"
        if witness_path.parent.is_symlink():
            raise ValueError(f"{witness_path.parent}: linked postprocessor directory")
    spec, spec_sha = _read(spec_path)
    witness, _ = _read(witness_path)
    terminal_pin = witness["terminal_sha256"]
    sealed = []
    for path in root.glob("store.terminal.*.json"):
        terminal, pin = _read(path)
        if pin == terminal_pin:
            sealed.append(terminal)
    if len(sealed) != 1:
        raise ValueError("extraction witness names no unique source terminal")
    terminal = sealed[0]
    if (terminal["status"] != "completed" or terminal["returncode"] != 0
            or terminal["lock_retained"] or terminal["spec_sha256"] != spec_sha
            or spec["output"] != str(store) or spec["seed"] != seed or spec["rounds"] != LEG_ROUNDS):
        raise ValueError("source terminal or specification differs from the reserved leg")

    source, source_sha = _read(store / "manifest.json")
    seal = terminal["leg_seal"]
    if (seal["manifest_sha256"] != source_sha or seal["run_id"] != source["run_id"]
            or source["schema"] != "shengji-trajectory-manifest-v1"
            or seal["seed0"] != seed or source["seed0"] != seed
            or source["seed_window"]["span"] != [seed, seed + LEG_DEALS]
            or source["clusters"] != LEG_DEALS or seal["rounds"] != LEG_ROUNDS
            or source["rounds"] != LEG_ROUNDS):
        raise ValueError("trajectory manifest differs from the sealed source")
    if Path(outcome_index.resolve(str(store), str(extract))).resolve() != store:
        raise ValueError("trainer store map redirects the sealed trajectory store")

    labels, labels_sha = _read(extract / "manifest.json")
    history, history_sha = _read(extract / "hist/manifest.json")
    if (labels["schema"] != belief_labels.SCHEMA or labels["status"] != "complete"
            or labels["excluded_clusters"] or labels["failed_clusters"]
            or labels["split"] != {"calib": .06, "test": .04, "salt": belief_labels.SPLIT_SALT}
            or labels["cluster_stride"] != 1 or labels["cluster_offset"] != 0
            or labels["max_clusters_per_store"] is not None or labels["sampler"]["worlds"] != 0
            or labels["stores"] != [str(store)] or history["store"] != str(store)
            or history["schema"] != belief_history.SCHEMA
            or history["source_extract_manifest_sha256"] != labels_sha):
        raise ValueError("incomplete or mismatched label/history extract")

    splits = _split_coverage(labels, history)
    rows = sum(split["rows"] for split in splits.values())
    quality = witness["trajectory_quality"]
    if (witness["status"] != "PASS" or witness["store"] != str(store)
            or witness["out"] != str(extract) or witness["required_eval_rows"] != "all"
            or witness["cluster_stride"] != 1 or witness["cluster_offset"] != 0
            or witness["excluded_clusters"] or quality["status"] != "PASS"
            or quality["terminal_sha256"] != terminal_pin or quality["run_id"] != seal["run_id"]
            or quality["rounds"] != LEG_ROUNDS or history["rounds"] != LEG_ROUNDS
            or not splits["train"]["rows"] or witness["split_rows"] != splits
            or not rows == witness["consumer_rows"] == quality["play_rows"]
            == source["counts"]["decisions"] == history["rows"]):
        raise ValueError("extract coverage differs from the source and its PASS witness")
    return {"terminal": terminal_pin, "store/manifest.json": source_sha,
            "rt4-extract/manifest.json": labels_sha, "rt4-extract/hist/manifest.json": history_sha}


def capture(fleet, store_map=()):
    """Read manifests and compact producer witnesses. The trainer checks shard contents."""
    outcome_index = unified_seq.OutcomeIndex(unified_seq.parse_store_map(store_map))
    pins = {}
    for root, number, seed, _heldout in legs(fleet.resolve()):
        try:
            pins[root.name] = _leg_pins(root, number, seed, outcome_index)
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"{root}: {exc}") from exc
    return pins


def check(fleet, path, pin, store_map):
    expected, actual_pin = _read(path)
    if actual_pin != pin:
        raise ValueError(f"{path}: R55 input pins SHA-256 mismatch")
    for name, current in capture(fleet, store_map).items():
        if expected.get(name) != current:
            raise ValueError(f"{name}: R55 inputs differ from captured manifests")
    if set(expected) != {root.name for root, *_ in legs(fleet.resolve())}:
        raise ValueError(f"{path}: unexpected captured leg inventory")


def require_bound_fit(output, pin):
    recorded = output / "r55-fit-inputs.sha256"
    if (not re.fullmatch(r"[0-9a-f]{64}", pin) or recorded.is_symlink()
            or not recorded.is_file() or recorded.read_text() != pin + "\n"):
        raise ValueError("R55 input pins differ from the matched fits")


def bind_fit(output, pin):
    """Preserve the same pin for the second arm and across interrupted fit segments."""
    path = output / "r55-fit-inputs.sha256"
    if not path.exists():
        if any((output / arm / name).exists() for arm in ("A", "B")
               for name in ("checkpoint.pt", "run.json", "best.pt")):
            raise ValueError(f"{output}: existing fit has no R55 input binding")
        output.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=output) as pending:
            pending.write((pin + "\n").encode())
            pending.flush()
            try:
                os.link(pending.name, path)
            except FileExistsError:
                pass
    if path.is_symlink() or path.read_text() != pin + "\n":
        raise ValueError(f"{output}: R55 input pin differs from the existing fit")
