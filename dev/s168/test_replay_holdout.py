from collections import Counter
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from shengji import releases
from shengji.ai import unified_readout_numpy as rn
from shengji.eval.served_config import process_env
from shengji.train.data import deal_key
from tests.test_belief_labels import synthetic_cluster

import replay_holdout as replay


def reservation(tmp_path, seed, policy):
    records = synthetic_cluster(seed)
    mirrors = Counter()
    selected = []
    for row in records:
        row["policy"] = policy
        _, mirror, _, ply = replay.identity(row["source_ref"])
        row["ply"] = ply
        mirrors[mirror] += 1
        if ply in {0, 5}:
            selected.append(row["source_ref"])
    path = tmp_path / f"{seed}.jsonl"
    raw = b"".join(json.dumps(r).encode() + b"\n" for r in records)
    path.write_bytes(raw)
    return records, dict(path=str(path), sha256=hashlib.sha256(raw).hexdigest(),
                         seed=seed, cluster=f"syn:{seed}", deal_key=deal_key(records[0]["deck"]),
                         mirror_rows=[mirrors[0], mirrors[1]], decision_refs=selected)


def test_identity_checks_the_whole_mirrored_prefix(tmp_path):
    records, spec = reservation(tmp_path, 168, "served")
    assert len(replay._cluster_rows(records, spec, "served")[1]) == 4
    row = next(r for r in records if len(r["plays_prefix"]) >= 3)
    row["plays_prefix"][0]["seat"] = (row["plays_prefix"][0]["seat"] + 1) % 4
    with pytest.raises(ValueError, match="prefix disagrees"):
        replay._cluster_rows(records, spec, "served")


@pytest.fixture
def r55_pair():
    dirs = [Path.home() / "model-vault" / d for d in ("prod-r52", "rt4-r55", "unified-winner")]
    manifest = releases.load(55)
    paths = {}
    for directory in dirs:
        paths.update(releases.package_paths(manifest, directory))
    if paths.keys() != manifest["packages"].keys():
        pytest.skip("requires release 55 packages")
    env = releases.local_env(manifest, paths)
    return dirs, env, {
        k: env[k] for k in ("SHENGJI_PV_UNIFIED_CKPT", "SHENGJI_PV_UNIFIED_SHA256",
                           "SHENGJI_PV_BELIEF_CKPT", "SHENGJI_PV_BELIEF_SHA256")
    }


def test_identity_candidate_and_symmetric_faults(r55_pair, tmp_path, monkeypatch, capsys):
    dirs, env, pair = r55_pair
    policy = env["SHENGJI_BOT"]
    _, first = reservation(tmp_path, 168, policy)
    _, second = reservation(tmp_path, 169, policy)
    for spec in (first, second):
        del spec["decision_refs"]
        spec["selected_plies"] = [[0, 5], [0, 5]]
    first["selected_plies"][0].append(first["mirror_rows"][0] - 1)
    second["selected_plies"][0].append(second["mirror_rows"][0] - 1)
    cohort = dict(schema=replay.SCHEMA, clusters=[first, second])
    cohort_path = tmp_path / "cohort.json"
    cohort_bytes = json.dumps(cohort).encode()
    cohort_path.write_bytes(cohort_bytes)
    args = ["--cohort", str(cohort_path), "--cohort-sha256", hashlib.sha256(cohort_bytes).hexdigest()]
    for directory in dirs:
        args.extend(["--package-dir", str(directory)])
    for arm in ("unified", "belief"):
        prefix = f"SHENGJI_PV_{arm.upper()}_"
        args.extend([f"--candidate-{arm}", pair[prefix + "CKPT"],
                     f"--candidate-{arm}-sha256", pair[prefix + "SHA256"]])
    assert replay.main(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["clusters"] == 2 and result["positions"] == 9
    assert result["selected_positions"] == 10 and result["zero_hidden_positions"] == 1
    assert result["improvement"] == result["delta_q_eff"] == 0
    assert not result["clears_metric_bars"]

    bots, env = replay.arm_bots(dirs, pair)
    with process_env(env):
        for arm, bot in zip(replay.ARM_NAMES, bots, strict=True):
            with monkeypatch.context() as mp:
                world_draw = bot._worlds

                def unchecked(rnd, seat):
                    out = world_draw(rnd, seat)
                    bot._last_sampling["history_unchecked_worlds"] = count
                    return out

                mp.setattr(bot, "_worlds", unchecked)
                count = 1
                result = replay.evaluate(cohort, policy, bots)
                assert result["history_unchecked"][arm] == {"positions": 9, "worlds": 9}
                count = bot.worlds + 1
                with pytest.raises(ValueError, match="invalid history_unchecked_worlds"):
                    replay.evaluate(cohort, policy, bots)
            if arm != "nonbelief":
                with monkeypatch.context() as mp:
                    world_draw = bot._worlds

                    def unwitnessed(rnd, seat):
                        out = world_draw(rnd, seat)
                        bot._last_sampling["belief_proposed"] = 0
                        return out

                    mp.setattr(bot, "_worlds", unwitnessed)
                    with pytest.raises(ValueError, match=f"{arm} invalid belief_proposed"):
                        replay.evaluate(cohort, policy, bots)
    Path(first["path"]).write_bytes(b"{}")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        replay.evaluate(cohort, policy, bots)


def test_candidate_reader_loads_belief_only_replacement(r55_pair, tmp_path):
    dirs, _, pair = r55_pair
    before = rn.load_unified_readout_numpy(pair["SHENGJI_PV_UNIFIED_CKPT"],
                                          pair["SHENGJI_PV_UNIFIED_SHA256"])
    weights = dict(before.trunk.w)
    weights["out.1.bias"] = weights["out.1.bias"].copy()
    weights["out.1.bias"][0] += .1
    path = tmp_path / "unified.npz"
    sha = rn.save_package(path, before.config, weights, before.h, before.r, before.metadata)
    new = rn.load_unified_readout_numpy(path, sha)
    belief = tmp_path / "belief.npz"
    belief_sha = rn.belief_package(new, belief)
    pair.update(SHENGJI_PV_UNIFIED_CKPT=str(path), SHENGJI_PV_UNIFIED_SHA256=sha,
                SHENGJI_PV_BELIEF_CKPT=str(belief), SHENGJI_PV_BELIEF_SHA256=belief_sha)
    bots, _ = replay.arm_bots(dirs, pair)
    assert bots[1].unified_sha256 != bots[2].unified_sha256
    weights["card_id"] = weights["card_id"].copy()
    weights["card_id"][0, 0] += .1
    sha = rn.save_package(path, before.config, weights, before.h, before.r, before.metadata)
    pair["SHENGJI_PV_UNIFIED_SHA256"] = sha
    with pytest.raises(ValueError, match="changes non-belief weights: card_id"):
        replay.arm_bots(dirs, pair)


def test_delivery_accounts_for_validated_copies():
    baseline = dict(history_fill_worlds=0, history_unchecked_worlds=0)
    stats = dict(baseline, belief_fallback=0, belief_proposed=3, history_resampled_worlds=1)
    bots = [SimpleNamespace(worlds=4, _last_sampling=row) for row in (baseline, stats, stats.copy())]
    assert replay._check_delivery(bots) == dict.fromkeys(replay.ARM_NAMES, 0)
    stats["belief_proposed"] = 2
    with pytest.raises(ValueError, match="invalid belief_proposed"):
        replay._check_delivery(bots)
    stats["history_resampled_worlds"] = 4
    with pytest.raises(ValueError, match="invalid history_resampled_worlds"):
        replay._check_delivery(bots)
