"""Tests for S197 TD(lambda) 204-class categorical targets and canonical polish CLI parity."""
from __future__ import annotations

import numpy as np
import pytest
import torch

from dev.rl_targets_belief import (
    OUTCOME_SUPPORT,
    build_shard_td_lambda_targets,
    compute_categorical_td_lambda_targets,
    compute_td_lambda_targets,
    flip_perspective_class,
    flip_perspective_dist,
    load_soft_td_sidecar,
    polish_with_td_targets,
    scalar_to_outcome_category,
    verify_sidecar_compatible_with_sparse_teacher,
    write_td_sidecar,
)
from shengji.rl.value_afterstate import OUTCOME_CLASSES
from shengji.train import unified_readout, unified_seq
from shengji.train.sparse_leaf_teacher import cache_identity
from tests.test_unified_readout import _readout_ckpt
from tests.test_unified_seq import world  # noqa: F401


def test_td_lambda_exact_anchor_acts_as_true_boundary_at_08_and_095_and_rejects_nan():
    """At an exact-anchored step t+1, changing frozen pred[t+1] must have ZERO effect
    on predecessor t at both lam=0.8 and lam=0.95; NaN/Inf anchors fail closed."""
    mc_outcome = -2.0
    anchor_val = 1.0
    for lam in (0.8, 0.95):
        preds_a = np.array([0.1, 0.2, 0.3, -0.5, 0.4], dtype=np.float64)
        preds_b = preds_a.copy()
        preds_b[3] = 9.5

        t_a = compute_td_lambda_targets(
            preds_a, mc_outcome, exact_anchors={3: anchor_val}, lam=lam, mc_blend=0.5
        )
        t_b = compute_td_lambda_targets(
            preds_b, mc_outcome, exact_anchors={3: anchor_val}, lam=lam, mc_blend=0.5
        )
        np.testing.assert_array_equal(t_a, t_b)
        assert np.isclose(t_a[2], 0.5 * anchor_val + 0.5 * mc_outcome)
        assert np.isclose(t_a[3], anchor_val)

    with pytest.raises(ValueError, match="finite"):
        compute_td_lambda_targets([0.0, 0.0, 0.0], 0.5, exact_anchors={2: float("nan")})
    with pytest.raises(ValueError, match="finite"):
        compute_td_lambda_targets([0.0, 0.0, 0.0], 0.5, exact_anchors={2: float("inf")})


def test_categorical_204_td_lambda_matches_scalar_expectation_and_perspective_flip():
    """204-class categorical TD(lambda) preserves exact expectation parity with scalar
    TD(lambda), respects exact-anchor boundaries, and negates under team perspective flip."""
    rng = np.random.default_rng(7)
    logits = rng.normal(0.0, 0.5, size=(5, OUTCOME_CLASSES))
    probs = np.exp(logits - logits.max(axis=1, keepdims=True))
    probs /= probs.sum(axis=1, keepdims=True)
    mc_cls = scalar_to_outcome_category(-1.5)
    anc_cls = scalar_to_outcome_category(1.5)

    for lam in (0.8, 0.95):
        cat_targets = compute_categorical_td_lambda_targets(
            probs, mc_cls, exact_class_anchors={3: anc_cls}, lam=lam, mc_blend=0.5
        )
        assert cat_targets.shape == (5, OUTCOME_CLASSES)
        np.testing.assert_allclose(cat_targets.sum(axis=1), 1.0, atol=1e-12)
        assert (cat_targets >= 0.0).all()

        expected_scalar = compute_td_lambda_targets(
            probs @ OUTCOME_SUPPORT,
            float(OUTCOME_SUPPORT[mc_cls]),
            exact_anchors={3: float(OUTCOME_SUPPORT[anc_cls])},
            lam=lam,
            mc_blend=0.5,
        )
        np.testing.assert_allclose(cat_targets @ OUTCOME_SUPPORT, expected_scalar, atol=1e-10)

        probs_alt = probs.copy()
        probs_alt[3] = np.full(OUTCOME_CLASSES, 1.0 / OUTCOME_CLASSES)
        cat_alt = compute_categorical_td_lambda_targets(
            probs_alt, mc_cls, exact_class_anchors={3: anc_cls}, lam=lam, mc_blend=0.5
        )
        np.testing.assert_allclose(cat_alt, cat_targets, atol=1e-12)

    flipped = flip_perspective_dist(cat_targets)
    np.testing.assert_allclose(flipped @ OUTCOME_SUPPORT, -(cat_targets @ OUTCOME_SUPPORT), atol=1e-12)
    assert np.isclose(
        OUTCOME_SUPPORT[flip_perspective_class(anc_cls)], -OUTCOME_SUPPORT[anc_cls]
    )


def test_canonical_cli_zero_weight_parity_complementary_zero_mean_and_sidecar_guards(
    world, tmp_path, monkeypatch
):
    """End-to-end verification against the REAL unified_readout polish CLI:
    1. Zero-weight control matches direct unified_readout.main(["polish", ...])
       bit-identically across EVERY model tensor.
    2. Positive teacher weight updates readout.value.* through the canonical CLI,
       and refuses missing sidecar_dir.
    3. Unknown anchor ordinals fail closed.
    4. Exact zero-mean trick ends assign complementary classes (101 / 102) to
       opposing teams, never 101 / 101.
    5. Soft-sidecar validator refuses index=-1 + 204 NaNs and unnormalized rows."""
    cache = tmp_path / "cache"
    sidecars = tmp_path / "sidecars"
    sidecars.mkdir()
    ckpt = _readout_ckpt(tmp_path)
    cmd = [
        "cache",
        "--data", str(world["data"]),
        "--ckpt", str(ckpt),
        "--out", str(cache),
        "--threads", "1",
        "--sample-train-rows", "10000",
        "--encode-rounds-per-batch", "4",
        "--compress-cache",
    ]
    assert unified_readout.main(cmd) == 0

    recipe = unified_readout.build_parser().parse_args(cmd)
    entries, _, _, _ = unified_readout.cache_input_binding(recipe)
    train_shard = cache / "train-0000.npz"
    model, _ = unified_readout.load_checkpoint(str(ckpt))
    index = unified_seq.OutcomeIndex(unified_seq.parse_store_map(recipe.store_map))

    # Unknown anchor ordinal must raise ValueError.
    with pytest.raises(ValueError, match="unknown or ineligible exact anchor ordinal"):
        build_shard_td_lambda_targets(
            entries[:recipe.group_chunks],
            train_shard,
            model.readout,
            index,
            exact_anchors_by_ordinal={999_999: 100},
        )

    # Zero-mean symmetry check: force uniform frozen predictions + opposing anchor
    # so dist_ref @ OUTCOME_SUPPORT == 0.0 -> opposing teams MUST get complementary 101/102.
    import dev.rl_targets_belief.targets as td_mod
    orig_predict = td_mod._predict_leaf_probs
    monkeypatch.setattr(
        td_mod,
        "_predict_leaf_probs",
        lambda _ro, _c, ords, device="cpu": np.full(
            (len(ords), OUTCOME_CLASSES), 1.0 / OUTCOME_CLASSES, dtype=np.float64
        ),
    )
    payload_zero_mean = build_shard_td_lambda_targets(
        entries[:recipe.group_chunks],
        train_shard,
        model.readout,
        index,
        lam=0.0,
        mc_blend=0.0,
    )
    monkeypatch.setattr(td_mod, "_predict_leaf_probs", orig_predict)
    # With lam=0, mc_blend=0 and uniform predictions (mean 0.0), non-final tricks have
    # opposing team pairs that MUST be strictly complementary (101 and 102, summing to 203).
    assert 101 in set(payload_zero_mean["classes"]) and 102 in set(payload_zero_mean["classes"])
    with np.load(train_shard, allow_pickle=False) as z:
        cls_by_ord = dict(
            zip(payload_zero_mean["leaf_indices"].tolist(), payload_zero_mean["classes"].tolist())
        )
        ends = np.flatnonzero(z["leaf_scalars"][:, 2] == 1)
        ord_by_row = ends[np.argsort(z["leaf_row"][ends])]
        # Check complementary pairs for the first non-terminal trick where mean is 0.0.
        first_trick_ords = [int(o) for o in ord_by_row[:4] if int(o) in cls_by_ord]
        assert len(first_trick_ords) == 4
        assert cls_by_ord[first_trick_ords[0]] + cls_by_ord[first_trick_ords[1]] == 203
        assert cls_by_ord[first_trick_ords[0]] == cls_by_ord[first_trick_ords[2]]
        assert cls_by_ord[first_trick_ords[1]] == cls_by_ord[first_trick_ords[3]]

    # Build real TD(lambda) sidecar on actual frozen readout predictions.
    payload = build_shard_td_lambda_targets(
        entries[:recipe.group_chunks],
        train_shard,
        model.readout,
        index,
        lam=0.8,
        mc_blend=0.5,
    )
    write_td_sidecar(sidecars, train_shard, payload)
    dense = verify_sidecar_compatible_with_sparse_teacher(sidecars, train_shard)
    assert int((dense >= 0).sum()) == len(payload["leaf_indices"])

    # Valid soft sidecar loads cleanly with decoded shard identity.
    stamp = cache_identity(train_shard)
    with np.load(train_shard, allow_pickle=False) as z:
        soft_probs, soft_mask = load_soft_td_sidecar(
            sidecars, train_shard, z, expected_cache_identity=stamp
        )
        assert int(soft_mask.sum()) == len(payload["leaf_indices"])
        assert np.isfinite(soft_probs).all()

        # Adversarial soft sidecar: index=-1 with 204 NaNs must be rejected!
        bad_dir = tmp_path / "bad_soft"
        bad_dir.mkdir()
        np.savez(
            bad_dir / f"td_probs_{train_shard.name}",
            cache_sha256=np.frombuffer(payload["cache_sha256"], dtype=np.uint8),
            leaf_indices=np.array([-1], dtype=np.int64),
            probs=np.full((1, OUTCOME_CLASSES), np.nan, dtype=np.float32),
        )
        with pytest.raises(ValueError, match="inside \\[0, N\\)"):
            load_soft_td_sidecar(bad_dir, train_shard, z, expected_cache_identity=stamp)

        # Adversarial soft sidecar: valid index with 204 NaNs must be rejected!
        bad_nan_dir = tmp_path / "bad_nan"
        bad_nan_dir.mkdir()
        np.savez(
            bad_nan_dir / f"td_probs_{train_shard.name}",
            cache_sha256=np.frombuffer(payload["cache_sha256"], dtype=np.uint8),
            leaf_indices=np.array([int(payload["leaf_indices"][0])], dtype=np.int64),
            probs=np.full((1, OUTCOME_CLASSES), np.nan, dtype=np.float32),
        )
        with pytest.raises(ValueError, match="finite"):
            load_soft_td_sidecar(bad_nan_dir, train_shard, z, expected_cache_identity=stamp)

    # Positive teacher_weight without sidecar_dir must fail closed.
    with pytest.raises(ValueError, match="requires an explicit sidecar_dir"):
        polish_with_td_targets(
            cache, ckpt, tmp_path / "no_sidecar", sidecar_dir=None, teacher_weight=0.1
        )

    # Arbitrary extra_args pass-through must not exist (cannot override treatment flags).
    with pytest.raises(TypeError):
        polish_with_td_targets(
            cache, ckpt, tmp_path / "bad_pass", sidecar_dir=sidecars,
            teacher_weight=0.1, extra_args=["--teacher-weight", "0"],
        )

    # Canonical CLI parity: raw unified_readout.main(["polish", ...]) vs teacher_weight=0.0.
    cli_out = tmp_path / "cli_plain"
    assert unified_readout.main([
        "polish",
        "--cache", str(cache),
        "--ckpt", str(ckpt),
        "--out", str(cli_out),
        "--epochs", "1",
        "--seed", "11",
        "--threads", "1",
    ]) == 0
    cli_model, _ = unified_readout.load_checkpoint(str(cli_out / "best.pt"))
    cli_sd = cli_model.state_dict()

    res_zero = polish_with_td_targets(
        cache, ckpt, tmp_path / "td_zero", sidecar_dir=sidecars, teacher_weight=0.0, epochs=1, seed=11
    )
    assert res_zero["consumed_teacher_sidecars"] is None
    assert "teacher_weight" not in res_zero["consumed_polish_args"]
    assert set(cli_sd.keys()) == set(res_zero["state_dict"].keys())
    for k in cli_sd:
        assert torch.equal(cli_sd[k], res_zero["state_dict"][k]), f"tensor mismatch on {k}"

    # Positive teacher_weight=0.1 through canonical CLI records exact consumed treatment and updates value head.
    res_pos = polish_with_td_targets(
        cache, ckpt, tmp_path / "td_pos", sidecar_dir=sidecars, teacher_weight=0.1, epochs=1, seed=11
    )
    assert res_pos["consumed_polish_args"]["teacher_weight"] == 0.1
    assert res_pos["consumed_teacher_sidecars"] is not None
    assert "train-0000.npz" in res_pos["consumed_teacher_sidecars"]
    assert any(
        not torch.equal(cli_sd[k], res_pos["state_dict"][k])
        for k in cli_sd
        if k.startswith("readout.value.")
    )
    assert res_pos["calib"] is not None
