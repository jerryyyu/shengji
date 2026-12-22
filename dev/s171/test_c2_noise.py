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
