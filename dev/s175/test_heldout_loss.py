import json
import math
import shutil
import sys
from pathlib import Path

import numpy as np
import pytest
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server" / "tests"))

from tests.test_unified_readout import _readout_ckpt
from tests.test_unified_seq import extract_dir, synthetic_cluster, write_store

import heldout_loss as held
from shengji import releases
from shengji.train import belief_seq as bs
from shengji.train import unified_readout as ur
from shengji.train import unified_seq as us


@pytest.fixture(scope="module")
def fixture(tmp_path_factory):
    root = tmp_path_factory.mktemp("heldout-loss")
    stores = [write_store(root / f"store-{i}", [synthetic_cluster(s) for s in range(start, stop)])
              for i, (start, stop) in enumerate([(1000, 1005), (1005, 1013)])]
    data = [str(extract_dir(store, root / f"extract-{i}", calib=.25, test=.25, task_clusters=i + 1))
            for i, store in enumerate(stores)]
    baseline, candidate = _readout_ckpt(root), _readout_ckpt(root, seed=1)
    saved = torch.load(baseline, weights_only=True)
    pins = releases.load(55)["packages"]
    saved["initialization"] = {
        "unified_sha256": pins["ut-rt4-e2951d35"]["sha256"],
        "belief_sha256": pins["ut-rt4-belief-35e225cf"]["sha256"],
    }
    torch.save(saved, baseline)
    saved = torch.load(candidate, weights_only=True)
    saved["run"] = {"data": [str(root / "fit")], "calib_data": [str(root / "calib")]}
    torch.save(saved, candidate)
    return data, baseline, candidate


def test_same_decoded_rows_for_each_checkpoint(fixture, capsys):
    paths, baseline, candidate = fixture
    argv = ["--baseline", str(baseline), "--data", *paths, "--rounds-per-batch", "3"]
    identical = baseline.with_name("identical.pt")
    saved = torch.load(baseline, weights_only=True)
    saved["run"] = {"data": [str(baseline.parent / "fit")], "calib_data": None}
    torch.save(saved, identical)
    held.main([*argv, "--candidate", str(candidate), "--candidate", str(identical)])
    observed = json.loads(capsys.readouterr().out)

    entries = [entry for split in ("train", "calib", "test") for entry in us.entries_for(paths, split)]
    assert len({entry["rows"] for entry in entries}) > 1
    assert all(any(r[split] for r in observed["rows_by_extract"].values()) for split in held.SPLITS)
    part = bs.concat_parts([us.load_unified_part(e, bs._Verified(), us.OutcomeIndex()) for e in entries])
    assert sum(sum(splits.values()) for splits in observed["rows_by_extract"].values()) == len(part["X"])

    reference, _ = ur.load_checkpoint(baseline)
    evaluated, _ = ur.load_checkpoint(candidate)
    control = ur.evaluate(reference, part, rounds_per_batch=4)
    treatment = ur.evaluate(evaluated, part, rounds_per_batch=4)
    candidates = observed["candidates"]
    assert observed["cluster_unit"] == "deal"
    assert set(candidates) == {str(candidate), str(identical)}
    heads = candidates[str(candidate)]
    deals = np.unique(part["deal"])
    assert len(deals) < len(np.unique(part["row_round"]))
    differences, target_counts = {head: [] for head in held.LOSSES}, {head: [] for head in held.LOSSES}
    reference.eval()
    evaluated.eval()
    with torch.inference_mode():
        for deal in deals:
            rows = np.flatnonzero(part["deal"] == deal)
            rounds = np.unique(part["row_round"][rows])
            batch = us.to_device(ur.make_batch(part, rounds, rows), "cpu")
            ref = ur.losses(reference, batch)
            arm = ur.losses(evaluated, batch)
            for head, (loss_key, count_key) in held.LOSSES.items():
                differences[head].append(float(arm[loss_key]) - float(ref[loss_key]))
                target_counts[head].append(int(ref[count_key]))
    expected_counts = {head: sum(values) for head, values in target_counts.items()}
    assert len(set(expected_counts.values())) == 4
    assert len(set(target_counts["belief"])) > 1
    for head, stats in heads.items():
        name = "leaf_value" if head == "value" else head
        assert stats["baseline_loss"] == pytest.approx(control[name], abs=1e-6)
        assert stats["candidate_loss"] == pytest.approx(treatment[name], abs=1e-6)
        assert stats["delta"] == pytest.approx(treatment[name] - control[name], abs=2e-6)
        assert stats["count"] == expected_counts[head]
        direction = "lower" if stats["delta"] < 0 else "higher" if stats["delta"] > 0 else "equal"
        assert stats["point_direction"] == direction
        weights = np.array(target_counts[head])
        deltas = np.array(differences[head])
        assert stats["deals"] == len(deals) == np.count_nonzero(weights)
        expected_delta = deltas.sum() / weights.sum()
        score = deltas - expected_delta * weights
        expected_se = np.std(score, ddof=1) * math.sqrt(len(deals)) / weights.sum()
        assert stats["delta_se"] == pytest.approx(expected_se, abs=1e-7)
        assert stats["delta_ci95"] == pytest.approx(
            [expected_delta - 1.95996398454 * expected_se, expected_delta + 1.95996398454 * expected_se], abs=1e-7
        )
    for head, stats in candidates[str(identical)].items():
        assert stats["baseline_loss"] == heads[head]["baseline_loss"]
        assert stats["count"] == heads[head]["count"]
        assert stats["candidate_loss"] == stats["baseline_loss"]
        assert stats["point_direction"] == "equal" and stats["delta"] == 0
        assert stats["delta_se"] == 0 and stats["delta_ci95"] == [0, 0]


def test_refuses_missing_empty_and_duplicate_roots(fixture, tmp_path):
    paths, _, _ = fixture
    with pytest.raises(FileNotFoundError):
        held._entries([str(tmp_path / "missing")])
    with pytest.raises(ValueError, match="distinct extract roots"):
        held._entries([paths[0], paths[0] + "/."])
    copy = shutil.copytree(paths[0], tmp_path / "copy")
    with pytest.raises(ValueError, match="duplicate feature/history shard"):
        held._entries([paths[0], str(copy)])
    extract = tmp_path / "empty"
    (extract / "hist").mkdir(parents=True)
    manifest = extract / "manifest.json"
    manifest.write_text(json.dumps(dict(chunks=[], stores=[])))
    history = dict(schema=bs.HIST_SCHEMA, source_extract_manifest_sha256=us.sha256_file(manifest))
    (extract / "hist" / "manifest.json").write_text(json.dumps(history))
    with pytest.raises(ValueError, match="extract has no rows"):
        held._entries([paths[0], str(extract)])


@pytest.mark.parametrize(
    ("target", "field", "relation"),
    [("candidate", "data", "equal"), ("candidate", "calib_data", "ancestor"),
     ("baseline", "data", "descendant")],
)
def test_checkpoint_exposure_refuses_before_extract_access(fixture, tmp_path, monkeypatch, target, field, relation):
    paths, baseline, candidate = fixture
    root = Path(paths[0])
    alias = tmp_path / "alias"
    alias.symlink_to(root, target_is_directory=True)
    paths_by_relation = {"equal": alias, "ancestor": root.parent, "descendant": alias / "nested"}
    contaminated = tmp_path / "contaminated.pt"
    saved = torch.load(candidate, weights_only=True)
    saved["run"][field] = [str(paths_by_relation[relation])]
    torch.save(saved, contaminated)
    if target == "candidate":
        candidate = contaminated
    else:
        baseline = contaminated
    monkeypatch.setattr(held, "_entries", lambda *_: pytest.fail("extract accessed before checkpoint guard"))
    with pytest.raises(ValueError, match=f"overlaps run.{field} root"):
        held.main(["--baseline", str(baseline), "--candidate", str(candidate), "--data", *paths])


def test_unrecorded_candidate_refuses_before_extract_access(fixture, monkeypatch):
    paths, baseline, _ = fixture
    monkeypatch.setattr(held, "_entries", lambda *_: pytest.fail("extract accessed before checkpoint guard"))
    with pytest.raises(ValueError, match="missing train/calibration roots"):
        held.main(["--baseline", str(baseline), "--candidate", str(baseline), "--data", *paths])


def test_many_rounds_and_parts_from_one_deal_do_not_supply_independent_support(fixture):
    paths, baseline, _ = fixture
    model, _ = ur.load_checkpoint(baseline)
    entry = held._entries(paths)[0][0]
    part = us.load_unified_part(entry, bs._Verified(), us.OutcomeIndex())
    assert len(np.unique(part["deal"])) == 1 and len(np.unique(part["row_round"])) > 1
    with pytest.raises(ValueError, match="fewer than two deals with scored targets"):
        held.compare(model, {"same": model}, [part, part], rounds_per_batch=1)


@pytest.mark.parametrize("fault", ["missing", "nan"])
def test_refuses_invalid_head_totals(fixture, monkeypatch, fault):
    paths, baseline, _ = fixture
    model, _ = ur.load_checkpoint(baseline)
    entries = held._entries(paths)[0]
    index = us.OutcomeIndex()
    parts = [us.load_unified_part(entry, bs._Verified(), index) for entry in entries[:2]]
    losses = ur.losses

    def invalid_loss(model, batch):
        result = losses(model, batch)
        if fault == "missing":
            result["replies"].zero_()
        else:
            result["r_sum"].fill_(float("nan"))
        return result

    monkeypatch.setattr(ur, "losses", invalid_loss)
    with pytest.raises(ValueError, match="reply: (no scored targets|nonfinite batch loss)"):
        held.compare(model, {"candidate": model}, parts)


def _resume_fixture(fixture, tmp_path):
    paths, baseline, candidate = fixture
    entries = held._entries(paths)[0][:3]
    assert len(entries) == 3
    index, verified = us.OutcomeIndex(), bs._Verified()
    base, _ = ur.load_checkpoint(baseline)
    changed, _ = ur.load_checkpoint(candidate)
    models = {"a": changed, "b": base}
    work = tmp_path / "progress"

    def load(entry):
        return us.load_unified_part(entry, verified, index)

    def resume(load_part, identity=None):
        return held._compare_resumable(base, models, entries, load_part, path=work, rounds_per_batch=1,
                                       identity=identity or {"cohort": "test", "baseline": "one"})

    return entries, load, resume, work, base, models


def test_resumed_totals_preserve_repeated_deals_and_exact_addition(fixture, tmp_path):
    entries, load, resume, work, base, models = _resume_fixture(fixture, tmp_path)
    target = [load(entry) for entry in entries]
    repeated = target[0]["deal"][0]
    target[-1]["deal"][:] = repeated
    by_path = dict(zip((entry["path"] for entry in entries), target, strict=True))
    expected = held.compare(base, models, target, rounds_per_batch=1)
    seen = []

    def interrupted(entry):
        path = entry["path"]
        seen.append(path)
        if path == entries[-1]["path"]:
            raise InterruptedError("stop after two completed parts")
        return by_path[path]

    with pytest.raises(InterruptedError):
        resume(interrupted)
    assert sorted(part.name for part in work.glob("part-*.json")) == ["part-000000.json", "part-000001.json"]
    seen.clear()

    def remaining(entry):
        seen.append(entry["path"])
        return by_path[entry["path"]]

    assert resume(remaining) == expected
    assert seen == [entries[-1]["path"]]
    assert resume(lambda _: pytest.fail("completed part was reopened")) == expected


@pytest.mark.parametrize("fault", ["identity", "digest", "wrong-rows", "cross-shard", "unexpected-part"])
def test_resume_integrity_refuses_before_reopening_a_shard(fixture, tmp_path, fault):
    entries, load, resume, work, _, _ = _resume_fixture(fixture, tmp_path)
    resume(load)
    identity = None
    first = work / "part-000000.json"
    record = json.loads(first.read_bytes())
    if fault == "identity":
        identity = {"cohort": "test", "baseline": "another"}
    if fault == "digest":
        record["records"][0][1][0][0] += 1
        first.write_text(json.dumps(record))
    if fault == "wrong-rows":
        record["records"].pop()
        record["sha256"] = held.r55_fit_inputs.digest(held._stable_json(record["records"]))
        first.write_text(json.dumps(record))
    if fault == "cross-shard":
        first.write_bytes((work / "part-000001.json").read_bytes())
    if fault == "unexpected-part":
        (work / "part-999999.json").touch()

    with pytest.raises(ValueError, match="resume|shard records do not cover"):
        resume(lambda _: pytest.fail("reopened a shard with stale progress"), identity)


def test_resume_refuses_unsealed_cli_before_loading_checkpoints(fixture, tmp_path, monkeypatch, capsys):
    paths, baseline, candidate = fixture
    monkeypatch.setattr(held.ur, "load_checkpoint", lambda *_: pytest.fail("unsealed checkpoint loaded"))
    with pytest.raises(SystemExit):
        held.main(["--data", *paths, "--baseline", str(baseline), "--candidate", str(candidate),
                   "--resume-dir", str(tmp_path / "saved")])
    assert "--resume-dir requires a sealed matched A/B comparison" in capsys.readouterr().err
    assert not (tmp_path / "saved").exists()


def test_resume_does_not_compete_with_active_writer(fixture, tmp_path):
    _, load, resume, work, _, _ = _resume_fixture(fixture, tmp_path)
    work.mkdir()
    with held._resume_lock(work) as lock:
        held.fcntl.flock(lock, held.fcntl.LOCK_EX | held.fcntl.LOCK_NB)
        with pytest.raises(ValueError, match="already in use"):
            resume(lambda _: pytest.fail("loaded a shard during another writer's lock"))
        assert not (work / "identity.json").exists()
    assert resume(load)


def test_resume_path_protects_checkpoint_and_final_output(tmp_path):
    from types import SimpleNamespace

    fit = tmp_path / "fit"
    args = SimpleNamespace(out_root=fit, fleet=tmp_path / "fleet", baseline=tmp_path / "baseline.pt",
                           output=fit / held.REPORT_NAME, r55_inputs=tmp_path / "pins.json")
    assert held._resume_path(fit / "heldout-parts", args, []) == fit / "heldout-parts"
    for path in (fit, args.fleet / "out"):
        with pytest.raises(ValueError, match="inside the matched output root"):
            held._resume_path(path, args, [])
    for path in (fit / "A", fit / "B" / "partial", args.output):
        with pytest.raises(ValueError, match="overlaps reserved inputs or matched outputs"):
            held._resume_path(path, args, [])
