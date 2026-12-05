from copy import deepcopy
from hashlib import sha256
import json
from random import Random
from types import SimpleNamespace

import numpy as np
import pytest

from dev.s178 import exact_tie_batch as batch
from dev.s178.exact_tie_price import _CONTROL_FIELDS
from dev.s178.lead_anchor import _DRAW_FIELDS, fixture
from dev.s178.test_exact_tie_price import RootCardEvaluator
from shengji import releases
from shengji.ai.heuristic import HeuristicBot
from shengji.engine.round import actual_play_after
from shengji.harvest.legal import enumerate_legal
from shengji.train.pv_search_policy import PVSearchBot, PVSearchConfig


def _publish(base, manifest, name="schedule.json"):
    path = base / name
    data = json.dumps(manifest).encode()
    path.write_bytes(data)
    return path, sha256(data).hexdigest()



def _publish_index(base, rooms):
    return _publish(base, {"schema": batch.INDEX_SCHEMA, "min_round_started_at": 100,
                           "rooms": rooms}, "room-index.json")


@pytest.fixture
def cohort(tmp_path):
    root = fixture()
    heuristic = HeuristicBot()
    while root.trick.plays or max(map(len, root.hands)) > 6:
        root.play(root.turn, heuristic.decide_play(root, root.turn))
    room = "SYNTH"
    events = [dict(e="round_start", deck=root.deck, banker=None, trump_rank=root.trump_rank, t=100)]
    events += [dict(e="declare", seat=d["seat"], cards=d["cards"]) for d in root.declarations]
    events += [dict(e="trump", banker=root.banker), dict(e="bury", cards=root.buried)]
    events += [dict(e="play", seat=play.seat, cards=play.cards)
               for trick in root.history for play in trick.plays]
    ply = sum(event["e"] == "play" for event in events)
    manifest = releases.load(55)
    value_sha = manifest["packages"][manifest["stages"]["lead"]["value"]]["sha256"]
    actions = [["D4"], ["BJ"], ["D7"]]
    legal = set(map(tuple, enumerate_legal(root, root.turn).actions))
    assert all(tuple(action) in legal for action in actions)
    decision = {
        "policy": manifest["bot_name"], "work_complete": True, "legal_complete": True,
        "actions": len(actions), "policy_log_odds_listing": [0] * len(actions),
        "belief_seed": 91, "world_draws_by_stage": {"base": 1},
        "history_fill_worlds_all_draws": 0, "belief_fallback_any": 0,
        "belief_snapshot": "fixture", "belief_refusals": [],
        "leaf_greedy_finish_exact_skipped": True, "exact_lead_status": "complete",
        "exact_lead_tie_baseline_kept": True, "exact_lead_first_trick": "minimax",
        "exact_lead_worlds_completed": 1, "worlds": 1, "admitted": actions,
        "admitted_indices": [0, 1, 2], "selected_index": 0, "played": actions[0],
        "value_means": [0.5, 0.5, 0.484375],
    }
    decision = dict.fromkeys((*_DRAW_FIELDS, *_CONTROL_FIELDS), None) | decision
    decision.update(unified={"package": value_sha[:8]},
                    policy_log_odds_admitted=[0] * len(actions))
    seat = root.turn
    events.append(dict(e="play", seat=seat, cards=actions[0], bot=True, decision=decision))
    root.play(seat, actions[0])
    heuristic = HeuristicBot()
    while root.phase == "play":
        actor, previous = root.turn, root.last_trick
        request = heuristic.decide_play(root, actor)
        root.play(actor, request)
        events.append(dict(e="play", seat=actor, cards=actual_play_after(root, actor, previous)))
    events += [dict(e="trick", plays=[dict(seat=play.seat, cards=play.cards) for play in trick.plays])
               for trick in root.history]
    events.append(dict(e="round_end"))
    name = room + ".jsonl"
    payload = "".join(json.dumps(dict(room=room, round=1, **event)) + "\n"
                      for event in events).encode()
    (tmp_path / name).write_bytes(payload)
    row = {"room": room, "round": 1, "ply": ply, "tie_width": 2, "worlds": 1}
    schedule = {"schema": batch.SCHEMA, "rooms": [
        {"room": room, "log": name, "sha256": sha256(payload).hexdigest()}], "targets": [row]}
    return schedule, row, payload, actions, decision, seat, value_sha


def test_cli_accounts_for_priced_and_refused_census_roots(
        cohort, tmp_path, monkeypatch, capsys):
    schedule, row, payload, actions, decision, seat, value_sha = cohort
    other = b"".join(line.replace(b'"round": 1', b'"round": 2')
                     .replace(b'"legal_complete": true', b'"legal_complete": false')
                     for line in payload.splitlines(keepends=True))
    payload += other
    (tmp_path / "SYNTH.jsonl").write_bytes(payload)
    schedule["rooms"][0]["sha256"] = sha256(payload).hexdigest()
    index_path, index_sha = _publish_index(tmp_path, schedule["rooms"])
    schedule = batch.build_manifest(index_path, index_sha, tmp_path)
    assert schedule["targets"] == [row, dict(row, round=2)]
    manifest, digest = _publish(tmp_path, schedule)
    sampler_rng = Random(7)

    def draw(root, acting_seat):
        assert sampler_rng.getrandbits(63) == decision["belief_seed"]
        assert root.turn == acting_seat == seat
        return [(deepcopy(root.hands), list(root.buried))], 1

    control = SimpleNamespace(_worlds=draw, sampler=SimpleNamespace(rng=sampler_rng),
                              unified_sha256=value_sha)

    def decide(root, acting_seat):
        control._worlds(root, acting_seat)
        control.last_decision_record = deepcopy(decision)
        return actions[0]

    control.decide_play = decide
    config = PVSearchConfig(checkpoint_sha256="f" * 64, leaf_greedy_finish=True)

    def fixture_bots():
        while True:
            yield control
            bot = PVSearchBot(lambda positions: np.zeros((len(positions), 54)),
                              evaluator=RootCardEvaluator(seat, actions[1][0]),
                              version=2, config=config, checkpoint="/dev/null", seed=0)
            bot.unified_sha256 = value_sha
            bot.unified_value_served = bot.unified_reply_served = 0
            yield bot

    bots = fixture_bots()
    side = SimpleNamespace(env={}, make=lambda seed: next(bots))
    monkeypatch.setattr(batch.price.census, "served_env", lambda paths, overrides: None)
    monkeypatch.setattr(batch.price.census, "Side", lambda env: side)
    monkeypatch.setattr(batch.price, "LeafFrame", lambda *args: object())
    monkeypatch.setattr(batch.price, "perf_counter", lambda: 3.0)
    args = ["--manifest", str(manifest), "--manifest-sha256", digest,
            "--log-dir", str(tmp_path), "--inputs", str(tmp_path),
            "--room-index", str(index_path), "--room-index-sha256", index_sha]
    tape = tmp_path / "original.jsonl"
    pin = ["--execution-sha256", "a" * 64]
    assert batch.main([*args, "--tape", str(tape), *pin]) == 2
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "INCOMPLETE" and report["manifest_sha256"] == digest
    assert report["room_index_sha256"] == index_sha
    assert [r["status"] for r in report["rows"]] == ["priced", "refused"]
    assert report["counts"] == {
        "scheduled": 2, "priced": 1, "refused": 1, "missing": 0,
        "requested_changes": 1, "committed_changes": 1,
        "priced_work": {"seconds": report["rows"][0]["price"]["seconds"],
                        "root_value_rows": 2, "reply_plays": 6},
    }
    assert [(g["room"], g["round"], g["scheduled"]) for g in report["by_room_round"]] == [
        ("SYNTH", 1, 1), ("SYNTH", 2, 1)]
    assert report["by_site"]["lead"]["scheduled"] == 2
    assert report["by_site"]["follow"]["scheduled"] == 0
    assert "complete logged legal action inventory" in report["rows"][1]["reason"]

    original = tape.read_bytes().splitlines(keepends=True)
    prefix = tmp_path / "prefix.jsonl"
    priced = batch._target

    def capacity(side, target, logs, *, true_deal=False):
        assert target["round"] == 1
        return priced(side, target, logs, true_deal=true_deal)

    capacity_args = [*args, "--tape", str(prefix), *pin, "--capacity-roots"]
    with pytest.raises(ValueError, match="proper prefix"):
        batch.main([*capacity_args, "2"])
    assert not prefix.exists()
    with monkeypatch.context() as patch:
        patch.setattr(batch, "_target", capacity)
        assert batch.main([*capacity_args, "1"]) == 0
    capacity_note = json.loads(capsys.readouterr().out)
    assert capacity_note["schema"] == batch.CAPACITY_SCHEMA
    assert capacity_note["status"] == "CAPACITY_COMPLETE"
    assert (capacity_note["prefix_roots"], capacity_note["scheduled_roots"]) == (1, 2)
    assert capacity_note["tape_bytes"] == len(original[0])
    assert (capacity_note["prefix_value_rows"], capacity_note["scheduled_value_rows"]) == (2, 4)
    assert capacity_note["scan_wall_seconds"] >= 0
    assert capacity_note["pricing_wall_seconds"] >= 0
    assert "rows" not in capacity_note
    continued = tmp_path / "continued.jsonl"
    resume_args = [*args, "--tape", str(continued), *pin, "--prefix", str(prefix)]
    with pytest.raises(ValueError, match="prefix SHA-256 differs"):
        batch.main([*resume_args, "--prefix-sha256", "0" * 64])
    assert not continued.exists()
    with pytest.raises(ValueError, match="execution identity or order"):
        batch.main([*resume_args, "--true-deal", "--prefix-sha256", sha256(original[0]).hexdigest()])
    assert not continued.exists()
    resume_args += ["--prefix-sha256", sha256(original[0]).hexdigest()]
    def remainder(side, target, logs, *, true_deal=False):
        assert target["round"] == 2
        return priced(side, target, logs, true_deal=true_deal)

    with monkeypatch.context() as patch:
        patch.setattr(batch, "_target", remainder)
        assert batch.main(resume_args) == 2
        assert json.loads(capsys.readouterr().out) == report
        with pytest.raises(FileExistsError):
            batch.main(resume_args)
    assert continued.read_bytes() == tape.read_bytes()
    assert prefix.read_bytes() == original[0]

    (tmp_path / "SYNTH.jsonl").write_bytes(cohort[2])
    index_path, index_sha = _publish_index(
        tmp_path, [dict(schedule["rooms"][0], sha256=sha256(cohort[2]).hexdigest())])
    assert batch.main(["--room-index", str(index_path), "--room-index-sha256", index_sha,
                       "--log-dir", str(tmp_path)]) == 0
    produced = json.loads(capsys.readouterr().out)
    assert produced["targets"] == [row]
    _, args[3] = _publish(tmp_path, produced)
    args[-1] = index_sha
    assert batch.main([*args, "--true-deal"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "COMPLETE"
    solved = report["rows"][0]["true_deal"]
    assert solved["status"] == "solved"
    assert solved["nodes"] > 0
    assert (solved["control"], solved["alternative"], solved["signed_level_delta"]) == (-0.5, 1.5, 2.0)
    counts = report["counts"]["true_deal"]
    assert counts["improved"] == 1
    assert counts["tied"] == counts["worsened"] == 0
    assert counts["mean_delta_on_solved_changes"] == 2.0


def test_true_deal_does_not_confuse_an_exclusion_with_equal_value(monkeypatch):
    root = SimpleNamespace(hands=[[None] * 9] * 4)
    changed = {"control_committed": ("DA",), "alternative_committed": ("CA",)}
    assert batch._true_deal(root, changed) == {"status": "outside_hand_cap"}
    unchanged = dict(changed, alternative_committed=("DA",))
    assert batch._true_deal(root, unchanged) == {"status": "unchanged", "signed_level_delta": 0.0}
    root = SimpleNamespace(hands=[[None] * 8] * 4, turn=0)
    monkeypatch.setattr(batch.price.census, "dd_scores", lambda *args: {"error": "node cap"})
    priced = {"status": "priced", "requested_changed": True, "committed_changed": True,
              "price": dict.fromkeys(("seconds", "root_value_rows", "reply_plays"), 0),
              "true_deal": batch._true_deal(root, dict(changed, control_requested=("DA",),
                                                      alternative_requested=("CA",)))}
    counts = batch._summarize([priced, {"status": "refused"}], true_deal=True)["true_deal"]
    assert counts["solver_refused"] == counts["unpriced"] == 1
    assert counts["mean_delta_on_solved_changes"] is None


def test_rejects_duplicate_targets_and_log_aliases_before_replay(cohort, tmp_path):
    schedule, row, *_ = cohort
    schedule["targets"].append(row.copy())
    path, digest = _publish(tmp_path, schedule)
    with pytest.raises(ValueError, match="duplicate census target"):
        batch.load_manifest(path, digest)
    schedule["targets"].pop()
    schedule["rooms"].append(dict(schedule["rooms"][0], room="ALIAS"))
    path, digest = _publish(tmp_path, schedule)
    with pytest.raises(ValueError, match="duplicate room or log identity"):
        batch.load_manifest(path, digest)


def test_rejects_manifest_room_and_census_identity_drift(cohort, tmp_path):
    schedule, row, payload, *_ = cohort
    sources = schedule["rooms"]
    index, index_sha = _publish_index(tmp_path, sources)
    schedule["room_index_sha256"] = index_sha
    path, digest = _publish(tmp_path, schedule)

    def price(schedule_sha):
        return batch.price_batch(path, schedule_sha, tmp_path, lambda: pytest.fail("priced unverified census"),
                                 index=index, index_sha=index_sha)

    with pytest.raises(ValueError, match="manifest SHA-256 differs"):
        price("0" * 64)
    (tmp_path / "SYNTH.jsonl").write_bytes(payload.replace(b'"SYNTH"', b'"OTHER"'))
    with pytest.raises(ValueError, match="log SHA-256 differs"):
        price(digest)
    sources[0]["sha256"] = sha256((tmp_path / "SYNTH.jsonl").read_bytes()).hexdigest()
    index, index_sha = _publish_index(tmp_path, sources)
    schedule["room_index_sha256"] = index_sha
    path, digest = _publish(tmp_path, schedule)
    with pytest.raises(ValueError, match="log event identity differs"):
        price(digest)
    (tmp_path / "SYNTH.jsonl").write_bytes(payload)
    sources[0]["sha256"] = sha256(payload).hexdigest()
    index, index_sha = _publish_index(tmp_path, sources)
    schedule["room_index_sha256"] = index_sha
    for key in ("worlds", "tie_width"):
        schedule["targets"] = [dict(row, **{key: row[key] + 1})]
        path, digest = _publish(tmp_path, schedule)
        with pytest.raises(ValueError, match="schedule differs from the full pinned census"):
            price(digest)


def test_pricing_refuses_rehashed_subset_of_the_pinned_census(cohort, tmp_path):
    schedule, row, payload, *_ = cohort
    other = payload.replace(b'"round": 1,', b'"round": 2,')
    raw = payload + other
    (tmp_path / "SYNTH.jsonl").write_bytes(raw)
    index, index_sha = _publish_index(tmp_path, [dict(schedule["rooms"][0], sha256=sha256(raw).hexdigest())])
    complete = batch.build_manifest(index, index_sha, tmp_path)
    assert complete["targets"] == [row, dict(row, round=2)]
    trimmed, trimmed_sha = _publish(tmp_path, dict(complete, targets=[row]))
    with pytest.raises(ValueError, match="schedule differs from the full pinned census"):
        batch.price_batch(trimmed, trimmed_sha, tmp_path, lambda: pytest.fail("priced a trimmed census"),
                          index=index, index_sha=index_sha)


def test_pricing_verifies_logs_that_contributed_no_targets(cohort, tmp_path):
    schedule, _, payload, *_ = cohort
    # This room started outside the admitted time range, so its log contributes no targets.
    skipped = payload.replace(b'"SYNTH"', b'"OLD"').replace(b'"t": 100', b'"t": 99')
    old = tmp_path / "OLD.jsonl"
    old.write_bytes(skipped)
    rooms = [*schedule["rooms"], {"room": "OLD", "log": old.name, "sha256": sha256(skipped).hexdigest()}]
    index, index_sha = _publish_index(tmp_path, rooms)
    complete = batch.build_manifest(index, index_sha, tmp_path)
    assert complete["rooms"] == schedule["rooms"]
    manifest, digest = _publish(tmp_path, complete)
    old.rename(tmp_path / "moved-old.jsonl")
    with pytest.raises(ValueError, match="indexed room OLD log absent"):
        batch.price_batch(manifest, digest, tmp_path, lambda: pytest.fail("priced an incomplete census"),
                          index=index, index_sha=index_sha)


def test_census_excludes_noncomparative_and_ineligible_rounds(cohort, tmp_path):
    schedule, target, payload, *_ = cohort
    original = [json.loads(line) for line in payload.splitlines()]
    rooms = [original]
    for round_no in range(2, 11):
        events = [dict(event, round=round_no) for event in deepcopy(original)]
        plays = [event for event in events if event["e"] == "play"]
        event = plays[target["ply"]]
        decision = event["decision"]
        if round_no == 2:
            events[0]["t"] = 99
        elif round_no == 3:
            events[0]["experiment"] = {"training_excluded": True}
        elif round_no == 4:
            decision["value_means"] = [0.5, 0.484375, 0.484375]
        elif round_no == 5:
            decision["value_means"] = [0.484375, 0.5, 0.5]
        elif round_no == 6:
            decision["policy"] = "different-policy"
        elif round_no == 7:
            events.pop()
        else:
            pos = 3 if round_no == 10 else 1
            plays[target["ply"] + pos].update(
                bot=True, decision={**event.pop("decision"),
                                    "exact_follow_attempted": True,
                                    "exact_follow_abandoned": "deadline" if round_no == 9 else None,
                                    "exact_follow_worlds": 1, "exact_follow_scores": [0.5, 0.5, 0.4]})
        rooms.append(events)
    raw = "".join(json.dumps(event) + "\n" for group in rooms for event in group).encode()
    (tmp_path / "SYNTH.jsonl").write_bytes(raw)
    index = {"schema": batch.INDEX_SCHEMA, "min_round_started_at": 100,
             "rooms": [dict(schedule["rooms"][0], sha256=sha256(raw).hexdigest())]}
    path, digest = _publish(tmp_path, index)
    produced = batch.build_manifest(path, digest, tmp_path)
    assert produced["room_index_sha256"] == digest
    assert produced["targets"] == [target, dict(target, round=8, ply=target["ply"] + 1)]
