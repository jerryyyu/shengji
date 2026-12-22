import c2_phase
import numpy as np
import pytest


def test_whole_pair_draws_match_expanded_percentiles_and_means():
    pairs = [
        ([0.1, 0.2] * 61, [0.2, 0.23]),
        ([0.41], [0.39, 0.42] * 37),
        ([0.02, 0.04, 0.36], [0.03, 0.33, 0.12]),
        ([0.08, 0.11, 0.13], [0.08, 0.09, 0.14, 0.17]),
    ]
    result = c2_phase.phase(pairs)
    weights = np.random.default_rng(c2_phase.SEED).multinomial(len(pairs), [0.25] * 4, c2_phase.DRAWS)
    rows, frequency = np.unique(weights, axis=0, return_counts=True)

    def expanded(weight, arm):
        return [sample for pair, n in zip(pairs, weight, strict=True) for sample in pair[arm] * int(n)]

    def statistics(weight):
        base, candidate = [expanded(weight, arm) for arm in (0, 1)]
        base_p99, candidate_p99 = [np.percentile(arm, 99, method="linear") for arm in (base, candidate)]
        limit = max(1.10 * base_p99, base_p99 + 0.005)
        return base_p99, candidate_p99, limit, candidate_p99 - limit, np.mean(candidate) / np.mean(base)

    base_p99, candidate_p99, limit, _, ratio = statistics([1] * len(pairs))
    np.testing.assert_allclose(
        [result[key] for key in ("baseline_p99_s", "candidate_p99_s", "limit_s", "mean_ratio")],
        [base_p99, candidate_p99, limit, ratio],
    )
    draws = np.repeat([statistics(row) for row in rows], frequency, axis=0)
    assert result["lower_excess_s"] == pytest.approx(np.percentile(draws[:, 3], 5))
    assert result["mean_ratio_interval"] == pytest.approx(np.percentile(draws[:, 4], [2.5, 97.5]))


@pytest.mark.parametrize(
    "baseline,candidates,expected",
    [
        (0.01, [0.01 + 0.005], "PASS"),
        (0.1, [1.1 * 0.1], "PASS"),
        (0.1, [0.2, 0.2], "FAIL"),
        (0.1, [0.05, 0.2], "INCONCLUSIVE"),
        (0.1, [1.1 * 0.1, 0.2], "INCONCLUSIVE"),
    ],
)
def test_verdict_boundaries(baseline, candidates, expected):
    result = c2_phase.phase([([baseline], [candidate]) for candidate in candidates])
    assert result["verdict"] == expected
    if expected == "INCONCLUSIVE":
        assert result["candidate_p99_s"] > result["limit_s"]
        assert result["lower_excess_s"] <= 0


def test_undefined_mean_ratio_does_not_change_timing_verdict():
    zero = c2_phase.phase([([0.0], [0.01])])
    assert zero["verdict"] == "FAIL"
    assert zero["mean_ratio"] is None
    assert zero["mean_ratio_interval"] is None
    some_zero = c2_phase.phase([([0.0], [0.01]), ([0.02], [0.02])])
    assert some_zero["mean_ratio"] == pytest.approx(1.5)
    assert some_zero["mean_ratio_interval"] is None


@pytest.mark.parametrize("pairs", [[], [([], [0.1])], [([-0.1], [0.1])], [([0.1], [float("nan")])]])
def test_refuses_invalid_blocks(pairs):
    with pytest.raises(ValueError, match=r"timing (blocks|duration)"):
        c2_phase.phase(pairs)
