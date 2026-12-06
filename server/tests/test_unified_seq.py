"""S134 unified heads on the belief trunk (`train.unified_seq`, `train.suit_perm`, `ai.unified_numpy`).

Synthetic games from ``test_belief_labels`` stand in for a trajectory store; the store gets a real
manifest and per-shard sidecars (rounds with their outcome) so the outcome join, the extractors and the
trainer run their production paths.  Models are small and random.
"""
from __future__ import annotations

import copy
import hashlib
import json
import random
import threading
from collections import Counter
from pathlib import Path

import numpy as np
import pytest

torch = pytest.importorskip("torch")

import test_belief_labels as tbl  # noqa: E402
from test_belief_labels import synthetic_cluster  # noqa: E402

from shengji.ai import unified_numpy as un  # noqa: E402
from shengji.harvest.rebuild import round_from_setup  # noqa: E402
from shengji.train import belief_history as bh  # noqa: E402
from shengji.train import belief_labels as bl  # noqa: E402
from shengji.train import belief_seq as bs  # noqa: E402
from shengji.train import suit_perm as sp  # noqa: E402
from shengji.train import unified_readout as ur  # noqa: E402
from shengji.train import unified_seq as us  # noqa: E402

SMALL = dict(d=32, heads=4, enc_layers=2, xattn_layers=2, x_hidden=32, card_self_attn=True)
SUITS = "SHDC"
PARITY_TOL = 1e-4


# ------------------------------------------------------------------ synthetic store

def _nt_setup(deck, banker, declare):
    """A no-trump round: the seat dealt both big jokers declares them."""
    base = {"trump_rank": "2", "banker": banker, "declarations": [], "trump_suit": None, "trump_is_nt": False}
    rnd = round_from_setup(deck, base, stop_before_bury=True, check_trump=False)
    for s in range(4):
        dealt = Counter(rnd.hands[s]) - (Counter(rnd.kitty) if s == rnd.banker else Counter())
        if dealt["BJ"] == 2:
            base["declarations"] = [{"seat": s, "cards": ["BJ", "BJ"]}]
            break
    rnd = round_from_setup(deck, base, stop_before_bury=True, check_trump=False)
    base["trump_suit"] = rnd.trump_suit
    base["trump_is_nt"] = bool(rnd.trump_is_nt)
    base["buried"] = tbl.HeuristicBot().decide_bury(rnd, rnd.banker)
    base["banker"] = rnd.banker
    return base


def nt_cluster(seed, *, plays=None):
    saved = tbl._setup_for
    tbl._setup_for = _nt_setup
    try:
        return synthetic_cluster(seed, plays=plays)
    finally:
        tbl._setup_for = saved


def _relabel(perm):
    def f(c):
        return c if c in ("LJ", "BJ") else SUITS[perm[SUITS.index(c[0])]] + c[1:]
    return f


def relabel_records(recs, perm):
    """The same games with every suit relabeled by ``perm`` (the trump suit too)."""
    f = _relabel(perm)
    out = []
    for r in recs:
        r = copy.deepcopy(r)
        r["deck"] = [f(c) for c in r["deck"]]
        s = r["setup"]
        if s.get("buried"):
            s["buried"] = [f(c) for c in s["buried"]]
        for d in s.get("declarations") or []:
            d["cards"] = [f(c) for c in d["cards"]]
        if s.get("trump_suit") in tuple(SUITS):
            s["trump_suit"] = SUITS[perm[SUITS.index(s["trump_suit"])]]
        for p in r["plays_prefix"]:
            p["cards"] = [f(c) for c in p["cards"]]
        r["action"] = [f(c) for c in r["action"]]
        if "engine_play" in r:
            r["engine_play"] = [f(c) for c in r["engine_play"]]
        out.append(r)
    return out


def _round_outcomes(recs):
    """Per mirror: (banker, attacker points, decisions), by replaying the games."""
    out = {}
    last = None
    for d in bl.iter_decisions(recs):
        last = d
        m = int(d.record["source_ref"].split(":")[2])
        o = out.setdefault(m, {"banker": int(d.rnd.banker), "decisions": 0, "rnd": d.rnd})
        o["decisions"] += 1
    assert last is not None
    for o in out.values():
        rnd = o.pop("rnd")
        assert rnd.phase == "round_end"
        o["attacker_points"] = int(rnd.attacker_points)
    return out


def write_store(root: Path, clusters, seed0=1000, *, seeded=False):
    """A trajectory store (manifest + shards + sidecars) of ``clusters`` (lists of records)."""
    sh = root / "shards"
    sh.mkdir(parents=True)
    shards = []
    for k, recs in enumerate(clusters):
        p = sh / f"cluster-{k:06d}.jsonl"
        with open(p, "w") as fh:
            for r in recs:
                fh.write(json.dumps(r) + "\n")
        seed = int(recs[0]["round_seed"])
        rounds = [dict(mirror=m, seed=seed, **o) for m, o in sorted(_round_outcomes(recs).items())]
        side = {"cluster": k, "sha256": hashlib.sha256(p.read_bytes()).hexdigest(), "rounds": rounds}
        sp_ = sh / f"cluster-{k:06d}.json"
        sp_.write_text(json.dumps(side))
        shards.append({"cluster": k, "path": f"shards/{p.name}", "sha256": side["sha256"],
                       "bytes": p.stat().st_size, "sidecar": f"shards/{sp_.name}",
                       "sidecar_sha256": hashlib.sha256(sp_.read_bytes()).hexdigest(), "seed": seed})
    manifest = {"schema": "shengji-trajectory-manifest-v1", "seed0": seed0, "run_id": "syn", "shards": shards}
    if seeded:
        manifest["seeds"] = {"deal": "seed0 + cluster; Game(random.Random(seed))"}
    (root / "manifest.json").write_text(json.dumps(manifest))
    return root


def extract_dir(store: Path, out: Path, *, calib=0.0, test=0.0, task_clusters=10):
    bl.extract([str(store)], str(out), cluster_stride=1, cluster_offset=0, max_clusters_per_store=None,
               calib=calib, test=test, sampler_worlds=0, sampler_splits=(), sampler_stride=1, workers=1,
               task_clusters=task_clusters, log=lambda *a, **k: None)
    bh.extract([str(out)], str(store.parent), workers=1, log=lambda *a, **k: None)
    return out


def _seeds_with_throws(n, start=1000):
    out = []
    for seed in range(start, start + 200):
        recs = synthetic_cluster(seed)
        if sum("engine_play" in r for r in recs) >= 1:
            out.append(seed)
        if len(out) == n:
            return out
    pytest.fail("no synthetic seeds with failed throws")


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    root = tmp_path_factory.mktemp("s134")
    seeds = _seeds_with_throws(3)
    clusters = [synthetic_cluster(s) for s in seeds] + [nt_cluster(1003)]
    assert clusters[-1][0]["setup"]["trump_is_nt"]
    store = write_store(root / "stores" / "corpus", clusters, seeded=True)
    data = extract_dir(store, root / "x", calib=0.5)
    assert us.entries_for([str(data)], "train") and us.entries_for([str(data)], "calib")
    return {"root": root, "store": store, "data": data, "clusters": clusters}


def _loaded(world):
    entries = us.entries_for([str(world["data"])], "train") + us.entries_for([str(world["data"])], "calib")
    idx = us.OutcomeIndex()
    parts = [us.load_unified_part(e, bs._Verified(), idx) for e in entries]
    return bs.concat_parts(parts), idx


def _batch_of(part, perm=None):
    rids = np.unique(part["row_round"])
    return us.make_unified_batch(part, rids, np.arange(len(part["X"])), perm=perm)


def test_stream_prebuilds_weighted_augmented_leaves_in_the_loader(world):
    entries = us.entries_for([str(world["data"])], "train")
    weights = np.arange(1, len(ur.CORPUS_HEADS) + 1, dtype=np.float32)
    for entry in entries:
        entry["corpus_w"] = weights
    options = dict(index=us.OutcomeIndex(), verified=bs._Verified(), suit_aug=True,
                   threads=1, buffer_chunks=1, rounds_per_batch=2, row_frac=1.0)
    caller = threading.get_ident()
    producers = []

    def build(part, round_ids, rows, *, perm):
        assert perm is not None
        producers.append(threading.get_ident())
        return ur.make_batch(part, round_ids, rows, perm=perm)

    baseline = us.Stream(entries, **options).batches(7, 1, prefetch=1)
    prefetched = us.Stream(entries, batch_builder=build, **options).batches(7, 1, prefetch=1)
    for (old_buffer, old), (new_buffer, new) in zip(baseline, prefetched, strict=True):
        assert new_buffer == old_buffer
        assert "leaf_row" not in old
        expected = {**old, **{f"leaf_{key}": value for key, value in ur.leaf_batch(old).items()}}
        assert new.keys() == expected.keys()
        np.testing.assert_array_equal(new["row_w"], np.broadcast_to(weights, new["row_w"].shape))
        for key, value in expected.items():
            np.testing.assert_array_equal(new[key], value, err_msg=key)
    assert producers and all(producer != caller for producer in producers)


# ------------------------------------------------------------------ suit permutation

def _extract_batch(recs, root: Path):
    store = write_store(root / "corpus", [recs])
    data = extract_dir(store, root / "x")
    part = bs.load_part(us.entries_for([str(data)], "train")[0], bs.ROW_KEYS, bs._Verified())
    return bs.make_batch(part, np.unique(part["row_round"]), np.arange(len(part["X"])))


@pytest.mark.parametrize("kind", ["suited", "no_trump"])
def test_relabeling_a_batch_equals_extracting_the_relabeled_games(tmp_path, kind):
    recs = synthetic_cluster(_seeds_with_throws(1)[0]) if kind == "suited" else nt_cluster(1003)
    assert bool(recs[0]["setup"]["trump_is_nt"]) == (kind == "no_trump")
    base = _extract_batch(recs, tmp_path / "base")
    moved = np.zeros(base["X"].shape[1], bool)
    for k, perm in enumerate(sp.PERMS[1:]):
        got = _extract_batch(relabel_records(recs, perm), tmp_path / f"p{k}")
        want = sp.apply(base, perm)
        assert set(got) == set(want)
        for key in got:
            assert np.array_equal(np.asarray(got[key]), np.asarray(want[key])), (perm, key)
        moved |= (np.asarray(want["X"]) != np.asarray(base["X"])).any(0)
        if kind == "suited":
            assert not np.array_equal(got["X"], base["X"])
    # the relabelings move the suited cards of the hand plane (jokers stay) and well over a hundred columns
    assert moved[:52].all() and not moved[52:54].any() and moved.sum() > 100


def test_the_24_relabelings_are_distinct_bijections_and_the_identity_is_a_no_op(world):
    part, _ = _loaded(world)
    b = bs.make_batch(part, np.unique(part["row_round"]), np.arange(len(part["X"])))
    gathers = {tuple(sp.feature_gather(p)) for p in sp.PERMS}
    assert len(sp.PERMS) == 24 and len(gathers) == 24
    for p in sp.PERMS:
        for g in (sp.feature_gather(p), sp.card_gather(p), sp.suit5_gather(p)):
            assert sorted(g.tolist()) == list(range(len(g)))
    same = sp.apply(b, sp.PERMS[0])
    assert all(np.array_equal(same[k], b[k]) for k in b)
    # applying perm then its inverse restores the batch
    p = (2, 0, 3, 1)
    inv = tuple(int(i) for i in np.argsort(p))
    back = sp.apply(sp.apply(b, p), inv)
    assert all(np.array_equal(back[k], b[k]) for k in b)
    with pytest.raises(ValueError):
        sp.apply(b, (0, 0, 1, 2))


def test_draws_are_uniform_over_the_24_and_seeded():
    a = [sp.draw(np.random.default_rng([1, 0, 0, 24])) for _ in range(3)]
    b = [sp.draw(np.random.default_rng([1, 0, 0, 24])) for _ in range(3)]
    assert a == b
    rng = np.random.default_rng(0)
    counts = Counter(sp.draw(rng) for _ in range(24000))
    assert set(counts) == set(sp.PERMS) and max(counts.values()) < 1.15 * 1000


# ------------------------------------------------------------------ outcome join

def test_every_row_gets_its_rounds_outcome_from_the_actors_side(world):
    part, idx = _loaded(world)
    assert len(part["X"]) == sum(len(c) for c in world["clusters"])
    from shengji.rl.value_afterstate import category_signed_level
    # replay truth: attacker points per (cluster, mirror)
    truth = {}
    for c, recs in enumerate(world["clusters"]):
        for m, o in _round_outcomes(recs).items():
            truth[(c, m)] = o
    for i in range(len(part["X"])):
        c, ri = int(part["cluster"][i]), int(part["round_index"][i])
        o = truth[(c, ri)]
        att = int(part["row_seat"][i]) % 2 != o["banker"] % 2
        assert part["q_target"][i] == us.outcome_category(o["attacker_points"], att)
        lvl = category_signed_level(int(part["q_target"][i]))
        assert (lvl > 0) == ((o["attacker_points"] >= 80) == att)
    rec = idx.manifests[str(world["store"])]
    assert rec["manifest_sha256"] == hashlib.sha256((world["store"] / "manifest.json").read_bytes()).hexdigest()


def test_archive_retains_targets_without_trajectory_shards(world, tmp_path):
    import shutil
    import subprocess
    import sys

    source = tmp_path / "raw"
    shutil.copytree(world["store"], source)
    seal = {"rounds": 2 * len(world["clusters"])}
    for name in ("manifest", "run", "runtime"):
        path = source / f"{name}.json"
        if name != "manifest":
            path.write_text("{}")
        seal[f"{name}_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    terminal = tmp_path / "terminal.json"
    terminal.write_text(json.dumps({"status": "completed", "returncode": 0,
                                   "lock_retained": False, "leg_seal": seal}))
    terminal_sha = hashlib.sha256(terminal.read_bytes()).hexdigest()
    outcome_store = (tmp_path / "outcomes").resolve()
    archive = tmp_path / "leg.tar.zst"
    script = Path(__file__).resolve().parents[2] / "tools" / "y_datagen" / "archive_leg.py"
    command = [sys.executable, "-B", str(script), str(source), str(terminal), terminal_sha,
               str(archive), "--outcome-store", str(outcome_store)]

    report = json.loads(subprocess.check_output(command))["outcomes"]
    assert report["sidecars"] == len(world["clusters"])
    assert not list(outcome_store.rglob("*.jsonl"))
    assert json.loads(subprocess.check_output(command))["outcomes"] == report

    index = us.OutcomeIndex(store_map=[(str(world["store"]), str(outcome_store))],
                            pinned_manifests={str(outcome_store): seal["manifest_sha256"]})
    entries = us.entries_for([str(world["data"])], "train") + us.entries_for([str(world["data"])], "calib")
    parts = [us.load_unified_part(entry, bs._Verified(), index) for entry in entries]
    expected, _ = _loaded(world)
    np.testing.assert_array_equal(bs.concat_parts(parts)["q_target"], expected["q_target"])
    assert set(index.manifests) == {str(outcome_store)}

    tampered = outcome_store / "shards" / "cluster-000000.json"
    tampered.chmod(0o600)
    tampered.write_bytes(tampered.read_bytes() + b"\n")
    refused = subprocess.run(command, capture_output=True, text=True)
    assert refused.returncode and "outcome member digest differs" in refused.stderr

    bad_source = source / "shards" / "cluster-000000.json"
    bad_source.write_bytes(bad_source.read_bytes() + b"\n")
    fresh = tmp_path / "fresh-outcomes"
    refused = subprocess.run([*command[:-1], str(fresh)], capture_output=True, text=True)
    assert refused.returncode and "outcome member digest differs" in refused.stderr
    assert not fresh.exists()


@pytest.mark.parametrize("fault", ["seed", "banker", "decisions", "sidecar_bytes"])
def test_the_join_refuses_a_sidecar_that_disagrees(world, tmp_path, fault):
    import shutil
    store = tmp_path / "stores" / "corpus"
    shutil.copytree(world["store"], store)
    man = json.loads((store / "manifest.json").read_text())
    side_p = store / man["shards"][0]["sidecar"]
    side = json.loads(side_p.read_text())
    if fault == "seed":
        side["rounds"][0]["seed"] += 1
    elif fault == "banker":
        side["rounds"][0]["banker"] = (side["rounds"][0]["banker"] + 1) % 4
    elif fault == "decisions":
        side["rounds"][0]["decisions"] += 1
    else:                                  # an edited outcome the manifest's sha does not cover
        side["rounds"][0]["attacker_points"] += 5
    side_p.write_text(json.dumps(side))
    if fault != "sidecar_bytes":
        man["shards"][0]["sidecar_sha256"] = hashlib.sha256(side_p.read_bytes()).hexdigest()
        (store / "manifest.json").write_text(json.dumps(man))
    recorded = str(world["store"])
    idx = us.OutcomeIndex(us.parse_store_map([f"{world['data']}@{recorded}={store}"]))
    e = [x for x in us.entries_for([str(world["data"])], "train") + us.entries_for([str(world["data"])], "calib")
         if 0 in np.load(x["path"])["cluster"]][0]
    with pytest.raises(us.UnifiedSeqError):
        us.load_unified_part(e, bs._Verified(), idx)


@pytest.mark.parametrize("fault", ["duplicate", "missing_mirror", "swapped_ids", "reverse"])
def test_outcome_join_checks_each_play_identity(world, tmp_path, fault):
    entry = us.entries_for([str(world["data"])], "train")[0].copy()
    with np.load(entry["path"]) as src:
        data = dict(src)
    with np.load(entry["hist"]) as src:
        history = dict(src)
    rows = np.arange(entry["rows"])
    mirror = (data["cluster"] == data["cluster"][0]) & (data["round_index"] == 0)
    a, b = rows[mirror][:2]
    if fault == "duplicate":
        rows[b] = a
    elif fault == "missing_mirror":
        rows = rows[~mirror]
    elif fault == "swapped_ids":
        data["decision"][[a, b]] = data["decision"][[b, a]]
    else:
        rows = rows[::-1]
    entry["rows"] = len(rows)
    for key, arrays, digest in (("path", {k: v[rows] for k, v in data.items()}, "sha256"),
                                ("hist", {k: v[rows] if k.startswith("row_") else v
                                          for k, v in history.items()}, "hist_sha256")):
        path = tmp_path / (key + ".npz")
        np.savez(path, **arrays)
        entry[key], entry[digest] = str(path), hashlib.sha256(path.read_bytes()).hexdigest()
    if fault == "reverse":
        assert len(us.load_unified_part(entry, bs._Verified(), us.OutcomeIndex())["q_target"]) == len(rows)
    else:
        with pytest.raises(us.UnifiedSeqError):
            us.load_unified_part(entry, bs._Verified(), us.OutcomeIndex())


def test_policy_targets_are_the_attempted_cards_and_lie_in_hand(world):
    part, _ = _loaded(world)
    b = _batch_of(part)
    t = b["pol_target"]
    hand = b["X"][:, :54] > 0
    assert (t.sum(-1) > 0).all() and not ((t > 0) & ~hand).any()
    failed = b["tok_f"][b["rr"], b["ply"], us._FAILED] > 0
    assert failed.any()
    assert np.array_equal(t[failed], b["tok_att"][b["rr"], b["ply"]][failed])
    # relabeled targets are the relabeled cards
    p = (1, 2, 3, 0)
    bp = _batch_of(part, perm=p)
    assert np.array_equal(bp["pol_target"], t[:, sp.card_gather(p)])
    assert np.array_equal(bp["q_target"], b["q_target"])


# ------------------------------------------------------------------ model

def _small_model(seed=0, **kw):
    torch.manual_seed(seed)
    m = us.build_unified(SMALL, **kw)
    # non-trivial head biases so a parity test cannot pass on zeros
    with torch.no_grad():
        for p in m.parameters():
            p.add_(0.01 * torch.randn_like(p))
    return m.eval()


def test_shapes_and_the_belief_head_is_the_served_networks(world):
    part, _ = _loaded(world)
    b = _batch_of(part)
    m = _small_model()
    tb = us.to_device(b, "cpu")
    with torch.no_grad():
        out = m(tb)
        ref = m.trunk(tb)
    B = len(b["X"])
    assert out["belief"].shape == (B, 54, 4) and out["q"].shape == (B, 204) and out["policy"].shape == (B, 54)
    assert torch.equal(out["belief"], ref)
    m.trunk.grouped_xattn = True
    with torch.no_grad():
        assert torch.allclose(m(tb)["belief"], ref, atol=1e-5)


def test_q_reads_the_actors_own_play_and_nothing_after_it(world):
    part, _ = _loaded(world)
    b = _batch_of(part)
    m = _small_model()
    i = int(np.flatnonzero((b["ply"] > 2) & (b["ply"] < b["tok_int"].shape[1] - 2))[0])
    r, ply = int(b["rr"][i]), int(b["ply"][i])
    with torch.no_grad():
        base = m(us.to_device(b, "cpu"))
    later = copy.deepcopy(b)
    later["tok_cards"][r, ply + 1:] = 0
    later["tok_f"][r, ply + 1:] = 0
    own = copy.deepcopy(b)
    own["tok_f"][r, ply] = own["tok_f"][r, ply] + 1.0
    with torch.no_grad():
        a = m(us.to_device(later, "cpu"))
        o = m(us.to_device(own, "cpu"))
    assert torch.allclose(a["q"][i], base["q"][i], atol=1e-6)
    assert torch.allclose(a["policy"][i], base["policy"][i], atol=1e-6)
    assert not torch.allclose(o["q"][i], base["q"][i], atol=1e-4)
    # the policy and belief heads read only the plays before the decision
    assert torch.allclose(o["policy"][i], base["policy"][i], atol=1e-6)
    assert torch.allclose(o["belief"][i], base["belief"][i], atol=1e-6)


def test_policy_detach_keeps_the_policy_loss_off_the_trunk(world):
    part, _ = _loaded(world)
    tb = us.to_device(_batch_of(part), "cpu")
    for detach in (False, True):
        m = _small_model(policy_detach=detach).train()
        L = us.losses(m, tb)
        (L["p_sum"] / L["rows"]).backward()
        g = m.trunk.encoder.layers[0].linear1.weight.grad
        moved = g is not None and float(g.abs().sum()) > 0
        assert moved != detach
        assert float(m.p_head[1].weight.grad.abs().sum()) > 0


# ------------------------------------------------------------------ numpy runtime

def test_numpy_runtime_matches_torch(world, tmp_path):
    part, _ = _loaded(world)
    b = _batch_of(part, perm=(3, 1, 0, 2))
    m = _small_model(seed=3)
    with torch.no_grad():
        out = m(us.to_device(b, "cpu"))
    sd = {k: v.detach().numpy() for k, v in m.state_dict().items()}
    trunk = {k[len("trunk."):]: v for k, v in sd.items() if k.startswith("trunk.")}
    heads = {k: v for k, v in sd.items() if not k.startswith("trunk.")}
    path = tmp_path / "u.npz"
    sha = un.save_package(path, m.config, trunk, heads, {"note": "test"})
    rt = un.load_unified_numpy(path, sha256=sha)
    with pytest.raises(un.UnifiedNumpyError):
        un.load_unified_numpy(path, sha256="0" * 64)
    qp = torch.softmax(out["q"].double(), -1).numpy()
    diffs = {"belief": 0.0, "policy": 0.0, "q": 0.0}
    for i in range(len(b["X"])):
        pre = un.batch_inputs(b, i, with_play=False)
        diffs["belief"] = max(diffs["belief"], float(np.abs(rt.belief_logits(pre) - out["belief"][i].numpy()).max()))
        diffs["policy"] = max(diffs["policy"], float(np.abs(rt.policy_logits(pre) - out["policy"][i].numpy()).max()))
        diffs["q"] = max(diffs["q"], float(np.abs(rt.q_probs(un.batch_inputs(b, i, with_play=True)) - qp[i]).max()))
        if i == 0:
            assert np.allclose(rt.belief_logits(pre), rt.trunk.logits(pre), atol=1e-6)
    assert max(diffs.values()) < PARITY_TOL, diffs


# ------------------------------------------------------------------ training CLI

def test_train_dryrun_seal_and_export(world, tmp_path):
    import shengji.ai.belief_numpy as bn
    torch.manual_seed(0)
    trunk = bs.build_model(**SMALL)
    init = tmp_path / "init.npz"
    bn.save_package(init, trunk.config, {k: v.detach().numpy() for k, v in trunk.state_dict().items()},
                    {"temperature": 1.0})
    common = ["train", "--data", str(world["data"]), "--init", str(init), "--threads", "1", "--loader-threads", "1",
              "--rounds-per-batch", "2", "--buffer-chunks", "1", "--calib-rows", "100000"]
    out = tmp_path / "run"
    assert us.main(common + ["--out", str(out), "--dryrun", "--dryrun-steps", "2"]) == 0
    assert "S134U DRYRUN OK" in (out / "dryrun.log").read_text() and not (out / "checkpoint.pt").exists()
    assert us.main(common + ["--out", str(out), "--init-sha256", "0" * 64]) == 1
    assert "S134U ABORT" in (out / "status.log").read_text()
    (out / "status.log").unlink()
    assert us.main(common + ["--out", str(out)]) == 0
    log = (out / "status.log").read_text()
    assert "S134U START" in log and "S134U DONE" in log and "INIT calib" in log
    inputs = json.loads((out / "inputs.json").read_text())
    assert inputs["init"]["sha256"] == us.sha256_file(init) and inputs["stores"]
    assert us.main(common + ["--out", str(out)]) == 2          # a sealed run is never re-run
    pkg = tmp_path / "u.npz"
    assert us.main(["export", "--ckpt", str(out / "best.pt"), "--out", str(pkg),
                    "--belief-ckpt", str(tmp_path / "belief.pt")]) == 0
    rt = un.load_unified_numpy(pkg)
    model, saved = bs.load_trained(str(tmp_path / "belief.pt"))
    assert model.config == rt.trunk.config
    assert us.main(["parity", "--ckpt", str(out / "best.pt"), "--pkg", str(pkg), "--sha256", rt.package_sha256,
                    "--data", str(world["data"]), "--split", "train", "--rows", "50"]) == 0
    assert us.main(["parity", "--ckpt", str(out / "best.pt"), "--pkg", str(pkg), "--data", str(world["data"]),
                    "--split", "train", "--rows", "50", "--tol", "0"]) == 1


def _declare_leg_fixture(tmp_path, data):
    from shengji.harvest.trajectory import MANIFEST_SCHEMA, SHARD_SCHEMA, DEFAULT_ROUND_MIX
    from shengji.harvest.rebuild import deck_from_seed
    from shengji.train.data import deal_key

    split = json.loads((data / "manifest.json").read_bytes())["split"]
    teacher = {"model_sha": "a" * 64}
    store = tmp_path / "declare-store"
    (store / "shards").mkdir(parents=True)
    shards, eligible = [], 0
    seed0, count, run_id = 12001, 12, "fixture-rt6-declare"
    for cluster in range(count):
        seed = seed0 + cluster
        key = deal_key(deck_from_seed("2", None, seed))
        relative = f"shards/cluster-{cluster:06d}.json"
        digest = "b" * 64
        if bl.split_of(key, split["calib"], split["test"]) == "train":
            eligible += 1
            actor = dict(seat=2, final=False, trump_rank="2", banker=None,
                         hand=["S2"], hand_sizes=[0, 0, 1, 0], declaration=None,
                         declarations=[], passed=[])
            candidates = [dict(banker=2, trump="S", cards="S2"),
                          dict(banker=0, trump="flip", cards="PASS")]
            row = dict(actor=actor, candidates=candidates, choice="PASS", values=[0.0, cluster / 10])
            capture = dict(model_sha=teacher["model_sha"],
                           rounds=[dict(mirror=mirror, seed=seed, rows=[row], seconds=0.1)
                                   for mirror in (0, 1)])
            sidecar = store / relative
            sidecar.write_text(json.dumps(dict(schema=SHARD_SCHEMA, run_id=run_id, cluster=cluster,
                                               seed=seed, declare_teacher=capture)))
            digest = us.sha256_file(sidecar)
        shards.append(dict(cluster=cluster, seed=seed, sidecar=relative, sidecar_sha256=digest))
    assert 2 < eligible < count
    manifest = store / "manifest.json"
    config = dict(run_id=run_id, seed0=seed0, round_mix=DEFAULT_ROUND_MIX, declare_teacher=teacher)
    manifest.write_text(json.dumps(dict(schema=MANIFEST_SCHEMA, config=config, run_id=run_id,
                                        seed0=seed0, clusters=count, rounds=count * 2, shards=shards)))
    terminal = tmp_path / "declare-terminal.json"
    terminal.write_text(json.dumps(dict(
        status="completed", returncode=0, lock_retained=False,
        leg_seal=dict(manifest_sha256=us.sha256_file(manifest), run_id=run_id,
                      seed0=seed0, rounds=count * 2))))
    excluded = tmp_path / "declare-heldout.txt"
    excluded.write_text("deck:" + "f" * 64 + "\n")
    args = ["--declare-leg", str(store), str(terminal), us.sha256_file(terminal),
            "--declare-model-sha", teacher["model_sha"], "--declare-excluded-keys",
            str(excluded), us.sha256_file(excluded), "--declare-weight", "0.3",
            "--declare-width", "32", "--declare-deals-per-step", "1"]
    return args, eligible


@pytest.mark.parametrize("joint_declare", [False, True])
def test_a_stopped_run_resumes_to_the_uninterrupted_runs_weights(world, tmp_path, joint_declare):
    import shengji.ai.belief_numpy as bn
    data = extract_dir(world["store"], tmp_path / "x1", calib=0.5, task_clusters=1)
    assert len(us.entries_for([str(data)], "train")) >= 2
    torch.manual_seed(0)
    trunk = bs.build_model(**SMALL)
    init = tmp_path / "init.npz"
    bn.save_package(init, trunk.config, {k: v.detach().numpy() for k, v in trunk.state_dict().items()},
                    {"temperature": 1.0})
    common = ["train", "--data", str(data), "--init", str(init), "--threads", "1", "--loader-threads", "1",
              "--rounds-per-batch", "1", "--buffer-chunks", "1", "--save-every", "0", "--head-warmup-buffers", "1"]
    if joint_declare:
        declare_args, eligible = _declare_leg_fixture(tmp_path, data)
        common.extend(declare_args)
    whole, cut = tmp_path / "whole", tmp_path / "cut"
    assert us.main(common + ["--out", str(whole)]) == 0
    cut.mkdir()
    (cut / "STOP").touch()
    assert us.main(common + ["--out", str(cut)]) == 3
    assert "STOPPED" in (cut / "status.log").read_text()
    (cut / "STOP").unlink()
    if joint_declare:
        interrupted = torch.load(cut / "checkpoint.pt", weights_only=False)
        assert interrupted["state"]["declare_cursor"] > 0
        assert us.main(common + ["--out", str(cut), "--declare-weight", "0.4"]) == 1
    assert us.main(common + ["--out", str(cut), "--q-weight", "2.0"]) == 1          # another recipe refuses
    assert us.main(common + ["--out", str(cut)]) == 0
    log = (cut / "status.log").read_text()
    assert "RESUME epoch 0 buffer 1" in log and "S134U DONE" in log
    a = torch.load(whole / "best.pt", weights_only=False)["model"]
    b = torch.load(cut / "best.pt", weights_only=False)["model"]
    assert all(torch.equal(a[k], b[k]) for k in a)
    if joint_declare:
        assert json.loads((cut / "inputs.json").read_text())["declare_train_deals"] == eligible
        finished = torch.load(cut / "checkpoint.pt", weights_only=False)
        reference = torch.load(whole / "checkpoint.pt", weights_only=False)
        assert finished["state"]["declare_cursor"] == reference["state"]["declare_cursor"]
        assert "declare_head.0.weight" in b

        from shengji.train.data import deal_key

        for split in ("train", "calib"):
            entry = us.entries_for([str(data)], split)[0]
            with np.load(entry["path"], allow_pickle=False) as part:
                seed = int(part["seed"][0])
            deck = next(records[0]["deck"] for records in world["clusters"] if records[0]["round_seed"] == seed)
            overlap = deal_key(deck)
            exclude = tmp_path / f"overlap-{split}.txt"
            exclude.write_text(overlap + "\n")
            args = common.copy()
            start = args.index("--declare-excluded-keys") + 1
            args[start:start + 2] = [str(exclude), us.sha256_file(exclude)]
            out = tmp_path / f"overlap-{split}"
            assert us.main(args + ["--out", str(out)]) == 1
            assert "joint declare holdout deal appears in play training or calibration" in (
                out / "status.log").read_text()
            assert not (out / "best.pt").exists()


def test_joint_declare_runs_through_full_readout_and_exports_both_consumers(world, tmp_path, monkeypatch):
    from shengji import seeds
    from shengji.ai.unified_readout_numpy import load_unified_readout_numpy
    from shengji.train import declare_aux, r55_declare_labels as historical
    from shengji.train.belief_labels import split_of
    from shengji.train.declare_aux import export_payload
    from shengji.train.seed_clearance import key_for_seed

    data = extract_dir(world["store"], tmp_path / "x", calib=0.5, task_clusters=1)
    calibration = extract_dir(world["store"], tmp_path / "y", calib=0.6, task_clusters=1)
    declare_args, _ = _declare_leg_fixture(tmp_path, data)
    model_sha = declare_args[declare_args.index("--declare-model-sha") + 1]
    seed = next(seed for seed in range(2675000000, 2675000030) if split_of(key_for_seed(seed), 0.6, 0) == "train")
    registry = tmp_path / "history-seeds.json"
    seeds.check_and_register(name="r55-loop-tranche-fixture", purpose="trajectory", seed0=seed, clusters=1,
                             refuse=None, path=registry)
    monkeypatch.setenv("SHENGJI_SEED_WINDOWS", str(registry))
    leg = historical.Leg("r55-fixture", seed, seed + 1)
    directory = tmp_path / leg.name
    directory.mkdir()
    actor = dict(seat=2, final=False, trump_rank="2", banker=None, hand=["S2"],
                 hand_sizes=[0, 0, 1, 0], declaration=None, declarations=[], passed=[])
    ballot = dict(actor=actor, candidates=[dict(banker=2, trump="S", cards="S2"),
                                          dict(banker=0, trump="flip", cards="PASS")],
                  choice="PASS", values=[0.0, 0.25])
    packet = dict(kind=historical.KIND, leg=leg.name, shard=0, model_sha=model_sha,
                  deals=[dict(seed=seed, key=key_for_seed(seed), rows=[ballot, ballot], mirror_counts=[1, 1])])
    (directory / historical.shard_name(0)).write_text(json.dumps(packet))
    seal = historical.seal_leg(directory, leg, model_sha)
    inventory = tmp_path / "inventory.json"
    manifests = tmp_path / "manifests.json"
    span = [seed, seed + 1]
    inventory.write_text(json.dumps({leg.name: dict(span=span, recipe=historical.SPAN_RECIPE, sha256="c" * 64)}))
    manifests.write_text(json.dumps({leg.name: dict(seed0=seed, clusters=1, rounds=2,
                                                   seed_window=dict(span=span), sha256="c" * 64)}))
    prefix = tmp_path / "prefix.json"
    pins = dict(model_sha=model_sha, fresh_sha="e" * 64, inventory_sha=us.sha256_file(inventory),
                source_manifests_sha=us.sha256_file(manifests))
    prefix_sha = historical.seal_checkpoint(prefix, "final", [leg], {leg.name: seal}, **pins)
    declare_args += ["--declare-r55-prefix", str(tmp_path), str(prefix), prefix_sha, str(inventory),
                     pins["inventory_sha"], str(manifests), pins["source_manifests_sha"], pins["fresh_sha"]]
    historical_reads = []
    detach_modes = []
    loss_terms = declare_aux.auxiliary_loss_terms

    def observe_loss(*args, detach_trunk, **kwargs):
        detach_modes.append(detach_trunk)
        return loss_terms(*args, detach_trunk=detach_trunk, **kwargs)

    monkeypatch.setattr(declare_aux, "auxiliary_loss_terms", observe_loss)
    original_read = historical.HistoricalLeg.read

    def observe_read(source, index):
        historical_reads.append(index)
        return original_read(source, index)

    monkeypatch.setattr(historical.HistoricalLeg, "read", observe_read)
    torch.manual_seed(7)
    initializer = ur.build(SMALL)
    checkpoint = tmp_path / "readout.pt"
    torch.save(dict(schema=ur.CKPT_SCHEMA, config=initializer.config,
                    model=initializer.state_dict()), checkpoint)
    digest = us.sha256_file(checkpoint)
    argv = ["train", "--data", str(data), "--calib-data", str(calibration),
            "--init-readout-ckpt", str(checkpoint), "--init-sha256", digest,
            "--threads", "1", "--loader-threads", "1", "--rounds-per-batch", "2", "--microbatch-rounds", "1",
            "--head-warmup-buffers", "1", "--buffer-chunks", "1", "--report-buffer", "1",
            "--save-every", "0", *declare_args]
    wrong = argv.copy()
    wrong[wrong.index("--init-sha256") + 1] = "0" * 64
    rejected = tmp_path / "wrong"
    assert ur.main([*wrong, "--out", str(rejected)]) == 1
    assert "init readout sha256" in (rejected / "status.log").read_text()

    blocked_keys = tmp_path / "historical-overlap.txt"
    blocked_keys.write_text(key_for_seed(seed) + "\n")
    blocked = argv.copy()
    position = blocked.index("--declare-excluded-keys") + 1
    blocked[position:position + 2] = [str(blocked_keys), us.sha256_file(blocked_keys)]
    blocked_out = tmp_path / "historical-overlap"
    assert ur.main([*blocked, "--out", str(blocked_out)]) == 1
    assert "historical declare labels contain a duplicate or excluded deal" in (blocked_out / "status.log").read_text()
    assert not historical_reads

    seen = []
    evaluate = ur.evaluate

    def check_initializer(model, *args, **kwargs):
        if not seen:
            for name, weight in initializer.state_dict().items():
                assert torch.equal(model.state_dict()[name], weight)
            assert hasattr(model, "declare_head")
        seen.append(True)
        return evaluate(model, *args, **kwargs)

    monkeypatch.setattr(ur, "evaluate", check_initializer)
    out = tmp_path / "joint"
    out.mkdir()
    (out / "STOP").touch()
    assert ur.main([*argv, "--out", str(out)]) == 3
    stopped = torch.load(out / "checkpoint.pt", weights_only=False)
    assert stopped["state"]["declare_cursor"] > 0
    assert stopped["state"]["epoch_declare_sums"][2] > 0
    report = json.loads((out / "epoch-1-buffer-1.json").read_text())["train"]
    assert report["declare_ballots"] == stopped["state"]["epoch_declare_sums"][2]
    assert report["declare_choice_ce"] > 0 and report["declare_value_mse"] > 0
    assert detach_modes and all(detach_modes)
    assert stopped["run"]["declare"]["split"]["calib"] == 0.6
    (out / "STOP").unlink()
    assert ur.main([*argv, "--out", str(out)]) == 0
    final = torch.load(out / "checkpoint.pt", weights_only=False)
    assert final["state"]["declare_cursor"] > stopped["state"]["declare_cursor"]
    assert not detach_modes[-1]
    train = final["state"]["history"][-1]["train"]
    assert train["declare_ballots"] > stopped["state"]["epoch_declare_sums"][2]
    assert train["declare_candidates"] >= train["declare_ballots"]
    assert train["declare_choice_ce"] > 0 and train["declare_value_mse"] > 0
    assert any("declare_ballots" in line for line in (out / "status.log").read_text().splitlines() if " EPOCH " in line)
    assert historical_reads == [0]
    for name in ("trunk.card_feat.weight", "q_head.1.weight", "p_head.1.weight", "readout.value.weight"):
        assert not torch.equal(final["model"][name], initializer.state_dict()[name])

    fitted = out / "best.pt"
    cache = tmp_path / "cache"
    cache_args = ["cache", "--ckpt", str(fitted), "--data", str(data), "--calib-data", str(calibration),
                  "--out", str(cache), "--workers", "2", "--group-chunks", "1", "--threads", "1"]
    polish = tmp_path / "polish"
    polish_args = ["polish", "--ckpt", str(fitted), "--cache", str(cache), "--out", str(polish),
                   "--epochs", "1", "--threads", "1", "--batch", "64", "--epoch-checkpoint"]
    assert ur.main([*cache_args, "--worker", "0"]) == 0
    with pytest.raises(ur.UnifiedReadoutError, match="missing a worker receipt"):
        ur.main(polish_args)
    assert ur.main([*cache_args, "--worker", "1"]) == 0
    shards = list(cache.glob("train-*.npz"))
    assert len(shards) == 2
    witness = {shard.name: shard.stat().st_ino for shard in shards}
    assert ur.main([*cache_args, "--worker", "0"]) == 0
    assert {shard.name: shard.stat().st_ino for shard in shards} == witness

    wrong_polish = polish_args.copy()
    wrong_polish[wrong_polish.index("--ckpt") + 1] = str(checkpoint)
    with pytest.raises(ur.UnifiedReadoutError, match="exact checkpoint and holdout"):
        ur.main(wrong_polish)

    entry = us.entries_for([str(calibration)], "calib")[0]
    with np.load(entry["path"], allow_pickle=False) as part:
        key = key_for_seed(int(part["seed"][0]))
    keys = tmp_path / "bad-cache-keys.txt"
    keys.write_text(key + "\n")
    poisoned = torch.load(fitted, weights_only=False)
    poisoned["run"]["declare"]["excluded_keys"] = [str(keys), us.sha256_file(keys)]
    bad_checkpoint = tmp_path / "overlap.pt"
    torch.save(poisoned, bad_checkpoint)
    bad_cache = cache_args.copy()
    bad_cache[bad_cache.index("--ckpt") + 1] = str(bad_checkpoint)
    bad_output = tmp_path / "bad-cache"
    bad_cache[bad_cache.index("--out") + 1] = str(bad_output)
    with pytest.raises(us.UnifiedSeqError, match="holdout deal appears"):
        ur.main([*bad_cache, "--worker", "0"])
    assert not (bad_output / "DONE.0").exists()

    assert ur.main(polish_args) == 0
    selected = polish / "best.pt"
    trained, _ = ur.load_checkpoint(selected)
    original, _ = ur.load_checkpoint(fitted)
    for left, right in zip(original.declare_head.parameters(), trained.declare_head.parameters(), strict=True):
        assert torch.equal(left, right)

    full, portable, head = [tmp_path / name for name in ("full.npz", "portable.npz", "declare.json")]
    assert ur.main(["export", "--ckpt", str(selected), "--out", str(full), "--temperature", "1.0",
                    "--declare-package-out", str(portable), "--declare-out", str(head)]) == 0
    play = load_unified_readout_numpy(full)
    declare = un.load_unified_numpy(portable)
    assert declare.metadata["readout_package_sha256"] == play.package_sha256
    assert declare.metadata["declare"]["play_holdout_checked"] is True
    assert declare.metadata["declare"]["r55_checkpoint_sha256"] == prefix_sha
    selection = declare.metadata["declare"]
    best = torch.load(fitted, weights_only=False)["run"]["declare"]
    assert selection["deals_seen"] == best["deals_seen"] > 0
    assert selection["split"] == best["split"] and selection["split"]["calib"] == 0.6
    assert selection["deals_per_step"] == best["deals_per_step"]
    assert play.trunk.w.keys() == declare.trunk.w.keys()
    for name in play.trunk.w:
        np.testing.assert_array_equal(play.trunk.w[name], declare.trunk.w[name])
    assert json.loads(head.read_bytes()) == export_payload(trained.declare_head, declare.package_sha256)


def test_store_map_rules_are_per_extract_dir():
    rules = us.parse_store_map(["/x/perf-v1@/root/=/fleet/perf/", "/root/=/fleet/cloud/"])
    idx = us.OutcomeIndex(rules)
    assert idx.resolve("/root/y/corpus", "/x/perf-v1/part-00") == "/fleet/perf/y/corpus"
    assert idx.resolve("/root/y/corpus", "/x/cloud-v1/part-00") == "/fleet/cloud/y/corpus"
    assert idx.resolve("/elsewhere/corpus", "/x/perf-v1") == "/elsewhere/corpus"
    with pytest.raises(us.UnifiedSeqError):
        us.parse_store_map(["no-equals"])


@pytest.mark.parametrize("change", ["head_warmup_buffers", "buffer_chunks", "weight_decay", "input_manifest"])
def test_a_resume_refuses_a_changed_recipe_or_input_before_any_update(world, tmp_path, change):
    import shengji.ai.belief_numpy as bn
    data = extract_dir(world["store"], tmp_path / "x", calib=0.5, task_clusters=1)
    torch.manual_seed(0)
    trunk = bs.build_model(**SMALL)
    init = tmp_path / "init.npz"
    bn.save_package(init, trunk.config, {k: v.detach().numpy() for k, v in trunk.state_dict().items()},
                    {"temperature": 1.0})
    common = ["train", "--data", str(data), "--init", str(init), "--threads", "1", "--loader-threads", "1",
              "--rounds-per-batch", "1", "--buffer-chunks", "1", "--save-every", "0", "--head-warmup-buffers", "1"]
    out = tmp_path / "run"
    out.mkdir()
    (out / "STOP").touch()
    assert us.main(common + ["--out", str(out)]) == 3
    (out / "STOP").unlink()
    before = (out / "checkpoint.pt").read_bytes()
    extra = {"head_warmup_buffers": ["--head-warmup-buffers", "2"], "buffer_chunks": ["--buffer-chunks", "2"],
             "weight_decay": ["--weight-decay", "0.02"], "input_manifest": []}[change]
    inputs = out / "inputs.json"
    original = inputs.read_bytes()
    if change == "input_manifest":                  # the chunks the run recorded are not the chunks seen now
        rec = json.loads(original)
        rec["chunk_sha256_digest"] = "0" * 64
        inputs.write_text(json.dumps(rec))
    assert us.main(common + ["--out", str(out)] + extra) == 1
    log = (out / "status.log").read_text()
    assert "S134U ABORT" in log and "resume:" in log and "RESUME" not in log and "S134U DONE" not in log
    assert (out / "checkpoint.pt").read_bytes() == before              # the refusal touched nothing
    inputs.write_bytes(original)
    assert us.main(common + ["--out", str(out)]) == 0                   # the unchanged recipe still resumes
    log = (out / "status.log").read_text()
    assert "RESUME epoch 0 buffer 1" in log and "S134U DONE" in log


def test_the_init_gate_refuses_before_any_update_and_on_a_resume_with_another_init(world, tmp_path):
    import shengji.ai.belief_numpy as bn
    data = extract_dir(world["store"], tmp_path / "x", calib=0.5, task_clusters=1)
    torch.manual_seed(0)
    trunk = bs.build_model(**SMALL)
    init = tmp_path / "init.npz"
    bn.save_package(init, trunk.config, {k: v.detach().numpy() for k, v in trunk.state_dict().items()},
                    {"temperature": 1.0})
    common = ["train", "--data", str(data), "--init", str(init), "--threads", "1", "--loader-threads", "1",
              "--rounds-per-batch", "1", "--buffer-chunks", "1", "--save-every", "0", "--head-warmup-buffers", "1"]
    wrong = tmp_path / "wrong"
    assert us.main(common + ["--out", str(wrong), "--expect-init-belief-ll", "0.5"]) == 1
    log = (wrong / "status.log").read_text()
    assert "S134U ABORT" in log and "does not round" in log and "epoch 1 buffer" not in log
    assert not (wrong / "checkpoint.pt").exists() and not (wrong / "best.pt").exists()
    line = next(x for x in log.splitlines() if " INIT calib " in x)
    ll = json.loads(line.split(" INIT calib ", 1)[1])["belief_ll"]
    expect = ["--expect-init-belief-ll", f"{ll:.5f}"]
    out = tmp_path / "run"
    out.mkdir()
    (out / "STOP").touch()
    assert us.main(common + ["--out", str(out)] + expect) == 3        # the matching INIT trains on
    (out / "STOP").unlink()
    ck = out / "checkpoint.pt"
    good = ck.read_bytes()
    for bad in (float("nan"), "0.98782", ll + 0.01):
        saved = torch.load(ck, weights_only=False)
        saved["state"]["init_calib"]["belief_ll"] = bad
        torch.save(saved, ck)
        assert us.main(common + ["--out", str(out)] + expect) == 1
        assert "RESUME" not in (out / "status.log").read_text()
        ck.write_bytes(good)
    assert us.main(common + ["--out", str(out)] + expect) == 0
    log = (out / "status.log").read_text()
    assert "RESUME epoch 0 buffer 1" in log and "S134U DONE" in log


def test_check_init_belief_ll_rules():
    us.check_init_belief_ll({"belief_ll": 0.9878241464563413}, 0.98782)
    us.check_init_belief_ll({}, None)
    for bad in ({"belief_ll": 0.97}, {"belief_ll": float("inf")}, {"belief_ll": None}, {}, None):
        with pytest.raises(us.UnifiedSeqError):
            us.check_init_belief_ll(bad, 0.98782)


def _candidate_fixture(world, entry, tmp_path, *, distinct_deals=False):
    from shengji.harvest.legal import enumerate_legal
    from shengji.harvest.rebuild import state_for_record
    from shengji.train import search_free_play as sf

    verified = bs._Verified()
    part = us.load_unified_part(entry, verified, us.OutcomeIndex())
    tokens, row, slot, mean, played = [], [], [], [], []
    for i, ply in enumerate(part["row_ply"]):
        if distinct_deals and row and part["deal"][i] == part["deal"][row[0]]:
            continue
        if ply not in (0, 4):
            continue
        records = bl.game_order(world["clusters"][part["cluster"][i]])
        rec = records[part["decision"][i]]
        rnd = state_for_record(rec)
        seat = rec["seat"]
        actions = enumerate_legal(rnd, seat, cap=20).actions
        if len(actions) < 2:
            continue
        alternatives = [a for a in actions if Counter(a) != Counter(rec["action"])]
        needed = 2 if row else 1
        if len(alternatives) < needed:
            continue
        for j, action in enumerate([rec["action"], *alternatives[:needed]]):
            tokens.append(sf.candidate_token(rnd, seat, action))
            row.append(i)
            slot.append(j)
            mean.append(0.2 * j)
            played.append(j == 0)
        if len(set(row)) == 2:
            break
    assert len(set(row)) == 2
    key = hashlib.sha256((str(entry["dir"]) + "|" + entry["sha256"]).encode()).hexdigest()[:20]
    arrays = dict(zip(("tok_int", "tok_f", "tok_cards", "tok_att"), map(np.stack, zip(*tokens))))
    shard = tmp_path / (key + ".npz")
    data = dict(n_rows=len(part["X"]), row=row, slot=slot, mean=mean, played=played, **arrays)
    np.savez(shard, **data)
    return shard, data, tokens, rnd, seat


def test_fixed_trunk_candidate_update_exports_served_scores(world, tmp_path, monkeypatch):
    from shengji.train import search_free_head as trainer
    from shengji.train import search_free_play as sf
    from shengji.train import unified_readout

    entry = us.entries_for([str(world["data"])], "train")[0]
    shard, data, tokens, rnd, seat = _candidate_fixture(world, entry, tmp_path)
    verified = bs._Verified()
    b, c = next(trainer.candidate_batches(entry, tmp_path, verified, rounds_per_batch=16))
    torch.manual_seed(5)
    m = unified_readout.build(SMALL).eval()
    head = trainer.build_head(m.config["trunk"])
    before = {k: v.clone() for k, v in m.state_dict().items()}
    pred = trainer.score_batch(m, head, b, c)
    opt = torch.optim.SGD(head.parameters(), lr=0.01)
    reference = copy.deepcopy(head)
    def full_summary(x):
        for layer in reference.layers:
            x = layer(x)
        return x[:, 0]

    monkeypatch.setattr(reference, "_summary", full_summary)
    full = trainer.score_batch(m, reference, b, c)
    torch.testing.assert_close(torch.stack(pred), torch.stack(full), atol=1e-5, rtol=1e-5)
    trainer.candidate_loss(*full, c).backward()
    torch.optim.SGD(reference.parameters(), lr=0.01).step()
    group_sizes, trunk_calls = [], []
    with head.register_forward_pre_hook(lambda _, args: group_sizes.append(len(args[0]))), \
            m.trunk.encoder.register_forward_pre_hook(lambda *_: trunk_calls.append(1)):
        assert trainer.fit_shard(m, head, opt, entry, tmp_path, verified,
                                 rounds_per_batch=16, candidate_target=2) == 2
    assert group_sizes == [2, 3] and trunk_calls == [1]
    for actual, expected in zip(head.parameters(), reference.parameters()):
        torch.testing.assert_close(actual.grad, expected.grad, atol=1e-5, rtol=1e-5)
        torch.testing.assert_close(actual, expected, atol=1e-6, rtol=1e-5)
    assert all(p.grad is None for p in m.parameters())
    assert all(torch.equal(v, before[k]) for k, v in m.state_dict().items())
    with torch.no_grad():
        after = torch.stack(trainer.score_batch(m, head, b, c)).numpy()
    assert not np.allclose(after, torch.stack(pred).detach().numpy())
    path = tmp_path / "sf.npz"
    sha = trainer.export(path, m, head, {})
    runtime = sf.load_package(path, sha256=sha)
    for i in range(len(b["X"])):
        inp = un.batch_inputs(b, i, with_play=False)
        keep = c["row"] == i
        ballot = [tokens[k] for k in np.flatnonzero(keep)]
        live = runtime.score(inp, runtime.trunk_states(inp), ballot)
        np.testing.assert_allclose(live, after[:, keep], atol=1e-4, rtol=1e-4)

    from shengji.harvest.legal import is_legal
    from shengji.train import relaxed_play as rp
    for builder in (rp.build_casual, rp.build_beginner):
        bot = builder(tbl.HeuristicBot(), path, seed=17, sha256=sha)
        assert is_legal(rnd, seat, bot.decide_play(rnd, seat))
        assert bot.last_decision_record["schema"] == rp.RECORD_SCHEMA

    from shengji.ai import unified_readout_numpy as rn
    from shengji.api import server
    from shengji.train import unified_serving

    trunk_path = tmp_path / "advanced.npz"
    readout = {k: v.detach().numpy() for k, v in m.readout.state_dict().items()}
    pin = rn.save_package(trunk_path, m.config, runtime.unified.trunk.w, runtime.unified.h, readout, {})
    shared = unified_serving.load_unified(str(trunk_path), pin)
    head_path = tmp_path / "head.npz"
    head_sha = trainer.export(head_path, m, head, {}, shared_unified=shared)
    with np.load(head_path) as z:
        assert str(z["unified_sha256"]) == pin
        assert not any(k.startswith(("w:", "h:", "r:")) for k in z.files)
    assert head_path.stat().st_size < path.stat().st_size
    monkeypatch.setattr(server, "RELAXED_SF_PACKAGE", str(head_path))
    monkeypatch.setattr(server, "RELAXED_SF_SHA256", head_sha)
    served = tbl.HeuristicBot()
    served.unified_prior_model = shared
    for builder in (server.make_relaxed_bot, server.make_beginner_bot):
        bot = builder(served, seed=17)
        attached = bot.player.model
        assert attached.unified is shared
        np.testing.assert_array_equal(attached.score(inp, attached.trunk_states(inp), ballot), live)
        assert is_legal(rnd, seat, bot.decide_play(rnd, seat))
        assert bot.last_decision_record["schema"] == rp.RECORD_SCHEMA

    from shengji.ai import registry
    monkeypatch.setattr(registry, "REGISTRY", {**registry.REGISTRY, "fixture-base": lambda: served})
    monkeypatch.setenv("SHENGJI_BOT", "fixture-base")
    monkeypatch.setenv(sf.ENV_CKPT, str(head_path))
    monkeypatch.setenv(sf.ENV_SHA256, head_sha)
    registry._register_search_free_from_env()
    name = f"fixture-base-{sf.TOKEN}{head_sha[:8]}"
    registered = registry.make_bot(name, seed=17)
    assert registered.model.unified is shared
    assert registry.make_bot(name, seed=18).model is registered.model
    assert is_legal(rnd, seat, registered.decide_play(rnd, seat))
    assert registered.last_decision_record["schema"] == sf.DECISION_SCHEMA

    # A different loaded package with identical weights is still a different runtime pin.
    other_path = tmp_path / "other.npz"
    other_pin = rn.save_package(other_path, m.config, runtime.unified.trunk.w, runtime.unified.h, readout, {"other": True})
    served.unified_prior_model = unified_serving.load_unified(str(other_path), other_pin)
    with pytest.raises(sf.SearchFreeError, match="pinned unified model"):
        registry.make_bot(name, seed=17)
    assert server.make_relaxed_bot(served, seed=17) is served
    del served.unified_prior_model
    assert server.make_beginner_bot(served, seed=17) is served
    with torch.no_grad():
        next(m.p_head.parameters()).add_(0.01)
    with pytest.raises(ValueError, match="training and serving weights differ"):
        trainer.export(tmp_path / "wrong.npz", m, head, {}, shared_unified=shared)

    data["played"] = np.asarray(data["slot"]) == 1
    np.savez(shard, **data)
    with pytest.raises(ValueError, match="recorded attempt"):
        next(trainer.candidate_batches(entry, tmp_path, verified))

def test_candidate_scores_use_only_completed_plays_and_ignore_targets(world, tmp_path):
    from shengji.train import search_free_head as trainer
    from shengji.train import unified_readout

    entry = us.entries_for([str(world["data"])], "train")[0]
    _candidate_fixture(world, entry, tmp_path)
    batch, ballot = next(trainer.candidate_batches(entry, tmp_path, bs._Verified(), rounds_per_batch=16))
    torch.manual_seed(5)
    model = unified_readout.build(SMALL).eval()
    head = trainer.build_head(model.config["trunk"]).eval()

    @torch.no_grad()
    def scores(b, c):
        return torch.stack(trainer.score_batch(model, head, b, c))

    original = scores(batch, ballot)
    decision = int(np.argmax(batch["ply"]))
    ply = batch["ply"][decision]
    assert ply > 0
    rr = batch["rr"][decision]
    keep = ballot["row"] == decision
    later = {key: value.copy() for key, value in batch.items()}
    for key in ("tok_f", "tok_cards", "tok_att"):
        later[key][rr, ply:] = 1 - later[key][rr, ply:]
    later["tok_int"][rr, ply:, 0] = (later["tok_int"][rr, ply:, 0] + 1) % 4
    later["Y"] = np.roll(later["Y"], 1, axis=-1)
    other_targets = dict(ballot, mean=-ballot["mean"], played=~ballot["played"])
    torch.testing.assert_close(scores(later, other_targets)[:, keep], original[:, keep], rtol=0, atol=0)

    later["tok_f"][rr, ply - 1] += 1
    assert not torch.allclose(scores(later, other_targets)[:, keep], original[:, keep])


def test_candidate_schedule_recovers_from_an_interrupted_update(world, tmp_path, monkeypatch):
    from shengji.ai import unified_readout_numpy as rn
    from shengji.train import search_free_head as trainer
    from shengji.train import search_free_schedule as schedule
    from shengji.train import unified_readout

    m = unified_readout.build(SMALL).eval()
    base = tmp_path / "base.npz"
    weights = {k: v.detach().numpy() for k, v in m.state_dict().items()}
    pin = rn.save_package(base, m.config, {k[6:]: v for k, v in weights.items() if k.startswith("trunk.")},
                          {k: v for k, v in weights.items() if k.startswith(("p_head.", "q_head."))},
                          {k[8:]: v for k, v in weights.items() if k.startswith("readout.")}, {})
    sums = tmp_path / "SHA256SUMS"
    entries = us.entries_for([str(world["data"])], "train")
    lines = []
    for entry in entries:
        shard, _, _, rnd, seat = _candidate_fixture(world, entry, tmp_path)
        lines.append(f"{us.sha256_file(shard)}  {shard.name}")
    sums.write_text("\n".join(lines))
    args = ["--base", str(base), "--sha256", pin, "--data", str(world["data"]),
            "--candidates", str(tmp_path), "--candidate-sums", str(sums), "--seed", "7",
            "--epochs", "2", "--lr", "0.0005", "--threads", "1"]
    clean, resumed = tmp_path / "clean", tmp_path / "resumed"
    assert schedule.main(args + ["--out", str(clean)]) == 0
    calls = []
    fit = trainer.fit_shard

    def interrupt(*a, **kw):
        decisions = fit(*a, **kw)
        calls.append(a[3]["sha256"])
        if len(calls) == 2:
            raise InterruptedError("fixture stopped before checkpoint")
        return decisions

    import fcntl
    resumed.mkdir()
    with (resumed / ".writer.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(BlockingIOError):
            schedule.main(args + ["--out", str(resumed)])
    assert not (resumed / "checkpoint.pt").exists()
    with monkeypatch.context() as patch:
        patch.setattr(trainer, "fit_shard", interrupt)
        with pytest.raises(InterruptedError):
            schedule.main(args + ["--out", str(resumed)])
    assert torch.load(resumed / "checkpoint.pt", weights_only=True)["next_shard"] == 1
    assert not (resumed / "head.npz").exists()
    with pytest.raises(ValueError, match="different training recipe"):
        schedule.main(args + ["--lr", "0.01", "--out", str(resumed)])
    blob = shard.read_bytes()
    shard.write_bytes(blob + b"modified")
    with pytest.raises(bs.BeliefSeqError, match="sha256 mismatch"):
        schedule.main(args + ["--out", str(tmp_path / "bad-data")])
    assert not (tmp_path / "bad-data/head.npz").exists()
    shard.write_bytes(blob)
    assert schedule.main(args + ["--out", str(resumed)]) == 0
    a, b = [torch.load(d / "checkpoint.pt", weights_only=True) for d in (clean, resumed)]
    assert a["next_shard"] == b["next_shard"] == len(entries) * 2
    assert a["decisions"] == b["decisions"] == len(entries) * 4
    assert all(torch.equal(v, b["head"][k]) for k, v in a["head"].items())
    for k, state in a["optimizer"]["state"].items():
        for key, v in state.items():
            assert torch.equal(v, b["optimizer"]["state"][k][key])
    from shengji.harvest.legal import is_legal
    from shengji.train import relaxed_play as rp
    sha = us.sha256_file(resumed / "head.npz")
    assert us.sha256_file(clean / "head.npz") == sha
    served = tbl.HeuristicBot()
    served.unified_prior_model = rn.load_unified_readout_numpy(base, pin)
    for builder in (rp.build_casual, rp.build_beginner):
        bot = builder(served, resumed / "head.npz", seed=7, sha256=sha)
        assert is_legal(rnd, seat, bot.decide_play(rnd, seat))
        assert bot.last_decision_record["schema"] == rp.RECORD_SCHEMA
    from shutil import copytree
    relocated = copytree(world["data"], tmp_path / "copied-extract")
    moved_args = [str(relocated) if arg == str(world["data"]) else arg for arg in args]
    moved_args += ["--out", str(tmp_path / "moved")]
    with pytest.raises(KeyError):
        schedule.main(moved_args)
    assert schedule.main(moved_args + ["--candidate-source-dir", str(relocated), str(world["data"])]) == 0
    moved_state = torch.load(tmp_path / "moved" / "checkpoint.pt", weights_only=True)
    assert all(torch.equal(v, moved_state["head"][k]) for k, v in a["head"].items())
    subset = tmp_path / "subset-sums"
    extra_data = extract_dir(world["store"], tmp_path / "extra-extract")
    extra_entry, = us.entries_for([str(extra_data)], "train")
    subset.write_text(lines[-1])
    selected_out = tmp_path / "selected"
    selected_args = args + ["--data", str(extra_data), "--candidate-sums", str(subset), "--out", str(selected_out)]
    with pytest.raises(KeyError):
        schedule.main(selected_args)
    selected_args.append("--select-from-candidate-sums")
    assert schedule.main(selected_args) == 0
    saved = torch.load(selected_out / "checkpoint.pt", weights_only=True)
    assert saved["next_shard"] == 2 and saved["decisions"] == 4
    for builder in (rp.build_casual, rp.build_beginner):
        bot = builder(served, selected_out / "head.npz", seed=7, sha256=us.sha256_file(selected_out / "head.npz"))
        assert is_legal(rnd, seat, bot.decide_play(rnd, seat))
    subset.write_text(lines[-1] + "\n" + "0" * 64 + "  unknown.npz")
    with pytest.raises(ValueError, match="outside the training extracts"):
        schedule.main(selected_args)
    subset.write_text(f"{'0' * 64}  {trainer.candidate_name(extra_entry)}")
    with pytest.raises(FileNotFoundError):
        schedule.main(selected_args + ["--out", str(tmp_path / "missing")])
    with pytest.raises(ValueError, match="different training recipe"):
        schedule.main(selected_args)
    monkeypatch.setattr(trainer, "fit_shard", lambda *a, **kw: pytest.fail("replayed a completed shard"))
    assert schedule.main(args + ["--out", str(resumed)]) == 0

def test_candidate_head_skips_reserved_deals_before_joining_history(world, tmp_path):
    from shengji.train import search_free_head as trainer
    from shengji.train import unified_readout

    data = extract_dir(world["store"], tmp_path / "extract")
    entry, = us.entries_for([str(data)], "train")
    _, shard, _, _, _ = _candidate_fixture(world, entry, tmp_path, distinct_deals=True)
    first, second = np.unique(shard["row"])
    with np.load(entry["path"]) as z:
        seed = int(z["seed"][first])
        assert z["seed"][second] != seed
    verified = bs._Verified()
    original, = trainer.candidate_batches(entry, tmp_path, verified, rounds_per_batch=32)
    entry["exclude_seed_windows"] = [(seed, seed + 1)]
    (batch, ballot), = trainer.candidate_batches(entry, tmp_path, verified, rounds_per_batch=32)
    np.testing.assert_array_equal(batch["X"], original[0]["X"][1:])
    np.testing.assert_array_equal(ballot["tok_cards"], original[1]["tok_cards"][original[1]["row"] == 1])
    assert len(ballot["row"]) == 3 and np.all(ballot["row"] == 0)
    model = unified_readout.build(SMALL).eval()
    head = trainer.build_head(model.config["trunk"])
    optimizer = torch.optim.AdamW(head.parameters())
    assert trainer.fit_shard(model, head, optimizer, entry, tmp_path, verified) == 1
    entry["exclude_seed_windows"] = [(0, 2**32)]
    assert trainer.fit_shard(model, head, optimizer, entry, tmp_path, verified) == 0


def test_candidate_schedule_trains_from_producer_filtered_shard(world, tmp_path):
    from types import SimpleNamespace
    from shengji.train import search_free_head as trainer
    from shengji.train import search_free_schedule as schedule
    from shengji.train import unified_readout

    data = extract_dir(world["store"], tmp_path / "extract")
    entry, = us.entries_for([str(data)], "train")
    with np.load(entry["path"]) as rows:
        first = int(rows["seed"][0])
        producer_window = [(first, first + 1)]
        retained = bs.seed_keep(rows, producer_window)
        producer_seeds = rows["seed"][retained]
    entry["exclude_seed_windows"] = producer_window
    path, shard, _, _, _ = _candidate_fixture(world, entry, tmp_path, distinct_deals=True)
    assert shard["n_rows"] == retained.sum() < entry["rows"]
    counts = tmp_path / "SHA256SUMS"
    counts.write_text(f"{us.sha256_file(path)}  {path.name}\n")
    args = SimpleNamespace(data=[str(data)], candidate_sums=counts,
                           candidate_exclude_seed_window=[], exclude_seed_window=[], select_from_candidate_sums=False,
                           candidate_source_dir=[])
    original, = schedule._entries(args)
    with pytest.raises(ValueError, match="does not match the extract rows"):
        list(trainer.candidate_batches(original, tmp_path, bs._Verified()))

    args.candidate_exclude_seed_window = producer_window
    prepared, = schedule._entries(args)
    (both, ballots), = trainer.candidate_batches(prepared, tmp_path, bs._Verified(), rounds_per_batch=32)
    assert len(both["X"]) == 2
    drop = int(producer_seeds[shard["row"][0]])
    args.exclude_seed_window = [(drop, drop + 1)]
    prepared, = schedule._entries(args)
    (one, ballot), = trainer.candidate_batches(prepared, tmp_path, bs._Verified(), rounds_per_batch=32)
    np.testing.assert_array_equal(one["X"], both["X"][1:])
    np.testing.assert_array_equal(ballot["tok_cards"], ballots["tok_cards"][ballots["row"] == 1])
    model = unified_readout.build(SMALL).eval()
    head = trainer.build_head(model.config["trunk"])
    assert trainer.fit_shard(model, head, torch.optim.AdamW(head.parameters()), prepared,
                             tmp_path, bs._Verified()) == 1
