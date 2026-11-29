import hashlib
import json

import pytest

from shengji.harvest import trajectory

import prepare_holdout as prepare
import replay_holdout as replay


def test_manifest_projection_matches_actual_mirrored_producer(tmp_path):
    leg = tmp_path / "leg"
    store = leg / "store"
    seed0 = 1680
    policy = trajectory.DEFAULT_POLICY
    manifest = trajectory.generate(rounds=4, seed0=seed0, out_dir=store,
                                   workers=1, policy=policy, round_mix="sampled",
                                   select_worlds=1, report_worlds=30, cap=3, explore_rate=0,
                                   seed_windows=tmp_path / "windows.json")
    digest = hashlib.sha256((store / "manifest.json").read_bytes()).hexdigest()
    terminal = leg / "store.terminal.0.json"
    terminal.write_text(json.dumps(dict(status="completed", returncode=0,
                                        leg_seal=dict(manifest_sha256=digest, run_id=manifest["run_id"],
                                                      seed0=seed0, rounds=4))))
    manifest, receipt = prepare.load_leg(leg, seed0, 2, policy)
    projected = prepare.project_cluster(store, manifest, manifest["shards"][0])
    records = list(map(json.loads, replay.verified_bytes(projected["path"], projected["sha256"]).splitlines()))
    rows, selected = replay._cluster_rows(records, projected, policy)
    assert len(selected) == 2 * prepare.STRATA
    for mirror, length in enumerate(projected["mirror_rows"]):
        selected_plies = [replay.identity(ref)[3] for ref in selected if replay.identity(ref)[1] == mirror]
        assert sorted(selected_plies) == prepare.selected_plies(seed0, mirror, length)
    assert sum(projected["mirror_rows"]) == len(rows)
    assert receipt["manifest_sha256"] == digest

    (leg / "READOUT.HOLD").touch()
    with pytest.raises(ValueError, match="HOLD"):
        prepare.load_leg(leg, seed0, 2, policy)


def test_bad_selected_plies_refuse(tmp_path):
    from test_replay_holdout import reservation

    records, spec = reservation(tmp_path, 168, "served")
    del spec["decision_refs"]
    spec["selected_plies"] = [[0, 4], [0, True]]
    with pytest.raises(ValueError, match="invalid selected plies"):
        replay._cluster_rows(records, spec, "served")
    spec["selected_plies"] = [[0, 4], [0, spec["mirror_rows"][1]]]
    with pytest.raises(ValueError, match="invalid selected plies"):
        replay._cluster_rows(records, spec, "served")
