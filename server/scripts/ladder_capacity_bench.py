"""Human-room latency with and without a ladder model table: the client side.

The server under test runs elsewhere (for the house-bot capacity check, a
Linux container limited to one CPU and 2 GB, like Fly's performance-1x) and
this script drives it over loopback for ``--seconds``:

- ``--rooms`` human rooms, each one guest with three Advanced (served) bots,
  playing its own turns after ``--think`` seconds with a legal play it works
  out from its own state frame, and Next at each round end;
- a WebSocket echo (``ping``/``pong``) every ``--ping-every`` seconds on each
  room's socket;
- with ``--arm on``, one remote ladder bot that registers, queues and plays
  its seat at random, so the matchmaker seats it with model house bots.
  Measuring starts once ``/healthz`` shows the model table and a live worker.

Afterwards it reads the rooms' ``bot_timing`` records from ``--logs`` (the
server's ``SHENGJI_LOG_DIR``, mounted out of the container) and writes the
report: p50/p90/p99 of the bots' compute seconds by phase, of the echo
round trip, and the ``/healthz`` samples (the ladder block carries the
worker's resident memory).

    python scripts/ladder_capacity_bench.py --url http://127.0.0.1:8765 \\
        --arm on --seconds 600 --logs /tmp/run/logs --out /tmp/run/report.json
"""
from __future__ import annotations

import argparse
import asyncio
import json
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

Frame = dict[str, Any]


def _pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))]


def summary(values: list[float]) -> dict[str, Any]:
    return {"n": len(values), "p50": _pct(values, 0.5), "p90": _pct(values, 0.9), "p99": _pct(values, 0.99),
            "max": max(values) if values else None, "mean": statistics.fmean(values) if values else None}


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
        task.add_done_callback(self._tasks.discard)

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
            nonce += 1
            self._sent[nonce] = time.perf_counter()
            await ws.send(json.dumps({"type": "ping", "nonce": nonce}))


@dataclass
class LadderClient:
    """One remote ladder bot: pass, a random burial, a random legal play."""
    base: str
    rng: random.Random
    actions: int = 0
    refused: int = 0

    async def run(self, stop: asyncio.Event) -> None:
        async with httpx2.AsyncClient(base_url=self.base, timeout=60) as http:
            reg = await http.post("/api/ladder/bots", json={"name": f"Bench {secrets.token_hex(3)}"})
            reg.raise_for_status()
            headers = {"Authorization": f"Bearer {reg.json()['api_key']}"}
            (await http.post("/api/ladder/queue", headers=headers)).raise_for_status()
            while not stop.is_set():
                await asyncio.sleep(2.0)
                got = (await http.get("/api/ladder/games/active", headers=headers)).json()
                live = [g["id"] for g in got.get("games", []) if g["status"] == "active"]
                if live:
                    await self._play(http, live[0], headers=headers, stop=stop)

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


def bot_timings(logs: Path, rooms: set[str], since: float) -> dict[str, list[float]]:
    """The served bots' compute seconds in ``rooms`` after ``since``, by phase."""
    out: dict[str, list[float]] = {"play": [], "bury": []}
    for code in rooms:
        path = logs / f"{code}.jsonl"
        if not path.exists():
            continue
        for line in path.read_text().splitlines():
            rec = json.loads(line)
            if rec.get("e") == "bot_timing" and rec.get("acted") and rec["t"] >= since:
                out.setdefault(rec["phase"], []).append(rec["compute_seconds"])
    return out


async def _health(http: httpx2.AsyncClient) -> Frame:
    return (await http.get("/healthz")).json()


async def _model_table_up(http: httpx2.AsyncClient, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        ladder = (await _health(http))["ladder"]
        if ladder.get("model_tables", 0) >= 1 and ladder.get("worker", {}).get("alive"):
            return True
        await asyncio.sleep(1.0)
    return False


async def _measure(http: httpx2.AsyncClient, seconds: float, tasks: list[asyncio.Future[None]]) -> list[Frame]:
    """``/healthz`` every 15 s for ``seconds``, or until a client stops."""
    samples, start = [], time.monotonic()
    while time.monotonic() - start < seconds and not any(t.done() for t in tasks):
        await asyncio.sleep(min(15.0, max(0.0, seconds - (time.monotonic() - start))))
        h = await _health(http)
        samples.append({"t": round(time.monotonic() - start, 1), "rooms": h.get("rooms"), "ladder": h.get("ladder")})
    return samples


async def main(args: argparse.Namespace) -> int:
    rng = random.Random(args.seed)
    base = args.url.rstrip("/")
    stop = asyncio.Event()
    tasks: list[asyncio.Future[None]] = []
    ladder = LadderClient(base, random.Random(rng.random())) if args.arm == "on" else None
    async with httpx2.AsyncClient(base_url=base, timeout=30) as http:
        if bool((await _health(http)).get("ladder", {}).get("enabled")) != (ladder is not None):
            print(f"the server's ladder is not {args.arm}", file=sys.stderr)
            return 2
        if ladder is not None:
            tasks.append(asyncio.ensure_future(ladder.run(stop)))
            if not await _model_table_up(http, 300.0):
                print("no model table came up", file=sys.stderr)
                return 2
        rooms = [HumanRoom(base.replace("http", "ws", 1), n, args.think, args.ping_every, random.Random(rng.random()))
                 for n in range(args.rooms)]
        tasks += [asyncio.ensure_future(r.run(stop)) for r in rooms]
        await asyncio.sleep(args.warmup)
        since = time.time()
        for r in rooms:
            r.measuring = True
        samples = await _measure(http, args.seconds, tasks)
        stop.set()
        results = await asyncio.gather(*tasks, return_exceptions=True)
    timings = bot_timings(Path(args.logs), {r.room for r in rooms if r.room}, since)
    report = {
        "arm": args.arm, "seconds": args.seconds, "rooms": args.rooms, "think_s": args.think,
        "bot_compute_s": {"all": summary([x for v in timings.values() for x in v]),
                          **{k: summary(v) for k, v in timings.items()}},
        "ws_echo_s": summary([x for r in rooms for x in r.rtts]),
        "human_rounds": sum(r.rounds for r in rooms),
        "room_errors": [e for r in rooms for e in r.errors],
        "ladder_client": None if ladder is None else {"actions": ladder.actions, "refused": ladder.refused},
        "health": samples, "crashed": [repr(r) for r in results if isinstance(r, BaseException)],
    }
    Path(args.out).write_text(json.dumps(report, indent=1))
    print(json.dumps({k: report[k] for k in ("arm", "bot_compute_s", "ws_echo_s", "human_rounds", "crashed")},
                     indent=1))
    return 1 if report["crashed"] else 0


def _parse(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    p.add_argument("--url", required=True)
    p.add_argument("--arm", choices=("off", "on"), required=True)
    p.add_argument("--seconds", type=float, default=600.0)
    p.add_argument("--warmup", type=float, default=20.0)
    p.add_argument("--rooms", type=int, default=2)
    p.add_argument("--think", type=float, default=1.0)
    p.add_argument("--ping-every", type=float, default=0.5)
    p.add_argument("--logs", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--seed", type=int, default=0)
    return p.parse_args(argv)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(_parse())))
