"""The rank-mixed round a duel deals: a first round, or a later round with a fixed banker.

Duels, censuses and seed clearances in `dev/` build the same round for a deal seed through
`game_factory_for`, so their deal keys agree.
"""
import random
from collections.abc import Callable

from shengji.engine.cards import RANKS
from shengji.engine.game import Game
from shengji.engine.round import Round


def game_factory_for(rank: str, banker: int | None = None) -> Callable[[random.Random], Game]:
    """``banker=None``: a first round, whose first declarer becomes banker.  ``banker`` a seat: a
    later round of a game in progress, as ``Game.start_round`` builds it -- the banker is fixed,
    ``rank`` is the banker team's level, and declaring only names the trump suit."""
    if banker is not None and (type(banker) is not int or not 0 <= banker < 4):
        msg = f"fixed banker must be a seat 0..3, got {banker!r}"
        raise ValueError(msg)

    def game_factory(rng: random.Random) -> Game:
        game = Game(rng)
        game.level_idx = [RANKS.index(rank), RANKS.index(rank)]

        # Game.start_round uses rank 2 while the banker is unknown; the first-round declaration rule
        # stays and the trump rank cycles by deal.  With a fixed banker this is exactly
        # Game.start_round: Round(level of the banker's team, banker, rng).
        def start() -> Round:
            game.round = Round(rank, banker, game.rng)
            game.round_no += 1
            return game.round

        game.start_round = start
        return game

    return game_factory
