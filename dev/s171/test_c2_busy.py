import json
from types import SimpleNamespace

import c2_busy
import pytest
from scripts import ladder_capacity_bench as bench
from shengji.api import server


@pytest.mark.parametrize("pooled", [False, True])
def test_guest_work_joins_queue_inclusive_three_room_timings(tmp_path, pooled):
    report = {"elapsed_s": 10, "per_room": []}
    bot = SimpleNamespace(last_declare_record=None, unified_declare_reuse_world_pool=pooled)
    for name in ("ABC", "DEF", "GHI"):
        rows = []

        def log(kind, rows=rows, name=name, **fields):
            rows.append(dict(e=kind, room=name, t=100 + fields["elapsed_seconds"], **fields))

        emit = c2_busy.observe(server._declare_logger)(SimpleNamespace(log_event=log), 1, bot, final=False)
        emit("queued", elapsed_seconds=0)
        emit("running", elapsed_seconds=0.04)
        bot.last_declare_record = {
            "model_ids": {"value": "d87eed7e" if pooled else "f4f4127e"},
            "evaluated": True,
            "fallback_reason": None,
            "worlds": 64,
            "worlds_completed": 64,
            "world_pool_reused": pooled,
        }
        emit("completed", elapsed_seconds=0.14)
        rows.extend(
            [
                _play(name),
                {"e": "bot_timing", "acted": True, "phase": "play", "t": 102, "compute_seconds": 0.1, **_timed(name)},
            ]
        )
        path = tmp_path / f"{name}.jsonl"
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))
        room = bench.room_timings(tmp_path, name, 99, elapsed=10)
        assert room["declarations"][0]["queue_s"] == 0.04
        assert room["declarations"][0]["elapsed_s"] == 0.14
        report["per_room"].append(dict(room=name, **room))
    c2_busy.check_work(tmp_path, report, pooled=pooled, since=99)
    assert report["declare_counts"]["budget"] == 0
    # A lost terminal must not disappear behind the next search from this seat.
    lost = [dict(rows[0], t=99.5), *rows]
    path.write_text("".join(json.dumps(row) + "\n" for row in lost))
    incomplete = json.loads(json.dumps(report))
    incomplete["per_room"][-1].update(bench.room_timings(tmp_path, name, 99, elapsed=10))
    with pytest.raises(ValueError, match="declaration evidence differs"):
        c2_busy.check_work(tmp_path, incomplete, pooled=pooled, since=99)
    budget = json.loads(json.dumps(rows))
    budget[2]["declare_work"]["reason"] = "hard_budget"
    path.write_text("".join(json.dumps(row) + "\n" for row in budget))
    c2_busy.check_work(tmp_path, report, pooled=pooled, since=99)
    assert report["declare_counts"]["budget"] == 1
    for field, value in (("pool", not pooled), ("reason", "unknown"), ("model", "wrong")):
        changed = json.loads(json.dumps(rows))
        changed[2]["declare_work"][field] = value
        path.write_text("".join(json.dumps(row) + "\n" for row in changed))
        with pytest.raises(ValueError, match="wrong declaration"):
            c2_busy.check_work(tmp_path, report, pooled=pooled, since=99)
    report["per_room"].pop()
    with pytest.raises(ValueError, match="three distinct"):
        c2_busy.check_work(tmp_path, report, pooled=pooled, since=99)


@pytest.mark.parametrize("corrupt", [False, True])
def test_three_clients_share_one_drain_and_verified_clock(monkeypatch, tmp_path, corrupt):
    import asyncio
    import hashlib

    calls = []

    def drain():
        calls.append("stop")
        return 1.0

    def transfer(name, path):
        calls.append(name)
        terminal = {
            "e": "model_search",
            "phase": "declare",
            "event": "completed",
            "t": 102,
            "elapsed_seconds": 0.14,
            "queue_seconds": 0.02,
            "room": name,
            "final": False,
            "declare_work": {
                "pool": True,
                "pool_enabled": True,
                "completed": 64,
                "target": 64,
                "reason": None,
                "evaluated": True,
                "model": "d87eed7e",
            },
        }
        # Guest window [101, 701). Both turns finish after a second of paced play.
        play = {"e": "bot_timing", "phase": "play", "acted": True, "turn_seconds": 1.0}
        warmup = {**play, "compute_seconds": 0.04, "t": 101.5}
        drain = {**play, "compute_seconds": 0.12, "t": 701.5}
        body = "".join(
            json.dumps(row) + "\n" for row in (warmup, terminal, _play(name), {**drain, **_timed(name)})
        ).encode()
        path.write_bytes(body)
        return "0" * 64 if corrupt else hashlib.sha256(body).hexdigest()

    async def run(args):
        assert args.rooms == 3 and args.arm == "off" and args.seconds == 600
        rooms = [
            dict(room=name, **bench.room_timings(tmp_path / "logs", name, 100, elapsed=600))
            for name in ("ABCD", "DEFG", "HIJK")
        ]
        assert [room["timings"] for room in rooms] == [[0.12]] * 3
        return bench.finish({"per_room": rooms, "elapsed_s": 600, "run_id": "arm", "expect_bot": "policy"}, None, None)

    monkeypatch.setattr(bench, "run", run)
    monkeypatch.setattr(bench, "finish", lambda report, *_: report["guest_start"])
    task = c2_busy.drive(
        "http://localhost", tmp_path, arm=c2_busy.Arm(True, "policy", "arm"), drain_guest=drain, fetch_log=transfer
    )
    if corrupt:
        with pytest.raises(ValueError, match="seal"):
            asyncio.run(task)
        assert calls == ["stop", "ABCD"]
    else:
        assert asyncio.run(task) == 101
        assert calls == ["stop", "ABCD", "DEFG", "HIJK"]


def _bury():
    return {
        "bury_search_status": "complete",
        "bury_belief_fallbacks": 0,
        "bury_requested_arm": "hybrid",
        "bury_model_ids": {"value": "d87eed7e", "prior": None, "belief": "1885595c"},
        "bury_wide_k": 64,
        "bury_worlds": 32,
    }


def _play(name):
    return {
        "e": "play",
        "bot": True,
        "room": name,
        "round": 1,
        "seat": 2,
        "decision": {
            "model_ids": {"value": "d87eed7e", "prior": "d87eed7e", "belief": "1885595c"},
            "schema": "pv-search-decision-v1",
            "work_complete": True,
            "worlds": 64,
            "belief_fallback": 0,
        },
    }


def _timed(name):
    return {"room": name, "round": 1, "seat": 2}


def _busy_report(pooled):
    policy = "pooled" if pooled else "served"
    rooms = []
    for i, name in enumerate(("ABCD", "DEFG", "HIJK")):
        call = {"room": name, "event": "completed", "start_s": 1, "elapsed_s": 0.15, "queue_s": 0.025, "final": False}
        rooms.append(
            {
                "room": name,
                "errors": [],
                "pings": 1,
                "echoes": [0.02],
                "timings": [0.11] * 100 + [0.4],
                "timing_phases": ["play"] * 100 + ["bury"],
                "cut_at_shutdown": 0,
                "declarations": [call.copy() for _ in range(334 if i == 0 else 333)],
            }
        )
    return {
        "play_counts": {"budget": 0, "search-error": 0, "belief": 0, "complete": 300},
        "bury_counts": {"budget": 0, "search-error": 0, "belief": 0, "complete": 3},
        "declare_counts": {"budget": 0, "short": 0, "search-error": 0, "complete": 1000},
        "pooled": pooled,
        "arm": "off",
        "rooms": 3,
        "seconds": 600,
        "elapsed_s": 600,
        "think_s": 1,
        "ping_every_s": 0.5,
        "warmup_s": 20,
        "seed": 0,
        "at_caps": False,
        "run_id": policy,
        "expect_bot": policy,
        "per_room": rooms,
        "verdict": "VALID",
        "health": [{"t": t, "rooms": 3, "bot": policy} for t in [0, 600]],
        "crashed": [],
    }


@pytest.mark.parametrize("pooled", [False, True])
def test_busy_comparison_rechecks_room_errors_even_after_valid_verdict(pooled):
    reports = [_busy_report(False), _busy_report(True)]
    reports[int(pooled)]["per_room"][1]["errors"].append("invalid_play")
    with pytest.raises(ValueError, match="invalid timing workload"):
        c2_busy.busy_tails(reports, baseline="served", candidate="pooled")


def test_busy_comparison_separates_phase_regressions_and_mid_deal_queue():
    reports = [_busy_report(False), _busy_report(True)]

    def compare():
        return c2_busy.busy_tails(reports, baseline="served", candidate="pooled")

    assert compare()["timing_bars_met"]
    room = reports[1]["per_room"][0]
    room["timings"][-1] = 0.441
    assert not compare()["timing_bars_met"]
    room["timings"][-1] = 0.4
    room["timings"][:100] = [0.122] * 100
    assert not compare()["timing_bars_met"]
    room["timings"][:100] = [0.11] * 100
    calls = room["declarations"]
    calls[0]["final"] = True
    assert not compare()["sufficient_sample"]
    assert compare()["timing_verdict"] == "INCONCLUSIVE"
    calls[0]["final"] = False
    for call in calls[:10]:
        call.update(elapsed_s=0.2, queue_s=0.075)
    reports[1]["declare_counts"]["complete"] += 100
    calls.extend([{**calls[-1], "final": True}] * 100)
    result = compare()
    assert result["tails"]["candidate"]["mid"]["p99_s"] == pytest.approx(0.1505)
    assert result["tails"]["candidate"]["all"]["p99_s"] == 0.15
    assert not result["timing_bars_met"]


@pytest.mark.parametrize("field,value", [("timing_phases", None), ("timing_phases", ["play"]), ("cut_at_shutdown", 1)])
def test_busy_comparison_refuses_incomplete_baseline(field, value):
    reports = [_busy_report(False), _busy_report(True)]
    reports[0]["per_room"][0][field] = value
    with pytest.raises(ValueError):
        c2_busy.busy_tails(reports, baseline="served", candidate="pooled")


def test_busy_report_rejects_replayed_or_mismatched_arms():
    reports = [_busy_report(False), _busy_report(True)]
    for key, bad in (
        ("run_id", "served"),
        ("pooled", False),
        ("expect_bot", "served"),
        ("think_s", 2),
        ("seed", 1),
        ("verdict", "REFUSED"),
    ):
        with pytest.raises(ValueError):
            c2_busy.busy_tails([reports[0], {**reports[1], key: bad}], baseline="served", candidate="pooled")
    reports[0]["per_room"][0]["declarations"][0]["queue_s"] = 0.16
    with pytest.raises(ValueError, match="queue-inclusive"):
        c2_busy.busy_tails(reports, baseline="served", candidate="pooled")


@pytest.mark.parametrize(
    ("reason", "completed", "key"),
    [("hard_budget", 64, "budget"), (None, 63, "short"), *(("error", n, "search-error") for n in (0, 20, 64))],
)
def test_incomplete_work_fails_with_tails_retained(reason, completed, key):
    reports = [_busy_report(False), _busy_report(True)]
    work = c2_busy.witness(
        {
            "model_ids": {"value": "d87eed7e"},
            "world_pool_reused": True,
            "worlds": 64,
            "worlds_completed": completed,
            "fallback_reason": reason,
            "evaluated": False,
        }
    )
    work["pool_enabled"] = True
    assert c2_busy._work_status(work, pooled=True) == key
    for report in reports:
        report["declare_counts"][key] = 1
        report["declare_counts"]["complete"] -= 1
    result = c2_busy.busy_tails(reports, baseline="served", candidate="pooled")
    assert not result["timing_bars_met"] and not result["clears_150ms"]
    assert result["tails"]["candidate"]["all"]["n"] == 1000
    assert result["declare_counts"]["baseline"][key] == 1
    reports[1]["declare_counts"][key] = 0
    with pytest.raises(ValueError, match="counts"):
        c2_busy.busy_tails(reports, baseline="served", candidate="pooled")
    reports[1]["declare_counts"]["complete"] += 1
    assert not c2_busy.busy_tails(reports, baseline="served", candidate="pooled")["timing_bars_met"]


def test_per_phase_noise_allowance():
    reports = [_busy_report(False), _busy_report(True)]
    for report, play, bury in zip(reports, [0.02, 0.025], [0.4, 0.44], strict=True):
        for room in report["per_room"]:
            room["timings"] = [play] * 100 + [bury]
    assert c2_busy.busy_tails(reports, baseline="served", candidate="pooled")["timing_bars_met"]


@pytest.mark.parametrize("status", ["budget", "search-error"])
def test_interruption_before_first_draw_is_measured(monkeypatch, status):
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "server/tests"))
    from test_pv_value_declare import NT_CASE, NTEvaluator, pv, served, state_at

    rnd, seat = state_at(*NT_CASE)
    evaluator = NTEvaluator()
    evaluator.checkpoint_sha256 = "d87eed7e" + "0" * 56
    bot = served(evaluator, value_declare=True, value_declare_worlds=64)
    bot.unified_declare_reuse_world_pool = True
    rows = []

    def expired():
        if status == "search-error":
            raise RuntimeError("sampler failure")
        raise pv.PVSearchBudgetExceeded("expired before draw")

    def log(kind, **fields):
        rows.append(fields)

    emit = c2_busy.observe(server._declare_logger)(SimpleNamespace(log_event=log), seat, bot, final=False)
    emit("running", elapsed_seconds=0.1)
    bot.decide_declare(rnd, seat, check_budget=expired)
    emit("completed", elapsed_seconds=3.1)
    work = rows[-1]["declare_work"]
    assert not evaluator.calls and work["completed"] == 0 and work["pool"] is False
    assert c2_busy._work_status(work, pooled=True) == status
    for change in ({"completed": 1}, {"pool_enabled": False}, {"model": "wrong"}, {"reason": "unknown"}):
        with pytest.raises(ValueError, match="wrong declaration"):
            c2_busy._work_status({**work, **change}, pooled=True)


@pytest.mark.parametrize("fault_arm", ["baseline", "candidate"])
@pytest.mark.parametrize(
    ("reason", "key", "verdict"), [("hard_budget", "budget", "FAIL"), ("error", "search-error", "NOT CLEARED")]
)
def test_single_early_fault_blocks_even_when_p99_passes(tmp_path, fault_arm, reason, key, verdict):
    reports = []
    for pooled in (False, True):
        report = _busy_report(pooled)
        report["model"] = {}
        logs = tmp_path / report["run_id"]
        logs.mkdir()
        for room in report["per_room"]:
            events = list(_room_events(room, pooled, timeout=pooled == (fault_arm == "candidate")))
            if events[0]["declare_work"]["completed"] == 0:
                events[0]["declare_work"]["reason"] = reason
            path = logs / (room["room"] + ".jsonl")
            path.write_text("".join(json.dumps(event) + "\n" for event in events))
            room.pop("timing_phases")
            room.update(bench.room_timings(logs, room["room"], 100, elapsed=600))
        c2_busy.check_work(logs, report, pooled=pooled, since=100)
        assert bench.finish(report, bench.Floors(), logs / "report.json") == 0
        reports.append(json.loads((logs / "report.json").read_text()))
    result = c2_busy.busy_tails(reports, baseline="served", candidate="pooled")
    assert result["tails"]["candidate"]["mid"] == {"n": 1000, "p99_s": 0.15}
    assert result["timing_verdict"] == verdict
    assert result["declare_counts"][fault_arm][key] == 1
    assert result["declare_counts"][fault_arm]["complete"] == 999
    assert not result["clears_150ms"] and not result["timing_bars_met"]


def _room_events(room, pooled, *, timeout=True):
    for index, _ in enumerate(room["declarations"]):
        expired = timeout and room["room"] == "ABCD" and index == 0
        yield {
            "e": "model_search",
            "phase": "declare",
            "event": "completed",
            "room": room["room"],
            "final": False,
            "t": 104 + index,
            "elapsed_seconds": 3.1 if expired else 0.15,
            "queue_seconds": 0.025,
            "declare_work": {
                "pool_enabled": pooled,
                "pool": pooled and not expired,
                "model": "d87eed7e" if pooled else "f4f4127e",
                "evaluated": not expired,
                "reason": "hard_budget" if expired else None,
                "target": 64,
                "completed": 0 if expired else 64,
            },
        }
    for phase, seconds in zip(room["timing_phases"], room["timings"], strict=True):
        work = _bury() if phase == "bury" else {}
        if phase == "play":
            yield _play(room["room"])
            work = _timed(room["room"])
        yield {"e": "bot_timing", "acted": True, "t": 102, "phase": phase, "compute_seconds": seconds, **work}


def test_reserved_clock_and_report_consumer(tmp_path):
    import c2_transfer as transfer

    pins = {}
    assert transfer.arm_ids("fixture1", 2) == [
        "baseline-fixture10000",
        "pooled-fixture10000",
        "pooled-fixture10001",
        "baseline-fixture10001",
    ]
    for name in transfer.arm_ids("fixture1", 2):
        path = tmp_path / name
        path.mkdir()
        report = _busy_report(name.startswith("pooled-"))
        report.update(run_id=name, clock_offset=0.001)
        for room in report["per_room"]:
            room.update(publication_gaps=[[0.2] * 99], last_card_to_trump_s=[3.5 if report["pooled"] else 2.0])
        clock = {"run_id": name, "start_ns": [[0, 2000000]] * 3, "end_ns": [[500000, 1500000]] * 3}
        (path / "report.json").write_text(json.dumps(report))
        (path / "clock.json").write_text(json.dumps(clock))
        pins[name] = transfer.arm_seal(path)

    def read():
        return transfer.compare(tmp_path, pins, token="fixture1", pairs=2, policies=("served", "pooled"))

    result = read()
    assert result["tails"]["candidate"]["mid"]["n"] == 2000
    pace = result["pace_at_trump"]
    assert pace["baseline"]["last_card_to_trump_p99_s"] == 2.0
    assert pace["candidate"]["last_card_to_trump_n"] == 6
    assert pace["candidate"]["last_card_to_trump_max_s"] == 3.5
    original = pins.copy()
    for key in tuple(pins)[2:]:
        pins.pop(key)
    with pytest.raises(ValueError, match="incomplete"):
        read()
    pins = original
    name = "pooled-fixture10001"
    path = tmp_path / name
    clock = json.loads((path / "clock.json").read_text())
    for change, message in [
        ({"run_id": "pooled-fixture10000"}, "wrong reserved"),
        ({"start_ns": []}, "missing clock"),
        ({"end_ns": [[0, True]] * 3}, "invalid clock"),
        ({"end_ns": [[0, 500000]] * 3}, "offset mismatch"),
    ]:
        (path / "clock.json").write_text(json.dumps({**clock, **change}))
        with pytest.raises(ValueError, match="seal mismatch"):
            read()
        pins[name] = transfer.arm_seal(path)
        with pytest.raises(ValueError, match=message):
            read()


def test_mixed_bury_slowdown_does_not_clear_or_fail():
    reports = []
    for i, pooled in enumerate((False, True, True, False)):
        report = _busy_report(pooled)
        report["run_id"] = str(i)
        if i == 2:
            report["per_room"][0]["timings"][-1] = 1.99
        reports.append(report)
    result = c2_busy.busy_tails(reports, baseline="served", candidate="pooled")
    assert result["phases"]["bury"]["verdict"] == result["timing_verdict"] == "INCONCLUSIVE"
    assert not result["timing_bars_met"]
    reports[1]["per_room"][0]["timings"][-1] = 1.99
    assert c2_busy.busy_tails(reports, baseline="served", candidate="pooled")["timing_verdict"] == "FAIL"
    reports[2:] = reports[2:][::-1]
    with pytest.raises(ValueError, match="arm order"):
        c2_busy.busy_tails(reports, baseline="served", candidate="pooled")


@pytest.mark.parametrize("phase", ["play", "bury"])
def test_positive_aggregate_cannot_override_uncertain_phase(monkeypatch, phase):
    import c2_phase

    original = c2_phase.phase
    scores = iter(("play", "bury"))

    def score(pairs):
        result = original(pairs)
        if next(scores) == phase:
            result["verdict"] = "INCONCLUSIVE"
        return result

    monkeypatch.setattr(c2_phase, "phase", score)
    result = c2_busy.busy_tails([_busy_report(False), _busy_report(True)], baseline="served", candidate="pooled")
    assert result["timing_bars_met"]
    assert result["timing_verdict"] == "INCONCLUSIVE"


@pytest.mark.parametrize("sizes,slow,action", [
    ([100]*6, [5]*6, "FUTILITY"),
    ([100]*6, [1, 9, 5, 5, 5, 5], "CONTINUE"),
    ([100]*6, [4, 5, 5, 5, 5, 5], "CONTINUE"),
    ([9, 20, 20, 20, 20, 20], [5]*6, "CONTINUE"),
    ([16]*6, [5]*6, "CONTINUE"),
    ([10, 10, 20, 20, 20, 20], [1]*6, "FUTILITY"),
])
def test_stage_policy(sizes, slow, action):
    from c2_transfer import stage_action

    blocks = [{"pooled": False} for _ in sizes]
    for n, count in zip(sizes, slow, strict=True):
        mid = [0.151]*count + [0.150]*(n-count)
        blocks.append({"pooled": True, "samples": {"mid": mid}})
    work = {phase+"_counts": {"candidate": {"complete": 1}} for phase in ("declare", "play", "bury")}
    assert stage_action(blocks, work) == action
    work["bury_counts"]["baseline"] = {"complete": 1, "short": 1}
    assert stage_action(blocks, work) == "INVALID"


def test_stage_reuses_validated_blocks(monkeypatch, tmp_path):
    import c2_transfer as transfer

    seen = set()

    def read(path, pin):
        assert path.name not in seen
        seen.add(path.name)
        return dict(_busy_report(path.name.startswith("pooled")), run_id=path.name, clock_gap_ns=0)

    monkeypatch.setattr(transfer, "_read_arm", read)
    policies = ("served", "pooled")
    pins = dict.fromkeys(transfer.arm_ids("fixture1", 6), "a"*64)
    stage = transfer.compare(tmp_path, pins, token="fixture1", pairs=transfer.Window(6, stage=True), policies=policies)
    assert stage["action"] == "CONTINUE" and "timing_verdict" not in stage
    assert stage["tails"]["candidate"]["mid_compute"]["p99_s"] == 0.125
    pins = dict.fromkeys(transfer.arm_ids("fixture1", 7), "b"*64)
    window = transfer.Window(7, prefix=json.loads(json.dumps(stage["blocks"])))
    result = transfer.compare(tmp_path, pins, token="fixture1", pairs=window, policies=policies)
    assert seen == set(pins)
    assert result["tails"]["candidate"]["mid"]["n"] == 7000
    assert result["tails"]["candidate"]["all_compute"]["p99_s"] == 0.125
