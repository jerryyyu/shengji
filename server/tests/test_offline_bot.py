"""The app's offline bot entry (``web/ios/pybot/offline_bot.py``) decides as the server does.

The offline page asks the embedded bot for each bot-seat decision with a
request that rebuilds the round (deck, trump rank, starting banker, committed
actions).  ``bridge_harness`` runs seeded solo games through the real
``ws_endpoint`` and records, for every room-bot decision, that request and the
server bot's cards.  A fresh ``offline_bot`` session with a bot seeded like the
room bot, fed the requests in order, must choose the same cards every time:
the replayed round, the bot's carried-over state (its RNG and public-notice
ledger) and the copy-then-commit of each turn all match the server's.

MCBot stands in for the served bot here: it is seeded and stateful, so a lost
or extra RNG draw shows as a different choice.  With
``SHENGJI_OFFLINE_BOT_PAYLOAD`` set to a built payload directory
(``web/ios/pybot/build_payload.sh``) the served bot itself is checked too, on
fly.toml's own environment, where a choice may differ only where a wall-clock
limit fired.

The Standard level is checked the same way against a casual room whose Bots
are Standard (``bot_level`` "standard", built by the server's own
``make_relaxed_bot``): MCBot stands in for the served bot it wraps, and the
S136 scorer package plays the cards (``SHENGJI_RELAXED_SF_PACKAGE_PATH``, or
the built payload's copy).  Every choice must match, the near-best softmax
draws included.  Beginner (``bot_level`` "beginner", the server's
``make_beginner_bot``: the same package at wider noise) is checked the same
way.
"""

import copy
import gzip
import json
import os
import sys
from pathlib import Path

import pytest

PYBOT = Path(__file__).resolve().parents[2] / "web" / "ios" / "pybot"
sys.path.insert(0, str(PYBOT))
import belief_bundle  # noqa: E402
import bridge_harness  # noqa: E402
import gen_bridge_fixtures  # noqa: E402
import offline_bot  # noqa: E402
from shengji.ai.registry import make_bot  # noqa: E402
from shengji.eval import served_config  # noqa: E402
from shengji.train import relaxed_play  # noqa: E402

FIXTURE = PYBOT.parents[2] / "web" / "src" / "offline" / "fixtures" / gen_bridge_fixtures.FIXTURE
BOT_SEED = 7
GAMES = [(41_000 + g, {"startLevel": "A" if g == 2 else None, "throws": g == 1}) for g in range(3)]


def _sf_package() -> Path | None:
    """The S136 scorer package, from its CI variable or a built payload."""
    value = os.environ.get("SHENGJI_RELAXED_SF_PACKAGE_PATH")
    if not value and os.environ.get("SHENGJI_OFFLINE_BOT_PAYLOAD"):
        value = offline_bot.standard_package(os.environ["SHENGJI_OFFLINE_BOT_PAYLOAD"])
    return Path(value) if value and Path(value).exists() else None


needs_sf = pytest.mark.skipif(_sf_package() is None,
                              reason="needs the S136 scorer package (SHENGJI_RELAXED_SF_PACKAGE_PATH "
                                     "or SHENGJI_OFFLINE_BOT_PAYLOAD)")


def _standard(served, seed=BOT_SEED):
    bot, error = offline_bot.standard_bot(served, str(_sf_package()), seed)
    assert error is None and isinstance(bot, relaxed_play.RelaxedBot)
    return bot


def _beginner(served, seed=BOT_SEED):
    bot, error = offline_bot.beginner_bot(served, str(_sf_package()), seed)
    assert error is None and isinstance(bot, relaxed_play.RelaxedBot)
    assert bot.tau == relaxed_play.BEGINNER_TAU and bot.delta == relaxed_play.BEGINNER_DELTA
    return bot


def _ask(req: dict, token: str) -> dict:
    return json.loads(offline_bot.decide(json.dumps({**req, "token": token})))


def _settle(token: str, accepted: bool) -> dict:
    return json.loads(offline_bot.settle(token, accepted))


def _replay(records, bot):
    """Every recorded decision asked and committed in order, as the server committed it."""
    offline_bot.start_session(bot)
    out = []
    for i, r in enumerate(records):
        out.append(_ask(r["request"], f"t{i}")["cards"])
        assert _settle(f"t{i}", True)["adopted"]
    return out


@pytest.fixture(scope="module")
def mc_games():
    return [bridge_harness.record_session(seed, 2, config, lambda: make_bot("mc", seed=BOT_SEED))[0]
            for seed, config in GAMES]


def test_offline_session_chooses_what_the_server_bot_chose(mc_games):
    kinds = {}
    for records in mc_games:
        assert [r["cards"] for r in records] == _replay(records, make_bot("mc", seed=BOT_SEED))
        for r in records:
            kinds[r["request"]["kind"]] = kinds.get(r["request"]["kind"], 0) + 1
    assert kinds["play"] >= 300 and kinds["bury"] >= 3 and kinds["declare"] >= 300
    # bot seats only: the driver's human seat never reaches the room bot
    assert all(r["request"]["seat"] != 0 for g in mc_games for r in g)


def test_recording_preserves_a_bound_value_site_on_the_turn_copy():
    from copy import deepcopy
    from types import MethodType, SimpleNamespace

    def choose(self, rnd, seat):
        self.chosen = seat
        return list(rnd.deck[:8])

    class Bot:
        def decide_declare(self, *args):
            return None

        def decide_play(self, rnd, seat):
            return [rnd.deck[seat]]

    def delegate(self, rnd, seat):
        return type(self).decide_play(self, rnd, seat)

    bot = Bot()
    bot.decide_play = MethodType(delegate, bot)
    bot.decide_bury = MethodType(choose, bot)
    records = []
    snapshot = deepcopy(bridge_harness.recording_bot(bot, records))
    rnd = SimpleNamespace(_actlog=[["finalize"]], deck=["C2", "D2", "H2", "S2"] * 2,
                          trump_rank="2", first_round=True)
    assert snapshot.decide_bury(rnd, 1) == rnd.deck
    assert snapshot.chosen == 1 and not hasattr(bot, "chosen")
    assert snapshot.decide_play(rnd, 1) == ["D2"]
    assert [(r["request"]["kind"], r["cards"]) for r in records] == [("bury", rnd.deck), ("play", ["D2"])]


def test_a_differently_seeded_bot_is_told_apart(mc_games):
    records = mc_games[0]
    got = _replay(records, make_bot("mc", seed=BOT_SEED + 1))
    assert sum(a != r["cards"] for a, r in zip(got, records)) > 0


def test_replay_is_incremental_and_rebuilds_on_a_different_round(mc_games):
    records = [r for r in mc_games[0] if r["request"]["kind"] == "play"]
    offline_bot.start_session(make_bot("mc", seed=BOT_SEED))
    first, later = records[0]["request"], records[5]["request"]
    _ask(first, "a")
    cached = offline_bot._STATE["replay"]["round"]
    _ask(later, "b")
    assert offline_bot._STATE["replay"]["round"] is cached
    # a log that does not extend the cached one is replayed from the deal
    _ask(first, "c")
    assert offline_bot._STATE["replay"]["round"] is not cached
    rnd = offline_bot._STATE["replay"]["round"]
    assert rnd.turn == first["seat"] and rnd.phase == "play"


def test_failed_public_observation_keeps_committed_plays(mc_games, monkeypatch, caplog):
    from shengji.engine.legal import IllegalPlay

    requests = [r["request"] for r in mc_games[0] if r["request"]["kind"] == "play"][:4]
    bot = make_bot("mc", seed=BOT_SEED)
    expected = _replay([{"request": req} for req in requests], copy.deepcopy(bot))
    seen = []

    def observe(self, rnd):
        seen.append(rnd)
        raise RuntimeError("private diagnostic")

    monkeypatch.setattr(type(bot), "observe_public", observe, raising=False)
    offline_bot.start_session(bot)
    for i, req in enumerate(requests):
        verdicts = [[str(i - 1), True]] if i else []
        assert _ask({**req, "settle": verdicts}, str(i))["cards"] == expected[i]
    assert len(seen) == sum(entry[0] == "play" for entry in requests[-1]["log"]) > 0
    assert all(rnd is offline_bot._STATE["replay"]["round"] for rnd in seen)
    assert "observe_public" in caplog.text and "private diagnostic" not in caplog.text

    last = requests[-1]
    wrong_turn = ["play", (last["seat"] + 1) % 4, ["S2"]]
    with pytest.raises(IllegalPlay, match="Not your turn"):
        _ask({**last, "log": [*last["log"], wrong_turn]}, "invalid")
    assert "replay" not in offline_bot._STATE


def test_a_request_for_a_seat_not_on_turn_is_refused(mc_games):
    req = copy.deepcopy(next(r["request"] for r in mc_games[0] if r["request"]["kind"] == "play"))
    req["seat"] = (req["seat"] + 1) % 4
    offline_bot.start_session(make_bot("mc", seed=BOT_SEED))
    with pytest.raises(offline_bot.RequestError):
        _ask(req, "x")
    bad = copy.deepcopy(req)
    bad["deck"] = bad["deck"][:-1] + ["S2"]
    with pytest.raises(offline_bot.RequestError):
        _ask(bad, "y")
    with pytest.raises(offline_bot.RequestError):
        offline_bot.decide(json.dumps(req))  # no token


def test_a_dropped_decision_leaves_the_bot_as_the_server_left_it(mc_games):
    """Every decision is first asked under a token the page drops (a late,
    refused or overtaken answer), then asked again and committed, with the
    verdicts carried on the next request as the page sends them.  The dropped
    searches draw from copies only, so every committed choice is still the
    server's."""
    records = mc_games[0]
    offline_bot.start_session(make_bot("mc", seed=BOT_SEED))
    got, verdicts = [], []
    for i, r in enumerate(records):
        _ask({**r["request"], "settle": verdicts}, f"late{i}")
        got.append(_ask({**r["request"], "settle": [[f"late{i}", False]]}, f"t{i}")["cards"])
        verdicts = [[f"t{i}", True]]
    assert got == [r["cards"] for r in records]


def test_the_dropped_copy_is_the_one_that_searched(mc_games):
    records = [r for r in mc_games[0] if r["request"]["kind"] == "play"]
    offline_bot.start_session(make_bot("mc", seed=BOT_SEED))
    bot = offline_bot._STATE["bot"]
    _ask(records[0]["request"], "late")
    assert offline_bot._STATE["bot"] is bot and set(offline_bot._STATE["pending"]) == {"late"}
    assert _settle("late", False) == {"token": "late", "adopted": False, "held": True}
    assert offline_bot._STATE["bot"] is bot and offline_bot._STATE["pending"] == {}


def test_an_unsettled_decision_is_dropped_once_the_log_moves_past_it(mc_games):
    records = [r for r in mc_games[0] if r["request"]["kind"] == "play"]
    offline_bot.start_session(make_bot("mc", seed=BOT_SEED))
    bot = offline_bot._STATE["bot"]
    _ask(records[0]["request"], "stale")
    _ask(records[1]["request"], "next")
    assert set(offline_bot._STATE["pending"]) == {"next"}
    # its verdict arrives too late to matter
    assert _settle("stale", True) == {"token": "stale", "adopted": False, "held": False}
    assert offline_bot._STATE["bot"] is bot
    assert _settle("next", True)["adopted"] and offline_bot._STATE["bot"] is not bot
    assert offline_bot._STATE["pending"] == {}


def test_committed_bridge_fixture_regenerates_identically():
    counter = FIXTURE.with_name(gen_bridge_fixtures.COUNTER_FIXTURE)
    assert gen_bridge_fixtures.counter_text() == counter.read_text(encoding="utf-8")
    text = gzip.decompress(FIXTURE.read_bytes()).decode("utf-8")
    header = json.loads(text.split("\n", 1)[0])
    assert header["format"] == gen_bridge_fixtures.FORMAT
    assert gen_bridge_fixtures.fixture_text(header["games"], header["rounds"], header["seed"]) == text


@pytest.mark.skipif(not os.environ.get("SHENGJI_OFFLINE_BOT_PAYLOAD"),
                    reason="needs a built payload with the release weights")
def test_served_bot_offline_matches_server(tmp_path):
    """The served bot under fly.toml's own limits.  Its search stops at wall-clock
    limits (serving budgets, the greedy-finish deadline, the exact-lead cap), so
    two runs of one path can differ where a limit fires; every differing choice
    must have a limit firing on one side or the other."""
    make = bridge_harness.served_bot_factory(os.environ["SHENGJI_OFFLINE_BOT_PAYLOAD"], str(tmp_path),
                                             seed=13)
    seed, config = GAMES[0]
    records, _ = bridge_harness.record_session(seed, 1, config, make)
    offline_bot.start_session(make(), level="advanced")
    unexplained = []
    for i, r in enumerate(records):
        out = _ask({**r["request"], "level": "advanced"}, f"t{i}")
        _settle(f"t{i}", True)
        clock = {k: out[k] for k in ("fallback", "exact_lead", "leaf_deadline") if k in out}
        if out["cards"] != r["cards"] and not clock and not r["clock"]:
            unexplained.append((r["request"]["kind"], out["cards"], r["cards"]))
    assert len(records) > 100 and unexplained == []


def test_replayed_commit_does_not_replace_a_later_pending_copy(mc_games):
    records = [r for r in mc_games[0] if r["request"]["kind"] == "play"]
    offline_bot.start_session(make_bot("mc", seed=BOT_SEED))
    _ask(records[0]["request"], "accepted")
    committed = offline_bot._STATE["pending"]["accepted"]["bot"]
    _ask({**records[1]["request"], "settle": [["accepted", True]]}, "lost-response")
    assert offline_bot._STATE["bot"] is committed
    # The transport cannot tell whether the request reached Python.
    _ask({**records[1]["request"], "settle": [["accepted", True], ["lost-response", False]]}, "next")
    assert offline_bot._STATE["bot"] is committed
    pending = offline_bot._STATE["pending"]["next"]["bot"]
    assert not _settle("accepted", True)["adopted"]
    assert offline_bot._STATE["pending"]["next"]["bot"] is pending
    assert _settle("next", True)["adopted"]
    assert offline_bot._STATE["bot"] is pending


def test_the_offline_levels_are_the_servers():
    from shengji.api import matchmaking, server
    assert set(offline_bot.LEVELS) == set(matchmaking.BOT_LEVELS)
    assert offline_bot.DEFAULT_LEVEL == matchmaking.CASUAL_BOT_LEVEL == "standard"
    assert Path(server.RELAXED_SF_PACKAGE).name == relaxed_play.CASUAL_PACKAGE
    assert server.RELAXED_SF_SHA256 == relaxed_play.CASUAL_SHA256
    assert server.RELAXED_BOT == relaxed_play.casual_suffix()
    assert server.BEGINNER_BOT == relaxed_play.casual_suffix(
        tau=relaxed_play.BEGINNER_TAU, delta=relaxed_play.BEGINNER_DELTA)
    # the payload bundles the package, pinned like the release weights
    manifest = (PYBOT / "MANIFEST.sha256").read_text().split("\n")
    assert f"{relaxed_play.CASUAL_SHA256}  {relaxed_play.CASUAL_PACKAGE}" in manifest


def test_the_manifest_pins_the_weights_the_served_release_loads():
    """MANIFEST.sha256 pins every weight file of the release fly.toml names at
    that release's own sha256, and no other release weight, so the payload bundles the
    served release's packages and drops a replaced release's."""
    env = belief_bundle.served_settings(PYBOT.parents[2] / "fly.toml", PYBOT.parents[2] / "server/releases")
    assert env == served_config.fly_env()
    served = {}
    for key, value in env.items():
        if key.endswith("_CKPT") and value.startswith(offline_bot.MODEL_PREFIX):
            served[Path(value).name] = env.get(key[:-len("_CKPT")] + "_SHA256")
    assert all(served.values())
    pinned = dict(reversed(line.split("  ", 1)) for line in
                  (PYBOT / "MANIFEST.sha256").read_text().splitlines() if line.endswith(".npz"))
    pinned.pop(relaxed_play.CASUAL_PACKAGE)
    assert pinned == served


def test_a_missing_scorer_package_plays_the_served_bot_as_the_server_does(tmp_path):
    served = make_bot("mc", seed=BOT_SEED)
    bot, error = offline_bot.standard_bot(served, str(tmp_path / relaxed_play.CASUAL_PACKAGE), BOT_SEED)
    assert bot is served and error
    bot, error = offline_bot.beginner_bot(served, str(tmp_path / relaxed_play.CASUAL_PACKAGE), BOT_SEED)
    assert bot is served and error


@pytest.fixture(scope="module")
def mc_standard_games():
    package = str(_sf_package())
    return [bridge_harness.record_session(seed, 2, config, lambda: make_bot("mc", seed=BOT_SEED),
                                          standard=(package, BOT_SEED))[0]
            for seed, config in GAMES]


def _replay_level(records, bots, level):
    offline_bot.start_sessions(bots)
    out = []
    for i, r in enumerate(records):
        out.append(_ask({**r["request"], "level": level}, f"t{i}")["cards"])
        assert _settle(f"t{i}", True)["adopted"]
    return out


@needs_sf
def test_standard_offline_chooses_what_a_standard_room_chose(mc_standard_games):
    """Both levels in the session, as ``init`` builds them; Standard decides."""
    kinds, n = {}, 0
    for records in mc_standard_games:
        served = make_bot("mc", seed=BOT_SEED)
        bots = {"advanced": make_bot("mc", seed=BOT_SEED), "standard": _standard(served)}
        got = _replay_level(records, bots, "standard")
        assert got == [r["cards"] for r in records]
        for r in records:
            kinds[r["request"]["kind"]] = kinds.get(r["request"]["kind"], 0) + 1
        n += len(records)
    assert n >= 600 and kinds["play"] >= 300 and kinds["bury"] >= 3 and kinds["declare"] >= 200


@pytest.fixture(scope="module")
def mc_beginner_games():
    package = str(_sf_package())
    return [bridge_harness.record_session(seed, 2, config, lambda: make_bot("mc", seed=BOT_SEED),
                                          standard=(package, BOT_SEED), level="beginner")[0]
            for seed, config in GAMES]


@needs_sf
def test_beginner_offline_chooses_what_a_beginner_room_chose(mc_beginner_games, mc_standard_games):
    """Every level in the session, as ``init`` builds them; Beginner decides,
    and its cards are not Standard's."""
    n = 0
    for records in mc_beginner_games:
        bots = {"advanced": make_bot("mc", seed=BOT_SEED),
                "standard": _standard(make_bot("mc", seed=BOT_SEED)),
                "beginner": _beginner(make_bot("mc", seed=BOT_SEED))}
        got = _replay_level(records, bots, "beginner")
        assert got == [r["cards"] for r in records]
        n += len(records)
    assert n >= 600
    records = mc_beginner_games[0]
    plays = [i for i, r in enumerate(records) if r["request"]["kind"] == "play"]
    as_standard = _replay_level(records, {"standard": _standard(make_bot("mc", seed=BOT_SEED))}, "standard")
    assert sum(as_standard[i] != records[i]["cards"] for i in plays) > 0


@needs_sf
def test_a_request_without_a_level_plays_standard(mc_standard_games):
    records = mc_standard_games[0]
    offline_bot.start_sessions({"advanced": make_bot("mc", seed=BOT_SEED),
                                "standard": _standard(make_bot("mc", seed=BOT_SEED))})
    got = []
    for i, r in enumerate(records):
        out = _ask(r["request"], f"t{i}")
        assert out["level"] == "standard"
        got.append(out["cards"])
        _settle(f"t{i}", True)
    assert got == [r["cards"] for r in records]


@needs_sf
def test_standard_is_told_apart_from_advanced_and_from_another_seed(mc_standard_games):
    records = mc_standard_games[0]
    plays = [i for i, r in enumerate(records) if r["request"]["kind"] == "play"]
    advanced = _replay_level(records, {"advanced": make_bot("mc", seed=BOT_SEED)}, "advanced")
    assert sum(advanced[i] != records[i]["cards"] for i in plays) > 0
    # the softmax's own stream: the same served bot, the scorer seeded differently
    reseeded = _replay_level(records, {"standard": _standard(make_bot("mc", seed=BOT_SEED), BOT_SEED + 1)},
                             "standard")
    assert sum(reseeded[i] != records[i]["cards"] for i in plays) > 0


def test_one_table_asks_two_levels_in_turn(mc_games):
    """A person's partner plays Advanced beside opponents at the table's level: each level's
    session replays the cards the other chose, and answers every turn of its own seats."""
    offline_bot.start_sessions({level: make_bot("mc", seed=BOT_SEED) for level in ("advanced", "standard")})
    answered, verdicts = set(), []
    for i, record in enumerate(mc_games[0]):
        level = "advanced" if record["request"]["seat"] == 2 else "standard"
        out = _ask({**record["request"], "level": level, "settle": verdicts}, f"m{i}")
        assert out["level"] == level and (out["cards"] or out["kind"] == "declare")
        verdicts = [[f"m{i}", out["cards"] == record["cards"]]]
        answered.add((level, out["kind"]))
    assert {("advanced", "play"), ("standard", "play")} <= answered


@needs_sf
def test_the_levels_keep_separate_sessions(mc_standard_games, mc_games):
    """Interleaved tables at both levels: each level's bot sees only its own
    decisions, and a verdict reaches the level that holds its token."""
    std, adv = mc_standard_games[0], mc_games[0]
    offline_bot.start_sessions({"advanced": make_bot("mc", seed=BOT_SEED),
                                "standard": _standard(make_bot("mc", seed=BOT_SEED))})
    got_std, got_adv, verdicts = [], [], []
    for i in range(max(len(std), len(adv))):
        for level, records, got in (("standard", std, got_std), ("advanced", adv, got_adv)):
            if i < len(records):
                token = f"{level[0]}{i}"
                got.append(_ask({**records[i]["request"], "level": level, "settle": verdicts}, token)["cards"])
                verdicts = [[token, True]]
    assert got_std == [r["cards"] for r in std]
    assert got_adv == [r["cards"] for r in adv]
    with pytest.raises(offline_bot.RequestError):
        _ask({**std[0]["request"], "level": "expert"}, "x")
    offline_bot.start_session(make_bot("mc", seed=BOT_SEED), level="advanced")
    with pytest.raises(offline_bot.RequestError):
        _ask(std[0]["request"], "y")  # Standard, which this session has no bot for


@pytest.mark.skipif(not os.environ.get("SHENGJI_OFFLINE_BOT_PAYLOAD"),
                    reason="needs a built payload with the release weights")
def test_served_standard_offline_matches_a_standard_room(tmp_path):
    """Standard on release weights, through ``init``: the served bot declares
    and buries under its wall-clock limits (a differing declare or bury must
    show a limit firing), and the scorer plays every card exactly."""
    payload = os.environ["SHENGJI_OFFLINE_BOT_PAYLOAD"]
    make = bridge_harness.served_bot_factory(payload, str(tmp_path / "rec"), seed=13)
    package = offline_bot.standard_package(payload)
    records = []
    for seed, config in GAMES:
        records.append(bridge_harness.record_session(seed, 1, config, make, standard=(package, 13))[0])
    ident = json.loads(offline_bot.init(payload, str(tmp_path / "out"), 13))
    assert ident["matches_fly_toml"] and ident["standard_error"] is None
    assert ident["levels"]["standard"] == f"{ident['bot']}-{relaxed_play.casual_suffix()}"
    unexplained, plays = [], 0
    for g, game in enumerate(records):
        if g:
            ident = json.loads(offline_bot.init(payload, str(tmp_path / "out"), 13))
        for i, r in enumerate(game):
            out = _ask({**r["request"], "level": "standard"}, f"g{g}t{i}")
            _settle(f"g{g}t{i}", True)
            kind = r["request"]["kind"]
            plays += kind == "play"
            clock = {k: out[k] for k in ("fallback", "exact_lead", "leaf_deadline") if k in out}
            if out["cards"] != r["cards"] and (kind == "play" or (not clock and not r["clock"])):
                unexplained.append((g, i, kind, out["cards"], r["cards"]))
    assert sum(len(g) for g in records) >= 200 and plays >= 100 and unexplained == []


@pytest.mark.skipif(not os.environ.get("SHENGJI_OFFLINE_BOT_PAYLOAD"),
                    reason="needs a built payload with the release weights")
def test_served_beginner_offline_matches_a_beginner_room(tmp_path):
    """Beginner on release weights, through ``init``, as Standard is checked
    above: the scorer plays every card exactly."""
    payload = os.environ["SHENGJI_OFFLINE_BOT_PAYLOAD"]
    make = bridge_harness.served_bot_factory(payload, str(tmp_path / "rec"), seed=13)
    package = offline_bot.standard_package(payload)
    records = []
    for seed, config in GAMES:
        records.append(bridge_harness.record_session(seed, 1, config, make, standard=(package, 13),
                                                     level="beginner")[0])
    ident = json.loads(offline_bot.init(payload, str(tmp_path / "out"), 13))
    assert ident["matches_fly_toml"] and ident["beginner_error"] is None
    assert ident["levels"]["beginner"] == f"{ident['bot']}-{relaxed_play.casual_suffix(tau=3.0, delta=8.0)}"
    unexplained, plays = [], 0
    for g, game in enumerate(records):
        if g:
            ident = json.loads(offline_bot.init(payload, str(tmp_path / "out"), 13))
        for i, r in enumerate(game):
            out = _ask({**r["request"], "level": "beginner"}, f"g{g}t{i}")
            _settle(f"g{g}t{i}", True)
            kind = r["request"]["kind"]
            plays += kind == "play"
            clock = {k: out[k] for k in ("fallback", "exact_lead", "leaf_deadline") if k in out}
            if out["cards"] != r["cards"] and (kind == "play" or (not clock and not r["clock"])):
                unexplained.append((g, i, kind, out["cards"], r["cards"]))
    assert sum(len(g) for g in records) >= 200 and plays >= 100 and unexplained == []


def test_packaged_belief_restores_original_bytes_only_during_boot(tmp_path):
    from hashlib import sha256

    import numpy as np
    from belief_bundle import BELIEF_KEY, SHARED_KEY, served_settings, sidecar, stage_models

    source, models, reused = (tmp_path / name for name in ("weights", "models", "reused"))
    for folder in (source, models, reused):
        folder.mkdir()
    weight = np.arange(4096, dtype=np.float32)
    np.savez(source / "belief.npz", **{"w:weight": weight}, metadata=np.array('{"temperature":1.018}'))
    np.savez(source / "shared.npz", **{"w:weight": weight}, metadata=np.array('{"temperature":1.002}'))
    (source / "casual.npz").write_bytes(b"scorer")
    original = (source / "belief.npz").read_bytes()
    pin = sha256(original).hexdigest()
    manifest = tmp_path / "MANIFEST.sha256"
    manifest.write_text("".join(f"{sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in source.iterdir()))
    fly = tmp_path / "fly.toml"
    fly.write_text(f'''[env]
{BELIEF_KEY} = "/data/models/belief.npz"
{SHARED_KEY} = "/data/models/shared.npz"
SHENGJI_PV_BELIEF_SHA256 = "{pin}"
''')
    settings = served_settings(fly, tmp_path)
    stage_models(settings, manifest, source, dest=models, casual="casual.npz")
    stage_models(settings, manifest, models, dest=reused, casual="casual.npz")
    belief = reused / "belief.npz"
    assert not belief.exists()
    assert sidecar(belief).stat().st_size < len(original)
    _, env = offline_bot.served_env(str(tmp_path), str(tmp_path / "out"))
    env = {**env, BELIEF_KEY: str(belief), SHARED_KEY: str(reused / "shared.npz")}
    with offline_bot.resolved_model_files(env) as resolved:
        restored = Path(resolved[BELIEF_KEY])
        assert restored.read_bytes() == original
        assert offline_bot.verify_weights(resolved)[belief.name] == pin
    assert not restored.exists()
    with pytest.raises(ValueError, match="release pin"), offline_bot.resolved_model_files(
            {**env, "SHENGJI_PV_BELIEF_SHA256": "0" * 64}):
        pytest.fail("wrong belief bytes reached the served loader")


@pytest.mark.skipif(not os.environ.get("SHENGJI_OFFLINE_NATIVE_PAYLOAD"),
                    reason="needs a staged app with the five host-native extensions")
@pytest.mark.parametrize("level", ["advanced", "standard"])
def test_packaged_decisions_match_live_room(tmp_path, level, monkeypatch):
    """Require exact cards on a release replay, including decisions with a clock flag."""
    import subprocess
    from collections import Counter

    from shengji.eval import served_config

    monkeypatch.delenv("SHENGJI_ALLOW_PURE", raising=False)
    app = Path(os.environ["SHENGJI_OFFLINE_NATIVE_PAYLOAD"]).resolve()
    config = PYBOT.parents[2] / "fly.toml"
    assert (app / "fly.toml").read_bytes() == config.read_bytes()
    releases = {path.name: path.read_bytes() for path in (PYBOT.parents[2] / "server/releases").glob("r*.json")}
    assert {path.name: path.read_bytes() for path in (app / "releases").iterdir()} == releases
    fly = served_config.fly_env(config)
    expected = fly["SHENGJI_BOT"]
    paths = {v: str(app / "models" / v.removeprefix("/data/models/"))
             for v in fly.values() if v.startswith("/data/models/")}
    reference = served_config.served_env(fly_toml=config, mappings=paths)
    reference.update(SHENGJI_DATA_DIR=str(tmp_path), SHENGJI_LOG_DIR=str(tmp_path / "logs"))
    assert offline_bot.served_env(str(app), str(tmp_path))[1] == reference
    for key in reference:
        monkeypatch.setenv(key, reference[key])
    make = bridge_harness.served_bot_factory(str(app), str(tmp_path / "room"), seed=13)
    standard = (offline_bot.standard_package(str(app)), 13) if level == "standard" else None
    seed, rules = GAMES[2 if level == "advanced" else 0]
    records, _ = bridge_harness.record_session(seed, 1, rules, make, standard=standard)
    requests = tmp_path / "requests.json"
    requests.write_text(json.dumps([{**r["request"], "level": level} for r in records]))
    output = tmp_path / "offline"
    subprocess.run([sys.executable, "-I", "-B", str(PYBOT / "replay_payload.py"),
                    str(app), str(output), str(requests)], check=True, timeout=300,
                   env={k: v for k, v in os.environ.items() if not k.startswith("SHENGJI_")})
    identity, decisions = json.loads((output / "replay.json").read_text())
    assert identity["levels"]["advanced"] == expected
    assert identity["levels"]["standard"] == f"{expected}-{relaxed_play.casual_suffix()}"
    assert identity["standard_error"] is None and identity["fast_engine"]
    assert set(identity["native_loaded"]) == set(offline_bot.NATIVE_MODULES)
    counts = Counter(r["request"]["kind"] for r in records)
    room_work = Counter(r["request"]["kind"] for r in records if r["worked"])
    app_work = Counter(d["kind"] for d in decisions if d["worked"])
    print(level, counts, room_work, app_work)
    for work in (room_work, app_work):
        assert work["bury"] and work["play"]
    assert counts["declare"] and counts["play"] and counts["bury"]
    for i, (room, phone) in enumerate(zip(records, decisions, strict=True)):
        assert (phone["kind"], phone["level"]) == (room["request"]["kind"], level)
        assert phone["cards"] == room["cards"], (i, room["clock"], phone)
        assert phone["worked"] == room["worked"], (i, room["clock"], phone)
