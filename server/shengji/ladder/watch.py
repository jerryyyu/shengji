"""Rebuild one finished ladder round for the room replay player.

A game still being played shows the rounds already recorded and no more.
Each round is a new deal from a seed of its own (``table.round_seed``), so a
finished one says nothing of the cards in play."""
from __future__ import annotations

import random
from dataclasses import asdict
from typing import Any

from ..engine.game import A_INDEX, Game
from ..engine.legal import IllegalPlay
from ..engine.round import Round, actual_play_after
from .store import ActionRow, GameRow, LadderStore, RoundRow
from .table import HOUSE_FALLBACK, TableConfig, round_seed
from .view import DEAL_CARDS


# the games whose finished rounds anyone may watch
WATCHED = ("finished", "active")


class InvalidReplay(ValueError):
    """The current engine cannot reproduce the recorded result."""


def game_before(row: GameRow, rounds: list[RoundRow], number: int) -> Game:
    """The match as round ``number`` begins: its levels and banker, taken from
    the recorded rounds without replaying their hands."""
    config = TableConfig.from_json(row.config)
    game = Game(random.Random(round_seed(row.seed_secret, row.id, number)),
                start_level=config.start_level, games_to_win=config.games_to_win)
    for prior in rounds[:number - 1]:
        _advance(game, prior)
    game.round_no = number - 1
    return game


def _advance(game: Game, prior: RoundRow) -> None:
    team = prior.winner_team
    defended = team == prior.banker % 2
    game.banker = (prior.banker + (2 if defended else 1)) % 4
    if defended and game.level_idx[team] == A_INDEX:
        game.games_won[team] += 1
        game.level_idx = [game.start_idx, game.start_idx]
    else:
        game.level_idx[team] = min(A_INDEX, game.level_idx[team] + prior.level_change)


def round_listing(row: GameRow, rounds: list[RoundRow]) -> dict[str, Any]:
    """The rounds with their trump ranks, and the level each team is on after
    them, in a single pass with the replay's level rules. The round that wins
    the match leaves the levels it was played at; a game won before that
    returns both teams to the start, as the engine does."""
    game = game_before(row, [], 1)
    result: list[dict[str, int | str]] = []
    levels = game.levels
    for r in rounds:
        result.append({"round": r.round_no, "winner_team": r.winner_team, "level_change": r.level_change,
                       "trump": r.trump, "trump_rank": game.levels[r.banker % 2], "banker": r.banker})
        played = game.levels
        _advance(game, r)
        won = game.games_to_win is not None and max(game.games_won) >= game.games_to_win
        levels = played if won else game.levels
    return {"rounds": result, "levels": list(levels)}


def _apply(rnd: Round, action: ActionRow, events: list[dict[str, Any]]) -> None:
    seat, cards = action.seat, list(action.cards)
    if action.kind in ("pass", HOUSE_FALLBACK):
        return
    if action.kind == "declare":
        rnd.declare(seat, cards)
    elif action.kind == "bury":
        if rnd.phase != "declare":
            raise InvalidReplay
        rnd.finalize_declare()
        events.append({"e": "trump", "suit": rnd.trump_suit or "NT", "rank": rnd.trump_rank,
                       "banker": rnd.banker, "declared": rnd.declaration is not None})
        rnd.bury(seat, cards)
    elif action.kind == "play":
        before = rnd.last_trick
        rnd.play(seat, cards)
        played = actual_play_after(rnd, seat, before)
        if sorted(played) != sorted(action.played or cards):
            raise InvalidReplay
        events.append({"e": "play", "seat": seat, "cards": played})
        trick = rnd.last_trick
        if trick is not None and trick is not before:
            events.append({"e": "trick", "winner": trick.winner, "points": trick.points,
                           "plays": [{"seat": p.seat, "cards": p.cards} for p in trick.plays]})
        return
    else:
        raise InvalidReplay
    events.append({"e": action.kind, "seat": seat, "cards": cards})


def watch_round(store: LadderStore, game_id: str, number: int) -> dict[str, Any] | None:
    """A finished round of a game, whichever engine it was played on: it is
    shown only if playing its log again gives the recorded result."""
    row = store.game(game_id)
    if row is None or row.status not in WATCHED:
        return None
    rounds = store.rounds(game_id)
    if not 1 <= number <= len(rounds) or any(r.round_no != i for i, r in enumerate(rounds, 1)):
        return None
    names = [bot.name if (bot := store.bot(b)) else b for b in row.seats]
    return replay_round(row, rounds, store.actions(game_id, round_no=number), number=number, names=names)


def replay_round(row: GameRow, rounds: list[RoundRow], actions: list[ActionRow], *,
                 number: int, names: list[str]) -> dict[str, Any] | None:
    """Replay a finished round from the same log slice for Watch and private review."""
    game_id = row.id
    game = game_before(row, rounds, number)
    rnd = game.start_round()
    events: list[dict[str, Any]] = [
        {"e": "round_start", "deck": rnd.deck, "banker": rnd.banker, "trump_rank": rnd.trump_rank,
         "levels": list(game.levels),
         "players": [{"seat": i, "name": name, "is_bot": True} for i, name in enumerate(names)]}]
    # The replay shows declarations in order after the deal. The log has
    # no per-card timestamps, and every declaration remains in hand.
    for _ in range(DEAL_CARDS):
        rnd.deal_next()
    try:
        for action in actions:
            _apply(rnd, action, events)
        if rnd.phase != "round_end" or rnd.banker is None:
            raise InvalidReplay
    except (IllegalPlay, InvalidReplay):
        return None
    result = game.finish_round()
    reconstructed = RoundRow(game_id, number, rnd.banker, rnd.first_round and rnd.declaration is not None,
                             rnd.trump_suit or "NT", result.attacker_points, result.kitty_points,
                             result.winner_team, result.level_change)
    last = number == len(rounds)
    unfinished = (row.result or {}).get("winner_team") is None      # a forfeit ended it between rounds
    if reconstructed != rounds[number - 1] or result.game_over != (last and not unfinished):
        return None
    end = asdict(result)
    end["kitty"] = end.pop("kitty_cards")
    events.append({"e": "round_end", **end})
    return {"table": game_id, "watcher": "", "mode": "ranked", "live_round": None, "code": None,
            "rerun": True, "waiting": False, "finished": True, "last": last and row.status == "finished",
            "round": number, "seat": rnd.banker, "players": names, "events": events}
