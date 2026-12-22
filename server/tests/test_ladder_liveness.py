"""Stopped bots: a status request must not volunteer one for another game, and
the games several of them abandon must not crowd the server."""

from shengji.ladder.house import RandomBot
from shengji.ladder.view import DEAL_CARDS
from tests.ladder_routes_helpers import Env, answer_until
from tests.test_ladder_routes import run


def test_status_cannot_reseat_a_stopped_bot_even_after_restart(tmp_path):
    async def body(env: Env) -> None:
        await env.queued("Ann", "198.51.100.7")
        bot_id = env.ids["Ann"]
        seen = env.store.bot(bot_id).last_seen_at
        env.clock.t += env.settings.seen_window_s + 1
        assert (await env.call("GET", "/bots/me", bot="Ann")).json()["queue"]["queued"]
        assert env.store.bot(bot_id).last_seen_at == seen
        await env.ladder.mm.tick()
        assert not env.ladder.mm.seated(bot_id)
        await env.stop()
        await env.start()
        await env.ladder.mm.tick()
        assert not env.ladder.mm.seated(bot_id)
        assert (await env.call("GET", "/bots/me", bot="Ann")).status_code == 200
        assert (await env.call("GET", "/games/active", bot="Ann")).status_code == 200
        assert env.store.bot(bot_id).last_seen_at == int(env.now())
        await env.ladder.mm.tick()
        env.table_of("Ann")

    run(tmp_path, body)


def test_games_abandoned_together_ask_the_house_bots_no_faster_than_live_games(tmp_path, monkeypatch):
    asked: list[float] = []
    play = RandomBot.play

    async def body(env: Env) -> None:
        async def counted(self, view, rng):
            asked.append(env.clock.now())
            return await play(self, view, rng)

        monkeypatch.setattr(RandomBot, "play", counted)
        for name in ("Ann", "Bob", "Cat"):
            await env.queued(name, "198.51.100.1")
        tables = await env.ladder.mm.tick()
        assert len(tables) == 3
        await env.drive(lambda: all(t.forfeited for t in tables))
        await env.drive(lambda: all(t.game.round_no >= 4 or t.status != "active" for t in tables))
        # a table plays at most one round per deal: 25 plays for each of 3 house seats
        deal = DEAL_CARDS * env.settings.deal_card_s
        busiest = max(sum(at <= t < at + deal for t in asked) for at in asked)
        assert 0 < busiest <= len(tables) * 25 * 3

    run(tmp_path, body)


def test_failed_round_keeps_its_seat_until_recovery(tmp_path, monkeypatch):
    async def body(env: Env) -> None:
        mm = env.ladder.mm
        await env.queued("Ann", "198.51.100.7")
        [table] = await mm.tick()

        def fail(row):
            raise OSError("round write failed")

        with monkeypatch.context() as patch:
            patch.setattr(env.store, "record_round", fail)
            await answer_until(env, table, lambda: False)
        assert table.status == "failed"
        assert table._task is not None and isinstance(table._task.exception(), OSError)
        assert env.store.active_game_ids() == [table.game_id]
        response = await env.call("GET", "/games/active", bot="Ann")
        await env.queued("Bob", "198.51.100.8")
        await mm.tick()
        assert not mm.seated(env.ids["Ann"])
        assert response.status_code == 503 and response.json()["error"]["code"] == "ladder_paused"
        other, _ = env.table_of("Bob")
        assert all(info.bot_id != env.ids["Ann"] for info in other.seats)
        await mm.set_paused(paused=True)
        await mm.set_paused(paused=False)
        assert env.table_of("Ann")[0].game_id == table.game_id
        assert (await env.call("GET", "/games/active", bot="Ann")).status_code == 200
        await env.stop()
        await env.start()
        assert env.table_of("Ann")[0].game_id == table.game_id

    run(tmp_path, body)


def test_terminal_write_with_lost_reply_releases_the_seat(tmp_path, monkeypatch):
    async def body(env: Env) -> None:
        mm = env.ladder.mm
        await env.queued("Ann", "198.51.100.7")
        [table] = await mm.tick()

        def terminal(row):
            env.store.finish_game(row.game_id, status="void", result=None, rated=False)
            raise OSError("reply lost")

        with monkeypatch.context() as patch:
            patch.setattr(env.store, "record_round", terminal)
            await answer_until(env, table, lambda: False)
        assert table.status == "failed"
        assert table._task is not None and isinstance(table._task.exception(), OSError)
        await env.call("GET", "/games/active", bot="Ann")
        await mm.tick()
        assert mm.health()["awaiting_recovery"] == 0
        assert env.table_of("Ann")[0].game_id != table.game_id

    run(tmp_path, body)
