"""204-class leaf-polish consumer for S197 TD(lambda) categorical targets.

Consumes the ``#2325`` ``sparse_leaf_teacher`` sidecar schema (hard 204-class
targets ``classes``) or soft 204-class TD(lambda) distributions (``probs``)
directly on top of ``shengji.train.unified_readout`` without modifying any
production file under ``server/shengji/``.

- Training batches add ``teacher_weight * masked_ce(value_logits, td_target)``
  when ``teacher_weight > 0``.
- ``teacher_weight == 0.0`` skips the auxiliary term completely, guaranteeing
  byte-identical weights with the unmodified baseline polish loop.
- Held-out evaluation always scores against the unmodified true round outcomes
  (``unified_readout.polish_eval``), never against TD(lambda) targets.
"""
from __future__ import annotations

from hashlib import file_digest
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

from shengji.rl.value_afterstate import OUTCOME_CLASSES
from shengji.train import unified_readout

SPARSE_TEACHER_FIELDS = frozenset({"cache_sha256", "leaf_indices", "classes"})


def verify_sidecar_compatible_with_sparse_teacher(sidecar_path: Path, shard_path: Path) -> np.ndarray:
    """Validate a sparse class sidecar against the exact ``#2325`` contract and return dense labels."""
    shard_path = Path(shard_path)
    with shard_path.open("rb") as stream:
        expected_sha = file_digest(stream, "sha256").digest()
    with np.load(shard_path, allow_pickle=False) as z:
        n = len(z["leaf_row"])
        scalars = z["leaf_scalars"]
        planes = z["leaf_planes"]
    with np.load(sidecar_path, allow_pickle=False) as s:
        if set(s.files) != SPARSE_TEACHER_FIELDS:
            raise ValueError(f"unexpected sidecar fields: {set(s.files)}")
        cache_sha = s["cache_sha256"]
        indices = s["leaf_indices"]
        classes = s["classes"]
    if cache_sha.shape != (32,) or cache_sha.dtype != np.uint8 or cache_sha.tobytes() != expected_sha:
        raise ValueError("sidecar cache_sha256 differs from shard bytes")
    if indices.ndim != 1 or classes.shape != indices.shape:
        raise ValueError("indices and classes must be 1D arrays of equal shape")
    if len(np.unique(indices)) != len(indices) or (indices < 0).any() or (indices >= n).any():
        raise ValueError("sidecar leaf_indices must be unique and inside shard bounds")
    if (classes < 0).any() or (classes >= OUTCOME_CLASSES).any():
        raise ValueError("sidecar classes outside [0, 204)")
    if len(indices):
        if not (scalars[indices, 2] == 1).all():
            raise ValueError("sidecar targets require completed trick leaves")
        if not planes[indices, :4].any(axis=(1, 2)).all():
            raise ValueError("sidecar targets must omit terminal leaves")
    dense = np.full(n, -1, dtype=np.int64)
    dense[indices] = classes.astype(np.int64)
    return dense


def _load_soft_sidecar(probs_path: Path, shard_path: Path) -> tuple[np.ndarray, np.ndarray]:
    with Path(shard_path).open("rb") as stream:
        expected_sha = file_digest(stream, "sha256").digest()
    with np.load(shard_path, allow_pickle=False) as z:
        n = len(z["leaf_row"])
    with np.load(probs_path, allow_pickle=False) as s:
        if s["cache_sha256"].tobytes() != expected_sha:
            raise ValueError("soft TD sidecar cache_sha256 differs from shard bytes")
        indices = s["leaf_indices"].astype(np.int64)
        probs = s["probs"].astype(np.float32)
    dense_probs = np.zeros((n, OUTCOME_CLASSES), dtype=np.float32)
    mask = np.zeros(n, dtype=bool)
    dense_probs[indices] = probs
    mask[indices] = True
    return dense_probs, mask


def polish_with_td_targets(
    ckpt_path: Path,
    train_shard: Path,
    val_shard: Path,
    *,
    sidecar_dir: Path | None = None,
    teacher_weight: float = 0.0,
    mode: str = "categorical_hard",
    epochs: int = 1,
    batch_size: int = 256,
    lr: float = 1e-3,
    reply_weight: float = 1.0,
    seed: int = 0,
    device: str = "cpu",
) -> dict:
    """Run deterministic 204-class leaf polish with optional TD(lambda) targets.

    - ``mode="categorical_hard"`` consumes the exact ``#2325`` sparse class
      sidecar (``classes`` in ``0..203``) via masked cross-entropy.
    - ``mode="categorical_soft"`` consumes the 204-class soft TD(lambda)
      distribution sidecar via masked soft cross-entropy.
    - When ``teacher_weight == 0.0``, the auxiliary branch is completely
      omitted so weights and held-out true-outcome metrics are bit-identical
      to polishing with ``sidecar_dir=None``.
    """
    if mode not in ("categorical_hard", "categorical_soft"):
        raise ValueError(f"unsupported mode: {mode!r}")
    if teacher_weight < 0.0 or not np.isfinite(teacher_weight):
        raise ValueError("teacher_weight must be finite and >= 0")

    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)
    dev = torch.device(device)
    model, _ = unified_readout.load_checkpoint(str(ckpt_path))
    model = model.to(dev)
    readout = model.readout
    readout.train()
    opt = torch.optim.AdamW(readout.parameters(), lr=lr)

    with np.load(train_shard, allow_pickle=False) as z:
        train_z = {k: z[k] for k in z.files}
    with np.load(val_shard, allow_pickle=False) as z:
        val_z = {k: z[k] for k in z.files}

    dense_classes = None
    dense_probs = None
    soft_mask = None
    if sidecar_dir is not None:
        class_path = Path(sidecar_dir) / Path(train_shard).name
        dense_classes = verify_sidecar_compatible_with_sparse_teacher(class_path, train_shard)
        if mode == "categorical_soft":
            probs_path = Path(sidecar_dir) / f"{Path(train_shard).stem}.td_probs.npz"
            dense_probs, soft_mask = _load_soft_sidecar(probs_path, train_shard)

    n = len(train_z["leaf_row"])
    steps = 0
    for _ in range(epochs):
        order = rng.permutation(n)
        for start in range(0, n, batch_size):
            pick = np.sort(order[start:start + batch_size])
            t = unified_readout._polish_tensors(train_z, pick, device=dev)
            S, c, planes, scalars, target, reply, hand, has = t
            logits, r_logits = readout.body(S, c, planes, scalars)
            v_ce = F.cross_entropy(logits, target, reduction="none")
            rl = torch.log_softmax(r_logits.masked_fill(~hand, -1e9), -1)
            r_ce = -((reply / reply.sum(-1, keepdim=True).clamp_min(1.0)) * rl).sum(-1) * has
            loss = unified_readout.polish_objective(v_ce, r_ce, has, reply_weight)

            if teacher_weight > 0.0 and sidecar_dir is not None:
                if mode == "categorical_hard" and dense_classes is not None:
                    t_cls = torch.from_numpy(dense_classes[pick]).to(dev)
                    valid = t_cls >= 0
                    if valid.any():
                        aux = F.cross_entropy(logits, t_cls, reduction="sum", ignore_index=-1)
                        loss = loss + float(teacher_weight) * aux / valid.sum().clamp_min(1)
                elif mode == "categorical_soft" and dense_probs is not None and soft_mask is not None:
                    valid_np = soft_mask[pick]
                    if valid_np.any():
                        valid_t = torch.from_numpy(valid_np).to(dev)
                        q_soft = torch.from_numpy(dense_probs[pick][valid_np]).to(dev)
                        log_p = F.log_softmax(logits[valid_t], dim=-1)
                        aux = -(q_soft * log_p).sum(dim=-1).mean()
                        loss = loss + float(teacher_weight) * aux

            opt.zero_grad()
            loss.backward()
            opt.step()
            steps += 1

    # Always score held-out evaluation on unmodified true round outcomes.
    readout.eval()
    val_metrics = unified_readout.polish_eval(readout, val_z, batch=batch_size, device=dev)
    return {
        "steps": steps,
        "teacher_weight": float(teacher_weight),
        "mode": mode,
        "val_metrics": val_metrics,
        "state_dict": {k: v.detach().cpu().clone() for k, v in model.state_dict().items()},
    }
