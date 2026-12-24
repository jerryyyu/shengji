"""Synthetic end-to-end checks for human_v8 source-event attribution."""

import argparse
import hashlib
import json
import random
from pathlib import Path

import pytest

from shengji.ai.heuristic import HeuristicBot
from shengji.engine.round import Round, actual_play_after
from shengji.harvest import human
from shengji.harvest.common import InputRegistry, pseudonym
from shengji.harvest.rebuild import engine_level_change, round_from_setup
from shengji.harvest.room_log import RoomLogError, extract_round, read_rounds
from shengji.harvest.schema import encode_line, validate_record


_MISSING = object()


def _event(round_no, kind, **fields):
    return {"round": round_no, "e": kind, **fields}


def _completed_round():
    round_no = 1
    rnd = Round("4", 0, random.Random(731))
    players = [
        {"seat": 0, "name": "Alice", "is_bot": False},
        {"seat": 1, "name": "Bot 1", "is_bot": True},
        {"seat": 2, "name": "Bot 2", "is_bot": True},
        {"seat": 3, "name": "Bot 3", "is_bot": True},
    ]
    events = [_event(
        round_no, "round_start", deck=list(rnd.deck), banker=rnd.banker,
        trump_rank=rnd.trump_rank, levels=["4"] * 4, players=players)]
    while rnd.phase == "deal":
        rnd.deal_next()
    rnd.finalize_declare()
    events.append(_event(
        round_no, "trump", suit=rnd.trump_suit, rank=rnd.trump_rank,
        banker=rnd.banker, declared=False))

    bot = HeuristicBot()
    bury = bot.decide_bury(rnd, rnd.banker)
    rnd.bury(rnd.banker, bury)
    events.append(_event(
        round_no, "bury", seat=rnd.banker, cards=bury, bot=False))

    first = True
    while rnd.phase == "play":
        seat = rnd.turn
        cards = bot.decide_play(rnd, seat)
        previous_last = rnd.last_trick
        rnd.play(seat, cards)
        played = actual_play_after(rnd, seat, previous_last)
        events.append(_event(
            round_no, "play", seat=seat, cards=played, bot=(not first)))
        first = False
    events.append(_event(
        round_no, "round_end", attacker_points=rnd.attacker_points,
        kitty=list(rnd.buried), kitty_points=rnd.kitty_bonus,
        winner_team=(1 - rnd.banker % 2) if rnd.attacker_points >= 80
        else rnd.banker % 2,
        level_change=engine_level_change(rnd.attacker_points),
        new_levels=["4"] * 4, next_banker=rnd.banker, game_over=False))
    return events


def _write_jsonl(path: Path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))


def _fixture(tmp_path, *, play_bot=False, bury_bot=False):
    events = _completed_round()
    play_index = next(i for i, event in enumerate(events)
                      if event["e"] == "play")
    bury_index = next(i for i, event in enumerate(events)
                      if event["e"] == "bury")
    for index, marker in ((play_index, play_bot), (bury_index, bury_bot)):
        if marker is _MISSING:
            events[index].pop("bot")
        else:
            events[index]["bot"] = marker

    logs = tmp_path / "logs"
    logs.mkdir()
    source = logs / "ROOM.jsonl"
    _write_jsonl(source, events)

    registry = InputRegistry()
    rounds, bad_lines = read_rounds(source, registry)
    assert bad_lines == 0
    records, _ = extract_round("logs/ROOM.jsonl", 1, rounds[1],
                               fallback_policy=None)
    play_record = next(r for r in records if r["decision_kind"] == "play")
    bury_record = next(r for r in records if r["decision_kind"] == "bury")
    event_index = int(play_record["source_ref"].rsplit(":event-", 1)[1])
    pre_bury = round_from_setup(
        bury_record["deck"], bury_record["setup"], stop_before_bury=True)

    corpus = tmp_path / "human_v8"
    corpus.mkdir()
    _write_jsonl(corpus / "play_decisions.jsonl", [{
        "source": "ROOM.jsonl", "round": 1, "event_index": event_index,
        "seat": play_record["seat"], "chosen": sorted(play_record["action"]),
        "player_id": pseudonym("Alice"),
    }])
    _write_jsonl(corpus / "bury_decisions.jsonl", [{
        "source": "ROOM.jsonl", "round": 1, "seat": bury_record["seat"],
        "hand_before": sorted(pre_bury.hands[pre_bury.banker]),
        "chosen": sorted(bury_record["action"]),
        "player_id": pseudonym("Alice"),
    }])
    manifest = {
        "schema": "human-decision-corpus-v1",
        "training_authorized": False,
        "strength_claim": False,
        "allowed_use": ["offline-analysis"],
        "run_id": "synthetic-human-pointer-test",
        "sources": [{"name": "ROOM.jsonl",
                     "sha256": hashlib.sha256(source.read_bytes()).hexdigest()}],
    }
    (corpus / "manifest.json").write_text(json.dumps(manifest))
    return corpus


def test_valid_human_play_and_bury_are_finalized(tmp_path):
    result = human.extract_human(human_dir=_fixture(tmp_path),
                                 registry=InputRegistry(), repo=tmp_path)

    assert {record["decision_kind"] for record in result.public} == {"play", "bury"}
    assert all(record["source"] == "human" for record in result.public)
    for record in result.public:
        validate_record(record)


@pytest.mark.parametrize("kind", ["play", "bury"])
def test_bot_takeover_with_human_roster_is_rejected(tmp_path, kind):
    kwargs = {f"{kind}_bot": True}
    corpus = _fixture(tmp_path, **kwargs)

    with pytest.raises(human.HumanPointerError,
                       match=rf"{kind} pointer .*exactly false"):
        human.extract_human(human_dir=corpus, registry=InputRegistry(),
                            repo=tmp_path)


@pytest.mark.parametrize("kind", ["play", "bury"])
@pytest.mark.parametrize("marker", [_MISSING, None, "false", 0, 1])
def test_missing_or_nonboolean_bot_flag_is_rejected(tmp_path, kind, marker):
    kwargs = {f"{kind}_bot": marker}
    corpus = _fixture(tmp_path, **kwargs)

    with pytest.raises(human.HumanPointerError,
                       match=rf"{kind} pointer .*exactly false"):
        human.extract_human(human_dir=corpus, registry=InputRegistry(),
                            repo=tmp_path)


@pytest.mark.parametrize("degraded", [None, False, True])
def test_room_log_harvest_preserves_search_degradation(tmp_path, degraded):
    events = _completed_round()
    play = next(event for event in events if event["e"] == "play")
    stats = {}
    if degraded is not None:
        failures = 2 if degraded else 0
        stats = {
            "belief_fallback": 0,
            "world_draws_by_stage": {"base": 1, "lead_confirm": 2, "adaptive_worlds": 0},
            "belief_fallback_by_stage": {"base": 0, "lead_confirm": failures, "adaptive_worlds": 0},
            "belief_fallback_all_draws": failures,
            "belief_fallback_any": int(degraded),
            "history_fill_worlds_by_stage": {"base": 0, "lead_confirm": failures, "adaptive_worlds": 0},
            "history_unchecked_worlds_by_stage": {"base": failures, "lead_confirm": 0, "adaptive_worlds": 0},
            "history_fill_worlds_all_draws": failures,
            "history_unchecked_worlds_all_draws": failures,
            "history_fallback_worlds": failures,
            "history_fill_worlds": 0,
            "history_unchecked_worlds": failures,
            "leaf_greedy_deadline_fired": False,
            "leaf_greedy_deadline_fired_lead_confirm": bool(degraded),
            "leaf_greedy_deadline_fired_any": bool(degraded),
        }
    play.update(bot=True, decision={"schema": "pv-search-decision-v1", "policy": "synthetic-pv",
                                    "played": list(play["cards"]), **stats})
    source = tmp_path / "room.jsonl"
    _write_jsonl(source, events)
    rounds, bad = read_rounds(source, InputRegistry())
    assert bad == 0
    records, counts = extract_round("logs/room.jsonl", 1, rounds[1], fallback_policy=None)
    assert counts["decision_blobs"] == 1
    record = next(r for r in records if r["decision_kind"] == "play")
    saved = json.loads(encode_line(record))
    assert saved["action"] == play["cards"]
    assert saved["ballot"] is None and saved["action_values"] is None
    allocation = saved["allocation"]
    if degraded is None:
        assert "history_unchecked_worlds" not in allocation and "history_fill_worlds" not in allocation
        assert "belief_fallback_any" not in allocation
        assert "belief_fallback_by_stage" not in allocation
        assert "leaf_greedy_deadline_fired_any" not in allocation
    else:
        assert {key: allocation[key] for key in stats} == stats
        assert allocation["belief_fallback"] == 0
        assert allocation["belief_fallback_any"] == int(degraded)
        record["allocation"]["belief_fallback_by_stage"]["lead_confirm"] = 999
        original_play = next(event for event in rounds[1] if event["e"] == "play")
        assert original_play["decision"]["belief_fallback_by_stage"]["lead_confirm"] == failures


@pytest.mark.parametrize(("means", "selected"), [
    ([0.5, 0.75], 9), ([0.5, None], 9), ([0.5, 0.0], 17),
], ids=["priced", "confirmation", "relaxed-redraw"])
def test_room_log_pv_evidence_reaches_the_tactical_fixture(tmp_path, means, selected):
    from scripts.tactical_fixture_from_source import from_room_log, from_shard

    events = _completed_round()
    opening = next(event for event in events if event["e"] == "play")
    start, _ = extract_round("logs/room.jsonl", 1, events, cap=1)
    rnd = round_from_setup(start[0]["deck"], start[0]["setup"])
    played = opening["cards"]
    other = next([card] for card in rnd.hands[rnd.turn] if [card] != played)
    ballot = [other, played]
    opening.update(bot=True, decision={
        "schema": "pv-search-decision-v1", "policy": "synthetic-pv",
        "admitted": ballot, "value_means": means, "admitted_indices": [17, 9],
        "selected_index": selected, "worlds": 8, "played": played,
        "relaxed_redrawn": selected == 17,
    })
    records, counts = extract_round("logs/room.jsonl", 1, events, cap=1)
    record = records[1]
    assert counts["decision_blobs"] == 1
    assert record["ballot"] == ballot
    assert all(sorted(cards) in record["legal_actions"] for cards in ballot)
    assert record["allocation"]["admitted_indices"] == [17, 9]
    assert record["allocation"]["selected_index"] == selected
    assert record["allocation"]["played_index"] is None
    assert record["action_values"] == {
        "kind": "pv-search-decision-v1", "perspective": "acting-team",
        "units": "expected-signed-level-half-integer", "means": means,
    }
    assert "preference" not in record

    shard = tmp_path / "decisions.jsonl"
    shard.write_text("".join(encode_line(row) for row in records))
    args = argparse.Namespace(
        shard=shard, key=record["source_ref"], id="room-pv-evidence",
        category="doomed-throw", predicate="not_a_doomed_throw", args="{}",
        why="", notes="", current_bot=None,
        log=tmp_path / "room.jsonl", line=events.index(opening) + 1)
    _write_jsonl(args.log, events)
    for fixture in (from_room_log(args), from_shard(args)):
        observed = fixture["observed"]
        assert observed["action"] == played
        assert observed["admitted"] == ballot
        assert observed["value_means"] == means
        assert observed["admitted_indices"] == [17, 9]
        assert observed["selected_index"] == selected


def test_room_log_pv_means_require_aligned_admitted_cards():
    events = _completed_round()
    opening = next(event for event in events if event["e"] == "play")
    decision = {"schema": "pv-search-decision-v1", "played": opening["cards"],
                "admitted_indices": [3, 7], "value_means": [0.5, -0.25]}
    opening.update(bot=True, decision=decision)
    records, _ = extract_round("logs/room.jsonl", 1, events, cap=1)
    assert records[1]["ballot"] is None and records[1]["action_values"] is None

    decision["admitted"] = [opening["cards"]]
    with pytest.raises(RoomLogError, match="value_means are not aligned"):
        extract_round("logs/room.jsonl", 1, events, cap=1)


@pytest.mark.parametrize("schema", ["relaxed-decision-v1", "search-free-decision-v1"])
def test_room_log_harvest_accepts_candidate_counts_alongside_mc_ballots(tmp_path, schema):
    events = _completed_round()
    plays = [event for event in events if event["e"] == "play"]
    count_play, mc_play = plays[:2]
    count_play.update(bot=True, decision={
        "schema": schema, "policy": "standard", "candidates": 2,
        "played": list(count_play["cards"]),
    })
    ballot = [list(mc_play["cards"])]
    mc_play["decision"] = {
        "schema": "mc-decision-v2", "policy": "mc",
        "candidates": ballot, "played": list(mc_play["cards"]),
        "played_index": 0, "n_by_candidate": [8], "means": [0.25],
    }
    source = tmp_path / "room.jsonl"
    _write_jsonl(source, events)
    rounds, bad = read_rounds(source, InputRegistry())
    assert bad == 0

    records, counts = extract_round("logs/room.jsonl", 1, rounds[1])
    assert counts["plays"] == len(plays)
    assert counts["decision_blobs"] == 2
    count_record, mc_record = [record for record in records if record["decision_kind"] == "play"][:2]
    assert count_record["policy"] == "standard"
    assert count_record["action"] == count_play["cards"]
    assert count_record["ballot"] is None
    assert count_record["allocation"] is None
    assert mc_record["ballot"] == ballot
    assert mc_record["allocation"]["kind"] == "mc-decision-v2"
    assert mc_record["allocation"]["n_by_candidate"] == [8]


def test_mid_round_seat_claims_follow_human_actions_through_shards_and_harvest(tmp_path):
    import numpy as np

    from shengji.rl.human_shards import build_corpus

    events = _completed_round()
    events[0]["players"][0].update(name="Original", is_bot=True)
    bury = next(e for e in events if e["e"] == "bury")
    events.insert(events.index(bury), _event(
        1, "seat_claimed", seat=0, name="Alice", bot=False))
    opening, follow, script, takeover, final = [
        e for e in events if e["e"] == "play" and e["seat"] == 0][:5]
    for play, name in ((follow, "Bob"), (script, "Smoke"), (takeover, "Cara")):
        events.insert(events.index(play), _event(
            1, "seat_claimed", seat=0, name=name, bot=False))
    for play in (opening, follow, script, final):
        play["bot"] = False

    logs = tmp_path / "logs"
    logs.mkdir()
    source = logs / "ROOM.jsonl"
    _write_jsonl(source, events)
    corpus = tmp_path / "corpus"
    manifest = build_corpus([str(source)], str(corpus))

    assert manifest["stats"]["human_play_excluded_test"] == 1
    with np.load(corpus / "shard_00000.npz") as shard:
        assert len(shard["chosen"]) == 3
    plays_path = corpus / "play_decisions.jsonl"
    bury_path = corpus / "bury_decisions.jsonl"
    plays = [json.loads(line) for line in plays_path.read_text().splitlines()]
    buries = [json.loads(line) for line in bury_path.read_text().splitlines()]
    assert [(r["event_index"], r["player_id"]) for r in plays] == [
        (events.index(opening), pseudonym("Alice")),
        (events.index(follow), pseudonym("Bob")),
        (events.index(final), pseudonym("Cara")),
    ]
    assert [r["player_id"] for r in buries] == [pseudonym("Alice")]

    room_records, _ = extract_round("logs/ROOM.jsonl", 1, events)
    by_index = {int(r["source_ref"].rsplit(":event-", 1)[1]): r["policy"]
                for r in room_records}
    assert [by_index[events.index(e)] for e in (bury, opening, follow, script, takeover, final)] == [
        f"human:{pseudonym('Alice')}", f"human:{pseudonym('Alice')}",
        f"human:{pseudonym('Bob')}", f"script:{pseudonym('Smoke')}",
        "bot:unknown", f"human:{pseudonym('Cara')}",
    ]

    accepted = human.extract_human(human_dir=corpus, repo=tmp_path)
    assert [r["policy"] for r in accepted.public] == [
        f"human:{pseudonym(name)}" for name in ("Alice", "Bob", "Cara", "Alice")]
    for path, rows in ((plays_path, plays), (bury_path, buries)):
        original = path.read_text()
        rows[0]["player_id"] = pseudonym("Original")
        _write_jsonl(path, rows)
        with pytest.raises(human.HumanPointerError, match="seat's pseudonym"):
            human.extract_human(human_dir=corpus, repo=tmp_path)
        path.write_text(original)
