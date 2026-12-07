import hashlib
import io
import json
import shutil
import subprocess
from collections import Counter
import tarfile

import numpy as np
import pytest

from dev.s211 import bury_points as bp
from shengji.ai.registry import make_bot
from shengji.engine.cards import Ordering
from shengji.harvest import trajectory
from shengji.train import cwv_bury_policy as policy
from shengji.train.cwv_shortlist import CWVShortlistConfig

SEED0 = 4_211_000
ORDER = Ordering("S", "2")
# Clubs hold 20 points; hearts and diamonds are point-free; spades are trump.
HAND = Counter(["C10", "C5", "C5", "C3", "H3", "H4", "H6", "H7", "D3", "D4", "D6", "D7", "D8", "D9", "DJ",
                "S3", "S4", "S6", "S7", "S8"])
POINTS_INTO_KITTY = Counter(["C10", "C5", "C5", "C3", "D3", "D4", "D6", "D7"])


class Evaluator:
    max_batch = 64

    def score(self, positions, seat, **kwargs):
        return np.zeros(len(positions))


def test_point_bury_is_avoidable_when_another_suit_voids_point_free():
    voids = bp.voided_suits(HAND, POINTS_INTO_KITTY, ORDER)
    assert voids == frozenset("C")
    # voiding hearts (4 point-free cards) plus 4 diamonds buries no points and voids one suit
    assert bp.avoidable_count(HAND, 1, ORDER)
    assert bp.point_free_bury(HAND, frozenset("H"), ORDER)
    # the same suit cannot be voided without its points
    assert not bp.point_free_bury(HAND, frozenset("C"), ORDER)


def test_no_point_free_bury_when_every_side_suit_holds_points():
    hand = HAND + Counter(["HK", "D10"])
    assert not bp.avoidable_count(hand, 1, ORDER)


def test_trump_filler_is_counted_only_in_the_primary_variant():
    hand = Counter(["C10", "C5", "H3", "H4", "D3", "D4", "S3", "S4", "S6", "S7", "S8", "S9"])
    # no voids: 3 side cards may go without voiding a suit, the other 5 slots need point-free trump
    assert bp.avoidable_count(hand, 0, ORDER)
    assert not bp.avoidable_count(hand, 0, ORDER, trump_filler=False)


def test_a_forced_void_larger_than_the_kitty_is_impossible():
    hand = Counter([f"H{r}" for r in ("3", "4", "6", "7", "8", "9", "J", "Q", "A")] + ["D3"] * 2)
    assert not bp.point_free_bury(hand, frozenset("H"), ORDER)


def _store(tmp_path):
    """Two clusters from the real trajectory producer with the cheapest bury search."""
    name = "test-s211-bury"

    def factory(policy_name, *, seed):
        if policy_name != name:
            return make_bot(policy_name, seed=seed)
        return policy.make_cwv_bury_bot(
            Evaluator(), CWVShortlistConfig(worlds=1, selection_worlds=1, alternatives=1), seed=seed,
            arm="heuristic", bury_config=policy.CWVBuryConfig(max_candidates=6, model_worlds=1,
                                                              selection_worlds=2, alternatives=2))

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(trajectory, "make_bot", factory)
        config = trajectory.build_config(policy=name, seed0=SEED0, explore_rate=0, select_worlds=1,
                                         report_worlds=30)
        config.setdefault("run_id", trajectory.run_id_for(config))
        store = tmp_path / "store"
        sidecars, failures, _ = trajectory.run_clusters(config, rounds=4, seed0=SEED0, out_dir=store)
    assert not failures
    manifest = trajectory.build_run_manifest(config, {}, rounds=4, sidecars=sidecars, merged=None, out_dir=store)
    (store / "manifest.json").write_text(json.dumps(manifest))
    return store


def _zst(tar_path):
    subprocess.run([shutil.which("zstd") or "/opt/homebrew/bin/zstd", "-q", "--rm", str(tar_path)], check=True)
    return tar_path.with_name(tar_path.name + ".zst")


def _archive(store, path):
    with tarfile.open(path, "w") as archive:
        for member in [store / "manifest.json", *sorted((store / "shards").glob("*"))]:
            archive.add(member, arcname=str(member.relative_to(store)))
    zst = _zst(path)
    return zst, hashlib.sha256(zst.read_bytes()).hexdigest()


def test_real_producer_store_and_archive_give_one_report(tmp_path):
    store = _store(tmp_path)
    store_sha = _pinned(store)
    archive, archive_sha = _archive(store, tmp_path / "leg.tar")
    reports = []
    for path, sha in ((store, store_sha), (archive, archive_sha)):
        out = tmp_path / f"{path.name}.json"
        assert bp.main(["--input", str(path), sha, str(SEED0), "--out", str(out)]) == 0
        reports.append(json.loads(out.read_text()))
        with pytest.raises(FileExistsError):
            bp.main(["--input", str(path), sha, str(SEED0), "--out", str(out)])
    a, b = reports
    assert {k: v for k, v in a.items() if k != "inputs"} == {k: v for k, v in b.items() if k != "inputs"}
    # two mirrors per deal, one bury each
    assert a["bury_decisions"] == 4 and a["deals"] == 2
    assert 0.0 <= a["avoidable_rate"] <= 1.0
    assert a["pass_bar_met"] is (a["avoidable_rate"] >= 0.15 and a["avoidable_rate_lower80"] > 0.0)


def _pinned(store):
    return hashlib.sha256((store / "manifest.json").read_bytes()).hexdigest()


@pytest.mark.parametrize(("change", "message"), [
    ("sha", "sha256 differs from the pin"),
    ("seed0", "manifest seed0 differs"),
    ("missing_shard", "manifest shard\\(s\\) missing"),
    ("edited_shard", "is not the manifest's"),
    ("bury_count", "one bury per deal and mirror"),
])
def test_reader_refuses_an_unpinned_or_incomplete_input(tmp_path, change, message):
    store = _store(tmp_path)
    shards = sorted((store / "shards").glob("*.jsonl"))
    if change == "missing_shard":
        shards[-1].unlink()
    elif change == "edited_shard":
        shards[0].chmod(0o644)  # published shards are read-only
        shards[0].write_bytes(shards[0].read_bytes() + b"\n")
    elif change == "bury_count":
        manifest = json.loads((store / "manifest.json").read_text())
        manifest["counts"]["bury_records"] += 1
        (store / "manifest.json").write_text(json.dumps(manifest))
    sha = "0" * 64 if change == "sha" else _pinned(store)
    seed0 = SEED0 + 1 if change == "seed0" else SEED0
    out = tmp_path / "r.json"
    with pytest.raises(ValueError, match=message):
        bp.main(["--input", str(store), sha, str(seed0), "--out", str(out)])
    # the claimed report stays empty, and a retry refuses before reading
    assert out.read_text() == ""
    with pytest.raises(FileExistsError):
        bp.main(["--input", str(store), "0" * 64, str(SEED0), "--out", str(out)])


def test_reader_refuses_one_input_named_twice_or_shared_deals(tmp_path):
    store = _store(tmp_path)
    with pytest.raises(ValueError, match="named twice"):
        bp.main(["--input", str(store), _pinned(store), str(SEED0), "--input", str(store), _pinned(store),
                 str(SEED0), "--out", str(tmp_path / "a.json")])
    archive, archive_sha = _archive(store, tmp_path / "leg.tar")
    with pytest.raises(ValueError, match="share a deal"):
        bp.main(["--input", str(store), _pinned(store), str(SEED0), "--input", str(archive), archive_sha,
                 str(SEED0), "--out", str(tmp_path / "b.json")])


def test_bootstrap_lower_bound_tracks_clustered_rate():
    hits = np.array([1.0, 0.0, 1.0, 0.0] * 50)
    totals = np.full(200, 2.0)
    assert bp.bootstrap_lower(hits, totals) < hits.sum() / totals.sum()
    assert bp.bootstrap_lower(np.zeros(200), totals) == 0.0


def test_bar_requires_the_rate_and_a_positive_lower_bound():
    rows = [{"deal": d, "mirror": 0, "points": 15, "avoidable": d % 5 == 0, "same_set": False, "at_least": d % 5 == 0,
             "side_filler": False, "offered": False, "kitty_bonus": 0} for d in range(400)]
    report = bp.summarize(rows)
    assert report["avoidable_rate"] == pytest.approx(0.2)
    assert report["pass_bar_met"]
    for row in rows:
        row["avoidable"] = row["deal"] % 10 == 0
    assert not bp.summarize(rows)["pass_bar_met"]


def test_records_reads_an_archive_stream(tmp_path):
    payload = b'{"decision_kind": "play"}\n'
    with tarfile.open(tmp_path / "a.tar", "w") as archive:
        info = tarfile.TarInfo("shards/cluster-000000.jsonl")
        info.size = len(payload)
        archive.addfile(info, io.BytesIO(payload))
    assert list(bp._records(_zst(tmp_path / "a.tar"))) == [("shards/cluster-000000.jsonl", payload)]


def test_records_refuses_a_corrupt_archive(tmp_path):
    path = tmp_path / "bad.tar.zst"
    path.write_bytes(b"not zstd")
    with pytest.raises((ValueError, tarfile.TarError)):
        list(bp._records(path))
