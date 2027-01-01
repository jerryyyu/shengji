"""The ladder's web pages before any script runs (``shengji.ladder.pages``):
which page search engines may keep, each address's own tags and heading, a
hostile bot name, and the bot guide's code and numbers."""
from __future__ import annotations

import ast
import asyncio
import html
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from shengji.api.server import WebFiles
from shengji.engine.cards import Ordering
from shengji.ladder import pages, people, ratings, routes
from shengji.ladder.config import LadderSettings
from shengji.ladder.store import LadderStore
from tests.ladder_routes_helpers import Env, answer_until
from tests.ladder_table_helpers import inline_db
from tests.test_ladder_routes import run

WEB = Path(__file__).resolve().parents[2] / "web"
BOARD = json.loads((Path(__file__).parent / "fixtures" / "ladder_board_rows.json").read_text(encoding="utf-8"))
HOSTILE = BOARD["bots"][0]["name"]
BOT, GAME = "b_0123456789ab", "g_0123456789abcdef"
SITE = "https://playshengji.com"


class _Page(HTMLParser):
    """A page's tags and texts as a browser reads them."""

    def __init__(self, text: str) -> None:
        super().__init__()
        self.metas: dict[str, list[str]] = {}
        self.links: dict[str, list[str]] = {}
        self.texts: dict[str, list[str]] = {}
        self.scripts = 0
        self._open: list[str] = []
        self.feed(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        if tag == "meta" and (key := a.get("name") or a.get("property")):
            self.metas.setdefault(key, []).append(a.get("content") or "")
        if tag == "link":
            self.links.setdefault(a.get("rel") or "", []).append(a.get("href") or "")
        self.scripts += tag == "script"
        if tag in ("title", "h1", "script"):
            self._open.append(tag)
            self.texts.setdefault(tag, []).append("")

    def handle_endtag(self, tag: str) -> None:
        if self._open and self._open[-1] == tag:
            self._open.pop()

    def handle_data(self, data: str) -> None:
        for tag in self._open:
            self.texts[tag][-1] += data


@pytest.fixture
def ladder(tmp_path, monkeypatch) -> routes.Ladder:
    for shell in ("index.html", "ladder.html"):
        (tmp_path / shell).write_text((WEB / shell).read_text(encoding="utf-8"), encoding="utf-8")
    store = LadderStore(tmp_path / "ladder.db", clock=lambda: 1_900_000_000.0)
    mm: Any = SimpleNamespace(seated_policies=lambda: ("r56", "standard"), runtime=SimpleNamespace(db=lambda: inline_db))
    made = routes.Ladder(LadderSettings(enabled=True), store, mm, secret=b"s" * 32, now=lambda: 1_900_000_000.0)
    monkeypatch.setattr(routes, "LADDER", made)
    store.create_bot(bot_id=BOT, name=HOSTILE, description="", reg_tag="a" * 16, key_hash="b" * 64)
    store.ensure_house_bot(bot_id="h_r56", name="House R56", policy="r56")
    store.create_game(game_id=GAME, seed_secret=b"s" * 32, config={}, seats=[BOT, "h_r56", "h_r56", BOT], engine_digest="e")
    return made


@pytest.fixture
def client(ladder, tmp_path) -> TestClient:
    app = FastAPI()
    app.mount("/", WebFiles(directory=tmp_path, html=True), name="web")
    return TestClient(app)


def test_only_the_standings_page_may_be_indexed(client):
    for path in ("/ladder", "/ladder/", "/ladder/start", f"/ladder/bots/{BOT}", f"/ladder/games/{GAME}", f"/ladder/games/{GAME}/2"):
        r = client.get(path)
        page = _Page(r.text)
        indexed = path.rstrip("/") == "/ladder"
        assert r.status_code == 200
        assert (r.headers.get("x-robots-tag"), page.metas.get("robots")) == ((None, None) if indexed else ("noindex", ["noindex"])), path
        assert page.links["canonical"] == [SITE + path.rstrip("/")] == page.metas["og:url"], path


def test_every_page_has_one_of_each_tag_and_none_of_the_home_pages(client, ladder):
    ladder.store.finish_game(GAME, status="finished", result={"winner_team": 0}, rated=True)
    home = _Page((WEB / "index.html").read_text(encoding="utf-8"))
    seen = set()
    for path in ("/ladder", "/ladder/start", "/ladder/bots/h_r56", f"/ladder/games/{GAME}", f"/ladder/games/{GAME}/2"):
        text = client.get(path).text
        page = _Page(text)
        [title], [about], [h1] = page.texts["title"], page.metas["description"], page.texts["h1"]
        assert page.metas["og:title"] == page.metas["twitter:title"] == [title]
        assert page.metas["og:description"] == page.metas["twitter:description"] == [about]
        assert page.metas["og:image"] == page.metas["twitter:image"] == [pages.IMAGE]
        assert title not in home.texts["title"] and about not in home.metas["description"] and h1 not in home.texts["h1"]
        assert "og:video" not in page.metas and "80 Points" not in text
        assert ("application/ld+json" in text) == (path == "/ladder")
        seen |= {title, about}
    assert len(seen) == 10
    assert "https://github.com/jerryyyu/open-shengji#readme" in client.get("/ladder/start").text.partition("<noscript>")[2]
    assert (WEB / "public" / "og" / "ladder.jpg").read_bytes()[:3] == b"\xff\xd8\xff"


def test_the_standings_page_describes_itself_truthfully():
    page = _Page((WEB / "ladder.html").read_text(encoding="utf-8"))
    [title], [about] = page.texts["title"], page.metas["description"]
    assert len(title) <= 60 and 70 <= len(about) <= 160
    graph = json.loads(page.texts["script"][0])["@graph"]
    assert [node["@type"] for node in graph] == ["WebPage", "SoftwareSourceCode", "BreadcrumbList"]
    assert graph[0]["description"] == about and graph[1]["codeRepository"] == pages.REPO
    assert not {"aggregateRating", "review", "offers"} & {key for node in graph for key in node}


def _table(text: str) -> list[list[str]]:
    body = "".join(re.findall(r"<tbody>(.*?)</tbody>", text, re.S))
    assert body
    return [[html.unescape(re.sub(r"<[^>]*>", "", cell)) for cell in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row)]
            for row in re.findall(r"<tr[^>]*>(.*?)</tr>", body)]


def test_the_standings_are_in_the_page_as_the_script_draws_them(client, monkeypatch):
    """Board.test.tsx holds the script's table to the same rows."""
    reads = []

    def leaderboard(_store, _house):
        reads.append(1)
        return {"bots": BOARD["bots"], "fit": None}

    monkeypatch.setattr(ratings, "leaderboard", leaderboard)
    monkeypatch.setattr(people, "read_average", lambda _store: BOARD["top_players"])
    plain = _Page((WEB / "ladder.html").read_text(encoding="utf-8")).scripts
    for _ in range(3):
        text = client.get("/ladder").text
        assert _table(text) == BOARD["rows"]
        assert _Page(text).scripts == plain and f'href="/ladder/bots/{BOT}"' in text
    assert reads == [1]


class _Board:
    """Counts readings of the standings, each long enough for every waiting
    request to find it under way; ``down`` makes them fail."""

    def __init__(self, ladder: routes.Ladder, monkeypatch) -> None:
        self.ladder, self.reads, self.down, self.time = ladder, 0, False, 0.0
        ladder.now = lambda: self.time

        async def db(_fn):
            self.reads += 1
            for _ in range(5):
                await asyncio.sleep(0)
            if self.down:
                raise OSError("disk")
            return {"bots": [{"read": self.reads}]}

        monkeypatch.setattr(ladder, "db", db)

    def ask(self, n: int = 8) -> list[Any]:
        async def together():
            return await asyncio.gather(*(self.ladder.standings() for _ in range(n)))

        return asyncio.run(together())


def test_requests_at_once_share_one_reading_cold_and_expired(ladder, monkeypatch):
    board = _Board(ladder, monkeypatch)
    assert board.ask() == [[{"read": 1}]] * 8
    board.time = routes.STANDINGS_TTL_S - 1
    assert board.ask() == [[{"read": 1}]] * 8 and board.reads == 1
    board.time = routes.STANDINGS_TTL_S
    ladder._standings_lock = asyncio.Lock()    # each asyncio.run is its own loop
    assert board.ask() == [[{"read": 2}]] * 8 and board.reads == 2


def test_a_failing_store_is_asked_once_and_then_left_alone(ladder, monkeypatch):
    board = _Board(ladder, monkeypatch)
    board.down = True
    assert board.ask() == [None] * 8 and board.ask() == [None] * 8 and board.reads == 1
    board.time, board.down = routes.STANDINGS_RETRY_S, False
    ladder._standings_lock = asyncio.Lock()
    assert board.ask() == [[{"read": 2}]] * 8
    board.time, board.down = board.time + routes.STANDINGS_TTL_S, True
    ladder._standings_lock = asyncio.Lock()
    assert board.ask() == [[{"read": 2}]] * 8 and board.reads == 3, "the last good standings stay"


def test_a_failing_store_leaves_the_page_up(client, monkeypatch):
    def broken(*_args):
        raise OSError("disk")

    monkeypatch.setattr(ratings, "leaderboard", broken)
    page = client.get("/ladder")
    assert page.status_code == 200 and "<h1" in page.text and "<table" not in page.text and "No ratings yet" not in page.text
    bot = _Page(client.get("/ladder/bots/h_r56").text)
    assert bot.texts["title"] == ["House R56 · Bot ladder · Sheng Ji"] and "not on the board" not in bot.metas["description"][0]
    monkeypatch.setattr(LadderStore, "bot", broken)
    assert _Page(client.get(f"/ladder/bots/{BOT}").text).texts["title"] == ["Bot · Sheng Ji"]


def test_an_empty_board_says_so(client, monkeypatch):
    monkeypatch.setattr(ratings, "leaderboard", lambda _store, _house: {"bots": [], "fit": None})
    text = client.get("/ladder").text
    assert "No ratings yet." in text and "<table" not in text


def test_a_hostile_name_stays_text(client, ladder):
    ladder.store.finish_game(GAME, status="finished", result={"winner_team": 0}, rated=True)
    shells = {name: _Page((WEB / name).read_text(encoding="utf-8")).scripts for name in ("ladder.html", "index.html")}
    for path, shell in ((f"/ladder/bots/{BOT}", "ladder.html"), (f"/ladder/games/{GAME}", "index.html")):
        page = _Page(client.get(path).text)
        assert page.scripts == shells[shell] - 1, "only the JSON-LD block is gone"
        assert all(HOSTILE in text for text in (page.texts["title"][0], page.texts["h1"][0], page.metas["og:title"][0],
                                               page.metas["og:description"][0], page.metas["twitter:title"][0]))


def test_a_bot_and_a_replay_are_named_from_the_store(client, ladder):
    page = _Page(client.get("/ladder/bots/h_r56").text)
    assert page.texts["title"] == ["House R56 · Bot ladder · Sheng Ji"]
    assert page.metas["description"][0].startswith("House R56 on the Sheng Ji bot ladder: rank 1, rating 1059, 0 counted rounds.")
    running = _Page(client.get(f"/ladder/games/{GAME}").text)
    assert running.texts["title"] == ["Replay · Sheng Ji"], "a running game's seats stay private"
    ladder.store.finish_game(GAME, status="finished", result={"winner_team": 0}, rated=True)
    title = _Page(client.get(f"/ladder/games/{GAME}").text).texts["title"][0]
    assert title == f"{HOSTILE} & House R56 vs House R56 & {HOSTILE} · Replay · Sheng Ji"
    ladder.store.ban(BOT, "abuse")
    assert _Page(client.get(f"/ladder/bots/{BOT}").text).texts["title"] == ["Bot · Sheng Ji"]


GUIDE = "build-a-sheng-ji-bot"
GUIDES = {lang: (WEB / "content" / "guides" / lang / f"{GUIDE}.md").read_text(encoding="utf-8") for lang in ("en", "zh", "zh-hant")}


def _bots(lang: str) -> list[str]:
    return re.findall(r"```python\n(.*?)```", GUIDES[lang], re.S)


def test_the_guides_bot_answers_every_kind_of_decision(monkeypatch):
    """One program, the same in each language, against stand-ins for the
    kit's two imports."""
    kit, cli = ModuleType("open_shengji"), ModuleType("open_shengji.cli")
    for name, value in (("Action", dict), ("View", dict)):
        setattr(kit, name, value)
    monkeypatch.setattr(cli, "main", None, raising=False)
    for name, module in (("open_shengji", kit), ("open_shengji.cli", cli)):
        monkeypatch.setitem(sys.modules, name, module)
    trees = {lang: [ast.dump(ast.parse(code)) for code in _bots(lang)] for lang in GUIDES}
    assert len(trees["en"]) == 1 and trees["en"] == trees["zh"] == trees["zh-hant"]
    hand = ["SK", "S10", "S5", "H3", "H4", "H6", "D3", "D4", "D6", "C3", "C4"]
    lead: dict[str, Any] = {"you": 2, "round": {"hand": hand, "trick": {"plays": []}},
                            "decision": {"type": "play", "legal": {"actions": [["SK"], ["S3"]]}}}
    space: dict[str, Any] = {"__name__": "my_bot"}
    exec(compile(_bots("en")[0], "my_bot.py", "exec"), space)
    decide = space["MyBot"]().decide
    assert decide({**lead, "decision": {"type": "declare", "options": [["H2"]]}}) == {"type": "pass"}
    assert decide({**lead, "decision": {"type": "bury", "bury_count": 8}}) == {"type": "bury", "cards": hand[:8]}
    assert decide(lead) == {"type": "play", "cards": ["SK"]}


def test_the_guides_numbers_are_the_ladders():
    settings = LadderSettings()
    for lang, text in GUIDES.items():
        for number in (ratings.PROVISIONAL_ROUNDS, ratings.PROVISIONAL_PARTNERS):
            assert re.search(rf"\b{number}\b (?:counted|different)|(?<!\d){number} (?:个计分局|個計分局|个不同|個不同)", text), (lang, number)
        assert f"{settings.action_deadline_s:.0f} " in text and settings.strikes_in_row == 3
        for anchor in ratings.ANCHORS.values():
            assert re.search(rf"(?:[Ff]ixed at|固定) {anchor:.0f}\b", text), (lang, anchor)
        [legal] = re.findall(r"cards: (.*)\ntrump: C\nrank: 2", text)
        assert all(Ordering("C", "2").is_trump(card) for card in legal.split(" | "))


def test_a_live_game_shows_its_finished_rounds_and_nothing_of_the_one_in_play(tmp_path):
    async def body(env: Env) -> None:
        await env.queued("Ann", "198.51.100.1")
        await env.ladder.mm.tick()
        table, seat = env.table_of("Ann")
        gid = table.game_id
        await answer_until(env, table, lambda: table.rounds_done == 1 and table.game.round_no == 2
                           and table.game.round is not None and table.game.round.phase == "play")
        [live] = (await env.call("GET", "/games/live")).json()["games"]
        assert set(live) == {"id", "round", "levels", "seats"}
        assert (live["id"], live["round"], live["levels"]) == (gid, 2, list(table.game.levels))
        assert live["seats"][seat] == {"seat": seat, "bot_id": env.ids["Ann"], "name": "Ann"}
        listing = (await env.call("GET", f"/games/{gid}/rounds")).json()
        assert listing["levels"] == live["levels"]
        assert listing["live"] is True and [r["round"] for r in listing["rounds"]] == [1]
        doc = (await env.call("GET", f"/games/{gid}/rounds/1")).json()
        assert doc["events"][-1]["e"] == "round_end" and doc["last"] is False
        assert (await env.call("GET", f"/games/{gid}/rounds/2")).status_code == 404
        assert (await env.call("GET", f"/games/{gid}/replay")).status_code == 404
        secret = env.store.game(gid)
        assert secret is not None and secret.seed_secret.hex() not in json.dumps([live, listing, doc])
        await env.call("DELETE", "/queue", bot="Ann")
        await answer_until(env, table, lambda: table.status != "active")
        assert (await env.call("GET", "/games/live")).json() == {"games": []}
        listing = (await env.call("GET", f"/games/{gid}/rounds")).json()
        assert listing["live"] is False
        final = (await env.call("GET", f"/games/{gid}/rounds/{len(listing['rounds'])}")).json()
        assert final["last"] is True

    run(tmp_path, body)
