"""Public play can force a banker’s declared cards into the hidden burial."""
import random

from shengji.engine.game import Game
from shengji.ladder import view as ladder_view
from shengji.ladder.view import seat_view, view_to_round
from tests.test_ladder_view import StubTable, _rebuilds_fit


def test_trump_void_places_the_declared_pair_in_the_hidden_burial(monkeypatch):
    table = StubTable(Game(rng=random.Random(197)))
    rnd = table.game.start_round()
    while rnd.phase == "deal":
        rnd.deal_next()
    rnd.declare(0, ["S2", "S2"])
    rnd.finalize_declare()
    rnd.bury(0, ["S5", "S2", "SA", "C2", "S2", "S10", "S4", "S3"])
    for card in ["D5", "DA", "D4", "D3", "S6", "S3", "S4", "H3"]:
        assert rnd.turn is not None
        rnd.play(rnd.turn, [card])
    assert rnd.turn == 1
    view = seat_view(table, rnd.turn)
    assert view["round"]["buried"] is None
    # A heart on a trump lead leaves no choice for either declared copy.
    monkeypatch.setattr(ladder_view, "MAX_DRAWS", 1)
    for seed in range(8):
        world = view_to_round(view, random.Random(seed))
        assert world.buried.count("S2") == 2
        _rebuilds_fit(rnd, view, world)
