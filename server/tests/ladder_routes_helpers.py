"""A running ladder for the route tests: the API mounted on a bare app, an
in-loop HTTP client, a virtual clock and inline store calls, so time moves
only when a test drives it."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import httpx2
from fastapi import FastAPI

from shengji.ladder import routes
from shengji.ladder.config import LadderSettings
from shengji.ladder.store import LadderStore
from shengji.ladder.table import LadderTable
from tests.ladder_table_helpers import VirtualClock, drive, inline_db, seeded_policy, settle

ADMIN = "admin-secret"
SETTINGS = LadderSettings(enabled=True, admin_token=ADMIN, tag_secret=b"t" * 32)
# with as many tables as bots, each bot gets its own
ONE_TABLE, TWO_TABLES = replace(SETTINGS, max_tables=1), replace(SETTINGS, max_tables=2)
# the wall clock the store and limits read, at the virtual clock's zero
EPOCH = 1_900_000_000.0


@dataclass
class Env:
    tmp: Path
    settings: LadderSettings = SETTINGS
    clock: VirtualClock = field(default_factory=VirtualClock)
    keys: dict[str, str] = field(default_factory=dict)
    ids: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.store = LadderStore(self.tmp / "ladder.db", clock=self.now)
        app = FastAPI()
        routes.register_ladder(app)
        self.app = app

    def now(self) -> float:
        return EPOCH + self.clock.t

    @property
    def ladder(self) -> routes.Ladder:
        assert routes.LADDER is not None
        return routes.LADDER

    async def start(self) -> Env:
        await routes.startup(self.settings, store=self.store, clock=self.clock, now=self.now, run_db=inline_db)
        return self

    async def stop(self) -> None:
        await routes.shutdown()

    async def close(self) -> None:
        await self.stop()

    # ------------------------------------------------------------ calls
    async def call(self, method: str, path: str, *, bot: str | None = None, ip: str = "198.51.100.7",
                   json: Any = None, content: bytes | None = None,
                   headers: Mapping[str, str] | None = None) -> httpx2.Response:
        h = dict(headers or {})
        if bot is not None:
            h["authorization"] = f"Bearer {self.keys[bot]}"
        transport = httpx2.ASGITransport(app=self.app, client=(ip, 1234), raise_app_exceptions=False)
        async with httpx2.AsyncClient(transport=transport, base_url="http://ladder.test") as http:
            return await http.request(method, "/api/ladder" + path, json=json, content=content, headers=h)

    async def register(self, name: str, ip: str) -> httpx2.Response:
        r = await self.call("POST", "/bots", ip=ip, json={"name": name, "description": "a test bot"})
        if r.status_code == 201:
            self.keys[name] = r.json()["api_key"]
            self.ids[name] = r.json()["bot"]["id"]
        return r

    async def queued(self, name: str, ip: str) -> None:
        if name not in self.keys:
            assert (await self.register(name, ip)).status_code == 201
        assert (await self.call("POST", "/queue", bot=name, ip=ip)).status_code == 200

    def table_of(self, name: str) -> tuple[LadderTable, int]:
        [(table, seat)] = self.ladder.mm.seated(self.ids[name])
        return table, seat

    async def drive(self, done: Callable[[], bool]) -> None:
        await drive(self.clock, done)


def code(r: httpx2.Response) -> str:
    return r.json()["error"]["code"]


async def _answer(table: LadderTable, asked: set[tuple[int, int]],
                  hold: Callable[[int, Mapping[str, Any]], bool]) -> None:
    for seat in [s for s, info in enumerate(table.seats) if not info.house]:
        view = table.view(seat)
        if view["decision"] is None or (seat, view["rev"]) in asked or hold(seat, view):
            continue
        asked.add((seat, view["rev"]))
        action = seeded_policy(seat, view)
        if action is not None:
            await table.submit(seat, view["rev"], action)


async def answer_until(env: Env, table: LadderTable, stop: Callable[[], bool],
                       hold: Callable[[int, Mapping[str, Any]], bool] = lambda _s, _v: False) -> None:
    """Answer every remote seat's decisions with ``seeded_policy`` (through
    the table, not HTTP) until ``stop``; a decision ``hold`` picks is left
    open."""
    asked: set[tuple[int, int]] = set()

    def done() -> bool:
        return stop() or table.status != "active"

    while True:
        await settle()
        if done():
            return
        if table.game.round is not None and not table.replaying:
            await _answer(table, asked, hold)
            await settle()
            if done():
                return
        if not env.clock.advance():
            raise AssertionError("nothing left to wake")


def check_summary(summary, replays, rounds) -> None:
    """The log's summary against the rounds played again by the engine."""
    tricks = [(n, k, e["winner"], e["points"]) for n, doc in enumerate(replays, 1)
              for k, e in enumerate((e for e in doc["events"] if e["e"] == "trick"), 1)]
    assert summary["seats"] == [{"tricks": sum(t[2] == seat for t in tricks),
                                 "points": sum(t[3] for t in tricks if t[2] == seat)} for seat in range(4)]
    moments = {m["kind"]: m for m in summary["moments"]}
    trick = moments["trick"]
    assert (trick["round"], trick["trick"], trick["seat"], trick["points"]) in tricks
    assert trick["points"] == max(t[3] for t in tricks)
    assert moments["gain"]["levels"] == max(r["level_change"] for r in rounds)
    close = moments["close"]
    assert rounds[close["round"] - 1]["attacker_points"] == close["points"]
    assert abs(close["points"] - 80) == min(abs(r["attacker_points"] - 80) for r in rounds)
