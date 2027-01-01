"""The ladder's web pages as the server sends them.

Each address gets its own title, description, preview tags and heading, so a
search engine or a link preview, which may run no script, reads the page the
address names. ``ladder.html`` is the standings page itself, and only that
page may be indexed: its text and link are what the script draws, and the
standings are written into it here. Every other ladder page takes a shell,
drops the tags that describe it, and carries ``noindex``: a bot page is a few
numbers while the board is small, and a replay is a list of rounds.

A bot's name is typed by a stranger. It enters a page only through
``escape``, and never enters JSON-LD, which only the standings page has.
"""
from __future__ import annotations

import logging
import math
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import partial
from html import escape
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi.responses import HTMLResponse, Response

from ..api.support import SITE_ORIGIN

if TYPE_CHECKING:
    from .routes import Ladder

log = logging.getLogger(__name__)

IMAGE = f"{SITE_ORIGIN}/og/ladder.jpg"
IMAGE_ALT = "Four playing cards on a green card table beside the words Bot Ladder."
REPO = "https://github.com/jerryyyu/open-shengji"
_ATTRS = r'(?:[^>"]|"[^"]*")*'
_PAGE_TAGS = re.compile(
    r"\s*(?:<title>.*?</title>"
    rf'|<link rel="canonical"{_ATTRS}>'
    rf'|<meta (?:name="(?:description|robots|twitter:[^"]*)"|property="og:[^"]*"){_ATTRS}>'
    r'|<script type="application/ld\+json">.*?</script>)', re.DOTALL)
_MAIN = re.compile(r"<!-- page -->.*?<!-- /page -->", re.DOTALL)
_ROOT = re.compile(r'<div id="root">.*?(?=\s*<script)', re.DOTALL)
_STANDINGS = "<!-- standings -->"

# the same words as watch.ts gives the standings page
HOUSE_NOTES = {"h_r56": "The app’s Advanced level · Fixed rating", "h_standard": "The app’s Standard level · Fixed rating",
               "h_heuristic": "A hand-written rules bot.", "h_random": "Plays a random legal move."}
NEW_GROUP = "Not ranked yet · needs 300 rounds and 2 partners"
PEOPLE_ROW = (
    '<tr class="people"><td class="rk"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="8" r="4"></circle>'
    '<path d="M4 20c0-4.4 3.6-7 8-7s8 2.6 8 7z"></path></svg></td><th scope="row" class="name">Top 5 players'
    '<small>People in ranked games · Average rating</small></th><td class="chart"></td>'
    '<td class="rate"><b>~{rating}</b></td><td class="win"></td><td class="rwon"></td><td class="last"></td></tr>')
# fewer than this are too few for a percentage (FEW and FEW_ROUNDS in data.ts)
FEW_GAMES, FEW_ROUNDS = 5, 20


@dataclass(frozen=True)
class Page:
    """One address's own words: ``title`` and ``description`` are plain
    text, ``heading`` is HTML."""
    title: str
    description: str
    heading: str


def _whole(x: float) -> str:
    """``x`` to the nearest whole number, halves up, as the page's script rounds."""
    return str(math.floor(x + 0.5))


def _ago(at: int | None, now: float) -> str:
    """``at`` as the page's script writes it in English (``data.ts``)."""
    if at is None:
        return "—"
    minutes = (now - at) / 60
    if minutes < 60:
        return f"{max(1, int(_whole(minutes)))}m ago"
    if minutes < 1440:
        return f"{_whole(minutes / 60)}h ago"
    return f"{_whole(minutes / 1440)}d ago"


def _share(won: int, of: int) -> str:
    return f"{_whole(100 * won / of)}%"


def _row(bot: dict[str, Any], now: float) -> str:
    house = HOUSE_NOTES.get(bot["id"])
    rank = None if bot["provisional"] else bot["rank"]
    medal = f" top medal-{rank}" if rank is not None and rank <= 3 else ""
    half = "" if bot["pinned"] or bot["ci95"] is None else f'<small> ± {_whole((bot["ci95"][1] - bot["ci95"][0]) / 2)}</small>'
    wins, games = bot["wins"], bot["wins"] + bot["losses"]
    won, rounds = bot["rounds_won"], bot["rounds_won"] + bot["rounds_lost"]
    return (
        f'<tr{" class=\"mark\"" if bot["pinned"] else ""}>'
        f'<td class="rk"><span class="lb-rank{medal}">{"—" if rank is None else rank}</span></td>'
        f'<th scope="row" class="name"><a href="/ladder/bots/{escape(bot["id"])}"><bdi>{escape(bot["name"])}</bdi></a>'
        f'{f"<small>{house}</small>" if house else ""}</th><td class="chart"></td>'
        f'<td class="rate"><b>{"—" if bot["rating"] is None else _whole(bot["rating"])}</b>{half}</td>'
        f'<td class="win"><span class="lab">Games won </span>{f"<b>{_share(wins, games)} </b>" if games >= FEW_GAMES else ""}'
        f'<small>{f"{wins}–{bot["losses"]}" if games else "—"}</small></td>'
        f'<td class="rwon"><span class="lab">Rounds won </span><b>{_share(won, rounds) if rounds >= FEW_ROUNDS else "—"}</b>'
        f'{f"<small> of {rounds}</small>" if rounds else ""}</td><td class="last">{_ago(bot["last_played"], now)}</td></tr>')


def standings_html(bots: list[dict[str, Any]], now: float, top_players: float | None = None) -> str:
    """The standings table as the page's script draws it (``Standings.tsx``),
    with the ranges and the live games left for the script."""
    if not bots:
        return '<p class="ladder-note">No ratings yet.</p>'
    placed = [bot for bot in bots if not bot["provisional"]]
    rows = [_row(bot, now) for bot in placed]
    if top_players is not None:
        rows.insert(sum((bot["rating"] or 0) >= top_players for bot in placed), PEOPLE_ROW.format(rating=_whole(top_players)))
    ranked = "".join(rows)
    fresh = "".join(_row(bot, now) for bot in bots if bot["provisional"])
    group = (f'<tbody><tr class="grp-tr"><th colspan="7" scope="rowgroup">{NEW_GROUP}</th></tr>{fresh}</tbody>' if fresh else "")
    return ('<table class="st"><thead><tr><th scope="col" class="rk">#</th><th scope="col" class="name">Bot</th>'
            '<th scope="col" class="chart"></th><th scope="col" class="rate">Rating</th><th scope="col" class="win">Games won</th>'
            '<th scope="col" class="rwon">Rounds won</th><th scope="col" class="last">Last played</th></tr></thead>'
            f'<tbody>{ranked}</tbody>{group}</table>')


def _head(page: Page, path: str) -> str:
    """The tags of a page kept out of search, ready for its ``<head>``."""
    title, about, url = escape(page.title), escape(page.description), escape(f"{SITE_ORIGIN}/{path}")
    alt = escape(IMAGE_ALT)
    return f"""<title>{title}</title>
    <meta name="robots" content="noindex">
    <meta name="description" content="{about}">
    <link rel="canonical" href="{url}">
    <meta property="og:type" content="website">
    <meta property="og:site_name" content="Sheng Ji 升级">
    <meta property="og:url" content="{url}">
    <meta property="og:title" content="{title}">
    <meta property="og:description" content="{about}">
    <meta property="og:image" content="{IMAGE}">
    <meta property="og:image:width" content="1200">
    <meta property="og:image:height" content="630">
    <meta property="og:image:alt" content="{alt}">
    <meta name="twitter:card" content="summary_large_image">
    <meta name="twitter:title" content="{title}">
    <meta name="twitter:description" content="{about}">
    <meta name="twitter:image" content="{IMAGE}">
  """


def retagged(shell: str, page: Page, path: str) -> str:
    """``shell`` speaking for ``path``: its own page's tags and text give way
    to ``page``'s. Replacements are functions, so a backslash in a name is a
    backslash and never a group reference."""
    head, body = shell.partition("</head>")[::2]
    head = _PAGE_TAGS.sub("", head).rstrip() + "\n    " + _head(page, path)
    body = _MAIN.sub(lambda _: page.heading, body, count=1).replace(' aria-current="page"', "")
    waiting = (f'<div id="root"><div class="boot">{page.heading}<div class="boot-status" role="status">Loading…</div>'
               '<div class="boot-intro"><p><a href="/ladder">Bot ladder</a></p></div></div></div>')
    return head + "</head>" + _ROOT.sub(lambda _: waiting, body, count=1)


def _title_h1(name: str) -> str:
    return f'<h1 class="large-title ladder-title"><bdi>{escape(name)}</bdi></h1>'


START = Page("Build a bot · Sheng Ji",
             "Write a Sheng Ji bot in Python, test it offline, then put it on the ladder. No account needed.",
             '<div class="ladder-head"><div><h1 class="large-title ladder-title">Build a bot <span class="tag">Beta</span></h1>'
             '<p class="lead">Write a Sheng Ji bot in Python, test it offline, then put it on the ladder. No account needed.</p></div>'
             f'<a class="btn secondary wide" href="{REPO}">Get the code on GitHub</a></div>')
UNKNOWN_BOT = Page("Bot · Sheng Ji", "A bot on the Sheng Ji bot ladder.", '<h1 class="large-title ladder-title">Bot</h1>')
UNKNOWN_GAME = Page("Replay · Sheng Ji", "A replay from the Sheng Ji bot ladder.", "<h1>Replay</h1>")


def _count(n: int, unit: str) -> str:
    return f"{n} {unit}{'' if n == 1 else 's'}"


def bot_page(name: str, bot_id: str, board: list[dict[str, Any]] | None) -> Page:
    """``board`` is the standings, None when they could not be read."""
    entry = next((row for row in board or () if row["id"] == bot_id), None)
    if board is None:
        facts = "ratings and replays"
    elif entry is None:
        facts = "not on the board"
    elif entry["rank"] is None:
        facts = f"not ranked yet, {_count(entry['rounds'], 'counted round')}"
    else:
        facts = f"rank {entry['rank']}, rating {_whole(entry['rating'])}, {_count(entry['rounds'], 'counted round')}"
    return Page(f"{name} · Bot ladder · Sheng Ji", f"{name} on the Sheng Ji bot ladder: {facts}. Its finished games are there to replay.",
                _title_h1(name))


def game_page(names: list[str], rounds: int, number: int | None) -> Page:
    us, them = f"{names[0]} & {names[2]}", f"{names[1]} & {names[3]}"
    if number is None:
        return Page(f"{us} vs {them} · Replay · Sheng Ji",
                    f"Replay of a Sheng Ji bot ladder game, {us} against {them}: {_count(rounds, 'finished round')}, each to watch card by card.",
                    f"<h1>{escape(us)} vs {escape(them)}</h1>")
    return Page(f"Round {number} · Replay · Sheng Ji",
                f"Round {number} of a Sheng Ji bot ladder game, {us} against {them}, card by card.",
                f"<h1>Round {number}: {escape(us)} vs {escape(them)}</h1>")


async def _bot(ladder: Ladder, bot_id: str) -> Page:
    bot = await ladder.db(partial(ladder.store.bot, bot_id))
    if bot is None or bot.status != "active":
        return UNKNOWN_BOT
    return bot_page(bot.name, bot_id, await ladder.standings())


def _game(ladder: Ladder, game_id: str, number: int | None) -> Page:
    """A finished game's page; a running game's names stay out of it."""
    row = ladder.store.game(game_id)
    if row is None or row.status != "finished":
        return UNKNOWN_GAME
    names = [bot.name if (bot := ladder.store.bot(b)) else b for b in row.seats]
    return game_page(names, len(ladder.store.rounds(game_id)), number)


async def _own_words(ladder: Ladder, path: str) -> Page:
    kind, _, rest = path.removeprefix("ladder/").partition("/")
    if kind == "start":
        return START
    ident, _, number = rest.partition("/")
    if kind == "bots":
        return await _or(partial(_bot, ladder, ident), UNKNOWN_BOT)
    return await _or(lambda: ladder.db(partial(_game, ladder, ident, int(number) if number else None)), UNKNOWN_GAME)


async def _or[T](read: Callable[[], Awaitable[T]], fallback: T) -> T:
    """What ``read`` finds, or ``fallback``: the page's script can still load
    the data, so a store that fails must not take the page down."""
    try:
        return await read()
    except Exception:
        log.exception("ladder page data unavailable")
        return fallback


async def ladder_page(ladder: Ladder, shell: Path, path: str) -> Response:
    """The page at ``path`` (no leading slash), built from ``shell``."""
    try:
        page = shell.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return Response(status_code=404, headers={"Cache-Control": "no-store"})
    path = path.rstrip("/")
    if path == "ladder":
        bots = await ladder.standings()
        table = "" if bots is None else standings_html(bots, ladder.now(), await ladder.people.average())      # None: they could not be read
        return HTMLResponse(page.replace(_STANDINGS, table, 1), headers={"Cache-Control": "no-store"})
    return HTMLResponse(retagged(page, await _own_words(ladder, path), path),
                        headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"})
