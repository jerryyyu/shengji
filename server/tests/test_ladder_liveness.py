"""A status request must not volunteer a stopped bot for another game."""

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
