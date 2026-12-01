"""Bind S168 train/calib input manifests to the completed tranche-1 producer."""

import argparse
import hashlib
import json
from pathlib import Path
import shutil

from shengji import releases
from shengji.train.belief_history import SCHEMA as HISTORY_SCHEMA
from shengji.train.belief_labels import SCHEMA as LABEL_SCHEMA

from holdout_spec import SCHEMA as COHORT_SCHEMA
from holdout_spec import verified_bytes


SCHEMA = "shengji-s168-fit-inputs-v1"
SPLITS = ("train", "calib")
LEGS = range(1, 9)


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _leg(leg):
    return f"codex-r55-tranche1-leg{leg:02d}-v1"


def _fit_files(extract, labels, history):
    files = ["manifest.json", "hist/manifest.json"]
    splits = {}
    for split in SPLITS:
        pairs, rows = [], 0
        for chunk in labels["chunks"]:
            entry = chunk["files"].get(split)
            if entry is None:
                continue
            name = entry["file"]
            if Path(name).name != name or name not in history["files"] or name in pairs:
                raise ValueError(f"invalid {split} chunk {name!r} in {extract}")
            pairs.append(name)
            rows += entry["rows"]
        if not rows:
            raise ValueError(f"empty {split} in {extract}")
        pair_paths = [str(Path(prefix) / name) for name in pairs for prefix in ("", "hist")]
        files.extend(pair_paths)
        splits[split] = {"rows": rows, "pairs": len(pairs),
                         "bytes": sum(_file_size(extract / name) for name in pair_paths)}
    if len(set(files)) != len(files):
        raise ValueError(f"duplicate fit input paths in {extract}")
    return splits, files


def _file_size(path):
    if not path.is_file() or path.is_symlink():
        raise ValueError(f"missing regular fit input {path}")
    return path.stat().st_size


def _extract(extract):
    labels, hist = extract / "manifest.json", extract / "hist/manifest.json"
    raw, raw_hist = labels.read_bytes(), hist.read_bytes()
    lman, hman = json.loads(raw), json.loads(raw_hist)
    pins = {"manifest.json": _sha(raw), "hist/manifest.json": _sha(raw_hist)}
    if (lman["schema"] != LABEL_SCHEMA or lman["status"] != "complete" or lman["failed_clusters"]
            or hman["schema"] != HISTORY_SCHEMA or hman["source_extract_manifest_sha256"] != pins["manifest.json"]):
        raise ValueError(f"unbound or incomplete label/history extract in {extract}")
    splits, files = _fit_files(extract, lman, hman)
    return pins, splits, files, lman["stores"]


def _extract_witness(root, binding):
    witnesses = []
    for line in (root / "extract.out").read_text().splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict) and row.get("status") == "PASS":
            witnesses.append(row)
    if len(witnesses) != 1 or witnesses[0]["terminal_sha256"] != binding["terminal_sha256"]:
        raise ValueError(f"extract didn't consume the cohort's source terminal in {root}")
    return witnesses[0]


def project_inputs(fleet, cohort_bytes):
    """Project eight verified fit legs into a transfer list. Label bytes stay unopened."""
    cohort = json.loads(cohort_bytes)
    if (cohort["schema"] != COHORT_SCHEMA or cohort["fit_disjointness"]["overlap"] != 0
            or cohort["fit_disjointness"]["fit_legs"] != list(LEGS)):
        raise ValueError("unexpected S168 cohort")
    records, files = [], []
    for leg in LEGS:
        directory = fleet / _leg(leg)
        extract = directory / "rt4-extract"
        binding = cohort["source_legs"][str(leg)]
        witness = _extract_witness(directory, binding)
        verify_source(directory, binding)
        pins, splits, names, stores = _extract(extract)
        expected_store = str(directory / "store")
        if (stores != [expected_store] or witness["store"] != expected_store or witness["out"] != str(extract)
                or any(witness["split_rows"][k]["rows"] != splits[k]["rows"] for k in SPLITS)):
            raise ValueError(f"extract witness differs from fit inputs in leg {leg}")
        files.extend(str(Path(_leg(leg)) / "rt4-extract" / name) for name in names)
        records.append({"leg": leg, "source": str(extract), "manifests": pins, "splits": splits,
                        "terminal_sha256": binding["terminal_sha256"],
                        "trajectory_manifest_sha256": binding["manifest_sha256"],
                        "metadata_bytes": sum(_file_size(extract / name) for name in names[:2])})
    transfer = ("\n".join(files) + "\n").encode()
    return {"schema": SCHEMA, "cohort_sha256": _sha(cohort_bytes), "fit_legs": records,
            "transfer_sha256": _sha(transfer), "transfer_files": len(files),
            "payload_bytes": sum(r["metadata_bytes"] + sum(s["bytes"] for s in r["splits"].values())
                                 for r in records)}, transfer


def verify_source(directory, binding):
    if binding["manifest"] != str(directory / "store/manifest.json"):
        raise ValueError(f"cohort source path differs from {directory}")
    terminal_path = Path(binding["terminal"])
    if terminal_path.parent != directory:
        raise ValueError(f"unexpected terminal path for {directory}")
    terminal = json.loads(verified_bytes(terminal_path, binding["terminal_sha256"]))
    if (terminal["status"] != "completed" or terminal["returncode"] != 0
            or terminal["leg_seal"]["manifest_sha256"] != binding["manifest_sha256"]):
        raise ValueError(f"source terminal differs from fit reservation in {directory}")


def expected_manifests(plan, data):
    """Return exactly the label/history identities recorded by the trainer."""
    _check_plan(plan)
    return {str((data / _leg(rec["leg"]) / "rt4-extract").resolve() / name): sha
            for rec in plan["fit_legs"] for name, sha in rec["manifests"].items()}


def _check_plan(plan):
    if plan["schema"] != SCHEMA or [r["leg"] for r in plan["fit_legs"]] != list(LEGS):
        raise ValueError("expected the eight exact S168 fit legs")


def check_local(plan, data):
    """Check transferred manifests and inventory before the fit verifies each shard."""
    pins = expected_manifests(plan, data)
    for item in plan["fit_legs"]:
        extract = data / _leg(item["leg"]) / "rt4-extract"
        actual, splits, _, _ = _extract(extract)
        if actual != item["manifests"] or splits != item["splits"]:
            raise ValueError(f"local fit input differs at {extract}")
    return pins


def check_checkpoint(plan, data, checkpoint):
    """Verify the saved best checkpoint's input and calibration provenance."""
    import torch

    saved = torch.load(checkpoint, weights_only=True, map_location="cpu")
    expected = expected_manifests(plan, data)
    init_sha = releases.load(55)["env"]["SHENGJI_PV_BELIEF_SHA256"]
    if saved["args"].get("max_train_rows") is not None:
        raise ValueError("a row-capped checkpoint cannot supply the full fit")
    if saved["args"].get("row_frac") != 1.0 or saved["args"].get("exclude_seed_window") != []:
        raise ValueError("expected full row selection without seed exclusions")
    if (not saved["args"].get("belief_head_only") or saved["args"]["eval_rows"] != "all"
            or saved["args"]["init_sha256"] != init_sha or saved["init"]["sha256"] != init_sha
            or saved["refresh_inputs"] != expected or saved["args"]["data"] != [str((data / _leg(i) / "rt4-extract").resolve()) for i in LEGS]):
        raise ValueError("trained checkpoint doesn't account for the planned fit inputs")
    return expected


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    project = sub.add_parser("project")
    project.add_argument("--fleet", type=Path, required=True)
    project.add_argument("--cohort", type=Path, required=True)
    project.add_argument("--cohort-sha256", required=True)
    project.add_argument("--out", type=Path, required=True)
    for name in ("check", "checkpoint"):
        command = sub.add_parser(name)
        command.add_argument("--plan", type=Path, required=True)
        command.add_argument("--plan-sha256", required=True)
        command.add_argument("--data", type=Path, required=True)
        if name == "checkpoint":
            command.add_argument("--checkpoint", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.action == "project":
        plan, transfer = project_inputs(args.fleet.resolve(), verified_bytes(args.cohort, args.cohort_sha256))
        args.out.mkdir()
        raw = (json.dumps(plan, indent=2, sort_keys=True) + "\n").encode()
        (args.out / "fit-inputs.json").write_bytes(raw)
        (args.out / "transfer.txt").write_bytes(transfer)
        result = {"fit_inputs_sha256": _sha(raw), "transfer_sha256": plan["transfer_sha256"],
                  "payload_bytes": plan["payload_bytes"], "transfer_files": plan["transfer_files"]}
    else:
        plan = json.loads(verified_bytes(args.plan, args.plan_sha256))
        if args.action == "check":
            result = {"fit_inputs": check_local(plan, args.data),
                      "host_free_bytes": shutil.disk_usage(args.data).free}
        else:
            result = {"fit_inputs": check_checkpoint(plan, args.data, args.checkpoint)}
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
