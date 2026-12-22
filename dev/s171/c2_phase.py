"""Score a timing phase with a whole-pair percentile bootstrap."""

from typing import Any, NamedTuple

import numpy as np
from numpy.typing import NDArray

DRAWS = 10_000
SEED = 217

type _Weights = NDArray[np.int64] | NDArray[np.float32]


class PooledP99:
    """Index timing blocks once for repeated weighted linear-percentile queries."""

    def __init__(self, blocks: list[list[float]]) -> None:
        values = np.concatenate(blocks)
        if not np.isfinite(values).all() or np.any(values < 0):
            raise ValueError("invalid timing duration")
        order = values.argsort()
        labels = np.repeat(np.arange(len(blocks)), list(map(len, blocks)))[order]
        self.values = values[order]
        # Cumulative block counts let all draws search the same sorted values without expanding repeated blocks.
        self.cumulative = np.cumsum(labels[:, None] == np.arange(len(blocks)), axis=0, dtype=np.int32)

    def _select(self, weights: _Weights, rank: NDArray[np.float64]) -> NDArray[np.float64]:
        low = np.zeros(len(weights), dtype=np.intp)
        high = np.full_like(low, len(self.values) - 1)
        while np.any(low < high):
            mid = (low + high) // 2
            below = np.einsum("ij,ij->i", self.cumulative[mid], weights) <= rank
            low = np.where(below, mid + 1, low)
            high = np.where(below, high, mid)
        return self.values[low]

    def __call__(self, weights: _Weights) -> NDArray[np.float64]:
        ranks = (weights @ self.cumulative[-1] - 1) * 0.99
        lower = self._select(weights, np.floor(ranks))
        upper = self._select(weights, np.ceil(ranks))
        fraction = ranks % 1
        width = upper - lower
        return np.where(fraction < 0.5, lower + width * fraction, upper - width * (1 - fraction))


def pooled_p99(blocks: list[list[float]], weights: _Weights) -> NDArray[np.float64]:
    """Find the linear p99 of each weighted concatenation of timing blocks."""
    return PooledP99(blocks)(weights)


def pair_multiplicities(count: int) -> NDArray[np.int64]:
    """Give each draw a count for every pair, shared by its two arms."""
    return np.random.default_rng(SEED).multinomial(count, [1 / count] * count, DRAWS)


def tolerance(baseline: float | NDArray[np.float64]) -> np.float64 | NDArray[np.float64]:
    return np.maximum(1.10 * baseline, baseline + 0.005)


def verdict(candidate: float, limit: float, lower_excess: float) -> str:
    if candidate <= limit:
        return "PASS"
    return "FAIL" if lower_excess > 0 else "INCONCLUSIVE"


class _Arm(NamedTuple):
    p99: float
    p99_draws: NDArray[np.float64]
    means: NDArray[np.float64]


def _arm(blocks: list[list[float]], weights: NDArray[np.int64]) -> _Arm:
    tails = pooled_p99(blocks, weights)
    means = (weights @ [np.sum(block) for block in blocks]) / (weights @ list(map(len, blocks)))
    return _Arm(float(tails[0]), tails[1:], means)


def _mean_ratio(baseline: NDArray[np.float64], candidate: NDArray[np.float64]) -> tuple[float | None, list[float] | None]:
    observed = float(candidate[0] / baseline[0]) if baseline[0] > 0 else None
    if np.any(baseline[1:] == 0):
        return observed, None
    interval = np.percentile(candidate[1:] / baseline[1:], [2.5, 97.5], method="linear").tolist()
    return observed, interval


def phase(pairs: list[tuple[list[float], list[float]]]) -> dict[str, Any]:
    """Compute the observed gate and paired uncertainty for ordered (baseline, candidate) blocks."""
    if not pairs or any(not baseline or not candidate for baseline, candidate in pairs):
        raise ValueError("expected nonempty timing blocks in every pair")
    count = len(pairs)
    weights = np.vstack([np.ones(count, dtype=np.int64), pair_multiplicities(count)])
    baseline = _arm([b for b, _ in pairs], weights)
    candidate = _arm([c for _, c in pairs], weights)
    limit = float(tolerance(baseline.p99))
    excess = candidate.p99_draws - tolerance(baseline.p99_draws)
    lower = float(np.percentile(excess, 5, method="linear"))
    ratio, interval = _mean_ratio(baseline.means, candidate.means)
    return {
        "verdict": verdict(candidate.p99, limit, lower),
        "baseline_p99_s": baseline.p99,
        "candidate_p99_s": candidate.p99,
        "limit_s": limit,
        "lower_excess_s": lower,
        "mean_ratio": ratio,
        "mean_ratio_interval": interval,
    }
