from pathlib import Path

import pytest

from dev.s178 import lead_anchor
from shengji.engine import fast
from shengji.eval import served_config


def test_fixture_is_a_legal_open_lead():
    root = lead_anchor.fixture()
    assert root.phase == "play"
    assert len(root.history) == lead_anchor.FIXTURE_TRICK
    assert not root.trick.plays and [len(hand) for hand in root.hands] == [8] * 4
    seat = root.turn
    root.play(seat, ["S10", "S10"])
    assert root.trick.plays[0].seat == seat


@pytest.fixture(scope="module")
def r55_side():
    if not fast.is_active():
        pytest.skip("R55 uses the compiled engine")
    vault = Path.home() / "model-vault"
    paths = [vault / name for name in ("prod-r52", "rt4-r55", "unified-winner")]
    env = lead_anchor.census.served_env(paths, overrides=("teacher-unbudgeted",))
    return lead_anchor.census.Side(env)


def test_pair_anchor_vs_policy_uses_live_admission_scoring_and_play(r55_side):
    root = lead_anchor.fixture()
    seed = lead_anchor.census.seat_seed(lead_anchor.FIXTURE_SEED, root.turn)
    report = lead_anchor.measure_root(r55_side, root, seed)
    assert report["unified_package"] == "e2951d35"
    assert report["source"] == "pair" and report["pair_replaced"] is True
    assert report["policy_top"] == ("S10",)
    assert report["worlds"] == 64 and report["k_used"] == 8
    assert report["value_evaluations_per_arm"] == 512
    shortlist = report["shortlist"]
    assert shortlist["served"][0] == ("S10", "S10")
    assert shortlist["policy"][0] == ("S10",)
    assert shortlist["order_changed"] and not shortlist["added"] and not shortlist["removed"]

    original = r55_side.make(seed)
    with served_config.process_env(r55_side.env):
        played = original.decide_play(root, root.turn)
    assert list(shortlist["served"]) == [tuple(sorted(a)) for a in original.last_decision_record["admitted"]]
    decision = report["decision"]
    assert decision["served"] == decision["policy"] == tuple(sorted(played))
    assert decision["served_committed"] == decision["policy_committed"] == tuple(sorted(played))
    assert not decision["requested_changed"] and not decision["committed_changed"]
    assert decision["dd"]["legal"] == 36
    assert decision["dd"]["served_regret"] == decision["dd"]["swap_regret"] == 2.0


def test_a_different_world_order_refuses_the_pair(r55_side, monkeypatch):
    decide = lead_anchor._decision

    def drift(side, root, seed, replace_pair, historical=None):
        played, committed, record, draws, admission = decide(side, root, seed, replace_pair, historical)
        if replace_pair:
            worlds, attempts = draws[0]
            draws[0] = (worlds[::-1], attempts)
        return played, committed, record, draws, admission

    monkeypatch.setattr(lead_anchor, "_decision", drift)
    root = lead_anchor.fixture()
    with pytest.raises(ValueError, match="paired worlds or admission inputs differ"):
        lead_anchor.measure_root(r55_side, root, lead_anchor.census.seat_seed(2, root.turn))


def test_historical_cli_reconstructs_one_draw_and_refuses_drift(
        r55_side, tmp_path, monkeypatch, capsys):
    import json

    from shengji.rl.replay_log import rebuild_round

    root = lead_anchor.fixture()
    events = [dict(e="round_start", deck=root.deck, banker=None, trump_rank=root.trump_rank)]
    events.extend(dict(e="declare", seat=d["seat"], cards=d["cards"])
                  for d in root.declarations)
    events.extend((dict(e="trump", banker=root.banker), dict(e="bury", cards=root.buried)))
    replay = rebuild_round(events)
    for trick in root.history:
        for play in trick.plays:
            replay.play(play.seat, list(play.cards))
            events.append(dict(e="play", seat=play.seat, cards=play.cards))
    played, committed, record, _draws, _admission = lead_anchor._decision(
        r55_side, replay, 0, replace_pair=False)
    assert played == committed
    ply = sum(event["e"] == "play" for event in events)
    policy = lead_anchor.releases.load(55)["bot_name"]
    logged = {**record, "policy": policy}
    event = dict(e="play", seat=replay.turn, cards=committed, bot=True, decision=logged)
    events.append(event)
    log = tmp_path / "synthetic-room.jsonl"

    def publish():
        log.write_text("".join(json.dumps(dict(round=1, **event)) + "\n" for event in events))

    def served_env(inputs, overrides):
        assert inputs == [tmp_path] and overrides == ("teacher-unbudgeted",)
        return r55_side.env

    monkeypatch.setattr(lead_anchor.census, "served_env", served_env)
    argv = ["--log", str(log), "--round", "1", "--ply", str(ply), "--inputs", str(tmp_path)]
    publish()
    assert lead_anchor.main(argv) == 0
    witness = json.loads(capsys.readouterr().out)["historical_replay"]
    assert witness["ordered_ballot_matches"] and witness["draw_counters_match"]

    logged["history_rejections"] += 1
    publish()
    with pytest.raises(ValueError, match="historical control mismatch for history_rejections"):
        lead_anchor.main(argv)
    logged["history_rejections"] -= 1

    logged["value_means"][0] += 0.01
    publish()
    with pytest.raises(ValueError, match="historical control score mismatch for value_means"):
        lead_anchor.main(argv)
    logged["value_means"][0] -= 0.01

    saved_snapshot = logged.pop("belief_snapshot")
    publish()
    with pytest.raises(ValueError, match="expected one seeded R55 draw"):
        lead_anchor.main(argv)
    logged["belief_snapshot"] = saved_snapshot

    logged["world_draws_by_stage"]["base"] = 2
    publish()
    with pytest.raises(ValueError, match="expected one seeded R55 draw"):
        lead_anchor.main(argv)
    logged["world_draws_by_stage"]["base"] = 1

    logged["belief_refusals"] = [[0, ["S5", "S7"], ["S5"], 0]]
    publish()
    with pytest.raises(ValueError, match="logged refusal history does not match"):
        lead_anchor.main(argv)


def test_historical_human_throw_requires_a_same_trick_witness():
    lead = dict(bot=False, seat=0, cards=["S5"])
    notice = [0, ["S5", "SA"], ["S5"], 0]
    witness = dict(bot=True, decision={"belief_refusals": [notice]})
    plays = [lead, {}, witness, {}, witness]
    assert lead_anchor._prefix_attempt(plays, 0, 2) == ["S5"]
    assert list(lead_anchor._prefix_attempt(plays, 0, 3)) == ["S5", "SA"]
    plays[2] = {}
    assert lead_anchor._prefix_attempt(plays, 0, 5) == ["S5"]
    plays[2] = dict(bot=True, decision={"belief_refusals": [[0, ["SK", "SA"], ["SK"], 0]]})
    with pytest.raises(ValueError, match="committed lead"):
        lead_anchor._prefix_attempt(plays, 0, 3)


def test_singleton_replay_restores_the_displaced_slot(r55_side, monkeypatch):
    from dev.s178.singleton_replay import compare
    from shengji.ai.refusal import RefusalLedger

    monkeypatch.setattr(lead_anchor, "FIXTURE_SEED", 28)
    root = lead_anchor.fixture()
    _, committed, record, _, _ = lead_anchor._decision(r55_side, root, 0, False)
    historical = (record, RefusalLedger(), committed)
    result = compare(r55_side, root, historical)
    assert result["added"] == ["LJ"] and result["removed"] == ["CK"]
    assert result["served"] == result["without"] == ("H8", "H9")
    assert result["worlds"] == 64
    record["singleton_challenger_removed"] = ["CA"]
    with pytest.raises(ValueError, match="singleton_challenger_removed"):
        compare(r55_side, root, historical)
