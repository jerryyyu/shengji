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
import contextlib
import json
import random
import secrets
import statistics
import sys
import time
from pathlib import Path
from typing import Any

import httpx2
import websockets

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shengji.engine.cards import Ordering  # noqa: E402
from shengji.engine.round import Round, Trick, TrickPlay  # noqa: E402
from shengji.harvest.legal import enumerate_legal  # noqa: E402


def _pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))]


def summary(values: list[float]) -> dict[str, Any]:
    return {"n": len(values), "p50": _pct(values, 0.5), "p90": _pct(values, 0.9), "p99": _pct(values, 0.99),
            "max": max(values) if values else None, "mean": statistics.fmean(values) if values else None}


def _code(card: Any) -> str:
    return card["code"] if isinstance(card, dict) else card


def choose(st: dict[str, Any], rng: random.Random) -> list[int]:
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


class HumanRoom:
    """One guest at a table with three served bots."""

    def __init__(self, ws_url: str, n: int, think: float, ping_every: float, rng: random.Random) -> None:
        self.url = f"{ws_url}/ws?device=bench{n}{secrets.token_hex(8)}"
        self.n = n
        self.think = think
        self.ping_every = ping_every
        self.rng = rng
        self.room: str | None = None
        self.rtts: list[float] = []
        self.measuring = False
        self.sent: dict[int, float] = {}
        self.rounds = 0
        self.errors: list[str] = []
        self.games = 0

    async def run(self, stop: asyncio.Event) -> None:
        async with websockets.connect(self.url, max_size=None) as ws:
            await ws.send(json.dumps({"type": "create_room", "start": True, "name": f"Bench{self.n}",
                                      "bot_level": "advanced"}))
            pinger = asyncio.ensure_future(self._ping(ws, stop))
            acted: tuple[Any, ...] | None = None
            moves: set[asyncio.Future[None]] = set()
            try:
                while not stop.is_set():
                    try:
                        raw = await asyncio.wait_for(ws.recv(), 1.0)
                    except TimeoutError:
                        continue
                    msg = json.loads(raw)
                    t = msg.get("type")
                    if t == "pong":
                        sent = self.sent.pop(msg.get("nonce"), None)
                        if sent is not None and self.measuring:
                            self.rtts.append(time.perf_counter() - sent)
                        continue
                    if t == "error":
                        self.errors.append(str(msg.get("code") or msg.get("message")))
                        acted = None
                        continue
                    if t != "state":
                        continue
                    self.room = msg.get("room") or self.room
                    key = (msg.get("phase"), msg.get("turn"), msg.get("tricks_done"),
                           len((msg.get("trick") or {}).get("plays", [])), len(msg.get("hand", [])))
                    if msg.get("phase") == "round_end" and msg.get("you") not in (msg.get("ready") or []):
                        if acted != key:
                            acted = key
                            self.rounds += 1
                            await ws.send(json.dumps({"type": "next_round"}))
                    elif msg.get("phase") == "game_over":
                        if acted != key:
                            acted = key
                            self.games += 1
                            await ws.send(json.dumps({"type": "next_round"}))
                    elif msg.get("phase") in ("play", "bury") and msg.get("turn") == msg.get("you") and acted != key:
                        acted = key
                        # think in a task: the socket keeps being read, so a
                        # pong is timed when it arrives
                        moves.add(asyncio.ensure_future(self._move(ws, msg)))
                        moves = {m for m in moves if not m.done()}
            finally:
                for task in (pinger, *moves):
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await task

    async def _move(self, ws: Any, st: dict[str, Any]) -> None:
        await asyncio.sleep(self.think)
        await ws.send(json.dumps({"type": st["phase"], "card_ids": choose(st, self.rng)}))

    async def _ping(self, ws: Any, stop: asyncio.Event) -> None:
        nonce = 0
        while not stop.is_set():
            await asyncio.sleep(self.ping_every)
            nonce += 1
            self.sent[nonce] = time.perf_counter()
            await ws.send(json.dumps({"type": "ping", "nonce": nonce}))


class LadderClient:
    """One remote ladder bot: pass, a random burial, a random legal play."""

    def __init__(self, base: str, rng: random.Random) -> None:
        self.base = base
        self.rng = rng
        self.actions = 0
        self.refused = 0

    async def run(self, stop: asyncio.Event) -> None:
        async with httpx2.AsyncClient(base_url=self.base, timeout=60) as http:
            reg = await http.post("/api/ladder/bots", json={"name": f"Bench {secrets.token_hex(3)}"})
            reg.raise_for_status()
            headers = {"Authorization": f"Bearer {reg.json()['api_key']}"}
            (await http.post("/api/ladder/queue", headers=headers)).raise_for_status()
            game: str | None = None
            rev: int | None = None
            while not stop.is_set():
                if game is None:
                    await asyncio.sleep(2.0)
                    got = (await http.get("/api/ladder/games/active", headers=headers)).json()
                    live = [g for g in got.get("games", []) if g["status"] == "active"]
                    game, rev = (live[0]["id"], None) if live else (None, None)
                    continue
                params = {"after_rev": rev, "wait": 20} if rev is not None else {}
                r = await http.get(f"/api/ladder/games/{game}/view", headers=headers, params=params)
                if r.status_code == 429:
                    await asyncio.sleep(float(r.headers.get("Retry-After", "1")))
                    continue
                view = r.json()
                if r.status_code != 200 or view.get("status") != "active":
                    game = None
                    continue
                rev = view["rev"]
                action = self._answer(view)
                if action is None:
                    continue
                a = await http.post(f"/api/ladder/games/{game}/action", headers=headers,
                                    json={"rev": rev, "action": action})
                self.actions += 1
                self.refused += a.status_code != 200

    def _answer(self, view: dict[str, Any]) -> dict[str, Any] | None:
        decision = view.get("decision")
        if decision is None:
            return None
        if decision["type"] == "declare":
            return {"type": "pass"} if view["round"]["deal"]["final"] else None
        if decision["type"] == "bury":
            return {"type": "bury", "cards": self.rng.sample(view["round"]["hand"], decision["bury_count"])}
        return {"type": "play", "cards": self.rng.choice(decision["legal"]["actions"])}


async def _health(http: httpx2.AsyncClient) -> dict[str, Any]:
    return (await http.get("/healthz")).json()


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


async def main(args: argparse.Namespace) -> int:
    rng = random.Random(args.seed)
    base = args.url.rstrip("/")
    ws_base = base.replace("http", "ws", 1)
    stop = asyncio.Event()
    async with httpx2.AsyncClient(base_url=base, timeout=30) as http:
        health = await _health(http)
        if bool(health.get("ladder", {}).get("enabled")) != (args.arm == "on"):
            print(f"the server's ladder is not {args.arm}: {health.get('ladder')}", file=sys.stderr)
            return 2
        tasks = []
        ladder = None
        if args.arm == "on":
            ladder = LadderClient(base, random.Random(rng.random()))
            tasks.append(asyncio.ensure_future(ladder.run(stop)))
            deadline = time.monotonic() + 300
            while True:
                lb = (await _health(http))["ladder"]
                if lb.get("model_tables", 0) >= 1 and lb.get("worker", {}).get("alive"):
                    break
                if time.monotonic() > deadline:
                    print(f"no model table came up: {lb}", file=sys.stderr)
                    return 2
                await asyncio.sleep(1.0)
        rooms = [HumanRoom(ws_base, n, args.think, args.ping_every, random.Random(rng.random()))
                 for n in range(args.rooms)]
        tasks += [asyncio.ensure_future(r.run(stop)) for r in rooms]
        await asyncio.sleep(args.warmup)
        since = time.time()
        for r in rooms:
            r.measuring = True
        samples = []
        end = time.monotonic() + args.seconds
        while time.monotonic() < end:
            await asyncio.sleep(min(15.0, max(0.0, end - time.monotonic())))
            h = await _health(http)
            samples.append({"t": round(time.time() - since, 1), "rooms": h.get("rooms"), "ladder": h.get("ladder")})
            if any(t.done() for t in tasks):
                break
        stop.set()
        results = await asyncio.gather(*tasks, return_exceptions=True)
    crashed = [repr(r) for r in results if isinstance(r, BaseException)]
    timings = bot_timings(Path(args.logs), {r.room for r in rooms if r.room}, since)
    report = {
        "arm": args.arm, "seconds": args.seconds, "rooms": args.rooms, "think_s": args.think,
        "bot_compute_s": {"all": summary([x for v in timings.values() for x in v]),
                          **{k: summary(v) for k, v in timings.items()}},
        "ws_echo_s": summary([x for r in rooms for x in r.rtts]),
        "human_rounds": sum(r.rounds for r in rooms),
        "room_errors": [e for r in rooms for e in r.errors],
        "ladder_client": None if ladder is None else {"actions": ladder.actions, "refused": ladder.refused},
        "health": samples, "crashed": crashed,
    }
    Path(args.out).write_text(json.dumps(report, indent=1))
    print(json.dumps({k: report[k] for k in ("arm", "bot_compute_s", "ws_echo_s", "human_rounds", "crashed")},
                     indent=1))
    return 1 if crashed else 0


def _parse(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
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
