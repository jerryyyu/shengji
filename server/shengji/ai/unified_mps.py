"""Opt-in PyTorch FP32/MPS accelerator for batched first-lead trunk projection.

Accelerates ``UnifiedNumpy.first_lead_card_states`` (used by ``udv`` declare
and ``ubv`` bury site scoring in ``train.unified_slots``) on Apple Silicon MPS
(or CPU for device-parity tests) without importing ``torch`` on the default
NumPy serving path.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
import importlib
from typing import Any

import numpy as np

from ._smolgen_numpy import N_CARDS, SMOLGEN_COMPRESS
from .unified_numpy import UnifiedNumpy, UnifiedNumpyError

LAYERNORM_EPS = 1e-5
DEFAULT_SITE_BATCH_SIZE = 8
SITE_PROJECTION_KEYS = frozenset(("first_lead_inputs", "first_lead_map", "first_lead_projector"))


@dataclass(frozen=True, slots=True)
class FirstLeadProjection:
    """Inseparable first-lead projection callable and its bound package/backend identity."""

    project: Callable[[Sequence[Mapping[str, Any]]], tuple[np.ndarray, np.ndarray]]
    package_sha256: str
    backend: str
    batch_size: int = 64

    def __post_init__(self) -> None:
        if not callable(self.project):
            raise UnifiedNumpyError("first_lead_projector.project must be callable")
        if not isinstance(self.package_sha256, str) or len(self.package_sha256) != 64:
            raise UnifiedNumpyError("first_lead_projector requires a 64-hex package_sha256")
        if not isinstance(self.backend, str) or not self.backend:
            raise UnifiedNumpyError("first_lead_projector requires a non-empty backend name")
        if type(self.batch_size) is not int or self.batch_size < 1:
            raise UnifiedNumpyError("first_lead_projector.batch_size must be a positive int")
        owner = getattr(self.project, "__self__", None)
        owner_sha = getattr(owner, "package_sha256", None)
        if owner_sha is not None and owner_sha != self.package_sha256:
            raise UnifiedNumpyError("first_lead_projector callable owner package differs from claimed sha256")
        owner_backend = getattr(owner, "backend", None)
        if owner_backend is not None and owner_backend != self.backend:
            raise UnifiedNumpyError("first_lead_projector callable owner backend differs from claimed backend")


def apply_site_projection(site: dict[str, Any], source: Any) -> None:  # noqa: ANN401 - duck-typed bot attr
    """Copy only allowed projection keys onto ``site`` so internal bookkeeping cannot be overwritten."""
    if isinstance(source, Mapping):
        for key in SITE_PROJECTION_KEYS:
            if key in source:
                site[key] = source[key]


def resolve_site_projector(
    site: Mapping[str, Any],
    model: Any,  # noqa: ANN401
    error_cls: type[Exception],
) -> tuple[Any, int]:
    """Return ``(project_fn, batch_size)`` after verifying any bound ``FirstLeadProjection``."""
    proj = site.get("first_lead_projector")
    if proj is None:
        return model.first_lead_card_states, DEFAULT_SITE_BATCH_SIZE
    if not isinstance(proj, FirstLeadProjection):
        raise error_cls("first_lead_projector must be a FirstLeadProjection")
    expected = getattr(model, "package_sha256", None)
    if not expected or proj.package_sha256 != expected:
        raise error_cls("first_lead_projector package sha256 differs from installed readout")
    return proj.project, proj.batch_size


def stamp_site_projection(entry: dict[str, Any], site: Mapping[str, Any]) -> None:
    """Record bound projection backend and package identity on the decision record."""
    proj = site.get("first_lead_projector")
    if isinstance(proj, FirstLeadProjection):
        entry["projection_backend"] = proj.backend
        entry["projection_package"] = proj.package_sha256[:8]


def _load_torch() -> Any:  # noqa: ANN401 - optional runtime dependency
    return importlib.import_module("torch")


class MPSFirstLeadProjector:
    """Batched PyTorch FP32 twin of ``UnifiedNumpy.first_lead_card_states``."""

    def __init__(self, model: UnifiedNumpy, *, device: str = "mps", batch_size: int = 64) -> None:
        if batch_size < 1:
            raise UnifiedNumpyError("batch_size must be positive")
        sha = getattr(model, "package_sha256", None)
        if not isinstance(sha, str) or len(sha) != 64:
            raise UnifiedNumpyError("first-lead projector requires a hashed unified model package")
        torch = _load_torch()
        if device == "mps" and not torch.backends.mps.is_available():
            raise UnifiedNumpyError("MPS device requested but torch.backends.mps is unavailable")
        self._torch = torch
        self.device = torch.device(device)
        self.backend = str(device)
        self.batch_size = int(batch_size)
        trunk = model.trunk
        self.d = trunk.d
        self.heads = trunk.heads
        self.head_dim = self.d // self.heads
        self.xattn_layers = int(trunk.config["xattn_layers"])
        self.card_self_attn = bool(trunk.config["card_self_attn"])
        self.smolgen_dim = int(trunk.smolgen_dim)
        self.package_sha256 = sha
        # Copy immutable read-only NumPy arrays before moving to torch tensors.
        self._w = {
            k: torch.from_numpy(np.ascontiguousarray(v, np.float32).copy()).to(self.device)
            for k, v in trunk.w.items()
        }
        self._wt = {
            k: torch.from_numpy(np.ascontiguousarray(v.T, np.float32).copy()).to(self.device)
            for k, v in trunk.w.items()
            if v.ndim == 2
        }
        self._first_attn = [
            torch.from_numpy(np.ascontiguousarray(a, np.float32).copy()).to(self.device)
            for a in model._first_lead_attention
        ]

    def _smolgen_bias(self, x: Any) -> Any:  # noqa: ANN401 - torch.Tensor
        if not self.smolgen_dim:
            return None
        f_ops = self._torch.nn.functional
        w, wt = self._w, self._wt
        batch = x.shape[0]
        u = (x @ wt["smolgen_compress.weight"]).reshape(batch, N_CARDS * SMOLGEN_COMPRESS)
        u = f_ops.gelu(
            f_ops.layer_norm(
                u @ wt["smolgen_fc1.weight"] + w["smolgen_fc1.bias"],
                (self.smolgen_dim,),
                w["smolgen_ln1.weight"],
                w["smolgen_ln1.bias"],
                LAYERNORM_EPS,
            ),
        )
        u = f_ops.gelu(
            f_ops.layer_norm(
                u @ wt["smolgen_fc2.weight"] + w["smolgen_fc2.bias"],
                (self.heads * self.smolgen_dim,),
                w["smolgen_ln2.weight"],
                w["smolgen_ln2.bias"],
                LAYERNORM_EPS,
            ),
        )
        u = u.reshape(batch, self.heads, self.smolgen_dim)
        bias = u @ wt["smolgen_out.weight"] + w["smolgen_out.bias"]
        return bias.reshape(batch, self.heads, N_CARDS, N_CARDS)

    def _card_self_attn(self, q: Any) -> Any:  # noqa: ANN401 - torch.Tensor
        f_ops = self._torch.nn.functional
        w, wt = self._w, self._wt
        batch = q.shape[0]
        x = f_ops.layer_norm(q, (self.d,), w["self_ln.weight"], w["self_ln.bias"], LAYERNORM_EPS)
        qkv = x @ wt["self_attn.in_proj_weight"] + w["self_attn.in_proj_bias"]
        qq, kk, vv = (t.view(batch, N_CARDS, self.heads, self.head_dim).transpose(1, 2) for t in qkv.chunk(3, dim=-1))
        out = f_ops.scaled_dot_product_attention(qq, kk, vv, attn_mask=self._smolgen_bias(x))
        q = q + out.transpose(1, 2).reshape(batch, N_CARDS, self.d) @ wt["self_attn.out_proj.weight"] + w["self_attn.out_proj.bias"]
        ff = f_ops.layer_norm(q, (self.d,), w["self_ff.0.weight"], w["self_ff.0.bias"], LAYERNORM_EPS)
        ff = f_ops.gelu(ff @ wt["self_ff.1.weight"] + w["self_ff.1.bias"])
        return q + ff @ wt["self_ff.3.weight"] + w["self_ff.3.bias"]

    def _pack_tensors(self, inputs: Sequence[Mapping[str, Any]]) -> tuple[Any, Any, Any]:
        torch = self._torch
        cf_np = np.ascontiguousarray(np.stack([inp["card_feat"] for inp in inputs]), dtype=np.float32)
        x_np = np.ascontiguousarray(np.stack([inp["X"] for inp in inputs]), dtype=np.float32)
        rc_np = np.ascontiguousarray(
            np.concatenate(
                (
                    np.stack([inp["row_card"] for inp in inputs]).astype(np.float32),
                    np.stack([inp["M"] for inp in inputs]).astype(np.float32),
                ),
                axis=-1,
            ),
            dtype=np.float32,
        )
        return (
            torch.from_numpy(cf_np).to(self.device),
            torch.from_numpy(x_np).to(self.device),
            torch.from_numpy(rc_np).to(self.device),
        )

    def project_inputs(self, inputs: Sequence[Mapping[str, Any]]) -> tuple[np.ndarray, np.ndarray]:
        """Return ``((B, 54, d) card states, (B, x_hidden) row contexts)`` as float32 NumPy arrays."""
        if not inputs:
            raise UnifiedNumpyError("first_lead_card_states requires at least one input")
        if any(len(inp["tok_int"]) for inp in inputs):
            raise UnifiedNumpyError("first lead cannot have play history")
        f_ops = self._torch.nn.functional
        w, wt = self._w, self._wt
        with self._torch.inference_mode():
            cf, x_in, rc = self._pack_tensors(inputs)
            ce = w["card_id"] + cf @ wt["card_feat.weight"] + w["card_feat.bias"]
            g = f_ops.relu(x_in @ wt["x_mlp.0.weight"] + w["x_mlp.0.bias"])
            g = f_ops.relu(g @ wt["x_mlp.2.weight"] + w["x_mlp.2.bias"])
            q = (
                ce
                + rc @ wt["row_card.weight"]
                + w["row_card.bias"]
                + (g @ wt["x_to_q.weight"] + w["x_to_q.bias"]).unsqueeze(-2)
            )
            for i in range(self.xattn_layers):
                q = q + self._first_attn[i] + w[f"xattn.{i}.o.bias"]
                ff = f_ops.layer_norm(q, (self.d,), w[f"ff.{i}.0.weight"], w[f"ff.{i}.0.bias"], LAYERNORM_EPS)
                ff = f_ops.gelu(ff @ wt[f"ff.{i}.1.weight"] + w[f"ff.{i}.1.bias"])
                q = q + ff @ wt[f"ff.{i}.3.weight"] + w[f"ff.{i}.3.bias"]
            if self.card_self_attn:
                q = self._card_self_attn(q)
            return q.cpu().numpy(), g.cpu().numpy()

    def site_projection(self) -> dict[str, Any]:
        """Return ``unified_site_projection`` / ``unified_declare_projection`` config dict."""
        return {
            "first_lead_projector": FirstLeadProjection(
                project=self.project_inputs,
                package_sha256=self.package_sha256,
                backend=self.backend,
                batch_size=self.batch_size,
            ),
        }
