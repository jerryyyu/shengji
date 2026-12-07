"""Shared trajectory-store fixtures: two tiny pv-search shard stores, their records and three
Luna-like private rows, plus the 1/3 split and the shortlist screen config. Importing a
fixture name from here registers it in the importing module."""
from __future__ import annotations

import json
import random
import shutil

import pytest

from shengji.harvest import rebuild, trajectory
from shengji.harvest.common import write_jsonl
from shengji.harvest.schema import finalize_record, split_record

SEED0 = 4_100_000
ROUNDS = 6
WORK = {"select_worlds": 2, "report_worlds": 30}
EXPLORE = {"explore_rate": 0.5, "explore_k": 2}
N_LUNA = 3
THIRDS = {"val_fraction": 1 / 3, "test_fraction": 1 / 3}     # 3 deals -> 1 / 1 / 1


@pytest.fixture(scope="module")
def store_dir(tmp_path_factory, cwv_corpus_factory):
    out = tmp_path_factory.mktemp("cwv-traj") / "run"
    source = cwv_corpus_factory(
        ("cwv-train", ROUNDS, SEED0, 1, False, tuple(sorted(WORK.items())),
         tuple(sorted(EXPLORE.items()))),
        lambda target: trajectory.generate(
            rounds=ROUNDS, seed0=SEED0, out_dir=target, workers=1, merge=False,
            **WORK, **EXPLORE),
    )
    shutil.copytree(source, out)
    return out


@pytest.fixture(scope="module")
def other_dir(tmp_path_factory, cwv_corpus_factory):
    out = tmp_path_factory.mktemp("cwv-other") / "run"
    source = cwv_corpus_factory(
        ("cwv-other", 2, SEED0 + 7_777, 1, False, tuple(sorted(WORK.items())),
         tuple(sorted(EXPLORE.items()))),
        lambda target: trajectory.generate(
            rounds=2, seed0=SEED0 + 7_777, out_dir=target, workers=1, merge=False,
            **WORK, **EXPLORE),
    )
    shutil.copytree(source, out)
    return out


def _records(store_dir):
    manifest = json.loads((store_dir / "manifest.json").read_text())
    recs = []
    for shard in manifest["shards"]:
        recs += [json.loads(line)
                 for line in (store_dir / shard["path"]).read_text().splitlines()]
    return recs


@pytest.fixture(scope="module")
def records(store_dir):
    recs = _records(store_dir)
    assert len(recs) > 200
    return recs


@pytest.fixture(scope="module")
def other_records(other_dir):
    return _records(other_dir)


def _luna_rows(records, n=N_LUNA):
    """Luna-like private rows: hidden hands + deck, a wide ballot, no search
    evidence (only the played action is known)."""
    rng = random.Random(3)
    picks = rng.sample([r for r in records if len(r["ballot"]) >= 2 and r["ply"] > 0], n)
    rows = []
    for r in picks:
        rnd = rebuild.state_for_record(r)
        _, cluster, mirror, _, ply = r["source_ref"].split(":")
        fields = {k: v for k, v in r.items()
                  if k not in ("record_sha256", "preference", "allocation",
                               "action_values", "exploration", "production_ballot")}
        fields.update(
            source="luna-rpc", policy="gpt-5.6-luna", round_seed=None,
            source_ref=(f"pt-luna-test/attempts/{cluster}-mirror-{mirror}/"
                        f"trajectory.json#event-{ply}"),
            allocation=None, action_values=None, authority=None,
            hidden_hands=rebuild.hands_snapshot(rnd))
        _public, private = split_record(finalize_record(fields))
        rows.append(private)
    return rows


@pytest.fixture(scope="module")
def luna(tmp_path_factory, other_records):
    rows = _luna_rows(other_records)
    path = tmp_path_factory.mktemp("cwv-luna") / "luna-test.private.jsonl"
    write_jsonl(path, rows, private=True)
    return path, rows


def cfg(arm="uniform", **overrides):
    value = {
        "schema": "cwv-shortlist-config-v1", "arm": arm,
        "checkpoint": None, "checkpoint_sha256": None,
        "shortlist": {"worlds": 1, "selection_worlds": 30,
                       "alternatives": 4, "batch_size": 128,
                       "uniform": arm == "uniform"},
        "report_worlds": 300, "production_multiplier": 1,
        "target_wall_multiplier": 1, "seed0": 17, "clusters": 1,
    }
    value.update(overrides)
    return value
