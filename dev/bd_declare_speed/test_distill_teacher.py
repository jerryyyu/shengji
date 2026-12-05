import copy
import random
from types import SimpleNamespace

import pytest

from dev.bd_declare_speed import distill_teacher as teacher

from dev.bd_declare_speed.distill_teacher import actor_view, teacher_row
from shengji.engine.round import Round


def test_actor_view_cannot_observe_hidden_deck_or_hands():
    rnd = Round("2", None, random.Random(23))
    for _ in range(64):
        rnd.deal_next()
    altered = copy.deepcopy(rnd)
    altered.hands[0], altered.hands[1] = altered.hands[1], altered.hands[0]
    altered.deck.reverse()
    altered.kitty.reverse()
    before = actor_view(rnd, 2, False)
    assert actor_view(altered, 2, False) == before
    assert before["banker"] is None
    assert before["declaration"] is None
    rnd.declare(2, rnd.declare_options(2)[0])
    assert actor_view(rnd, 2, False)["declaration"]["seat"] == 2


def test_teacher_row_requires_complete_ordered_w64_labels():
    sha = "a" * 64
    rnd = Round("2", None, random.Random(0))
    rnd.hands[2] = ["S2"]
    record = dict(evaluated=True, worlds=64, worlds_completed=64, leaf_first_trick_fallbacks=0,
                  outcomes="2:S=S2 | 0:flip=PASS", outcome_means=[0.25, 0.0],
                  played="S2", heuristic="S2", seat=2, final=False, cards_dealt=1,
                  model_ids={"value": sha[:8]}, fallback_reason=None,
                  unified_value=dict(package=sha[:8], rows=128, trunk_forwards=128, error=None))
    bot = SimpleNamespace(declare_gate=lambda *args: (["S2"], True),
                          decide_declare=lambda *args: ["S2"], last_declare_record=record,
                          unified_value_model=SimpleNamespace(package_sha256=sha))
    row = teacher_row(bot, rnd, 2, False, model_sha=sha)
    assert [candidate["cards"] for candidate in row["candidates"]] == ["S2", "PASS"]
    assert row["choice"] == "S2" and row["values"] == [0.25, 0.0]
    for key, value in (("worlds_completed", 63), ("outcomes", "0:flip=PASS | 2:S=S2"),
                       ("outcome_means", [float("nan"), 0.0])):
        bot.last_declare_record = {**record, key: value}
        with pytest.raises(ValueError):
            teacher_row(bot, rnd, 2, False, model_sha=sha)


def test_deal_rows_uses_fixed_incumbent_and_keeps_last_draw_and_grace_distinct(monkeypatch):
    rnd = Round("2", None, random.Random(23))
    seen = []

    def row(bot, snapshot, seat, final, *, model_sha):
        assert bot == seat and model_sha == "pin"
        view = actor_view(snapshot, seat, final)
        seen.append((seat, final, sum(view["hand_sizes"])))
        if seat == 3 and sum(view["hand_sizes"]) == 100:
            return view
        return None

    monkeypatch.setattr(teacher, "teacher_row", row)
    incumbent = SimpleNamespace(decide_declare=lambda *_: None)
    rows = teacher.deal_rows(rnd, [incumbent] * 4, list(range(4)), model_sha="pin")
    assert len(seen) == 104
    assert seen[-5:] == [(3, False, 100), *((seat, True, 100) for seat in range(4))]
    assert [row["final"] for row in rows] == [False, True]
