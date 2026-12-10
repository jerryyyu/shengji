"""Compare unified readout checkpoints on the same supplied extracts.

Belief is the unscaled per-copy training loss, independent of served temperature.
"""
import argparse
import fcntl
import hashlib
import io
import json
import math
import os
import platform
import stat
from pathlib import Path
import sys
import re
from statistics import NormalDist
import tempfile

import numpy as np
import torch

from shengji import releases
from shengji.train import belief_seq as bs
from shengji.train import unified_readout as ur
from shengji.train import unified_seq as us

if __package__:
    from . import post_fit, r55_fit_inputs
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import post_fit
    import r55_fit_inputs


LOSSES = {
    "belief": ("belief_sum", "belief_n"),
    "q": ("q_sum", "rows"),
    "policy": ("p_sum", "rows"),
    "value": ("v_sum", "leaves"),
    "reply": ("r_sum", "replies"),
}
REPORT_NAME = "heldout_comparison.json"
REPORT_SCHEMA = "shengji-rt5-heldout-comparison-v1"
CPU_A_REPORT_NAME = "heldout_comparison_a_cpu.json"
CPU_A_REPORT_SCHEMA = "shengji-rt5-heldout-a-cpu-comparison-v1"
A_REPORT_NAME = "heldout_comparison_a.json"
A_REPORT_SCHEMA = "shengji-rt5-heldout-a-comparison-v1"
B_REPORT_NAME = "heldout_comparison_b.json"
B_REPORT_SCHEMA = "shengji-rt5-heldout-b-comparison-v1"
SPLITS = ("train", "calib", "test")
Z95 = NormalDist().inv_cdf(.975)
ROW_TARGETS = ("X", "M", "Y", "q_target", "pol_target")
LEAF_TARGETS = ("leaf_k", "leaf_scalars", "leaf_has_reply", "leaf_reply_hand", "leaf_reply")
ROW_OUTPUTS = ("belief", "q", "policy")
LEAF_OUTPUTS = ("leaf_value", "leaf_reply")


def _check_exposure(path, saved, roots, *, baseline=False):
    run = saved.get("run")
    if run is None and baseline:
        packages = releases.load(55)["packages"]
        init = saved.get("initialization") or {}
        if (init.get("unified_sha256") == packages["ut-rt4-e2951d35"]["sha256"]
                and init.get("belief_sha256") == packages["ut-rt4-belief-35e225cf"]["sha256"]):
            # The warm initializer is converted directly from served weights.
            return
    if not isinstance(run, dict) or not run.get("data") or "calib_data" not in run:
        raise ValueError(f"{path}: missing train/calibration roots")
    for split in ("data", "calib_data"):
        values = run[split]
        if split == "calib_data" and values is None:
            continue
        if not isinstance(values, list) or not all(isinstance(value, str) and value for value in values):
            raise ValueError(f"{path}: malformed run.{split}")
        for value in values:
            training = Path(value)
            if not training.is_absolute():
                raise ValueError(f"{path}: run.{split} root must be absolute: {value}")
            training = training.resolve()
            for root in roots:
                if root.is_relative_to(training) or training.is_relative_to(root):
                    raise ValueError(f"{path}: extract {root} overlaps run.{split} root {training}")


def _sealed_groups(root, pins, index):
    extract, store = root / "rt4-extract", root / "store"
    for path in (root, store, extract, extract / "hist", store / "manifest.json"):
        if path.is_symlink():
            raise ValueError(f"{path}: linked held-out input path")
    if index.resolve(str(store), str(extract)) != str(store):
        raise ValueError(f"{root}: store map redirects held-out outcomes")
    labels, label_sha = r55_fit_inputs._read(extract / "manifest.json")
    history, history_sha = r55_fit_inputs._read(extract / "hist/manifest.json")
    if (label_sha != pins["rt4-extract/manifest.json"]
            or history_sha != pins["rt4-extract/hist/manifest.json"]):
        raise ValueError(f"{root}: held-out manifests differ from the matched fit pins")
    recorded = labels["stores"]
    if (not isinstance(recorded, list) or len(recorded) != 1 or not isinstance(recorded[0], str)
            or index.resolve(recorded[0], str(extract)) != str(store)
            or history["source_extract_manifest_sha256"] != label_sha):
        raise ValueError(f"{root}: mismatched held-out source or history")
    index._store(str(store))
    groups = {split: [] for split in SPLITS}
    for chunk in labels["chunks"]:
        for split, entry in chunk["files"].items():
            name = entry["file"]
            if Path(name).name != name:
                raise ValueError(f"{root}: unexpected shard path in held-out manifest")
            feature_path, history_path = extract / name, extract / "hist" / name
            if feature_path.is_symlink() or history_path.is_symlink():
                raise ValueError(f"{root}: linked held-out feature or history shard")
            groups[split].append({
                "path": str(feature_path), "hist": str(history_path),
                "sha256": entry["sha256"], "hist_sha256": history["files"][name],
                "rows": int(entry["rows"]), "dir": str(extract), "stores": recorded,
            })
    return groups


class _SealedOutcomeIndex(us.OutcomeIndex):
    def __init__(self, store_map, pins, *, sidecar_only=False):
        super().__init__(store_map, pinned_manifests=pins if sidecar_only else None)
        self.pins = pins

    def _store(self, local):
        if local not in self.pins:
            raise ValueError(f"{local}: outcome store is outside the held-out reservation")
        store = super()._store(local)
        if self.manifests[local]["manifest_sha256"] != self.pins[local]:
            raise ValueError(f"{local}: trajectory manifest differs from the matched fit pin")
        return store


def _entries(data, *, sealed=None, index=None):
    roots = [Path(path).resolve(strict=True) for path in data]
    if not roots or len(set(roots)) != len(roots):
        raise ValueError("expected distinct extract roots")

    entries, coverage = [], {}
    seen = set()
    for path in data:
        split_rows = {}
        groups = _sealed_groups(Path(path).parent, sealed[path], index) if sealed is not None else {
            split: us.entries_for([path], split) for split in SPLITS
        }
        for split in SPLITS:
            group = groups[split]
            split_rows[split] = sum(entry["rows"] for entry in group)
            for entry in group:
                shard = (entry["sha256"], entry["hist_sha256"])
                if shard in seen:
                    raise ValueError(f"{path}: duplicate feature/history shard in {split}")
                seen.add(shard)
            entries.extend(group)
        if not sum(split_rows.values()):
            raise ValueError(f"{path}: extract has no rows")
        coverage[path] = split_rows
    return entries, coverage


def _matched_binding(args, roots, candidates, arms):
    """Verify the shared corpus pin and planned fit identities before reading data."""
    fleet, output = args.fleet.resolve(), args.out_root.resolve()
    reserved = {root.name: root for root, _, _, heldout in r55_fit_inputs.legs(fleet) if heldout}
    holdouts = [root / "rt4-extract" for root in reserved.values()]
    if roots != holdouts:
        raise ValueError("matched comparison requires both reserved R55 held-out extracts in plan order")
    arm_roots = [output / arm for arm in arms]
    if candidates != [fit / "polish/selected.pt" for fit in arm_roots]:
        raise ValueError(f"matched comparison requires the planned {'/'.join(arms)} selected checkpoints")
    pins, actual = r55_fit_inputs._read(args.r55_inputs)
    if actual != args.r55_inputs_sha256:
        raise ValueError("held-out input pins differ from the matched fits")
    r55_fit_inputs.require_bound_fit(output, actual)

    return {str(root / "rt4-extract"): pins[name] for name, root in reserved.items()}


def _polish_selection(checkpoint, joint_sha, *, corpus_weighted: bool):
    status = checkpoint.parent / "status.log"
    if status.is_symlink() or not status.is_file():
        raise ValueError(f"{status}: missing local polish status")
    lines = status.read_text().splitlines()
    starts = [line for line in lines if " POLISH START " in line]
    start = re.fullmatch(
        r"\S+ POLISH START shards=\d+ epochs=(\d+) body_params=\d+ ckpt=([0-9a-f]{64}) "
        rf"corpus_weighted={corpus_weighted} init calib .+",
        starts[0],
    ) if len(starts) == 1 else None
    done = re.fullmatch(r"\S+ POLISH DONE best_epoch=(\d+) calib .+ sha256=([0-9a-f]{64})",
                        lines[-1]) if lines else None
    if not start or not done or int(start[1]) != post_fit.POLISH_EPOCHS or int(done[1]) > post_fit.POLISH_EPOCHS:
        raise ValueError(f"{status}: expected one completed polish with the planned epoch count")
    if start[2] != joint_sha:
        raise ValueError(f"{status}: polish did not start from the completed fit checkpoint")
    return int(done[1]), done[2]


def _load_pinned_checkpoint(path, pin, mismatch):
    raw = Path(path).read_bytes()
    if r55_fit_inputs.digest(raw) != pin:
        raise ValueError(f"{path}: {mismatch}")
    return ur.load_checkpoint(io.BytesIO(raw))


def load_matched_candidate(selected, settings_sha, init_sha, *, cpu_corun=False, source_fit=None):
    """Verify the planned fit and polish selection, then return its loaded model and identity."""
    fit = selected.parent.parent
    if source_fit is None:
        checkpoint, recipe, joint_sha = post_fit.fit_inputs(fit, settings_sha, init_sha)
    else:
        checkpoint, recipe, joint_sha = post_fit.fit_inputs(fit, settings_sha, init_sha, source_fit=source_fit)
    epoch, polished_sha = _polish_selection(selected, joint_sha, corpus_weighted=bool(recipe.get("corpus_weight")))
    selected_sha = polished_sha if epoch else joint_sha
    model, saved = _load_pinned_checkpoint(
        selected, selected_sha, "selected checkpoint differs from the polish selection",
    )
    if epoch:
        polished = saved
    else:
        # Epoch zero selects the joint weights. The polish checkpoint still records the completed recipe.
        best = selected.parent / "best.pt"
        if best.is_symlink() or not best.is_file():
            raise ValueError(f"{best}: expected a local polish checkpoint")
        with best.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != polished_sha:
                raise ValueError(f"{best}: checkpoint differs from the polish terminal")
            stream.seek(0)
            polished = torch.load(stream, weights_only=True, map_location="meta")
    winning_epoch = (polished.get("calib") or {}).get("polish_epoch")
    recipe_checkpoint = source_fit / checkpoint.name if source_fit is not None else checkpoint
    expected_polish = post_fit.polish_settings(recipe_checkpoint, recipe, cpu_corun=cpu_corun)
    if (polished.get("schema") != ur.CKPT_SCHEMA
            or polished.get("run") != dict(recipe, polish=expected_polish)
            or type(winning_epoch) is not int or winning_epoch != epoch):
        raise ValueError(f"{selected}: completed polish settings or winning epoch differ from the matched plan")
    return model, saved, selected_sha, epoch


def _clusters(deal_ids, batch):
    """Keep the row and leaf targets for each deal, with leaf rows local to that deal."""
    deals, row_deal = np.unique(deal_ids, return_inverse=True)
    leaf_deal = row_deal[batch["leaf_row"].numpy()]
    for group, deal in enumerate(deals):
        rows = torch.from_numpy(np.flatnonzero(row_deal == group))
        leaves = torch.from_numpy(np.flatnonzero(leaf_deal == group))
        targets = {key: batch[key][rows] for key in ROW_TARGETS}
        targets.update({key: batch[key][leaves] for key in LEAF_TARGETS})
        targets["leaf_row"] = torch.searchsorted(rows, batch["leaf_row"][leaves])
        yield int(deal), rows, leaves, targets


def _cluster_totals(outputs, rows, leaves, targets):
    selected = {key: outputs[key][rows] for key in ROW_OUTPUTS}
    selected.update({key: outputs[key][leaves] for key in LEAF_OUTPUTS})
    losses = ur.losses(lambda _targets: selected, targets)
    sums, counts = [], []
    for head, (sum_key, count_key) in LOSSES.items():
        total = float(losses[sum_key])
        count = float(losses[count_key])
        if not math.isfinite(total):
            raise ValueError(f"{head}: nonfinite batch loss")
        if not count.is_integer() or count < 0:
            raise ValueError(f"{head}: invalid target count")
        sums.append(total)
        counts.append(int(count))
    return np.asarray(sums, dtype=np.float64), counts


def _paired_interval(delta, se):
    return [delta - Z95 * se, delta + Z95 * se]


def _head_result(baseline, candidate, counts, head):
    supported = counts > 0
    deals = int(np.count_nonzero(supported))
    count = int(counts.sum())
    if not count:
        raise ValueError(f"{head}: no scored targets")
    if deals < 2:
        raise ValueError(f"{head}: fewer than two deals with scored targets")
    baseline_loss = math.fsum(baseline) / count
    candidate_loss = math.fsum(candidate) / count
    paired = candidate[supported] - baseline[supported]
    delta = math.fsum(paired) / count
    # The ratio estimator's deal-level residual accounts for unequal target counts.
    residual = paired - delta * counts[supported]
    se = math.sqrt(deals / (deals - 1) * math.fsum(residual ** 2)) / count
    direction = "lower" if delta < 0 else "higher" if delta > 0 else "equal"
    return dict(count=count, deals=deals, baseline_loss=baseline_loss, candidate_loss=candidate_loss,
                delta=delta, point_direction=direction, delta_se=se,
                delta_ci95=_paired_interval(delta, se))


def _part_losses(models, part, rounds_per_batch):
    for rounds, rows in bs.round_batches(part, rounds_per_batch, None):
        batch = us.to_device(ur.make_batch(part, rounds, rows), "cpu")
        clusters = list(_clusters(part["deal"][rows], batch))
        paired = []
        for model_index, model in enumerate(models):
            outputs = model(batch)
            for group, (deal, row_ids, leaf_ids, targets) in enumerate(clusters):
                sums, counts = _cluster_totals(outputs, row_ids, leaf_ids, targets)
                if model_index == 0:
                    paired.append((deal, [sums], counts))
                else:
                    if counts != paired[group][2]:
                        raise ValueError("unpaired target counts")
                    paired[group][1].append(sums)
        yield from paired


def _pooled_losses(increments, model_count):
    sums_by_deal, counts_by_deal = {}, {}
    for deal, sums, counts in increments:
        if deal not in sums_by_deal:
            sums_by_deal[deal] = np.zeros((model_count, len(LOSSES)))
            counts_by_deal[deal] = np.zeros(len(LOSSES), dtype=np.int64)
        sums_by_deal[deal] += sums
        counts_by_deal[deal] += counts

    if not sums_by_deal:
        raise ValueError("no scored targets")
    sums = np.stack(tuple(sums_by_deal.values()))
    counts = np.stack(tuple(counts_by_deal.values()))
    if not np.isfinite(sums).all():
        raise ValueError("nonfinite pooled loss")
    return tuple(sums_by_deal), sums, counts


def _eval_models(models, rounds_per_batch):
    if rounds_per_batch < 1 or len(models) < 2:
        raise ValueError("expected positive rounds per batch and at least one candidate")
    for model in models:
        model.eval()


def clustered_losses(models, parts, *, rounds_per_batch):
    """Return paired model loss totals and target counts in deal order."""
    _eval_models(models, rounds_per_batch)
    with torch.inference_mode():
        increments = (record for part in parts for record in _part_losses(models, part, rounds_per_batch))
        return _pooled_losses(increments, len(models))


def _comparison(sums, counts, candidates):
    return {
        name: {
            head: _head_result(sums[:, 0, head_index], sums[:, model_index, head_index],
                               counts[:, head_index], head)
            for head_index, head in enumerate(LOSSES)
        }
        for model_index, name in enumerate(candidates, start=1)
    }


def compare(baseline, candidates, parts, *, rounds_per_batch=16):
    """Pool losses and compute paired intervals over distinct deal hashes."""
    _, sums, counts = clustered_losses([baseline, *candidates.values()], parts, rounds_per_batch=rounds_per_batch)
    return _comparison(sums, counts, candidates)


def _stable_json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _source_identity():
    package = Path(ur.__file__).resolve().parents[1]
    # These files govern decoded features/history, the three networks, leaves,
    # outcome targets, or the paired estimator. Unrelated checkout changes do not
    # invalidate completed scoring.
    dependencies = (
        "train/belief_seq.py", "train/unified_seq.py", "train/unified_readout.py",
        "train/belief_eval.py", "train/belief_labels.py", "train/belief_history.py",
        "engine/cards.py", "rl/encode.py", "rl/value_afterstate.py", "teacher_v1.py",
    )
    sources = {name: r55_fit_inputs.digest((package / name).read_bytes()) for name in dependencies}
    sources["heldout_loss.py"] = r55_fit_inputs.digest(Path(__file__).read_bytes())
    fast = sys.modules.get("shengji.engine._fast")
    if fast is not None:
        native = Path(fast.__file__)
        sources[native.name] = r55_fit_inputs.digest(native.read_bytes())
    return dict(sources=sources, python=sys.version, torch=str(torch.__version__),
                numpy=np.__version__, cpu=platform.machine(), system=platform.system(),
                interop_threads=torch.get_num_interop_threads(),
                deterministic=torch.are_deterministic_algorithms_enabled(),
                float32_matmul=torch.get_float32_matmul_precision(),
                mkldnn=torch.backends.mkldnn.enabled)


def _resume_path(path, args, roots):
    path = path.absolute()
    if path.resolve() != path:
        raise ValueError("--resume-dir requires an unlinked path")
    fit = args.out_root.resolve()
    if path == fit or not path.is_relative_to(fit):
        raise ValueError("--resume-dir must be inside the matched output root")
    protected = [*roots, *[leg for leg, *_ in r55_fit_inputs.legs(args.fleet.resolve())],
                 Path(args.baseline).resolve(), args.output.absolute(), args.r55_inputs.resolve(),
                 *(fit / arm for arm in ("A", "B"))]
    if any(path.is_relative_to(root) or root.is_relative_to(path) for root in protected):
        raise ValueError("--resume-dir overlaps reserved inputs or matched outputs")
    return path


def _resume_key(args, sealed, entries, selections, store_map):
    return dict(schema="rt5-heldout-resume-v1", source=_source_identity(), baseline_sha256=args.baseline_sha256,
                arms=selections, r55_inputs_sha256=args.r55_inputs_sha256, sealed=sealed,
                entries_sha256=r55_fit_inputs.digest(_stable_json(entries)),
                loss_heads=list(LOSSES), store_map=store_map, rounds_per_batch=args.rounds_per_batch,
                threads=args.threads)


def _resume_read(path, max_bytes):
    if not path.is_file() or path.is_symlink():
        raise ValueError(f"{path}: expected regular resume file")
    with path.open("rb") as saved:
        raw = saved.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError(f"{path}: oversized resume record")
    return json.loads(raw)


def _validate_part(records, rows, model_count):
    if not isinstance(records, list) or len(records) > rows:
        raise ValueError("invalid paired shard record count")
    row_sum = 0
    for item in records:
        if not isinstance(item, list) or len(item) != 3:
            raise ValueError("invalid paired shard record")
        deal, sums, counts = item
        if (type(deal) is not int or not 0 <= deal < 2**64
                or not isinstance(counts, list) or len(counts) != len(LOSSES)
                or not all(type(count) is int and 0 <= count <= 108 * rows for count in counts)):
            raise ValueError("invalid paired shard deal or counts")
        belief, q, policy, leaves, replies = counts
        if not 0 < q == policy <= rows or not belief <= 108 * q or not replies <= leaves <= 4 * q:
            raise ValueError("inconsistent paired shard target counts")
        if (not isinstance(sums, list) or len(sums) != model_count
                or any(not isinstance(totals, list) or len(totals) != len(LOSSES)
                       or any(type(value) not in (float, int) or not math.isfinite(value) or value < 0
                              or (count == 0 and value != 0)
                              for value, count in zip(totals, counts, strict=True))
                       for totals in sums)):
            raise ValueError("invalid paired shard loss totals")
        row_sum += q
    if row_sum != rows:
        raise ValueError("paired shard records do not cover manifest rows")
    return records


def _resume_increments(path, identity_sha, entries, load, models, rounds_per_batch):
    for offset, entry in enumerate(entries):
        target = path / f"part-{offset:06d}.json"
        binding = dict(identity_sha256=identity_sha, offset=offset,
                       entry_sha256=r55_fit_inputs.digest(_stable_json(entry)))
        rows = entry["rows"]
        if os.path.lexists(target):
            saved = _resume_read(target, 4096 + 1024 * rows)
            records = saved.get("records") if isinstance(saved, dict) else None
            if (not isinstance(saved, dict) or saved.keys() != (binding.keys() | {"records", "sha256"})
                    or any(saved[key] != value for key, value in binding.items())
                    or saved["sha256"] != r55_fit_inputs.digest(_stable_json(records))):
                raise ValueError(f"{target}: resume part binding or digest differs")
            _validate_part(records, rows, len(models))
        else:
            # Persist each batch/deal increment, preserving the addition order across shards.
            records = [[deal, [values.tolist() for values in sums], counts]
                       for deal, sums, counts in _part_losses(models, load(entry), rounds_per_batch)]
            _validate_part(records, rows, len(models))
            _publish(target, _stable_json(dict(binding, records=records,
                                               sha256=r55_fit_inputs.digest(_stable_json(records)))).decode(),
                     durable=True)
        yield from records


def _compare_resumable(baseline, candidates, entries, load, *, path, identity, rounds_per_batch):
    encoded = _stable_json(identity)
    path.mkdir(parents=True, exist_ok=True)
    with _resume_lock(path) as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError("resume directory is already in use") from error
        parts = {part.name for part in path.glob("part-*.json")}
        if parts - {f"part-{offset:06d}.json" for offset in range(len(entries))}:
            raise ValueError("resume directory contains parts outside the matched comparison")
        identity_path = path / "identity.json"
        if os.path.lexists(identity_path):
            if _stable_json(_resume_read(identity_path, len(encoded) + 1)) != encoded:
                raise ValueError("resume identity differs from this matched comparison")
        else:
            if parts:
                raise ValueError("resume directory has parts without an identity")
            _publish(identity_path, encoded.decode(), durable=True)

        models = [baseline, *candidates.values()]
        _eval_models(models, rounds_per_batch)
        with torch.inference_mode():
            increments = _resume_increments(path, r55_fit_inputs.digest(encoded), entries, load,
                                            models, rounds_per_batch)
            _, sums, counts = _pooled_losses(increments, len(models))
    return _comparison(sums, counts, candidates)


def _resume_lock(path):
    fd = os.open(path / ".lock", os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    lock = os.fdopen(fd, "wb")
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        lock.close()
        raise ValueError(f"{path}: expected a regular resume lock")
    return lock


def _clears_offline_bar(losses):
    """Use the paired upper 95% endpoint for each loss delta."""
    if not isinstance(losses, dict) or losses.keys() != LOSSES.keys():
        raise ValueError("held-out comparison lacks the complete loss heads")
    upper = {}
    for head, loss in losses.items():
        interval = loss.get("delta_ci95") if isinstance(loss, dict) else None
        delta = loss.get("delta") if isinstance(loss, dict) else None
        if (not isinstance(interval, list) or len(interval) != 2
                or not all(type(value) in (int, float) and math.isfinite(value)
                           for value in [*interval, delta])
                or not interval[0] <= delta <= interval[1]):
            raise ValueError(f"{head}: malformed paired held-out loss delta or interval")
        se = loss.get("delta_se")
        if (type(se) not in (int, float) or not math.isfinite(se) or se < 0
                or interval != _paired_interval(delta, se)):
            raise ValueError(f"{head}: paired interval disagrees with its standard error")
        upper[head] = interval[1]
    return upper["belief"] < 0 and all(bound <= 0 for bound in upper.values())


def selection_identity(selected, digest, epoch, fit_pin, init_pin):
    return dict(selected=str(selected), selected_sha256=digest, epoch=epoch,
                fit_settings_sha256=fit_pin, init_sha256=init_pin)


def require_passing_report(root, arm, selection, corpus_pin, baseline_pin, *,
                           arm_a_only=False, arm_b_only=False, report_selected=None, waived_report_sha256: str | None = None):
    if arm_a_only and arm != "A":
        raise ValueError("an arm A report cannot qualify arm B")
    if arm_b_only and (arm != "B" or arm_a_only):
        raise ValueError("an arm B report can qualify only arm B")
    report_name, schema, required_arms = REPORT_NAME, REPORT_SCHEMA, {"A", "B"}
    if arm_a_only:
        report_name, schema, required_arms = A_REPORT_NAME, A_REPORT_SCHEMA, {"A"}
    elif arm_b_only:
        report_name, schema, required_arms = B_REPORT_NAME, B_REPORT_SCHEMA, {"B"}
    report, report_sha = r55_fit_inputs._read(root / report_name)
    if (report.get("schema") != schema or report.get("cluster_unit") != "deal"
            or report.get("r55_inputs_sha256") != corpus_pin
            or report.get("baseline_sha256") != baseline_pin):
        raise ValueError("held-out comparison differs from the matched corpus or baseline")
    if report_selected is not None:
        selection = dict(selection, selected=str(report_selected))
    arms = report.get("arms")
    if not isinstance(arms, dict) or set(arms) != required_arms or arms[arm] != selection:
        raise ValueError(f"{arm}: held-out comparison differs from the selected fit")
    selected = selection["selected"]
    candidates, eligibility = report.get("candidates"), report.get("offline_pass")
    if not isinstance(candidates, dict) or not isinstance(eligibility, dict):
        raise ValueError("malformed held-out comparison")
    passed = _clears_offline_bar(candidates.get(selected))
    if eligibility.get(arm) is not passed:
        raise ValueError(f"{arm}: held-out comparison verdict differs from its paired intervals")
    _require_report_verdict(arm, report_sha, passed=passed, waived_report_sha256=waived_report_sha256)


def _require_report_verdict(arm: str, report_sha: str, *, passed: bool, waived_report_sha256: str | None) -> None:
    if waived_report_sha256 is not None:
        if passed or report_sha != waived_report_sha256:
            raise ValueError("held-out report differs from the named failed read")
    elif not passed:
        raise ValueError(f"{arm}: held-out comparison did not clear the offline bar")


def _publish(path, result, *, durable=False):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent) as pending:
        pending.write(result + "\n")
        pending.flush()
        if durable:
            os.fsync(pending.fileno())
        os.link(pending.name, path)
    if durable:
        parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--candidate", required=True, action="append")
    parser.add_argument("--data", nargs="+", required=True, help="extract roots whose splits form the held-out cohort")
    parser.add_argument("--store-map", action="append", default=[])
    parser.add_argument("--rounds-per-batch", default=16, type=int)
    parser.add_argument("--threads", default=1, type=int)
    parser.add_argument("--fleet", type=Path)
    parser.add_argument("--out-root", type=Path)
    parser.add_argument("--r55-inputs", type=Path)
    parser.add_argument("--r55-inputs-sha256")
    parser.add_argument("--fit-settings-sha256", nargs="+", metavar="SHA256")
    parser.add_argument("--baseline-sha256")
    parser.add_argument("--medium-init-sha256")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--cpu-corun", action="store_true", help="compare only the bounded CPU arm A selection")
    mode.add_argument("--arm-a-only", action="store_true", help="apply the matched offline bar to arm A before B")
    mode.add_argument("--arm-b-only", action="store_true", help="apply the matched offline bar to arm B")
    parser.add_argument("--sidecar-only", action="store_true",
                        help="use the pinned outcome sidecars for same-host matched holdouts")
    parser.add_argument("--source-root", type=Path, help="original fit root when single-arm inputs have moved hosts")
    parser.add_argument("--output", type=Path, help="publish the matched comparison")
    parser.add_argument("--resume-dir", type=Path, help="retain matched A/B per-part paired statistics")
    args = parser.parse_args(argv)
    if args.threads < 1 or args.rounds_per_batch < 1:
        parser.error("threads and rounds per batch must be positive")
    single = args.cpu_corun or args.arm_a_only or args.arm_b_only
    arms = ("B",) if args.arm_b_only else ("A",) if single else ("A", "B")
    if args.cpu_corun:
        report_name, report_schema = CPU_A_REPORT_NAME, CPU_A_REPORT_SCHEMA
    elif args.arm_a_only:
        report_name, report_schema = A_REPORT_NAME, A_REPORT_SCHEMA
    elif args.arm_b_only:
        report_name, report_schema = B_REPORT_NAME, B_REPORT_SCHEMA
    else:
        report_name, report_schema = REPORT_NAME, REPORT_SCHEMA
    if args.sidecar_only and not (args.arm_a_only or args.arm_b_only):
        parser.error("--sidecar-only requires a matched single-arm comparison")
    if args.source_root is not None and not (args.arm_a_only or args.arm_b_only):
        parser.error("--source-root requires a matched single-arm comparison")
    common_pins = (args.fleet, args.out_root, args.r55_inputs, args.r55_inputs_sha256,
                   args.fit_settings_sha256, args.baseline_sha256)
    if single:
        if not all(common_pins) or bool(args.medium_init_sha256) != args.arm_b_only or len(args.candidate) != 1:
            parser.error(f"single-arm comparison requires sealed pins for only arm {arms[0]}")
        if (args.cpu_corun and args.threads != 1) or args.output is None:
            parser.error("single-arm comparison requires a separate report; --cpu-corun also requires one thread")
        output = args.out_root.resolve()
        arm_root = output / arms[0]
        expected = arm_root / "polish/selected.pt"
        if Path(args.candidate[0]).absolute() != expected or any(
                path.is_symlink() for path in (arm_root, expected.parent, expected)) or not expected.is_file():
            raise ValueError(f"single-arm comparison requires the local arm {arms[0]} selection")
    checkpoint_paths = [Path(path).resolve(strict=True) for path in args.candidate]
    if len(set(checkpoint_paths)) != len(args.candidate):
        parser.error("candidate paths must be distinct")
    roots = [Path(path).resolve() for path in args.data]
    binding_args = common_pins if single else (*common_pins, args.medium_init_sha256)
    sealed = None
    if any(binding_args):
        if not all(binding_args):
            parser.error("matched comparison requires the fleet, fit root, input pins, fit settings and initializer digests")
        if len(args.fit_settings_sha256) != len(arms):
            parser.error(f"matched comparison requires one fit settings digest for each of {' and '.join(arms)}")
        if [Path(path).absolute() for path in args.data] != roots or [
                Path(path).absolute() for path in args.candidate] != checkpoint_paths:
            raise ValueError("matched comparison requires canonical data and checkpoint paths")
        sealed = _matched_binding(args, roots, checkpoint_paths, arms)
        args.data = [str(root) for root in roots]
        args.candidate = [str(path) for path in checkpoint_paths]
    if args.output is not None:
        if sealed is None or args.output.absolute() != args.out_root.resolve() / report_name:
            parser.error(f"--output must name {report_name} in the matched output root")
        if args.output.exists() or args.output.is_symlink():
            raise FileExistsError(args.output)
    if args.resume_dir is not None:
        if sealed is None or args.cpu_corun or args.output is None:
            parser.error("--resume-dir requires a sealed matched comparison with --output and no --cpu-corun")
        resume_path = _resume_path(args.resume_dir, args, roots)
    torch.set_num_threads(args.threads)
    if args.cpu_corun:
        torch.set_num_interop_threads(1)
    if sealed is None:
        baseline, saved = ur.load_checkpoint(args.baseline)
    else:
        baseline, saved = _load_pinned_checkpoint(args.baseline, args.baseline_sha256,
                                                  "baseline differs from the matched warm initializer")
    exposure_roots = roots
    if args.source_root is not None:
        exposure_roots = [args.source_root.parent / root.parent.name / root.name for root in roots]
    _check_exposure(args.baseline, saved, exposure_roots, baseline=True)
    candidates, selections = {}, {}
    init_pins = {"A": args.baseline_sha256, "B": args.medium_init_sha256}
    for position, path in enumerate(args.candidate):
        if sealed is None:
            candidates[path], saved = ur.load_checkpoint(path)
        else:
            fit_pin, init_pin = args.fit_settings_sha256[position], init_pins[arms[position]]
            source = {} if args.source_root is None else {"source_fit": args.source_root / arms[position]}
            candidates[path], saved, digest, epoch = load_matched_candidate(
                Path(path), fit_pin, init_pin, cpu_corun=args.cpu_corun, **source,
            )
            selections[arms[position]] = selection_identity(path, digest, epoch, fit_pin, init_pin)
        _check_exposure(path, saved, exposure_roots)

    store_map = us.parse_store_map(args.store_map)
    if args.source_root is not None:
        store_map.extend((str(local), str(source.parent / "store"), str(local.parent / "store"))
                         for local, source in zip(roots, exposure_roots, strict=True))
    if sealed is None:
        entries, coverage = _entries(args.data)
        index = us.OutcomeIndex(store_map)
    else:
        index = _SealedOutcomeIndex(store_map, {
            str(Path(path).parent / "store"): pin["store/manifest.json"] for path, pin in sealed.items()
        }, sidecar_only=args.sidecar_only or args.source_root is not None)
        entries, coverage = _entries(args.data, sealed=sealed, index=index)
    verified = bs._Verified()
    def load(entry):
        return us.load_unified_part(entry, verified, index)

    if args.resume_dir is None:
        comparisons = compare(baseline, candidates, map(load, entries), rounds_per_batch=args.rounds_per_batch)
    else:
        identity = _resume_key(args, sealed, entries, selections, store_map)
        comparisons = _compare_resumable(baseline, candidates, entries, load, path=resume_path,
                                         identity=identity, rounds_per_batch=args.rounds_per_batch)
    result = dict(rows_by_extract=coverage, cluster_unit="deal", candidates=comparisons)
    if sealed is not None:
        result.update(schema=report_schema, r55_inputs_sha256=args.r55_inputs_sha256,
                      baseline_sha256=args.baseline_sha256, arms=selections,
                      offline_pass={arm: _clears_offline_bar(comparisons[entry["selected"]])
                                    for arm, entry in selections.items()})
    rendered = json.dumps(result, allow_nan=False, indent=2)
    if args.output is not None:
        _publish(args.output, rendered)
    print(rendered)



if __name__ == "__main__":
    main()
