"""The capacity bench's reader (``scripts/ladder_capacity_bench.py``) refuses
evidence that does not cover its arm, before any capacity run counts.

Stub controls: an empty report, partial ones (a room missing, a short
window, too few timings or echoes, a room gone from ``/healthz`` midway),
a dead or restarted worker, model fallbacks, another served bot and a flipped
ladder are each REFUSED with exit 3; a complete report is VALID; the
comparison refuses any input that is not VALID, a run count other than
the declared two per arm, a run given twice, runs of different workload or
duration, and a container record from another run; it judges the written
bar on pooled samples."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "ladder_capacity_bench.py"
_spec = importlib.util.spec_from_file_location("ladder_capacity_bench", SCRIPT)
assert _spec is not None and _spec.loader is not None
bench = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = bench
_spec.loader.exec_module(bench)

FLOORS = bench.Floors()
BOT = "served-bot"


def _health(t: float, *, arm: str, answered: int = 0, alive: bool = True, spawns: int = 1, failures: int = 0,
            rooms: int = 2, bot: str = BOT, unavailable: int = 0) -> dict[str, Any]:
    ladder: dict[str, Any] = {"enabled": arm == "on"}
    if arm == "on":
        ladder.update(model_tables=1, house_fallbacks=0, worker={"alive": alive, "spawns": spawns, "failures": failures,
                                              "answered": answered, "unavailable": unavailable, "rss_mb": 400.0})
    return {"t": t, "rooms": rooms, "bot": bot, "ladder": ladder}


def valid(arm: str, *, scale: float = 1.0, echo: float = 0.002, run_id: str = "") -> dict[str, Any]:
    """A report that covers its arm: 600 s, two rooms, 150 timings and
    1100 of 1200 echoes each, a sample every 15 s."""
    samples = [_health(15.0 * i, arm=arm, answered=10 * i) for i in range(41)]
    return {
        "run_id": run_id or f"run-{arm}", "arm": arm, "seconds": 600.0, "elapsed_s": 600.2, "rooms": 2,
        "think_s": 1.0, "ping_every_s": 0.5, "warmup_s": 20.0, "expect_bot": BOT,
        "per_room": [{"room": code, "rounds": 6, "pings": 1200, "errors": [],
                      "timings": [scale * (0.05 + i / 1000) for i in range(150)],
                      "echoes": [echo] * 1100} for code in ("AAAA", "BBBB")],
        "model": {"answered": 400 if arm == "on" else 0, "fallbacks": 0, "worker_unavailable": 0, "rss_mb": [400.0],
                  "ladder_client": None},
        "health": samples, "crashed": [],
    }


def _judge(report: dict[str, Any], tmp_path: Path) -> tuple[int, dict[str, Any]]:
    out = tmp_path / "report.json"
    code = bench.finish(report, FLOORS, out)
    return code, json.loads(out.read_text())


@pytest.mark.parametrize("arm", ["off", "on"])
def test_a_complete_report_is_valid(tmp_path, arm):
    code, report = _judge(valid(arm), tmp_path)
    assert (code, report["verdict"], report["refusals"]) == (0, "VALID", [])


def _empty(r: dict[str, Any]) -> None:
    r["per_room"] = [{"room": None, "rounds": 0, "pings": 0, "errors": [], "timings": [], "echoes": []}] * 2
    r["model"]["answered"] = 0
    r["health"] = [_health(0.0, arm=r["arm"], rooms=0)] + [
        _health(15.0 * i, arm=r["arm"], rooms=0, alive=False) for i in range(1, 41)]


def _one_room_gone(r: dict[str, Any]) -> None:
    r["per_room"] = r["per_room"][:1]
    for s in r["health"][20:]:
        s["rooms"] = 1


def _short(r: dict[str, Any]) -> None:
    r["elapsed_s"] = 200.0
    r["health"] = r["health"][:14]


def _few_timings(r: dict[str, Any]) -> None:
    r["per_room"][1]["timings"] = r["per_room"][1]["timings"][:20]


def test_late_warmup_pong_cannot_mask_a_lost_measured_ping(tmp_path):
    import asyncio
    import random

    room = bench.HumanRoom("", 0, 0, 0, random.Random(0))
    stop = asyncio.Event()

    class Socket:
        async def send(self, data):
            nonce = json.loads(data)["nonce"]
            if nonce == 1:
                room.measuring = True
            else:
                room._on(self, {"type": "pong", "nonce": 1})
                stop.set()

    asyncio.run(room._ping(Socket(), stop))
    assert room.pings == 1
    report = valid("off")
    report["per_room"][0].update(pings=room.pings, echoes=room.rtts)
    assert _judge(report, tmp_path)[0] == 3
    assert room.rtts == []


def test_ending_the_window_freezes_ping_and_echo_counts(tmp_path, monkeypatch):
    import asyncio

    sent = asyncio.Event()
    output = tmp_path / "window.json"

    async def client(room, stop):
        class Socket:
            async def send(self, data):
                nonce = json.loads(data)["nonce"]
                if nonce == 1:
                    pong = {"type": "pong", "nonce": nonce}
                    room._on(self, pong)
                    room._on(self, pong)
                else:
                    sent.set()
                    await stop.wait()
                    room._on(self, {"type": "pong", "nonce": nonce})

        await room._ping(Socket(), stop)

    async def measure(http, seconds, tasks):
        await asyncio.wait_for(sent.wait(), 2)
        return [_health(t, arm="off") for t in (0, 1)]

    monkeypatch.setattr(bench.HumanRoom, "run", client)
    monkeypatch.setattr(bench, "_measure", measure)
    # No real room or bot timings, so only inspect the captured window.
    assert bench.main(["run", "--arm", "off", "--rooms", "1", "--warmup", "0", "--ping-every", "0",
                       "--url", "http://localhost", "--logs", str(tmp_path), "--out", str(output),
                       "--run-id", "window"]) == 3
    report = json.loads(output.read_text())
    assert report["crashed"] == []
    room = report["per_room"][0]
    assert room["pings"] == 2
    assert len(room["echoes"]) == 1


def _few_echoes(r: dict[str, Any]) -> None:
    r["per_room"][0]["echoes"] = r["per_room"][0]["echoes"][:300]


def _dead_worker(r: dict[str, Any]) -> None:
    for s in r["health"][10:]:
        s["ladder"]["worker"]["alive"] = False
    r["model"]["answered"] = 0
    r["model"]["fallbacks"] = 300


def _restarted_worker(r: dict[str, Any]) -> None:
    for s in r["health"][25:]:
        s["ladder"]["worker"].update(spawns=2, failures=1)


def _fallbacks(r: dict[str, Any]) -> None:
    r["model"]["fallbacks"] = 3


def _other_bot(r: dict[str, Any]) -> None:
    r["health"][7]["bot"] = "smart"


def _ladder_flipped(r: dict[str, Any]) -> None:
    r["health"][5]["ladder"]["enabled"] = r["arm"] != "on"


def _no_model_table(r: dict[str, Any]) -> None:
    r["health"][30]["ladder"]["model_tables"] = 0


def _fallback_count_missing(r: dict[str, Any]) -> None:
    del r["health"][12]["ladder"]["house_fallbacks"]


def _fallback_count_falls(r: dict[str, Any]) -> None:
    # 1 -> 2 -> 1: a count that lost a table's fallbacks
    for i, s in enumerate(r["health"]):
        s["ladder"]["house_fallbacks"] = 1 if i < 10 or i > 20 else 2


def _crashed(r: dict[str, Any]) -> None:
    r["crashed"] = ["ConnectionClosedError()"]


CONTROLS = {"empty": (_empty, "both"), "one room gone": (_one_room_gone, "both"), "short": (_short, "both"),
            "few timings": (_few_timings, "both"), "few echoes": (_few_echoes, "both"),
            "other served bot": (_other_bot, "both"), "ladder flipped": (_ladder_flipped, "both"),
            "client crashed": (_crashed, "both"), "dead worker": (_dead_worker, "on"),
            "restarted worker": (_restarted_worker, "on"), "fallbacks": (_fallbacks, "on"),
            "no model table": (_no_model_table, "on"), "fallback count missing": (_fallback_count_missing, "on"),
            "fallback count falls": (_fallback_count_falls, "on")}


@pytest.mark.parametrize("name", sorted(CONTROLS))
def test_each_stub_control_is_refused(tmp_path, name):
    spoil, arms = CONTROLS[name]
    for arm in ("off", "on") if arms == "both" else ("on",):
        report = valid(arm)
        spoil(report)
        code, written = _judge(report, tmp_path)
        assert code == bench.REFUSED_EXIT and written["verdict"] == "REFUSED" and written["refusals"], (name, arm)


def _runs(**on_kw: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """The declared four runs, VALID, with their container records."""
    off = [valid("off", run_id="r1"), valid("off", run_id="r3")]
    on = [valid("on", run_id="r2", **on_kw), valid("on", run_id="r4", **on_kw)]
    for r in off + on:
        r["verdict"] = "VALID"
    boxes = [{"run_id": r["run_id"], "peak": 900 * 1024**2, "oom_kill": 0, "oom_killed": False} for r in off + on]
    return off, on, boxes


def test_the_declared_runs_compare():
    assert bench.compare(*_runs())["verdict"] == "PASS"


def _invalid(off, on, boxes):
    on[0]["verdict"] = "REFUSED"


def _one_per_arm(off, on, boxes):
    del off[1], on[1], boxes[3], boxes[1]


def _same_report_twice(off, on, boxes):
    on[1] = on[0]
    boxes[3] = boxes[2]


def _other_think_time(off, on, boxes):
    for r in on:
        r["think_s"] = 5.0


def _other_duration(off, on, boxes):
    off[0]["seconds"] = 300.0


def _other_rooms(off, on, boxes):
    on[1]["rooms"] = 1


def _receipt_of_another_run(off, on, boxes):
    boxes[0], boxes[1] = boxes[1], boxes[0]


def _receipt_missing(off, on, boxes):
    boxes.pop()


def _no_docker_oom_witness(off, on, boxes):
    boxes[2]["oom_killed"] = None


def _no_cgroup_oom_count(off, on, boxes):
    boxes[1]["oom_kill"] = None


def _arm_swapped(off, on, boxes):
    off[0], on[0] = on[0], off[0]


COMPARE_CONTROLS = {f.__name__.strip("_"): f for f in (
    _invalid, _one_per_arm, _same_report_twice, _other_think_time, _other_duration, _other_rooms,
    _receipt_of_another_run, _receipt_missing, _no_docker_oom_witness, _no_cgroup_oom_count, _arm_swapped)}


@pytest.mark.parametrize("name", sorted(COMPARE_CONTROLS))
def test_each_comparison_control_is_refused(name):
    off, on, boxes = _runs()
    COMPARE_CONTROLS[name](off, on, boxes)
    verdict = bench.compare(off, on, boxes)
    assert verdict["verdict"] == "REFUSED" and verdict["refusals"], name


@pytest.mark.parametrize(("scale", "echo", "peak", "verdict"), [
    (1.05, 0.002, 900, "PASS"), (1.2, 0.002, 900, "FAIL"), (1.0, 0.009, 900, "FAIL"),
    (1.0, 0.0065, 900, "PASS"), (1.0, 0.002, 2100, "FAIL")])
def test_the_bar(scale, echo, peak, verdict):
    off, on, boxes = _runs(scale=scale, echo=echo)
    for box in boxes:
        box["peak"] = peak * 1024**2
    assert bench.compare(off, on, boxes)["verdict"] == verdict


def test_the_container_record(tmp_path):
    path = tmp_path / "end.txt"
    path.write_text("run_id r1\npeak 538288128\nlow 0\nhigh 0\nmax 0\noom 0\noom_kill 0\noom_group_kill 0\n"
                    "false running\n")
    assert bench.container_end(path) == {"run_id": "r1", "peak": 538288128, "oom_kill": 0, "oom_killed": False}
    path.write_text("run_id r2\npeak 2147483648\noom 1\noom_kill 1\ntrue exited\n")
    assert bench.container_end(path) == {"run_id": "r2", "peak": 2147483648, "oom_kill": 1, "oom_killed": True}


def test_a_record_without_a_parseable_docker_witness_reads_as_missing(tmp_path):
    path = tmp_path / "end.txt"
    path.write_text("run_id r1\npeak 538288128\noom 0\noom_kill 0\n")
    assert bench.container_end(path)["oom_killed"] is None
    path.write_text("run_id r1\npeak 538288128\noom_kill 0\nmaybe running\n")
    assert bench.container_end(path)["oom_killed"] is None
    path.write_text("run_id r1\npeak lots\noom_kill zero\nfalse running\n")
    got = bench.container_end(path)
    assert got["peak"] is None and got["oom_kill"] is None and got["oom_killed"] is False


def _capped_runs():
    off, on, boxes = _runs()
    for r in off + on:
        r.update(at_caps=True, seed=0)
        for room in r["per_room"]:
            room["cut_at_shutdown"] = 0
            room["declarations"] = [{"event": "completed", "room": room["room"], "start_s": 1.0, "final": False,
                                     "elapsed_s": 0.150, "queue_s": 0.025}]
    for r in on:
        r.update(house=["r56"], client_actions=[{"accepted": 10, "refused": 0} for _ in range(6)])
        for sample in r["health"]:
            sample["ladder"].update(tables=6, max_tables=6)
    return off, on, boxes


@pytest.mark.parametrize(("index", "changes"), [
    (5, {"answered": 0}), (0, {"answered": None}), (4, {"unavailable": False}),
    (2, {"alive": False}), (-1, {"spawns": 2}),
])
def test_cap_worker_counter_or_continuity_fault(tmp_path, index, changes):
    off, on, boxes = _capped_runs()
    report = on[0]
    report["health"][index]["ladder"]["worker"].update(changes)
    report["model"] = bench._model(report["health"], None)
    assert _judge(report, tmp_path)[0] == 3
    report["verdict"] = "VALID"
    assert bench.compare(off, on, boxes)["verdict"] == "REFUSED"


@pytest.mark.parametrize("fault", ["missing", "stale", "fallback", "idle"])
def test_cap_worker_evidence_survives_comparison(tmp_path, fault):
    off, on, boxes = _capped_runs()
    report = on[0]
    samples = report["health"]
    for sample in samples:
        worker = sample["ladder"]["worker"]
        worker["answered"] = 75 if fault == "idle" else 75 + worker["answered"]
        worker["unavailable"] = 2
        if fault == "missing":
            del worker["unavailable"]
    if fault == "fallback":
        samples[-1]["ladder"]["house_fallbacks"] += 1
    report["model"] = bench._model(samples, None)
    if fault == "stale":
        assert report["model"]["answered"] == 400
        assert report["model"]["worker_unavailable"] == 0
        assert _judge(report, tmp_path)[0] == 0
        assert bench.compare(off, on, boxes)["verdict"] == "PASS"
        report["model"]["answered"] += 1
    assert _judge(report, tmp_path)[0] == 3
    report["verdict"] = "VALID"
    assert bench.compare(off, on, boxes)["verdict"] == "REFUSED"


def test_capped_workload_checks_every_sample_and_client():
    off, on, boxes = _capped_runs()
    assert bench.compare(off, on, boxes)["verdict"] == "PASS"
    ladder = on[0]["health"][3]["ladder"]
    for target, key, value in [(ladder, "tables", 5), (ladder, "max_tables", 7), (ladder, "model_tables", 2),
                               (on[0], "house", ["standard"]), (on[0], "client_actions", [1] * 5 + [0]),
                               (on[0]["model"], "worker_unavailable", 1)]:
        original = target[key]
        target[key] = value
        assert bench.refusals(on[0], FLOORS)
        assert bench.compare(off, on, boxes)["verdict"] == "REFUSED"
        target[key] = original
    off[0]["at_caps"] = False
    assert bench.compare(off, on, boxes)["verdict"] == "REFUSED"


@pytest.mark.parametrize("invalid", [1, None, {}, {"accepted": 1}, {"refused": 0},
                                    {"accepted": True, "refused": 0}, {"accepted": 1, "refused": -1}])
def test_capped_client_counts_require_both_integer_fields(invalid):
    off, on, boxes = _capped_runs()
    on[1]["client_actions"][2] = invalid
    assert bench.refusals(on[1], FLOORS)
    assert bench.compare(off, on, boxes)["verdict"] == "REFUSED"


@pytest.mark.parametrize("statuses", [(429,), (429, 200)])
def test_capped_client_must_get_an_action_accepted(statuses):
    import asyncio
    from types import SimpleNamespace

    async def exercise():
        client = bench._clients(SimpleNamespace(arm="on", at_caps=True, seed=1), "http://ladder.test")[0]
        stop = asyncio.Event()
        remaining = list(statuses)

        class Http:
            async def get(self, *args, **kwargs):
                view = {"status": "active", "rev": 1, "decision": {"type": "declare"},
                        "round": {"deal": {"final": True}}}
                return SimpleNamespace(status_code=200, json=lambda: view)

            async def post(self, *args, **kwargs):
                status = remaining.pop(0)
                if not remaining:
                    stop.set()
                return SimpleNamespace(status_code=status)

        await client._play(Http(), "game", headers={}, stop=stop)
        return client.counts()

    counts = asyncio.run(exercise())
    assert counts == {"accepted": statuses.count(200), "refused": 1}
    off, on, boxes = _capped_runs()
    on[0]["client_actions"][5] = counts
    assert bool(bench.refusals(on[0], FLOORS)) == (200 not in statuses)
    assert bench.compare(off, on, boxes)["verdict"] == ("PASS" if 200 in statuses else "REFUSED")


def test_six_clients_register_and_reach_six_real_tables_with_bounded_queue(tmp_path, monkeypatch):
    import asyncio
    from types import SimpleNamespace

    import httpx2

    from tests.ladder_routes_helpers import Env

    async def exercise():
        env = await Env(tmp_path).start()
        stop = asyncio.Event()
        clients = bench._clients(SimpleNamespace(arm="on", at_caps=True, seed=1), "http://ladder.test")
        tasks = []
        try:
            monkeypatch.setattr(bench, "asyncio", SimpleNamespace(sleep=env.clock.sleep))
            transport = httpx2.ASGITransport(app=env.app)
            async with httpx2.AsyncClient(transport=transport, base_url="http://ladder.test") as http:
                register = asyncio.create_task(bench._register_clients(http, clients))
                await env.drive(register.done)
                await register
                assert 601 <= env.clock.t <= 605
                assert len({c.key for c in clients}) == 6
                tasks = [asyncio.create_task(c._capped(http, {"Authorization": f"Bearer {c.key}"}, stop))
                         for c in clients]

                def full():
                    assert len(env.ladder.mm.queue) <= 3
                    assert not any(t.done() for t in tasks) and env.clock.t < 950
                    return len(env.ladder.mm.tables) == 6 and not env.ladder.mm.queue

                await env.drive(full)
                assert env.clock.t < 630

                def all_played():
                    assert full()
                    return all(c.counts()["accepted"] > 0 for c in clients)

                await env.drive(all_played)
        finally:
            stop.set()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await env.close()

    asyncio.run(exercise())


def test_declaration_completion_window_and_split(tmp_path, monkeypatch):
    import asyncio

    from shengji.api.model_serving import run_model_search
    from shengji.api.server import Room, _declare_logger

    room = Room(log_dir=tmp_path, code="AAAA")

    async def exercise():
        for t in (99, 101, 699, 701):
            monkeypatch.setattr("time.time", lambda t=t: t)
            await run_model_search(lambda: asyncio.sleep(0), _declare_logger(room, 2, None, final=t == 699))
            room.log_event("bot_timing", acted=True, compute_seconds=t / 1000)

    asyncio.run(exercise())
    data = bench.room_timings(tmp_path, "AAAA", 100, elapsed=600)
    assert data["timings"] == [0.101, 0.699]
    assert [d["final"] for d in data["declarations"]] == [False, True]
    assert [d["start_s"] + d["elapsed_s"] for d in data["declarations"]] == pytest.approx([1, 599])
    off, on, boxes = _capped_runs()
    on[0]["per_room"][0]["declarations"] = data["declarations"]
    assert not bench.refusals(on[0], FLOORS)
    data["declarations"][0].update(elapsed_s=0.1, queue_s=0.01)
    data["declarations"][1].update(elapsed_s=0.52, queue_s=0.02)
    result = bench.compare(off, on, boxes)
    assert result["verdict"] == "PASS"
    assert result["worker_answers_per_minute"] == pytest.approx([400 * 60 / 600.2] * 2)
    splits = result["declarations"]
    assert splits["on"]["all"]["elapsed_s"]["n"] == 5
    assert splits["on"]["all"]["elapsed_s"]["p99"] == 0.52
    assert splits["on"]["final"]["execution_s"]["p99"] == 0.5
    assert splits["on"]["final"]["queue_s"]["p99"] == 0.02
    assert splits["off"]["final"]["elapsed_s"]["p99"] is None
    assert splits["off"]["mid_deal"]["over_150ms"] == 0
    assert splits["on"]["final"]["over_150ms"] == 1


@pytest.mark.parametrize("arm", ["off", "on"])
def test_cap_requires_valid_declaration_evidence_in_each_room(tmp_path, arm):
    off, on, boxes = _capped_runs()
    report = (off if arm == "off" else on)[1]
    room = report["per_room"][1]
    row = room.pop("declarations")[0]
    changes = (
            {"room": "AAAA"}, {"event": "cancelled"}, {"event": "error"}, {"final": 1},
            {"start_s": -0.1}, {"start_s": report["elapsed_s"]}, {"elapsed_s": float("inf")},
            {"queue_s": None}, {"queue_s": float("nan")}, {"queue_s": -0.01}, {"queue_s": 0.16})
    for bad in [None, [], [None]] + [[{**row, **change}] for change in changes]:
        room["declarations"] = bad
        assert _judge(report, tmp_path)[0] == 3
        report["verdict"] = "VALID"
        assert bench.compare(off, on, boxes)["verdict"] == "REFUSED"


@pytest.mark.parametrize(("event", "duration", "end", "expected"), [
    ("heartbeat", 305, 605, "REFUSED"),
    ("cancelled", 305, 605, "REFUSED"),
    ("error", 305, 605, "REFUSED"),
    ("completed", 0.04, 600.02, "PASS"),
    ("cancelled", 0.04, 600.02, "PASS"),
    ("cancelled", 0.04, 599, "REFUSED"),
])
def test_window_selects_starts_and_preserves_late_tails(tmp_path, event, duration, end, expected):
    off, on, boxes = _capped_runs()
    room = on[0]["per_room"][0]
    base = {"e": "model_search", "phase": "declare", "room": room["room"], "final": False, "queue_seconds": 0}
    rows = [
        dict(base, event="completed", t=0.01, elapsed_seconds=0.2),
        dict(base, event="completed", t=10, elapsed_seconds=0.1),
        dict(base, event="queued", t=end - duration, elapsed_seconds=0),
        dict(base, event=event, t=end, elapsed_seconds=duration),
        {"e": "bot_timing", "acted": True, "t": 0.01, "compute_seconds": 0.2},
        {"e": "bot_timing", "acted": True, "t": 600.02, "compute_seconds": 0.04},
    ]
    (tmp_path / f"{room['room']}.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    data = bench.room_timings(tmp_path, room["room"], 0, elapsed=600)
    assert data.pop("timings") == [0.04]
    room.update(data)
    result = bench.compare(off, on, boxes)
    assert result["verdict"] == expected
    if expected == "REFUSED":
        assert bench.refusals(on[0], FLOORS)
    else:
        assert result["declarations"]["on"]["cut_at_shutdown"] == int(event == "cancelled")
        assert len(room["declarations"]) == (2 if event == "completed" else 1)
        if event == "completed":
            assert room["declarations"][-1]["start_s"] == pytest.approx(599.98)


def test_phase_compute_preserves_acted_samples_and_pools_each_arm(tmp_path):
    from shengji.api.server import Room

    room = Room(log_dir=tmp_path, code="ABCD")
    for phase, seconds, acted in (("bury", 0.45, True), ("play", 0.08, False), ("play", 0.12, True)):
        room.log_event("bot_timing", phase=phase, compute_seconds=seconds, acted=acted)
    first = json.loads((tmp_path / "ABCD.jsonl").read_text().splitlines()[0])
    data = bench.room_timings(tmp_path, "ABCD", first["t"] - 1, elapsed=2)
    assert data["timing_phases"] == ["bury", "play"]
    assert data["timings"] == [0.45, 0.12]
    off, on, boxes = _runs()
    assert bench.compare(off, on, boxes)["phase_compute_s"] == {"off": None, "on": None}
    for report in off + on:
        for human in report["per_room"]:
            human["timings"] = (data["timings"] if report["arm"] == "on" else [0.46, 0.11]) * 100
            human["timing_phases"] = data["timing_phases"] * 100
    result = bench.compare(off, on, boxes)
    assert result["verdict"] == "PASS"
    assert result["phase_compute_s"]["on"]["play"]["p99"] == 0.12
    assert result["phase_compute_s"]["off"]["bury"]["p99"] == 0.46
    assert result["phase_compute_s"]["off"]["play"]["p99"] == 0.11
    assert result["phase_compute_s"]["on"]["bury"]["n"] == 400
    for labels in (["play"], ["play"] * 200, ["play", "other"] * 100):
        for report in on:
            for human in report["per_room"]:
                human["timing_phases"] = labels
        assert bench.compare(off, on, boxes)["phase_compute_s"]["on"] is None


@pytest.mark.parametrize("fault", ["move", "ping", "next_round", "server", "shutdown"])
def test_room_failures_reach_report_and_comparison(tmp_path: Path, fault: str, monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    import random

    class Socket:
        async def send(self, data: str) -> None:
            assert json.loads(data)["type"] == fault
            raise ConnectionError("failed write")

    def fail_choice(_state: object, _rng: object) -> None:
        raise ValueError("invalid hand")

    async def exercise() -> list[str]:
        room = bench.HumanRoom("", 0, 0, 0, random.Random(0))
        socket = Socket()
        if fault == "server":
            room._on(socket, {"type": "error", "code": "invalid_play"})
        elif fault == "ping":
            room._spawn(room._ping(socket, asyncio.Event()))
        elif fault == "move":
            monkeypatch.setattr(bench, "choose", fail_choice)
            room._on_state(socket, {"phase": "play", "turn": 0, "you": 0, "hand": []})
        else:
            room._on_state(socket, {"phase": "round_end", "you": 0})
        pending = list(room._tasks)
        if fault == "shutdown":
            for task in pending:
                task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        assert not room._tasks
        return room.errors

    off, on, boxes = _runs()
    report = off[0]
    report["per_room"][0]["errors"] = asyncio.run(exercise())
    comparison = bench.compare(off, on, boxes)
    code, saved = _judge(report, tmp_path)
    if fault == "shutdown":
        assert comparison["verdict"] == "PASS" and code == 0
    else:
        assert code == 3 and saved["verdict"] == "REFUSED"
        assert comparison["verdict"] == "REFUSED"
        expected = {"server": "invalid_play", "move": "ValueError"}.get(fault, "ConnectionError")
        assert saved["per_room"][0]["errors"] == [expected]


def test_paced_turn_start_selects_samples_without_charging_pacing(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from shengji.api import server

    room = server.Room(log_dir=tmp_path, code="ABCD")
    for logged, phase, compute in (
        (100.5, "play", 0.1),  # warmup turn
        (101.0, "bury", 0.2),  # starts at the lower bound
        (700.5, "play", 0.3),  # finishes during drain
        (701.0, "bury", 0.4),  # starts at the excluded upper bound
    ):
        monkeypatch.setattr(server, "time", SimpleNamespace(time=lambda t=logged: t))
        snapshot = SimpleNamespace(seat=1, phase=phase, mode="bot", bot_copy=object())
        decision = SimpleNamespace(snapshot=snapshot)
        prepared = server._PreparedBotTurn(decision, compute, 1 - compute, 1.0)
        server._log_bot_timing(room, prepared, acted=True)

    data = bench.room_timings(tmp_path, "ABCD", 100, elapsed=600)
    assert data["timing_phases"] == ["bury", "play"]
    assert data["timings"] == [0.2, 0.3]


@pytest.mark.parametrize("duration", [False, None, -1, 0.05, float("inf")])
def test_invalid_turn_clock_cannot_hide_a_sample(tmp_path, duration):
    row = {"e": "bot_timing", "acted": True, "t": 102, "compute_seconds": 0.1, "turn_seconds": duration}
    (tmp_path / "ABCD.jsonl").write_text(json.dumps(row) + "\n")
    with pytest.raises(ValueError, match="invalid acted turn duration"):
        bench.room_timings(tmp_path, "ABCD", 100, elapsed=600)


@pytest.mark.parametrize(("first", "seat", "expected"), [
    (12, 1, "REFUSED"),
    (12, 2, "PASS"),
    (-1, 1, "PASS"),
])
def test_requeue_cannot_hide_unfinished_declaration(tmp_path, first, seat, expected):
    off, on, boxes = _capped_runs()
    room = on[0]["per_room"][0]
    base = {"e": "model_search", "phase": "declare", "room": room["room"], "final": False, "queue_seconds": 0}
    rows = [
        dict(base, event="queued", seat=1, t=first),
        dict(base, event="queued", seat=seat, t=13),
        dict(base, event="completed", seat=seat, t=13.1, elapsed_seconds=0.1),
    ]
    if seat != 1:
        rows.append(dict(base, event="completed", seat=1, t=13.2, elapsed_seconds=1.2))
    (tmp_path / f"{room['room']}.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    data = bench.room_timings(tmp_path, room["room"], 0, elapsed=600)
    room["declarations"] = data["declarations"]
    assert bench.compare(off, on, boxes)["verdict"] == expected
