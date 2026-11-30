"""S17 history-input belief: the history extract (`belief_history`) and the
model/sampler pieces of `belief_seq` that can run without a trained model.

Synthetic games from ``test_belief_labels`` stand in for trajectory shards.
"""
from __future__ import annotations

import json
import copy
import hashlib
from collections import Counter

import numpy as np
import pytest

from shengji.rl.encode import CARD_INDEX
from shengji.train import belief_history as bh
from shengji.train import belief_labels as bl

from test_belief_labels import synthetic_cluster


@pytest.fixture(scope="module")
def chunk(tmp_path_factory):
    """Two synthetic clusters extracted as one chunk, with their history."""
    root = tmp_path_factory.mktemp("s17h")
    shards = root / "store" / "shards"
    shards.mkdir(parents=True)
    recs_by_cluster = []
    for k, seed in enumerate((1003, 1017)):
        recs = synthetic_cluster(seed)
        recs_by_cluster.append(recs)
        with open(shards / f"cluster-{k:06d}.jsonl", "w") as fh:
            for r in recs:
                fh.write(json.dumps(r) + "\n")
    paths = bl.cluster_paths(root / "store")
    parts = [bl.extract_cluster(p, store_index=0, cluster_index=i, calib=0.0, test=0.0, windows=[],
                                sampler_worlds=0, sampler_splits=()) for i, p in enumerate(paths)]
    arrays = {k: np.concatenate([p[k] for p in parts]) for k in bl.ARRAY_KEYS}
    np.savez(root / "train-x.npz", **arrays)
    hist = bh.chunk_history(str(root / "train-x.npz"), [str(p) for p in paths])
    return {"rows": arrays, "hist": hist, "records": recs_by_cluster}


def test_every_row_gets_exactly_the_plays_before_it(chunk):
    rows, hist = chunk["rows"], chunk["hist"]
    by_ref = {}
    for c, recs in enumerate(chunk["records"]):
        for r in bl.game_order(recs):
            by_ref[(c, len(by_ref))] = r
    ordered = [r for recs in chunk["records"] for r in bl.game_order(recs)]
    assert len(ordered) == len(rows["X"]) == len(hist["row_ply"])
    for i, rec in enumerate(ordered):
        rid, ply = hist["row_round"][i], hist["row_ply"][i]
        prefix = rec["plays_prefix"]
        assert ply == len(prefix)
        assert hist["row_seat"][i] == rec["seat"]
        # the row's visible history is tokens[:ply]: exactly the public prefix
        for t, play in enumerate(prefix):
            assert hist["tok_int"][rid, t, 0] == play["seat"]
            got = Counter({code: int(n) for code, n in zip(sorted(CARD_INDEX, key=CARD_INDEX.get),
                                                           hist["tok_cards"][rid, t]) if n})
            assert got == Counter(play["cards"])
        # the token AT ply is the actor's own decision (never read by its row)
        assert hist["tok_int"][rid, ply, 0] == rec["seat"]
        assert hist["tok_int"][rid, ply, 2] == rows["trick"][i] - 1


def test_refused_throws_carry_their_attempt_and_nothing_else_does(chunk):
    hist = chunk["hist"]
    failed = hist["tok_f"][..., bh.TOKEN_FLOAT.index("failed_throw")] > 0
    has_att = hist["tok_att"].sum(-1) > 0
    assert failed.any()
    assert np.array_equal(failed, has_att)
    n_refused = sum("engine_play" in r for recs in chunk["records"] for r in recs)
    assert int(failed.sum()) == n_refused
    # a refused throw is a lead, and the accepted cards are a sub-multiset of the attempt
    assert (hist["tok_int"][..., 1][failed] == 0).all()
    assert (hist["tok_cards"][failed] <= hist["tok_att"][failed]).all()


def test_card_features_follow_the_round_trump(chunk):
    cf = chunk["hist"]["card_feat"].astype(np.float32)
    assert cf.shape[1:] == (54, bh.N_CARD_FEATURES)
    # jokers are always trump; every card has exactly one effective suit
    for j in ("LJ", "BJ"):
        assert (cf[:, CARD_INDEX[j], 0] == 1).all()
    assert np.allclose(cf[:, :, 1:6].sum(-1), 1.0)


@pytest.mark.parametrize('field', ['seat', 'cards'])
def test_history_replay_refuses_corrupted_prefix_contents(chunk, field):
    records = copy.deepcopy(chunk['records'][0])
    rec = next(r for r in records if r.get('plays_prefix'))
    tail = rec['plays_prefix'][-1]
    if field == 'seat':
        tail['seat'] = (int(tail['seat']) + 1) % 4
    else:
        tail['cards'][0] = 'C2' if tail['cards'][0] != 'C2' else 'D2'
    with pytest.raises(bl.BeliefLabelError, match="differs from the record's prefix"):
        list(bh.replay_round_tokens(records))


def test_history_replay_accepts_prefix_card_permutations(chunk):
    records = copy.deepcopy(chunk['records'][0])
    for rec in records:
        for play in rec.get('plays_prefix', []):
            play['cards'].reverse()
    expected = list(bh.replay_round_tokens(chunk['records'][0]))
    actual = list(bh.replay_round_tokens(records))
    assert len(actual) == len(expected)
    for left, right in zip(actual, expected):
        assert left[0] == right[0] and left[3:] == right[3:]
        np.testing.assert_array_equal(left[2], right[2])
        for a, b in zip(left[1], right[1]):
            for key in a:
                np.testing.assert_array_equal(a[key], b[key])


def test_a_misaligned_chunk_is_refused(chunk, tmp_path):
    rows = dict(chunk["rows"])
    rows["trick"] = rows["trick"].copy()
    rows["trick"][7] += 1
    np.savez(tmp_path / "bad.npz", **rows)
    root_paths = None
    # reuse the fixture's shards through the records: rewrite them next to the bad chunk
    shards = tmp_path / "store" / "shards"
    shards.mkdir(parents=True)
    for k, recs in enumerate(chunk["records"]):
        with open(shards / f"cluster-{k:06d}.jsonl", "w") as fh:
            for r in recs:
                fh.write(json.dumps(r) + "\n")
    root_paths = [str(p) for p in bl.cluster_paths(tmp_path / "store")]
    with pytest.raises(bl.BeliefLabelError):
        bh.chunk_history(str(tmp_path / "bad.npz"), root_paths)


def test_reuse_reports_real_counts_and_load_part_reads_it(chunk, tmp_path, monkeypatch):
    """A resumable output is compared and remains consumable by the sequence loader."""
    chunk_path = tmp_path / "labels.npz"
    np.savez(chunk_path, **chunk["rows"])
    out_path = tmp_path / "history.npz"
    np.savez_compressed(out_path, **chunk["hist"])
    before = out_path.stat().st_mtime_ns
    digest = hashlib.sha256(out_path.read_bytes()).hexdigest()
    monkeypatch.setattr(bh, "chunk_history", lambda *_: chunk["hist"])
    got = bh._chunk_task((str(chunk_path), str(out_path), [], digest))
    assert got["skipped"] and got["rows"] == len(chunk["rows"]["X"])
    assert got["rounds"] == len(chunk["hist"]["round_n"])
    assert out_path.stat().st_mtime_ns == before

    from shengji.train import belief_seq
    entry = {"path": str(chunk_path), "sha256": hashlib.sha256(chunk_path.read_bytes()).hexdigest(),
             "rows": len(chunk["rows"]["X"]), "hist": str(out_path), "hist_sha256": digest,
             "dir": str(tmp_path)}
    part = belief_seq.load_part(entry, belief_seq.ROW_KEYS, belief_seq._Verified())
    assert len(part["X"]) == got["rows"]
    assert len(part["_rounds"]["round_n"]) == got["rounds"]


def test_reuse_refuses_modified_recorded_output_without_replacing_it(chunk, tmp_path, monkeypatch):
    chunk_path = tmp_path / "labels.npz"
    np.savez(chunk_path, **chunk["rows"])
    out_path = tmp_path / "history.npz"
    np.savez_compressed(out_path, **chunk["hist"])
    digest = hashlib.sha256(out_path.read_bytes()).hexdigest()
    out_path.write_bytes(out_path.read_bytes() + b"changed")
    original = out_path.read_bytes()
    monkeypatch.setattr(bh, "chunk_history", lambda *_: pytest.fail("corrupt output was replayed"))
    with pytest.raises(bl.BeliefLabelError, match="sha256 mismatch"):
        bh._chunk_task((str(chunk_path), str(out_path), [], digest))
    assert out_path.read_bytes() == original


def test_unrecorded_existing_output_is_replayed_and_compared(chunk, tmp_path, monkeypatch):
    chunk_path = tmp_path / "labels.npz"
    np.savez(chunk_path, **chunk["rows"])
    out_path = tmp_path / "history.npz"
    np.savez_compressed(out_path, **chunk["hist"])
    monkeypatch.setattr(bh, "chunk_history", lambda *_: chunk["hist"])
    got = bh._chunk_task((str(chunk_path), str(out_path), [], None))
    assert got["skipped"] and got["rows"] == len(chunk["rows"]["X"])


def test_unrecorded_mismatch_is_refused_without_replacing_partial_output(chunk, tmp_path, monkeypatch):
    chunk_path = tmp_path / "labels.npz"
    np.savez(chunk_path, **chunk["rows"])
    out_path = tmp_path / "history.npz"
    altered = {key: value.copy() for key, value in chunk["hist"].items()}
    altered["row_ply"][0] += 1
    np.savez_compressed(out_path, **altered)
    before = out_path.read_bytes()
    monkeypatch.setattr(bh, "chunk_history", lambda *_: chunk["hist"])
    with pytest.raises(bl.BeliefLabelError, match="differs from replay"):
        bh._chunk_task((str(chunk_path), str(out_path), [], None))
    assert out_path.read_bytes() == before


@pytest.mark.parametrize("workers", [1, 2, 4])
def test_history_dispatch_bounds_pending_work_and_sends_inventory_once(monkeypatch, workers):
    shards = tuple(f"shard-{i}" for i in range(50000))
    tasks = [(f"label-{i}", f"history-{i}", None) for i in range(25)]
    outstanding = 0
    peak = 0
    initializations = []

    class Future:
        def __init__(self, task):
            self.task = task
        def result(self):
            nonlocal outstanding
            outstanding -= 1
            return self.task

    class Pool:
        def __init__(self, *, max_workers, initializer, initargs):
            assert max_workers == workers
            assert initializer is bh._init_history_worker
            assert initargs == (shards,)
            initializations.append(initargs)
        def __enter__(self):
            return self
        def __exit__(self, *_):
            return False
        def submit(self, fn, task):
            nonlocal outstanding, peak
            assert fn is bh._worker_chunk
            assert len(task) == 3 and task in tasks
            outstanding += 1
            peak = max(peak, outstanding)
            assert outstanding <= 2 * workers
            return Future(task)

    monkeypatch.setattr(bh, "ProcessPoolExecutor", Pool)
    assert list(bh._run_tasks(tasks, shards, workers)) == tasks
    assert len(initializations) == 1 and peak == 2 * workers and outstanding == 0


def test_extract_preflights_source_and_reuses_partial_outputs(chunk, tmp_path, monkeypatch):
    store = tmp_path / "stores" / "store"
    shards = store / "shards"
    shards.mkdir(parents=True)
    for k, records in enumerate(chunk["records"]):
        with open(shards / f"cluster-{k:06d}.jsonl", "w") as fh:
            for record in records:
                fh.write(json.dumps(record) + "\n")
    data = tmp_path / "extract"
    data.mkdir()
    labels = data / "train-x.npz"
    np.savez(labels, **chunk["rows"])
    source = {"stores": ["store"], "chunks": [{"files": {"train": {
        "file": labels.name, "rows": len(chunk["rows"]["X"]),
        "sha256": hashlib.sha256(labels.read_bytes()).hexdigest()}}}]}
    source_path = data / "manifest.json"
    source_path.write_text(json.dumps(source))

    first = bh.extract([str(data)], str(tmp_path / "stores"), workers=1, log=lambda *_args, **_kw: None)
    history = data / "hist" / labels.name
    before = history.stat().st_mtime_ns
    second = bh.extract([str(data)], str(tmp_path / "stores"), workers=1, log=lambda *_args, **_kw: None)
    assert first[str(data)]["rows"] == second[str(data)]["rows"] == len(chunk["rows"]["X"])
    assert history.stat().st_mtime_ns == before
    from shengji.train import belief_seq
    entries = belief_seq.extract_entries([str(data)], "train")
    loaded = belief_seq.load_part(entries[0], belief_seq.ROW_KEYS, belief_seq._Verified())
    assert len(loaded["X"]) == second[str(data)]["rows"]
    history_manifest = data / "hist" / "manifest.json"
    history_manifest.unlink()
    recovered = bh.extract([str(data)], str(tmp_path / "stores"), workers=1,
                           log=lambda *_args, **_kw: None)
    assert recovered[str(data)]["rows"] == second[str(data)]["rows"]
    assert history.stat().st_mtime_ns == before

    source_bytes = labels.read_bytes()
    labels.write_bytes(source_bytes + b"changed")
    with pytest.raises(bl.BeliefLabelError, match="label manifest"):
        bh.extract([str(data)], str(tmp_path / "stores"), workers=1, log=lambda *_args, **_kw: None)
    labels.write_bytes(source_bytes)

    manifest_bytes = (data / "hist" / "manifest.json").read_bytes()
    source["changed"] = True
    source_path.write_text(json.dumps(source))
    with pytest.raises(bl.BeliefLabelError, match="source extract manifest changed"):
        bh.extract([str(data)], str(tmp_path / "stores"), workers=1, log=lambda *_args, **_kw: None)
    assert (data / "hist" / "manifest.json").read_bytes() == manifest_bytes


def test_sampled_worlds_are_legal():
    from shengji.train import belief_seq as bs
    rng = np.random.default_rng(0)
    for _ in range(30):
        n_c = rng.integers(0, 3, size=54)
        M = rng.random((54, 4)) < 0.7
        M[n_c == 0] = False
        M[(n_c > 0) & ~M.any(-1), 0] = True
        # sizes from one legal assignment, so the state is feasible
        true = np.zeros((54, 4), np.int64)
        for c in range(54):
            for _ in range(n_c[c]):
                true[c, rng.choice(np.flatnonzero(M[c]))] += 1
        sizes = true.sum(0)
        P = rng.random((54, 4)) * M
        P = P / np.maximum(P.sum(-1, keepdims=True), 1e-12)
        P = bs.project_sizes(P, n_c, sizes, M)
        W = bs.sample_worlds(P, n_c, M, sizes, 8, rng)
        assert (W.sum(-1) == n_c[None]).all()            # every copy placed once
        assert (W.sum(1) == sizes[None]).all()           # every receiver exactly full
        assert not (W[:, ~M] > 0).any()                  # only feasible receivers
        a = bs.world_agreement(W, true)
        assert ((a >= 0) & (a <= 1)).all()
        assert bs.world_agreement(true[None].astype(np.int16), true)[0] == 1.0


@pytest.mark.parametrize('mass', [1.0, 1e-20, np.nextafter(0.0, 1.0), 0.0])
@pytest.mark.parametrize('receiver', range(4))
@pytest.mark.parametrize('uniform', [0.0, 0.5, np.nextafter(1.0, 0.0)])
def test_sampler_numerical_boundaries_preserve_feasibility(mass, receiver, uniform):
    from shengji.train import belief_seq as bs
    class FixedRng:
        def permutation(self, n):
            return np.arange(n)
        def random(self, n):
            return np.full(n, uniform)
    copies = np.zeros(54, dtype=int)
    copies[0] = 1
    mask = np.zeros((54, 4), dtype=bool)
    mask[0, receiver] = True
    probabilities = np.ones((54, 4))  # excluded receivers may carry large mass
    probabilities[0, receiver] = mass
    sizes = np.eye(4, dtype=int)[receiver]
    worlds = bs.sample_worlds(probabilities, copies, mask, sizes, 2, FixedRng())
    np.testing.assert_array_equal(worlds[:, 0], np.tile(sizes, (2, 1)))
    assert not worlds[:, ~mask].any()


@pytest.mark.parametrize('bad', [np.nan, np.inf, -1.0])
def test_sampler_refuses_invalid_probabilities(bad):
    from shengji.train import belief_seq as bs
    probabilities = np.ones((54, 4))
    probabilities[0, 0] = bad
    with pytest.raises(bs.BeliefSeqError, match='finite and nonnegative'):
        bs.sample_worlds(probabilities, np.ones(54, dtype=int),
                        np.ones((54, 4), dtype=bool), np.array([14,14,13,13]),
                        2, np.random.default_rng(0))


def test_the_model_reads_only_plays_before_the_row():
    torch = pytest.importorskip("torch")
    from shengji.train import belief_seq as bs
    from shengji.train.belief_labels import FEATURE_DIM
    torch.manual_seed(0)
    model = bs.build_model(d=16, heads=2, x_hidden=16).eval()
    rng = np.random.default_rng(1)
    R, T, B = 2, 12, 4
    b = {"tok_int": np.stack([rng.integers(0, 4, (R, T)), rng.integers(0, 4, (R, T)),
                              rng.integers(0, 25, (R, T)), rng.integers(0, 5, (R, T))], -1),
         "tok_f": rng.random((R, T, bh.N_TOKEN_FLOAT)).astype(np.float32),
         "tok_cards": (rng.random((R, T, 54)) < 0.05).astype(np.float32),
         "tok_att": np.zeros((R, T, 54), np.float32),
         "card_feat": rng.random((R, 54, bh.N_CARD_FEATURES)).astype(np.float32),
         "banker": np.array([0, 2]),
         "X": rng.random((B, FEATURE_DIM + 4)).astype(np.float32),
         "row_card": rng.random((B, 54, bs.N_ROW_CARD)).astype(np.float32),
         "M": np.ones((B, 54, 4), bool), "Y": np.zeros((B, 54, 4), np.float32),
         "rr": np.array([0, 0, 1, 1]), "seat": np.array([1, 2, 0, 3]), "ply": np.array([3, 7, 0, 5])}
    with torch.no_grad():
        base = model(bs.to_torch(b)).numpy()
        later = {k: v.copy() for k, v in b.items()}
        # rewrite every token at or after each row's ply (rows 0/1 share round 0: from ply 3)
        later["tok_cards"][0, 3:] = 1 - later["tok_cards"][0, 3:]
        later["tok_f"][0, 3:] += 1.0
        later["tok_cards"][1, 0:] = 1 - later["tok_cards"][1, 0:]
        got = model(bs.to_torch(later)).numpy()
        assert np.allclose(got[0], base[0], atol=1e-5)    # ply 3 sees tokens 0..2 only
        assert np.allclose(got[2], base[2], atol=1e-5)    # ply 0 sees nothing
        assert not np.allclose(got[1], base[1], atol=1e-5)  # ply 7 sees the rewritten 3..6
        # an earlier token does move a row that can see it
        earlier = {k: v.copy() for k, v in b.items()}
        earlier["tok_cards"][1, 2] = 1 - earlier["tok_cards"][1, 2]
        assert not np.allclose(model(bs.to_torch(earlier)).numpy()[3], base[3], atol=1e-6)

@pytest.mark.parametrize("mode", ["close", "complete", "error"])
def test_stream_releases_producer_on_close_completion_or_error(monkeypatch, mode):
    import threading
    from shengji.train import belief_seq as bs

    threads = []
    original_thread = threading.Thread

    def track_thread(*args, **kwargs):
        thread = original_thread(*args, **kwargs)
        threads.append(thread)
        return thread

    monkeypatch.setattr(bs.threading, "Thread", track_thread)
    monkeypatch.setattr(bs, "load_part", lambda *args, **kwargs: {})
    monkeypatch.setattr(bs, "concat_parts", lambda parts: {})
    monkeypatch.setattr(bs, "round_batches",
                        lambda *args: ((i, i) for i in range(20)))

    def make_batch(part, round_ids, rows, no_history):
        if mode == "error" and rows == 2:
            raise ValueError("synthetic loader error")
        return {"row": rows}

    monkeypatch.setattr(bs, "make_batch", make_batch)
    stream = bs.Stream([{"rows": 20}], verified=bs._Verified(), threads=1,
                       buffer_chunks=1, rounds_per_batch=1, row_frac=1,
                       no_history=False, permute=False)
    batches = stream.batches(1, 0, prefetch=1)
    assert next(batches) == (0, {"row": 0})
    if mode == "close":
        batches.close()
    elif mode == "error":
        with pytest.raises(ValueError, match="synthetic loader error"):
            list(batches)
    else:
        assert [batch["row"] for _, batch in batches] == list(range(1, 20))
    assert threads and all(not thread.is_alive() for thread in threads)


def test_prepare_belief_cache_build_resume_and_corruption_refusal(tmp_path, capsys):
    from scripts.prepare_belief_cache import main, validate
    from shengji.train.belief_seq import BeliefSeqError
    store = tmp_path / 'store'
    shards = store / 'shards'
    shards.mkdir(parents=True)
    for i, seed in enumerate((1003, 1017)):
        (shards / f'cluster-{i:06d}.jsonl').write_text(
            ''.join(json.dumps(r) + '\n' for r in synthetic_cluster(seed)))
    out = tmp_path / 'prepared'
    args = ['--store', str(store), '--out', str(out), '--workers', '1', '--task-clusters', '1']
    assert main(args) == 0
    first = json.loads(capsys.readouterr().out)
    assert first['status'] == 'PASS' and first['consumer_rows'] > 0
    assert first['required_eval_rows'] == 'all'
    assert all(s['sampler_rows'] == 0 for s in first['split_rows'].values())
    files = [p for p in out.rglob('*') if p.is_file() and p.name != 'manifest.json']
    before = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in files}
    label_manifest = (out / 'manifest.json').read_bytes()
    assert main(args + ['--resume']) == 0
    assert json.loads(capsys.readouterr().out)['split_rows'] == first['split_rows']
    assert (out / 'manifest.json').read_bytes() == label_manifest
    assert {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in files} == before
    with pytest.raises(bl.BeliefLabelError, match='recipe changed'):
        main(args + ['--resume', '--limit-clusters', '1'])
    history_file = next((out / 'hist').glob('*.npz'))
    history_file.write_bytes(history_file.read_bytes() + b'changed')
    with pytest.raises(BeliefSeqError, match='sha256 mismatch'):
        validate(out)


def test_prepare_belief_cache_resumes_after_labels_before_history(tmp_path, monkeypatch, capsys):
    from scripts import prepare_belief_cache as prep
    store = tmp_path / 'store'
    (store / 'shards').mkdir(parents=True)
    (store / 'shards' / 'cluster-000000.jsonl').write_text(
        ''.join(json.dumps(r) + '\n' for r in synthetic_cluster(1003)))
    out = tmp_path / 'prepared'
    args = ['--store', str(store), '--out', str(out), '--workers', '1']
    real = prep.belief_history.extract
    def interrupted(*args, **kwargs):
        raise RuntimeError('interrupted before history')
    monkeypatch.setattr(prep.belief_history, 'extract', interrupted)
    with pytest.raises(RuntimeError, match='interrupted'):
        prep.main(args)
    assert (out / 'manifest.json').is_file()
    before = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in out.glob('*.npz')}
    assert before
    monkeypatch.setattr(prep.belief_history, 'extract', real)
    assert prep.main(args + ['--resume']) == 0
    assert json.loads(capsys.readouterr().out)['consumer_rows'] > 0
    assert {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in before} == before


def test_prepare_belief_partitions_preserve_full_training_rows(tmp_path, capsys):
    from scripts.prepare_belief_cache import main
    from shengji.train.belief_seq import extract_entries, load_part, EVAL_KEYS, _Verified
    store = tmp_path / 'store'
    (store / 'shards').mkdir(parents=True)
    for i, seed in enumerate((1003, 1017)):
        (store / 'shards' / f'cluster-{i:06d}.jsonl').write_text(
            ''.join(json.dumps(r) + '\n' for r in synthetic_cluster(seed)))
    common = ['--store', str(store), '--workers', '1', '--task-clusters', '1']
    whole = tmp_path / 'whole'
    assert main(common + ['--out', str(whole)]) == 0
    parts = [tmp_path / f'part-{i}' for i in range(2)]
    for i, part in enumerate(parts):
        assert main(common + ['--out', str(part), '--cluster-stride', '2',
                              '--cluster-offset', str(i)]) == 0
    def rows(dirs):
        result = {}
        for split in ('train', 'calib', 'test'):
            for entry in extract_entries([str(d) for d in dirs], split):
                data = load_part(entry, EVAL_KEYS, _Verified())
                for i in range(len(data['X'])):
                    key = (split, int(data['cluster'][i]), int(data['decision'][i]))
                    assert key not in result
                    rid = data['row_round'][i]
                    result[key] = tuple(data[k][i].tobytes() for k in EVAL_KEYS) + tuple(
                        data['_rounds'][k][rid].tobytes() for k in data['_rounds'])
        return result
    assert rows(parts) == rows([whole])
    invalid = tmp_path / 'invalid'
    with pytest.raises(SystemExit):
        main(common + ['--out', str(invalid), '--cluster-stride', '2', '--cluster-offset', '2'])
    assert not invalid.exists()


def test_joint_length_loss_from_residualized_history_rows(chunk):
    torch = pytest.importorskip("torch")
    from shengji.train import belief_seq as bs
    from shengji.train.belief_lengths import build_length_head

    part = {k: np.copy(chunk["rows"][k]) for k in bs.ROW_KEYS}
    bs.residualize(part)
    part.update({k: chunk["hist"][k] for k in ("row_round", "row_ply", "row_seat")})
    part["_rounds"] = chunk["hist"]
    # Reverse the local round table so indexing features by row would be wrong.
    rounds = np.unique(part["row_round"])[::-1]
    rows = np.array([np.flatnonzero(part["row_round"] == r)[0] for r in rounds])
    batch = bs.make_batch(part, rounds, rows)
    head = build_length_head(width=8)
    loss = head.loss(batch)
    loss.backward()
    assert torch.isfinite(loss) and loss.item() > 0
    assert head.output[-1].bias.grad.abs().sum().item() > 0


def test_joint_length_support_matches_complete_allocations():
    from itertools import product
    from shengji.train.belief_lengths import _allocation_steps

    # Overlapping allowed receivers, a duplicate, and a single permitted holder.
    possible = [(0, 1), (0, 1), (1, 2), (0, 2), (2,)]
    capacities = [2, 1, 2, 0]
    suits = [0, 0, 1, 1, 2]
    valid = set()
    for assignment in product(*possible):
        if np.bincount(assignment, minlength=4).tolist() == capacities:
            table = np.zeros((5, 4), int)
            np.add.at(table, (suits, assignment), 1)
            valid.add(tuple(table.ravel()))

    mask = np.zeros((4, 4), bool)
    for i, receivers in enumerate([possible[0], *possible[2:]]):
        mask[i, list(receivers)] = True
    feat = np.zeros((4, 11))
    feat[np.arange(4), [1, 2, 2, 3]] = 1

    def completions(prefix):
        steps = _allocation_steps(feat, mask, [2, 1, 1, 1], capacities)
        try:
            step = next(steps)
            for k in prefix:
                step = steps.send(k)
        except StopIteration as done:
            return {tuple(done.value.ravel())}
        return set().union(*(completions([*prefix, k]) for k in step.choices))

    assert len(valid) > 1
    assert completions([]) == valid


def test_length_fit_cli_trains_excluding_reserved_deals_and_reloads_for_search(chunk, tmp_path):
    torch = pytest.importorskip("torch")
    from shengji.ai.belief_numpy import SuitLengthProposal
    from shengji.train import belief_lengths as lengths
    from shengji.train import belief_seq as bs
    from test_world_history_legal import started

    # A real extract manifest with two deals; hold one entire deal out of the fit.
    rows = chunk["rows"]
    name = "train-x.npz"
    (tmp_path / "hist").mkdir()
    np.savez(tmp_path / name, **rows)
    np.savez(tmp_path / "hist" / name, **chunk["hist"])

    def sha(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"chunks": [{"files": {"train": {
        "file": name, "rows": len(rows["X"]), "sha256": sha(tmp_path / name)}}}]}))
    (tmp_path / "hist" / "manifest.json").write_text(json.dumps({
        "schema": bs.HIST_SCHEMA, "source_extract_manifest_sha256": sha(manifest),
        "files": {name: sha(tmp_path / "hist" / name)}}))
    excluded = int(rows["seed"][0])
    allowed = bs.seed_keep(rows, [(excluded, excluded + 1)])
    assert allowed.any() and not allowed.all()

    out = tmp_path / "lengths.pt"
    argv = ["--extract", str(tmp_path), "--out", str(out), "--steps", "1",
            "--seed", "77", "--width", "8", "--rounds-per-batch", "100",
            "--exclude-seed-window", f"{excluded}:{excluded + 1}"]
    assert lengths.main(argv) == 0
    model, training = lengths.load_length_checkpoint(out)
    assert training["rows"] == int(allowed.sum())
    assert training["deals"] == sorted(set(map(int, rows["deal"][allowed])))
    torch.manual_seed(77)
    initial = lengths.build_length_head(8)
    assert not torch.equal(model.output[-1].weight, initial.output[-1].weight)

    class Uniform:
        def marginals(self, inp):
            return np.ones_like(inp["M"], dtype=float)

    rnd, _ = started(7)
    seat = (rnd.banker + 1) % 4
    propose = SuitLengthProposal(Uniform(), rnd, seat, seed=9, batch=2,
                                 draw_lengths=model.draw_lengths)
    hands, kitty = propose(rnd, seat, None)
    assert len(kitty) == len(rnd.buried)
    assert all(len(cards) == len(rnd.hands[s]) for s, cards in hands.items())

    original = out.read_bytes()
    with pytest.raises(FileExistsError):
        lengths.main(argv)
    assert out.read_bytes() == original
    other = tmp_path / "incomplete.pt"
    with pytest.raises(ValueError, match="1 of 2 requested steps"):
        lengths.main([*argv, "--steps", "2", "--out", str(other)])
    assert not other.exists()


def test_heldout_void_reader_uses_live_public_inputs(chunk):
    from shengji.ai.belief_numpy import decision_inputs
    from shengji.train import belief_seq as bs
    from shengji.train.belief_length_eval import decision

    part = {k: np.copy(chunk["rows"][k]) for k in bs.ROW_KEYS}
    bs.residualize(part)
    part.update({k: chunk["hist"][k] for k in ("row_round", "row_ply", "row_seat")})
    part["_rounds"] = chunk["hist"]
    index = 0
    roles = set()
    for records in chunk["records"]:
        for d in bl.iter_decisions(records):
            offline = decision(part, index)
            live = decision_inputs(d.rnd, d.seat, d.refusals)
            for key in live:
                np.testing.assert_array_equal(offline[key], live[key], err_msg=key)
            roles.add(d.seat == d.rnd.banker)
            index += 1
    assert roles == {False, True}


def test_paired_void_counts_bin_edges_and_empty_denominators():
    from shengji.train.belief_length_eval import VoidCounts

    counts = VoidCounts()
    assert counts.report()["miss_rate"] is None
    for p, actual in [(0, True), (0, False), (.5, False), (1, True)]:
        counts.add(p, actual)
    assert counts.report() == {"candidate_pairs": 4, "true_voids": 2,
                               "missed_voids": 1, "miss_rate": .5, "sampled_void_ece": .375}


@pytest.mark.parametrize(
    "loss_overrides,banker_overrides,has_interval,loss_verdict,overall_verdict",
    [
        ({}, {}, True, "PASS", "PASS"),
        ({"joint_minus_baseline_nats_per_copy": -0.001, "monte_carlo_standard_error": 0.001},
         {}, True, "PASS", "PASS"),
        ({"monte_carlo_standard_error": 0.0001}, {}, True, "INCONCLUSIVE", "INCONCLUSIVE"),
        ({"joint_minus_baseline_nats_per_copy": 0.004, "monte_carlo_standard_error": 0.0002},
         {}, True, "FAIL", "FAIL"),
        ({"unresolved_copy_observations": 1}, {"sampled_void_ece": 0.021},
         False, "INCONCLUSIVE", "FAIL"),
        ({"skipped_after_censor": 1}, {}, False, "INCONCLUSIVE", "INCONCLUSIVE"),
        ({"scored_decisions": 0}, {}, False, "INCONCLUSIVE", "INCONCLUSIVE"),
        ({"hidden_copies": 0}, {}, False, "INCONCLUSIVE", "INCONCLUSIVE"),
        ({"joint_minus_baseline_nats_per_copy": None}, {}, False, "INCONCLUSIVE", "INCONCLUSIVE"),
        ({"monte_carlo_standard_error": None}, {"miss_rate": 0.031},
         False, "INCONCLUSIVE", "FAIL"),
        (None, {}, False, "INCONCLUSIVE", "INCONCLUSIVE"),
        ({}, {"candidate_pairs": 0, "true_voids": 0}, True, "PASS", "INCONCLUSIVE"),
        ({}, {"true_voids": 0}, True, "PASS", "INCONCLUSIVE"),
    ],
)
def test_offline_board_readout_requires_all_three_bars(loss_overrides, banker_overrides,
                                                      has_interval, loss_verdict, overall_verdict):
    from shengji.train.belief_length_eval import _offline_board_readout

    banker = dict(candidate_pairs=300, true_voids=100, sampled_void_ece=0.02, miss_rate=0.03)
    banker.update(banker_overrides)
    loss = None if loss_overrides is None else {
        **dict(scored_decisions=75, hidden_copies=3000, unresolved_copy_observations=0,
               skipped_after_censor=0, joint_minus_baseline_nats_per_copy=0.002,
               monte_carlo_standard_error=0.0),
        **loss_overrides,
    }
    report = {"arms": {"joint": {"banker": banker}}, "nonbanker_marginal_log_loss": loss}
    readout = _offline_board_readout(report)
    assert readout["scope"] == "offline_proposal"
    assert readout["verdict"] == overall_verdict
    marginal = readout["metrics"]["nonbanker_log_loss_delta_nats_per_copy"]
    assert marginal["verdict"] == loss_verdict
    if has_interval:
        mean, se = loss["joint_minus_baseline_nats_per_copy"], loss["monte_carlo_standard_error"]
        assert marginal["approx_mc95_on_fixed_rows"] == pytest.approx(
            [mean - 2.364624251592785 * se, mean + 2.364624251592785 * se]
        )
    else:
        assert marginal["approx_mc95_on_fixed_rows"] is None


def test_first_hit_loss_matches_geometric_log_series():
    from itertools import product
    from shengji.train.belief_length_loss import first_hit_loss

    truth = np.array([[1, 0, 0, 0]])
    expected = 0.
    censored = 0.
    # Enumerate iid draws at p=1/2, including sequences whose first hit is past the cap.
    for draws in product((0, 1), repeat=4):
        worlds = iter(np.eye(4, dtype=int)[[r]] for r in draws)
        value, missing = first_hit_loss(truth, lambda: next(worlds), np.random.default_rng(2), 4)
        expected += value / 16
        censored += missing / 16
    assert expected == pytest.approx(sum(.5**k / k for k in range(1, 5)))
    assert censored == 1 / 16


def test_first_hit_selects_one_of_two_identical_copies():
    from shengji.train.belief_length_loss import first_hit_loss

    class Tickets:
        def __init__(self):
            self.values = iter((0.25, 0.75))

        def random(self, size):
            return np.full(size, next(self.values))

    truth = np.array([[0, 2, 0, 0]])
    split = np.array([[1, 1, 0, 0]])
    # Both true copies have receiver 1. The first ticket misses, the second hits.
    assert first_hit_loss(truth, lambda: split, Tickets(), 2) == (2., 0)


@pytest.mark.parametrize("stop_on_censor", [False, True])
def test_marginal_loss_compares_projected_baseline_and_withholds_censored_score(stop_on_censor):
    from shengji.train.belief_length_loss import MarginalLoss

    inp = {"card_feat": np.zeros((54, 11)), "M": np.zeros((54, 4), bool),
           "sizes": np.array([1, 1, 0, 0]), "n_c": np.zeros(54, dtype=int)}
    inp["card_feat"][:, 1] = 1
    inp["card_feat"][1, 1:3] = [0, 1]
    inp["M"][:2, :2] = True
    inp["n_c"][:2] = 1
    truth = np.zeros((54, 4), dtype=int)
    truth[0, 0] = truth[1, 1] = 1
    q = inp["M"].astype(float) / 2

    class Fixed:
        def draw_lengths(self, inp, mask, batch, rng):
            table = np.zeros((batch, 5, 4), dtype=int)
            table[:, 0, 0] = table[:, 1, 1] = 1
            return table

    loss = MarginalLoss(2, 3, stop_on_censor=stop_on_censor)
    loss.add(inp, q, truth, Fixed(), np.random.SeedSequence(202))
    report = loss.report()
    assert report["joint_minus_baseline_nats_per_copy"] == pytest.approx(-np.log(2))
    assert report["monte_carlo_standard_error"] == 0
    assert report["unresolved_copy_observations"] == 0
    loss.add(inp, q, truth[:, [1, 0, 2, 3]], Fixed(), np.random.SeedSequence(203))
    report = loss.report()
    assert report["hidden_copies"] == 4 and report["unresolved_copy_observations"] == 4
    assert report["joint_minus_baseline_nats_per_copy"] is None
    assert report["monte_carlo_standard_error"] is None
