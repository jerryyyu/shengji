"""Calib/test row selection of the belief trainer (``belief_seq --eval-rows``).

``sampler`` (the default) keeps the rows where the production sampler was
drawn; ``all`` keeps every row of the split, for extracts with no sampler
draws.  Both read the extract's own deal-to-split assignment.  An empty
selection is refused, the mode is recorded and a resume under another mode is
refused, and on all rows every sampler-relative metric is absent and named as
not measured while the log-losses against the constraint-aware uniform stay.

The extracts are synthetic games (``test_belief_labels``) run through the real
label and history extraction, one chunk per deal.
"""
from __future__ import annotations

import hashlib
import json

import numpy as np
import pytest

torch = pytest.importorskip("torch")

from shengji.train import belief_history as bh  # noqa: E402
from shengji.train import belief_labels as bl  # noqa: E402
from shengji.train import belief_seq as bs  # noqa: E402

from test_belief_labels import synthetic_cluster  # noqa: E402

SPLITS = ("train",) * 4 + ("calib",) * 2 + ("test",) * 2
ARCH = ["--d", "16", "--heads", "2", "--enc-layers", "1", "--xattn-layers", "1", "--x-hidden", "16"]


def build_extract(root, *, sampler: bool, splits=SPLITS):
    """An extract dir (labels + history manifests) with one chunk per deal;
    ``sampler`` draws the production sampler at every second decision."""
    store = root / "store" / "shards"
    store.mkdir(parents=True)
    paths = []
    for k in range(len(splits)):
        p = store / f"cluster-{k:06d}.jsonl"
        with open(p, "w") as fh:
            for r in synthetic_cluster(3000 + k):
                fh.write(json.dumps(r) + "\n")
        paths.append(p)
    out = root / "extract"
    (out / "hist").mkdir(parents=True)
    chunks, hist_files = [], {}
    for k, (p, split) in enumerate(zip(paths, splits)):
        part = bl.extract_cluster(p, store_index=0, cluster_index=k, calib=0.0, test=0.0,
                                  windows=[], sampler_worlds=4 if sampler else 0,
                                  sampler_splits=("train",), sampler_stride=2)
        name = f"{split}-{k:05d}.npz"
        np.savez(out / name, **{key: part[key] for key in bl.ARRAY_KEYS})
        chunks.append({"files": {split: {"file": name, "rows": int(len(part["X"])),
                                         "sha256": hashlib.sha256((out / name).read_bytes()
                                                                  ).hexdigest()}}})
        np.savez(out / "hist" / name, **bh.chunk_history(str(out / name), [str(q) for q in paths]))
        hist_files[name] = hashlib.sha256((out / "hist" / name).read_bytes()).hexdigest()
    (out / "manifest.json").write_text(json.dumps(
        {"schema": bl.SCHEMA, "feature_dim": bl.FEATURE_DIM, "feature_blocks": bl.FEATURE_BLOCKS,
         "chunks": chunks}))
    (out / "hist" / "manifest.json").write_text(json.dumps(
        {"schema": bh.SCHEMA, "files": hist_files, "source_extract_manifest_sha256":
         hashlib.sha256((out / "manifest.json").read_bytes()).hexdigest()}))
    return out


@pytest.fixture(scope="module")
def extracts(tmp_path_factory):
    root = tmp_path_factory.mktemp("evalrows")
    return {"sampler": build_extract(root / "s", sampler=True),
            "none": build_extract(root / "n", sampler=False)}


def quiet(*a, **k):
    pass


def chunk_deals(d, split):
    deals = set()
    for e in bs.extract_entries([str(d)], split):
        with np.load(e["path"]) as z:
            deals.update(np.unique(z["deal"]).tolist())
    return deals


def test_default_is_sampler_rows():
    p = bs.build_parser()
    assert p.parse_args(["train", "--data", "d", "--out", "o"]).eval_rows == "sampler"
    assert p.parse_args(["evaluate", "--data", "d", "--model", "a=b", "--out-json", "j",
                         "--out-md", "m"]).eval_rows == "sampler"


def test_all_rows_keep_the_extract_split_and_include_the_sampler_rows(extracts):
    d = [str(extracts["sampler"])]
    for split in ("calib", "test"):
        samp = bs.load_eval(d, split, bs._Verified(), log=quiet)
        every = bs.load_eval(d, split, bs._Verified(), log=quiet, rows="all")
        assert (samp["S_n"] > 0).all() and (every["S_n"] == 0).any()
        assert len(every["X"]) == sum(e["rows"] for e in bs.extract_entries(d, split))
        assert set(np.unique(every["deal"]).tolist()) == chunk_deals(extracts["sampler"], split)
        assert set(np.unique(samp["deal"]).tolist()) <= set(np.unique(every["deal"]).tolist())
        # every sampler row is an all-rows row (same cluster, decision and labels)
        key = lambda p: {(int(c), int(x)): p["Y"][i].tobytes()  # noqa: E731
                         for i, (c, x) in enumerate(zip(p["cluster"], p["decision"]))}
        ks, ke = key(samp), key(every)
        assert all(ke[k] == v for k, v in ks.items())


def test_an_empty_selection_is_refused(extracts, tmp_path):
    d = [str(extracts["none"])]
    with pytest.raises(bs.BeliefSeqError, match="no sampler rows.*--eval-rows all"):
        bs.load_eval(d, "calib", bs._Verified(), log=quiet)
    assert len(bs.load_eval(d, "calib", bs._Verified(), log=quiet, rows="all")["X"])
    no_calib = build_extract(tmp_path, sampler=False, splits=("train", "test"))
    with pytest.raises(bs.BeliefSeqError, match="no all rows"):
        bs.load_eval([str(no_calib)], "calib", bs._Verified(), log=quiet, rows="all")
    with pytest.raises(bs.BeliefSeqError, match="eval rows"):
        bs.load_eval(d, "calib", bs._Verified(), log=quiet, rows="some")


def train_args(data, out, *extra):
    return (["train", "--data", str(data), "--out", str(out), "--epochs", "1",
             "--buffer-chunks", "1", "--save-every", "1e9", "--threads", "2",
             "--rounds-per-batch", "2"] + ARCH + list(extra))


def evaluate(data, model, tmp_path, *extra):
    js, md = tmp_path / "e.json", tmp_path / "e.md"
    assert bs.main(["evaluate", "--data", str(data), "--model", f"m={model}", "--threads", "2",
                    "--world-states", "6", "--worlds", "4", "--out-json", str(js),
                    "--out-md", str(md)] + list(extra)) == 0
    return json.loads(js.read_text()), md.read_text()


def test_all_rows_train_and_evaluate_without_sampler_draws(extracts, tmp_path):
    data = extracts["none"]
    with pytest.raises(bs.BeliefSeqError, match="no sampler rows"):
        bs.main(train_args(data, tmp_path / "default"))
    out = tmp_path / "all"
    assert bs.main(train_args(data, out, "--eval-rows", "all")) == 0
    best = torch.load(out / "best.pt", weights_only=False)
    assert best["eval_rows"] == "all" and best["args"]["eval_rows"] == "all"
    ck = torch.load(out / "checkpoint.pt", weights_only=False)
    sub = ck["state"]["history"][-1]["calib_subsets"]
    assert set(sub) == {"all", "hands", "kitty"} and all(np.isfinite(v) for v in sub.values())
    assert sub["all"] == pytest.approx(ck["state"]["history"][-1]["calib_ll"])

    with pytest.raises(bs.BeliefSeqError, match="no sampler rows"):
        evaluate(data, out / "best.pt", tmp_path)
    res, md = evaluate(data, out / "best.pt", tmp_path, "--eval-rows", "all")
    assert res["eval_rows"] == "all" and res["reference"] == "uniform"
    assert res["alpha_sampler"] is None and res["worlds"] == {}
    assert set(res["not_measured"]) == {"sampler", "worlds"}
    for table in [res["tables"]["overall"], res["ece"], *res["by_trick"].values()]:
        assert "sampler" not in table
    ov = res["tables"]["overall"]
    for k in ("m", "uniform"):
        assert np.isfinite(ov[k]["hands"]["logloss"]) and np.isfinite(ov[k]["kitty"]["logloss"])
    assert set(res["bootstrap"]["hands"]) == {"m"}           # model vs the uniform
    assert "NOT MEASURED: sampler" in md and "NOT MEASURED: worlds" in md
    assert "| sampler |" not in md and "gain over the constraint-aware uniform" in md
    # with a paired comparison the phase table still reads gains over the uniform
    js, md2 = tmp_path / "e2.json", tmp_path / "e2.md"
    assert bs.main(["evaluate", "--data", str(data), "--model", f"a={out / 'best.pt'}",
                    "--model", f"b={out / 'best.pt'}", "--threads", "2", "--world-states", "6",
                    "--worlds", "4", "--eval-rows", "all", "--out-json", str(js),
                    "--out-md", str(md2)]) == 0
    phase = md2.read_text().split("by phase and role")[1].split("\n## ")[0]
    uniform_row = [line for line in phase.splitlines() if line.startswith("| uniform |")][0]
    assert set(uniform_row.strip("| ").split(" | ")[1:]) == {"+0.00%"}


def test_sampler_mode_keeps_every_metric(extracts, tmp_path):
    data = extracts["sampler"]
    out = tmp_path / "s"
    assert bs.main(train_args(data, out)) == 0
    assert torch.load(out / "best.pt", weights_only=False)["eval_rows"] == "sampler"
    res, md = evaluate(data, out / "best.pt", tmp_path)
    assert res["eval_rows"] == "sampler" and res["reference"] == "sampler"
    assert res["alpha_sampler"] > 0 and res["not_measured"] == {}
    assert set(res["worlds"]) == {"m", "sampler", "uniform"}
    assert set(res["bootstrap"]["hands"]) == {"m", "uniform"}
    assert "| sampler |" in md and "NOT MEASURED" not in md


def test_a_resume_under_another_mode_is_refused(extracts, tmp_path):
    data = extracts["sampler"]
    out = tmp_path / "r"
    out.mkdir()
    (out / "STOP").touch()
    assert bs.main(train_args(data, out, "--eval-rows", "all")) == 3
    (out / "STOP").unlink()
    with pytest.raises(bs.BeliefSeqError, match="--eval-rows sampler differs from the run's all"):
        bs.main(train_args(data, out))
    assert bs.main(train_args(data, out, "--eval-rows", "all")) == 0


def test_seed_windows_filter_mixed_chunks_through_training_and_evaluation(tmp_path):
    data = build_extract(tmp_path / "data", sampler=False,
                         splits=("train", "train", "calib", "calib", "test", "test"))
    manifest = json.loads((data / "manifest.json").read_text())
    hmanifest = json.loads((data / "hist" / "manifest.json").read_text())
    paths = sorted((tmp_path / "data" / "store" / "shards").glob("*.jsonl"))
    chunks = []
    for split in ("train", "calib", "test"):
        entries = bs.extract_entries([str(data)], split)
        arrays = {}
        for entry in entries:
            with np.load(entry["path"]) as z:
                for key in z.files:
                    arrays.setdefault(key, []).append(z[key])
        name = f"mixed-{split}.npz"
        np.savez(data / name, **{k: np.concatenate(v) for k, v in arrays.items()})
        np.savez(data / "hist" / name,
                 **bh.chunk_history(str(data / name), [str(p) for p in paths]))
        chunks.append({"files": {split: {"file": name,
            "rows": sum(e["rows"] for e in entries),
            "sha256": hashlib.sha256((data / name).read_bytes()).hexdigest()}}})
        hmanifest["files"][name] = hashlib.sha256((data / "hist" / name).read_bytes()).hexdigest()
    manifest["chunks"] = chunks
    (data / "manifest.json").write_text(json.dumps(manifest))
    hmanifest["source_extract_manifest_sha256"] = hashlib.sha256(
        (data / "manifest.json").read_bytes()).hexdigest()
    (data / "hist" / "manifest.json").write_text(json.dumps(hmanifest))
    windows = [(3000, 3001), (3002, 3003), (3004, 3005)]
    flags = [arg for lo, hi in windows for arg in ("--exclude-seed-window", f"{lo}:{hi}")]
    for split in ("train", "calib", "test"):
        entry = bs.extract_entries([str(data)], split, exclude_seed_windows=windows)[0]
        part = bs.load_part(entry, bs.EVAL_KEYS, bs._Verified())
        with np.load(entry["path"]) as z:
            keep = np.isin(z["seed"], [3001, 3003, 3005])
            assert np.array_equal(part["deal"], z["deal"][keep])
        assert len(part["X"]) > 0 and len(part["X"]) < entry["rows"]
        assert np.array_equal(part["_rounds"]["tok_int"][part["row_round"], part["row_ply"], 0],
                              part["row_seat"])
        if split != "train":
            loaded = bs.load_eval([str(data)], split, bs._Verified(), rows="all",
                                  exclude_seed_windows=windows, log=quiet)
            assert np.array_equal(loaded["deal"], part["deal"])
    out = tmp_path / "train"
    assert bs.main(train_args(data, out, "--eval-rows", "all", *flags)) == 0
    ck = torch.load(out / "checkpoint.pt", weights_only=False)
    assert ck["args"]["exclude_seed_window"] == windows
    res, _ = evaluate(data, out / "best.pt", tmp_path, "--eval-rows", "all", *flags)
    assert res["models"]["m"]["training_exclude_seed_windows"] == [list(w) for w in windows]
    assert "initialization lineage" in res["exposure_note"]
    assert res["test_deals"] == 1
    assert res["exclude_seed_windows"] == [list(w) for w in windows]
    with pytest.raises(bs.BeliefSeqError, match="resume seed exclusions"):
        bs.main(train_args(data, out, "--eval-rows", "all"))
    with pytest.raises(bs.BeliefSeqError, match="no all rows"):
        bs.load_eval([str(data)], "test", bs._Verified(), rows="all",
                     exclude_seed_windows=[(0, 10000)], log=quiet)


@pytest.mark.parametrize("window", ["1:1", "2:1", "-1:2", "x:2", "1:2:3"])
def test_invalid_seed_window_refused(window):
    with pytest.raises(SystemExit):
        bs.build_parser().parse_args(["train", "--data", "d", "--out", "o",
                                      "--exclude-seed-window", window])


@pytest.mark.parametrize("arrays", [
    {"deal": np.array([1])},
    {"deal": np.array([1]), "seed": np.array([-1])},
    {"deal": np.array([1]), "seed": np.array([1.5])},
    {"deal": np.array([1]), "seed": np.array([1, 2])},
    {"deal": np.array([np.nan]), "seed": np.array([1])},
    {"deal": np.array([-1]), "seed": np.array([1])},
])
def test_seed_exclusions_refuse_unknown_metadata(arrays):
    with pytest.raises(bs.BeliefSeqError, match="seed"):
        bs.seed_keep(arrays, [(0, 2)])


def test_extracted_zero_seed_reaches_seed_window_filter(tmp_path):
    records = synthetic_cluster(0)
    path = tmp_path / "cluster.jsonl"
    path.write_text("".join(json.dumps(record) + "\n" for record in records))
    part = bl.extract_cluster(path, store_index=0, cluster_index=0, calib=0., test=0.,
                              windows=[], sampler_worlds=0, sampler_splits=())
    assert len(part["seed"]) == len(records)
    assert not bs.seed_keep(part, [(0, 1)]).any()
    assert bs.seed_keep(part, [(1, 2)]).all()


def test_seed_window_excludes_entire_deal_and_keeps_upper_boundary():
    arrays = {"deal": np.array([1, 1, 2, 3]), "seed": np.array([10, 11, 12, 9])}
    assert bs.seed_keep(arrays, [(10, 11)]).tolist() == [False, False, True, True]


def test_excluding_all_training_data_refuses_checkpoint(extracts, tmp_path):
    out = tmp_path / "empty"
    with pytest.raises(bs.BeliefSeqError, match="no training targets"):
        bs.main(train_args(extracts["none"], out, "--eval-rows", "all",
                           "--exclude-seed-window", "3000:3004"))
    assert not (out / "best.pt").exists()


def test_seed_metadata_length_cannot_broadcast(tmp_path):
    path = tmp_path / "bad.npz"
    np.savez(path, X=np.zeros((2, bs.FEATURE_DIM)), seed=np.array([10]), deal=np.array([1]))
    entry = {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
             "rows": 1, "exclude_seed_windows": [(10, 11)]}
    with pytest.raises(bs.BeliefSeqError, match="seed metadata row count differs from features"):
        bs.load_part(entry, ["X"], bs._Verified())


def test_belief_only_refresh_reaches_shared_serving_slots(extracts, tmp_path):
    from shengji.ai import belief_numpy as bn
    from shengji.ai import unified_readout_numpy as rn
    from shengji.train import belief_sampler, unified_slots
    from test_pv_search_serving import _play_state
    from test_unified_serving import _random_pair

    pair = _random_pair(tmp_path)
    u_path, u_sha = pair["unified"]
    b_path, b_sha = pair["belief"]
    baseline = rn.load_unified_readout_numpy(u_path, u_sha)
    fit = tmp_path / "fit"
    args = ["train", "--data", str(extracts["none"]), "--epochs", "1",
            "--init", b_path, "--init-sha256", b_sha, "--belief-head-only", "--eval-rows", "all",
            "--threads", "2", "--rounds-per-batch", "2", "--buffer-chunks", "1"]
    uninterrupted = tmp_path / "uninterrupted"
    assert bs.main([*args, "--out", str(uninterrupted)]) == 0
    fit.mkdir()
    stop = fit / "STOP"
    stop.touch()
    run = [*args, "--out", str(fit)]
    assert bs.main(run) == 3
    stop.unlink()
    checkpoint = fit / "checkpoint.pt"
    before = checkpoint.read_bytes()
    assert torch.load(checkpoint, weights_only=True)["state"]["buffer"] == 1
    for option, value in (("--buffer-chunks", "4"), ("--seed", "9")):
        with pytest.raises(bs.BeliefSeqError, match="training chunk order"):
            bs.main([*run, option, value])
        assert checkpoint.read_bytes() == before and not (fit / "best.pt").exists()
    assert bs.main(run) == 0
    reference = torch.load(uninterrupted / "best.pt", weights_only=True)["model"]
    resumed = torch.load(fit / "best.pt", weights_only=True)["model"]
    assert all(torch.equal(reference[key], resumed[key]) for key in reference)

    cap_args = [*args, "--out", str(tmp_path / "capacity")]
    assert bs.main([*cap_args, "--max-train-rows", "32000"]) == 0
    with pytest.raises(bs.BeliefSeqError, match="training row cap differs"):
        bs.main(cap_args)

    inputs = ["--unified", u_path, "--unified-sha256", u_sha, "--belief", b_path, "--belief-sha256", b_sha]
    capped_out = tmp_path / "capacity-refresh"
    with pytest.raises(ValueError, match="row-capped"):
        belief_sampler.main(["export-unified-refresh", "--checkpoint", str(tmp_path / "capacity/best.pt"),
                             *inputs, "--out", str(capped_out)])
    assert not capped_out.exists()

    out = tmp_path / "refresh"
    assert belief_sampler.main(["export-unified-refresh", "--checkpoint", str(fit / "best.pt"),
                                *inputs, "--out", str(out)]) == 0
    candidate = rn.load_unified_readout_numpy(out / "unified.npz")
    proposal = unified_slots.shared_trunk_belief(bn.load_belief_numpy(out / "belief.npz"), candidate)
    assert set(k for k in candidate.trunk.w
               if not np.array_equal(candidate.trunk.w[k], baseline.trunk.w[k])) == {
                   k for k in baseline.trunk.w if bs.is_belief_head(k)}
    for before, after in ((baseline.h, candidate.h), (baseline.r, candidate.r)):
        assert all(np.array_equal(before[k], after[k]) for k in before)

    rnd = _play_state()
    inp = bn.decision_inputs(rnd, rnd.turn, ())
    original = unified_slots.shared_trunk_belief(bn.load_belief_numpy(b_path), baseline)
    assert not np.allclose(original.logits(inp), proposal.logits(inp))
    assert np.array_equal(original.shared["q"], proposal.shared["q"])
    assert np.array_equal(original.shared["g"], proposal.shared["g"])
    assert original.temperature == proposal.temperature

    saved = torch.load(fit / "best.pt", weights_only=True)
    saved["model"]["card_id"][0, 0] += 1
    corrupt = tmp_path / "moved-trunk.pt"
    torch.save(saved, corrupt)
    with pytest.raises(ValueError, match="moved frozen parameter card_id"):
        belief_sampler.export_unified_refresh(corrupt, unified=u_path, unified_sha256=u_sha, belief=b_path,
                                              belief_sha256=b_sha, out=tmp_path / "corrupt")
