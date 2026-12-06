"""Pure statistical selectors for Adaptive Contender Refinement and Held-Out LCC."""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Sequence

import numpy as np

SCHEMA = "adaptive-refinement-paired-duel-v1"
ARMS = ("contender_w256", "contender_w256_lcc32")


@dataclass(frozen=True)
class AdaptiveRefinementConfig:
    """Configuration for zero-retrain contender refinement and held-out LCC."""

    #: Paired SE trigger: refine when top-2 gap < z_trigger * SE(a, b) (or both zero).
    z_trigger: float = 2.0
    #: Include every admitted action i with gap(a, i) <= contender_z * SE(a, i).
    contender_z: float = 2.5
    #: Maximum admitted actions carried into extra paired world rounds (always >= 2).
    max_contenders: int = 4
    #: Maximum additional W-world paired rounds drawn on unresolved decisions (3 -> 4W = 256).
    extra_rounds: int = 3
    #: Start refinement only while elapsed < start_fraction * serving_budget_seconds.
    start_fraction: float = 0.45
    #: Anytime soft deadline for contender refinement (keeps completed chunks; 0 fallbacks).
    soft_fraction: float = 0.75
    #: Held-out lead confirmation policy rank ceiling (0 disables; 32 matches LCC32).
    lead_confirm_k: int = 0
    #: Base worlds used to screen un-admitted policy leads in [K+1..lead_confirm_k].
    lead_screen_worlds: int = 32
    #: Maximum un-admitted leads promoted from the 32-world screen to held-out confirmation.
    lead_max_challengers: int = 2
    #: Minimum fresh W-world batches used for held-out lead confirmation (2 -> 128 worlds).
    lead_confirm_rounds: int = 2
    #: Paired held-out SE threshold for a challenger to replace the refined base lead.
    lead_confirm_z: float = 1.0
    #: Optional additive margin in expected signed levels for held-out replacement.
    lead_confirm_margin: float = 0.0
    #: Soft deadline fraction for held-out lead confirmation.
    lead_confirm_soft_fraction: float = 0.80
    #: Propagate unexpected refinement errors instead of silently swallowing them.
    fail_closed: bool = True

    def __post_init__(self) -> None:
        if not math.isfinite(self.z_trigger) or self.z_trigger < 0.0:
            raise ValueError("z_trigger must be finite and >= 0")
        if not math.isfinite(self.contender_z) or self.contender_z < self.z_trigger:
            raise ValueError("contender_z must be finite and >= z_trigger")
        if type(self.max_contenders) is not int or self.max_contenders < 2:
            raise ValueError("max_contenders must be an integer >= 2")
        if type(self.extra_rounds) is not int or self.extra_rounds < 0:
            raise ValueError("extra_rounds must be a non-negative integer")
        if not (0.0 < self.start_fraction <= self.soft_fraction <= 1.0):
            raise ValueError("start_fraction and soft_fraction must satisfy 0 < start <= soft <= 1")
        if type(self.lead_confirm_k) is not int or self.lead_confirm_k < 0:
            raise ValueError("lead_confirm_k must be a non-negative integer")
        if type(self.lead_screen_worlds) is not int or self.lead_screen_worlds < 1:
            raise ValueError("lead_screen_worlds must be >= 1")
        if type(self.lead_max_challengers) is not int or self.lead_max_challengers < 1:
            raise ValueError("lead_max_challengers must be >= 1")
        if type(self.lead_confirm_rounds) is not int or self.lead_confirm_rounds < 1:
            raise ValueError("lead_confirm_rounds must be >= 1")
        if not math.isfinite(self.lead_confirm_z) or self.lead_confirm_z < 0.0:
            raise ValueError("lead_confirm_z must be finite and >= 0")
        if not math.isfinite(self.lead_confirm_margin) or self.lead_confirm_margin < 0.0:
            raise ValueError("lead_confirm_margin must be finite and >= 0")
        if not (0.0 < self.lead_confirm_soft_fraction <= 1.0):
            raise ValueError("lead_confirm_soft_fraction must satisfy 0 < soft <= 1")
        if self.lead_confirm_k > 0 and self.start_fraction > self.lead_confirm_soft_fraction:
            raise ValueError("lead_confirm_soft_fraction must satisfy start_fraction <= soft <= 1")


def arm_config(arm: str) -> AdaptiveRefinementConfig:
    if arm == "contender_w256":
        return AdaptiveRefinementConfig(lead_confirm_k=0, fail_closed=True)
    if arm == "contender_w256_lcc32":
        return AdaptiveRefinementConfig(lead_confirm_k=32, fail_closed=True)
    raise ValueError(f"unknown arm: {arm!r}")


def validate_tape_identity(row, arm: str, seed: int, seed0: int, policy: dict) -> None:
    """Verify top-level schema, arm, seed, and release manifest identity of a duel row."""
    arm_config(arm)
    if (
        not isinstance(row, dict)
        or row.get("schema") != SCHEMA
        or row.get("arm") != arm
        or type(row.get("seed")) is not int
        or row["seed"] != seed
        or type(row.get("seed0")) is not int
        or row["seed0"] != seed0
        or row.get("release_sha256") != policy["manifest_sha256"]
    ):
        raise ValueError(f"seed {seed}: wrong adaptive-refinement tape identity")


@dataclass(frozen=True)
class ContenderSelection:
    """Outcome of the paired base-pass uncertainty check."""

    triggered: bool
    leader: int
    runner_up: int
    margin: float
    se: float
    contenders: tuple[int, ...]
    gaps: tuple[float, ...]
    ses: tuple[float, ...]


@dataclass(frozen=True)
class HeldOutChallengeResult:
    """Outcome of paired held-out confirmation on fresh worlds."""

    winner_pos: int | None
    deltas: tuple[float, ...]
    ses: tuple[float, ...]
    fresh_worlds: int


def _paired_se(diff: np.ndarray) -> float:
    n = len(diff)
    if n < 2:
        return math.inf
    return float(np.std(diff, ddof=1) / math.sqrt(n))


def select_contenders(
    base_matrix: np.ndarray,
    *,
    z_trigger: float = 2.0,
    contender_z: float = 2.5,
    max_contenders: int = 4,
) -> ContenderSelection:
    """Identify whether a W x K paired score matrix is unresolved and which arms contend.

    Tie-breaking follows ``np.argmax`` (lowest admitted index wins on exact mean ties).
    """
    mat = np.asarray(base_matrix, dtype=np.float64)
    if mat.ndim != 2 or mat.shape[0] < 1 or mat.shape[1] < 2 or not np.isfinite(mat).all():
        raise ValueError("base_matrix must be a finite 2D array with W >= 1 and K >= 2")
    n_worlds, n_arms = mat.shape
    means = mat.mean(axis=0)
    order = sorted(range(n_arms), key=lambda i: (-float(means[i]), i))
    leader = order[0]
    runner_up = order[1]
    margin = float(means[leader] - means[runner_up])
    se_ab = _paired_se(mat[:, leader] - mat[:, runner_up])

    if n_worlds < 2:
        triggered = False
    else:
        triggered = (margin < z_trigger * se_ab) or (margin == 0.0 and se_ab == 0.0)

    if not triggered:
        return ContenderSelection(
            triggered=False,
            leader=leader,
            runner_up=runner_up,
            margin=margin,
            se=se_ab,
            contenders=(leader,),
            gaps=(0.0,),
            ses=(0.0,),
        )

    contenders = [leader, runner_up]
    gaps = [0.0, margin]
    ses = [0.0, se_ab]
    cap = min(int(max_contenders), n_arms)
    for idx in order[2:]:
        if len(contenders) >= cap:
            break
        gap = float(means[leader] - means[idx])
        se_i = _paired_se(mat[:, leader] - mat[:, idx])
        if gap <= contender_z * se_i or (gap == 0.0 and se_i == 0.0):
            contenders.append(idx)
            gaps.append(gap)
            ses.append(se_i)

    return ContenderSelection(
        triggered=True,
        leader=leader,
        runner_up=runner_up,
        margin=margin,
        se=se_ab,
        contenders=tuple(contenders),
        gaps=tuple(gaps),
        ses=tuple(ses),
    )


def combine_contender_means(
    base_matrix: np.ndarray,
    extra_matrix: np.ndarray,
    contenders: Sequence[int],
) -> np.ndarray:
    """Combine base (W_base x K) and extra (W_extra x |C|) paired scores into K means.

    Contenders receive exact paired averages across all ``W_base + W_extra`` worlds.
    Non-contenders retain their base means unless one would exceed the refined
    contender winner, in which case it is clamped just below ``winner_mean`` so
    downstream tie-breakers never promote an unrefined eliminated arm.
    """
    base = np.asarray(base_matrix, dtype=np.float64)
    extra = np.asarray(extra_matrix, dtype=np.float64)
    c_list = list(contenders)
    if base.ndim != 2 or not np.isfinite(base).all():
        raise ValueError("base_matrix must be finite 2D")
    if extra.ndim != 2 or extra.shape[1] != len(c_list) or not np.isfinite(extra).all():
        raise ValueError("extra_matrix must be finite 2D matching len(contenders)")
    if len(set(c_list)) != len(c_list) or any(not 0 <= i < base.shape[1] for i in c_list):
        raise ValueError("contenders must be distinct valid arm indices")

    means = base.mean(axis=0).copy()
    w_extra = extra.shape[0]
    if w_extra == 0 or not c_list:
        return means

    w_base = base.shape[0]
    w_total = w_base + w_extra
    for pos, arm in enumerate(c_list):
        means[arm] = float((base[:, arm].sum() + extra[:, pos].sum()) / w_total)

    winner_mean = max(float(means[arm]) for arm in c_list)
    c_set = set(c_list)
    for arm in range(base.shape[1]):
        if arm not in c_set and means[arm] >= winner_mean:
            means[arm] = float(np.nextafter(winner_mean, -np.inf))
    return means


def evaluate_heldout_challengers(
    served_fresh: np.ndarray,
    challenger_fresh: np.ndarray,
    *,
    z_threshold: float = 1.0,
    margin: float = 0.0,
) -> HeldOutChallengeResult:
    """Evaluate challengers against the served lead on disjoint fresh paired worlds."""
    served = np.asarray(served_fresh, dtype=np.float64)
    chall = np.asarray(challenger_fresh, dtype=np.float64)
    if served.ndim != 1 or not np.isfinite(served).all():
        raise ValueError("served_fresh must be a finite 1D array")
    if chall.ndim != 2 or chall.shape[0] != len(served) or not np.isfinite(chall).all():
        raise ValueError("challenger_fresh must be finite 2D matching served_fresh length")
    n_worlds, n_chall = chall.shape
    if n_chall == 0:
        return HeldOutChallengeResult(winner_pos=None, deltas=(), ses=(), fresh_worlds=n_worlds)

    paired = chall - served[:, None]
    deltas = paired.mean(axis=0)
    if n_worlds >= 2:
        ses = paired.std(axis=0, ddof=1) / math.sqrt(n_worlds)
    else:
        ses = np.full(n_chall, np.inf, dtype=np.float64)

    passed = [
        idx for idx in range(n_chall)
        if float(deltas[idx]) > z_threshold * float(ses[idx]) + margin
    ]
    winner = min(passed, key=lambda idx: (-float(deltas[idx]), idx)) if passed else None
    return HeldOutChallengeResult(
        winner_pos=winner,
        deltas=tuple(float(v) for v in deltas),
        ses=tuple(float(v) for v in ses),
        fresh_worlds=n_worlds,
    )
