"""S197 TD(lambda) categorical target construction for 204-class leaf-readout polish.

Constructs trajectory-bound, team-perspective-aligned TD(lambda) targets on the
exact 204-class outcome support (``OUTCOME_CLASSES = 204``):

- At any exact-anchored trick-end boundary ``t + 1``, the exact ground-truth
  value/class replaces BOTH the one-step bootstrap term and the multi-step
  continuation backed up into predecessor ``t`` so the frozen model prediction
  at an anchored boundary never leaks backward.
- Operates identically in scalar signed-level space and in 204-class
  categorical distribution space (exact expectation parity by linearity), and
  projects onto the ``#2325`` ``sparse_leaf_teacher`` sidecar schema
  (``cache_sha256``, ``leaf_indices``, ``classes`` in ``0..203``) plus optional
  204-class soft distributions for soft cross-entropy polishing.
"""
from __future__ import annotations

from hashlib import file_digest
import math
from pathlib import Path
from typing import Mapping, Sequence

import numpy as np
import torch

from shengji.rl.value_afterstate import OUTCOME_CLASSES, category_signed_level
from shengji.train import belief_seq, unified_readout, unified_seq

OUTCOME_SUPPORT = np.array(
    [float(category_signed_level(c)) for c in range(OUTCOME_CLASSES)],
    dtype=np.float64,
)


def flip_perspective_class(category: int) -> int:
    """Flip a 204-class outcome index between attacker and banker perspectives."""
    c = int(category)
    if not (0 <= c < OUTCOME_CLASSES):
        raise ValueError(f"outcome category {c} outside [0, {OUTCOME_CLASSES})")
    return (OUTCOME_CLASSES - 1) - c


def flip_perspective_dist(probs: np.ndarray) -> np.ndarray:
    """Flip a 204-class outcome distribution between attacker and banker perspectives."""
    arr = np.asarray(probs, dtype=np.float64)
    if arr.shape[-1] != OUTCOME_CLASSES:
        raise ValueError(f"expected last dim {OUTCOME_CLASSES}, got {arr.shape}")
    return arr[..., ::-1].copy()


def scalar_to_outcome_category(signed_level: float) -> int:
    """Project a finite signed-level return onto the nearest 204-class outcome index."""
    val = float(signed_level)
    if not math.isfinite(val):
        raise ValueError(f"signed_level must be finite, got {signed_level!r}")
    return int(np.argmin(np.abs(OUTCOME_SUPPORT - val)))


def compute_td_lambda_targets(
    predicted_values: Sequence[float] | np.ndarray,
    mc_outcome: float,
    *,
    exact_anchors: Mapping[int, float] | None = None,
    lam: float = 0.8,
    mc_blend: float = 0.5,
) -> np.ndarray:
    """Compute scalar TD(lambda) targets blended with ``mc_outcome``.

    Exact boundary semantics:
      - Every anchor value in ``exact_anchors`` must be finite and within
        ``[0, T)``; non-finite anchors fail closed with ``ValueError``.
      - At any anchored step ``t + 1``, ``exact_anchors[t + 1]`` is used for
        BOTH the one-step ``(1 - lam)`` term and the ``lam`` continuation term
        when computing predecessor ``G_t``, so changing ``predicted_values[t + 1]``
        has zero effect on ``G_t`` or any earlier step.
      - Non-anchored steps return ``(1 - mc_blend) * G_t + mc_blend * mc_outcome``;
        anchored steps retain ``exact_anchors[t]``.
    """
    if not math.isfinite(lam) or not (0.0 <= lam <= 1.0):
        raise ValueError("lam must be finite and in [0, 1]")
    if not math.isfinite(mc_blend) or not (0.0 <= mc_blend <= 1.0):
        raise ValueError("mc_blend must be finite and in [0, 1]")
    v = np.asarray(predicted_values, dtype=np.float64)
    if v.ndim != 1 or len(v) == 0:
        raise ValueError("predicted_values must be a non-empty 1D array")
    if not np.isfinite(v).all() or not math.isfinite(mc_outcome):
        raise ValueError("predicted_values and mc_outcome must be finite")

    t_len = len(v)
    anchors: dict[int, float] = {}
    for idx, raw_val in (exact_anchors or {}).items():
        i = int(idx)
        val = float(raw_val)
        if not (0 <= i < t_len):
            raise ValueError(f"exact anchor index {i} outside [0, {t_len})")
        if not math.isfinite(val):
            raise ValueError(f"exact anchor at index {i} must be finite, got {raw_val!r}")
        anchors[i] = val

    # Effective one-step bootstrap value replaces frozen predictions at anchored boundaries.
    eff_v = v.copy()
    for i, val in anchors.items():
        eff_v[i] = val

    td = np.empty(t_len, dtype=np.float64)
    next_g = float(mc_outcome)
    for t in range(t_len - 1, -1, -1):
        if t in anchors:
            val = anchors[t]
            td[t] = val
            next_g = val
        elif t == t_len - 1:
            td[t] = float(mc_outcome)
            next_g = float(mc_outcome)
        else:
            g_t = (1.0 - lam) * float(eff_v[t + 1]) + lam * next_g
            td[t] = g_t
            next_g = g_t

    out = (1.0 - mc_blend) * td + mc_blend * float(mc_outcome)
    for i, val in anchors.items():
        out[i] = val
    return out


def compute_categorical_td_lambda_targets(
    predicted_probs: np.ndarray,
    mc_class: int,
    *,
    exact_class_anchors: Mapping[int, int] | None = None,
    lam: float = 0.8,
    mc_blend: float = 0.5,
) -> np.ndarray:
    """Compute 204-class categorical TD(lambda) target distributions.

    Returns a ``(T, 204)`` float64 matrix of valid probability distributions
    whose expected signed levels ``targets @ OUTCOME_SUPPORT`` match
    ``compute_td_lambda_targets`` identically. At any anchored boundary
    ``t + 1``, the one-hot exact class replaces BOTH the ``(1 - lam)`` and
    ``lam`` terms backing up into predecessor ``t``.
    """
    if not math.isfinite(lam) or not (0.0 <= lam <= 1.0):
        raise ValueError("lam must be finite and in [0, 1]")
    if not math.isfinite(mc_blend) or not (0.0 <= mc_blend <= 1.0):
        raise ValueError("mc_blend must be finite and in [0, 1]")
    mc_c = int(mc_class)
    if not (0 <= mc_c < OUTCOME_CLASSES):
        raise ValueError(f"mc_class {mc_c} outside [0, {OUTCOME_CLASSES})")

    probs = np.asarray(predicted_probs, dtype=np.float64)
    if probs.ndim != 2 or probs.shape[0] == 0 or probs.shape[1] != OUTCOME_CLASSES:
        raise ValueError(f"predicted_probs must have shape (T, {OUTCOME_CLASSES}), got {probs.shape}")
    if not np.isfinite(probs).all() or (probs < -1e-12).any():
        raise ValueError("predicted_probs must be finite and non-negative")
    row_sums = probs.sum(axis=1, keepdims=True)
    if not np.allclose(row_sums, 1.0, atol=1e-4):
        raise ValueError("each predicted_probs row must sum to 1.0")
    probs = np.clip(probs, 0.0, 1.0)
    probs = probs / probs.sum(axis=1, keepdims=True)

    t_len = probs.shape[0]
    anchors: dict[int, int] = {}
    for idx, raw_cls in (exact_class_anchors or {}).items():
        if isinstance(raw_cls, float) and not math.isfinite(raw_cls):
            raise ValueError(f"exact class anchor at index {idx} must be a finite int")
        i = int(idx)
        c = int(raw_cls)
        if not (0 <= i < t_len):
            raise ValueError(f"exact anchor index {i} outside [0, {t_len})")
        if not (0 <= c < OUTCOME_CLASSES):
            raise ValueError(f"exact class {c} outside [0, {OUTCOME_CLASSES})")
        anchors[i] = c

    def _onehot(c: int) -> np.ndarray:
        vec = np.zeros(OUTCOME_CLASSES, dtype=np.float64)
        vec[c] = 1.0
        return vec

    eff_p = probs.copy()
    for i, c in anchors.items():
        eff_p[i] = _onehot(c)

    z_vec = _onehot(mc_c)
    td = np.empty((t_len, OUTCOME_CLASSES), dtype=np.float64)
    next_g = z_vec.copy()
    for t in range(t_len - 1, -1, -1):
        if t in anchors:
            e_vec = _onehot(anchors[t])
            td[t] = e_vec
            next_g = e_vec
        elif t == t_len - 1:
            td[t] = z_vec
            next_g = z_vec
        else:
            g_t = (1.0 - lam) * eff_p[t + 1] + lam * next_g
            td[t] = g_t
            next_g = g_t

    out = (1.0 - mc_blend) * td + mc_blend * z_vec[None, :]
    for i, c in anchors.items():
        out[i] = _onehot(c)
    return out


def _shard_sha256(shard_path: Path) -> bytes:
    with Path(shard_path).open("rb") as stream:
        return file_digest(stream, "sha256").digest()


def _predict_leaf_probs(readout, cached: dict, ordinals: np.ndarray, *, device: str = "cpu") -> np.ndarray:
    """Run the frozen readout on cached leaf ``ordinals`` and return ``(N, 204)`` probs."""
    if len(ordinals) == 0:
        return np.empty((0, OUTCOME_CLASSES), dtype=np.float64)
    readout.eval()
    dev = torch.device(device)
    out = np.empty((len(ordinals), OUTCOME_CLASSES), dtype=np.float64)
    batch = 4096
    with torch.no_grad():
        for start in range(0, len(ordinals), batch):
            pick = ordinals[start:start + batch]
            t = unified_readout._polish_tensors(cached, pick, device=dev)
            S, c, planes, scalars = t[:4]
            logits, _ = readout.body(S, c, planes, scalars)
            out[start:start + len(pick)] = torch.softmax(logits, dim=-1).cpu().numpy()
    return out


def build_shard_td_lambda_targets(
    entries: Sequence[dict],
    shard_path: Path,
    readout,
    index: unified_seq.OutcomeIndex,
    *,
    lam: float = 0.8,
    mc_blend: float = 0.5,
    exact_anchors_by_ordinal: Mapping[int, int] | None = None,
    device: str = "cpu",
) -> dict:
    """Build trajectory-bound, team-perspective-aligned TD(lambda) targets for one cache shard.

    Links each non-terminal end-of-trick leaf (``leaf_scalars[:, 2] == 1``) to
    the next trick end in the exact same ``(store, cluster, round_index)``
    trajectory in a unified team perspective, then maps every leaf's target back
    to its own actor's team perspective.

    Returns a dict with ``leaf_indices`` (sorted int64), ``classes`` (uint8 in
    ``0..203``, compatible with ``#2325`` ``sparse_leaf_teacher``), ``probs``
    (float32 ``(N, 204)`` distributions), and ``trajectories`` count.
    """
    with np.load(shard_path, allow_pickle=False) as z:
        cached = {k: z[k] for k in z.files}

    ends = np.flatnonzero(cached["leaf_scalars"][:, 2] == 1)
    rows = cached["leaf_row"][ends]
    if not np.array_equal(np.sort(rows), np.arange(len(rows))):
        raise ValueError("cache must have one completed trick leaf per decision")
    ordinal_by_row = ends[np.argsort(rows)]
    nonterminal = cached["leaf_planes"][:, :4].any(axis=(1, 2))

    # Predict frozen readout 204-class distributions on all end-of-trick leaves once.
    end_probs = _predict_leaf_probs(readout, cached, ordinal_by_row, device=device)
    prob_by_ordinal = {int(o): end_probs[i] for i, o in enumerate(ordinal_by_row)}
    exact_map = {int(k): int(v) for k, v in (exact_anchors_by_ordinal or {}).items()}

    offset = 0
    verified = belief_seq._Verified()
    out_classes: dict[int, int] = {}
    out_probs: dict[int, np.ndarray] = {}
    trajectories = 0

    for entry in entries:
        part = unified_seq.load_unified_part(entry, verified, index)
        size = len(part["X"])
        ordinals = ordinal_by_row[offset:offset + size]
        if not np.array_equal(cached["leaf_target"][ordinals], part["q_target"]):
            raise ValueError("cached baseline targets differ from extract")
        offset += size

        # Group decisions by exact trajectory (store, cluster, round_index).
        traj_map: dict[tuple[int, int, int], list[int]] = {}
        for local_i in range(size):
            key = (int(part["store"][local_i]), int(part["cluster"][local_i]), int(part["round_index"][local_i]))
            traj_map.setdefault(key, []).append(local_i)

        for local_indices in traj_map.values():
            local_indices.sort(key=lambda idx: int(part["row_ply"][idx]))
            # Group plays inside the round into trick-end steps by trick number (row_ply // 4).
            tricks: list[list[int]] = []
            cur_trick_id: int | None = None
            for idx in local_indices:
                tid = int(part["row_ply"][idx]) // 4
                if cur_trick_id != tid:
                    tricks.append([])
                    cur_trick_id = tid
                tricks[-1].append(idx)
            if not tricks:
                continue
            trajectories += 1

            # Choose the first leaf's team as the canonical reference perspective for this round.
            ref_row = tricks[0][0]
            ref_target = int(part["q_target"][ref_row])
            ref_team = int(part["row_seat"][ref_row]) % 2

            trick_probs = np.empty((len(tricks), OUTCOME_CLASSES), dtype=np.float64)
            trick_anchors: dict[int, int] = {}
            for t_idx, trick_rows in enumerate(tricks):
                # Average frozen predictions across seats in this trick end in canonical perspective.
                aligned_preds = []
                for idx in trick_rows:
                    ord_i = int(ordinals[idx])
                    same_team = (int(part["row_seat"][idx]) % 2) == ref_team
                    expected_target = ref_target if same_team else flip_perspective_class(ref_target)
                    if int(part["q_target"][idx]) != expected_target:
                        raise ValueError("inconsistent team-perspective round outcome inside trajectory")
                    p_leaf = prob_by_ordinal[ord_i]
                    aligned_preds.append(p_leaf if same_team else flip_perspective_dist(p_leaf))
                    if ord_i in exact_map:
                        anc_cls = exact_map[ord_i] if same_team else flip_perspective_class(exact_map[ord_i])
                        if t_idx in trick_anchors and trick_anchors[t_idx] != anc_cls:
                            raise ValueError("conflicting exact anchors across seats in the same trick")
                        trick_anchors[t_idx] = anc_cls
                trick_probs[t_idx] = np.mean(aligned_preds, axis=0)

            td_dists = compute_categorical_td_lambda_targets(
                trick_probs,
                ref_target,
                exact_class_anchors=trick_anchors,
                lam=lam,
                mc_blend=mc_blend,
            )

            # Map back to each non-terminal leaf's exact actor-team perspective.
            for t_idx, trick_rows in enumerate(tricks):
                dist_ref = td_dists[t_idx]
                for idx in trick_rows:
                    ord_i = int(ordinals[idx])
                    if not nonterminal[ord_i]:
                        continue
                    same_team = (int(part["row_seat"][idx]) % 2) == ref_team
                    dist_actor = dist_ref if same_team else flip_perspective_dist(dist_ref)
                    out_probs[ord_i] = dist_actor.astype(np.float32)
                    expected_level = float(dist_actor @ OUTCOME_SUPPORT)
                    out_classes[ord_i] = scalar_to_outcome_category(expected_level)

    if offset != len(rows):
        raise ValueError("cache and source have different decision counts")

    indices = np.asarray(sorted(out_classes), dtype=np.int64)
    classes = np.asarray([out_classes[int(i)] for i in indices], dtype=np.uint8)
    probs = (
        np.stack([out_probs[int(i)] for i in indices]).astype(np.float32)
        if len(indices)
        else np.empty((0, OUTCOME_CLASSES), dtype=np.float32)
    )
    return {
        "cache_sha256": _shard_sha256(shard_path),
        "leaf_indices": indices,
        "classes": classes,
        "probs": probs,
        "trajectories": trajectories,
        "rows": offset,
    }


def write_td_sidecar(sidecar_dir: Path, shard_path: Path, payload: dict) -> tuple[Path, Path]:
    """Write a ``#2325``-compatible sparse class sidecar plus soft-distribution sidecar.

    - ``<sidecar_dir>/<shard_name>`` contains the exact three ``#2325``
      ``sparse_leaf_teacher`` arrays: ``cache_sha256`` (uint8[32]),
      ``leaf_indices`` (int64[N]), and ``classes`` (uint8[N] in ``0..203``).
    - ``<sidecar_dir>/<shard_stem>.td_probs.npz`` stores the matching
      ``(N, 204)`` float32 categorical TD(lambda) distributions bound to the
      same ``cache_sha256`` and ``leaf_indices``.
    """
    sidecar_dir = Path(sidecar_dir)
    if not sidecar_dir.is_dir():
        raise ValueError(f"sidecar_dir must already exist: {sidecar_dir}")
    shard_path = Path(shard_path)
    sha_arr = np.frombuffer(payload["cache_sha256"], dtype=np.uint8)
    indices = np.asarray(payload["leaf_indices"], dtype=np.int64)
    classes = np.asarray(payload["classes"], dtype=np.uint8)
    probs = np.asarray(payload["probs"], dtype=np.float32)

    class_path = sidecar_dir / shard_path.name
    probs_path = sidecar_dir / f"{shard_path.stem}.td_probs.npz"
    if class_path.exists() or probs_path.exists():
        raise FileExistsError(f"refusing to overwrite existing sidecar in {sidecar_dir}")
    np.savez(class_path, cache_sha256=sha_arr, leaf_indices=indices, classes=classes)
    np.savez(probs_path, cache_sha256=sha_arr, leaf_indices=indices, probs=probs)
    return class_path, probs_path
