"""The belief proposal's log (``SHENGJI_PV_BELIEF_LOG``, `ai.belief_numpy` log
helpers, `scripts/belief_debug.py`).

Witnesses: the snapshot round-trips within half a quantisation step and its
summary is the per-copy entropy / top mass; the flag accepts only 0/1/unset,
is on by default and enters no name (release 45, v86 and the v92 combo names
are unchanged under 0, 1 and unset); on the production package, a run of real
decisions with the flag off and on takes identical actions, draws identical
worlds, leaves the sampler stream in the identical state and writes identical
records except the added ``belief_*`` keys; every logged decision's worlds are
regenerated exactly offline from its seed, through the debug tool on a room log;
the trajectory store carries the fields; the x-ray shows the summary only.
"""
import copy
import importlib.util
import json
import os
import random
import tomllib
from pathlib import Path

import numpy as np
import pytest

from shengji.ai import belief_numpy as bn
from shengji.ai.heuristic import HeuristicBot
from shengji.engine.game import Game
from shengji.train import pv_search_policy as pv
from test_refusal_constraints import PRODUCTION_SHA
from test_world_history_legal import RELEASE45_ENV, RELEASE45_NAME
from test_release46_fly_config import without_combo
from test_encoder_round_compat import pinned_production_package  # noqa: F401

SERVER = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("belief_debug", SERVER / "scripts" / "belief_debug.py")
belief_debug = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(belief_debug)

BELIEF_SHA = "763b5e0536549404b9b5c3449e2379f7af48a4b59c163928296ee904d4da4343"
BELIEF_ENV = {"SHENGJI_PV_WORLD_HISTORY_LEGAL": "1", "SHENGJI_PV_WORLD_HISTORY_DRAW": "1",
              "SHENGJI_PV_BELIEF_WORLDS": "1",
              "SHENGJI_PV_BELIEF_CKPT": "/data/models/s17long-e2-763b5e05.npz",
              "SHENGJI_PV_BELIEF_SHA256": BELIEF_SHA}
EXACT_VDEF_ENV = {"SHENGJI_PV_EXACT_LEAD_ENDGAME": "1", "SHENGJI_PV_EXACT_DEEP_CARDS": "7",
                  "SHENGJI_PV_EXACT_FOLLOW": "1", "SHENGJI_PV_EXACT_FOLLOW_SOLVER": "compact-level",
                  "SHENGJI_PV_EXACT_FOLLOW_MAX_CARDS": "7",
                  "SHENGJI_PV_EXACT_FOLLOW_MAX_NODES": "50000000",
                  "SHENGJI_PV_VALUE_DECLARE_EVERY_FIRST": "1"}
V86_NAME = ("pv-search-491ee4bf-w64-k8-div-rc-whl-whd-bw-tb-la-dtr-vd-r38f35977-bury-hybrid-bwv-"
            "1c0559db4938")
COMBO_NAME = ("pv-search-491ee4bf-w64-k8-div-rc-whl-whd-bw-tb-ele-la-dtr-vd-vdef-ed7-xf7-"
              "xfcompactlevel-r73993d62-bury-hybrid-bwv-cf77a93949b0")
LOG_KEYS = {"belief_log", "belief_seed", "belief_snapshot", "belief_entropy_bits",
            "belief_top_mass", "belief_hidden_copies", "belief_refusals", "belief_log_error",
            "belief_proposal", "belief_declarations", "belief_receiver_exclusions"}
#: wall-clock fields: the only record values two identical runs may differ in
CLOCK_SUFFIXES = ("seconds", "secs", "_ms")
#: real decisions per arm in the differential (the bar is 200)
MIN_DECISIONS = 200


# ------------------------------------------------------------------ snapshot

def test_snapshot_round_trip_and_summary():
    rng = np.random.default_rng(0)
    P = rng.dirichlet(np.ones(4), size=bn.N_CARDS)
    P[[3, 17, 40]] = 0.0
    snap = bn.encode_snapshot(P)
    assert snap["v"] == bn.SNAPSHOT_VERSION and len(snap["rows"]) == 14
    back = bn.decode_snapshot(json.loads(json.dumps(snap)))
    assert np.abs(back - P).max() <= 0.5 / bn.SNAPSHOT_SCALE + 1e-12
    assert not back[[3, 17, 40]].any()
    n_c = np.full(bn.N_CARDS, 2)
    n_c[[3, 17, 40]] = 0
    n_c[5] = 1
    s = bn.snapshot_summary(P, n_c)
    live = P.sum(-1) > 0
    w = n_c[live]
    ent = -(P[live] * np.log2(P[live])).sum(-1)
    assert s["belief_hidden_copies"] == int(w.sum())
    assert s["belief_entropy_bits"] == round(float((w * ent).sum() / w.sum()), 4)
    assert s["belief_top_mass"] == round(float((w * P[live].max(-1)).sum() / w.sum()), 4)
    assert bn.snapshot_summary(np.zeros((54, 4)), np.zeros(54))["belief_hidden_copies"] == 0
    with pytest.raises(bn.BeliefNumpyError):
        bn.decode_snapshot({**snap, "v": 2})
    with pytest.raises(bn.BeliefNumpyError):
        bn.decode_snapshot({**snap, "rows": "f" * 14})


# ------------------------------------------------------------------ flag and names

@pytest.mark.parametrize("raw,want", [(None, True), ("", True), ("1", True), ("0", False)])
def test_flag_values(raw, want):
    env = {} if raw is None else {"SHENGJI_PV_BELIEF_LOG": raw}
    assert pv.belief_log_enabled(env) is want


@pytest.mark.parametrize("bad", ["2", "true", "yes", " 1"])
def test_flag_refuses_anything_else(bad):
    with pytest.raises(pv.PVSearchPolicyError, match="must be 0 or 1"):
        pv.pv_env_recipe({**RELEASE45_ENV, "SHENGJI_PV_BELIEF_LOG": bad})


def test_names_do_not_read_the_flag(monkeypatch):
    import shengji.ai.cwv_policy as cwv
    monkeypatch.setattr(cwv, "checkpoint_id", lambda path: PRODUCTION_SHA[:8])
    monkeypatch.setattr(pv, "file_sha256",
                        lambda path: BELIEF_SHA if "s17long" in str(path) else PRODUCTION_SHA)
    arms = {RELEASE45_NAME: RELEASE45_ENV, V86_NAME: {**RELEASE45_ENV, **BELIEF_ENV},
            COMBO_NAME: {**RELEASE45_ENV, **BELIEF_ENV, **EXACT_VDEF_ENV}}
    for name, env in arms.items():
        for flag in (None, "0", "1"):
            e = dict(env) if flag is None else {**env, "SHENGJI_PV_BELIEF_LOG": flag}
            assert list(pv.pv_registry_entries(**pv.pv_env_recipe(e))) == [name]
            recipe = pv.pv_env_recipe(e)
            assert "belief_log" not in recipe


# ------------------------------------------------------------------ real decisions

@pytest.fixture(scope="module")
def belief_package(tmp_path_factory):
    """The S17 package when ``SHENGJI_PV_BELIEF_PACKAGE_PATH`` names it (sha
    pinned), else a seeded random-weight package of the same runtime (NumPy
    only: the draw, the log and the replay do not depend on what was learnt)."""
    real = os.environ.get("SHENGJI_PV_BELIEF_PACKAGE_PATH")
    if real:
        return {"path": real, "sha256": BELIEF_SHA}
    rng = np.random.default_rng(11)
    config = {"d": 16, "heads": 2, "enc_layers": 1, "xattn_layers": 1, "x_hidden": 16,
              "card_self_attn": True}
    shapes = bn.expected_shapes(config, **bn.DIMS)
    # the 1-D weights are the layer norms' gains
    weights = {k: (np.ones(s) if k.endswith(".weight") and len(s) == 1
                   else rng.normal(0.0, 0.2, s)).astype(np.float32) for k, s in shapes.items()}
    path = tmp_path_factory.mktemp("belief-log") / "random.npz"
    sha = bn.save_package(path, config, weights, {"temperature": 1.0})
    return {"path": str(path), "sha256": sha}


def served_env(package_path, belief):
    # the release-45 base (production without release 46's combo lines) plus the
    # belief proposal: the exact stages and the declaration gate are not under test
    env = without_combo(tomllib.loads((SERVER.parent / "fly.toml").read_text())["env"])
    env = {k: v for k, v in env.items() if k.startswith("SHENGJI_PV_")}
    # no serving budget: a wall-clock fallback would make the two arms differ
    # for a reason that is not the flag
    env.pop("SHENGJI_PV_SERVING_BUDGET_SECONDS")
    env.update(SHENGJI_PV_CKPT=str(package_path), SHENGJI_PV_WORLD_HISTORY_LEGAL="1",
               SHENGJI_PV_WORLD_HISTORY_DRAW="1", SHENGJI_PV_BELIEF_WORLDS="1",
               SHENGJI_PV_BELIEF_CKPT=belief["path"], SHENGJI_PV_BELIEF_SHA256=belief["sha256"])
    return env


def logged_round(game_seed):
    """A heuristic setup at its first play, with the room-log setup events."""
    h = HeuristicBot()
    rnd = Game(random.Random(game_seed)).start_round()
    events = [{"e": "round_start", "round": game_seed, "deck": list(rnd.deck),
               "trump_rank": rnd.trump_rank, "banker": rnd.banker, "players": []}]
    while rnd.phase == "deal":
        seat, _, _ = rnd.deal_next()
        cards = h.decide_declare(rnd, seat)
        if cards:
            rnd.declare(seat, cards)
            events.append({"e": "declare", "round": game_seed, "seat": seat, "cards": cards})
    for seat in range(4):
        cards = h.decide_declare(rnd, seat, final=True)
        if cards:
            rnd.declare(seat, cards)
            events.append({"e": "declare", "round": game_seed, "seat": seat, "cards": cards})
    rnd.finalize_declare()
    bury = h.decide_bury(rnd, rnd.banker)
    rnd.bury(rnd.banker, bury)
    events += [{"e": "trump", "round": game_seed, "banker": rnd.banker},
               {"e": "bury", "round": game_seed, "seat": rnd.banker, "cards": list(bury)}]
    return rnd, events


def engine_cards(rnd, seat):
    trick = rnd.trick if rnd.trick is not None and rnd.trick.plays else rnd.history[-1]
    return next(list(p.cards) for p in trick.plays if p.seat == seat)


def play_rounds(env, flag, n_decisions):
    """One bot in all four seats over heuristic setups until ``n_decisions``
    plays: per decision its state, action, record and the worlds it drew."""
    os.environ["SHENGJI_PV_BELIEF_LOG"] = flag
    try:
        entries = pv.pv_registry_entries(**pv.pv_env_recipe(env))
        name, = entries
        bot = entries[name](seed=7)
    finally:
        os.environ.pop("SHENGJI_PV_BELIEF_LOG")
    drawn = []
    original = bot._worlds

    def capture(rnd, seat, check_budget=None):
        worlds, attempts = original(rnd, seat, check_budget)
        drawn.append(copy.deepcopy(worlds))
        return worlds, attempts
    bot._worlds = capture
    out, logs, game_seed = [], [], 0
    while len(out) < n_decisions:
        rnd, events = logged_round(2000 + game_seed)
        while rnd.phase == "play":
            seat = rnd.turn
            before = copy.deepcopy(rnd)
            del drawn[:]
            cards = bot.decide_play(rnd, seat)
            record = copy.deepcopy(bot.last_decision_record)
            rnd.play(seat, cards)
            event = {"e": "play", "round": 2000 + game_seed, "seat": seat,
                     "cards": engine_cards(rnd, seat), "bot": True, "decision": record}
            if event["cards"] != list(cards):
                event["attempted_cards"] = list(cards)
            events.append(event)
            out.append({"rnd": before, "seat": seat, "cards": list(cards), "record": record,
                        "worlds": list(drawn)})
        logs.append(events)
        game_seed += 1
    return bot, out, logs


@pytest.fixture(scope="module")
def arms(pinned_production_package, belief_package):
    env = served_env(pinned_production_package, belief_package)
    off_bot, off, _ = play_rounds(env, "0", MIN_DECISIONS)
    on_bot, on, logs = play_rounds(env, "1", MIN_DECISIONS)
    return {"off_bot": off_bot, "off": off, "on_bot": on_bot, "on": on, "logs": logs,
            "package": belief_package}


def _clock(key):
    return key.endswith(CLOCK_SUFFIXES)


def test_flag_changes_no_decision_draw_or_record_value(arms):
    off, on = arms["off"], arms["on"]
    assert len(off) == len(on) >= MIN_DECISIONS
    assert not arms["off_bot"].belief_log and arms["on_bot"].belief_log
    assert arms["off_bot"].policy_name == arms["on_bot"].policy_name
    assert arms["off_bot"].sampler.rng.getstate() == arms["on_bot"].sampler.rng.getstate()
    searched = 0
    for a, b in zip(off, on):
        assert a["cards"] == b["cards"]
        assert a["worlds"] == b["worlds"]
        ra, rb = a["record"], b["record"]
        if ra is None:
            assert rb is None
            continue
        searched += 1
        assert not set(ra) & LOG_KEYS
        assert set(rb) - set(ra) <= LOG_KEYS and "belief_log" in rb
        for key in ra:
            if not _clock(key):
                assert ra[key] == rb[key], key
        json.dumps(rb, allow_nan=False)
    assert searched >= MIN_DECISIONS * 0.9


def test_every_logged_draw_regenerates_exactly(arms):
    model = bn.load_belief_numpy(arms["package"]["path"], arms["package"]["sha256"])
    replayed = 0
    for d in arms["on"]:
        rec = d["record"]
        if rec is None or rec.get("schema") != pv.RECORD_SCHEMA:
            continue
        assert rec["belief_fallback"] == 0 and "belief_seed" in rec
        assert isinstance(rec["belief_seed"], int) and 0 <= rec["belief_seed"] < 2 ** 63
        propose, worlds, stats, fill = belief_debug.regenerate(
            model, copy.deepcopy(d["rnd"]), d["seat"], rec, rec["worlds"])
        assert bn.encode_snapshot(propose.P) == rec["belief_snapshot"]
        assert int(propose.drawn) == rec["belief_proposed"]
        assert stats["history_rejections"] == rec["history_rejections"]
        if fill == 0:
            assert [worlds] == d["worlds"]
            replayed += 1
    assert replayed >= MIN_DECISIONS * 0.9


def test_draw_fidelity_counts_duplicate_copies_and_hidden_kitty():
    from types import SimpleNamespace
    from shengji.rl.encode import CARD_INDEX

    ace, king = CARD_INDEX["SA"], CARD_INDEX["SK"]
    truth = np.zeros((54, 4), dtype=int)
    truth[ace] = [1, 1, 0, 0]
    truth[king, 3] = 1
    projected = np.zeros_like(truth, dtype=float)
    projected[ace] = [0.5, 0.25, 0, 0.25]
    projected[king] = [0, 0.5, 0, 0.5]
    inp = {"K": np.zeros_like(truth), "M": projected > 0,
           "n_c": truth.sum(1), "sizes": truth.sum(0)}
    inp["K"][CARD_INDEX["H2"], 2] = 1
    world = ([[], ["SA"], ["SK"], ["H2"]], ["SA"])
    got = belief_debug.draw_fidelity(SimpleNamespace(inp=inp, P=projected, Q=projected), [world], 0, truth)
    assert got == pytest.approx({"hidden_copies": 3, "worlds": 1,
                                 "model_true_mass": 1.25 / 3,
                                 "projected_true_mass": 1.25 / 3, "delivered_true_mass": 0.5 / 3,
                                 "projected_minus_delivered": 0.25, "copy_weighted_tv": 1 / 3})


def test_last_card_fidelity_uses_delivered_worlds_and_preserves_the_plain_order():
    from types import SimpleNamespace
    from shengji.rl.encode import CARD_INDEX

    ace, king = CARD_INDEX["SA"], CARD_INDEX["SK"]
    truth = np.zeros((54, 4), dtype=int)
    truth[ace, 0] = truth[king, 1] = 1
    projected = np.zeros_like(truth, dtype=float)
    projected[[ace, king], :2] = [[0.625, 0.375], [0.375, 0.625]]
    inp = {"K": np.zeros_like(truth), "M": projected > 0,
           "n_c": truth.sum(1), "sizes": truth.sum(0)}
    proposal = SimpleNamespace(inp=inp, P=projected, Q=projected, M=inp["M"])
    clean = ([[], ["SA"], ["SK"], []], [])
    rejected = ([[], ["SK"], ["SA"], []], [])
    seed = 9
    raw = belief_debug.draw_fidelity(proposal, [clean, rejected], 0, truth, seed=seed)
    delivered = belief_debug.draw_fidelity(proposal, [clean, clean], 0, truth, seed=seed)
    card_types = sorted((ace, king))
    last = card_types[np.random.default_rng(seed).permutation(2)[-1]]
    assert delivered["delivered_last_card"] == {
        "card": belief_debug._code(last), "unknown_copies": 1, "feasible_holders": 2,
        "first_unknown_copies": 1, "first_feasible_holders": 2, "tv": 0.375,
    }
    biased = belief_debug.draw_fidelity(proposal, [rejected, rejected], 0, truth, seed=seed)
    assert biased["delivered_last_card"]["tv"] == 0.625
    assert raw["delivered_last_card"]["tv"] == 0.125
    assert raw["delivered_last_card"]["card"] == delivered["delivered_last_card"]["card"]


def test_debug_tool_on_a_room_log(arms, tmp_path, capsys):
    path = tmp_path / "ROOM.jsonl"
    path.write_text("".join(json.dumps(e) + "\n" for events in arms["logs"] for e in events))
    listed = list(belief_debug.room_log_decisions(path))
    on = [d for d in arms["on"] if d["record"] is not None]
    assert len(listed) == len(on)
    model = bn.load_belief_numpy(arms["package"]["path"], arms["package"]["sha256"])
    for (round_no, ply, rnd, seat, rec), d in list(zip(listed, on))[:: max(1, len(on) // 12)]:
        assert seat == d["seat"] and rec == d["record"]
        result = belief_debug.report(rnd, seat, rec, model=model)
        assert result["snapshot_diff"] == 0
        assert result["checks"] == {
            k: (True if k in rec else None) for k in belief_debug.REPLAY_CHECKS}
        if result["fill"] == 0:
            assert [result["worlds"]] == d["worlds"]
            fidelity = result["draw_fidelity"]
            if result["truth"]["copies"]:
                assert fidelity["worlds"] == rec["worlds"]
                assert fidelity["hidden_copies"] == result["truth"]["copies"]
                last = fidelity["delivered_last_card"]
                assert 0 <= last["tv"] <= 1
                assert last["unknown_copies"] in (1, 2)
                assert 1 <= last["feasible_holders"] <= 4
                assert abs(fidelity["projected_minus_delivered"]) <= fidelity["copy_weighted_tv"] + 1e-6
        assert 0.0 < result["truth"]["true_mass"] <= 1.0
    assert belief_debug.main(["--log", str(path), "--list"]) == 0
    round_no, ply = listed[5][:2]
    assert belief_debug.main(["--log", str(path), "--round", str(round_no), "--ply", str(ply),
                              "--belief-package", arms["package"]["path"]]) == 0
    out = capsys.readouterr().out
    assert "regenerated: snapshot max diff 0/255" in out and "p(true receiver)" in out


def test_trajectory_carries_the_fields(arms):
    from shengji.harvest.trajectory import pv_fields_from_record
    rec = next(d["record"] for d in arms["on"]
               if d["record"] and d["record"].get("schema") == pv.RECORD_SCHEMA)
    ballot = [list(a) for a in rec["admitted"]]
    _, _, av = pv_fields_from_record(rec, ballot)
    from shengji.harvest.trajectory import BELIEF_REPLAY_COUNTERS
    assert av["belief"] == {k: v for k, v in rec.items()
                            if k.startswith("belief_") or k in BELIEF_REPLAY_COUNTERS}
    assert {"history_rejections", "history_fallback_worlds"} <= set(av["belief"])
    assert {"belief_seed", "belief_snapshot", "belief_proposed"} <= set(av["belief"])
    bare = {k: v for k, v in rec.items() if not k.startswith("belief_")}
    assert "belief" not in pv_fields_from_record(bare, ballot)[2]


@pytest.mark.parametrize("declarations", [False, True])
def test_shard_replays_base_draw_when_exact_lead_prices_a_subset(tmp_path, belief_package,
                                                                declarations):
    from shengji.harvest.rebuild import setup_from_round
    from shengji.harvest.trajectory import pv_fields_from_record

    rnd, events = logged_round(2000)
    setup = setup_from_round(rnd)
    setup["declarations"] = [e for e in events if e["e"] == "declare"]
    assert len(setup["declarations"]) == 1
    model = bn.load_belief_numpy(belief_package["path"], belief_package["sha256"])
    fields = {"belief_seed": 31, "worlds": 4}
    options = {"belief_declarations": 1} if declarations else {}
    proposal, expected, _, fill = belief_debug.regenerate(model, rnd, rnd.turn, {**fields, **options}, 4)
    assert fill == 0
    log = bn.log_fields(proposal)
    assert log.get("belief_declarations") == options.get("belief_declarations")
    ballot = [[rnd.hands[rnd.turn][0]]]
    rec = dict(fields, **log, belief_proposed=proposal.drawn, history_fill_worlds=0, admitted=ballot, admitted_indices=[0],
               selected_index=0, played=ballot[0], value_means=[0.5],
               exact_lead_status="complete", exact_lead_subset_worlds=1)
    allocation, _, values = pv_fields_from_record(rec, ballot)
    assert values["worlds"] == 1
    shard = tmp_path / "row.jsonl"
    shard.write_text(json.dumps(dict(decision_kind="play", seat=rnd.turn, deck=rnd.deck,
                                     setup=setup, plays_prefix=[], allocation=allocation,
                                     action_values=values)) + "\n")
    restored, seat, replay = belief_debug.shard_decision(shard, 0)
    result = belief_debug.report(restored, seat, replay, model=model)
    assert result["worlds"] == expected
    assert result["draw_fidelity"]["worlds"] == 4
    serving_only = json.loads(shard.read_text())
    serving_only["action_values"] = None
    serving_only["allocation"]["serving_decision"] = rec
    assert belief_debug.shard_fields(serving_only) == rec
    assert belief_debug.report(restored, seat, belief_debug.shard_fields(serving_only),
                               model=model)["draw_fidelity"] == result["draw_fidelity"]
    mismatched = {**replay, "belief_proposed": proposal.drawn + 1}
    assert belief_debug.report(restored, seat, mismatched, model=model)["draw_fidelity"] is None
    assert result["checks"]["belief_proposed"] is True
    row = json.loads(shard.read_text())
    del row["allocation"]
    shard.write_text(json.dumps(row) + "\n")
    with pytest.raises(belief_debug.BeliefDebugError, match="base belief draw width"):
        belief_debug.shard_decision(shard, 0)
    del row["action_values"]["exact_search"]
    row["action_values"]["worlds"] = 4
    shard.write_text(json.dumps(row) + "\n")
    assert belief_debug.shard_decision(shard, 0)[2]["worlds"] == 4


def overcall_with_refused_twin():
    rnd, events = logged_round(2002)
    prefix = [{"seat": seat, "cards": cards} for seat, cards in (
        (2, ["C4"]), (3, ["C9"]), (0, ["C5"]), (1, ["CK"]), (1, ["H2", "D4"]),
    )]
    assert rnd.declarations[0]["seat"] == 3 and rnd.declarations[0]["cards"] == ["H2"]
    assert rnd.declaration["cards"] == ["D2", "D2"]
    for play in prefix:
        rnd.play(play["seat"], play["cards"])
        event = {"e": "play", "round": 2002, "seat": play["seat"],
                 "cards": engine_cards(rnd, play["seat"])}
        if event["cards"] != play["cards"]:
            event["attempted_cards"] = play["cards"]
        events.append(event)
    assert rnd.turn == 2
    assert rnd.notice["forced"] == ["D4"]
    assert rnd.hands[1].count("H2") == rnd.hands[3].count("H2") == 1
    return rnd, events, prefix


@pytest.mark.parametrize("draw", ["plain", "capacity", "faithful"])
@pytest.mark.parametrize("declarations", [False, True])
def test_shard_replays_the_served_proposal(draw, declarations, belief_package, tmp_path,
                                          monkeypatch, capsys):
    from shengji.harvest.rebuild import setup_from_round
    from shengji.harvest.trajectory import pv_fields_from_record
    from shengji.rl.encode import CARD_INDEX
    from test_world_history_legal import served

    rnd, events, prefix = overcall_with_refused_twin()
    seat = rnd.turn
    model = bn.load_belief_numpy(belief_package["path"], belief_package["sha256"])
    bot = served(worlds=4, world_history_legal=True, world_history_draw=True,
                 belief_worlds=True, belief_sha256=belief_package["sha256"],
                 belief_capacity=draw == "capacity", belief_faithful=draw == "faithful",
                 refusal_constraints=True,
                 **({"belief_declarations": True} if declarations else {}))
    bot.belief_model = model
    bot.belief_log = True
    bot.policy_name = pv.pv_policy_name(bot.config.checkpoint_sha256[:8], bot.config)
    drawn = []
    model_inputs = []
    original = bot._worlds
    marginals = model.marginals

    def capture(rnd, seat, check_budget=None):
        worlds, attempts = original(rnd, seat, check_budget)
        drawn.append(copy.deepcopy(worlds))
        return worlds, attempts

    def capture_inputs(inp):
        model_inputs.append(inp)
        return marginals(inp)

    monkeypatch.setattr(bot, "_worlds", capture)
    monkeypatch.setattr(model, "marginals", capture_inputs)
    bot.decide_play(rnd, seat)
    rec = bot.last_decision_record
    assert rec["schema"] == pv.RECORD_SCHEMA and rec["belief_fallback"] == 0
    assert rec["belief_refusals"] == [[1, ["H2", "D4"], ["D4"], 1]]
    expected, = drawn
    inp, = model_inputs
    code = CARD_INDEX["H2"]
    assert inp["K"][code].tolist() == [int(declarations), 0, 1, 0]
    assert inp["n_c"][code] == int(not declarations)
    assert inp["sizes"].tolist() == [24 - int(declarations), 24, 22, 0]
    assert bool(inp["M"][code].any()) is not declarations
    assert bool(bn.decode_snapshot(rec["belief_snapshot"])[code].any()) is not declarations
    if declarations:
        assert all(hands[1].count("H2") == hands[3].count("H2") == 1 for hands, _ in expected)

    allocation, _, values = pv_fields_from_record(rec, rec["admitted"])
    setup = setup_from_round(rnd)
    setup["declarations"] = [e for e in events if e["e"] == "declare"]
    shard = tmp_path / "row.jsonl"
    row = dict(decision_kind="play", seat=seat, deck=rnd.deck, setup=setup, plays_prefix=prefix,
               allocation=allocation, action_values=values)
    shard.write_text(json.dumps(row) + "\n")
    restored, seat, fields = belief_debug.shard_decision(shard, 0)
    result = belief_debug.report(restored, seat, fields, model=model)
    assert result["snapshot_diff"] == result["fill"] == 0
    assert result["checks"] == {
        k: (True if k in fields else None) for k in belief_debug.REPLAY_CHECKS}
    assert result["worlds"] == expected
    assert result["truth"]["copies"] == fields["belief_hidden_copies"] == 70 - int(declarations)

    path = tmp_path / "ROOM.jsonl"
    events.append({"e": "play", "round": 2002, "seat": seat, "cards": rec["played"],
                   "bot": True, "decision": rec})
    path.write_text("".join(json.dumps(e) + "\n" for e in events))
    capsys.readouterr()
    assert belief_debug.main(["--log", str(path), "--list"]) == 0
    truth = result["truth"]
    assert f"p(truth) {truth['true_mass']} xent {truth['cross_entropy_bits']}" in capsys.readouterr().out

    assert fields.get("belief_declarations") == (1 if declarations else None)
    assert fields.get("belief_proposal") == {"plain": None, "capacity": bn.PROPOSAL_CAPACITY,
                                             "faithful": bn.PROPOSAL_FAITHFUL}[draw]
    values["belief"].pop("belief_proposal", None)
    row["policy"] = rec["policy"]
    shard.write_text(json.dumps(row) + "\n")
    restored, seat, legacy = belief_debug.shard_decision(shard, 0)
    assert belief_debug.report(restored, seat, legacy, model=model)["worlds"] == expected

    with pytest.raises(belief_debug.BeliefDebugError, match="unknown belief proposal"):
        belief_debug.report(restored, seat, {**legacy, "belief_proposal": "future-proposal"}, model=model)


def test_declaration_pins_survive_production_and_replay_fills(belief_package, monkeypatch):
    from shengji.ai import history_legality
    from shengji.ai.mcbot import MCBot
    from test_world_history_legal import served

    rnd, _, _ = overcall_with_refused_twin()
    seat = rnd.turn
    bot = served(worlds=4, world_history_legal=True, world_history_draw=True,
                 belief_worlds=True, belief_sha256=belief_package["sha256"],
                 belief_declarations=True, refusal_constraints=True)
    bot.belief_model = bn.load_belief_numpy(belief_package["path"], belief_package["sha256"])
    bot.belief_log = True
    monkeypatch.setattr(MCBot, "SAMPLE_ATTEMPT_FACTOR", 1)
    monkeypatch.setattr(history_legality, "refusal_consistent", lambda *args: False)

    produced, _ = bot._worlds(rnd, seat)
    fields = bot._last_sampling
    assert fields["belief_fallback"] == 0
    assert fields["history_fill_worlds"] == len(produced) == 4
    proposal, regenerated, stats, fill = belief_debug.regenerate(bot.belief_model, rnd, seat, fields, 4)
    assert fill == len(regenerated) == 4
    assert belief_debug.replay_checks(fields, proposal, stats)["history_fill_worlds"] is True
    assert belief_debug.report(rnd, seat, {**fields, "worlds": 4}, model=bot.belief_model)["draw_fidelity"] is None
    for hands, _ in produced + regenerated:
        assert hands[1].count("H2") == hands[3].count("H2") == 1


def test_a_failing_log_keeps_the_draw(belief_package, monkeypatch):
    from test_world_history_legal import fixture, served
    _, now, seat = fixture()
    model = bn.load_belief_numpy(belief_package["path"], belief_package["sha256"])

    def bot(flag):
        b = served(seed=7, world_history_legal=True, world_history_draw=True, belief_worlds=True,
                   belief_sha256=belief_package["sha256"])
        b.belief_model = model
        b.belief_log = flag
        return b
    quiet = bot(False)
    reference, _ = quiet._worlds(copy.deepcopy(now), seat)
    monkeypatch.setattr(bn, "log_fields",
                        lambda proposal: (_ for _ in ()).throw(RuntimeError("boom")))
    noisy = bot(True)
    worlds, _ = noisy._worlds(copy.deepcopy(now), seat)
    assert worlds == reference
    assert noisy.sampler.rng.getstate() == quiet.sampler.rng.getstate()
    stats = noisy._last_sampling
    assert stats["belief_fallback"] == 0 and stats["belief_log_error"] == "RuntimeError"
    assert "belief_seed" in stats and "belief_snapshot" not in stats


def test_xray_shows_the_summary_only(arms):
    from shengji.api.debug_play import play_analysis
    d = next(d for d in arms["on"]
             if d["record"] and d["record"].get("schema") == pv.RECORD_SCHEMA)
    bot = copy.copy(arms["on_bot"])
    bot.last_decision_record = d["record"]
    _, info = play_analysis(bot, d["cards"], is_attacker=True, elapsed=0.1)
    block = info["stages"]["belief"]
    # the per-decision draw totals ride along where the record carries them
    assert set(block) - {"belief_fallback_all_draws", "belief_fallback_any"} == {
        "belief_fallback", "belief_proposed", "belief_ms",
        "belief_entropy_bits", "belief_top_mass", "belief_hidden_copies"}
    assert "belief_seed" not in json.dumps(info) and "belief_snapshot" not in json.dumps(info)


@pytest.mark.parametrize("fill_first_draw", [False, True])
def test_trajectory_shard_to_report(pinned_production_package, belief_package, tmp_path,
                                    monkeypatch, capsys, fill_first_draw):
    """The data-gen store end to end: the trajectory generator on the served
    belief recipe (serving budgets off: a data teacher has none) writes shard
    rows; for every searched row the shard report rebuilds the state,
    regenerates the draw from the logged seed and reproduces every logged
    counter (none absent), including rows whose history test rejected worlds."""
    from shengji.ai.registry import REGISTRY, register_pv_search_policies
    from shengji.harvest import trajectory
    from test_harvest_trajectory import _seed_windows
    if fill_first_draw:
        from shengji.ai import history_legality
        sample = history_legality.sample_worlds_history_legal

        def fill_first(bot, rnd, *args, **kwargs):
            if not rnd.history and (rnd.trick is None or not rnd.trick.plays):
                kwargs["propose"] = lambda *_: None
            return sample(bot, rnd, *args, **kwargs)

        monkeypatch.setattr(pv, "sample_worlds_history_legal", fill_first)
        monkeypatch.setattr(history_legality, "sample_worlds_history_legal", fill_first)

    env = served_env(pinned_production_package, belief_package)
    env.pop("SHENGJI_PV_BURY_SERVING_BUDGET_SECONDS")
    for key in [k for k in os.environ if k.startswith("SHENGJI_PV_")]:
        monkeypatch.delenv(key)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    names = register_pv_search_policies(**pv.pv_env_recipe())
    try:
        out = tmp_path / "run"
        trajectory.generate(rounds=2, seed0=4_310_000, out_dir=out, workers=1, policy=names[0],
                            merge=False, resume=False, seed_windows=_seed_windows(out),
                            explore_rate=0.0, explore_k=0)
    finally:
        for n in names:
            REGISTRY.pop(n, None)
    model = bn.load_belief_numpy(belief_package["path"], belief_package["sha256"])
    reports = rejected = 0
    for shard in sorted((out / "shards").glob("cluster-*.jsonl")):
        for line, raw in enumerate(shard.read_text().splitlines()):
            row = json.loads(raw)
            belief = (row.get("action_values") or {}).get("belief")
            if row["decision_kind"] != "play" or not belief:
                continue
            rnd, seat, fields = belief_debug.shard_decision(shard, line)
            assert fields["worlds"] == row["action_values"]["worlds"] == 64
            result = belief_debug.report(rnd, seat, fields, model=model)
            assert result["snapshot_diff"] == 0
            assert result["checks"] == {
                k: (True if k in fields else None) for k in belief_debug.REPLAY_CHECKS}
            rejected += fields["history_rejections"] > 0
            reports += 1
    assert reports >= 50 and rejected >= 5

    from shengji.train.data import deal_key
    monkeypatch.syspath_prepend(str(SERVER / "scripts"))
    import belief_fidelity_deal as fidelity

    records = [json.loads(line) for line in shard.read_text().splitlines()]
    plays = [r for r in records if r["decision_kind"] == "play"]
    seed, key = plays[0]["round_seed"], deal_key(plays[0]["deck"])
    cohort = {"belief_sha256": model.package_sha256, "source": {"excluded_timing_seed": seed + 1},
              "deals": [{"seed": seed, "deal_key": key, "rows": len(plays)}]}
    cohort_file = tmp_path / "cohort.json"
    cohort_file.write_text(json.dumps(cohort))
    import hashlib
    import sys
    args = ["belief_fidelity_deal", "--shard", str(shard), "--belief-package", str(belief_package["path"]),
            "--cohort", str(cohort_file), "--policy", names[0], "--shard-sha256"]
    monkeypatch.setattr(sys, "argv", [*args, "0" * 64])
    with pytest.raises(ValueError, match="sealed member"):
        fidelity.main()
    monkeypatch.setattr(sys, "argv", [*args, hashlib.sha256(shard.read_bytes()).hexdigest()])
    capsys.readouterr()
    fidelity.main()
    result = json.loads(capsys.readouterr().out)
    filled = result["coverage"].get("unverified_replay", 0)
    if fill_first_draw:
        assert filled == 2 and result["decision_mean"] is None
        monkeypatch.setattr(sys, "argv", [*sys.argv, "--fill-free"])
        fidelity.main()
        result = json.loads(capsys.readouterr().out)
        assert result["population"] == fidelity.FILL_FREE_POPULATION
        assert result["coverage"]["excluded_filled_draw"] == filled
        assert not result["coverage"].get("unverified_replay")
    else:
        assert not filled
    assert result["coverage"]["scored"] == reports - filled
    assert sum(result["coverage"].values()) == len(plays)
    assert result["decision_mean"] is not None
    assert abs(result["decision_mean"]["projected_minus_delivered"]) <= result["decision_mean"]["copy_weighted_tv"] + 1e-6

    with pytest.raises(ValueError, match="play identity"):
        fidelity.score_deal([plays[0], *plays[:-1]], cohort, model, names[0])
    with pytest.raises(ValueError, match="research cohort"):
        fidelity.score_deal(plays[:-1], cohort, model, names[0])
    with pytest.raises(ValueError, match="research cohort"):
        fidelity.score_deal(plays, {**cohort, "source": {"excluded_timing_seed": seed}}, model, names[0])
    # A searched decision without its snapshot contributes to coverage only.
    target = next(r for r in plays
                  if (belief := (r.get("action_values") or {}).get("belief"))
                  and bool(belief["history_fill_worlds"]) == fill_first_draw)
    import base64
    belief = target["action_values"]["belief"]
    snapshot = belief["belief_snapshot"]
    payload = bytearray(base64.b64decode(snapshot["p"]))
    payload[0] ^= 1
    snapshot["p"] = base64.b64encode(payload).decode()
    damaged = fidelity.score_deal(plays, cohort, model, names[0], fill_free=fill_first_draw)
    assert damaged["decision_mean"] is None
    assert damaged["unverified_decisions"] == [{
        "source_ref": target["source_ref"], "requested": 64, "delivered": 64,
        "fill": 64 if fill_first_draw else 0,
        "snapshot_matches": False, "different_counters": [], "missing_required_counters": [],
        "different_cells": 1, "max_quantized_difference": 1,
    }]
    if fill_first_draw:
        payload[0] ^= 1
        snapshot["p"] = base64.b64encode(payload).decode()
        del belief["history_fill_worlds"]
        incomplete = fidelity.score_deal(plays, cohort, model, names[0], fill_free=True)
        assert incomplete["decision_mean"] is None
        assert incomplete["unverified_decisions"][0]["missing_required_counters"] == ["history_fill_worlds"]
    del target["action_values"]["belief"]["belief_snapshot"]
    incomplete = fidelity.score_deal(plays, cohort, model, names[0], fill_free=fill_first_draw)
    assert incomplete["coverage"]["missing_replay"] == 1 and incomplete["decision_mean"] is None


def test_fidelity_cohort_uses_every_deal_and_weights_decisions(monkeypatch):
    monkeypatch.syspath_prepend(str(SERVER / "scripts"))
    from belief_fidelity_deal import summarize

    deals = [{"seed": 1, "deal_key": "a", "rows": 3}, {"seed": 2, "deal_key": "b", "rows": 7}]
    cohort = {"deals": deals, "source": {"excluded_timing_seed": 0}, "belief_sha256": "package"}
    reports = [{**d, "policy": "test", "belief_sha256": "package",
                "coverage": {"scored": d["rows"]}, "decision_mean": {
                    "projected_true_mass": 0.5 + gap, "delivered_true_mass": 0.5,
                    "projected_minus_delivered": gap}} for d, gap in zip(deals, (-0.1, 0.2))]
    result = summarize(reversed(reports), cohort, "test")
    assert result["paired_gap"]["decision_mean"] == pytest.approx(0.11)
    assert result["paired_gap"]["deal_bootstrap_95"] == pytest.approx([-0.1, 0.2])
    assert not result["paired_gap"]["build_bar_pass"]
    with pytest.raises(ValueError, match="missing deal"):
        summarize(reports[:1], cohort, "test")
    with pytest.raises(ValueError, match="differs from cohort"):
        summarize([reports[0]] * 2, cohort, "test")
    reports[0].update(coverage={"scored": 2, "missing_replay": 1}, decision_mean=None)
    assert summarize(reports, cohort, "test")["paired_gap"] is None


@pytest.mark.parametrize(("filled", "representative"), [(1, True), (2, False)])
def test_fill_free_gate_uses_verified_base_draw_share(monkeypatch, filled, representative):
    monkeypatch.syspath_prepend(str(SERVER / "scripts"))
    from belief_fidelity_deal import FILL_FREE_POPULATION, summarize

    deals = [{"seed": 1, "deal_key": "a", "rows": 100},
             {"seed": 2, "deal_key": "b", "rows": 100}]
    cohort = {"deals": deals, "source": {"excluded_timing_seed": None}, "belief_sha256": "package"}
    reports = [{**deal, "policy": "test", "belief_sha256": "package",
                "population": FILL_FREE_POPULATION,
                "coverage": {"scored": 20 - n, "excluded_filled_draw": n,
                             "no_hidden_copies": 5, "forced_without_draw": 75},
                "decision_mean": {"projected_true_mass": 0.52, "delivered_true_mass": 0.50,
                                  "projected_minus_delivered": 0.02}}
               for deal, n in zip(deals, (filled, 0))]
    with pytest.raises(ValueError, match="differs from cohort"):
        summarize(reports, cohort, "test")
    with pytest.raises(ValueError, match="missing deal"):
        summarize(reports[:1], cohort, "test", fill_free=True)
    result = summarize(reports, cohort, "test", fill_free=True)
    assert result["fill"] == {"filled_draws": filled, "verified_base_draws": 50,
                              "share_of_base_draws": filled / 50,
                              "share_of_plays": filled / 200,
                              "representative": representative}
    assert result["paired_gap"]["decision_mean"] == pytest.approx(0.02)
    assert result["paired_gap"]["build_bar_pass"] is representative
    reports[0]["coverage"]["excluded_filled_draw"] -= 1
    reports[0]["coverage"]["unverified_replay"] = 1
    reports[0]["decision_mean"] = None
    incomplete = summarize(reports, cohort, "test", fill_free=True)
    assert incomplete["fill"]["share_of_base_draws"] is None
    assert incomplete["paired_gap"] is None


@pytest.mark.parametrize("throw_checks", [False, True])
def test_debug_replay_applies_logged_throw_checks(monkeypatch, throw_checks):
    import r50_flag_positions as positions
    from test_world_history_throws import dj_pair_world

    rnd = positions.replay("ADKY3", 11, 1)
    seat = 1
    bad = dj_pair_world(rnd)
    from shengji.ai import history_legality
    monkeypatch.setattr(history_legality, "follow_events", lambda *args: [])

    class Proposal:
        def __init__(self, *args, **kwargs):
            self.drawn = 0

        def __call__(self, *args):
            self.drawn += 1
            hands = bad if self.drawn == 1 else rnd.hands
            return {s: hands[s] for s in range(4) if s != seat}, rnd.buried

    monkeypatch.setattr(bn, "BeliefProposal", Proposal)
    fields = {"belief_seed": 17}
    if throw_checks:
        fields["history_throw_events"] = 1
    proposal, worlds, stats, fill = belief_debug.regenerate(None, rnd, seat, fields, 1)
    assert proposal.drawn == (2 if throw_checks else 1)
    assert stats.get("history_throw_rejections", 0) == int(throw_checks)
    assert [sorted(h) for h in worlds[0][0]] == [
        sorted(h) for h in (rnd.hands if throw_checks else bad)]
    assert fill == 0


@pytest.mark.parametrize("conditioning", ["refused-single", "accepted-pair", "no-effect"])
def test_shard_replays_conditioned_faithful_draw(conditioning, monkeypatch):
    from r50_flag_positions import replay
    from shengji.ai.memory import Memory
    from shengji.harvest.trajectory import pv_fields_from_record
    from shengji.rl.encode import CARD_INDEX
    from test_pv_belief_faithful import _single_refusal_position
    from test_world_history_legal import served

    if conditioning == "refused-single":
        rnd, refusal = _single_refusal_position()
        refusals, excluded, seed = [refusal], [CARD_INDEX["H8"], 3], 2104506048815957486
    elif conditioning == "accepted-pair":
        rnd = replay("SDUS2", 4, 3)
        refusals, excluded, seed = [], [CARD_INDEX["SK"], 2], 7562344
    else:
        rnd = replay("ADKY3", 11, 2)
        refusals, excluded, seed = [], None, 11
    seat = rnd.turn

    class Belief:
        def marginals(self, inp):
            probs = inp["M"].astype(float)
            return probs / np.maximum(probs.sum(axis=1, keepdims=True), 1)

    bot = served(worlds=8, world_history_legal=True, world_history_draw=True,
                 world_history_throws=conditioning != "refused-single", belief_worlds=True,
                 belief_sha256=BELIEF_SHA, belief_faithful=True, history_valid_fill=True)
    bot.belief_model = Belief()
    bot.belief_log = True
    monkeypatch.setattr(bot.sampler.rng, "getrandbits", lambda bits: seed)
    worlds, _, stats = bot._belief_worlds(rnd, seat, Memory(rnd, seat), refusals, None)
    assert stats["belief_fallback"] == stats["history_fill_worlds"] == 0
    rec = {**stats, "admitted": [["SA"]], "admitted_indices": [0],
           "selected_index": 0, "played": ["SA"], "value_means": [0.0], "worlds": len(worlds)}
    _, _, values = pv_fields_from_record(rec, rec["admitted"])
    row = json.loads(json.dumps({"action_values": values}))
    fields = belief_debug.shard_fields(row)
    if excluded is not None:
        assert excluded in fields["belief_receiver_exclusions"]
    else:
        assert fields["belief_receiver_exclusions"] == []
    result = belief_debug.report(rnd, seat, fields, model=bot.belief_model)
    assert result["worlds"] == worlds
    assert result["snapshot_diff"] == result["fill"] == 0
    assert result["draw_fidelity"]["worlds"] == len(worlds)
    legacy = dict(fields)
    del legacy["belief_receiver_exclusions"]
    if excluded is not None:
        with pytest.raises(belief_debug.BeliefDebugError, match="missing receiver exclusions"):
            belief_debug.regenerate(bot.belief_model, rnd, seat, legacy, len(worlds))
    else:
        assert belief_debug.regenerate(bot.belief_model, rnd, seat, legacy, len(worlds))[1] == worlds

    if conditioning == "refused-single":
        for invalid in (None, [[-1, 0]], [[bn.N_CARDS, 0]], [[0, bn.N_RECV]],
                        [[True, 0]], [excluded, excluded], [[excluded[0], 0]]):
            with pytest.raises(belief_debug.BeliefDebugError, match="receiver exclusion"):
                belief_debug.regenerate(bot.belief_model, rnd, seat,
                                        {**fields, "belief_receiver_exclusions": invalid}, len(worlds))
        with pytest.raises(belief_debug.BeliefDebugError, match="excludes the true deal"):
            belief_debug.regenerate(bot.belief_model, rnd, seat,
                                    {**fields, "belief_receiver_exclusions": [[excluded[0], 2]]},
                                    len(worlds))


def test_debug_fill_accounting_includes_every_rejection():
    from types import SimpleNamespace

    stats = {"history_rejections": 2, "refusal_rejections": 3,
             "history_throw_rejections": 4, "history_cap_rejected": 5}
    assert belief_debug.accepted_from_proposal(SimpleNamespace(drawn=20), stats) == 6
    fields = {"history_throw_rejections": 4, "history_cap_rejected": 5}
    checks = belief_debug.replay_checks(fields, SimpleNamespace(drawn=20), stats)
    assert checks["history_throw_rejections"] is True
    assert checks["history_cap_rejected"] is True
    assert checks["belief_proposed"] is None


def test_trajectory_keeps_history_replay_options():
    from shengji.harvest.trajectory import pv_fields_from_record

    counters = {"history_throw_events": 1, "history_throw_rejections": 2,
                "history_cap_rejected": 3, "history_unchecked_worlds": 4,
                "history_fill_worlds": 5}
    rec = {"belief_seed": 17, "belief_proposed": 64, **counters}
    full = {**rec, "admitted": [["SA"]], "admitted_indices": [0],
            "selected_index": 0, "played": ["SA"], "value_means": [0.0], "worlds": 64}
    _, _, values = pv_fields_from_record(full, [["SA"]])
    assert values["belief"] == rec


def test_missing_belief_model_keeps_overcalled_card_in_fallback_worlds():
    from test_world_history_legal import served

    rnd, _, _ = overcall_with_refused_twin()
    bot = served(worlds=8, world_history_legal=True, world_history_draw=True,
                 belief_worlds=True, belief_sha256=BELIEF_SHA,
                 belief_declarations=True, refusal_constraints=True)
    bot.belief_model = None
    worlds, _ = bot._worlds(rnd, rnd.turn)
    assert bot._last_sampling["belief_fallback"] == 1
    assert len(worlds) == 8
    assert all("H2" in hands[3] for hands, _ in worlds)
