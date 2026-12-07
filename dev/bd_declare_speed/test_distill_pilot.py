import hashlib
import json
from types import SimpleNamespace

import numpy as np
import pytest

from dev.bd_declare_speed import distill_pilot as pilot


def test_gradient_witness_measures_auxiliary_contribution_without_changing_accumulation():
    import torch

    from shengji.train.declare_aux import backward_with_trunk_gradient_witness

    trunk = torch.nn.Linear(2, 1, bias=False)
    trunk.weight.grad = torch.tensor([[3.0, 4.0]])
    witness = backward_with_trunk_gradient_witness(2 * trunk.weight.sum(), trunk)
    assert witness == pytest.approx({"play_trunk_l2": 5, "weighted_declare_trunk_l2": 8 ** 0.5,
                                         "weighted_declare_to_play": 8 ** 0.5 / 5})
    torch.testing.assert_close(trunk.weight.grad, torch.tensor([[5.0, 6.0]]))


def test_label_shard_consumer_requires_exact_deal_inventory(tmp_path, monkeypatch):
    monkeypatch.setattr(pilot, "COUNT", 2)
    monkeypatch.setattr(pilot, "SHARD", 1)
    monkeypatch.setattr(pilot, "registered_window", lambda _: 23)
    digest = hashlib.sha256(b"first\nsecond").hexdigest()
    monkeypatch.setitem(pilot.WINDOWS, "panel", ("fixture", "screen", 23, digest))
    rows = [{"choice": "PASS"}, {"choice": "S2"}]
    for shard, key in enumerate(("first", "second")):
        body = dict(kind="panel", shard=shard, model_sha="rt5",
                    deals=[dict(seed=23+shard, key=key, rows=[rows[shard]])])
        (tmp_path / f"panel-{shard:02d}.json").write_text(json.dumps(body))
    assert pilot.load_window(tmp_path, "panel", "rt5") == ({"first", "second"}, rows)
    body["deals"][0]["key"] = "other"
    (tmp_path / "panel-01.json").write_text(json.dumps(body))
    with pytest.raises(ValueError, match="exposure-cleared"):
        pilot.load_window(tmp_path, "panel", "rt5")
    with pytest.raises(ValueError, match="identity"):
        pilot.load_window(tmp_path, "panel", "different-model")


def test_panel_compares_the_published_choice_with_w64_values(monkeypatch):
    monkeypatch.setattr(pilot, "ballot_features", lambda *_: None)
    predictor = SimpleNamespace(predict=lambda _: np.array([[2.0, 99.0], [1.0, 0.0]]))
    row = dict(actor={}, candidates=[{"cards": "PASS"}, {"cards": "S2"}],
               values=[0.15, 0.20], choice="S2")
    report = pilot.evaluate_head(None, predictor, [row] * 256)
    assert report["agreement"] == 0
    assert report["mean_positive_w64_regret"] == pytest.approx(0.05)
    assert not report["passed"]
    assert pilot.evaluate_head(None, predictor, [{**row, "choice": "PASS"}] * 256)["passed"]


def test_successor_panel_from_collector_rejects_old_or_independent_labels(monkeypatch):
    from shengji.train.seed_clearance import key_for_seed

    kind = pilot.SUCCESSOR_PANEL
    start = 23
    size = 2
    name = "fresh-panel-fixture"
    keys = {key_for_seed(seed) for seed in range(start, start + size)}
    digest = hashlib.sha256("\n".join(sorted(keys)).encode()).hexdigest()
    monkeypatch.setattr(pilot, "COUNT", size)
    monkeypatch.setattr(pilot, "SHARD", size)
    monkeypatch.setitem(pilot.WINDOWS, kind, (name, "screen", start, digest))
    monkeypatch.setattr(pilot.seeds, "load", lambda: {"windows": [
        {"name": name, "purpose": "screen", "seed0": start, "clusters": size},
    ]})
    monkeypatch.setattr(pilot, "deal_rows", lambda *args, **kwargs: [{"choice": "PASS"}])
    side = SimpleNamespace(make=lambda _: None)
    packet = pilot.collect_shard(kind, 0, side, side, "rt5")
    assert pilot.validate_window([packet], kind, "rt5") == (keys, [{"choice": "PASS"}] * size)
    with pytest.raises(ValueError, match="shard identity"):
        pilot.validate_window([dict(packet, kind="panel")], kind, "rt5")
    with pytest.raises(ValueError, match="canonical W64 teacher"):
        pilot.validate_window([dict(packet, teacher_seed_offset=1)], kind, "rt5")


def test_reference_and_successor_use_one_feature_pass_and_the_same_ballots(monkeypatch):
    views = []
    monkeypatch.setattr(pilot, "ballot_features", lambda *args: views.append(args) or None)
    prefer_pass = SimpleNamespace(predict=lambda _: np.array([[2.0, 0.0], [1.0, 0.0]]))
    prefer_show = SimpleNamespace(predict=lambda _: np.array([[1.0, 0.0], [2.0, 0.0]]))
    row = dict(actor={}, candidates=[{"cards": "PASS"}, {"cards": "S2"}],
               values=[0.15, 0.2], choice="S2")
    report = pilot.evaluate_head(None, prefer_show, [row], reference=prefer_pass)
    assert len(views) == 1
    assert report["agreement"] == 1 and report["mean_positive_w64_regret"] == 0
    assert report["reference"] == pytest.approx({
        "agreement": 0, "mean_positive_w64_regret": 0.05,
        "successor_minus_reference_regret": -0.05, "changed_choices": 1,
    })


def test_scale_collection_preserves_partial_shards_and_seals_exact_inventory(tmp_path, monkeypatch):
    from dev.bd_declare_speed import scale_teacher
    from shengji.luna.atomic_io import publish_exclusive_bytes
    from shengji.train.seed_clearance import key_for_seed

    kind = pilot.SCALE_TEACHER
    start = 23
    keys = [key_for_seed(seed) for seed in range(start, start + 3)]
    digest = hashlib.sha256("\n".join(sorted(keys)).encode()).hexdigest()
    monkeypatch.setattr(pilot, "SCALE_COUNT", 3)
    monkeypatch.setattr(pilot, "SHARD", 1)
    monkeypatch.setattr(scale_teacher, "WORKERS", 1)
    monkeypatch.setitem(pilot.WINDOWS, kind, ("fixture", "trajectory", start, digest))
    monkeypatch.setattr(pilot.seeds, "load", lambda: {"windows": [
        {"name": "fixture", "purpose": "trajectory", "seed0": start, "clusters": 3},
    ]})
    monkeypatch.setattr(pilot, "deal_rows", lambda *args, **kwargs: [{"choice": "PASS"}])
    side = SimpleNamespace(make=lambda _: None)
    out = tmp_path / "shards"
    calls = []
    identity = {"source_head": "fixture"}

    def run_shard(index):
        calls.append(index)
        packet = pilot.collect_shard(kind, index, side, side, scale_teacher.MODEL_SHA)
        publish_exclusive_bytes(out / scale_teacher.shard_name(index), json.dumps(packet).encode())

    def interrupted(index):
        if index:
            raise RuntimeError("interrupted")
        run_shard(index)

    with pytest.raises(RuntimeError, match="interrupted"):
        scale_teacher.collect(out, identity, interrupted)
    assert not (out / "SHA256SUMS").exists()
    with pytest.raises(ValueError, match="different identity"):
        scale_teacher.collect(out, {"source_head": "another"}, run_shard)

    manifest_sha = scale_teacher.collect(out, identity, run_shard)
    assert calls == [0, 1, 2]
    manifest = out / "SHA256SUMS"
    assert manifest_sha == hashlib.sha256(manifest.read_bytes()).hexdigest()
    from .teacher_repeatability import read_sealed_shards

    packets = read_sealed_shards(out, manifest, manifest_sha, kind, range(3))
    actual_keys, rows = pilot.validate_window(packets, kind, scale_teacher.MODEL_SHA)
    assert actual_keys == set(keys) and len(rows) == 3
    with pytest.raises(ValueError, match="already sealed"):
        scale_teacher.collect(out, identity, run_shard)
    with pytest.raises(ValueError, match="outside"):
        pilot.collect_shard(kind, 3, side, side, scale_teacher.MODEL_SHA)
    with pytest.raises(ValueError, match="pilot training split"):
        pilot.collect_shard(kind, 0, side, side, scale_teacher.MODEL_SHA, teacher_seed_offset=1)


def test_scale_releases_a_worker_without_waiting_for_the_slowest_shard(tmp_path, monkeypatch):
    from threading import Event

    from dev.bd_declare_speed import scale_teacher
    from shengji.luna.atomic_io import publish_exclusive_bytes

    kind = pilot.SCALE_TEACHER
    keys = [f"key-{index}" for index in range(3)]
    digest = hashlib.sha256("\n".join(keys).encode()).hexdigest()
    monkeypatch.setattr(pilot, "SCALE_COUNT", len(keys))
    monkeypatch.setattr(pilot, "SHARD", 1)
    monkeypatch.setattr(scale_teacher, "WORKERS", 2)
    monkeypatch.setattr(pilot, "registered_window", lambda _: 23)
    monkeypatch.setitem(pilot.WINDOWS, kind, ("fixture", "trajectory", 23, digest))
    third_started = Event()

    def run_shard(index):
        if index == 0:
            assert third_started.wait(3), "a free worker must take the next shard"
        elif index == 2:
            third_started.set()
        packet = dict(kind=kind, shard=index, model_sha=scale_teacher.MODEL_SHA,
                      deals=[dict(seed=23 + index, key=keys[index], rows=[])])
        publish_exclusive_bytes(tmp_path / scale_teacher.shard_name(index), json.dumps(packet).encode())

    scale_teacher.collect(tmp_path, {"source_head": "fixture"}, run_shard)
    assert [line.split()[1] for line in (tmp_path / "SHA256SUMS").read_text().splitlines()] == [
        scale_teacher.shard_name(index) for index in range(3)
    ]


def _fixture_teacher_bots(config, seeds):
    return list(seeds)


def _fixture_teacher_label(bot, rnd, seat, final, model):
    from dev.bd_declare_speed.distill_teacher import actor_view

    if final:
        return dict(actor=actor_view(rnd, seat, final),
                    candidates=[{"banker": 0, "trump": "flip", "cards": "PASS"}],
                    choice="PASS", values=[0.0])
    return None


def test_rt6_labels_reach_frozen_features_from_spawned_mirror_workers(tmp_path):
    from dev.bd_declare_speed import scale_fit
    from shengji.train import rt6_declare_labels as rt6_labels
    from shengji.harvest import trajectory
    from shengji.harvest.common import sha256_file
    from shengji.harvest.rebuild import deck_from_seed
    from shengji.train.belief_labels import SPLIT_SALT

    seed = 4_100_000
    model_sha = "a" * 64
    labelled = trajectory.build_config(seed0=seed, select_worlds=2, report_worlds=30, explore_rate=0.0)
    labelled["declare_teacher"] = {"model_sha": model_sha}
    labelled["run_id"] = trajectory.run_id_for(labelled)
    sidecars, failures, _ = trajectory.run_clusters(
        labelled, rounds=2, seed0=seed, out_dir=tmp_path, workers=2, split_tail_mirrors=True,
        teacher_hooks=(_fixture_teacher_bots, _fixture_teacher_label),
    )
    assert not failures
    side = sidecars[0]
    capture = side["declare_teacher"]
    _, side_path = trajectory.shard_paths(tmp_path, 0)
    manifest = trajectory.build_run_manifest(labelled, {}, rounds=2, sidecars=sidecars,
                                             merged=None, out_dir=tmp_path)
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest))
    terminal = tmp_path / "terminal.json"
    terminal.write_text(json.dumps(dict(
        status="completed", returncode=0, lock_retained=False,
        leg_seal=dict(manifest_sha256=sha256_file(manifest_path), run_id=labelled["run_id"],
                      seed0=seed, rounds=2),
    )))
    terminal_sha = sha256_file(terminal)
    trajectory.shard_paths(tmp_path, 0)[0].unlink()
    deals = list(rt6_labels.iter_deals(tmp_path, terminal, terminal_sha, model_sha=model_sha))
    assert len(deals) == 1
    deal = deals[0]
    assert deal["mirror_counts"] == [4, 4]
    assert deal["key"] == rt6_labels.deal_key(deck_from_seed("2", None, seed))
    cache = tmp_path / "features"
    cache.mkdir()
    paths, ballots, candidates, _, _ = scale_fit.prepare_rt6_features(
        SimpleNamespace(package_sha256=model_sha), [(tmp_path, terminal, terminal_sha)],
        cache, guard=lambda: None, holdout_keys=set(),
        feature_encoder=lambda _trunk, actor, _ballot: np.asarray([[actor["seat"]]], dtype=np.float32),
    )
    assert ballots == candidates == 8 and len(paths) == 1
    with np.load(paths[0], allow_pickle=False) as encoded:
        assert encoded["features"][:, 0].tolist() == list(range(4)) * 2
        assert encoded["lengths"].tolist() == [1] * 8
        assert encoded["choices"].tolist() == encoded["values"].tolist() == [0] * 8
    excluded = tmp_path / "excluded.txt"
    isolated_key = "deck:" + "c" * 64
    excluded.write_text(isolated_key + "\n")
    lineage = dict(teacher_sha256=model_sha, play_holdout_checked=True,
                   terminal_sha256=[terminal_sha], excluded_keys_sha256=sha256_file(excluded),
                   deals_seen=3, deals_per_step=1, split=dict(salt=SPLIT_SALT, calib=0, test=0))
    for offset in (0, 100):
        matched, ballots, candidates, _, _ = scale_fit.prepare_matched_features(
            SimpleNamespace(package_sha256=model_sha), [(tmp_path, terminal, terminal_sha)], cache,
            lineage=lineage, r55_prefix=None, guard=lambda: None, holdout_keys={isolated_key},
            excluded_keys_path=excluded,
            feature_encoder=lambda _trunk, actor, _ballot: np.asarray([[actor["seat"] + offset]], dtype=np.float32),
        )
        assert ballots == candidates == 8
        with np.load(matched[0], allow_pickle=False) as encoded:
            assert encoded["features"][:, 0].tolist() == [offset + seat for seat in range(4)] * 2
            assert encoded["choices"].tolist() == encoded["values"].tolist() == [0] * 8
    with pytest.raises(ValueError, match="joint declaration lineage"):
        scale_fit.prepare_matched_features(
            SimpleNamespace(package_sha256=model_sha), [(tmp_path, terminal, terminal_sha)], cache,
            lineage=dict(lineage, r55_checkpoint_sha256="e" * 64), r55_prefix=None,
            guard=lambda: None, holdout_keys={isolated_key}, excluded_keys_path=excluded,
        )
    with pytest.raises(ValueError, match="excluded deal"):
        list(rt6_labels.iter_deals(tmp_path, terminal, terminal_sha, model_sha=model_sha,
                                  excluded_keys={deal["key"]}))

    leg = rt6_labels.open_leg(tmp_path, terminal, terminal_sha, model_sha=model_sha)
    first_read = leg.read(0)
    orig_val = first_read["rows"][0]["values"][0]
    orig_hand = list(first_read["rows"][0]["actor"]["hand"])
    first_read["rows"][0]["values"][0] = 99
    first_read["rows"][0]["actor"]["hand"].append("MUTATED")
    second_read = leg.read(0)
    assert second_read["rows"][0]["values"][0] == orig_val
    assert second_read["rows"][0]["actor"]["hand"] == orig_hand

    capture["rounds"].pop()
    side_path.chmod(0o644)
    side_path.write_text(json.dumps(side))
    with pytest.raises(ValueError, match="label source digest differs"):
        leg.read(0)
    with pytest.raises(ValueError, match="label source digest differs"):
        list(rt6_labels.iter_deals(tmp_path, terminal, terminal_sha, model_sha=model_sha))


def test_joint_declare_loss_reaches_the_trunk_and_matches_serving_features(monkeypatch, tmp_path):
    import json
    import random

    import numpy as np
    import torch

    from shengji.ai import unified_numpy as un
    from shengji.train import unified_seq as us
    from dev.bd_declare_speed import distill_pilot, joint_panel
    from dev.bd_declare_speed.distill_student import DeclareHead, ballot_features as served_features
    from dev.bd_declare_speed.distill_teacher import actor_view
    from shengji.engine.round import Round
    from shengji.train.declare_aux import auxiliary_loss, auxiliary_loss_terms, ballot_features as joint_features

    rnd = Round("2", None, random.Random(7))
    rnd.hands[2] = ["S2"]
    actor = actor_view(rnd, 2, False)
    candidates = [dict(banker=2, trump="S", cards="S2"),
                  dict(banker=0, trump="flip", cards="PASS")]
    rows = [
        dict(actor=actor, candidates=candidates, choice="PASS", values=[-0.25, 0.1]),
        dict(actor=actor, candidates=candidates[:1], choice="S2", values=[-0.3]),
    ]
    torch.manual_seed(3)
    model = us.build_unified(dict(d=32, heads=4, enc_layers=2, xattn_layers=2,
                                  x_hidden=32, card_self_attn=True), declare_width=32)
    state = {key: value.detach().numpy() for key, value in model.state_dict().items()}
    trunk = {key.removeprefix("trunk."): value for key, value in state.items() if key.startswith("trunk.")}
    heads = {key: value for key, value in state.items() if key.startswith(("q_head.", "p_head."))}
    served = un.UnifiedNumpy(model.config, trunk, heads, {})
    with torch.no_grad():
        expected = [served_features(served, row["actor"], row["candidates"]) for row in rows]
        actual = joint_features(model.trunk, rows)
        for output, reference in zip(actual, expected, strict=True):
            np.testing.assert_allclose(output.numpy(), reference, atol=1e-4, rtol=0)

    model.train()
    ce, mse, _ = auxiliary_loss_terms(model.trunk, model.declare_head, rows, detach_trunk=True)
    (ce + mse).backward()
    assert all(parameter.grad is None for parameter in model.trunk.parameters())
    assert model.declare_head[0].weight.grad.abs().sum() > 0
    model.zero_grad(set_to_none=True)
    loss = auxiliary_loss(model.trunk, model.declare_head, rows)
    assert torch.isfinite(loss)
    loss.backward()
    assert model.trunk.card_feat.weight.grad.abs().sum() > 0
    assert model.trunk.x_mlp[0].weight.grad.abs().sum() > 0
    assert model.declare_head[0].weight.grad.abs().sum() > 0
    assert model.p_head[1].weight.grad is None

    optimizer = torch.optim.AdamW(model.parameters(), lr=0.001)
    optimizer.step()
    model.eval()
    ckpt, pkg, declare = [tmp_path / name for name in ("joint.pt", "trunk.npz", "declare.json")]
    keys = tmp_path / "excluded.txt"
    key = "deck:" + "c" * 64
    keys.write_text(key + "\n")
    lineage = dict(legs=[["store", "terminal", "d" * 64]], model_sha=joint_panel.MODEL_SHA,
                   excluded_keys=[str(keys), us.sha256_file(keys)], play_holdout_checked=True,
                   r55_prefix=["root", "checkpoint", "e" * 64])
    torch.save(dict(schema=us.CKPT_SCHEMA, model=model.state_dict(), config=model.config,
                    run={"init_sha256": "a" * 64, "declare": lineage}), ckpt)
    assert us.main(["export", "--ckpt", str(ckpt), "--out", str(pkg), "--declare-out", str(declare)]) == 0
    runtime = un.load_unified_numpy(pkg)
    head = DeclareHead.from_payload(json.loads(declare.read_bytes()))
    assert head.model_sha == us.sha256_file(pkg)
    with torch.no_grad():
        learned = model.declare_head(torch.cat(joint_features(model.trunk, rows))).numpy()
    served_scores = np.concatenate([head.predict(served_features(runtime, row["actor"], row["candidates"]))
                                    for row in rows])
    np.testing.assert_allclose(served_scores, learned, atol=1e-4, rtol=0)

    kind = distill_pilot.SUCCESSOR_PANEL
    window = "fixture", "screen", 13, hashlib.sha256(key.encode()).hexdigest()
    monkeypatch.setitem(distill_pilot.WINDOWS, kind, window)
    monkeypatch.setattr(distill_pilot, "registered_window", lambda name: window[2])
    monkeypatch.setattr(distill_pilot, "COUNT", 1)
    monkeypatch.setattr(distill_pilot, "SHARD", 1)
    panel = tmp_path / f"{kind}-00.json"
    panel.write_text(json.dumps(dict(kind=kind, shard=0, model_sha=lineage["model_sha"],
                                     deals=[dict(seed=13, key=key, rows=rows)])))
    manifest = tmp_path / "SHA256SUMS"
    manifest.write_text(f"{us.sha256_file(panel)}  {panel.name}\n")
    report = tmp_path / "report.json"
    hold = tmp_path / "HOLD"
    argv = ["--package", str(pkg), "--package-sha", us.sha256_file(pkg),
            "--head", str(declare), "--head-sha", us.sha256_file(declare),
            "--excluded-keys", str(keys), "--panel-dir", str(tmp_path),
            "--panel-manifest", str(manifest), "--panel-sha", us.sha256_file(manifest),
            "--report", str(report), "--hold", str(hold)]
    hold.touch()
    with pytest.raises(ValueError, match="HOLD"):
        joint_panel.main(argv)
    hold.unlink()
    keys.write_text("deck:" + "b" * 64 + "\n")
    with pytest.raises(ValueError, match="holdout key digest differs"):
        joint_panel.main(argv)
    keys.write_text(key + "\n")
    assert joint_panel.main(argv) == 2
    measured = json.loads(report.read_text())
    assert measured["head_sha256"] == us.sha256_file(declare)
    assert measured["rt6_terminal_sha256"] == ["d" * 64]
    assert measured["r55_checkpoint_sha256"] == "e" * 64
    assert measured["admitted"] == 2
    expected_choices = [int(learned[:2, 0].argmax()), 0]
    assert measured["agreed"] == (expected_choices[0] == 1) + 1
    assert measured["mean_positive_w64_regret"] == pytest.approx(0.175 if expected_choices[0] == 0 else 0)
    assert measured["passed"] is False
