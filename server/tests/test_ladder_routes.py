"""The ladder API (``shengji.ladder.routes``) on a virtual clock: off by
default, anonymous registration and its limits, every error code of the
spec, the replay guard, the long-poll, admin pause, and games resumed at
startup."""
from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from contextlib import closing
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from shengji.ladder import TABLES, ratings, routes
from shengji.ladder.config import LadderSettings, load
from shengji.ladder.store import LadderStore
from shengji.ladder.watch import watch_round
from tests.ladder_routes_helpers import ADMIN, ONE_TABLE, Env, answer_until, check_summary, code
from tests.ladder_table_helpers import settle

# spec section 2: every error code the API may answer with
SPEC_CODES = {"bad_action", "bad_request", "unauthorized", "not_seated", "owner_required", "not_found",
              "stale_rev", "not_your_turn", "game_over", "body_too_large", "illegal_action", "rate_limited",
              "ladder_disabled", "ladder_paused"}


@pytest.fixture(autouse=True)
def _no_ladder_left():
    yield
    assert routes.LADDER is None and not TABLES


def run(tmp_path: Path, body, settings: LadderSettings | None = None) -> None:
    async def main() -> None:
        env = Env(tmp_path, **({"settings": settings} if settings is not None else {}))
        await env.start()
        try:
            await body(env)
        finally:
            await env.close()

    asyncio.run(main())


# ------------------------------------------------------------------- off
def test_off_by_default_every_route_answers_503_and_nothing_starts(tmp_path, monkeypatch):
    monkeypatch.setenv("SHENGJI_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("SHENGJI_LADDER", raising=False)
    assert load().enabled is False
    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        assert await routes.startup() is None
        yield

    app = FastAPI(lifespan=lifespan)
    routes.register_ladder(app)

    paths = [(m, r.path) for r in routes.router.routes for m in r.methods]
    assert len(paths) == 20
    with TestClient(app) as c:
        for method, path in paths:
            r = c.request(method, path.replace("{bot_id}", "b_1").replace("{game_id}", "g_1"),
                          headers={"authorization": "Bearer osj_x"})
            assert (r.status_code, code(r)) == (503, "ladder_disabled"), (method, path)
    assert routes.health() == {"enabled": False}
    assert not list(tmp_path.iterdir())


def test_settings_read_the_environment():
    s = load({"SHENGJI_LADDER": "1", "SHENGJI_LADDER_MAX_TABLES": "3", "SHENGJI_LADDER_HOUSE": "random, r56",
              "SHENGJI_LADDER_DEAL_CARD_S": "0.5", "SHENGJI_LADDER_ADMIN_TOKEN": "x",
              "SHENGJI_LADDER_MAX_MODEL_TABLES": "bad"})
    assert (s.enabled, s.max_tables, s.house, s.deal_card_s, s.admin_token, s.max_model_tables) == (
        True, 3, ("random", "r56"), 0.5, "x", 1)
    assert load({"SHENGJI_LADDER": "yes"}).enabled is False
    assert s.research == frozenset()
    assert load({"SHENGJI_LADDER_RESEARCH": " b_1, b_2,,"}).research == {"b_1", "b_2"}


def test_fly_toml_sets_no_ladder_key():
    fly = (Path(__file__).resolve().parents[2] / "fly.toml").read_text()
    assert "SHENGJI_LADDER" not in fly


# --------------------------------------------------------- registration
def test_registration_returns_the_key_once_and_stores_only_its_hash(tmp_path, caplog):
    async def body(env: Env) -> None:
        caplog.set_level(logging.DEBUG)
        r = await env.register("Alpha", "198.51.100.7")
        assert r.status_code == 201
        key = r.json()["api_key"]
        assert key.startswith("osj_") and r.json()["bot"] == {"id": env.ids["Alpha"], "name": "Alpha"}
        me = await env.call("GET", "/bots/me", bot="Alpha")
        assert me.status_code == 200 and me.json()["bot"]["name"] == "Alpha"
        assert "api_key" not in me.json() and key not in me.text
        assert key.encode() not in (env.tmp / "ladder.db").read_bytes()
        assert b"198.51.100" not in (env.tmp / "ladder.db").read_bytes()
        assert key not in caplog.text

        taken = await env.register("alpha", "203.0.113.1")
        assert (taken.status_code, code(taken), taken.json()["error"]["reason"]) == (400, "bad_request",
                                                                                     "name_taken")
        for n, bad in enumerate(("Random", "Big shit bot", "x", "-dash", "a" * 40)):
            r = await env.register(bad, f"10.0.{n}.1")
            assert (r.status_code, code(r)) == (400, "bad_request"), bad
        r = await env.call("POST", "/bots", ip="203.0.113.3", json={"name": "Desc", "description": 5})
        assert code(r) == "bad_request"

    run(tmp_path, body)


def test_served_entrypoint_preserves_transport_peer(monkeypatch):
    import uvicorn

    from shengji.api import server

    options = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kwargs: options.update(kwargs))
    server.main()
    assert options["proxy_headers"] is False
    assert options["host"] == "0.0.0.0"


def test_proxy_address_requires_one_valid_fly_stamp(monkeypatch):
    from starlette.requests import Request
    from starlette.websockets import WebSocket

    from shengji.api import accounts, server

    monkeypatch.setenv("FLY_APP_NAME", "shengji")
    peer = "192.0.2.5"
    for values, expected in [
        ([], peer), ([b""], peer), ([b"bad"], peer), ([b"fe80::1%lo"], peer),
        ([b"192.0.2.6", b"192.0.2.7"], peer), ([b"192.0.2.6, 192.0.2.7"], peer),
        ([b"::ffff:192.0.2.6"], "192.0.2.6"), ([b"2001:0db8::1"], "2001:db8::1"),
    ]:
        headers = [(b"fly-client-ip", v) for v in values] + [(b"x-forwarded-for", b"192.0.2.8")]
        scope = {"client": (peer, 1234), "headers": headers}
        assert accounts.client_ip(Request(dict(scope, type="http"))) == expected
        ws = WebSocket(dict(scope, type="websocket"), None, None)
        assert server._socket_ip(ws) == expected


def test_registration_uses_peer_off_fly_and_proxy_stamp_on_fly(tmp_path, monkeypatch):
    monkeypatch.delenv("FLY_APP_NAME", raising=False)

    async def body(env: Env) -> None:
        for i in range(4):
            result = await env.call("POST", "/bots", json={"name": f"Local{i}"},
                                    headers={"fly-client-ip": f"192.0.{i}.1"})
            assert result.status_code == (201 if i < 3 else 429)
        monkeypatch.setenv("FLY_APP_NAME", "shengji")
        result = await env.call("POST", "/bots", json={"name": "Remote"},
                                headers={"fly-client-ip": "192.0.2.7"})
        assert result.status_code == 201

    run(tmp_path, body)


def test_registration_is_limited_per_network_in_bursts_and_per_day(tmp_path):
    async def body(env: Env) -> None:
        # three a burst from one /24, whichever address in it
        for n, ip in enumerate(("192.0.2.1", "192.0.2.50", "192.0.2.99")):
            assert (await env.register(f"Net{n}", ip)).status_code == 201
        r = await env.register("Net3", "192.0.2.200")
        assert (r.status_code, code(r)) == (429, "rate_limited")
        assert 0 < int(r.headers["retry-after"]) <= 600
        # another /24 is not held back
        assert (await env.register("Other", "192.0.3.1")).status_code == 201
        # ten a day: after the burst windows, the eleventh is refused
        made = 3
        while made < 10:
            env.clock.t += 601
            for _ in range(min(3, 10 - made)):
                assert (await env.register(f"Net{made}", "192.0.2.7")).status_code == 201
                made += 1
        env.clock.t += 601
        r = await env.register("Net10", "192.0.2.7")
        assert (r.status_code, code(r)) == (429, "rate_limited") and r.headers["retry-after"]
        env.clock.t += 86400
        assert (await env.register("Net10", "192.0.2.7")).status_code == 201

    run(tmp_path, body)


def test_rotating_revokes_the_old_key_at_once_and_needs_the_bots_own(tmp_path):
    async def body(env: Env) -> None:
        await env.register("Rot", "198.51.100.1")
        await env.register("Other", "198.51.100.2")
        old = env.keys["Rot"]
        r = await env.call("POST", f"/bots/{env.ids['Other']}/rotate-key", bot="Rot")
        assert (r.status_code, code(r)) == (403, "owner_required")
        r = await env.call("POST", f"/bots/{env.ids['Rot']}/rotate-key", bot="Rot")
        assert r.status_code == 200 and r.json()["api_key"] != old
        env.keys["Rot"] = r.json()["api_key"]
        assert (await env.call("GET", "/bots/me", bot="Rot")).status_code == 200
        stale = await env.call("GET", "/bots/me", headers={"authorization": f"Bearer {old}"})
        assert (stale.status_code, code(stale)) == (401, "unauthorized")
        assert old not in stale.text

    run(tmp_path, body)


def test_failed_authentication_is_limited_per_address(tmp_path):
    async def body(env: Env) -> None:
        for _ in range(20):
            r = await env.call("GET", "/bots/me", ip="203.0.113.9", headers={"authorization": "Bearer osj_nope"})
            assert code(r) == "unauthorized"
        r = await env.call("GET", "/bots/me", ip="203.0.113.9", headers={"authorization": "Bearer osj_nope"})
        assert (r.status_code, code(r)) == (429, "rate_limited") and r.headers["retry-after"]
        assert code(await env.call("GET", "/bots/me", ip="203.0.113.10")) == "unauthorized"

    run(tmp_path, body)


# ------------------------------------------------------------- the codes
def test_every_error_code_of_the_spec(tmp_path):
    seen: set[str] = set()

    def got(r, status: int, want: str) -> None:
        assert (r.status_code, code(r)) == (status, want), r.text
        seen.add(want)

    async def body(env: Env) -> None:
        await env.queued("Ann", "198.51.100.1")
        await env.queued("Bob", "203.0.113.2")
        await env.register("Cat", "192.0.2.5")
        await env.ladder.mm.tick()
        table, seat = env.table_of("Ann")
        gid = table.game_id
        assert env.table_of("Bob")[0] is table

        got(await env.call("GET", f"/games/{gid}/view"), 401, "unauthorized")
        got(await env.call("GET", "/games/g_0000000000000000/view", bot="Ann"), 404, "not_found")
        got(await env.call("GET", f"/games/{gid}/view", bot="Cat", ip="192.0.2.5"), 403, "not_seated")
        got(await env.call("POST", f"/bots/{env.ids['Bob']}/rotate-key", bot="Ann"), 403, "owner_required")
        got(await env.call("GET", f"/games/{gid}/view?after_rev=x", bot="Ann"), 400, "bad_request")
        got(await env.call("POST", f"/games/{gid}/action", bot="Ann", content=b"{not json"), 400, "bad_request")
        got(await env.call("POST", f"/games/{gid}/action", bot="Ann", content=b"x" * 5000), 413, "body_too_large")
        got(await env.call("POST", f"/games/{gid}/action", bot="Ann", json={"rev": table.rev,
                                                                          "action": {"type": "jump"}}),
            400, "bad_action")
        got(await env.call("POST", f"/games/{gid}/action", bot="Ann",
                           json={"rev": table.rev, "action": {"type": "play", "cards": ["SA"]}}),
            409, "not_your_turn")

        # to A's first play
        await answer_until(env, table, lambda: (table.view(seat)["decision"] or {}).get("type") == "play",
                           hold=lambda s, v: s == seat and v["decision"]["type"] == "play")
        view = table.view(seat)
        # A hand holds 25 of the 50 distinct faces below, so one is always missing.
        faces = [s + r for s in "SHDC" for r in ("2", "3", "4", "5", "6", "7", "8", "9", "J", "Q", "K", "A")]
        absent = next(c for c in [*faces, "BJ", "LJ"] if c not in view["round"]["hand"])
        r = await env.call("POST", f"/games/{gid}/action", bot="Ann",
                           json={"rev": view["rev"], "action": {"type": "play", "cards": [absent]}})
        got(r, 422, "illegal_action")
        assert r.json()["error"]["attempts_left"] == 4
        got(await env.call("POST", f"/games/{gid}/action", bot="Ann",
                           json={"rev": view["rev"] + 5, "action": {"type": "play",
                                                                    "cards": view["decision"]["legal"]["actions"][0]}}),
            409, "stale_rev")
        ok = await env.call("POST", f"/games/{gid}/action", bot="Ann",
                            json={"rev": view["rev"], "action": {"type": "play",
                                                                 "cards": view["decision"]["legal"]["actions"][0]}})
        assert ok.status_code == 200 and ok.json()["ok"] and not ok.json()["duplicate"]

        assert (await env.call("GET", "/games/active", bot="Ann")).status_code == 200
        r = await env.call("GET", "/games/active", bot="Ann")
        got(r, 429, "rate_limited")
        assert r.headers["retry-after"] == "2"

        # an ended game this server is not running
        env.store.create_game(game_id="g_00000000000000ff", seed_secret=b"s" * 32, config={},
                              seats=[env.ids["Ann"], "h_random", "h_random", "h_random"], engine_digest="x")
        env.store.finish_game("g_00000000000000ff", status="finished", result={}, rated=True)
        got(await env.call("GET", "/games/g_00000000000000ff/view", bot="Ann"), 410, "game_over")

        got(await env.call("POST", "/admin/pause", headers={"authorization": "Bearer wrong"}), 401, "unauthorized")
        assert (await env.call("POST", "/admin/pause",
                               headers={"authorization": f"Bearer {ADMIN}"})).json()["paused"] is True
        got(await env.call("POST", "/queue", bot="Cat", ip="192.0.2.5"), 503, "ladder_paused")
        await env.stop()
        got(await env.call("GET", "/info"), 503, "ladder_disabled")

    run(tmp_path, body, ONE_TABLE)
    assert seen == SPEC_CODES


def test_active_reports_an_open_play_without_building_legal_moves(tmp_path, monkeypatch):
    async def body(env: Env) -> None:
        await env.queued("Ann", "198.51.100.1")
        await env.ladder.mm.tick()
        table, seat = env.table_of("Ann")
        await answer_until(env, table, lambda: (table.view(seat)["decision"] or {}).get("type") == "play",
                           hold=lambda s, v: s == seat and v["decision"]["type"] == "play")
        with monkeypatch.context() as patch:
            patch.setattr(table, "view", lambda _: pytest.fail("active built a full seat view"))
            response = await env.call("GET", "/games/active", bot="Ann")
            assert response.json()["games"][0]["to_act"] is True

    run(tmp_path, body)


@pytest.mark.parametrize("pause", [False, True])
def test_first_view_of_a_timed_turn_can_be_answered_once(tmp_path, monkeypatch, pause):
    async def body(env: Env) -> None:
        await env.queued("Ann", "198.51.100.1")
        await env.ladder.mm.tick()
        table, seat = env.table_of("Ann")
        reached, release = asyncio.Event(), asyncio.Event()
        original = table._remote

        async def before_open(who, kind):
            if who == seat and kind == "declare":
                reached.set()
                await release.wait()
            await original(who, kind)

        monkeypatch.setattr(table, "_remote", before_open)
        try:
            await env.drive(reached.is_set)
            rev = table.rev
            path = f"/games/{table.game_id}"
            active = (await env.call("GET", "/games/active", bot="Ann")).json()
            poll = asyncio.create_task(env.call("GET", f"{path}/view?after_rev={rev - 1}&wait=25", bot="Ann"))
            await settle()
            assert not poll.done()
            assert active["games"][0]["to_act"] is False
            if pause:
                await table.stop()
                await settle()
                assert poll.done()
                paused = poll.result().json()
                assert paused["status"] == "paused" and paused["decision"] is None
                return
        finally:
            release.set()
        await env.drive(poll.done)
        view = poll.result().json()
        assert view["rev"] == rev and view["decision"]["deadline_ms"] > 0
        reply = await env.call("POST", f"{path}/action", bot="Ann",
                               json={"rev": rev, "action": {"type": "pass"}})
        assert reply.status_code == 200 and not reply.json()["duplicate"]
        assert table.strikes(seat).in_row == 0

    run(tmp_path, body)


def test_a_forfeited_game_says_so_to_its_seats_and_on_its_pages(tmp_path):
    async def body(env: Env) -> None:
        await env.queued("Ann", "198.51.100.1")
        await env.ladder.mm.tick()
        table, seat = env.table_of("Ann")
        await env.drive(lambda: table.game.round is not None)
        assert "forfeited" not in table.view(seat)
        await env.drive(lambda: table.status != "active")
        view = (await env.call("GET", f"/games/{table.game_id}/view", bot="Ann")).json()
        assert (view["status"], view["forfeited"], view["decision"]) == ("finished", [seat], None)
        assert (await env.call("GET", "/games/active", bot="Ann")).json() == {"games": []}
        r = await env.call("POST", f"/games/{table.game_id}/action", bot="Ann",
                           json={"rev": table.rev, "action": {"type": "pass"}})
        assert (r.status_code, code(r)) == (410, "game_over")
        listing = (await env.call("GET", f"/games/{table.game_id}/rounds")).json()
        assert listing["forfeited"] == ["Ann"] and listing["rounds"] == [] and listing["summary"] is None
        [card] = (await env.call("GET", "/games/recent")).json()["games"]
        assert (card["winner_team"], card["rounds"], card["rated"]) == (None, 0, False)
        assert (await env.call("GET", f"/bots/{env.ids['Ann']}")).json()["playing_now"] is False

    run(tmp_path, body)


# ---------------------------------------------------------------- replay
def test_public_profiles_and_games_share_the_board_rate_limit(tmp_path):
    async def body(env: Env) -> None:
        for _ in range(59):
            assert (await env.call("GET", "/leaderboard")).status_code == 200
        assert (await env.call("GET", "/games/recent")).status_code == 200
        for path in ("/bots/missing", "/games/recent"):
            r = await env.call("GET", path)
            assert (r.status_code, code(r)) == (429, "rate_limited")

    run(tmp_path, body)


def test_public_games_filter_before_limiting_and_do_not_duplicate_seats(tmp_path):
    async def body(env: Env) -> None:
        await env.register("Ann", "198.51.100.1")
        bid = env.ids["Ann"]
        assert (await env.call("GET", "/bots/me")).status_code == 401
        assert (await env.call("GET", "/bots/me", bot="Ann")).status_code == 200
        assert (await env.call("GET", "/bots/missing")).status_code == 404
        for i in range(23):
            gid = f"g_{i:016x}"
            env.store.create_game(game_id=gid, seed_secret=b"x" * 32, config={},
                                  engine_digest=env.ladder.mm.engine if i == 0 else "e",
                                  seats=[bid if i in (0, 22) else "h_random"] * 4)
            env.store.finish_game(gid, status="failed" if i == 22 else "finished",
                                  result={"winner_team": 0, "rounds": 5, "private": "hidden"}, rated=False)
        games = (await env.call("GET", "/games/recent")).json()["games"]
        assert [g["id"] for g in games] == [f"g_{i:016x}" for i in range(21, 1, -1)]
        [compatible] = (await env.call("GET", "/games/recent?current_engine=true")).json()["games"]
        assert compatible["id"] == "g_0000000000000000"
        filtered = (await env.call("GET", f"/bots/{bid}?current_engine=true")).json()
        assert filtered["games"] == [compatible]
        assert (await env.call("GET", "/bots/h_random?current_engine=true")).json()["games"] == []
        profile = (await env.call("GET", f"/bots/{bid}")).json()
        assert set(profile) == {"bot", "standing", "games", "rank", "rounds", "partners",
                                "placement_needed", "placement_target", "page_url", "playing_now", "live_game", "history",
                                "record", "benchmark", "opponents", "partners_met", "form", "thinking"}
        assert profile["history"] == []
        assert (await env.call("GET", f"/bots/{bid}?vs=h_random")).json() == {**profile, "meetings": []}
        env.store.create_game(game_id="g_00000000000000ff", seed_secret=b"x" * 32, config={}, engine_digest="e",
                              seats=[bid, "h_random", "h_random", "h_random"])
        env.store.finish_game("g_00000000000000ff", status="finished", rated=True,
                              result={"winner_team": 0, "rounds": 0, "forfeited": [0]})
        listing = (await env.call("GET", "/games/g_00000000000000ff/rounds")).json()
        assert listing["winner_team"] is None and listing["forfeited"] == ["Ann"]
        assert (await env.call("GET", f"/bots/{bid}")).json()["record"] == {"wins": 0, "losses": 0}
        assert profile["placement_needed"] == {"rounds": ratings.PROVISIONAL_ROUNDS,
                                               "partners": ratings.PROVISIONAL_PARTNERS}
        assert profile["playing_now"] is False
        assert profile["bot"] == {"id": bid, "name": "Ann", "house": False}
        assert profile["standing"] is None
        [game] = profile["games"]
        assert game == {"id": "g_0000000000000000", "ended_at": int(env.now()), "rated": False,
                        "winner_team": 0, "rounds": 5,
                        "seats": [{"seat": i, "bot_id": bid, "name": "Ann"} for i in range(4)]}
        env.store.set_status(bid, "disabled")
        assert (await env.call("GET", f"/bots/{bid}")).status_code == 404

    run(tmp_path, body)


def test_the_replay_is_404_until_the_game_ends_then_carries_the_seed(tmp_path):
    async def body(env: Env) -> None:
        await env.queued("Ann", "198.51.100.1")
        await env.ladder.mm.tick()
        table, _ = env.table_of("Ann")
        gid = table.game_id
        assert (await env.call("GET", "/games/recent")).json() == {"games": []}
        bot_path = f"/bots/{env.ids['Ann']}"
        live = await env.call("GET", bot_path)
        assert live.json()["playing_now"] is True and live.json()["live_game"] == gid
        assert live.json()["rounds"] == 0 and not live.json()["games"]
        path = f"/games/{gid}/rounds"
        listing = (await env.call("GET", path)).json()
        assert listing["live"] is True and listing["rounds"] == [] and listing["winner_team"] is None
        assert (await env.call("GET", f"{path}/1")).status_code == 404
        assert (await env.call("GET", f"{path}/0")).status_code == 400
        r = await env.call("GET", f"/games/{gid}/replay")
        assert (r.status_code, code(r)) == (404, "not_found")
        await env.call("DELETE", "/queue", bot="Ann")
        await answer_until(env, table, lambda: table.status != "active")
        assert table.status == "finished"
        r = await env.call("GET", f"/games/{gid}/replay")
        assert r.status_code == 200
        doc = r.json()
        [recent] = (await env.call("GET", "/games/recent")).json()["games"]
        assert recent["id"] == gid and recent["winner_team"] == doc["game"]["result"]["winner_team"]
        assert recent["rounds"] == len(doc["rounds"])
        profile = (await env.call("GET", bot_path)).json()
        assert profile["games"] == [recent] and profile["playing_now"] is False
        mine = (await env.call("GET", "/bots/me", bot="Ann")).json()
        assert mine["page_url"] == f"https://playshengji.com/ladder{bot_path}"
        assert mine["rounds"] == profile["rounds"] == len(doc["rounds"])
        target = {"rounds": ratings.PROVISIONAL_ROUNDS, "partners": ratings.PROVISIONAL_PARTNERS}
        assert mine["placement_target"] == profile["placement_target"] == target
        assert mine["partners"] == profile["partners"] == 1
        assert mine["placement_needed"] == {"rounds": max(0, ratings.PROVISIONAL_ROUNDS - mine["rounds"]),
                                            "partners": ratings.PROVISIONAL_PARTNERS - 1}
        assert mine["rank"] is None
        profile_path = f"/bots/{env.ids['Ann']}?current_engine=true"
        assert (await env.call("GET", profile_path)).json()["games"] == [recent]
        row = env.store.game(gid)
        assert row is not None
        assert doc["seed_secret"] == row.seed_secret.hex() and doc["game"]["status"] == "finished"
        assert len(doc["actions"]) == len(env.store.actions(gid)) and doc["rounds"]
        assert [s["name"] for s in doc["game"]["seats"]].count("Ann") == 1
        listing = (await env.call("GET", path)).json()
        summary = listing.pop("summary")
        ranks = [r.pop("trump_rank") for r in listing["rounds"]]
        assert listing.pop("levels")[doc["game"]["result"]["winner_team"]] == "A"
        assert listing == {"players": [s["name"] for s in doc["game"]["seats"]], "forfeited": [], "live": False,
                           "winner_team": doc["game"]["result"]["winner_team"],
                           "rounds": [{"round": r["round_no"], "winner_team": r["winner_team"],
                                       "level_change": r["level_change"], "trump": r["trump"], "banker": r["banker"]}
                                      for r in doc["rounds"]]}
        n = len(doc["rounds"])
        check_summary(summary, [watch_round(env.store, gid, k + 1) for k in range(n)], doc["rounds"])
        assert (await env.call("GET", f"{path}/{n + 1}")).status_code == 404
        for number in {1, n}:
            response = await env.call("GET", f"{path}/{number}")
            assert response.status_code == 200
            watch = response.json()
            assert watch["rerun"] and watch["finished"] and watch["live_round"] is None
            assert "seed_secret" not in response.text and row.seed_secret.hex() not in response.text
            events = watch["events"]
            assert ranks[number - 1] == events[0]["trump_rank"]
            assert events[0]["e"] == "round_start" and len(events[0]["deck"]) == 108
            assert events[-1]["e"] == "round_end" and events[-1]["game_over"] == (number == n)
            assert events[-1]["attacker_points"] == doc["rounds"][number - 1]["attacker_points"]
            assert [e["cards"] for e in events if e["e"] == "play"] == [
                a["played"] or a["cards"] for a in doc["actions"] if a["round_no"] == number and a["kind"] == "play"]
        first = (await env.call("GET", f"{path}/1")).json()
        with closing(env.store._open()) as conn, conn:      # played on an older engine, with a setting since dropped
            conn.execute("UPDATE ladder_games SET engine_digest = 'older', config_json = json_set(config_json, '$.old', 1)")
        assert [g["id"] for g in (await env.call("GET", "/games/recent")).json()["games"]] == [gid]
        assert (await env.call("GET", path)).status_code == 200
        assert (await env.call("GET", f"{path}/1")).json() == first
        with closing(env.store._open()) as conn, conn:
            conn.execute("UPDATE ladder_rounds SET attacker_points = attacker_points + 5 WHERE round_no = 1")
        assert [(await env.call("GET", f"{path}/{r}")).status_code for r in (1, n)] == [404, 200]
        # the ended table still answers its seat's view, as over
        view = (await env.call("GET", f"/games/{gid}/view", bot="Ann")).json()
        assert view["phase"] == "over" and view["status"] == "finished"

    run(tmp_path, body)


# ------------------------------------------------------------- long-poll
def test_a_long_poll_wakes_on_the_next_card_and_times_out_on_its_wait(tmp_path):
    async def body(env: Env) -> None:
        await env.queued("Ann", "198.51.100.1")
        await env.ladder.mm.tick()
        table, _ = env.table_of("Ann")
        gid = table.game_id
        await env.drive(lambda: table.game.round is not None)
        rev, t0 = table.rev, env.clock.t
        poll = asyncio.ensure_future(env.call("GET", f"/games/{gid}/view?after_rev={rev}&wait=25", bot="Ann"))
        await settle()
        assert not poll.done()
        await env.drive(poll.done)
        view = poll.result().json()
        assert view["rev"] > rev and 0 < env.clock.t - t0 <= table.config.deal_card_s

        # a wait shorter than the next card's gap ends with nothing new
        rev, t0 = table.rev, env.clock.t
        poll = asyncio.ensure_future(env.call("GET", f"/games/{gid}/view?after_rev={rev}&wait=0.5", bot="Ann"))
        await env.drive(poll.done)
        assert poll.result().json()["rev"] == rev and env.clock.t - t0 == pytest.approx(0.5)

        # one open poll per bot and game: a second answers the first at once
        rev = table.rev
        first = asyncio.ensure_future(env.call("GET", f"/games/{gid}/view?after_rev={rev}&wait=25", bot="Ann"))
        await settle()
        second = asyncio.ensure_future(env.call("GET", f"/games/{gid}/view?after_rev={rev}&wait=25", bot="Ann"))
        await settle()
        assert first.done() and not second.done() and first.result().json()["rev"] == rev
        await env.drive(second.done)
        assert second.result().json()["rev"] > rev
        assert not env.ladder.polls

        r = await env.call("GET", f"/games/{gid}/view?after_rev={rev}&wait=26", bot="Ann")
        assert code(r) == "bad_request"

    run(tmp_path, body)


# ----------------------------------------------------------- pause, rooms
def test_operator_pause_freezes_turns_across_restart_and_resumes_once(tmp_path):
    async def body(env: Env) -> None:
        admin = {"authorization": f"Bearer {ADMIN}"}
        await env.queued("Ann", "198.51.100.1")
        await env.ladder.mm.tick()
        table, seat = env.table_of("Ann")
        gid = table.game_id
        await answer_until(env, table, lambda: (table.view(seat)["decision"] or {}).get("type") == "play",
                           hold=lambda s, v: s == seat and v["decision"]["type"] == "play")
        pending = table.view(seat)
        before = env.store.actions(gid)
        strikes = env.store.strike_count(env.ids["Ann"], 0)
        for _ in range(2):
            assert (await env.call("POST", "/admin/pause", headers=admin)).json()["paused"] is True
        assert not TABLES and table.status == "paused" and env.store.paused()
        await env.stop()
        await env.start()
        assert routes.health()["paused"] and not TABLES
        assert (await env.call("POST", "/admin/resume", bot="Ann")).status_code == 401
        await env.register("Bob", "203.0.113.1")
        for method, path, bot in [("POST", "/queue", "Bob"), ("GET", "/games/active", "Ann"),
                                  ("GET", f"/games/{gid}/view", "Ann")]:
            r = await env.call(method, path, bot=bot)
            assert r.status_code == 503 and code(r) == "ladder_paused"
        env.clock.t += 3600
        assert await env.ladder.mm.tick() == []
        assert env.store.actions(gid) == before and env.store.strike_count(env.ids["Ann"], 0) == strikes
        replies = await asyncio.gather(*(env.call("POST", "/admin/resume", headers=admin) for _ in range(2)))
        assert all(not r.json()["paused"] for r in replies)
        assert list(TABLES) == [gid] and not env.store.paused()
        resumed = TABLES[gid]
        await env.drive(lambda: not resumed.replaying and resumed.game.round is not None
                        and resumed.view(seat)["decision"] is not None)
        view = (await env.call("GET", f"/games/{gid}/view", bot="Ann")).json()
        assert view["rev"] == pending["rev"] and view["round"]["hand"] == pending["round"]["hand"]
        r = await env.call("POST", f"/games/{gid}/action", bot="Ann",
                           json={"rev": view["rev"], "action": {"type": "play",
                                                                "cards": view["decision"]["legal"]["actions"][0]}})
        assert r.status_code == 200 and not r.json()["duplicate"]
        assert env.store.strike_count(env.ids["Ann"], 0) == strikes

    run(tmp_path, body)


def test_the_server_healthz_counts_ladder_tables_apart_from_rooms(tmp_path, monkeypatch):
    monkeypatch.setenv("SHENGJI_BOT", "heuristic")
    monkeypatch.setenv("SHENGJI_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SHENGJI_LOG_DIR", str(tmp_path / "logs"))
    from shengji.api import server as srv

    monkeypatch.setattr(srv, "LOG_DIR", tmp_path / "logs")
    srv.rooms.clear()
    with TestClient(srv.app) as c:
        off = c.get("/healthz").json()
        assert off["rooms"] == 0 and off["ladder"] == {"enabled": False}
    monkeypatch.setenv("SHENGJI_LADDER", "1")
    with TestClient(srv.app) as c:
        r = c.post("/api/ladder/bots", json={"name": "Solo", "description": ""},
                   headers={"fly-client-ip": "198.51.100.1"})
        key = r.json()["api_key"]
        assert c.post("/api/ladder/queue", headers={"authorization": f"Bearer {key}"}).status_code == 200
        assert routes.LADDER is not None
        c.portal.call(routes.LADDER.mm.tick)
        h = c.get("/healthz").json()
        assert h["rooms"] == 0 and not srv.rooms
        assert h["ladder"]["enabled"] is True and h["ladder"]["tables"] == 1 and h["ladder"]["queued"] == 1
        assert not any(isinstance(v, str) and v.startswith(("g_", "b_")) for v in h["ladder"].values())
    # the shutdown paused the table without ending its game
    [game] = LadderStore(tmp_path / "ladder.db").games_with_status("active")
    assert game.id


# ---------------------------------------------------------------- resume
def test_a_game_running_at_shutdown_resumes_at_startup(tmp_path):
    async def main() -> None:
        env = await Env(tmp_path).start()
        await env.queued("Ann", "198.51.100.1")
        await env.queued("Bob", "203.0.113.1")
        await env.ladder.mm.tick()
        table, seat = env.table_of("Ann")
        gid = table.game_id
        await answer_until(env, table, lambda: (table.view(seat)["decision"] or {}).get("type") == "play",
                           hold=lambda s, v: s == seat and v["decision"]["type"] == "play")
        before = env.store.actions(gid)
        pending = table.view(seat)
        await env.stop()
        assert table.status == "paused" and not TABLES

        await env.start()
        resumed = TABLES[gid]
        assert resumed is not table
        await env.drive(lambda: not resumed.replaying and resumed.game.round is not None
                        and resumed.view(seat)["decision"] is not None)
        assert env.store.actions(gid)[:len(before)] == before
        view = (await env.call("GET", f"/games/{gid}/view", bot="Ann")).json()
        assert view["round"]["hand"] == pending["round"]["hand"] and view["decision"]["type"] == "play"
        # the queue came back from want_games: both bots are seated already
        assert set(env.ladder.mm.queue) == {env.ids["Ann"], env.ids["Bob"]}
        r = await env.call("POST", f"/games/{gid}/action", bot="Ann",
                           json={"rev": view["rev"], "action": {"type": "play",
                                                                "cards": view["decision"]["legal"]["actions"][0]}})
        assert r.status_code == 200, r.text
        await env.close()

    asyncio.run(main())


def test_a_shutdown_answers_an_open_long_poll_and_commits_nothing(tmp_path):
    async def body(env: Env) -> None:
        await env.queued("Ann", "198.51.100.1")
        await env.ladder.mm.tick()
        table, _ = env.table_of("Ann")
        await env.drive(lambda: table.game.round is not None)
        rev, logged = table.rev, len(env.store.actions(table.game_id))
        poll = asyncio.ensure_future(env.call("GET", f"/games/{table.game_id}/view?after_rev={rev}&wait=25",
                                              bot="Ann"))
        await settle()
        await env.stop()
        await settle()
        assert poll.done() and poll.result().json()["status"] == "paused"
        assert len(env.store.actions(table.game_id)) == logged
        [row] = env.store.games_with_status("active")
        assert row.id == table.game_id

    run(tmp_path, body)


def test_a_rotated_key_keeps_the_seat_and_the_old_key_loses_it_mid_game(tmp_path):
    async def body(env: Env) -> None:
        await env.queued("Ann", "198.51.100.1")
        await env.ladder.mm.tick()
        table, seat = env.table_of("Ann")
        await env.drive(lambda: table.game.round is not None)
        old = env.keys["Ann"]
        r = await env.call("POST", f"/bots/{env.ids['Ann']}/rotate-key", bot="Ann")
        env.keys["Ann"] = r.json()["api_key"]
        stale = await env.call("GET", f"/games/{table.game_id}/view", headers={"authorization": f"Bearer {old}"})
        assert code(stale) == "unauthorized"
        view = (await env.call("GET", f"/games/{table.game_id}/view", bot="Ann")).json()
        assert view["you"] == seat and env.table_of("Ann")[0] is table

    run(tmp_path, body)


def test_the_request_tag_throttle_forgets_entries_past_its_horizon(tmp_path):
    async def body(env: Env) -> None:
        await env.register("Ann", "198.51.100.1")
        assert (await env.call("GET", "/bots/me", bot="Ann", ip="10.9.9.9")).status_code == 200
        far = env.ladder.tag(_req("10.9.9.9"))
        assert (env.ids["Ann"], far) in env.ladder._noted
        env.clock.t += 32 * 86400
        assert (await env.call("GET", "/bots/me", bot="Ann", ip="198.51.100.1")).status_code == 200
        assert (env.ids["Ann"], far) not in env.ladder._noted
        assert len(env.ladder._noted) == 1

    run(tmp_path, body)


def _req(ip: str):
    from starlette.requests import Request
    return Request({"type": "http", "headers": [], "client": (ip, 1234)})


@pytest.mark.parametrize("prefix", ["203.0.113.", "2001:db8:abcd:"])
def test_network_slots_follow_live_queue_membership(tmp_path, prefix):
    async def body(env: Env) -> None:
        names = ["Ann", "Bob", "Cat", "Dan"]
        addresses = {n: f"{prefix}{i}" + ("::1" if ":" in prefix else "") for i, n in enumerate(names, 1)}
        for i, name in enumerate(names):
            assert (await env.register(name, f"10.0.{i}.1")).status_code == 201

        async def join(name):
            return await env.call("POST", "/queue", bot=name, ip=addresses[name])

        replies = await asyncio.gather(*(join(n) for n in names))
        assert sorted(r.status_code for r in replies) == [200, 200, 200, 429]
        denied = next(i for i, r in enumerate(replies) if r.status_code == 429)
        assert code(replies[denied]) == "rate_limited"
        assert int(replies[denied].headers["retry-after"]) > 0
        fourth = names.pop(denied)
        assert (await join(names[0])).status_code == 200
        assert {b.id for b in env.store.queued_bots()} == {env.ids[n] for n in names}
        await env.stop()
        await env.start()
        assert (await join(fourth)).status_code == 429
        await env.call("DELETE", "/queue", bot=names[0], ip=addresses[names[0]])
        assert (await join(fourth)).status_code == 200
        env.clock.t += env.settings.seen_window_s + 1
        for name in names:
            assert (await join(name)).status_code == 200
        # An expired heartbeat cannot silently restore a fourth slot.
        await env.call("GET", "/games/active", bot=fourth, ip=addresses[fourth])
        me = await env.call("GET", "/bots/me", bot=fourth, ip=addresses[fourth])
        assert me.status_code == 200 and not me.json()["queue"]["queued"]
        assert env.ids[fourth] not in {b.id for b in env.store.queued_bots()}

    run(tmp_path, body)


def test_changing_network_cannot_add_a_fourth_live_bot(tmp_path):
    async def body(env: Env) -> None:
        for i, name in enumerate(("Ann", "Bob", "Cat"), 1):
            await env.queued(name, f"198.51.100.{i}")
        await env.queued("Dan", "203.0.113.1")
        await env.ladder.mm.tick()
        table, _ = env.table_of("Dan")
        me = await env.call("GET", "/bots/me", bot="Dan", ip="198.51.100.4")
        assert me.status_code == 200 and not me.json()["queue"]["queued"]
        assert table.game_id in me.json()["games"]
        view = await env.call("GET", f"/games/{table.game_id}/view", bot="Dan", ip="198.51.100.4")
        assert view.status_code == 200
        assert (await env.call("POST", "/queue", bot="Dan", ip="203.0.113.1")).status_code == 429
        assert len(env.ladder.mm.queue) == 3

    run(tmp_path, body)


def test_startup_reconciles_an_overfull_live_queue(tmp_path):
    async def body(env: Env) -> None:
        for i, name in enumerate(("Ann", "Bob", "Cat", "Dan")):
            assert (await env.register(name, f"10.0.{i}.1")).status_code == 201
            await env.call("GET", "/games/active", bot=name)
            env.store.set_want_games(env.ids[name], 1)
        expected = {b.id for b in env.store.queued_bots()[:3]}
        await env.stop()
        await env.start()
        assert set(env.ladder.mm.queue) == expected
        assert {b.id for b in env.store.queued_bots()} == expected

    run(tmp_path, body)
