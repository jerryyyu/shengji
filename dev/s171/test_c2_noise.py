import c2_noise
import numpy as np


def test_weighted_p99_matches_expanded_unequal_rooms():
    rooms = [[0.2, 0.1], [0.5, 0.3, 0.5], [0.7], [1.1, 0.1, 0.4, 0.3]]
    weights = np.array([[1, 0, 1, 160], [0, 162, 0, 0], [22, 59, 50, 31], [0, 0, 0, 1]])
    expected = [
        np.percentile([x for room, n in zip(rooms, row, strict=True) for x in room * int(n)], 99, method="linear")
        for row in weights
    ]
    np.testing.assert_allclose(c2_noise.pooled_p99(rooms, weights), expected)


def test_aa_outcomes_keep_arm_weights_paired():
    indexes = {
        "play": c2_noise.PooledP99([[0.1], [0.1]]),
        "bury": c2_noise.PooledP99([[0.2], [0.4]]),
    }
    draws = np.array([[2, 0], [1, 1], [0, 2]])
    trial = np.array([[[3, 0], [0, 3]], [[3, 0], [3, 0]]])
    assert c2_noise._outcomes(indexes, trial, draws) == {
        "play": "PASS",
        "bury": "INCONCLUSIVE",
        "either": "INCONCLUSIVE",
    }
    trial[1, 1] = [0, 3]
    assert c2_noise._outcomes(indexes, trial, draws) == {"play": "PASS", "bury": "FAIL", "either": "FAIL"}
    trial[:, 1] = trial[:, 0]
    assert c2_noise._outcomes(indexes, trial, draws) == {"play": "PASS", "bury": "PASS", "either": "PASS"}
