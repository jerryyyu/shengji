"""Ratings for signed-in players: one Elo-style number per account, the
leaderboard and the My stats page.

Only rounds in a ranked room are rated (``ranked``), and only the ranked
queue makes one (``matched``), or Continue on a saved game that was ranked,
which carries on its saved game's rating segment and round numbers. Every
other room, Play bots and the casual queue's included, is unranked and
writes no rating at all.

Only signed-in human seats are rated. Bots never move: a bot seat counts
its level's anchor (``BOT_ANCHORS``): ``ADVANCED_BOT_RATING`` (1059 for the
release, 1100 for Advanced's own bot, ``advanced_bot``), or
``STANDARD_BOT_RATING`` or ``BEGINNER_BOT_RATING`` (1000) when
it played Standard or Beginner (``ranked_bots``: opponents chosen for an even
game by the hidden ``users.skill``; which seats did is settled before the
round's first card). A guest seat (a person with no account, in a
queue-matched room) counts ``GUEST_RATING`` (800, a new account's start) and
is never rated itself, so solo games against bots, games
with a partner and mixed tables share one scale. A round with a guest rates
every signed-in player in it in full. Nothing here reads or changes a game decision;
the hooks only observe the room at a round's start, at an explicit leave and
at the round's end.

Every seat's rating and kind (account, bot, guest) is read when the round
starts, and the round is rated from that record: a seat that changes hands
mid-round changes nobody's result, and the newcomer is rated from the next
round.

One rated round, for each rated account on team ``t``:

* team strength ``R_t`` is the mean of the two seats' ratings (a bot seat
  its level's anchor, ``BOT_ANCHORS``; a guest seat ``GUEST_RATING``; an
  account's seat that is not rated in the round, such as one disconnected
  when it started, that account's own rating as the round started; a
  partner bot is always Advanced, and counts ``ADVANCED_BOT_RATING``, or
  ``RELAXED_PARTNER_RATING`` beside two Standard or Beginner opponents), plus
  a banker advantage for the banker's team:
  ``BANKER_ADVANTAGE_DECLARED`` when the round started with no banker and the
  deal went to a declarer (a new game's first round), otherwise
  ``BANKER_ADVANTAGE_PRESET`` (the banker carried from the previous round's
  result, or from a resumed game's saved state). Which one applies is read
  when the round starts;
* expected score ``E = 1 / (1 + 10 ** ((R_opp - R_t) / 400))``;
* actual score ``S`` from the round's level change (``round_score``): the
  winner of ``n`` levels scores ``0.5 + min(n, 3) / 6`` (1 level 0.667,
  2 levels 0.833, 3 or more 1.0) and the loser ``1 - S``; attackers who take
  the deal without going up a level (80 to 115 points) score
  ``TAKEOVER_WIN_SCORE`` and the bankers ``1 - TAKEOVER_WIN_SCORE``;
* ``delta = K * (S - E)`` with one ``K`` for every rated account.
* a round played out moves the rating by at least ``MIN_MOVE`` either way:
  a win gains at least that much and a loss costs at least that much; a
  loss costs at most ``MAX_LOSS``. A win has no upper cap. A leave is never
  positive and costs at most ``MAX_LEAVE_LOSS``.

Partners share ``R_t``, ``E``, ``S`` and ``K``, so they move by the same
amount, except when one of them is capped: a partner who abandons the round
scores at most ``LEAVER_SCORE_CAP`` (below) and never gains rating, so after a win that partner gains less than
the other, or nothing.

Abandoning: a signed-in player who leaves a round in play (``leave_room``),
or whose seat the bot takes over after a disconnect and who has not
returned by the round's end, is rated on that round's real result (a bot
finished their hand) with the score capped at ``LEAVER_SCORE_CAP``: a loss
counts as it happened, a win counts no better than a draw, and the rating
change is never positive. Leaving can then never earn more than playing on,
never earns rating at all, and costs no more than the real result.
Later rounds they are absent from are not rated at all.

A newcomer who takes a seat mid-round and leaves (or abandons) that same
round, in which they were not rated, carries nothing from it: they took the
hand as it was dealt to someone else, so their next rated round, anywhere,
is scored in full. Leaving costs them only the queue's bar on that table and,
at a ranked table, its queue cooldown (``server._joined_leave_penalty``).
From their first rated round on, the rules above apply to them as to anyone.

Writes run on one worker thread in a single transaction per round; a
storage failure is logged and never reaches the game. Once a round's update
is stored, the room is broadcast again so each rated seat's round-end
screen gains its own rating line (``round_payload``).
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from collections.abc import Collection, Iterable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from . import accounts, advanced_bot, boards, rings

log = logging.getLogger(__name__)

START_RATING = accounts.START_RATING
# The rating scale's fixed point, which Standard and Beginner bot seats count.
# A bot seat counts its level's anchor (``BOT_ANCHORS``).
BOT_RATING = 1000.0
# A guest has no rating; in a ranked room their seat counts as a new
# account's start, for the bots' level (``ranked_bots``), for seating
# (``matchmaking``) and in the team strength of the rated players at the table.
GUEST_RATING = 800.0
# A bot seat playing Standard at a ranked table (``ranked_bots``) is rated
# at the scale's fixed point. The measured strength gap
# (S142: +0.470 levels/round, about 59 Elo in this model) is deliberately
# not applied.
STANDARD_BOT_RATING = BOT_RATING
# A bot seat playing Beginner (``ranked_bots``) is
# rated at the same anchor too, for the same reason; its measured gap below
# Standard is not applied either.
BEGINNER_BOT_RATING = BOT_RATING
# The release's bot counts Standard's anchor plus the measured gap between
# them: 1000 + 0.47 levels/round at 125.5 Elo per level/round = 1059. The
# ladder pins House R56 here (``ladder.ratings.ANCHORS``).
RELEASE_BOT_RATING = 1059.0
# A bot seat playing Advanced (every partner bot, and the opponents of a table
# above the relaxed lines) counts the release's rating, or Advanced's own
# bot's while ``advanced_bot.SETTING`` names one: 0.305 levels/round stronger
# than the release (1097), rounded.
ADVANCED_BOT_RATING = 1100.0 if advanced_bot.chosen() else RELEASE_BOT_RATING
# A person's partner bot beside Standard or Beginner opponents plays Advanced
# and counts what its opponents count, so a player at those levels is not
# charged for a stronger partner: at 1000, a win and a loss by the same
# margin move the rating equally.
RELAXED_PARTNER_RATING = BOT_RATING
# The anchor of a bot seat by the level it plays; ``seat_anchor`` reads it,
# and the leaderboard payload lists it (``leaderboard``).
BOT_ANCHORS = {"advanced": ADVANCED_BOT_RATING, "standard": STANDARD_BOT_RATING,
               "beginner": BEGINNER_BOT_RATING}
# Every account also has a hidden skill, which alone chooses a ranked table's
# opponents (``ranked_bots``) and is shown nowhere. It starts at the typical
# player's strength, counts bots at their measured strengths below rather than
# at the rating's anchors, and moves by ``skill_k * (S - E)`` with no minimum
# or cap: the friendlier points of the rating would make it drift upwards.
START_SKILL = accounts.START_SKILL
# Measured levels/round against Standard at 125.5 Elo per level/round.
BOT_SKILL = {"advanced": 1110.0 if advanced_bot.chosen() else 1073.0, "standard": 1000.0, "beginner": 927.0}
# The skill's K falls from the sum towards ``SKILL_K``, halving the rest every
# ``SKILL_HALF_ROUNDS``: one round is mostly luck, and players differ little.
SKILL_K, SKILL_K_NEW, SKILL_HALF_ROUNDS = 10.0, 30.0, 20.0
# Holding the deal (the kitty, the first lead and the defence threshold of
# 80) is worth this much team strength: each value is the banker team's mean
# round score between equal teams in self-play, as an Elo offset. A banker who
# won the deal by declaring usually also holds the trumps, so that edge is
# about twice a preset banker's.
BANKER_ADVANTAGE_DECLARED = 80.0
BANKER_ADVANTAGE_PRESET = 40.0
PROVISIONAL_ROUNDS = 20   # the "new" label only, over finished online rounds (``users.online_rounds``); one K
K = 40.0
# Attackers who reach 80 to 115 points take the deal but gain no level.
TAKEOVER_WIN_SCORE = 0.6
LEAVER_SCORE_CAP = 0.5
MAX_SCORED_LEVELS = 3
# Every rated round a player plays out moves their rating by at least this
# much: a win never shows +0 or less, a loss never shows less than this.
# A leave is exempt (it is never positive; see ``LEAVER_SCORE_CAP``).
MIN_MOVE = 3.0
# A round played out costs at most this much.
MAX_LOSS = 12.0
# A leave costs at most this much; it is above MAX_LOSS so leaving a lost round
# is never cheaper than playing it out.
MAX_LEAVE_LOSS = 15.0

# What a seat held when the round started: a connected signed-in account, a
# bot, a guest (a person with no account), or an account not at the table.
ACCOUNT, BOT, GUEST, ABSENT = "account", "bot", "guest", "absent"

WEEK_SECONDS = 7 * 86400
LEADERBOARD_SIZE = 100
HISTORY_POINTS = 200
RECENT_GAMES = 10
BOT_ANCHOR_NAME = "Sheng Ji bot"

_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ratings")
# Broadcast tasks are kept until done; the loop holds only weak references.
_TASKS: set[asyncio.Task] = set()


# ------------------------------------------------------------------- maths
def expected_score(team: float, opponents: float) -> float:
    return 1.0 / (1.0 + 10.0 ** ((opponents - team) / 400.0))


def round_score(won: bool, level_change: int) -> float:
    """The actual score of one team for a round it won or lost by
    ``level_change`` levels (the engine's ``RoundResult.level_change``)."""
    if level_change <= 0:
        winner = TAKEOVER_WIN_SCORE
    else:
        winner = 0.5 + min(level_change, MAX_SCORED_LEVELS) / (2 * MAX_SCORED_LEVELS)
    return winner if won else 1.0 - winner


def is_provisional(rated_rounds: int) -> bool:
    return rated_rounds < PROVISIONAL_ROUNDS


def k_factor(rated_rounds: int = 0, provisional_opponent: bool = False) -> float:
    """One ``K`` for every rated account. The arguments are kept so callers
    and stored events stay as they are."""
    return K


def skill_k(skill_rounds: int) -> float:
    return SKILL_K + SKILL_K_NEW * 0.5 ** (skill_rounds / SKILL_HALF_ROUNDS)


def bounded_delta(raw: float, won: bool, leaver: bool) -> float:
    """A round's rating change from its raw ``K * (S - E)``: a leaver's is
    never positive and costs at most ``MAX_LEAVE_LOSS``; a round played out
    moves at least ``MIN_MOVE`` either way and a loss costs at most
    ``MAX_LOSS``."""
    if leaver:
        return max(min(raw, 0.0), -MAX_LEAVE_LOSS)
    if won:
        return max(raw, MIN_MOVE)
    return max(min(raw, -MIN_MOVE), -MAX_LOSS)


def banker_advantage(banker_declared: bool) -> float:
    return BANKER_ADVANTAGE_DECLARED if banker_declared else BANKER_ADVANTAGE_PRESET


def team_strengths(seat_ratings: list[float], banker_team: int,
                   banker_declared: bool = False) -> tuple[float, float]:
    """Mean seat rating per team (seats 0 and 2 are team 0), with the
    banker's team raised by ``banker_advantage``."""
    strengths = [(seat_ratings[t] + seat_ratings[t + 2]) / 2.0 for t in (0, 1)]
    strengths[banker_team] += banker_advantage(banker_declared)
    return strengths[0], strengths[1]


# ------------------------------------------------------------------- store
class Standing(NamedTuple):
    """An account's numbers at one moment."""
    rating: float
    rated_rounds: int
    skill: float = START_SKILL
    skill_rounds: int = 0


_STANDING = "rating, rated_rounds, skill, skill_rounds"


def _standing(row: Mapping[str, Any]) -> Standing:
    return Standing(float(row["rating"]), int(row["rated_rounds"]), float(row["skill"]), int(row["skill_rounds"]))


@dataclass
class Participant:
    user_id: int
    seat: int
    abandoned: bool = False


@dataclass
class RoundRecord:
    """What one finished round contributes, captured on the event loop."""
    game_id: str
    round_no: int
    banker_team: int
    winner_team: int
    level_change: int
    point_scored: bool
    # seat -> the account connected there when the round started
    start_accounts: dict[int, int]
    seat_names: list[str]
    seat_bots: list[bool]
    participants: list[Participant]
    # {account: ``Standing``} read when the round started
    # (``read_standing``); a missing or failed read falls back to the
    # accounts' stored numbers at write time
    standing: Future | Mapping[int, Standing] | None = None
    # the round started with no banker, so a declarer took the deal
    banker_declared: bool = False
    # each seat's rating when no rated account held it at the round's start:
    # ``seat_anchor``: a bot's ``bot_anchor``, ``GUEST_RATING`` for a
    # guest or an account's seat
    seat_anchors: list[float] | None = None
    # each seat's skill when no rated account held it: ``bot_skill``, or
    # ``START_SKILL`` for a person
    seat_skills: list[float] | None = None
    # seat -> the account seated there when the round started, connected or
    # not; an account's seat not rated in this round counts that account's
    # own rating (``standing``, else its stored one), or its anchor when the
    # account no longer exists
    seat_accounts: dict[int, int] = field(default_factory=dict)
    # the round's end as the room saw it (``accounts.round_finish``): its play
    # days are written from this, the same facts the saved-game writer uses
    finish: accounts.RoundFinish | None = None


def read_standing(store: accounts.Store, user_ids: list[int]) -> dict[int, Standing]:
    """Each existing account's ``Standing``."""
    out: dict[int, Standing] = {}
    with closing(store._open()) as conn:
        for uid in user_ids:
            row = conn.execute(f"SELECT {_STANDING} FROM users WHERE id = ?", (uid,)).fetchone()
            if row is not None:
                out[uid] = _standing(row)
    return out


def _frozen(standing: Any) -> Mapping[int, Standing]:
    if standing is None:
        return {}
    if not isinstance(standing, Future):
        return standing
    # The read was queued on the ratings worker before this round's write,
    # so on that worker it is always done; never wait on it there.
    if not standing.done() or standing.cancelled() or standing.exception() is not None:
        log.warning("round-start rating read unavailable; using stored ratings")
        return {}
    return standing.result()


def apply_round(store: accounts.Store, rec: RoundRecord,
                now: float | None = None) -> dict[int, dict]:
    """Rate one round in one transaction; returns ``{user_id: {rating,
    delta}}`` for the accounts rated. A round already stored for an account
    is skipped, so a retried write cannot rate it twice; an account that no
    longer exists is skipped too.

    Team strengths and the provisional test use each participant's numbers
    from the round's start; a seat whose start account is not rated in this
    round counts that account's own rating (``seat_accounts``), and any other
    seat its anchor (``seat_anchors``, from ``seat_anchor``)."""
    t = int(now if now is not None else time.time())
    # a round is dated by the room's finish, which its play days use too, not
    # by when this worker reaches it
    finished = int(rec.finish.at) if rec.finish is not None else t
    frozen = _frozen(rec.standing)
    with closing(store._open()) as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            ids = {p.user_id for p in rec.participants}
            users: dict[int, Mapping[str, Any]] = {}
            for uid in ids:
                row = conn.execute(f"SELECT {_STANDING} FROM users WHERE id = ?",
                                   (uid,)).fetchone()
                if row is not None:
                    users[uid] = row
            at_start = {uid: frozen.get(uid, _standing(row))
                        for uid, row in users.items()}
            anchors = rec.seat_anchors or [BOT_RATING] * 4
            skill_anchors = rec.seat_skills or [START_SKILL] * 4
            seat_ratings = []
            seat_skills = []
            for s in range(4):
                u = rec.start_accounts.get(s)
                if u in at_start:
                    seat_ratings.append(at_start[u].rating)
                    seat_skills.append(at_start[u].skill)
                    continue
                # read inside this transaction: an account deleted since the
                # round-start read counts its anchor, not that read's rating
                held = rec.seat_accounts.get(s)
                row = (conn.execute(f"SELECT {_STANDING} FROM users WHERE id = ?", (held,)).fetchone()
                       if held is not None else None)
                if row is None:
                    seat_ratings.append(anchors[s])
                    seat_skills.append(skill_anchors[s])
                else:
                    standing = frozen.get(held, _standing(row))
                    seat_ratings.append(standing.rating)
                    seat_skills.append(standing.skill)
            strengths = team_strengths(seat_ratings, rec.banker_team, rec.banker_declared)
            skills = team_strengths(seat_skills, rec.banker_team, rec.banker_declared)
            provisional = {uid for uid, at in at_start.items() if is_provisional(at.rated_rounds)}
            out: dict[int, dict] = {}
            for p in rec.participants:
                row = users.get(p.user_id)
                if row is None:
                    continue
                if conn.execute(
                        "SELECT 1 FROM rating_events WHERE game_id = ? AND round_no = ? AND user_id = ?",
                        (rec.game_id, rec.round_no, p.user_id)).fetchone():
                    continue
                team = p.seat % 2
                won = rec.winner_team == team
                exp = expected_score(strengths[team], strengths[1 - team])
                actual = round_score(won, rec.level_change)
                if p.abandoned:
                    actual = min(actual, LEAVER_SCORE_CAP)
                k = k_factor(at_start[p.user_id].rated_rounds, bool(provisional - {p.user_id}))
                before = float(row["rating"])
                delta = bounded_delta(k * (actual - exp), won, p.abandoned)
                after = before + delta
                skill, skill_rounds = float(row["skill"]), int(row["skill_rounds"])
                skill_exp = expected_score(skills[team], skills[1 - team])
                partner = (p.seat + 2) % 4
                opponents = ((p.seat + 1) % 4, (p.seat + 3) % 4)
                conn.execute(
                    """INSERT INTO rating_events(game_id, round_no, user_id, created_at, team,
                           banker_team, won, levels, game_won, abandoned, expected, actual, k,
                           rating_before, rating_after, delta, partner, partner_bot,
                           opponents_bots, skill_before, skill_expected)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (rec.game_id, rec.round_no, p.user_id, finished, team,
                     # banker_team: 1 if this player's team was the banker team, else 0 (not an index).
                     1 if team == rec.banker_team else 0,
                     1 if won and not p.abandoned else 0,
                     rec.level_change if won else -rec.level_change,
                     1 if won and rec.point_scored and not p.abandoned else 0,
                     1 if p.abandoned else 0, exp, actual, k, before, after, delta,
                     rec.seat_names[partner], 1 if rec.seat_bots[partner] else 0,
                     sum(1 for s in opponents if rec.seat_bots[s]),
                     at_start[p.user_id].skill, skill_exp))
                # a round a bot finished for the player says little of their skill
                learned = 0 if p.abandoned else 1
                conn.execute(
                    """UPDATE users SET rating = ?, rated_rounds = rated_rounds + 1, skill = ?,
                           skill_rounds = ? WHERE id = ?""", (after, skill + learned * skill_k(skill_rounds) * (actual - skill_exp),
                                                         skill_rounds + learned, p.user_id))
                out[p.user_id] = {"rating": after, "delta": delta}
            if rec.finish is not None:
                accounts.write_round_finish(conn, rec.finish)
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    return out


def current_rating(store: accounts.Store, user_id: int) -> float | None:
    """An account's stored rating, or None when the account does not exist."""
    with closing(store._open()) as conn:
        row = conn.execute("SELECT rating FROM users WHERE id = ?", (user_id,)).fetchone()
    return float(row["rating"]) if row is not None else None


def set_visible(store: accounts.Store, user_id: int, visible: bool) -> bool:
    with closing(store._open()) as conn:
        return conn.execute("UPDATE users SET leaderboard_visible = ? WHERE id = ?",
                            (1 if visible else 0, user_id)).rowcount > 0


def _player_rows(conn, since: int) -> list[dict]:
    rows = conn.execute(
        """SELECT u.id, u.name, u.display_name, u.rating, u.rated_rounds, u.online_rounds,
                  u.leaderboard_visible, u.look_companion, u.look_colour, u.board,
                  COALESCE(SUM(CASE WHEN e.created_at >= ? THEN e.delta END), 0) AS week_delta,
                  COUNT(CASE WHEN e.created_at >= ? THEN 1 END) AS week_rounds,
                  COUNT(CASE WHEN e.created_at < ? THEN 1 END) AS earlier_rounds,
                  (SELECT p.rating_after FROM rating_events p
                   WHERE p.user_id = u.id AND p.created_at < ?
                   ORDER BY p.created_at DESC, p.id DESC LIMIT 1) AS rating_then,
                  AVG(e.levels) AS levels_per_round
           FROM users u JOIN rating_events e ON e.user_id = u.id
           GROUP BY u.id""", (since, since, since, since)).fetchall()
    players = [dict(r) for r in rows]
    players.sort(key=lambda r: (-r["rating"], -r["rated_rounds"], r["id"]))
    return players


def _week_rank_moves(players: list[dict]) -> dict[int, int]:
    """Places each player moved on the This week list since the week began:
    (rank a week ago) - (rank now), positive for up. ``players`` is the week's
    list in current order. A week ago it held only the players who had a rated
    round before the week, ordered by the rating they had then with the same
    tie-break (rounds rated by then, then id); a player new this week has no
    entry. Ranks count only visible players, as the list does.

    The rating then is the stored ``rating_after`` of the last round before
    the week, not ``rating - week_delta``: float subtraction of the summed
    deltas can split two equal stored ratings and skip the tie-break."""
    def then(r: dict) -> tuple:
        return (-r["rating_then"], -(r["rated_rounds"] - r["week_rounds"]), r["id"])

    earlier = sorted((r for r in players if r["earlier_rounds"] > 0), key=then)
    moves = {}
    for r in earlier:
        before, now = _rank_of(earlier, r["id"]), _rank_of(players, r["id"])
        if before is not None and now is not None:
            moves[r["id"]] = before - now
    return moves


def day_streak(days_desc: Iterable[int], today: int) -> int:
    """Consecutive play days ending today or yesterday (``today`` and the
    days are ``accounts.et_day`` numbers, ``days_desc`` distinct and newest
    first). A day with no finished round ends the streak; a streak not yet
    extended today still counts until today is over."""
    streak = 0
    expect = None
    for day in days_desc:
        if day > today:
            continue
        if expect is None:
            if day < today - 1:
                return 0
            expect = day
        if day != expect:
            break
        streak += 1
        expect = day - 1
    return streak


def _streaks(conn, user_ids: Iterable[int], today: int) -> dict[int, int]:
    """``day_streak`` of each account, reading each one's play days newest
    first only until the first gap."""
    out = {}
    for uid in set(user_ids):
        days = (r[0] for r in conn.execute(
            "SELECT day FROM play_days WHERE user_id = ? AND day <= ? ORDER BY day DESC",
            (uid, today)))
        out[uid] = day_streak(days, today)
    return out


def _public_row(row: Mapping[str, Any], rank: int | None, you: bool,
                moves: Mapping[int, int] | None = None,
                owned: Mapping[int, frozenset[str]] | None = None,
                streaks: Mapping[int, int] | None = None) -> dict:
    """One leaderboard row: the display name, the look (``accounts.shown_look``
    held to the account's products in ``owned``) and numbers only, never the
    account id or email. ``streak`` is the account's day streak
    (``day_streak``) over its online rounds; ``active_this_week`` says it
    had a rated round in the last seven days."""
    return {
        "rank": rank,
        "name": accounts.effective_name(row) or "Player",
        "rating": int(round(row["rating"])),
        "rounds": int(row["rated_rounds"]),
        "levels_per_round": round(float(row["levels_per_round"] or 0.0), 2),
        "week_rank_move": moves.get(row["id"]) if moves is not None else None,
        "provisional": int(row["online_rounds"]) < PROVISIONAL_ROUNDS,
        "you": you,
        "look": accounts.shown_look(row, (owned or {}).get(row["id"], frozenset())),
        "streak": (streaks or {}).get(row["id"], 0),
        "active_this_week": int(row["week_rounds"]) > 0,
    }


def _rank_of(population: list[dict], user_id: int) -> int | None:
    """1 + the visible players ahead of ``user_id`` (``population`` is sorted);
    an opted-out viewer still learns where they would stand."""
    ahead = 0
    for row in population:
        if row["id"] == user_id:
            return ahead + 1
        if row["leaderboard_visible"]:
            ahead += 1
    return None


def _period_rows(players: list[dict], period: str) -> tuple[list[dict], dict[int, int] | None]:
    """The period's population and its rank moves: everyone with a rated
    round ("all"), or with one in the last seven days ("week")."""
    if period == "week":
        players = [r for r in players if r["week_rounds"] > 0]
        return players, _week_rank_moves(players)
    return players, None


def _shown(players: list[dict]) -> list[dict]:
    """The rows a leaderboard shows: the top ``LEADERBOARD_SIZE`` visible players."""
    return [r for r in players if r["leaderboard_visible"]][:LEADERBOARD_SIZE]


def listed_ids(store: accounts.Store, now: float | None = None) -> set[int]:
    """The accounts the leaderboard shows now, in either period: a replay
    names exactly these players (``spectate``)."""
    t = int(now if now is not None else time.time())
    with closing(store._open()) as conn:
        players = _player_rows(conn, t - WEEK_SECONDS)
    return {int(r["id"]) for period in ("all", "week") for r in _shown(_period_rows(players, period)[0])}


def leaderboard(store: accounts.Store, period: str, viewer: int | None,
                now: float | None = None) -> dict:
    """The top ``LEADERBOARD_SIZE`` visible players by current rating, among
    everyone with a rated round ("all", the one board the web shows) or a
    rated round in the last seven days ("week", kept for older clients), plus
    the viewer's own row wherever it ranks. Only weekly rows have a
    ``week_rank_move``. Every row carries ``streak`` (``day_streak``), read only
    for the rows returned, ``active_this_week`` and any ring (``rings.worn``)."""
    t = int(now if now is not None else time.time())
    with closing(store._open()) as conn:
        players = _player_rows(conn, t - WEEK_SECONDS)
        players, moves = _period_rows(players, period)
        shown = _shown(players)
        mine = next((r for r in players if r["id"] == viewer), None) if viewer is not None else None
        returned = [*shown, *([mine] if mine else [])]
        streaks = _streaks(conn, [r["id"] for r in returned], accounts.et_day(t))
    worn = rings.worn(store, returned, viewer)
    # a sold companion shows only while its account still owns it
    sold = [r["id"] for r in returned if accounts.sold_look(r)]
    owned = store.owned_by(sold) if sold else {}
    top = [_public_row(r, i + 1, r["id"] == viewer, moves, owned, streaks) | worn.get(r["id"], {})
           for i, r in enumerate(shown)]
    me = None
    if mine is not None:
        me = _public_row(mine, _rank_of(players, mine["id"]), True, moves, owned, streaks) | worn.get(mine["id"], {})
        me["visible"] = bool(mine["leaderboard_visible"])
    # ``anchor`` is the served bot, which plays every partner seat; the
    # relaxed levels' anchors are listed by level
    return {"period": period, "players": top, "me": me,
            "anchor": {"name": BOT_ANCHOR_NAME, "rating": int(ADVANCED_BOT_RATING)},
            "anchors": {level: int(r) for level, r in BOT_ANCHORS.items()}}


def _pct(wins: int, n: int) -> float | None:
    return round(100.0 * wins / n, 1) if n else None


def stats(store: accounts.Store, user_id: int, now: float | None = None) -> dict | None:
    """The My stats payload for one account, or None for an unknown one."""
    t = int(now if now is not None else time.time())
    with closing(store._open()) as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            return None
        user = dict(row)
        events = [dict(r) for r in conn.execute(
            "SELECT * FROM rating_events WHERE user_id = ? ORDER BY created_at, id", (user_id,))]
        players = _player_rows(conn, t - WEEK_SECONDS)
        day_streak_now = _streaks(conn, [user_id], accounts.et_day(t))[user_id]
    n = len(events)
    wins = sum(e["won"] for e in events)
    defending = [e for e in events if e["banker_team"]]
    attacking = [e for e in events if not e["banker_team"]]
    streak = best = 0
    for e in events:
        streak = streak + 1 if e["won"] else 0
        best = max(best, streak)
    # ``history`` is the rating before the first of the last HISTORY_POINTS
    # rounds, then the rating after each; ``history_at`` is the same length,
    # each point's unix time: a round's own time, and for the starting point
    # the round before it (or, with none, the first round's own time)
    history: list[int] = []
    history_at: list[int] = []
    if events:
        tail = events[-HISTORY_POINTS:]
        before = events[-len(tail) - 1] if len(events) > len(tail) else tail[0]
        history = [int(round(tail[0]["rating_before"]))]
        history += [int(round(e["rating_after"])) for e in tail]
        history_at = [int(before["created_at"])] + [int(e["created_at"]) for e in tail]
    games: dict[str, dict] = {}
    for e in events:
        g = games.setdefault(e["game_id"], {"started_at": e["created_at"], "rounds": 0,
                                            "delta": 0.0, "games_won": 0})
        g["ended_at"] = e["created_at"]
        g["_last_event"] = e["id"]
        g["rounds"] += 1
        g["delta"] += e["delta"]
        g["games_won"] += e["game_won"]
        g["partner"] = None if e["partner_bot"] else e["partner"]
        g["partner_bot"] = bool(e["partner_bot"])
        g["opponents_bots"] = e["opponents_bots"]
    # Events share a whole-second timestamp, so the last event's id breaks ties:
    # within a second, the game that ended later still lists first.
    recent = sorted(games.values(), key=lambda g: (g["ended_at"], g["_last_event"]),
                    reverse=True)[:RECENT_GAMES]
    for g in games.values():
        del g["_last_event"]
    for g in recent:
        g["delta"] = int(round(g["delta"]))
    week_delta = sum(e["delta"] for e in events if e["created_at"] >= t - WEEK_SECONDS)
    return {
        "name": accounts.effective_name(user) or "Player",
        "rating": int(round(user["rating"])),
        "rank": _rank_of(players, user_id) if n else None,
        "rounds": n,
        "provisional": int(user["online_rounds"]) < PROVISIONAL_ROUNDS,
        "levels_per_round": round(sum(e["levels"] for e in events) / n, 2) if n else None,
        "won_pct": _pct(wins, n),
        "defender_won_pct": _pct(sum(e["won"] for e in defending), len(defending)),
        "attacker_won_pct": _pct(sum(e["won"] for e in attacking), len(attacking)),
        "best_streak": best,
        # the leaderboard row's ``streak``: the same number on Me
        "day_streak": day_streak_now,
        "games_won": sum(e["game_won"] for e in events),
        # rated rounds the account's team won, as ``Store.ranked_wins`` counts them
        "rounds_won": wins,
        "week_delta": int(round(week_delta)),
        "history": history,
        "history_at": history_at,
        "recent_games": recent,
        "visible": bool(user["leaderboard_visible"]),
    }


# -------------------------------------------------------------- room hooks
@dataclass
class RoomRatings:
    """Server-only rating state of one room's game; it enters no log record,
    and a state frame carries only the receiving seat's own line."""
    game_id: str
    round_no: int = 0
    # games completed at this table; a rated round's game id is the table id
    # plus this count, so each game to a held Ace is its own Recent games row
    game_no: int = 0
    # seat -> account connected there when the round started
    present: dict[int, int] = field(default_factory=dict)
    # seat -> ACCOUNT, BOT, GUEST or ABSENT when the round started
    kinds: list[str] = field(default_factory=list)
    # seat -> the rating it counts when no rated account holds it, read when
    # the round started (``RoundRecord.seat_anchors``)
    anchors: list[float] = field(default_factory=list)
    # seat -> the skill it counts likewise (``RoundRecord.seat_skills``)
    skills: list[float] = field(default_factory=list)
    # seat -> account seated there when the round started, connected or not
    # (``RoundRecord.seat_accounts``)
    seated: dict[int, int] = field(default_factory=dict)
    # the round started with no banker (``round_start`` banker null), so the
    # deal goes to whoever declares; a carried or resumed banker is preset
    banker_declared: bool = False
    # the present accounts' ``Standing`` as the round started,
    # read on the ratings worker behind the previous round's write
    standing: Future | None = None
    # account -> seat it left from while the round was in play
    left: dict[int, int] = field(default_factory=dict)
    # account -> {"round", "rating", "delta", "game_delta"} of its latest rated round
    last: dict[int, dict] = field(default_factory=dict)
    # account -> rating change since the current game (to a held Ace) began
    game_delta: dict[int, float] = field(default_factory=dict)
    # A table continuing a saved game: the game rounds played before it, so
    # this table's round n is rated as game round n + round_offset.
    round_offset: int = 0


def _guarded(fn):
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except Exception:           # noqa: BLE001 - ratings never break a game
            log.exception("rating hook %s failed; gameplay continues", fn.__name__)
            return None
    wrapper.__name__ = fn.__name__
    wrapper.__doc__ = fn.__doc__
    return wrapper


def _signed_in(seat: Any) -> int | None:
    uid = seat.user_id
    if seat.is_bot or uid is None or accounts.is_deleted(uid):
        return None
    return uid


def ranked(room: Any) -> bool:
    """Whether the room's rounds are rated: a matched room (the ranked
    queue's, or a ranked saved game continued)."""
    return bool(getattr(room, "matched", False))


@_guarded
def start(room: Any) -> None:
    """At ``start_game``, after the saved-game link (whose id it reuses). An
    unranked room gets no rating state, so none of its rounds is rated."""
    room.ratings = None
    if not ranked(room):
        return
    link = getattr(room, "saved_game", None)
    room.ratings = RoomRatings(game_id=link.id if link is not None else secrets.token_hex(16))
    resume = getattr(room, "resume", None) or {}
    if link is not None and link.round_offset and link.id == resume.get("game_id"):
        # a continued game: its rated segment, round numbers and the
        # creator's change in the segment so far carry on
        room.ratings.round_offset = link.round_offset
        room.ratings.game_no = int(resume.get("game_no") or 0)
        uid = _signed_in(room.seats[resume["seat"]])
        if uid is not None:
            room.ratings.game_delta[uid] = float(resume.get("game_delta") or 0.0)
    round_started(room)


def seat_anchor(seat: Any, bot: float = ADVANCED_BOT_RATING) -> float:
    """A seat's rating when no rated account holds it: a bot's anchor ``bot``
    (``bot_anchor``), else ``GUEST_RATING``. That seat is a person,
    so an account's seat counts the account's own rating instead
    (``RoundRecord.seat_accounts``) and this only when the account is gone."""
    if seat.is_bot:
        return bot
    return GUEST_RATING


def bot_anchor(seat: int, relaxed: Collection[int], level: str) -> float:
    """What the bot at ``seat`` counts at a table whose ``relaxed`` seats play
    ``level``. Beside two relaxed opponents a partner counts
    ``RELAXED_PARTNER_RATING``; beside one of each it counts as Advanced: the same
    gap between the teams, so a round earns the same against either pair."""
    if seat in relaxed:
        return BOT_ANCHORS[level]
    return RELAXED_PARTNER_RATING if len(relaxed) == 2 else ADVANCED_BOT_RATING


def bot_skill(seat: int, relaxed: Collection[int], level: str) -> float:
    """The strength of the bot at ``seat`` at such a table."""
    return BOT_SKILL[level if seat in relaxed else "advanced"]


@_guarded
def round_started(room: Any) -> None:
    tracker: RoomRatings | None = getattr(room, "ratings", None)
    if tracker is None or room.game is None:
        return
    tracker.round_no = room.game.round_no
    tracker.left = {}
    tracker.present = {}
    tracker.seated = {}
    tracker.kinds = []
    tracker.standing = None
    tracker.banker_declared = room.round is not None and room.round.banker is None
    # the seats playing a relaxed level (``ranked_bots.SeatLevels``), server-only
    levels = getattr(room, "bot_levels", None)
    standard: Collection[int] = levels.standard if levels is not None else ()
    level = getattr(levels, "level", "standard")
    tracker.anchors = [seat_anchor(seat, bot_anchor(s, standard, level))
                       for s, seat in enumerate(room.seats)]
    tracker.skills = [bot_skill(s, standard, level) if seat.is_bot else START_SKILL
                      for s, seat in enumerate(room.seats)]
    for s, seat in enumerate(room.seats):
        uid = _signed_in(seat)
        if uid is not None:
            tracker.seated[s] = uid
        if uid is not None and seat.connected:
            tracker.present[s] = uid
            tracker.kinds.append(ACCOUNT)
        elif seat.is_bot:
            tracker.kinds.append(BOT)
        elif seat.user_id is None:
            tracker.kinds.append(GUEST)
        else:
            tracker.kinds.append(ABSENT)
    store = accounts.STORE
    if tracker.seated and store is not None:
        tracker.standing = _EXECUTOR.submit(read_standing, store,
                                            sorted(set(tracker.seated.values())))


@_guarded
def seat_left(room: Any, seat: int) -> None:
    """A player pressed Leave mid-game: while a round is in play, that round
    counts as abandoned unless they are back in the seat when it ends.

    Before their first card of a round is dealt they have seen nothing of it
    (a Leave sent from the round-end screen can land just after the others'
    Next round starts it), so they leave it unrated, as if they had left
    before it started."""
    tracker: RoomRatings | None = getattr(room, "ratings", None)
    if tracker is None or room.game is None or room.game.game_over:
        return
    rnd = room.round
    if rnd is None or rnd.phase == "round_end":
        return
    uid = _signed_in(room.seats[seat])
    if uid is None:
        return
    if rnd.phase == "deal" and not rnd.hands[seat]:
        if tracker.present.get(seat) == uid:
            del tracker.present[seat]
        return
    tracker.left[uid] = seat


def pending(room: Any) -> bool:
    """A round in play that rates someone when it ends: a room every human
    has left plays it out before closing, so a leaver is still rated on its
    real result."""
    tracker: RoomRatings | None = getattr(room, "ratings", None)
    if tracker is None or room.game is None or room.game.game_over:
        return False
    rnd = room.round
    if rnd is None or rnd.phase == "round_end":
        return False
    return any(not accounts.is_deleted(uid) for uid in tracker.present.values())


def participants(room: Any, tracker: RoomRatings) -> list[Participant]:
    """Who is rated for the round that just ended, and who abandoned it."""
    found: dict[int, Participant] = {}
    for s, seat in enumerate(room.seats):
        uid = _signed_in(seat)
        if uid is None or uid in found:
            continue
        if tracker.left.get(uid) == s and seat.connected:
            del tracker.left[uid]           # left and came back before the end
        if uid in tracker.left:
            continue
        if tracker.present.get(s) != uid:
            continue                        # sat down mid-round: rated from the next round
        if seat.connected:
            # Away at the end (the move timer handed every decision to the
            # bot) counts as leaving; back before the end does not.
            found[uid] = Participant(uid, s, abandoned=bool(getattr(seat, "away", False)))
        else:
            # Disconnected at the end: a blip inside the takeover window is
            # still their round; a bot playing on for them is an abandon.
            found[uid] = Participant(
                uid, s, abandoned=bool(seat.bot_announced or getattr(seat, "away", False)))
    for uid, s in tracker.left.items():
        if (uid not in found and tracker.present.get(s) == uid
                and not accounts.is_deleted(uid)):
            found[uid] = Participant(uid, s, abandoned=True)
    for s, uid in tracker.present.items():
        if uid not in found and not accounts.is_deleted(uid) and _signed_in(room.seats[s]) != uid:
            found[uid] = Participant(uid, s, abandoned=True)   # someone else holds the seat now
    # One account seated on both teams cannot be rated against itself.
    teams: dict[int, set[int]] = {}
    for s, seat in enumerate(room.seats):
        uid = _signed_in(seat)
        if uid is not None:
            teams.setdefault(uid, set()).add(s % 2)
    return [p for p in found.values() if len(teams.get(p.user_id, {p.seat % 2})) == 1]


def build_record(room: Any, tracker: RoomRatings, result: Any,
                 finish: accounts.RoundFinish | None = None) -> RoundRecord | None:
    rnd = room.round
    if rnd is None or rnd.banker is None or room.game is None:
        return None
    parts = participants(room, tracker)
    if not parts:
        return None
    rated = {p.user_id for p in parts}
    return RoundRecord(
        game_id=f"{tracker.game_id}/{tracker.game_no}",
        round_no=room.game.round_no + tracker.round_offset,
        banker_team=rnd.banker % 2, winner_team=int(result.winner_team),
        level_change=int(result.level_change), point_scored=bool(result.point_scored),
        start_accounts={s: uid for s, uid in tracker.present.items() if uid in rated},
        seat_names=[seat.name for seat in room.seats],
        seat_bots=[bool(seat.is_bot) for seat in room.seats],
        participants=parts, standing=tracker.standing,
        banker_declared=tracker.banker_declared,
        seat_anchors=list(tracker.anchors) or None, seat_skills=list(tracker.skills) or None,
        seat_accounts=dict(tracker.seated), finish=finish)


def _record_outcome(room: Any, tracker: RoomRatings, rec: RoundRecord,
                    out: dict[int, dict], game_over: bool) -> None:
    for uid, res in out.items():
        total = tracker.game_delta.get(uid, 0.0) + res["delta"]
        tracker.last[uid] = {"round": rec.round_no - tracker.round_offset,
                             "rating": res["rating"], "delta": res["delta"],
                             "game_delta": total}
        tracker.game_delta[uid] = total
    if rec.point_scored or game_over:
        tracker.game_delta = {}


async def _rebroadcast(room: Any, round_no: int) -> None:
    from . import server            # the room broadcast lives with the rooms
    async with room.lock:
        if (room.game is not None and room.game.round_no == round_no
                and room.round is not None and room.round.phase == "round_end"):
            await server.broadcast(room)


@_guarded
def round_ended(room: Any, result: Any, finish: accounts.RoundFinish | None = None) -> None:
    """Rate the round that just ended; ``finish`` is the room's one record of
    who played it out and when (``accounts.round_finish``)."""
    tracker: RoomRatings | None = getattr(room, "ratings", None)
    if tracker is None:
        return
    rec = build_record(room, tracker, result, finish or accounts.round_finish(room))
    game_over = bool(result.game_over)
    if result.point_scored or game_over:
        tracker.game_no += 1            # the same boundary that resets game_delta
    if rec is None:
        return
    store = accounts.STORE
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop is None:                # off the loop (scripts, unit tests): inline
        flush()                     # the round-start read first, as on the worker
        _record_outcome(room, tracker, rec, apply_round(store, rec), game_over)
        return

    def done(fut: "asyncio.Future[dict[int, dict]]") -> None:
        if fut.cancelled() or fut.exception() is not None:
            log.warning("rating write failed (%s); gameplay continues",
                        "cancelled" if fut.cancelled() else type(fut.exception()).__name__)
            return
        _record_outcome(room, tracker, rec, fut.result(), game_over)
        task = loop.create_task(_rebroadcast(room, rec.round_no - tracker.round_offset))
        _TASKS.add(task)
        task.add_done_callback(_TASKS.discard)

    loop.run_in_executor(_EXECUTOR, apply_round, store, rec).add_done_callback(done)


def flush(timeout: float = 10.0) -> None:
    """Block until every queued rating write has run (tests, shutdown)."""
    _EXECUTOR.submit(lambda: None).result(timeout=timeout)


def round_payload(room: Any, seat: int) -> dict:
    """The ``rating`` entry of one seat's ``round_result``: that seat's own
    account only, and nothing for a guest, a bot or a round not yet rated."""
    try:
        tracker: RoomRatings | None = getattr(room, "ratings", None)
        game = room.game
        if tracker is None or game is None or game.result is None:
            return {}
        uid = _signed_in(room.seats[seat])
        info = tracker.last.get(uid) if uid is not None else None
        if info is None or info["round"] != game.round_no:
            return {}
        line = {"rating": int(round(info["rating"])), "delta": int(round(info["delta"]))}
        if game.result.point_scored or game.result.game_over:
            line["game_delta"] = int(round(info["game_delta"]))
        return {"rating": line}
    except Exception:               # noqa: BLE001 - a state frame never fails on this
        log.exception("rating payload failed")
        return {}


# --------------------------------------------------------------------- API
router = APIRouter(prefix="/api")
LIMITER = accounts.RateLimiter(limit=120, window=60.0)


class Visibility(BaseModel):
    visible: bool


async def _viewer(request: Request) -> dict | None:
    if not LIMITER.allow(accounts.client_ip(request)):
        raise HTTPException(status_code=429, detail="Too many requests; try again in a minute.")
    store = accounts.STORE
    user = await store.run(store.session_user, request.cookies.get(accounts.COOKIE))
    if user is not None and accounts.is_deleted(int(user["id"])):
        return None
    return user


async def _required(request: Request) -> dict:
    user = await _viewer(request)
    if user is None:
        raise HTTPException(status_code=401, detail="Not signed in.")
    return user


@router.get("/leaderboard")
async def get_leaderboard(request: Request, period: str = "all") -> dict:
    if period not in ("week", "all"):
        raise HTTPException(status_code=400, detail="period must be week or all.")
    user = await _viewer(request)
    viewer = int(user["id"]) if user else None
    boards.saw_app(viewer, request.headers.get("user-agent"))
    return await accounts.STORE.run(leaderboard, accounts.STORE, period, viewer)


@router.get("/me/stats")
async def get_stats(request: Request) -> dict:
    user = await _required(request)
    store = accounts.STORE
    body = await store.run(stats, store, int(user["id"]))
    if body is None:
        raise HTTPException(status_code=401, detail="Not signed in.")
    return body


@router.post("/me/leaderboard-visibility")
async def post_visibility(body: Visibility, request: Request) -> dict:
    user = await _required(request)
    store = accounts.STORE
    await store.run(set_visible, store, int(user["id"]), body.visible)
    return {"visible": body.visible}


def register_ratings(app) -> None:
    app.include_router(router)
