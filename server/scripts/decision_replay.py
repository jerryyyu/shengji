#!/usr/bin/env python3
"""Decision replay: the served bot, built and driven as the server drives it, decides the
same as the recording.

The bot is built from the release manifest's env as a server ``Room`` builds it: the
server's boot registrations, then ``make_bot(SHENGJI_BOT, seed)`` (`releases._build`, as
the release wiring witness builds it).  Seeded games run through the server's deal task
(`server.run_deal`, which calls `_bot_declares`) and its bot pump (`server.pump_bots`:
`_paced_bot_step` deep-copies the bot and the round as `_snapshot_bot_turn` does, and
`_commit_bot_turn` commits).  Every declare call, bury and play is one row: the cards the
bot chose and a digest of its decision record with the wall-clock fields removed and every
float masked (`_digest_form`): network outputs differ in their last bits between BLAS builds
and runner CPUs, so the digest covers what decides (indices, counts, statuses, flags) and the
cards cover the decision itself.  Every action the server then commits is a row too, from the
room's own log events: the cards the engine applied (a failed throw plays fewer than were
chosen; a refused declaration has no row) and the trump each round settles.

Pacing is set to zero, and every wall-clock budget of a decision is lifted to
`LIFTED_SECONDS` (`_lift`).  The pure engine is too slow for the deep exact lead to finish
even then (its soft deadline is 0.8 of the lifted play budget), so the pure replay stops
after `PLAY_LIMIT` plays, before any such endgame, and each engine has its own recording.
The recordings come from the CI runner (Linux x86-64).

A release whose decisions must equal an earlier release's under a new name (`RENAMED`) is
checked against that release's recording: each decision record is digested again with the
new bot name written as the recorded one (`renamed`), so every row, digests included, must
still be identical.

Usage::

    decision_replay.py record OUT --package-dir DIR   # write the recording
    decision_replay.py check FILE --package-dir DIR   # exit 1 on any differing row

``check --out PATH`` also writes what this tree decided, for a diff against ``FILE``;
``--modules PATH`` writes the shengji modules the replay loaded.
Exit 2: the bot could not be built or a round did not finish.
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import hashlib
import importlib
import json
import os
import random
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING, Protocol

SERVER = Path(__file__).resolve().parents[1]
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))

if TYPE_CHECKING:
    from shengji.api.server import Room

SCHEMA = "decision-replay-v1"
RELEASE = 57
#: release -> the earlier release whose recording it must reproduce, the bot's name aside:
#: release 57 is release 56 without the two packages no decision consults (JS-M1, FT1)
RENAMED = {57: 56}
#: engine -> (game seed, rounds): consecutive rounds carry the bot's memory and the levels
#: forward
GAMES = {"compiled": ((5, 2), (11, 2)), "pure": ((5, 1),)}
#: engine -> plays after which the replay stops (``None``: every play).  With no wall clock
#: deciding, the pure engine's endgame searches run for minutes; its replay covers the
#: deal's declare calls, the bury and the opening tricks.
PLAY_LIMIT: dict[str, int | None] = {"compiled": None, "pure": 12}
BOT_SEED = 13
#: every wall-clock budget of a replayed decision (`_lift`)
LIFTED_SECONDS = 600.0
#: modules that register bots from the environment when imported
SELF_REGISTERING = ("shengji.train.pv_search_policy", "shengji.eval.served_config")
#: a record field holding a wall-clock measurement is named ``seconds`` or ends so
CLOCK_SUFFIXES = ("seconds", "_ms")
#: what a float becomes in the digested record
FLOAT = "<float>"
#: the rows that are decisions, each ending in its record's digest (`_Capture`)
DECISIONS = ("declare", "bury", "play")

type Row = list[object]


class _Snapshot(Protocol):
    phase: str
    seat: int
    bot_copy: object


class _Decision(Protocol):
    snapshot: _Snapshot
    cards: list[str]


class _Prepared(Protocol):
    """The server's ``_PreparedBotTurn``, as far as the replay reads it."""

    decision: _Decision


class _Declarer(Protocol):
    def decide_declare(self, rnd: object, seat: int, *, final: bool = False
                       ) -> list[str] | None: ...


def _set(owner: object, **values: object) -> None:
    """Assign attributes of a module or class imported by name (typed only as an object)."""
    for name, value in values.items():
        setattr(owner, name, value)


class ReplayError(RuntimeError):
    """The replay could not run: the bot did not build or a round did not finish."""


class _PlayLimit(Exception):
    """The engine's play limit is reached: the replay stops after this commit."""


def _without_clocks(value: object) -> object:
    """``value`` with every wall-clock field removed and arrays as lists, for hashing."""
    if isinstance(value, dict):
        return {str(key): _without_clocks(item) for key, item in value.items()
                if not str(key).endswith(CLOCK_SUFFIXES)}
    if isinstance(value, (list, tuple)):
        return [_without_clocks(item) for item in value]
    tolist = getattr(value, "tolist", None)
    return _without_clocks(tolist()) if callable(tolist) else value


def _digest_form(value: object) -> object:
    """The record as the digest sees it: each float becomes ``FLOAT``.  Network outputs
    differ in their last bits between BLAS builds and runner CPUs, so a float names no
    decision; the cards, indices, counts, statuses and flags around it do."""
    if isinstance(value, dict):
        return {key: _digest_form(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_digest_form(item) for item in value]
    return FLOAT if isinstance(value, float) else value


def record_digest(record: object) -> str:
    """The first 16 hex digits of the sha256 of the record without its clock fields,
    floats masked."""
    text = json.dumps(_digest_form(_without_clocks(record)), sort_keys=True, default=repr)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


#: the room-log events of a committed action, and the row each becomes: what the engine
#: applied, which a failed throw or a refused declaration makes differ from the attempt
COMMITTED = {"declare": "declared", "bury": "buried", "play": "played"}


@dataclass
class _Capture:
    """The rows of one replay in the order they happen: each decision the bot made
    (attempted cards and record digest), and each action the server then committed."""

    rows: list[Row] = field(default_factory=list)
    #: each digested record without its clock fields, for ``--records``
    records: list[object] = field(default_factory=list)
    play_limit: int | None = None
    plays: int = 0

    def declare(self, seat: int, *, final: bool, cards: list[str] | None, record: object) -> None:
        row: Row = ["declare", seat, final, list(cards or []), record_digest(record)]
        self.rows.append(row)
        self.records.append(_without_clocks(record))

    def turn(self, phase: str, seat: int, *, cards: list[str], record: object) -> None:
        self.rows.append([phase, seat, cards, record_digest(record)])
        self.records.append(_without_clocks(record))
        self.plays += phase == "play"
        if self.plays == self.play_limit:
            raise _PlayLimit

    def log(self, kind: str, **data: object) -> None:
        """A room's ``log_event``: keeps the committed actions and the trump."""
        if kind in COMMITTED:
            self.rows.append([COMMITTED[kind], data.get("seat"), data.get("cards")])
        elif kind == "trump":
            self.rows.append(["trump", data.get("suit"), data.get("rank"), data.get("banker")])


def _engine() -> str:
    legal = importlib.import_module("shengji.engine.legal")
    pure = legal.validate_follow.__module__ == "shengji.engine.legal"
    if os.environ.get("SHENGJI_FAST") == "1" and pure:
        raise ReplayError("SHENGJI_FAST=1 but the compiled engine is not active")
    return "pure" if pure else "compiled"


@dataclass(frozen=True)
class _Served:
    """The release's env on the local packages, and how the bot is built from it."""

    env: dict[str, str]
    bot_name: str
    #: every package is local: the build makes all the server's boot registrations
    full: bool


def _served(package_dir: Path) -> _Served:
    """A package absent from ``package_dir`` keeps its volume path, as in
    `releases.wiring`; with every package present the build makes all the server's boot
    registrations."""
    releases = importlib.import_module("shengji.releases")
    manifest = releases.load(RELEASE)
    paths = releases.package_paths(manifest, package_dir)
    env = releases.local_env(manifest, paths)
    return _Served(env={k: v for k, v in env.items() if k not in releases.PROCESS_KEYS},
                   bot_name=manifest["bot_name"], full=set(paths) == set(manifest["packages"]))


def _build_bot(served: _Served) -> object:
    """The served bot as the server's ``Room`` makes it (``make_bot(SHENGJI_BOT, seed)``),
    after the server's boot registrations (`releases._build`)."""
    releases = importlib.import_module("shengji.releases")
    _registration, bot = releases._build(served.env, served.full, BOT_SEED)
    return bot


def _instrument(server: ModuleType, capture: _Capture, bot: _Declarer, *,
                assign: Callable[..., None] = _set) -> None:
    """Zero pacing, and record each declare call and each bury or play the server
    commits.  ``assign(owner, **values)`` sets the patched attributes."""
    assign(server, DEAL_DELAY=0.0, BOT_DELAY=0.0, DECLARE_GRACE=0.0)
    commit: Callable[[object, _Prepared], bool] = server._commit_bot_turn

    def recorded_commit(room: object, prepared: _Prepared) -> bool:
        acted = commit(room, prepared)
        decision = prepared.decision
        snapshot = decision.snapshot
        name = "last_bury_record" if snapshot.phase == "bury" else "last_decision_record"
        if acted:
            capture.turn(snapshot.phase, snapshot.seat, cards=list(decision.cards),
                         record=getattr(snapshot.bot_copy, name, None))
        return acted

    assign(server, _commit_bot_turn=recorded_commit)
    cls = type(bot)
    decide_declare = cls.decide_declare

    def recorded_declare(self: _Declarer, rnd: object, seat: int, *, final: bool = False
                         ) -> list[str] | None:
        cards = decide_declare(self, rnd, seat, final=final)
        capture.declare(seat, final=final, cards=cards,
                        record=getattr(self, "last_declare_record", None))
        return cards

    assign(cls, decide_declare=recorded_declare)


async def _play_games(server: ModuleType, games: tuple[tuple[int, int], ...], *,
                      capture: _Capture, served: _Served, log_dir: Path) -> set[str]:
    """Plays ``games``, a freshly built bot per room; returns the names of those bots."""
    game_module = importlib.import_module("shengji.engine.game")
    names: set[str] = set()
    for index, (game_seed, rounds) in enumerate(games):
        room = server.Room(code="REPLAY", game=game_module.Game(random.Random(game_seed)),
                           bot=_build_bot(served), bot_seed=BOT_SEED, log_dir=log_dir,
                           seats=[server.Seat(str(seat), is_bot=True) for seat in range(4)])
        names.add(str(getattr(room.bot, "policy_name", None)))
        _lift(room.bot)
        if index == 0:
            _instrument(server, capture, room.bot)
        room.log_event = capture.log
        for _ in range(rounds):
            if not await _play_round(server, room):
                return names
    return names


async def _play_round(server: ModuleType, room: Room) -> bool:
    """One round through the deal task and the bot pump; ``False`` once the play limit
    stops the replay."""
    assert room.game is not None
    room.game.start_round()
    room.index_round()
    await server.run_deal(room)
    try:
        if room.bot_task is not None:
            await room.bot_task
    except _PlayLimit:
        return False
    phase = room.round.phase if room.round is not None else None
    if phase != "round_end":
        raise ReplayError(f"a round stopped in {phase} ({room.task_exits})")
    return True


def _lift(bot: object) -> None:
    """No wall clock decides: the play, bury and exact-lead budgets and the belief
    preparation are `LIFTED_SECONDS`, so a decision the served caps let complete is
    unchanged and a slow engine or host cannot cut a search short."""
    releases = importlib.import_module("shengji.releases")
    belief = importlib.import_module("shengji.ai.belief_numpy")
    releases._lift_budgets(bot)
    _set(bot, serving_budget_seconds=LIFTED_SECONDS, bury_serving_budget_seconds=LIFTED_SECONDS,
         exact_lead_max_seconds=LIFTED_SECONDS)
    _set(belief, PREP_SECONDS=LIFTED_SECONDS)


def replay(package_dir: Path, log_dir: Path) -> dict[str, object]:
    """The recording this tree produces: the release, the bot's name and every row."""
    served = _served(package_dir)
    # Imported before the env is set, as in the release wiring tests: these modules also
    # register bots from the env at import, which `_build_bot` does explicitly, and no
    # module reads a release key at import.  A package absent here (keeping its volume
    # path) is then only named, never opened.
    server = importlib.import_module("shengji.api.server")
    for module in SELF_REGISTERING:
        importlib.import_module(module)
    os.environ.update(served.env)
    engine = _engine()
    if engine == "pure":
        # the server's boot path refuses pure-Python fallbacks (`require_all_native`); the
        # pv-search registration alone builds the same bot
        served = dataclasses.replace(served, full=False)
    print(f"engine: {engine}; boot registrations: {'all' if served.full else 'pv-search'}",
          flush=True)
    capture = _Capture(play_limit=PLAY_LIMIT[engine])
    games = GAMES[engine]
    built = asyncio.run(_play_games(server, games, capture=capture, served=served,
                                    log_dir=log_dir))
    if built != {served.bot_name}:
        raise ReplayError(f"the rooms built {sorted(built)}, not the manifest's {served.bot_name}")
    return {"schema": SCHEMA, "release": RELEASE, "bot_name": served.bot_name,
            "games": [list(game) for game in games], "play_limit": PLAY_LIMIT[engine],
            "bot_seed": BOT_SEED,
            "rows": capture.rows, "records": capture.records}


def dump(recording: dict[str, object]) -> str:
    """JSON with one row per line, so a changed decision is one changed line."""
    head = {key: value for key, value in recording.items() if key not in ("rows", "records")}
    rows = recording["rows"]
    assert isinstance(rows, list)
    body = ",\n".join(json.dumps(row) for row in rows)
    return json.dumps(head, sort_keys=True)[:-1] + ', "rows": [\n' + body + "\n]}\n"


def _rename(value: object, old: str, new: str) -> object:
    """``value`` with ``old`` written as ``new`` inside every string."""
    if isinstance(value, dict):
        return {key: _rename(item, old, new) for key, item in value.items()}
    if isinstance(value, list):
        return [_rename(item, old, new) for item in value]
    return value.replace(old, new) if isinstance(value, str) else value


def renamed(observed: dict[str, object], expected: dict[str, object]) -> dict[str, object]:
    """``observed`` as the bot of ``expected`` would have recorded it, when ``expected`` is
    the release ``observed``'s is `RENAMED` from: the header takes ``expected``'s release
    and bot name, and each decision row's digest is that of its record with the observed
    bot name written as the recorded one.  Cards, committed rows and every other record
    field stay as observed.  Raises `ReplayError` for any other pair of releases."""
    release = observed["release"]
    if not isinstance(release, int) or RENAMED.get(release) != expected.get("release"):
        raise ReplayError(f"release {observed['release']} is not renamed from release "
                          f"{expected.get('release')}")
    old, new = observed["bot_name"], expected["bot_name"]
    assert isinstance(old, str) and isinstance(new, str)
    rows, records = observed["rows"], observed["records"]
    assert isinstance(rows, list) and isinstance(records, list)
    decisions = [index for index, row in enumerate(rows) if row[0] in DECISIONS]
    if len(decisions) != len(records):
        raise ReplayError(f"{len(decisions)} decision rows but {len(records)} records")
    out = [list(row) for row in rows]
    for index, record in zip(decisions, records, strict=True):
        out[index][-1] = record_digest(_rename(record, old, new))
    return {**observed, "release": expected["release"], "bot_name": new, "rows": out,
            "records": [_rename(record, old, new) for record in records]}


def differences(expected: dict[str, object], observed: dict[str, object]) -> list[str]:
    """One line per differing header field or row; a row whose cards agree and whose
    record digest differs is reported as a record change."""
    problems = [f"{key}: recorded {expected.get(key)!r}, observed {observed.get(key)!r}"
                for key in ("schema", "release", "bot_name", "games", "play_limit", "bot_seed")
                if expected.get(key) != observed.get(key)]
    want, got = expected["rows"], observed["rows"]
    assert isinstance(want, list) and isinstance(got, list)
    if len(want) != len(got):
        problems.append(f"rows: recorded {len(want)}, observed {len(got)}")
    for index, (old, new) in enumerate(zip(want, got, strict=False)):
        if old != new:
            what = "record" if old[:-1] == new[:-1] else "decision"
            problems.append(f"row {index} {what}: recorded {old}, observed {new}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("record", "check"))
    parser.add_argument("file", type=Path)
    parser.add_argument("--package-dir", type=Path, required=True)
    parser.add_argument("--log-dir", type=Path, default=Path("/tmp/decision-replay-logs"))
    parser.add_argument("--out", type=Path, help="check: also write the observed recording")
    parser.add_argument("--records", type=Path,
                        help="also write the digested records (clock fields removed), one "
                             "per decision row, to explain a changed digest")
    parser.add_argument("--modules", type=Path,
                        help="also write the sorted names of the shengji modules loaded once the "
                             "replay ends: the served bot's runtime import closure")
    args = parser.parse_args(argv)
    args.log_dir.mkdir(parents=True, exist_ok=True)
    try:
        observed = replay(args.package_dir, args.log_dir)
    except ReplayError as error:
        print(f"REFUSING: {error}", file=sys.stderr)
        return 2
    rows = observed["rows"]
    assert isinstance(rows, list)
    if args.records is not None:
        args.records.write_text(json.dumps(observed["records"], default=repr) + "\n")
    if args.modules is not None:
        loaded = sorted(name for name in sys.modules if name.split(".")[0] == "shengji")
        args.modules.write_text(json.dumps(loaded, indent=0) + "\n")
    if args.command == "record":
        args.file.write_text(dump(observed))
        print(f"wrote {len(rows)} rows to {args.file}")
        return 0
    if args.out is not None:
        args.out.write_text(dump(observed))
    expected = json.loads(args.file.read_text())
    if expected.get("release") != observed["release"]:
        release = observed["release"]
        try:
            observed = renamed(observed, expected)
        except ReplayError as error:
            print(f"REFUSING: {error}", file=sys.stderr)
            return 2
        print(f"release {release} checked against release {expected['release']}'s recording, "
              f"its bot name written as the recorded one")
    problems = differences(expected, observed)
    for problem in problems[:40]:
        print(problem)
    if problems:
        print(f"{len(problems)} difference(s) from {args.file}")
        return 1
    print(f"replay holds: {len(rows)} rows identical to {args.file}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
