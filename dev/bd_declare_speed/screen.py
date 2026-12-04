"""Pure statistical screening and approximate mid-deal event-gating logic for fast BD declarations."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import blake2b, sha256
import json
import math
from typing import Sequence

import numpy as np

from shengji import releases
from shengji.engine.cards import card_rank, card_suit, is_joker

SCHEMA = "bd-declare-speed-paired-duel-v2"
ARMS = ("early_stop_w16", "early_stop_w16_gated")


@dataclass(frozen=True)
class FastDeclareConfig:
    """Configuration for two-stage W=16->W=64 declare screening and approximate event gating."""

    #: Number of paired worlds scored in Stage 1 before checking early-stop/pruning.
    screen_worlds: int = 16
    #: Stop after Stage 1 when top outcome beats runner-up by >= early_stop_z * SE.
    early_stop_z: float = 1.5
    #: Drop dominated non-heuristic outcomes with gap > prune_z * SE before Stage 2.
    prune_z: float = 2.0
    #: When True, enable an approximate mid-deal gate that caches PASS decisions across
    #: dealt cards outside the declarable suits / trump rank / jokers (BD's full-hand RNG
    #: means skipped calls can occasionally differ from BD64; judged via paired duel).
    event_gate: bool = False
    #: Under event_gate, force a fresh mid-deal evaluation after this many new cards to seat.
    refresh_every_cards: int = 4

    def __post_init__(self) -> None:
        if type(self.screen_worlds) is not int or self.screen_worlds < 2:
            raise ValueError("screen_worlds must be an integer >= 2")
        if not math.isfinite(self.early_stop_z) or self.early_stop_z < 0.0:
            raise ValueError("early_stop_z must be finite and >= 0")
        if not math.isfinite(self.prune_z) or self.prune_z < self.early_stop_z:
            raise ValueError("prune_z must be finite and >= early_stop_z")
        if type(self.event_gate) is not bool:
            raise ValueError("event_gate must be a bool")
        if type(self.refresh_every_cards) is not int or self.refresh_every_cards < 1:
            raise ValueError("refresh_every_cards must be an integer >= 1")


def arm_config(arm: str) -> FastDeclareConfig:
    if arm == "early_stop_w16":
        return FastDeclareConfig(event_gate=False)
    if arm == "early_stop_w16_gated":
        return FastDeclareConfig(event_gate=True)
    raise ValueError(f"unknown arm: {arm!r}")


def load_bd64_policy() -> dict:
    """Return pinned R55 + ubv + udv (BD64) policy identity and validation parameters."""
    path = releases.manifest_path(55)
    raw = path.read_bytes()
    manifest = json.loads(raw)
    releases.validate(manifest)
    env = manifest["env"]
    unified_sha8 = env["SHENGJI_PV_UNIFIED_SHA256"][:8]
    return {
        "release": 55,
        "manifest_sha256": sha256(raw).hexdigest(),
        "bot_name": manifest["bot_name"] + "-ubv-udv",
        "play_worlds": int(env["SHENGJI_PV_WORLDS"]),
        "declare_worlds": int(env.get("SHENGJI_PV_VALUE_DECLARE_WORLDS", 64)),
        "unified_model": unified_sha8,
    }


def validate_tape_identity(row, arm: str, seed: int, seed0: int, policy: dict) -> None:
    """Verify top-level schema, arm, seed, and release manifest identity of a duel row."""
    cfg = asdict(arm_config(arm))
    if (
        not isinstance(row, dict)
        or row.get("schema") != SCHEMA
        or row.get("arm") != arm
        or row.get("arm_config") != cfg
        or type(row.get("seed")) is not int
        or row["seed"] != seed
        or type(row.get("seed0")) is not int
        or row["seed0"] != seed0
        or row.get("release_sha256") != policy["manifest_sha256"]
    ):
        raise ValueError(f"seed {seed}: wrong bd-declare-speed tape identity")


def round_cache_key(rnd) -> str:
    """Copy-invariant identity of a round across ``copy.deepcopy(rnd)`` server snapshots."""
    h = blake2b(digest_size=16)
    h.update(str(rnd.trump_rank).encode("ascii"))
    h.update(b"|")
    h.update(str(rnd.banker).encode("ascii"))
    h.update(b"|")
    h.update(b"1" if getattr(rnd, "first_round", False) else b"0")
    h.update(b"|")
    h.update(",".join(rnd.deck).encode("ascii"))
    return h.hexdigest()


@dataclass(frozen=True)
class DeclareScreenResult:
    """Outcome of Stage-1 paired screening across declaration outcomes."""

    early_stopped: bool
    leader: int
    runner_up: int
    margin: float
    se: float
    survivors: tuple[int, ...]


@dataclass(frozen=True)
class MidDealCacheEntry:
    """Snapshot of the last evaluated mid-deal declare call for one (round, seat)."""

    round_key: str
    hand_size: int
    heuristic_key: tuple[str, ...] | None
    options_key: tuple[tuple[str, ...], ...]
    declaration_key: tuple | None
    hand_snapshot: tuple[str, ...]
    played: tuple[str, ...] | None


def _paired_se(diff: np.ndarray) -> float:
    n = len(diff)
    if n < 2:
        return math.inf
    return float(np.std(diff, ddof=1) / math.sqrt(n))


def screen_declare_outcomes(
    screen_matrix: np.ndarray,
    *,
    early_stop_z: float = 1.5,
    prune_z: float = 2.0,
    value_declare_margin: float = 0.0,
) -> DeclareScreenResult:
    """Decide whether Stage-1 paired scores resolve the declaration or prune outcomes.

    Column 0 is always the heuristic baseline outcome (matching
    ``value_declare.candidate_outcomes``) and is ALWAYS retained in ``survivors``
    when Stage 2 runs so the margin test compares slot ``best`` vs slot ``0`` on
    the exact same paired worlds.
    """
    mat = np.asarray(screen_matrix, dtype=np.float64)
    if mat.ndim != 2 or mat.shape[0] < 1 or mat.shape[1] < 1 or not np.isfinite(mat).all():
        raise ValueError("screen_matrix must be a finite 2D array")
    n_worlds, n_outcomes = mat.shape
    if n_outcomes == 1:
        return DeclareScreenResult(True, 0, 0, math.inf, 0.0, (0,))

    means = mat.mean(axis=0)
    # Tie-break matches PVSearchBot._value_declare_decision: lowest index wins ties.
    order = sorted(range(n_outcomes), key=lambda i: (-float(means[i]), i))
    leader = order[0]
    runner_up = order[1]
    margin = float(means[leader] - means[runner_up])
    se_ab = _paired_se(mat[:, leader] - mat[:, runner_up])

    if n_worlds >= 2 and se_ab > 0.0 and margin >= early_stop_z * se_ab:
        margin_clear = True
        if leader != 0 and value_declare_margin > 0.0:
            gap_vs_heur = float(means[leader] - means[0]) - float(value_declare_margin)
            se_h = _paired_se(mat[:, leader] - mat[:, 0])
            margin_clear = gap_vs_heur >= early_stop_z * se_h
        if margin_clear:
            return DeclareScreenResult(True, leader, runner_up, margin, se_ab, (leader,))

    # Stage 2 needed: always keep slot 0 (heuristic), leader, runner_up, and any plausible arm.
    keep = {0, leader, runner_up}
    for idx in order[2:]:
        gap = float(means[leader] - means[idx])
        se_i = _paired_se(mat[:, leader] - mat[:, idx])
        if gap <= prune_z * se_i or (gap == 0.0 and se_i == 0.0):
            keep.add(idx)
    survivors = tuple(sorted(keep))
    return DeclareScreenResult(False, leader, runner_up, margin, se_ab, survivors)


def combine_declare_means(
    screen_matrix: np.ndarray,
    tail_matrix: np.ndarray,
    survivors: Sequence[int],
) -> np.ndarray:
    """Combine Stage-1 ``(W1 x C)`` and Stage-2 ``(W2 x |S|)`` paired scores into C means.

    Pruned outcomes (not in ``survivors``) are clamped strictly below ``min(survivors)``
    so they cannot win argmax; callers should mark their indices as pruned in records.
    """
    s1 = np.asarray(screen_matrix, dtype=np.float64)
    s2 = np.asarray(tail_matrix, dtype=np.float64)
    surv = list(survivors)
    if s1.ndim != 2 or not np.isfinite(s1).all():
        raise ValueError("screen_matrix must be finite 2D")
    if s2.ndim != 2 or s2.shape[1] != len(surv) or not np.isfinite(s2).all():
        raise ValueError("tail_matrix must be finite 2D matching len(survivors)")
    if len(set(surv)) != len(surv) or any(not 0 <= i < s1.shape[1] for i in surv):
        raise ValueError("survivors must be distinct valid outcome indices")

    means = s1.mean(axis=0).copy()
    w2 = s2.shape[0]
    if w2 == 0 or not surv:
        return means

    w_total = s1.shape[0] + w2
    for pos, idx in enumerate(surv):
        means[idx] = float((s1[:, idx].sum() + s2[:, pos].sum()) / w_total)

    floor_val = min(float(means[idx]) for idx in surv)
    surv_set = set(surv)
    for idx in range(s1.shape[1]):
        if idx not in surv_set and means[idx] >= floor_val:
            means[idx] = float(np.nextafter(floor_val, -np.inf))
    return means


def _relevant_suits(options_key: tuple[tuple[str, ...], ...]) -> set[str]:
    suits: set[str] = set()
    for opt in options_key:
        for code in opt:
            if not is_joker(code):
                suits.add(card_suit(code))
    return suits


def should_skip_mid_deal_reeval(
    prev: MidDealCacheEntry | None,
    *,
    round_key: str,
    hand_size: int,
    heuristic_key: tuple[str, ...] | None,
    options_key: tuple[tuple[str, ...], ...],
    declaration_key: tuple | None,
    new_cards: Sequence[str],
    trump_rank: str,
    refresh_every_cards: int,
) -> tuple[bool, str]:
    """Return ``(skip, reason)`` for an approximate non-final mid-deal declare gate.

    Because BD's world sampling depends on the full hand and cards-dealt count,
    skipping on non-relevant cards is an approximation (not an exact equivalence).
    """
    if prev is None or prev.round_key != round_key:
        return False, "first"
    if prev.played is not None:
        return False, "prev-declared"
    if heuristic_key != prev.heuristic_key:
        return False, "heuristic-changed"
    if options_key != prev.options_key:
        return False, "options-changed"
    if declaration_key != prev.declaration_key:
        return False, "declaration-changed"
    cards_delta = hand_size - prev.hand_size
    if cards_delta < 0 or cards_delta >= refresh_every_cards:
        return False, "refresh-interval"
    suits = _relevant_suits(options_key)
    for card in new_cards:
        if is_joker(card) or card_rank(card) == trump_rank or card_suit(card) in suits:
            return False, "relevant-card"
    return True, "cached-pass"
