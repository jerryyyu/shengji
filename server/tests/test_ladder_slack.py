"""Check the ladder draw's capacity accounting for every possible placement."""
from shengji.ladder.view import REST, _CONSUMED, _SUPERSETS, _mask


def test_capacity_tables_match_the_full_slack_change():
    places = range(REST + 1)
    for mask in range(1, 1 << len(places)):
        spots = [p for p in places if mask & (1 << p)]
        assert _mask(spots) == mask
        for spot in spots:
            for subset in range(1 << len(places)):
                members = {p for p in places if subset & (1 << p)}
                # The card stops needing room in sets that contained all its
                # options. The chosen place loses a slot in sets containing it.
                released = members.issuperset(spots)
                assert (subset in _SUPERSETS[mask]) == released
                delta = int(released) - int(spot in members)
                assert -_CONSUMED[mask][spot].count(subset) == delta


def test_rejected_deal_reuses_capacity_but_starts_with_fresh_slots() -> None:
    import random
    from unittest.mock import patch

    from shengji.ladder import view
    from tests.test_ladder_view import _shown_pair_buried

    seat = view.seat_view(_shown_pair_buried(0), 2)
    reference = random.Random(4)
    second = view.view_to_round(seat, reference)
    # A retry deals again inside the same round, without another deck shuffle.
    view._deal_hidden(second, seat, reference)

    rng = random.Random(4)
    with (patch.object(view, "_history_fits", side_effect=[False, True]),
          patch.object(view, "_slack", wraps=view._slack) as setup):
        retried = view.view_to_round(seat, rng)
    setup.assert_called_once()
    assert retried.deck == second.deck and retried.buried == second.buried
    assert rng.getstate() == reference.getstate()


def test_impossible_capacity_fails_before_any_shuffle_of_the_pool() -> None:
    import random
    from unittest.mock import patch

    import pytest

    from shengji.ladder import view
    from tests.test_ladder_view import _shown_pair_buried

    seat = view.seat_view(_shown_pair_buried(0), 2)
    with (patch.object(view, "_slack", return_value=None) as setup,
          patch.object(view, "_draw_once") as draw,
          pytest.raises(view.Unreconstructable)):
        view.view_to_round(seat, random.Random(4))
    setup.assert_called_once()
    draw.assert_not_called()
