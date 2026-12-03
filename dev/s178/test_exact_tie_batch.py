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


def _publish(base, manifest):
    path = base / "schedule.json"
    data = json.dumps(manifest).encode()
    path.write_bytes(data)
    return path, sha256(data).hexdigest()


@pytest.fixture
def cohort(tmp_path):
    root = fixture()
    room = "SYNTH"
    events = [dict(e="round_start", deck=root.deck, banker=None, trump_rank=root.trump_rank, t=100)]
    events += [dict(e="declare", seat=d["seat"], cards=d["cards"]) for d in root.declarations]
    events += [dict(e="trump", banker=root.banker), dict(e="bury", cards=root.buried)]
    events += [dict(e="play", seat=play.seat, cards=play.cards)
               for trick in root.history for play in trick.plays]
    ply = sum(event["e"] == "play" for event in events)
    manifest = releases.load(55)
    value_sha = manifest["packages"][manifest["stages"]["lead"]["value"]]["sha256"]
    actions = [list(a) for a in enumerate_legal(root, root.turn).actions if len(a) == 1][:3]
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


def test_cli_accounts_for_priced_refused_and_missing_roots(
        cohort, tmp_path, monkeypatch, capsys):
    schedule, row, payload, actions, decision, seat, value_sha = cohort
    other = b"".join(line.replace(b'"round": 1', b'"round": 2')
                     .replace(b'"legal_complete": true', b'"legal_complete": false')
                     for line in payload.splitlines(keepends=True))
    payload += other
    (tmp_path / "SYNTH.jsonl").write_bytes(payload)
    schedule["rooms"][0]["sha256"] = sha256(payload).hexdigest()
    schedule["rooms"].append({"room": "ABSENT", "log": "ABSENT.jsonl", "sha256": "a" * 64})
    schedule["targets"] += [dict(row, round=2), dict(row, round=3, ply=row["ply"] + 1),
                            dict(row, room="ABSENT")]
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
    args = ["--manifest", str(manifest), "--manifest-sha256", digest,
            "--log-dir", str(tmp_path), "--inputs", str(tmp_path)]
    assert batch.main(args) == 2
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "INCOMPLETE" and report["manifest_sha256"] == digest
    assert [r["status"] for r in report["rows"]] == ["priced", "refused", "missing", "missing"]
    assert report["counts"] == {
        "scheduled": 4, "priced": 1, "refused": 1, "missing": 2,
        "requested_changes": 1, "committed_changes": 1,
        "priced_work": {"seconds": report["rows"][0]["price"]["seconds"],
                        "root_value_rows": 2, "reply_plays": 6},
    }
    assert [(g["room"], g["round"], g["scheduled"]) for g in report["by_room_round"]] == [
        ("ABSENT", 1, 1), ("SYNTH", 1, 1), ("SYNTH", 2, 1), ("SYNTH", 3, 1)]
    assert report["by_site"]["lead"]["scheduled"] == 3
    assert report["by_site"]["follow"]["missing"] == 1
    assert "complete logged legal action inventory" in report["rows"][1]["reason"]

    (tmp_path / "SYNTH.jsonl").write_bytes(cohort[2])
    index = {"schema": batch.INDEX_SCHEMA, "min_round_started_at": 100,
             "rooms": [dict(schedule["rooms"][0], sha256=sha256(cohort[2]).hexdigest())]}
    index_path, digest = _publish(tmp_path, index)
    assert batch.main(["--room-index", str(index_path), "--room-index-sha256", digest,
                       "--log-dir", str(tmp_path)]) == 0
    produced = json.loads(capsys.readouterr().out)
    assert produced["targets"] == [row]
    _, args[3] = _publish(tmp_path, produced)
    assert batch.main(args) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "COMPLETE"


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


def test_rejects_manifest_room_and_census_identity_drift(cohort, tmp_path, monkeypatch):
    schedule, row, payload, *_ = cohort
    path, digest = _publish(tmp_path, schedule)
    with pytest.raises(ValueError, match="manifest SHA-256 differs"):
        batch.price_batch(path, "0" * 64, tmp_path, lambda: pytest.fail("priced a changed manifest"))
    (tmp_path / "SYNTH.jsonl").write_bytes(payload.replace(b'"SYNTH"', b'"OTHER"'))
    with pytest.raises(ValueError, match="log SHA-256 differs"):
        batch.price_batch(path, digest, tmp_path, lambda: pytest.fail("priced a changed log"))
    schedule["rooms"][0]["sha256"] = sha256((tmp_path / "SYNTH.jsonl").read_bytes()).hexdigest()
    path, digest = _publish(tmp_path, schedule)
    with pytest.raises(ValueError, match="log event identity differs"):
        batch.price_batch(path, digest, tmp_path, lambda: pytest.fail("priced another room"))
    (tmp_path / "SYNTH.jsonl").write_bytes(payload)
    schedule["rooms"][0]["sha256"] = sha256(payload).hexdigest()
    monkeypatch.setattr(batch.price, "measure_logged_tie",
                        lambda *args: pytest.fail("priced a changed census target"))
    for key, message in (("worlds", "world count differs"), ("tie_width", "tie width differs")):
        schedule["targets"] = [dict(row, **{key: row[key] + 1})]
        path, digest = _publish(tmp_path, schedule)
        with pytest.raises(ValueError, match=message):
            batch.price_batch(path, digest, tmp_path, object)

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
