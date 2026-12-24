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
