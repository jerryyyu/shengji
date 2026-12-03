"""Tests for S197 TD(lambda) 204-class categorical targets and real leaf-polish consumer."""
from __future__ import annotations

from pathlib import Path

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
    polish_with_td_targets,
    scalar_to_outcome_category,
    verify_sidecar_compatible_with_sparse_teacher,
    write_td_sidecar,
)
from shengji.rl.value_afterstate import OUTCOME_CLASSES
from shengji.train import unified_readout, unified_seq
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
        # Perturb the frozen prediction at the exact-anchored boundary index 3 wildly.
        preds_b[3] = 9.5

        t_a = compute_td_lambda_targets(
            preds_a, mc_outcome, exact_anchors={3: anchor_val}, lam=lam, mc_blend=0.5
        )
        t_b = compute_td_lambda_targets(
            preds_b, mc_outcome, exact_anchors={3: anchor_val}, lam=lam, mc_blend=0.5
        )
        # Predecessor index 2 (and all earlier indices 0, 1) must be bit-identical!
        np.testing.assert_array_equal(t_a, t_b)
        # At index 2 (direct predecessor of boundary 3): G_2 = (1-lam)*1.0 + lam*1.0 = 1.0,
        # blended 50/50 with mc_outcome (-2.0) -> 0.5*1.0 + 0.5*(-2.0) = -0.5.
        assert np.isclose(t_a[2], 0.5 * anchor_val + 0.5 * mc_outcome)
        assert np.isclose(t_a[3], anchor_val)

    # NaN or Inf anchor must raise ValueError (never propagate).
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

        # Expectation over OUTCOME_SUPPORT matches scalar TD(lambda) identically.
        expected_scalar = compute_td_lambda_targets(
            probs @ OUTCOME_SUPPORT,
            float(OUTCOME_SUPPORT[mc_cls]),
            exact_anchors={3: float(OUTCOME_SUPPORT[anc_cls])},
            lam=lam,
            mc_blend=0.5,
        )
        np.testing.assert_allclose(cat_targets @ OUTCOME_SUPPORT, expected_scalar, atol=1e-10)

        # Perturbing frozen predicted distribution at anchored step 3 leaves predecessor invariant.
        probs_alt = probs.copy()
        probs_alt[3] = np.full(OUTCOME_CLASSES, 1.0 / OUTCOME_CLASSES)
        cat_alt = compute_categorical_td_lambda_targets(
            probs_alt, mc_cls, exact_class_anchors={3: anc_cls}, lam=lam, mc_blend=0.5
        )
        np.testing.assert_allclose(cat_alt, cat_targets, atol=1e-12)

    # Team perspective flip negates expected signed level exactly.
    flipped = flip_perspective_dist(cat_targets)
    np.testing.assert_allclose(flipped @ OUTCOME_SUPPORT, -(cat_targets @ OUTCOME_SUPPORT), atol=1e-12)
    assert np.isclose(
        OUTCOME_SUPPORT[flip_perspective_class(anc_cls)], -OUTCOME_SUPPORT[anc_cls]
    )


def test_shard_td_lambda_producer_and_real_readout_polish_consumer(world, tmp_path):
    """End-to-end producer-to-consumer check on a real unified_readout cached shard:
    builds trajectory-bound 204-class TD(lambda) targets, validates #2325 sidecar
    contract, verifies zero-weight byte parity, and updates readout.value.* at weight 0.1."""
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
    val_shard = cache / "calib-0000.npz"
    assert train_shard.is_file() and val_shard.is_file()

    model, _ = unified_readout.load_checkpoint(str(ckpt))
    index = unified_seq.OutcomeIndex(unified_seq.parse_store_map(recipe.store_map))
    payload = build_shard_td_lambda_targets(
        entries[:recipe.group_chunks],
        train_shard,
        model.readout,
        index,
        lam=0.8,
        mc_blend=0.5,
    )
    assert payload["trajectories"] > 0
    assert len(payload["leaf_indices"]) > 0
    assert payload["probs"].shape == (len(payload["leaf_indices"]), OUTCOME_CLASSES)

    class_sidecar, _ = write_td_sidecar(sidecars, train_shard, payload)
    dense = verify_sidecar_compatible_with_sparse_teacher(class_sidecar, train_shard)
    assert int((dense >= 0).sum()) == len(payload["leaf_indices"])

    # 1. Zero-weight control with sidecar must be bit-identical to baseline without sidecar.
    res_plain = polish_with_td_targets(
        ckpt, train_shard, val_shard, sidecar_dir=None, teacher_weight=0.0, epochs=1, seed=11
    )
    res_zero = polish_with_td_targets(
        ckpt, train_shard, val_shard, sidecar_dir=sidecars, teacher_weight=0.0, epochs=1, seed=11
    )
    for k in res_plain["state_dict"]:
        assert torch.equal(res_plain["state_dict"][k], res_zero["state_dict"][k])
    assert res_plain["val_metrics"] == res_zero["val_metrics"]

    # 2. Positive teacher weight updates readout.value.* in both hard (#2325) and soft 204-class modes,
    #    while held-out val_metrics scores unmodified true round outcomes.
    for mode in ("categorical_hard", "categorical_soft"):
        res_td = polish_with_td_targets(
            ckpt,
            train_shard,
            val_shard,
            sidecar_dir=sidecars,
            teacher_weight=0.1,
            mode=mode,
            epochs=1,
            seed=11,
        )
        assert any(
            not torch.equal(res_plain["state_dict"][k], res_td["state_dict"][k])
            for k in res_plain["state_dict"]
            if k.startswith("readout.value.")
        )
        assert all(np.isfinite(float(v)) for v in res_td["val_metrics"].values())
