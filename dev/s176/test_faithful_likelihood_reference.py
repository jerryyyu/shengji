import numpy as np
import pytest

from dev.s176.faithful_likelihood_reference import faithful_selected_law
from shengji.ai.belief_numpy import _native_plain_draw
from shengji.train.belief_seq import N_CARDS, sample_worlds_faithful


PROBABILITIES = np.array([[0.75, 0.25, 0.0, 0.0], [0.375, 0.625, 0.0, 0.0]])
COPIES = np.array([1, 1])
SIZES = np.array([1, 1, 0, 0])
MASK = PROBABILITIES > 0
TRUTH = (1, 0, 0, 0, 0, 1, 0, 0)


def test_selection_changes_true_deal_mass_before_history_normalization():
    inputs = PROBABILITIES, COPIES, MASK, SIZES
    plain, acceptance = faithful_selected_law(*inputs, worlds=1, pool=1, accepts=lambda _: True)
    assert plain[TRUTH] == pytest.approx(0.6875)
    assert acceptance == pytest.approx(1)
    selected, acceptance = faithful_selected_law(*inputs, worlds=1, pool=2, accepts=lambda _: True)
    assert selected[TRUTH] == pytest.approx(1 - 0.3125**2)
    assert acceptance == pytest.approx(1)

    conditioned, acceptance = faithful_selected_law(
        *inputs, worlds=1, pool=2, accepts=lambda counts: tuple(counts.flat) == TRUTH,
    )
    assert conditioned == {TRUTH: 1.0}
    assert acceptance == pytest.approx(1 - 0.3125**2)


def test_exact_shared_order_batch_matches_served_faithful_draw():
    args = PROBABILITIES, COPIES, MASK, SIZES
    selected, _ = faithful_selected_law(*args, worlds=2, pool=2, accepts=lambda _: True)
    # Two slots share one order within a raw batch. With no B among the four
    # slots, both kept slots are A. With any B, greedy matching keeps one of
    # each unless all four are B.
    aa = ((0.75**2 + 0.625**2) / 2) ** 2
    bb = ((0.25**2 + 0.375**2) / 2) ** 2
    assert selected[TRUTH] == pytest.approx(0.5 * (1 + aa - bb))
    size_pad = N_CARDS - len(COPIES)
    served_args = (np.pad(PROBABILITIES, ((0, size_pad), (0, 0))),
                   np.pad(COPIES, (0, size_pad)),
                   np.pad(MASK, ((0, size_pad), (0, 0))), SIZES)
    rng = np.random.default_rng(6203)
    observed = sum(
        int(sample_worlds_faithful(*served_args, 2, rng, pool=2, draw=_native_plain_draw)[:, 0, 0].sum())
        for _ in range(1000)
    ) / 2000
    assert observed == pytest.approx(selected[TRUTH], abs=0.035)


def test_reference_refuses_unbounded_or_zero_history_support():
    args = PROBABILITIES, COPIES, MASK, SIZES
    with pytest.raises(ValueError, match="pool state limit"):
        faithful_selected_law(*args, worlds=1, pool=2, accepts=lambda _: True, pool_state_limit=3)
    with pytest.raises(ValueError, match="no selected slot"):
        faithful_selected_law(*args, worlds=1, pool=2, accepts=lambda _: False)
