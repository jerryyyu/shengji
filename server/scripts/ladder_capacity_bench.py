"""Human-room latency with and without a ladder model table.

``run`` is the client side of one arm. The server under test runs elsewhere
(for the house-bot capacity check, a Linux container limited to one CPU and
2 GB, like Fly's performance-1x) and ``run`` drives it over loopback:

- ``--rooms`` human rooms, each one guest with three Advanced (served) bots,
  playing its own turns after ``--think`` seconds with a legal play it works
  out from its own state frame, and Next at each round end;
- a WebSocket echo (``ping``/``pong``) every ``--ping-every`` seconds on each
  room's socket;
- with ``--arm on``, one remote ladder bot that registers, queues and plays
  its seat at random, so the matchmaker seats it with model house bots.
  Measuring starts once ``/healthz`` shows the model table and a live worker.

Use --at-caps on both arms to require the configured table limits on every
on-arm sample. The clients queue for one game at a time, three at most
waiting together. They leave the queue when seated, as a single-game SDK
client does. Use an isolated server with only R56 configured as house.
Both capped arms require declaration completions per room. Select acted
decisions and declarations by start time, including late finishes. Count
shutdown cancellations up to 150 ms separately. Longer cuts and errors
refuse the comparison. Report completed declarations'
elapsed, queue and execution times separately from the acted bot timings,
pooled and split by mid-deal and final call. These are local measurements;
the comparison thresholds below apply to the original decision and echo
metrics only.

It then reads each room's ``bot_timing`` records from ``--logs`` (the
server's ``SHENGJI_LOG_DIR``, mounted out of the container) and writes a
report with every raw sample. The report is VALID only when the evidence
covers the arm it claims (``refusals``): the elapsed time, every room
present in every ``/healthz`` sample and holding enough bot timings and
echoes, the served bot's name throughout, and on the ``on`` arm a model
table and the same live worker in every sample, enough decisions the worker
answered, and no house decision the tables substituted (the tables' own
count in ``/healthz``, apart from the worker's answers). A REFUSED report
exits 3. Each report carries its ``--run-id``, which the runner also writes
into the container's end record.

``compare`` takes exactly the declared runs, ``RUNS_PER_ARM`` per arm, each
VALID, with distinct run ids, one workload and duration among them all, and
each container record naming its report's run id. It pools them per arm
and judges the bar written before the runs: human bot-decision p99 on at most 1.10 x off; echo p99 on at most
max(1.10 x off, off + 5 ms); and, from each container's end record, a
memory peak under 2 GiB with no OOM kill. Any report that is not VALID, or
a container record missing, refuses the comparison (exit 3).

    python scripts/ladder_capacity_bench.py run --url http://127.0.0.1:8765 \\
        --arm on --seconds 600 --logs /tmp/run/logs --out /tmp/run/report.json
    python scripts/ladder_capacity_bench.py compare --off a.json c.json --on b.json d.json \\
        --container a.txt c.txt b.txt d.txt
"""
from __future__ import annotations

import argparse
import asyncio
import itertools
import json
import math
import random
import secrets
import statistics
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx2
from websockets.asyncio.client import ClientConnection, connect

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shengji.engine.cards import Ordering
from shengji.engine.round import Round, Trick, TrickPlay
from shengji.harvest.legal import enumerate_legal
from shengji.ladder.config import R56_BOT, LadderSettings

Frame = dict[str, Any]
REFUSED_EXIT = 3
RUNS_PER_ARM = 2
# what every compared run must share
WORKLOAD_KEYS = ("seconds", "rooms", "think_s", "ping_every_s", "warmup_s", "expect_bot", "at_caps", "seed")
CAPS = LadderSettings()
MEMORY_LIMIT = 2 * 1024**3


@dataclass(frozen=True)
class Floors:
    """What a report must hold to count."""
    min_seconds: float = 300.0
    # bot decisions per room, and the share of the echoes sent that came back
    min_timings_per_room: int = 100
    min_echo_share: float = 0.8
    # on the on arm: decisions the worker answered in the window
    min_worker_answers: int = 100


def _pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))]


def summary(values: list[float]) -> dict[str, Any]:
    return {"n": len(values), "p50": _pct(values, 0.5), "p90": _pct(values, 0.9), "p99": _pct(values, 0.99),
            "max": max(values) if values else None, "mean": statistics.fmean(values) if values else None}


# ------------------------------------------------------------ the clients
def _code(card: Frame | str) -> str:
    return card["code"] if isinstance(card, dict) else card


def choose(st: Frame, rng: random.Random) -> list[int]:
    """The card ids of a legal bury or play for the frame's own seat."""
    hand = st["hand"]
    if st["phase"] == "bury":
        return [c["id"] for c in rng.sample(hand, st.get("kitty_count", 8))]
    trump = st["trump"]
    rnd = Round(trump["rank"], st["banker"], random.Random(0))
    rnd.trump_is_nt = trump["suit"] == "NT"
    rnd.trump_suit = None if rnd.trump_is_nt else trump["suit"]
    rnd.ordering = Ordering(rnd.trump_suit, rnd.trump_rank)
    seat = st["you"]
    rnd.phase, rnd.turn = "play", seat
    rnd.hands[seat] = [c["code"] for c in hand]
    trick = st.get("trick") or {"leader": seat, "plays": []}
    rnd.trick = Trick(leader=trick["leader"],
                      plays=[TrickPlay(p["seat"], [_code(c) for c in p["cards"]]) for p in trick["plays"]])
    pick = list(rng.choice(enumerate_legal(rnd, seat, cap=64).actions))
    ids, pool = [], list(hand)
    for code in pick:
        card = next(c for c in pool if c["code"] == code)
        pool.remove(card)
        ids.append(card["id"])
    return ids


def _decision_key(st: Frame) -> tuple[object, ...]:
    return (st.get("phase"), st.get("turn"), st.get("tricks_done"),
            len((st.get("trick") or {}).get("plays", [])), len(st.get("hand", [])))


@dataclass
class HumanRoom:
    """One guest at a table with three served bots."""
    ws_url: str
    n: int
    think: float
    ping_every: float
    rng: random.Random
    room: str | None = None
    measuring: bool = False
    rtts: list[float] = field(default_factory=list)
    pings: int = 0
    errors: list[str] = field(default_factory=list)
    rounds: int = 0
    _sent: dict[int, float] = field(default_factory=dict)
    _acted: tuple[object, ...] | None = None
    _tasks: set[asyncio.Future[None]] = field(default_factory=set)

    async def run(self, stop: asyncio.Event) -> None:
        url = f"{self.ws_url}/ws?device=bench{self.n}{secrets.token_hex(8)}"
        async with connect(url, max_size=None) as ws:
            await ws.send(json.dumps({"type": "create_room", "start": True, "name": f"Bench{self.n}",
                                      "bot_level": "advanced"}))
            self._spawn(self._ping(ws, stop))
            try:
                await self._read(ws, stop)
            finally:
                for task in self._tasks:
                    task.cancel()
                await asyncio.gather(*self._tasks, return_exceptions=True)

    async def _read(self, ws: ClientConnection, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                raw = await asyncio.wait_for(ws.recv(), 1.0)
            except TimeoutError:
                continue
            self._on(ws, json.loads(raw))

    def _spawn(self, coro: Any) -> None:  # noqa: ANN401 - any coroutine
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._finished)

    def _finished(self, task: asyncio.Future[None]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and (error := task.exception()) is not None:
            self.errors.append(type(error).__name__)

    def _on(self, ws: ClientConnection, msg: Frame) -> None:
        kind = msg.get("type")
        if kind == "pong":
            sent = self._sent.pop(msg.get("nonce", -1), None)
            if sent is not None and self.measuring:
                self.rtts.append(time.perf_counter() - sent)
        elif kind == "error":
            self.errors.append(str(msg.get("code") or msg.get("message")))
            self._acted = None
        elif kind == "state":
            self.room = msg.get("room") or self.room
            self._on_state(ws, msg)

    def _on_state(self, ws: ClientConnection, st: Frame) -> None:
        key = _decision_key(st)
        if key == self._acted:
            return
        phase = st.get("phase")
        if (phase == "round_end" and st.get("you") not in (st.get("ready") or [])) or phase == "game_over":
            self._acted = key
            self.rounds += 1
            self._spawn(ws.send(json.dumps({"type": "next_round"})))
        elif phase in ("play", "bury") and st.get("turn") == st.get("you"):
            self._acted = key
            # the move thinks in its own task, so the socket keeps being read
            # and a pong is timed when it arrives
            self._spawn(self._move(ws, st))

    async def _move(self, ws: ClientConnection, st: Frame) -> None:
        await asyncio.sleep(self.think)
        await ws.send(json.dumps({"type": st["phase"], "card_ids": choose(st, self.rng)}))

    async def _ping(self, ws: ClientConnection, stop: asyncio.Event) -> None:
        nonce = 0
        while not stop.is_set():
            await asyncio.sleep(self.ping_every)
            if stop.is_set():
                return
            nonce += 1
            # Only measured sends can contribute a reply to the echo share.
            if self.measuring:
                self._sent[nonce] = time.perf_counter()
                self.pings += 1
            await ws.send(json.dumps({"type": "ping", "nonce": nonce}))


@dataclass
class LadderClient:
    """One remote ladder bot: pass, a random burial, a random legal play."""
    base: str
    rng: random.Random
    actions: int = 0
    refused: int = 0
    slots: asyncio.Semaphore | None = None
    key: str | None = field(default=None, repr=False)

    def counts(self) -> dict[str, int]:
        return {"accepted": self.actions - self.refused, "refused": self.refused}

    async def register(self, http: httpx2.AsyncClient) -> None:
        reg = await http.post("/api/ladder/bots", json={"name": f"Bench {secrets.token_hex(3)}"})
        reg.raise_for_status()
        self.key = reg.json()["api_key"]

    async def run(self, stop: asyncio.Event) -> None:
        async with httpx2.AsyncClient(base_url=self.base, timeout=60) as http:
            if self.key is None:
                await self.register(http)
            headers = {"Authorization": f"Bearer {self.key}"}
            if self.slots is not None:
                await self._capped(http, headers, stop)
                return
            (await http.post("/api/ladder/queue", headers=headers)).raise_for_status()
            while not stop.is_set():
                await asyncio.sleep(2.0)
                got = (await http.get("/api/ladder/games/active", headers=headers)).json()
                live = [g["id"] for g in got.get("games", []) if g["status"] == "active"]
                if live:
                    await self._play(http, live[0], headers=headers, stop=stop)

    async def _capped(self, http: httpx2.AsyncClient, headers: dict[str, str], stop: asyncio.Event) -> None:
        assert self.slots is not None
        while not stop.is_set():
            async with self.slots:
                if stop.is_set():
                    return
                game = await self._single_game(http, headers, stop)
            if game is not None:
                await self._play(http, game, headers=headers, stop=stop)

    @staticmethod
    async def _single_game(http: httpx2.AsyncClient, headers: dict[str, str], stop: asyncio.Event) -> str | None:
        (await http.post("/api/ladder/queue", headers=headers)).raise_for_status()
        try:
            while not stop.is_set():
                await asyncio.sleep(2.1)
                response = await http.get("/api/ladder/games/active", headers=headers)
                response.raise_for_status()
                live = [g for g in response.json()["games"] if g["status"] == "active"]
                if live:
                    return str(live[0]["id"])
            return None
        finally:
            (await http.delete("/api/ladder/queue", headers=headers)).raise_for_status()

    async def _play(self, http: httpx2.AsyncClient, game: str, *, headers: dict[str, str],
                    stop: asyncio.Event) -> None:
        rev: int | None = None
        while not stop.is_set():
            params = {"after_rev": rev, "wait": 20} if rev is not None else {}
            r = await http.get(f"/api/ladder/games/{game}/view", headers=headers, params=params)
            if r.status_code == 429:
                await asyncio.sleep(float(r.headers.get("Retry-After", "1")))
                continue
            view = r.json()
            if r.status_code != 200 or view.get("status") != "active":
                return
            rev = view["rev"]
            action = self._answer(view)
            if action is not None:
                a = await http.post(f"/api/ladder/games/{game}/action", headers=headers,
                                    json={"rev": rev, "action": action})
                self.actions += 1
                self.refused += a.status_code != 200

    def _answer(self, view: Frame) -> Frame | None:
        decision = view.get("decision")
        if decision is None:
            return None
        if decision["type"] == "declare":
            return {"type": "pass"} if view["round"]["deal"]["final"] else None
        if decision["type"] == "bury":
            return {"type": "bury", "cards": self.rng.sample(view["round"]["hand"], decision["bury_count"])}
        return {"type": "play", "cards": self.rng.choice(decision["legal"]["actions"])}


# ------------------------------------------------------------ the evidence
def _terminal_declare(rec: Frame, pending: dict[int, float]) -> bool:
    if rec.get("e") != "model_search" or rec.get("phase") != "declare":
        return False
    seat = rec.get("seat", -1)
    if rec.get("event") == "queued":
        pending[seat] = rec["t"]
        return False
    if rec.get("event") in ("running", "heartbeat"):
        return False
    pending.pop(seat, None)
    return True


def room_timings(logs: Path, room: str | None, since: float, *, elapsed: float) -> Frame:
    """Select by start so slow completions cannot disappear at the right edge."""
    timings: list[float] = []
    phases: list[str | None] = []
    declares: list[Frame] = []
    pending: dict[int, float] = {}
    cut = 0
    path = logs / f"{room}.jsonl"
    if not room or not path.exists():
        return {"timings": timings, "timing_phases": phases, "declarations": declares, "cut_at_shutdown": cut}
    for line in path.read_text().splitlines():
        rec = json.loads(line)
        if rec.get("e") == "bot_timing" and rec.get("acted"):
            seconds = rec["compute_seconds"]
            if since <= rec["t"] - seconds < since + elapsed:
                timings.append(seconds)
                phases.append(rec.get("phase"))
        if not _terminal_declare(rec, pending):
            continue
        seconds = rec.get("elapsed_seconds")
        if not _duration(seconds):
            declares.append({"event": "invalid"})
            continue
        start = rec["t"] - seconds - since
        if not 0 <= start < elapsed:
            continue
        if rec["t"] >= since + elapsed and rec.get("event") == "cancelled" and seconds <= 0.150:
            cut += 1
            continue
        declares.append({"event": rec.get("event"), "room": rec.get("room"), "start_s": start,
                         "final": rec.get("final"), "elapsed_s": seconds, "queue_s": rec.get("queue_seconds")})
    # A still-pending search at log collection has no measurable upper bound.
    if any(since <= queued < since + elapsed for queued in pending.values()):
        declares.append({"event": "unfinished"})
    return {"timings": timings, "timing_phases": phases, "declarations": declares, "cut_at_shutdown": cut}


def phase_compute(reports: list[Frame]) -> Frame | None:
    """Pool the same acted samples by phase. Legacy or incomplete labels cannot support a split."""
    samples: dict[str, list[float]] = {"play": [], "bury": []}
    rooms = (room for report in reports for room in report["per_room"])
    for room in rooms:
        phases = room.get("timing_phases")
        timings = room["timings"]
        if not isinstance(phases, list) or len(phases) != len(timings):
            return None
        for phase, seconds in zip(phases, timings, strict=True):
            if not isinstance(phase, str) or phase not in samples or not _duration(seconds):
                return None
            samples[phase].append(seconds)
    return {phase: summary(values) for phase, values in samples.items()} if all(samples.values()) else None


def _duration(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value < math.inf


def _declaration_ok(row: Frame, room: str, elapsed: float) -> bool:
    return (isinstance(row, dict) and row.get("event") == "completed" and row.get("room") == room
            and type(row.get("final")) is bool and _duration(row.get("start_s")) and row["start_s"] < elapsed
            and _duration(row.get("elapsed_s")) and _duration(row.get("queue_s"))
            and row["queue_s"] <= row["elapsed_s"])


def _declare_refusals(report: Frame) -> list[str]:
    if not report.get("at_caps"):
        return []
    rooms = report["per_room"]
    if not rooms or len(rooms) != report["rooms"]:
        return ["missing human rooms for declaration timing"]
    for room in rooms:
        rows = room.get("declarations")
        cut = room.get("cut_at_shutdown")
        if type(cut) is not int or cut < 0:
            return ["missing or invalid shutdown count"]
        if (not room.get("room") or not isinstance(rows, list) or not rows
                or not all(_declaration_ok(row, room["room"], report["elapsed_s"]) for row in rows)):
            return [f"room {room.get('room')}: missing or invalid declaration timing"]
    return []


def _declare_summary(rows: list[Frame]) -> Frame:
    def stats(calls: list[Frame]) -> Frame:
        return {"elapsed_s": summary([r["elapsed_s"] for r in calls]),
                "queue_s": summary([r["queue_s"] for r in calls]),
                "execution_s": summary([r["elapsed_s"] - r["queue_s"] for r in calls]),
                "over_150ms": sum(r["elapsed_s"] > 0.150 for r in calls)}

    return {"all": stats(rows), "mid_deal": stats([r for r in rows if not r["final"]]),
            "final": stats([r for r in rows if r["final"]])}


def _sample(h: Frame, t: float) -> Frame:
    return {"t": round(t, 1), "rooms": h.get("rooms"), "bot": h.get("bot"), "ladder": h.get("ladder")}


def _worker(sample: Frame) -> Frame:
    return (sample.get("ladder") or {}).get("worker") or {}


def _sample_refusals(report: Frame) -> list[str]:
    """Every ``/healthz`` sample shows the arm it claims and the rooms."""
    out: list[str] = []
    samples = report["health"]
    if len(samples) < 2 or samples[-1]["t"] < report["elapsed_s"] - 30:
        return ["the /healthz samples do not span the window"]
    on = report["arm"] == "on"
    first = _worker(samples[0])
    counts = [(s.get("ladder") or {}).get("house_fallbacks") for s in samples]
    ints = [c for c in counts if isinstance(c, int)]
    if on and (len(ints) != len(counts) or any(b < a for a, b in itertools.pairwise(ints))):
        out.append(f"the house fallback count is missing or falls: {counts}")
    for s in samples:
        ladder = s.get("ladder") or {}
        if s.get("rooms") != report["rooms"]:
            out.append(f"t={s['t']}: {s.get('rooms')} rooms, not {report['rooms']}")
        if s.get("bot") != report["expect_bot"]:
            out.append(f"t={s['t']}: the served bot is {s.get('bot')!r}")
        if bool(ladder.get("enabled")) != on:
            out.append(f"t={s['t']}: the ladder is not {report['arm']}")
        if on:
            w = _worker(s)
            if ladder.get("model_tables", 0) < 1:
                out.append(f"t={s['t']}: no model table")
            if not w.get("alive") or w.get("spawns") != first.get("spawns") or w.get("failures") != first.get("failures"):
                out.append(f"t={s['t']}: the worker is not the same live child ({w})")
    return out


def _full(ladder: Frame) -> bool:
    return (ladder.get("tables") == ladder.get("max_tables") == CAPS.max_tables
            and ladder.get("model_tables") == CAPS.max_model_tables and not ladder.get("paused"))


def _active_client(counts: object) -> bool:
    if not isinstance(counts, dict):
        return False
    accepted, refused = counts.get("accepted"), counts.get("refused")
    return type(accepted) is int and accepted > 0 and type(refused) is int and refused >= 0


def _counter_delta(rows: list[Frame], key: str) -> int | None:
    """Subtract warmup only when every sample carries a cumulative counter."""
    values: list[int] = []
    for row in rows:
        value = row.get(key)
        if type(value) is not int or value < 0 or (values and value < values[-1]):
            return None
        values.append(value)
    return values[-1] - values[0] if len(values) >= 2 else None


def _cap_refusals(report: Frame) -> list[str]:
    if not report.get("at_caps") or report["arm"] != "on":
        return []
    why = []
    if report.get("house") != ["r56"]:
        why.append("expected R56 as the only configured house policy")
    if not report["health"] or any(not _full(s.get("ladder") or {}) for s in report["health"]):
        why.append("ladder below or outside table caps")
    workers = [_worker(s) for s in report["health"]]
    ladders = [s.get("ladder") or {} for s in report["health"]]
    for rows, key, metric in ((workers, "answered", "answered"), (workers, "unavailable", "worker_unavailable"),
                             (ladders, "house_fallbacks", "fallbacks")):
        delta = _counter_delta(rows, key)
        recorded = report["model"].get(metric)
        if delta is None or type(recorded) is not int or recorded != delta:
            why.append(f"missing, decreasing or inconsistent {key} counters")
        elif key != "answered" and delta:
            why.append(f"{key} increased during measurement")
    if (any(worker.get("alive") is not True for worker in workers)
            or any(_counter_delta(workers, key) != 0 for key in ("spawns", "failures"))):
        why.append("worker continuity unconfirmed")
    clients = report.get("client_actions", [])
    if not isinstance(clients, list) or len(clients) != CAPS.max_tables or not all(map(_active_client, clients)):
        why.append("expected accepted actions and refusal counts for every remote client")
    return why


def _work_refusals(report: Frame, floors: Floors) -> list[str]:
    """On the on arm, the worker did enough useful work and the tables
    substituted no house decision."""
    if report["arm"] != "on":
        return []
    model = report["model"]
    out = []
    if type(model.get("answered")) is not int:
        out.append("worker answer count unconfirmed")
    elif model["answered"] < floors.min_worker_answers:
        out.append(f"the worker answered {model['answered']} decisions, under {floors.min_worker_answers}")
    if model["fallbacks"]:
        out.append(f"the tables substituted {model['fallbacks']} house decisions")
    return out


def _room_errors(report: Frame) -> list[str]:
    return [f"room {r['room']}: client error" for r in report["per_room"] if r.get("errors")]


def refusals(report: Frame, floors: Floors) -> list[str]:
    """Why ``report`` is not evidence for its arm; empty when it is."""
    out = _cap_refusals(report) + _declare_refusals(report) + _room_errors(report)
    out += [f"a client stopped: {c}" for c in report["crashed"]]
    if report["elapsed_s"] < max(floors.min_seconds, 0.95 * report["seconds"]):
        out.append(f"measured {report['elapsed_s']:.0f} s of {report['seconds']:.0f}")
    rooms = report["per_room"]
    if len(rooms) != report["rooms"] or any(r["room"] is None for r in rooms):
        out.append(f"{sum(r['room'] is not None for r in rooms)} rooms opened, not {report['rooms']}")
    for r in rooms:
        if len(r["timings"]) < floors.min_timings_per_room:
            out.append(f"room {r['room']}: {len(r['timings'])} bot timings, under {floors.min_timings_per_room}")
        if len(r["echoes"]) < floors.min_echo_share * max(1, r["pings"]) or not r["echoes"]:
            out.append(f"room {r['room']}: {len(r['echoes'])} echoes of {r['pings']} pings")
    return out + _sample_refusals(report) + _work_refusals(report, floors)


def finish(report: Frame, floors: Floors, out: Path) -> int:
    """Judge, write and print the report; 0 when VALID, 3 when REFUSED."""
    why = refusals(report, floors)
    report["verdict"], report["refusals"] = ("REFUSED", why) if why else ("VALID", [])
    timings = [x for r in report["per_room"] for x in r["timings"]]
    echoes = [x for r in report["per_room"] for x in r["echoes"]]
    report["summary"] = {"bot_compute_s": summary(timings), "ws_echo_s": summary(echoes),
                         "phase_compute_s": phase_compute([report])}
    out.write_text(json.dumps(report, indent=1))
    print(json.dumps({k: report[k] for k in ("arm", "verdict", "refusals", "summary", "model")}, indent=1))
    return REFUSED_EXIT if why else 0


# ------------------------------------------------------------ run
async def _health(http: httpx2.AsyncClient) -> Frame:
    return (await http.get("/healthz")).json()


async def _model_table_up(http: httpx2.AsyncClient, timeout: float, *, at_caps: bool) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        ladder = (await _health(http))["ladder"]
        if (ladder.get("model_tables", 0) >= 1 and ladder.get("worker", {}).get("alive")
                and (not at_caps or _full(ladder))):
            return True
        await asyncio.sleep(1.0)
    return False


async def _measure(http: httpx2.AsyncClient, seconds: float, tasks: list[asyncio.Future[None]]) -> list[Frame]:
    """``/healthz`` at the start and every 15 s for ``seconds``, or until a
    client stops."""
    start = time.monotonic()
    samples = [_sample(await _health(http), 0.0)]
    while time.monotonic() - start < seconds and not any(t.done() for t in tasks):
        await asyncio.sleep(min(15.0, max(0.0, seconds - (time.monotonic() - start))))
        samples.append(_sample(await _health(http), time.monotonic() - start))
    return samples


def _model(samples: list[Frame], ladder: LadderClient | None) -> Frame:
    workers = [_worker(s) for s in samples]
    ladders = [s.get("ladder") or {} for s in samples]
    enabled = any(row.get("enabled") for row in ladders)
    return {"answered": _counter_delta(workers, "answered") if enabled else 0,
            "fallbacks": _counter_delta(ladders, "house_fallbacks") if enabled else 0,
            "worker_unavailable": _counter_delta(workers, "unavailable") if enabled else 0,
            "rss_mb": [_worker(s).get("rss_mb") for s in samples],
            "ladder_client": None if ladder is None else {"actions": ladder.actions, "refused": ladder.refused}}


def _clients(args: argparse.Namespace, base: str) -> list[LadderClient]:
    if args.arm == "off":
        return []
    slots = asyncio.Semaphore(3) if args.at_caps else None
    rng = random.Random(args.seed)
    return [LadderClient(base, random.Random(rng.random()), slots=slots)
            for _ in range(CAPS.max_tables if args.at_caps else 1)]


async def _register_clients(http: httpx2.AsyncClient, clients: list[LadderClient]) -> None:
    # A single source network may register three bots per ten minutes.
    # Complete admission before queueing anyone or starting the warmup.
    for i, client in enumerate(clients):
        if i and i % 3 == 0:
            await asyncio.sleep(601)
        await client.register(http)


async def run(args: argparse.Namespace) -> int:
    stop = asyncio.Event()
    tasks: list[asyncio.Future[None]] = []
    clients = _clients(args, args.url.rstrip("/"))
    house = []
    async with httpx2.AsyncClient(base_url=args.url.rstrip("/"), timeout=30) as http:
        if clients:
            await _register_clients(http, clients)
            tasks.extend(asyncio.ensure_future(c.run(stop)) for c in clients)
            if not await _model_table_up(http, 300.0, at_caps=args.at_caps):
                print("no model table came up", file=sys.stderr)
        if clients and args.at_caps:
            house = (await http.get("/api/ladder/info")).json()["house"]
        rooms = [HumanRoom(args.url.rstrip("/").replace("http", "ws", 1), n, args.think, args.ping_every,
                           random.Random(f"{args.seed}:room:{n}"))
                 for n in range(args.rooms)]
        tasks += [asyncio.ensure_future(r.run(stop)) for r in rooms]
        await asyncio.sleep(args.warmup)
        since, started = time.time(), time.monotonic()
        for r in rooms:
            r.measuring = True
        for client in clients:
            client.actions = client.refused = 0
        samples = await _measure(http, args.seconds, tasks)
        elapsed = time.monotonic() - started
        for r in rooms:
            r.measuring = False
        client_actions = [c.counts() for c in clients]
        stop.set()
        results = await asyncio.gather(*tasks, return_exceptions=True)
    report = {
        "run_id": args.run_id, "arm": args.arm, "seconds": args.seconds, "elapsed_s": elapsed, "rooms": args.rooms,
        "think_s": args.think, "ping_every_s": args.ping_every, "warmup_s": args.warmup, "expect_bot": args.expect_bot,
        "per_room": [{"room": r.room, "rounds": r.rounds, "pings": r.pings, "errors": r.errors,
                      "echoes": r.rtts, **room_timings(Path(args.logs), r.room, since, elapsed=elapsed)}
                     for r in rooms],
        "seed": args.seed, "at_caps": args.at_caps, "house": house,
        "client_actions": client_actions,
        "model": _model(samples, clients[0] if len(clients) == 1 else None), "health": samples,
        "crashed": [repr(r) for r in results if isinstance(r, BaseException)],
    }
    return finish(report, Floors(min_seconds=args.min_seconds), Path(args.out))


# ------------------------------------------------------------ compare
def container_end(path: Path) -> Frame:
    """The run id, the cgroup's memory peak and OOM kills, and Docker's
    ``State.OOMKilled`` (the runner's ``docker inspect`` line, ``true`` or
    ``false`` then the status), from the runner's end record. A value the
    record lacks or that does not parse is None."""
    lines = path.read_text().splitlines()
    pairs = dict(line.split(maxsplit=1) for line in lines if len(line.split()) == 2
                 and line.split()[0] in ("run_id", "peak", "oom_kill"))
    inspect = [line.split()[0] for line in lines if line.split()[:1] in (["true"], ["false"])
               and len(line.split()) == 2]

    def number(key: str) -> int | None:
        try:
            return int(pairs[key])
        except (KeyError, ValueError):
            return None
    return {"run_id": pairs.get("run_id"), "peak": number("peak"), "oom_kill": number("oom_kill"),
            "oom_killed": inspect[0] == "true" if len(inspect) == 1 else None}


def _comparison_refusals(off: list[Frame], on: list[Frame], containers: list[Frame]) -> list[str]:
    reports = off + on
    why = [f"{r.get('arm')} report {r.get('run_id')} is {r.get('verdict')}" for r in reports
           if r.get("verdict") != "VALID"]
    for report in reports:
        why.extend(_room_errors(report))
        why.extend(_declare_refusals(report))
    for report in on:
        why.extend(_cap_refusals(report))
        if report.get("at_caps"):
            why.extend(_work_refusals(report, Floors()))
    why += [f"an off report is {r.get('arm')}" for r in off if r.get("arm") != "off"]
    why += [f"an on report is {r.get('arm')}" for r in on if r.get("arm") != "on"]
    if len(off) != RUNS_PER_ARM or len(on) != RUNS_PER_ARM:
        why.append(f"{len(off)} off and {len(on)} on runs, not {RUNS_PER_ARM} each")
    ids = [r.get("run_id") for r in reports]
    if None in ids or len(set(ids)) != len(ids):
        why.append(f"the runs are not distinct: {ids}")
    workloads = {json.dumps({k: r.get(k) for k in WORKLOAD_KEYS}, sort_keys=True) for r in reports}
    if len(workloads) != 1:
        why.append(f"the runs differ in workload or duration: {sorted(workloads)}")
    if len(containers) != len(reports):
        why.append(f"{len(containers)} container records for {len(reports)} reports")
    why += [f"container record {c.get('run_id')} is not run {r.get('run_id')}'s"
            for r, c in zip(reports, containers, strict=False) if c.get("run_id") != r.get("run_id")]
    why += [f"container record {c.get('run_id')} lacks {k}" for c in containers
            for k in ("peak", "oom_kill", "oom_killed") if c.get(k) is None]
    return why


def compare(off: list[Frame], on: list[Frame], containers: list[Frame]) -> Frame:
    """The bar over the declared runs, pooled per arm; ``REFUSED`` when the
    inputs are not those runs' evidence."""
    why = _comparison_refusals(off, on, containers)
    if why:
        return {"verdict": "REFUSED", "refusals": why}

    def pooled(reports: list[Frame], key: str) -> list[float]:
        return [x for r in reports for room in r["per_room"] for x in room[key]]
    bot_off, bot_on = summary(pooled(off, "timings")), summary(pooled(on, "timings"))
    echo_off, echo_on = summary(pooled(off, "echoes")), summary(pooled(on, "echoes"))
    peak = max(int(c["peak"]) for c in containers)
    checks = {
        "bot_p99": bot_on["p99"] <= 1.10 * bot_off["p99"],
        "echo_p99": echo_on["p99"] <= max(1.10 * echo_off["p99"], echo_off["p99"] + 0.005),
        "memory": peak < MEMORY_LIMIT and all(c["oom_kill"] == 0 and c["oom_killed"] is False for c in containers),
    }
    declarations = {}
    if off[0].get("at_caps"):
        for arm, reports in (("off", off), ("on", on)):
            declarations[arm] = _declare_summary([row for r in reports for room in r["per_room"]
                                                  for row in room["declarations"]])
            declarations[arm]["cut_at_shutdown"] = sum(room["cut_at_shutdown"] for r in reports
                                                       for room in r["per_room"])
    return {"verdict": "PASS" if all(checks.values()) else "FAIL", "checks": checks,
            "declarations": declarations,
            "phase_compute_s": {"off": phase_compute(off), "on": phase_compute(on)},
            "worker_answers_per_minute": [60 * r["model"]["answered"] / r["elapsed_s"] for r in on],
            "bot_compute_s": {"off": bot_off, "on": bot_on, "p99_ratio": bot_on["p99"] / bot_off["p99"]},
            "ws_echo_s": {"off": echo_off, "on": echo_on, "p99_ratio": echo_on["p99"] / echo_off["p99"]},
            "memory_peak_bytes": peak, "worker_rss_mb": [m for r in on for m in r["model"]["rss_mb"] if m],
            "model": [r["model"] for r in on]}


def _parse(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--url", required=True)
    r.add_argument("--arm", choices=("off", "on"), required=True)
    r.add_argument("--seconds", type=float, default=600.0)
    r.add_argument("--min-seconds", type=float, default=Floors.min_seconds)
    r.add_argument("--warmup", type=float, default=20.0)
    r.add_argument("--at-caps", action="store_true")
    r.add_argument("--rooms", type=int, default=2)
    r.add_argument("--think", type=float, default=1.0)
    r.add_argument("--ping-every", type=float, default=0.5)
    r.add_argument("--expect-bot", default=R56_BOT)
    r.add_argument("--logs", required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--seed", type=int, default=0)
    r.add_argument("--run-id", required=True, help="the id the runner also writes into the container record")
    c = sub.add_parser("compare")
    c.add_argument("--off", nargs="+", required=True)
    c.add_argument("--on", nargs="+", required=True)
    c.add_argument("--container", nargs="+", required=True, help="end records, in --off then --on order")
    c.add_argument("--out", required=True)
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse(argv)
    if args.cmd == "run":
        return asyncio.run(run(args))
    load = lambda paths: [json.loads(Path(x).read_text()) for x in paths]  # noqa: E731
    verdict = compare(load(args.off), load(args.on), [container_end(Path(x)) for x in args.container])
    Path(args.out).write_text(json.dumps(verdict, indent=1))
    print(json.dumps(verdict, indent=1))
    return REFUSED_EXIT if verdict["verdict"] == "REFUSED" else 0


if __name__ == "__main__":
    raise SystemExit(main())
