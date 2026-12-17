"""Ladder actions (``shengji.ladder.actions``): the schema a submitted action
must meet, the legal block, and the deterministic autoplay the table makes
for a seat that does not answer."""
from __future__ import annotations

import copy
import random

import pytest

from shengji.engine.cards import points
from shengji.engine.game import Game
from shengji.harvest.legal import enumerate_legal, is_legal
from shengji.ladder.actions import LEGAL_CAP, Action, BadAction, autoplay, decode, legal_block


@pytest.mark.parametrize(("raw", "want"), [
    ({"type": "pass"}, Action("pass")),
    ({"type": "declare", "cards": ["H4"]}, Action("declare", ("H4",))),
    ({"type": "declare", "cards": ["BJ", "BJ"]}, Action("declare", ("BJ", "BJ"))),
    ({"type": "bury", "cards": ["S2", "S3", "S4", "S5", "S6", "S7", "S8", "S9"]},
     Action("bury", ("S2", "S3", "S4", "S5", "S6", "S7", "S8", "S9"))),
    ({"type": "play", "cards": ["SA", "SA"]}, Action("play", ("SA", "SA"))),
])
def test_a_well_formed_action_decodes(raw, want):
    assert decode(raw) == want


@pytest.mark.parametrize("raw", [
    None, [], "pass", {}, {"type": "fold"}, {"type": "PLAY", "cards": ["SA"]},
    {"type": "pass", "cards": []}, {"type": "play"}, {"type": "play", "cards": []},
    {"type": "play", "cards": "SA"}, {"type": "play", "cards": ["S1"]},
    {"type": "play", "cards": ["sa"]}, {"type": "play", "cards": [7]},
    {"type": "play", "cards": ["SA", "SA", "SA"]}, {"type": "play", "cards": ["S2"] * 40},
    {"type": "play", "cards": ["SA"], "rev": 3},
    {"type": "bury", "cards": ["S2"] * 2}, {"type": "declare", "cards": ["H4", "H4", "H4"]},
])
def test_a_malformed_action_is_refused_before_the_engine(raw):
    with pytest.raises(BadAction):
        decode(raw)


def _round_at(seed: int, phase: str):
    game = Game(rng=random.Random(seed), start_level="5", games_to_win=None)
    rnd = game.start_round()
    while rnd.phase == "deal":
        rnd.deal_next()
    rnd.finalize_declare()
    if phase == "bury":
        return rnd
    rnd.bury(rnd.banker, list(autoplay(rnd, rnd.banker, "bury").cards))
    rng = random.Random(seed)
    for _ in range(rng.randrange(0, 60)):
        seat = rnd.turn
        rnd.play(seat, rng.choice(enumerate_legal(rnd, seat).actions))
    return rnd


def test_autoplay_passes_a_declaration():
    game = Game(rng=random.Random(1))
    rnd = game.start_round()
    assert autoplay(rnd, 0, "declare") == Action("pass")


def test_autoplay_buries_the_lowest_non_point_cards_first():
    for seed in range(40):
        rnd = _round_at(seed, "bury")
        banker = rnd.banker
        action = autoplay(rnd, banker, "bury")
        assert action == autoplay(copy.deepcopy(rnd), banker, "bury")
        assert len(action.cards) == 8
        kept = list(rnd.hands[banker])
        for c in action.cards:
            kept.remove(c)
        o = rnd.ordering
        if any(points(c) for c in action.cards):
            assert all(points(c) for c in kept)
        plain = [c for c in action.cards if not points(c)]
        rest = [c for c in kept if not points(c)]
        if plain and rest:
            top = max((o.is_trump(c), o.level(c)) for c in plain)
            assert all((o.is_trump(c), o.level(c)) >= top for c in rest)
        rnd.bury(banker, list(action.cards))


def test_autoplay_plays_a_legal_lowest_set():
    for seed in range(60):
        rnd = _round_at(seed, "play")
        if rnd.phase != "play":
            continue
        seat = rnd.turn
        action = autoplay(rnd, seat, "play")
        assert action == autoplay(copy.deepcopy(rnd), seat, "play")
        assert is_legal(rnd, seat, list(action.cards))
        listed = enumerate_legal(rnd, seat, cap=LEGAL_CAP).actions
        assert len(action.cards) == min(len(a) for a in listed)
        if not rnd.trick.plays:
            assert len(action.cards) == 1
        rnd.play(seat, list(action.cards))


def test_the_legal_block_lists_legal_actions_and_the_exact_count():
    for seed in range(30):
        rnd = _round_at(seed, "play")
        if rnd.phase != "play":
            continue
        seat = rnd.turn
        block = legal_block(rnd, seat)
        assert set(block) == {"kind", "actions", "count", "complete"}
        assert block["kind"] == ("follow" if rnd.trick.plays else "lead")
        assert 0 < len(block["actions"]) <= LEGAL_CAP
        assert block["complete"] == (block["count"] == len(block["actions"]))
        assert all(is_legal(rnd, seat, a) for a in block["actions"][:20])
