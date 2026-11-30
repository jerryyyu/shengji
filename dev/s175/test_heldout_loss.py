import json
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server" / "tests"))

from tests.test_unified_readout import _readout_ckpt
from tests.test_unified_seq import extract_dir, synthetic_cluster, write_store

import heldout_loss as held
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
    return data, _readout_ckpt(root), _readout_ckpt(root, seed=1)


def test_same_decoded_rows_for_each_checkpoint(fixture, capsys):
    paths, baseline, candidate = fixture
    argv = ["--baseline", str(baseline), "--data", *paths, "--rounds-per-batch", "3"]
    held.main([*argv, "--candidate", str(candidate), "--candidate", str(baseline)])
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
    assert set(candidates) == {str(candidate), str(baseline)}
    heads = candidates[str(candidate)]
    expected_counts = {head: 0 for head in held.LOSSES}
    for rounds, rows in bs.round_batches(part, 4, None):
        batch = ur.make_batch(part, rounds, rows)
        expected_counts["belief"] += int(batch["Y"].sum())
        expected_counts["q"] += len(rows)
        expected_counts["policy"] += len(rows)
        expected_counts["value"] += len(batch["leaf_row"])
        expected_counts["reply"] += int(batch["leaf_has_reply"].sum())
    assert len(set(expected_counts.values())) == 4
    for head, stats in heads.items():
        name = "leaf_value" if head == "value" else head
        assert stats["baseline_loss"] == pytest.approx(control[name], abs=1e-6)
        assert stats["candidate_loss"] == pytest.approx(treatment[name], abs=1e-6)
        assert stats["delta"] == pytest.approx(treatment[name] - control[name], abs=2e-6)
        assert stats["count"] == expected_counts[head]
        direction = "lower" if stats["delta"] < 0 else "higher" if stats["delta"] > 0 else "equal"
        assert stats["direction"] == direction
    for head, stats in candidates[str(baseline)].items():
        assert stats["baseline_loss"] == heads[head]["baseline_loss"]
        assert stats["count"] == heads[head]["count"]
        assert stats["candidate_loss"] == stats["baseline_loss"]
        assert stats["direction"] == "equal" and stats["delta"] == 0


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


@pytest.mark.parametrize("fault", ["missing", "nan"])
def test_refuses_invalid_head_totals(fixture, monkeypatch, fault):
    paths, baseline, _ = fixture
    model, _ = ur.load_checkpoint(baseline)
    entry = held._entries(paths)[0][0]
    part = us.load_unified_part(entry, bs._Verified(), us.OutcomeIndex())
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
        held.compare(model, {"candidate": model}, [part])
