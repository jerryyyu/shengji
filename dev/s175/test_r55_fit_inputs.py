import json
from pathlib import Path
import sys

import pytest

from shengji.train import belief_history, belief_labels, belief_seq, unified_readout, unified_seq

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server" / "tests"))
from tests.test_unified_seq import extract_dir, synthetic_cluster, write_store

import r55_fit_inputs
import matched_recipe


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(value).encode()
    path.write_bytes(raw)
    return r55_fit_inputs.digest(raw)


def _seal_leg(root, number, seed, *, materialize=False):
    store, extract = root / "store", root / "rt4-extract"
    run_id = f"syn-{seed}"
    source = {"schema": "shengji-trajectory-manifest-v1"}
    if materialize:
        write_store(store, [synthetic_cluster(seed)], seed0=seed)
        source = json.loads((store / "manifest.json").read_bytes())
        extract_dir(store, extract, calib=.06, test=.04)
        labels = json.loads((extract / "manifest.json").read_bytes())
        history = json.loads((extract / "hist/manifest.json").read_bytes())
    else:
        labels = {"schema": belief_labels.SCHEMA, "status": "complete", "stores": [str(store)],
                  "chunks": [{"files": {"train": {"file": "train-0.npz", "rows": 24, "sha256": "a" * 64}}}],
                  "split": {"calib": .06, "test": .04, "salt": belief_labels.SPLIT_SALT},
                  "cluster_stride": 1, "cluster_offset": 0, "max_clusters_per_store": None,
                  "sampler": {"worlds": 0},
                  "excluded_clusters": [], "failed_clusters": []}
        label_sha = _write(extract / "manifest.json", labels)
        history = {"schema": belief_history.SCHEMA, "source_extract_manifest_sha256": label_sha,
                   "store": str(store), "files": {"train-0.npz": "b" * 64}, "rows": 24, "rounds": 2}
        _write(extract / "hist/manifest.json", history)
    rows = history["rows"]
    source.update(run_id=run_id, seed0=seed, rounds=2, clusters=1, counts={"decisions": rows},
                  seed_window={"span": [seed, seed + 1]})
    source_sha = _write(store / "manifest.json", source)
    spec_sha = _write(root / f"leg{number:02}.json", {"output": str(store), "seed": seed, "rounds": 2})
    terminal_pin = _write(root / "store.terminal.2.json", {
        "status": "completed", "returncode": 0, "lock_retained": False, "spec_sha256": spec_sha,
        "leg_seal": {"manifest_sha256": source_sha, "run_id": run_id, "seed0": seed, "rounds": 2},
    })
    _write(root / "extract.out", {
        "status": "PASS", "terminal_sha256": terminal_pin, "store": str(store), "out": str(extract),
        "cluster_stride": 1, "cluster_offset": 0, "required_eval_rows": "all", "excluded_clusters": 0,
        "consumer_rows": rows, "split_rows": {
            "train": {"chunks": 1, "rows": rows}, "calib": {"chunks": 0, "rows": 0},
            "test": {"chunks": 0, "rows": 0},
        }, "trajectory_quality": {"status": "PASS", "terminal_sha256": terminal_pin, "run_id": run_id,
                                  "rounds": 2, "play_rows": rows},
    })


def test_matched_fit_rechecks_captured_leg_inputs_on_each_entry(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(r55_fit_inputs, "LEG_DEALS", 1)
    monkeypatch.setattr(r55_fit_inputs, "LEG_ROUNDS", 2)
    fleet = tmp_path / "fleet"
    legs = list(r55_fit_inputs.legs(fleet))
    for idx, (root, number, seed, _) in enumerate(legs):
        _seal_leg(root, number, seed, materialize=(idx == 0))
    # Training CLI dispatches the actual loader boundary without fitting a model.
    fit_calls = []

    def inspect_fit(args):
        new_inputs = [p for p in args.data if Path(p).is_relative_to(fleet)]
        assert new_inputs == [str(leg / "rt4-extract") for leg, _, _, heldout in legs if not heldout]
        [entry] = unified_seq.entries_for(new_inputs[:1], "train")
        index = unified_seq.OutcomeIndex()
        part = unified_seq.load_unified_part(entry, belief_seq._Verified(), index)
        assert len(part["X"]) == entry["rows"]
        fit_calls.append(args.out)
        return 3

    monkeypatch.setattr(unified_readout, "train", inspect_fit)
    monkeypatch.setattr(matched_recipe, "init_digest", lambda path, medium: "b" * 64 if medium else "a" * 64)
    baseline = tmp_path / "rt4.json"
    base_args = unified_readout.build_parser().parse_args([
        "train", "--data", str(tmp_path / "fit"), "--calib-data", str(tmp_path / "calib"), "--out", "old",
        "--init-readout-ckpt", "rt4.pt", "--corpus-weight", f"{tmp_path / 'fit'}=q:0.5",
    ])
    monkeypatch.setattr(matched_recipe, "RECIPE_SHA256", _write(baseline, unified_readout._run_identity(base_args)))
    assert matched_recipe.main(["--fleet", str(fleet), "--capture-inputs"]) == 0
    captured = capsys.readouterr().out
    pins = tmp_path / "pins.json"
    pins.write_text(captured)
    pin = r55_fit_inputs.digest(captured.encode())
    assert len(json.loads(captured)) == 50
    out = tmp_path / "out"
    plan_args = ["--rt4-recipe", str(baseline), "--fleet", str(fleet),
                 "--small-init", str(tmp_path / "small.pt"), "--medium-init", str(tmp_path / "medium.pt"),
                 "--out-root", str(out), "--device", "cpu"]
    assert matched_recipe.main(plan_args) == 0
    preview = json.loads(capsys.readouterr().out)
    assert list(preview["fit_settings"]) == ["A", "B"]
    assert "arms" not in preview and "fit_commands" not in preview and not out.exists()
    plan_args.extend(["--r55-inputs", str(pins), "--r55-inputs-sha256", pin])
    assert matched_recipe.main(plan_args) == 0
    plan = json.loads(capsys.readouterr().out)
    runs = {arm: argv[1:] for arm, argv in plan["fit_commands"].items()}

    heldout = legs[-1][0] / "rt4-extract"
    history = heldout / "hist/manifest.json"
    original = history.read_bytes()
    history.unlink()
    with pytest.raises(ValueError, match="expected sealed input metadata"):
        matched_recipe.main(runs["A"])
    history.write_bytes(original)
    assert not out.exists()

    labels = heldout / "manifest.json"
    original_labels = labels.read_bytes()
    other = legs[-2][0] / "rt4-extract"
    labels.write_bytes((other / "manifest.json").read_bytes())
    history.write_bytes((other / "hist/manifest.json").read_bytes())
    with pytest.raises(ValueError, match="mismatched label/history extract"):
        matched_recipe.main(runs["A"])
    labels.write_bytes(original_labels)
    history.write_bytes(original)
    assert not out.exists()

    assert matched_recipe.main(runs["A"]) == 3
    assert matched_recipe.main(runs["B"]) == 3
    assert fit_calls == [str(out / "A"), str(out / "B")]

    history.write_bytes(original + b"\n")
    with pytest.raises(ValueError, match="differ from captured manifests"):
        matched_recipe.main(runs["A"])
    new_pins = json.dumps(r55_fit_inputs.capture(fleet)).encode()
    pins.write_bytes(new_pins)
    refill = [r55_fit_inputs.digest(new_pins) if token == pin else token for token in runs["A"]]
    with pytest.raises(ValueError, match="differs from the existing fit"):
        matched_recipe.main(refill)
    assert fit_calls == [str(out / "A"), str(out / "B")]
