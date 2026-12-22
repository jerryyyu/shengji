"""Stopped bots: a status request must not volunteer one for another game, and
the games several of them abandon must not crowd the server."""

from shengji.ladder.house import RandomBot
from shengji.ladder.view import DEAL_CARDS
from tests.ladder_routes_helpers import Env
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
