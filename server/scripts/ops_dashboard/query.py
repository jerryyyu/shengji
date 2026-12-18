#!/usr/bin/env python3
"""Aggregate usage counts for the ops dashboard, run inside the Fly container.

The collector sends this file to ``python3 -`` over ``flyctl ssh console``
with two arguments, ``now`` and ``today_start`` (epoch seconds). It opens the accounts
database read-only (``mode=ro`` and ``PRAGMA query_only``) and runs every
database query inside one read transaction, so the counts come from one
consistent snapshot that includes rows the server has committed to its WAL. It
opens every other file for reading only and prints one JSON object of counts.
No email, account id, name, room code, IP or message text is printed: every
value is a count, a ratio or a timestamp, except the player-report rows: an
opaque id, room code, reason and the two seats' table names (``player_reports``).

Stdlib only, and cheap: the room-log scan reads only files changed in the last
30 days and parses only ``round_start`` lines; the bot-latency scan reads only
files changed since yesterday's start (or 48 h ago) and parses only completed
``model_search`` lines.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import sys
import time
from collections.abc import Iterable
from pathlib import Path

DAY = 86400
LIVE_WINDOW = 20 * 60
LOG_WINDOW_DAYS = 30
SIGNUP_DAYS = 30
COHORT_DAYS = 60


def _connect(db: Path) -> sqlite3.Connection:
    """A read-only connection that takes part in the server's WAL locking.

    It reads committed frames still in the server's ``-wal`` file. A reader
    never blocks the server's writers; while its read transaction is open, a
    checkpoint cannot reset the WAL past the reader's snapshot, which lasts
    for the ~0.1 s of this query. ``immutable=1`` is wrong here: it skips the
    WAL and all locking on a file the server is changing."""
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2.0, isolation_level=None)
    conn.execute("PRAGMA query_only = 1")
    return conn


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def _one(conn: sqlite3.Connection, sql: str, args: tuple = ()) -> int:
    row = conn.execute(sql, args).fetchone()
    return int(row[0] or 0) if row else 0


def account_stats(conn: sqlite3.Connection, now: float, today_start: float) -> dict:
    cols = _columns(conn, "users")
    apple = "apple_sub IS NOT NULL" if "apple_sub" in cols else "0"
    out = {
        "total": _one(conn, "SELECT COUNT(*) FROM users"),
        "google": _one(conn, "SELECT COUNT(*) FROM users WHERE google_sub IS NOT NULL"),
        "apple": _one(conn, f"SELECT COUNT(*) FROM users WHERE {apple}"),
        "new_24h": _one(conn, "SELECT COUNT(*) FROM users WHERE created_at >= ?", (now - DAY,)),
        "new_7d": _one(conn, "SELECT COUNT(*) FROM users WHERE created_at >= ?", (now - 7 * DAY,)),
        "with_rated_round": _one(conn, "SELECT COUNT(DISTINCT user_id) FROM rating_events"),
        "with_saved_game": _one(conn, "SELECT COUNT(DISTINCT user_id) FROM game_players"),
    }
    # Sign-ups per local day (days start at ``today_start``), oldest first,
    # ending with today.
    first = today_start - (SIGNUP_DAYS - 1) * DAY
    days = [0] * SIGNUP_DAYS
    for (created,) in conn.execute("SELECT created_at FROM users WHERE created_at >= ?", (first,)):
        i = int((created - first) // DAY)
        if 0 <= i < SIGNUP_DAYS:
            days[i] += 1
    out["signups_per_day"] = days
    return out


# One row per (account, moment it played): a rated round, or the start of a
# saved game it sat in. Used for distinct players and for return rates.
_ACTIVITY = """
    SELECT user_id, created_at AS at FROM rating_events
    UNION ALL
    SELECT gp.user_id, g.started_at AS at FROM game_players gp JOIN games g ON g.id = gp.game_id
"""


def window_stats(conn: sqlite3.Connection, since: float) -> dict:
    rounds = conn.execute(
        """SELECT COUNT(*),
                  SUM(CASE WHEN humans >= 2 THEN 1 ELSE 0 END),
                  SUM(abandoned)
           FROM (SELECT game_id, round_no,
                        MAX(4 - partner_bot - opponents_bots) AS humans,
                        MAX(abandoned) AS abandoned
                 FROM rating_events WHERE created_at >= ?
                 GROUP BY game_id, round_no)""", (since,)).fetchone()
    rated_rounds = int(rounds[0] or 0)
    rated_rows = _one(conn, "SELECT COUNT(*) FROM rating_events WHERE created_at >= ?", (since,))
    rated_players = _one(
        conn, "SELECT COUNT(DISTINCT user_id) FROM rating_events WHERE created_at >= ?", (since,))
    players = _one(conn, f"SELECT COUNT(DISTINCT user_id) FROM ({_ACTIVITY}) WHERE at >= ?",
                   (since,))
    saved = _one(conn, "SELECT COUNT(*) FROM games WHERE started_at >= ?", (since,))
    player_games = _one(
        conn, """SELECT COUNT(*) FROM (SELECT DISTINCT gp.game_id, gp.user_id
                 FROM game_players gp JOIN games g ON g.id = gp.game_id
                 WHERE g.started_at >= ?)""", (since,))
    game_players = _one(
        conn, """SELECT COUNT(DISTINCT gp.user_id) FROM game_players gp
                 JOIN games g ON g.id = gp.game_id WHERE g.started_at >= ?""", (since,))
    return {
        "rated_rounds": rated_rounds,
        "rated_rounds_2plus_humans": int(rounds[1] or 0),
        "abandoned_rounds": int(rounds[2] or 0),
        "signed_in_players": players,
        "rated_rounds_per_player": round(rated_rows / rated_players, 2) if rated_players else None,
        "saved_games_created": saved,
        "games_per_player": round(player_games / game_players, 2) if game_players else None,
    }


def return_rates(conn: sqlite3.Connection, now: float) -> dict:
    """Of accounts created at least ``d`` days ago (and within COHORT_DAYS),
    the share that played again ``d`` or more days after signing up."""
    out = {}
    for d in (1, 7):
        cohort, back = conn.execute(
            f"""SELECT COUNT(*), SUM(CASE WHEN EXISTS (
                       SELECT 1 FROM ({_ACTIVITY}) a
                       WHERE a.user_id = u.id AND a.at >= u.created_at + ?) THEN 1 ELSE 0 END)
                FROM users u WHERE u.created_at <= ? AND u.created_at >= ?""",
            (d * DAY, now - d * DAY, now - COHORT_DAYS * DAY)).fetchone()
        cohort, back = int(cohort or 0), int(back or 0)
        out[f"d{d}"] = {"cohort": cohort, "returned": back,
                        "rate": round(back / cohort, 3) if cohort else None}
    return out


# Saved-game rows and links are written asynchronously after the round_start
# record they describe; a round started this recently may not be in the
# database snapshot yet.
ATTRIBUTION_LAG = 120

Link = tuple[int, int, "int | None"]


def saved_game_links(conn: sqlite3.Connection) -> dict[tuple[str, int], dict]:
    """``(log file name, byte offset of the game's round 1 round_start)`` ->
    ``{"last_round": n, "links": [(seat, first round, last round or None)]}``.
    An open link (no ``to_round``) has no upper bound: the game's log segment
    bounds it, since ``games.last_round`` can trail the log. Ids and accounts
    stay in here: only seat and round numbers leave this function."""
    games: dict[tuple[str, int], dict] = {}
    for log_file, offset, last, seat, frm, to in conn.execute(
            """SELECT g.log_file, g.log_offset, g.last_round, gp.seat, gp.from_round, gp.to_round
               FROM games g JOIN game_players gp ON gp.game_id = g.id
               WHERE g.log_offset IS NOT NULL"""):
        key = (Path(log_file).name, int(offset))
        game = games.setdefault(key, {"last_round": int(last), "links": []})
        game["links"].append((int(seat), int(frm), int(to) if to is not None else None))
    return games


def _covered(links: list[Link], seat, rnd: int) -> bool:
    return any(s == seat and frm <= rnd and (to is None or rnd <= to) for s, frm, to in links)


def scan_logs(log_dir: Path, now: float, starts: dict[str, float],
              games: dict[tuple[str, int], dict] | None = None) -> dict:
    """Count ``round_start`` records in room logs changed in the last 30
    days, each attributed to its own round's timestamp.

    A roster seat is one whose ``players[].is_bot`` is false at round start.
    That is not evidence of human play: a disconnected owner's seat stays on
    the roster while a bot covers it (``server._controller`` reports
    ``bot_cover``). Roster seat-rounds split three ways: signed in (a
    saved-game link covers the seat in that round), unknown (not covered, but
    the database may not have caught up: the round is past the game's stored
    ``last_round``, or it started within ``ATTRIBUTION_LAG`` of ``now``, the
    collector's clock just before the database snapshot), and guest (the
    rest).

    A round belongs to the game whose round 1 ``round_start`` begins at the
    ``games.log_offset`` byte offset; the game runs until the next round 1
    ``round_start`` or lobby (round 0) record, as ``saved_games._scan`` reads
    it. Games with no signed-in seat have no ``games`` row."""
    games = games or {}
    windows = {k: {"rounds": 0, "bot_only_rounds": 0, "roster_seat_rounds": 0,
                   "signed_in": 0, "unknown": 0,
                   "by_roster": {"1": 0, "2": 0, "3": 0, "4": 0}} for k in starts}
    live_rooms: dict[str, int] = {}
    last_round_start = None
    files = 0
    if not log_dir.is_dir():
        return {"available": False}
    for entry in os.scandir(log_dir):
        if not entry.name.endswith(".jsonl") or not entry.is_file():
            continue
        if now - entry.stat().st_mtime > LOG_WINDOW_DAYS * DAY:
            continue
        files += 1
        game: dict | None = None
        pos = 0
        with open(entry.path, "rb") as fh:
            for line in fh:
                start, pos = pos, pos + len(line)
                head = line[:160]
                if b'"round": 0,' in head:
                    game = None
                    continue
                if b'"e": "round_start"' not in head:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                rnd = rec.get("round")
                t = float(rec.get("t") or 0)
                if rnd == 1:
                    game = games.get((entry.name, start))
                if rec.get("experiment") or rec.get("training_excluded"):
                    continue
                roster = [p.get("seat") for p in rec.get("players") or () if not p.get("is_bot")]
                n = len(roster)
                signed = unknown = 0
                if isinstance(rnd, int):
                    links = game["links"] if game is not None else []
                    pending = (t >= now - ATTRIBUTION_LAG
                               or (game is not None and rnd > game["last_round"]))
                    for seat in roster:
                        if _covered(links, seat, rnd):
                            signed += 1
                        elif pending:
                            unknown += 1
                else:
                    unknown = n
                if last_round_start is None or t > last_round_start:
                    last_round_start = t
                if now - t <= LIVE_WINDOW:
                    live_rooms[entry.name] = n
                for key, since in starts.items():
                    if t < since:
                        continue
                    w = windows[key]
                    if n == 0:
                        w["bot_only_rounds"] += 1
                        continue
                    w["rounds"] += 1
                    w["roster_seat_rounds"] += n
                    w["signed_in"] += signed
                    w["unknown"] += unknown
                    w["by_roster"][str(min(n, 4))] += 1
    live = {"1": 0, "2": 0, "3": 0, "4": 0, "0": 0}
    for n in live_rooms.values():
        live[str(min(n, 4))] += 1
    return {"available": True, "files_scanned": files, "windows": windows,
            "live_tables_by_roster_seats": live, "live_window_s": LIVE_WINDOW,
            "last_round_start": last_round_start}


# Bot decision latency. Each bot decision writes ``model_search`` lines to its
# room log; the ``completed`` one carries ``elapsed_seconds``. Only phase,
# elapsed time, time and a per-room count leave here: no room code, seat,
# policy name or account.
PHASES = ("play", "bury", "declare", "other")
BUDGET_S = {"play": 3.0, "bury": 2.0, "declare": 3.0, "other": 3.0}
CONCURRENT_S = 60          # rooms "at the time": a bot decision within +-60 s
SPEED_HOURS = 48
SLOW_LIMIT = 20
SLOT_S = 600               # the last hour splits into six 10-minute slots


DeclareTiming = tuple[float, bool, float, float]
DealTiming = tuple[float, float, float]


def _deal_timing(line: bytes, since: float, deals: list[DealTiming]) -> None:
    try:
        rec = json.loads(line)
    except ValueError:
        return
    if not isinstance(rec, dict) or rec.get("e") != "trump":
        return
    t, gap, span = rec.get("t"), rec.get("card_gap_seconds"), rec.get("deal_seconds")
    if not all(type(v) in (int, float) for v in (t, gap, span)):
        return
    try:
        valid = math.isfinite(t) and math.isfinite(span * 1000.0)
    except OverflowError:
        return
    if valid and t >= since and 0 <= gap <= span:
        deals.append((t, gap, span))


def cadence_tail(deals: list[DealTiming], lo: float, hi: float) -> dict:
    """Nearest-rank p99 over complete deals, one longest gap per deal."""
    rows = [(gap, span) for t, gap, span in deals if lo <= t < hi]
    n = len(rows)
    if not n:
        return {"n": 0}
    i = n - 1 - n // 100
    return {"n": n, "gap_p99_ms": round(sorted(g for g, _ in rows)[i] * 1000, 1),
            "span_p99_ms": round(sorted(s for _, s in rows)[i] * 1000, 1)}


def _evaluation(record: dict) -> tuple[str, bool]:
    worlds, done = record.get("worlds"), record.get("worlds_completed")
    if type(worlds) is not int or type(done) is not int or not 0 <= done <= worlds or worlds < 1:
        return "invalid", False
    short = done < worlds
    reason = record.get("fallback_reason", "missing")
    if record.get("evaluated") is True and reason is None and not short:
        return "complete", False
    if record.get("evaluated") is False and reason in ("hard_budget", "error"):
        return reason, short
    return "invalid", short


class DealSamples:
    """Separate log populations. A stale search can finish without an accepted decision."""

    def __init__(self) -> None:
        self.deals: list[DealTiming] = []
        self.declarations: list[DeclareTiming] = []
        self.evaluations: list[tuple[float, bool, str, bool]] = []

    def observe(self, line: bytes, since: float) -> None:
        if b'"card_gap_seconds"' in line:
            _deal_timing(line, since, self.deals)
        if b'"declare_decision"' not in line:
            return
        try:
            event = json.loads(line)
        except ValueError:
            return
        if not isinstance(event, dict) or event.get("e") != "declare_decision" or event.get("bot") is not True:
            return
        t, record = event.get("t"), event.get("record")
        if not isinstance(record, dict) or record.get("schema") != "pv-value-declare-decision-v1":
            return
        final = record.get("final")
        if isinstance(final, bool) and type(t) in (int, float) and since <= t < math.inf:
            self.evaluations.append((t, final, *_evaluation(record)))

    def coverage(self, lo: float, hi: float) -> dict:
        counts = {phase: dict.fromkeys(("n", "complete", "hard_budget", "error", "invalid", "short"), 0)
                  for phase in ("deal", "final")}
        for t, final, outcome, short in self.evaluations:
            if lo <= t < hi:
                row = counts["final" if final else "deal"]
                row["n"] += 1
                row[outcome] += 1
                row["short"] += int(short)
        return counts


def _completion(line: bytes, since: float,
                declarations: list[DeclareTiming] | None) -> tuple[float, str, float] | None:
    try:
        rec = json.loads(line)
    except ValueError:
        return None
    if not isinstance(rec, dict) or rec.get("e") != "model_search" or rec.get("event") != "completed":
        return None
    try:
        t = float(rec.get("t"))
        s = float(rec.get("elapsed_seconds"))
    except (TypeError, ValueError):
        return None
    if t < since or not math.isfinite(t) or not math.isfinite(s) or s < 0:
        return None
    phase = rec.get("phase")
    if phase == "declare" and declarations is not None:
        final, wait = rec.get("final"), rec.get("queue_seconds")
        if isinstance(final, bool) and type(wait) in (float, int) and 0 <= wait <= s:
            declarations.append((t, final, s, wait))
    return t, phase if phase in BUDGET_S else "other", s


def read_decisions(paths: Iterable[str], since: float, *,
                   samples: DealSamples | None = None) -> list[tuple[float, str, str, float]]:
    """``(t, room file, phase, elapsed)`` for each completed bot decision at or
    after ``since``, sorted by time."""
    out = []
    for path in paths:
        name = os.path.basename(path)
        with open(path, "rb") as fh:
            for line in fh:
                if samples is not None:
                    samples.observe(line, since)
                if b'"model_search"' not in line or b'"completed"' not in line:
                    continue
                row = _completion(line, since, samples.declarations if samples else None)
                if row is not None:
                    t, phase, s = row
                    out.append((t, name, phase, s))
    out.sort()
    return out


def concurrent_rooms(decisions) -> list[int]:
    """For each decision, the distinct rooms with a decision within
    ``CONCURRENT_S`` of it (two-pointer sweep over the sorted list)."""
    from collections import Counter
    counts: Counter = Counter()
    res = []
    lo = hi = 0
    n = len(decisions)
    for t, _, _, _ in decisions:
        while hi < n and decisions[hi][0] <= t + CONCURRENT_S:
            counts[decisions[hi][1]] += 1
            hi += 1
        while decisions[lo][0] < t - CONCURRENT_S:
            room = decisions[lo][1]
            counts[room] -= 1
            if not counts[room]:
                del counts[room]
            lo += 1
        res.append(len(counts))
    return res


def latency_stats(values: list[float], budget: float) -> dict:
    """Nearest-rank percentiles (``v[int(q * n)]``) of one phase's times."""
    n = len(values)
    if not n:
        return {"n": 0}
    v = sorted(values)
    q = lambda x: round(v[min(n - 1, int(x * n))], 3)  # noqa: E731
    return {"n": n, "mean": round(sum(v) / n, 3), "p50": q(0.5), "p90": q(0.9),
            "p99": q(0.99), "max": round(v[-1], 3), "over": sum(1 for x in v if x > budget)}


def speed_window(decisions, conc, lo: float, hi: float) -> dict:
    by = {p: [] for p in PHASES}
    rooms = set()
    rooms_max = 0
    for (t, room, phase, s), c in zip(decisions, conc):
        if lo <= t < hi:
            by[phase].append(s)
            rooms.add(room)
            rooms_max = max(rooms_max, c)
    out = {p: latency_stats(by[p], BUDGET_S[p]) for p in PHASES}
    out["rooms"] = len(rooms)
    out["rooms_max"] = rooms_max
    return out


def speed_hour(decisions, conc, lo: float) -> dict | None:
    play, over, rooms_max, n = [], 0, 0, 0
    for (t, _, phase, s), c in zip(decisions, conc):
        if lo <= t < lo + 3600:
            n += 1
            if phase == "play":
                play.append(s)
            if s > BUDGET_S[phase]:
                over += 1
            rooms_max = max(rooms_max, c)
    if not n:
        return None
    st = latency_stats(play, BUDGET_S["play"])
    return {"start": lo, "n": n, "play_n": st["n"], "p50": st.get("p50"), "p90": st.get("p90"),
            "p99": st.get("p99"), "max": st.get("max"), "over": over, "rooms_max": rooms_max}


def declare_tail(rows: list[DeclareTiming], *, final: bool, lo: float, hi: float) -> dict:
    """Compute each tail from paired completion times, excluding unsplit logs."""
    pairs = [(s, wait) for t, end, s, wait in rows if end == final and lo <= t < hi]
    n = len(pairs)
    if not n:
        return {"n": 0}

    def p99(values: Iterable[float]) -> float:
        return round(sorted(values)[n - 1 - n // 100] * 1000, 1)

    return {"n": n, "p99_ms": p99(s for s, _ in pairs), "queue_p99_ms": p99(w for _, w in pairs),
            "run_p99_ms": p99(s - w for s, w in pairs), "over_150ms": sum(s > .150 for s, _ in pairs)}


def bot_speed(log_dir: Path, now: float, day_starts: list[float]) -> dict:
    """Latency windows for the last hour and day, the ET days starting at
    ``day_starts`` (each runs to the next, the last to ``now``), the last
    ``SPEED_HOURS`` UTC hours, and the newest over-budget decisions.

    A file whose mtime is before ``since`` holds no line at or after it, so
    only files changed since then are read."""
    t0 = time.process_time()
    hour0 = (now - SPEED_HOURS * 3600) // 3600 * 3600
    since = min([hour0, now - DAY, *day_starts])
    if not log_dir.is_dir():
        return {"available": False}
    paths = [e.path for e in os.scandir(log_dir)
             if e.name.endswith(".jsonl") and e.is_file() and e.stat().st_mtime >= since]
    samples = DealSamples()
    dec = read_decisions(paths, since, samples=samples)
    conc = concurrent_rooms(dec)
    days = []
    for lo, hi in zip(day_starts, [*day_starts[1:], now + 1], strict=False):
        days.append(dict(speed_window(dec, conc, lo, hi), start=lo))
    hours = [h for h in (speed_hour(dec, conc, hour0 + i * 3600)
                         for i in range(int((now - hour0) // 3600) + 1)) if h]
    slow = [{"t": round(t, 1), "phase": PHASES.index(phase), "s": round(s, 2), "rooms": c}
            for (t, _, phase, s), c in zip(dec, conc, strict=True)
            if t >= now - DAY and s > BUDGET_S[phase]][-SLOW_LIMIT:]
    slots = {int((now - t) // SLOT_S) for (t, _, phase, s) in dec
             if now - SLOT_S * 6 <= t <= now and s > BUDGET_S[phase]}
    return {"available": True, "files_scanned": len(paths), "since": since,
            "windows": {key: dict(speed_window(dec, conc, now - length, now + 1),
                                  coverage=samples.coverage(now - length, now + 1),
                                  cadence=cadence_tail(samples.deals, now - length, now + 1),
                                  deal=declare_tail(samples.declarations, final=False, lo=now - length, hi=now + 1),
                                  final=declare_tail(samples.declarations, final=True, lo=now - length, hi=now + 1))
                        for key, length in (("60m", 3600), ("24h", DAY))},
            "days": days, "hours": hours, "slow": slow,
            "slots_over_60m": len(slots & set(range(6))),
            "cpu_s": round(time.process_time() - t0, 3)}


# Player reports (``player_reports.jsonl``). Only these leave the container:
# an opaque id, time, room code, round, reason and the two seats' table names.
# No account id, account name, email or chat line is read out of a record.
REPORT_LIMIT = 20
REPORT_REASONS = ("abuse", "spam", "cheating", "other")
NAME_MAX = 40
WATCH_S = 7 * DAY
WATCH_MAX = 1000


def _clean_name(value) -> str | None:
    if not isinstance(value, str):
        return None
    value = "".join(ch for ch in value if ch.isprintable())[:NAME_MAX]
    return value or None


def report_id(rec: dict, occurrence: int) -> str:
    """An opaque id for one stored report: the hash of the whole record as
    canonical JSON, before any field is dropped or rounded, plus how many
    identical records came before it in the file. Two distinct records never
    share an id, and the same record keeps its id on every run."""
    key = json.dumps({"rec": rec, "n": occurrence}, sort_keys=True, separators=(",", ":"),
                     ensure_ascii=True)
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def player_reports(path: Path, now: float) -> dict:
    """``latest``: the ``REPORT_LIMIT`` newest rows, for display. ``watch``:
    id and time of every report from the last 7 days (the newest
    ``WATCH_MAX``; ``watch_omitted`` counts the rest), so the alert state
    sees reports beyond the displayed rows."""
    if not path.is_file():
        return {"available": True, "file": False, "total": 0, "n_24h": 0, "n_7d": 0,
                "latest": [], "watch": [], "watch_omitted": 0}
    rows = []
    seen: dict[str, int] = {}
    with open(path, "rb") as fh:
        for line in fh:
            try:
                rec = json.loads(line)
                t = float(rec.get("ts"))
            except (ValueError, TypeError, AttributeError):
                continue
            if t != t:
                continue
            canon = json.dumps(rec, sort_keys=True, separators=(",", ":"))
            occurrence = seen.get(canon, 0)
            seen[canon] = occurrence + 1
            room = rec.get("room")
            rnd = rec.get("round")
            reason = rec.get("reason")
            reported = rec.get("reported") if isinstance(rec.get("reported"), dict) else {}
            reporter = rec.get("reporter") if isinstance(rec.get("reporter"), dict) else {}
            rows.append({
                "id": report_id(rec, occurrence),
                "t": round(t, 1),
                "ts": t,
                "room": room if isinstance(room, str) and room.isalnum() and len(room) <= 8 else None,
                "round": rnd if isinstance(rnd, int) and not isinstance(rnd, bool) else None,
                "reason": reason if reason in REPORT_REASONS else None,
                "reported": _clean_name(reported.get("name")),
                "reporter": _clean_name(reporter.get("name")),
            })
    rows.sort(key=lambda r: (r["ts"], r["id"]))
    watch = [{"id": r["id"], "t": r["t"]} for r in rows if r["ts"] >= now - WATCH_S]
    for r in rows:
        del r["ts"]
    return {"available": True, "file": True, "total": len(rows),
            "n_24h": sum(1 for r in rows if r["t"] >= now - DAY),
            "n_7d": len(watch),
            "latest": rows[-REPORT_LIMIT:],
            "watch": watch[-WATCH_MAX:],
            "watch_omitted": max(0, len(watch) - WATCH_MAX)}


def count_jsonl_since(path: Path, since: float, key: str = "ts") -> int | None:
    if not path.is_file():
        return 0
    n = 0
    with open(path, "rb") as fh:
        for line in fh:
            try:
                if float(json.loads(line).get(key) or 0) >= since:
                    n += 1
            except (ValueError, AttributeError, TypeError):
                continue
    return n


def collect(db: Path, log_dir: Path, data_dir: Path, now: float, today_start: float,
            day_starts: list[float]) -> dict:
    t0 = time.process_time()
    starts = {"today": today_start, "7d": now - 7 * DAY, "30d": now - 30 * DAY}
    conn = _connect(db)
    try:
        conn.execute("BEGIN")
        out = {
            "generated_at": now,
            "accounts": account_stats(conn, now, today_start),
            "windows": {k: window_stats(conn, s) for k, s in starts.items()},
            "returns": return_rates(conn, now),
        }
        links = saved_game_links(conn)
        conn.execute("COMMIT")
    finally:
        conn.close()
    logs = scan_logs(log_dir, now, starts, links)
    out["logs"] = logs
    if logs.get("available"):
        for key, w in out["windows"].items():
            lw = logs["windows"][key]
            w["log_rounds"] = lw["rounds"]
            w["bot_only_rounds"] = lw["bot_only_rounds"]
            w["rounds_by_roster_seats"] = lw["by_roster"]
            w["roster_seat_rounds"] = lw["roster_seat_rounds"]
            w["signed_in_roster_seat_rounds"] = lw["signed_in"]
            w["unknown_roster_seat_rounds"] = lw["unknown"]
            w["guest_roster_seat_rounds_est"] = (lw["roster_seat_rounds"] - lw["signed_in"]
                                                 - lw["unknown"])
            w["share_2plus_roster_seats"] = (round(sum(lw["by_roster"][k] for k in "234")
                                             / lw["rounds"], 3) if lw["rounds"] else None)
        del logs["windows"]
    try:
        out["bot_speed"] = bot_speed(log_dir, now, day_starts)
    except Exception:  # noqa: BLE001 - the counts above still go out
        out["bot_speed"] = {"available": False}
    try:
        out["reports"] = player_reports(data_dir / "player_reports.jsonl", now)
    except Exception:  # noqa: BLE001 - the counts above still go out
        out["reports"] = {"available": False}
    out["support_7d"] = count_jsonl_since(data_dir / "support_messages.jsonl", now - 7 * DAY)
    out["reports_7d"] = count_jsonl_since(data_dir / "player_reports.jsonl", now - 7 * DAY)
    out["query_cpu_s"] = round(time.process_time() - t0, 3)
    return out


def main(argv: list[str]) -> int:
    now = float(argv[1]) if len(argv) > 1 else time.time()
    today_start = float(argv[2]) if len(argv) > 2 else (now // DAY) * DAY
    # The collector passes yesterday's start too: a DST change makes it not
    # exactly one day before today's.
    yesterday_start = float(argv[3]) if len(argv) > 3 else today_start - DAY
    data_dir = Path(os.environ.get("SHENGJI_DATA_DIR") or "/data")
    log_dir = Path(os.environ.get("SHENGJI_LOG_DIR") or data_dir / "logs")
    out = collect(data_dir / "accounts.sqlite3", log_dir, data_dir, now, today_start,
                  [yesterday_start, today_start])
    print("OPS_JSON " + json.dumps(out, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
