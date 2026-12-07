"""Complete-world value evaluator and the world/afterstate helpers its consumers share.

A value net that sees the SAMPLED hidden hands scores complete rounds: the
evaluator stacks every reached position into one batched forward pass and
returns the expected signed level from a seat's team perspective; terminal
positions take ``terminal_distribution`` exactly and never touch the model.
The served consumer is pv-search on a NumPy package
(``cwv_numpy_evaluator.NumpyCompleteWorldEvaluator``, a subclass of
:class:`CompleteWorldEvaluator`); the Torch evaluator remains the reference the
NumPy backend is checked against.

Everything a checkpoint needs is consumed through the value-checkpoint API only:
``value_checkpoint.load_checkpoint``, ``value_afterstate.tensors_from_round``
and ``terminal_distribution``, ``value_metrics.category_signed_level``.  This
module owns batching (stack tensors, one forward per call), the encoder
identity gate and the opt-in MLP static-input adapter. The adapter preserves
reference refusal behavior while omitting history rows the MLP discards;
it never changes the checkpoint-bound training encoder.

Stable consumer API:

    evaluator = shared_evaluator(package)                # a NumPy package (.npz)
    worlds, attempts = sample_worlds(mc_bot, rnd, seat, W)
        # W canonicalised complete worlds ``(hands, buried)`` through
        # production's sampler on ANY MCBot instance (its rng, its counters)
    positions = positions_from_candidates(rnd, seat, candidates, worlds,
                                          finish_trick=True)
        # every (world, candidate) afterstate, WORLD-MAJOR: index
        # ``w * len(candidates) + k``; reshape (len(worlds), len(candidates))
    values = evaluator.score(positions, seat)            # np.ndarray float64
        # expected signed level from ``seat``'s TEAM perspective, ONE batch;
        # terminal positions are exact and never touch the model
    values = evaluator.score_many(positions, seats)      # per-row perspective
        # row i from seats[i]'s team, still ONE batch

Checkpoint metadata contract (the retired training build wrote
``metadata["encoder"]`` with this identity): the checkpoint must declare the afterstate
encoder it was trained against.  :func:`afterstate_encoder_identity` is that recipe --
schema ``shengji-cwv-encoder-identity-v1`` over the executable closure of
``tensors_from_round`` -- and tests/test_encoder_bytes_golden.py pins its value per
version (``CURRENT_CWV``).  Accepted declarations, any one of
which must equal the live ``implementation_sha256`` (or, for hand-made checkpoints, the sha256 of
``value_afterstate.py`` itself):

    metadata["encoder"]            = {"implementation_sha256": <sha>, ...} | <sha>
    metadata["encoder_identity"]   = {"implementation_sha256": <sha>, ...} | <sha>
    metadata["afterstate_encoder"] = <sha>

A checkpoint without any of these is foreign and is refused; so is one whose
declared sha matches neither (the refusal names the drifted source files
when the declaration carries ``source_sha256s``).  The training build's
``mlp`` architecture ignores the history tensor, so the evaluator feeds it a
one-row history instead of the padded sequence; the sequence architectures
receive the full history.
"""

from __future__ import annotations


import copy
import hashlib
import os
import time
from functools import lru_cache, partial
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from ..engine.round import Round, Trick, TrickPlay
from ..rl.encode_versions import check_version
from ..rl.value_afterstate_v2 import tensors_from_round as tensors_from_round_v2
from ..rl.value_afterstate import (
    PUBLIC_DIM,
    AFTERSTATE_SCHEMA,
    OUTCOME_CLASSES,
    ValueAfterstateTensors,
    category_signed_level,
    tensors_from_round,
    terminal_distribution,
)
from .cwv_static_encoding import (
    static_encoding_identity,
    tensors_from_round_static,
)
from .mcbot import MCBot
from .memory import Memory


@lru_cache(maxsize=8)
def _versioned_encoder(builder, version):
    """Stable dispatch identity for cross-batch tensor reuse.

    Only the builder/version are retained, never models, rounds or tensors.
    A replaced builder gets a distinct key, preserving diagnostic overrides.
    """
    return partial(builder, version=version)


#: The identity schema every published CWV checkpoint declares.
AFTERSTATE_IDENTITY_SCHEMA = "shengji-cwv-encoder-identity-v1"

_SHENGJI = Path(__file__).resolve().parents[1]
#: The executable closure of ``tensors_from_round`` and the training bridge
#: the afterstate
#: module, the public observation encoder and its Memory, the public-history
#: encoder, the card/combo/round engine and the record rebuild/utility
#: helpers.  Editing any of these changes what a checkpoint is scored on, so
#: it changes the identity a checkpoint must carry.
AFTERSTATE_SOURCE_PATHS = {
    "value_afterstate": _SHENGJI / "rl" / "value_afterstate.py",
    "encode": _SHENGJI / "rl" / "encode.py",
    "douzero_micro": _SHENGJI / "rl" / "douzero_micro.py",
    "public_history": _SHENGJI / "rl" / "public_history.py",
    "memory": _SHENGJI / "ai" / "memory.py",
    "cards": _SHENGJI / "engine" / "cards.py",
    "combos": _SHENGJI / "engine" / "combos.py",
    "round": _SHENGJI / "engine" / "round.py",
    "rebuild": _SHENGJI / "harvest" / "rebuild.py",
    "teacher_v1": _SHENGJI / "teacher_v1.py",
}


def afterstate_source_paths(version: int = 1) -> dict[str, Path]:
    """The closure per encoder version: v1/v2 hash the frozen ten
    files; v4 also binds the two files that compute its public columns."""
    paths = dict(AFTERSTATE_SOURCE_PATHS)
    version = check_version(version)
    if version >= 4:
        paths["encode_versions"] = _SHENGJI / "rl" / "encode_versions.py"
        if version == 4:
            paths["encode_opponent_pairs"] = _SHENGJI / "rl" / "encode_opponent_pairs.py"
        if version == 5:
            paths["encode_banker_kitty"] = _SHENGJI / "rl" / "encode_banker_kitty.py"
        if version == 6:
            paths["encode_banker_kitty_corrected"] = (
                _SHENGJI / "rl" / "encode_banker_kitty_corrected.py")
        if version == 7:
            paths["encode_next_actor"] = _SHENGJI / "rl" / "encode_next_actor.py"
    return paths


class CWVError(RuntimeError):
    """A checkpoint, evaluator batch, prior table or decision drifted."""


class CWVCheckpointMismatch(CWVError):
    """The checkpoint is foreign or was trained against another encoder."""


# ------------------------------------------------------------------ identity

def file_sha256(path: str | os.PathLike[str]) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


#: The same table as ``rl.encode.PUBLISHED_SOURCE_SHA256``
#: (tests/test_encoder_bytes_golden.py asserts it).
PUBLISHED_SOURCE_SHA256 = {
    "memory": "905873b332fd54471070b25ce24f100b813c9a9f234c1b50254d00895140cf51",
    "encode": "819fe2b2fc3cb9f0dd18cfd1c916b2387e92d97345f6dda212b2f149c7e7408b",
    "encode_versions": "8e85d046c1d09a387fc51f1f3f40c4fa992469ba981d6ad3def5f61c60a11b55",
}


def local_encoder_identity(version: int = 1) -> dict[str, Any]:
    """The CWV encoder identity recipe that published checkpoints declare.

    v1 is the historical payload, byte for byte; a later encoder version
    appends ``enc_version:<n>`` to the payload before the source digests, so the
    same frozen files hash to a DIFFERENT identity per version."""
    version = check_version(version)
    sources = {name: file_sha256(path)
               for name, path in afterstate_source_paths(version).items()}
    # PUBLISHED_SOURCE_SHA256: memory.py, encode.py and encode_versions.py were edited
    # for speed with output proven byte-identical (tests/test_encoder_bytes_golden.py is
    # the guard), so they are hashed at their pre-change digests and archived checkpoints
    # keep matching.  Applied BEFORE the dispatcher pin below, so a published version's
    # dispatcher digest still wins: a published version pins the dispatcher digest it
    # shipped with, so adding a later version does not refuse its checkpoints.
    for name, digest in PUBLISHED_SOURCE_SHA256.items():
        if name in sources:
            sources[name] = digest
    published_dispatcher = {
        4: "aa8528a636f5d59a326afbf7826043a9fcd670ddb610e36ca78f551c3c60a88b",
    }.get(version)
    if published_dispatcher is not None:
        sources["encode_versions"] = published_dispatcher
    parts = [AFTERSTATE_IDENTITY_SCHEMA, AFTERSTATE_SCHEMA]
    if version != 1:
        parts.append(f"enc_version:{version}")
    payload = "|".join(
        parts + [f"{name}:{digest}" for name, digest in sorted(sources.items())])
    return {
        "identity_schema": AFTERSTATE_IDENTITY_SCHEMA,
        "afterstate_schema": AFTERSTATE_SCHEMA,
        "enc_version": version,
        "implementation_sha256": hashlib.sha256(payload.encode("ascii")).hexdigest(),
        "source_sha256s": sources,
    }


def declared_encoder_version(metadata: Mapping[str, Any]) -> int:
    """The encoder version a checkpoint DECLARES (``metadata['encoder']
    ['enc_version']``; archived checkpoints predate the field and are v1)."""
    encoder = metadata.get("encoder")
    value = encoder.get("enc_version", 1) if isinstance(encoder, Mapping) else 1
    try:
        return check_version(value)
    except ValueError:
        raise CWVCheckpointMismatch(
            f"checkpoint declares an unknown encoder version {value!r}") from None


def bind_encoder_version(metadata: Mapping[str, Any], model: Any, *,
                         path: str | os.PathLike[str] | None = None) -> int:
    """Refuse a checkpoint whose DECLARED encoder version (what the identity
    gate validates) is not the MODEL's (what inference encodes with).  A
    missing declaration is v1 only when the model config is v1."""
    label = f"{path}: " if path is not None else ""
    actual = int(getattr(getattr(model, "config", None), "enc_version", 1))
    encoder = metadata.get("encoder")
    value = encoder.get("enc_version") if isinstance(encoder, Mapping) else None
    if value is None:
        if actual != 1:
            raise CWVCheckpointMismatch(
                f"{label}checkpoint metadata declares no encoder version but the model "
                f"config is encoder v{actual}; refusing")
        return 1
    declared = declared_encoder_version(metadata)
    if declared != actual:
        raise CWVCheckpointMismatch(
            f"{label}checkpoint metadata declares encoder v{declared} but the model config "
            f"is encoder v{actual}; the identity would be validated at one version and the "
            "net encoded at another; refusing")
    return declared


def afterstate_encoder_identity(version: int = 1) -> dict[str, Any]:
    """Rehash the afterstate encoder's executable closure on every call.

    Always the local replica, so serving never imports the training build;
    tests/test_encoder_bytes_golden.py pins its value per version.
    """
    return local_encoder_identity(version)


_DECLARATION_KEYS = ("implementation_sha256", "afterstate_sha256",
                     "value_afterstate_sha256", "sha256", "identity")


def _sha_values(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, Mapping):
        return [inner for key, inner in value.items()
                if key in _DECLARATION_KEYS and isinstance(inner, str)]
    return []


def _declared_sources(metadata: Mapping[str, Any]) -> Mapping[str, str]:
    for key in ("encoder", "encoder_identity", "afterstate_encoder_identity"):
        value = metadata.get(key)
        if isinstance(value, Mapping) and isinstance(value.get("source_sha256s"), Mapping):
            return value["source_sha256s"]
    return {}


def declared_encoder_shas(metadata: Mapping[str, Any]) -> list[str]:
    """Every encoder sha a checkpoint's metadata declares (possibly none)."""
    found: list[str] = []
    for key in ("encoder", "encoder_identity", "afterstate_encoder",
                "afterstate_encoder_identity", "encoder_sha256"):
        found.extend(_sha_values(metadata.get(key)))
    return [sha for sha in found if isinstance(sha, str) and sha]


def verify_checkpoint_identity(metadata: Mapping[str, Any], *,
                               path: str | os.PathLike[str] | None = None,
                               identity: Mapping[str, Any] | None = None) -> str:
    """Refuse a foreign checkpoint or an encoder mismatch; return the match.

    Dispatch is on the version the checkpoint DECLARES.  v1 (every archived
    checkpoint) is checked against exactly the set it always was -- the v1
    implementation sha or the value_afterstate.py digest.  A later version
    is checked against that version's implementation sha only, so a v1
    checkpoint is never accepted as v2 nor a v2 one as v1."""
    version = declared_encoder_version(metadata)
    current = dict(identity if identity is not None
                   else afterstate_encoder_identity(version))
    accepted = {current["implementation_sha256"]}
    if version == 1:
        accepted.add(current["source_sha256s"]["value_afterstate"])
    declared = declared_encoder_shas(metadata)
    label = f"{path}: " if path is not None else ""
    if not declared:
        raise CWVCheckpointMismatch(
            f"{label}checkpoint carries no afterstate encoder identity; "
            "refusing a foreign checkpoint (expected metadata['encoder']"
            "['implementation_sha256'])")
    for sha in declared:
        if sha in accepted:
            return sha
    from .cwv_encoder_compat import legacy_encoder_identities
    for legacy in legacy_encoder_identities(current, AFTERSTATE_SOURCE_PATHS):
        if legacy is not None and legacy in declared:
            return legacy
    drifted = sorted(
        name for name, sha in _declared_sources(metadata).items()
        if name in current["source_sha256s"] and current["source_sha256s"][name] != sha)
    detail = (f"; drifted sources: {', '.join(drifted)}" if drifted else "")
    raise CWVCheckpointMismatch(
        f"{label}checkpoint encoder identity {[s[:12] for s in declared]} "
        f"matches neither the afterstate encoder "
        f"{current['implementation_sha256'][:12]} nor value_afterstate.py "
        f"{current['source_sha256s']['value_afterstate'][:12]}; a net may "
        f"only score the encoding it was trained on{detail}")


@lru_cache(maxsize=8)
def _cached_checkpoint(path: str, mtime_ns: int, size: int):
    del mtime_ns, size            # part of the key: a replaced file reloads
    from ..rl.value_checkpoint import load_checkpoint
    model, metadata = load_checkpoint(path, map_location="cpu")
    bind_encoder_version(metadata, model, path=path)
    verify_checkpoint_identity(metadata, path=path)
    for parameter in model.parameters():
        parameter.requires_grad_(False)
    return model, metadata, file_sha256(path)


def load_cwv_checkpoint(path: str | os.PathLike[str]):
    """``(model, metadata, file_sha256)`` through ``value_checkpoint.load_checkpoint``, gated."""
    resolved = Path(path).resolve()
    if not resolved.is_file():
        raise CWVError(f"checkpoint not found: {resolved}")
    stat = resolved.stat()
    return _cached_checkpoint(str(resolved), stat.st_mtime_ns, stat.st_size)


def checkpoint_id(path: str | os.PathLike[str]) -> str:
    """``<ckpt8>``: the first eight hex digits of the file's sha256."""
    return file_sha256(path)[:8]


# ----------------------------------------------------------------- evaluator

def _stack(rows: Sequence[ValueAfterstateTensors], *, history_free: bool = False):
    """Stack validated afterstate tensors into one padded torch batch.

    ``history_free`` (the ``mlp`` architecture, which never reads the
    history) sends a one-row zero history with a true mask instead of the
    padded sequence: same public/world/perspective bytes, none of the
    ``rows x 100 x 64`` allocation.
    """
    import torch

    width = rows[0].history.shape[1]
    if history_free:
        history = np.zeros((len(rows), 1, width), dtype=np.float32)
        mask = np.ones((len(rows), 1), dtype=np.bool_)
    else:
        length = max(len(row.history) for row in rows)
        history = np.zeros((len(rows), length, width), dtype=np.float32)
        mask = np.zeros((len(rows), length), dtype=np.bool_)
        for index, row in enumerate(rows):
            n = len(row.history)
            history[index, :n] = row.history
            mask[index, :n] = True
    return (torch.from_numpy(np.stack([row.public for row in rows])),
            torch.from_numpy(history), torch.from_numpy(mask),
            torch.from_numpy(np.stack([row.world for row in rows])),
            torch.from_numpy(np.stack([row.perspective for row in rows])))


class CompleteWorldEvaluator:
    """Batched expected signed level of complete rounds, one forward per call.

    ``score(positions, root_seat)`` returns a float64 array aligned with
    ``positions``; every value is the expected signed level from
    ``root_seat``'s TEAM perspective.  Terminal positions never touch the
    model: they take ``terminal_distribution`` exactly.
    """

    backend = "torch"

    def __init__(self, checkpoint: str | os.PathLike[str] | None, *,
                 device: str = "cpu", threads: int | None = 1,
                 max_batch: int = 4096, model=None,
                 metadata: Mapping[str, Any] | None = None,
                 encoding: str = "reference", value_head: str | None = None):
        import torch

        if encoding not in ("reference", "mlp-static"):
            raise CWVError("encoding must be 'reference' or 'mlp-static'")
        if value_head not in (None, "outcome", "search-mean"):
            raise CWVError("value_head must be 'outcome' or 'search-mean'")

        if model is None:
            if checkpoint is None:
                raise CWVError("an evaluator needs a checkpoint or a model")
            model, metadata, sha = load_cwv_checkpoint(checkpoint)
            self.checkpoint_path = str(Path(checkpoint).resolve())
            self.checkpoint_sha256 = sha
        else:
            self.checkpoint_path = None if checkpoint is None else str(checkpoint)
            self.checkpoint_sha256 = None
        self.metadata = dict(metadata or {})
        self.model = model
        if hasattr(model, "to"):
            self.model = model.to(device)
        if hasattr(self.model, "eval"):
            self.model.eval()
        self.encoding = encoding
        # which head this evaluator reads.  None = the checkpoint's own
        # value_head; an override must name a head the net has (a refusal
        # here, never a silent fall-through to the other head).
        cfg = getattr(self.model, "config", None)
        configured = str(getattr(cfg, "value_head", "outcome"))
        if value_head == "search-mean" and not bool(getattr(cfg, "search_head", False)):
            raise CWVError("value_head 'search-mean': this checkpoint has no search-mean head")
        self.value_head = configured if value_head is None else value_head
        self.device = device
        if threads:
            torch.set_num_threads(int(threads))
        self.threads = threads
        if int(max_batch) < 1:
            raise CWVError("max_batch must be positive")
        self.max_batch = int(max_batch)
        self.support = np.asarray(
            [category_signed_level(index) for index in range(OUTCOME_CLASSES)],
            dtype=np.float64)
        self.positions = 0
        self.model_rows = 0
        self.terminal_rows = 0
        self.forward_calls = 0
        self.calls = 0
        self.wall_secs = 0.0
        self.cpu_secs = 0.0

    @property
    def ckpt8(self) -> str | None:
        return None if self.checkpoint_sha256 is None else self.checkpoint_sha256[:8]

    @property
    def enc_version(self) -> int:
        """The observation encoder version the LOADED net was trained on
        (``ValueModelConfig.enc_version``; a net without one is v1)."""
        return int(getattr(getattr(self.model, "config", None), "enc_version", 1))

    @property
    def encoder(self):
        """The tensor builder for this net's encoder version.  v1 keeps the
        historical choice (the fused static path or the reference); v2's
        static adapter widens the v1 MLP base with canonical v2 columns.
        The reference path retains its full history. A bare fused v1 row
        must never be served to a v2 net."""
        if self.enc_version == 1:
            return (tensors_from_round_static
                    if self.effective_encoding == "mlp-static"
                    else tensors_from_round)
        version = self.enc_version
        if self.effective_encoding == "mlp-static":
            return _versioned_encoder(tensors_from_round_static, version)
        return _versioned_encoder(tensors_from_round_v2, version)

    @property
    def effective_encoding(self) -> str:
        """Apply the static adapter only while the model is actually an MLP."""
        return ("mlp-static" if self.encoding == "mlp-static" and
                getattr(getattr(self.model, "config", None), "architecture", None)
                == "mlp" else "reference")

    def identity(self) -> dict[str, Any]:
        adapter = (static_encoding_identity()
                   if self.effective_encoding == "mlp-static" else None)
        return {"kind": "complete_world_value", "backend": self.backend,
                "checkpoint": self.checkpoint_path,
                "checkpoint_sha256": self.checkpoint_sha256,
                "ckpt8": self.ckpt8, "device": self.device,
                "threads": self.threads, "max_batch": self.max_batch,
                "encoding": self.encoding,
                "effective_encoding": self.effective_encoding,
                "adapter": adapter,
                # the head this evaluator reads (a numpy package binds the
                # head it was exported with in its own __init__); the outcome
                # head keeps the legacy omission
                **({"value_head": self.value_head} if self.value_head != "outcome" else {})}

    def score(self, positions: Sequence[Round], root_seat: int, *,
              tensor_cache=None) -> np.ndarray:
        """Every position from ONE seat's team perspective (one batch)."""
        seats = [int(root_seat)] * len(positions)
        # Preserve the existing override contract when reuse is not requested.
        if tensor_cache is None:
            return self.score_many(positions, seats)
        return self.score_many(positions, seats, tensor_cache=tensor_cache)

    def score_many(self, positions: Sequence[Round], seats: Sequence[int], *,
                   tensor_cache=None) -> np.ndarray:
        """Row ``i`` from ``seats[i]``'s TEAM perspective, still one batch.

        The perspective is a per-row input tensor, so positions whose moving
        seats differ (a reply ply whose leaders vary by world) share one
        forward pass; the row order is the caller's and is never permuted.
        """
        wall0, cpu0 = time.perf_counter(), time.process_time()
        n = len(positions)
        if n == 0:
            raise CWVError("evaluator received no positions")
        if len(seats) != n:
            raise CWVError("evaluator received misaligned seats")
        values = np.empty(n, dtype=np.float64)
        rows: list[ValueAfterstateTensors] = []
        pending: list[int] = []
        encoder = self.encoder
        for index, (rnd, root_seat) in enumerate(zip(positions, seats)):
            if rnd.phase == "round_end":
                values[index] = float(
                    terminal_distribution(rnd, root_seat) @ self.support)
            else:
                rows.append(encoder(rnd, root_seat) if tensor_cache is None else
                            tensor_cache.encode(rnd, encoder, root_seat))
                pending.append(index)
        if rows:
            values[pending] = self.probabilities(rows) @ self.support
        self.calls += 1
        self.positions += n
        self.model_rows += len(rows)
        self.terminal_rows += n - len(rows)
        self.wall_secs += time.perf_counter() - wall0
        self.cpu_secs += time.process_time() - cpu0
        return values

    def probabilities(self, rows: Sequence[ValueAfterstateTensors]) -> np.ndarray:
        """``(len(rows), 204)`` float64 outcome distributions, chunked forward."""
        import torch

        out = np.empty((len(rows), OUTCOME_CLASSES), dtype=np.float64)
        # The rows must be the width THIS net reads.  Checked here, before
        # the net, so a mis-routed encoder version is a named refusal rather
        # than a matmul error (or, worse, a silently v1-shaped tensor).
        want = int(getattr(getattr(self.model, "config", None), "public_dim", PUBLIC_DIM))
        widths = {int(row.public.shape[0]) for row in rows}
        if widths != {want}:
            raise CWVError(f"public tensor width {sorted(widths)} != the net's "
                           f"{want} (encoder v{self.enc_version})")
        history_free = getattr(getattr(self.model, "config", None),
                               "architecture", None) == "mlp"
        with torch.inference_mode():
            for start in range(0, len(rows), self.max_batch):
                chunk = rows[start:start + self.max_batch]
                public, history, mask, world, perspective = _stack(
                    chunk, history_free=history_free)
                if self.device != "cpu":
                    public, history, mask, world, perspective = (
                        public.to(self.device), history.to(self.device),
                        mask.to(self.device), world.to(self.device),
                        perspective.to(self.device))
                if self.value_head == "outcome":
                    logits = self.model(public, history, mask, world, perspective)
                else:
                    logits = self.model(public, history, mask, world, perspective,
                                        head=self.value_head)
                if tuple(logits.shape) != (len(chunk), OUTCOME_CLASSES) \
                        or not bool(torch.all(torch.isfinite(logits))):
                    raise CWVError("model logits drift")
                out[start:start + len(chunk)] = (
                    torch.softmax(logits, dim=1).double().cpu().numpy())
                self.forward_calls += 1
        if not bool(np.all(np.isfinite(out))) \
                or not bool(np.allclose(out.sum(axis=1), 1.0, rtol=0.0, atol=1e-5)):
            raise CWVError("model probability drift")
        return out


# ------------------------------------------------- worlds and afterstates

def sample_worlds(bot: MCBot, rnd: Round, seat: int, n: int, *, mem=None, check_budget=None
                  ) -> tuple[list[tuple[list[list[str]], list[str]]], int]:
    """``n`` canonicalised complete worlds through production's sampler.

    Uses ``bot``'s own ``_sample_hands`` (its rng and sampler counters) and
    ``_complete_determinized_hands`` (the validation + canonicalisation that
    ``MCBot._rollout`` applies), so every world is exactly what a production
    rollout would have received.  Returns ``(worlds, attempts)``; each world
    is ``(hands, buried)``.  A failed draw is skipped, never fabricated, and
    the attempt cap is production's ``SAMPLE_ATTEMPT_FACTOR``.
    An optional ``check_budget`` callback can stop between attempts; it never
    changes the default sampling stream or abandons an in-flight sampler call.
    """
    if mem is None:
        mem = Memory(rnd, seat, own_kitty=getattr(bot, "BANKER_KITTY", True))
    worlds: list[tuple[list[list[str]], list[str]]] = []
    attempts = 0
    cap = n * bot.SAMPLE_ATTEMPT_FACTOR
    while len(worlds) < n and attempts < cap:
        if check_budget is not None:
            check_budget()
        attempts += 1
        sampled = bot._sample_hands(rnd, seat, mem)
        if sampled is None:
            continue
        hands, buried = sampled
        worlds.append((
            bot._complete_determinized_hands(rnd, seat, hands, buried=buried),
            sorted(buried)))
    if check_budget is not None:
        check_budget()
    return worlds, attempts


_DEFAULT_FINISHER: Any = None


def default_finisher():
    """The heuristic that finishes a trick when no policy is supplied."""
    global _DEFAULT_FINISHER
    if _DEFAULT_FINISHER is None:
        from .heuristic import HeuristicBot
        _DEFAULT_FINISHER = HeuristicBot()
    return _DEFAULT_FINISHER


def finish_current_trick(clone: Round, policy=None) -> None:
    """Let ``policy`` play until the CURRENT trick resolves, never further."""
    policy = default_finisher() if policy is None else policy
    while clone.phase == "play" and clone.trick is not None and clone.trick.plays:
        s = clone.turn
        assert s is not None
        clone.play(s, policy.decide_play(clone, s))


def afterstate(rnd: Round, seat: int, hands: Sequence[Sequence[str]],
               buried: Sequence[str], candidate: Sequence[str], *,
               finish_trick: bool = False, policy=None,
               _lead_validation=None) -> Round:
    """Clone exactly as ``MCBot._rollout`` does, play ``candidate``, stop."""
    clone: Round = copy.copy(rnd)
    clone.hands = [list(hand) for hand in hands]
    clone.buried = list(buried)
    assert rnd.trick is not None
    clone.trick = Trick(
        leader=rnd.trick.leader,
        plays=[TrickPlay(p.seat, list(p.cards)) for p in rnd.trick.plays])
    clone.history = list(rnd.history)
    clone.last_trick = rnd.last_trick
    clone.message = None
    clone._trusted_rollout = True
    clone._determinized_world = True
    if _lead_validation is not None:
        from ..engine.legal import PreparedLeadValidation
        if type(_lead_validation) is not PreparedLeadValidation:
            raise CWVError("afterstate requires an exact prepared lead context")
    if _lead_validation is not None and not clone.trick.plays:
        # Keep the engine and its checkpoint-bound source identity unchanged.
        # A failed throw reduces to a single component, whose ordinary play
        # validation is cheap. Standing throws deliberately validate again.
        clone._require(seat, "play")
        others = [clone.hands[s] for s in range(4) if s != seat]
        accepted, message = _lead_validation.validate(
            list(candidate), clone.hands[seat], others, clone.ordering)
        clone.play(seat, accepted)
        # The accepted component stands on its own, so preserve the original
        # submitted throw's penalty message. A lead cannot resolve the trick.
        if message is not None:
            clone.message = message
    else:
        clone.play(seat, list(candidate))
    if finish_trick:
        finish_current_trick(clone, policy)
    return clone


def positions_from_candidates(rnd: Round, seat: int,
                              candidates: Sequence[Sequence[str]],
                              worlds: Sequence[tuple[Sequence[Sequence[str]], Sequence[str]]],
                              finish_trick: bool = True, *, policy=None) -> list[Round]:
    """Every (world, candidate) afterstate for one batched ``score`` call.

    WORLD-MAJOR: position ``w * len(candidates) + k`` is candidate ``k``
    played in world ``w``, so ``values.reshape(len(worlds), len(candidates))``
    recovers the matrix.  ``worlds`` are ``(hands, buried)`` pairs as
    returned by :func:`sample_worlds`.  With ``finish_trick`` the heuristic
    (or ``policy``) completes only the current trick, so the net is not asked
    to model who wins it.
    """
    if not candidates or not worlds:
        raise CWVError("positions need at least one candidate and one world")
    return [afterstate(rnd, seat, hands, buried, candidate,
                       finish_trick=finish_trick, policy=policy)
            for hands, buried in worlds for candidate in candidates]


# ----------------------------------------------------------- child position

def child_position(clone: Round, seat: int, cards: Sequence[str]) -> Round:
    """``clone`` with ``seat`` having played ``cards`` -- a fresh object, the
    parent untouched (same shallow-copy discipline as :func:`afterstate`)."""
    child: Round = copy.copy(clone)
    child.hands = [list(hand) for hand in clone.hands]
    child.buried = list(clone.buried)
    assert clone.trick is not None
    child.trick = Trick(
        leader=clone.trick.leader,
        plays=[TrickPlay(p.seat, list(p.cards)) for p in clone.trick.plays])
    child.trick.running_points = clone.trick.running_points
    child.trick.incumbent = clone.trick.incumbent
    child.history = list(clone.history)
    child.last_trick = clone.last_trick
    child.message = None
    child._trusted_rollout = True
    child._determinized_world = True
    child.play(seat, list(cards))
    return child


# ---------------------------------------------------------- shared evaluator

def shared_evaluator(checkpoint: str | os.PathLike[str], *, threads: int | None = 1,
                     max_batch: int = 4096,
                     encoding: str = "reference") -> CompleteWorldEvaluator:
    """The NumPy evaluator for a package (``.npz``); immutable weights are shared
    per process, per-room accounting is not.  A Torch checkpoint is refused: a
    caller that needs the Torch reference builds :class:`CompleteWorldEvaluator` directly."""
    resolved = Path(checkpoint).resolve()
    if not resolved.is_file():
        raise CWVError(f"checkpoint not found: {resolved}")
    if resolved.suffix.lower() != ".npz":
        raise CWVError(f"shared_evaluator serves NumPy packages (.npz) only, not {resolved.name}")
    from .cwv_numpy_evaluator import NumpyCompleteWorldEvaluator
    return NumpyCompleteWorldEvaluator(resolved, threads=threads,
                                       max_batch=int(max_batch), encoding=encoding)
