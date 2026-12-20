"""Exercise the adaptive path through snapshots and committed room timing."""

import asyncio
import copy
import json
import os
from pathlib import Path

import pytest

import rt5_udv_room as probe
from test_rt5_udv_cohort import cohort, make_cohort, register_fixture, seal_json


def test_pinned_room_compares_full_and_adaptive_udv(monkeypatch, tmp_path):
    pair = os.environ.get("S208_RT5_PAIR")
    inputs = os.environ.get("S208_R55_INPUTS")
    if not pair or not inputs:
        pytest.skip("set S208_RT5_PAIR and S208_R55_INPUTS for the pinned room fixture")
    sides = probe.build_sides([Path(path) for path in inputs.split(os.pathsep)],
                              json.loads(Path(pair).read_bytes()))
    monkeypatch.setattr(probe.timing.srv, "DEAL_DELAY", 0)
    monkeypatch.setattr(probe.timing.srv, "BOT_DELAY", 0)

    async def capture():
        return [row async for row in probe.collect(sides, 5, 2, tmp_path, tmp_path / "HOLD")]

    rows = asyncio.run(capture())
    report = probe.summarize(rows, sides, 5, 2)
    assert report["agreement_vs_full_w64"]["matched"] > 0
    assert report["faults"] == {"incomplete": 0, "fallbacks": 0, "abandons": 0}
    assert report["agreement_vs_incumbent"]["matched"] > 0
    work = report["optimized_world_counts"]
    completed = [entry["completed"] for record in rows if record["arm"] == "optimized_one"
                 for entry in record["row"]["declares"] if entry["side"] == "ex" and not entry["final"]]
    assert work["admitted"] == {"w16": completed.count(16), "w64": completed.count(64)}
    for phase, counts in work.items():
        timing = report["timing"]["optimized_one"][phase]
        assert sum(counts.values()) == (timing["n"] if timing else 0)
    assert not report["clears_150ms"]
    assert all(arm["longest_gap"]["n"] == 4 for arm in report["timing"].values())
    root = tmp_path / "cohort"
    pair_path = Path(pair)
    records = [[row for row in rows if row["seed"] == seed] for seed in (5, 6)]
    plan = make_cohort(root, pair_path, records)
    register_fixture(monkeypatch, plan)
    plan_path = root / "plan.json"
    plan_sha = seal_json(plan_path, plan)
    read_args = dict(reader="codex", inputs=[Path(path) for path in inputs.split(os.pathsep)], pair_path=pair_path)
    pooled = cohort.read_once(root, plan_path, plan_sha, **read_args)
    assert pooled["timing"] == report["timing"]
    assert pooled["agreement_vs_full_w64"] == report["agreement_vs_full_w64"]
    assert pooled["agreement_vs_incumbent"] == report["agreement_vs_incumbent"]
    assert pooled["optimized_world_counts"] == work

    for arm in probe.ARMS:
        altered = copy.deepcopy(rows)
        entry = next(entry for record in altered if record["arm"] == arm
                     for entry in record["row"]["declares"] if entry["side"] == "ex")
        entry["leaf_first_trick_fallbacks"] = 1
        with pytest.raises(ValueError, match="first-trick evaluation"):
            probe.summarize(altered, sides, 5, 2)

    altered = copy.deepcopy(rows)
    for record in altered:
        if record["seed"] == 5:
            record["row"]["deal_key"] = probe.key_for_seed(50)
    with pytest.raises(ValueError, match="reserved deck"):
        probe.summarize(altered, sides, 5, 2)
    for tape in root.glob("*/tape.jsonl"):
        tape.unlink()
    assert cohort.read_once(root, plan_path, plan_sha, **read_args) == pooled
    assert any(entry["completed"] == 16 for record in rows if record["arm"] == "optimized_one"
               for entry in record["row"]["declares"] if entry["side"] == "ex")

    altered = copy.deepcopy(rows)
    row = next(record["row"] for record in altered if record["arm"] == "optimized_one"
               and any(entry["side"] == "ex" for entry in record["row"]["declares"]))
    entry = next(entry for entry in row["declares"] if entry["side"] == "ex")
    call = next(call for call in row["declare_calls"] if call[1] == entry["seat"] and call[2])
    assert not call[3]
    call[3] = True
    index = sum(other["call"] < call[0] for other in row["declares"])
    row["declares"].insert(index, dict(entry, call=call[0], final=True))
    row["admitted_wall"].insert(index, 10)
    changed = probe.summarize(altered, sides, 5, 2)
    assert changed["timing"]["optimized_one"]["admitted"] == report["timing"]["optimized_one"]["admitted"]
    assert changed["timing"]["optimized_one"]["final_admitted"]["max"] == 10
    assert changed["optimized_world_counts"]["admitted"] == work["admitted"]
    bucket = f"w{entry['completed']}"
    assert changed["optimized_world_counts"]["final_admitted"][bucket] == work["final_admitted"][bucket] + 1

    altered = copy.deepcopy(rows)
    next(record["row"] for record in altered if record["arm"] == "optimized_one"
         and record["row"]["admitted_wall"])["admitted_wall"].pop()
    with pytest.raises(ValueError, match="inconsistent paced-room timing"):
        probe.summarize(altered, sides, 5, 2)

    altered = copy.deepcopy(rows)
    entry = next(entry for record in altered if record["arm"] == "optimized_one"
                 for entry in record["row"]["declares"] if entry["side"] == "ex")
    entry["receipt"]["value"]["rows"] -= 1
    with pytest.raises(ValueError, match="incomplete unified scoring"):
        probe.summarize(altered, sides, 5, 2)


def _check_queued_boundary_and_final_tail(rows, sides):
    boundary = copy.deepcopy(rows)
    targets = [(entry["row"], call) for entry in boundary if entry["arm"] == probe.OPTIMIZED_ASYNC_ARM
               for call in entry["row"]["declare_admissions"] if call["seat"] % 2 == entry["row"]["mirror"]]
    for _, call in targets:
        call.update(elapsed_seconds=0.150, queue_seconds=0.075)
        if "commit_seconds" in call:
            call["commit_seconds"] = 0.151
    assert probe.summarize_async(boundary, sides, 23, 1)["clears_queued_150ms"]
    target_row, mid = next((row, call) for row, call in targets if not call["final"])
    target_row["declare_admissions"].append({
        **mid, "final": True, "elapsed_seconds": 0.300, "queue_seconds": 0.200, "commit_seconds": 0.301,
        "completed_after_first_card": target_row["first_card_to_declare_close"]})
    target_row["committed_declare_count"] += 1
    final_tail = probe.summarize_async(boundary, sides, 23, 1)
    assert final_tail["clears_150ms"] and not final_tail["clears_queued_150ms"]


def test_pinned_room_traces_actual_admissions_and_refuses_world_count_drift(monkeypatch, tmp_path):
    pair = os.environ.get("S208_RT5_PAIR")
    inputs = os.environ.get("S208_R55_INPUTS")
    if not pair or not inputs:
        pytest.skip("set S208_RT5_PAIR and S208_R55_INPUTS for the pinned room fixture")
    sides = probe.build_sides([Path(path) for path in inputs.split(os.pathsep)],
                              json.loads(Path(pair).read_bytes()))
    monkeypatch.setattr(probe.timing.srv, "DEAL_DELAY", 0)
    monkeypatch.setattr(probe.timing.srv, "BOT_DELAY", 0)
    # Use serial rooms as a control for the reader's agreement arithmetic.
    monkeypatch.setattr(probe.timing.srv, "ASYNC_DEAL_DECLARES", False, raising=False)

    async def capture():
        rows = []
        for arm in probe.ASYNC_ARMS:
            side = probe.async_candidate(sides, arm)
            for mirror in (0, 1):
                row = await probe.timing.timed_mirror(23, mirror, sides["incumbent"], side, tmp_path,
                                                      seed0=23, trace_admissions=True)
                rows.append(dict(arm=arm, seed=23, async_declare=arm in probe.ASYNC_ENABLED, row=row))
        return rows

    rows = asyncio.run(capture())
    report = probe.summarize_async(rows, sides, 23, 1)
    assert all(counts["committed"] for counts in report["attempts"].values())
    assert all(counts["superseded"] == 0 for counts in report["attempts"].values())
    assert report["admission_valid"] and not report["sufficient_sample"]
    assert not any(any(counts.values()) for counts in report["declaration_faults"].values())

    unchanged = dict(paired_mirrors=2, declaration_sequence_changed=0, banker_changed=0,
                     final_contract_changed=0)
    assert report["async_agreement"]["async_r55_vs_incumbent"] == unchanged
    assert report["async_agreement"]["async_udv_vs_full_w64"] == unchanged
    assert report["async_agreement"]["optimized_vs_async_full_w64"] == unchanged
    pool = report["matched_mid_deal_decisions"]["optimized_vs_async_full_w64"]
    assert pool["matched"] > 0 and pool["changed"] == pool["control_only"] == pool["candidate_only"] == 0
    matched = report["matched_mid_deal_decisions"]["async_udv_vs_full_w64"]
    assert matched["matched"] > 0
    assert matched["changed"] == matched["control_only"] == matched["candidate_only"] == 0

    altered = copy.deepcopy(rows)
    attempt = next(attempt for entry in altered if entry["arm"] == "async_full_w64"
                   for attempt in entry["row"]["declare_admissions"]
                   if not attempt["final"] and attempt["seat"] % 2 == entry["row"]["mirror"])
    attempt["choice"] = [] if attempt["choice"] else ["BJ"]
    changed = probe.summarize_async(altered, sides, 23, 1)
    assert changed["matched_mid_deal_decisions"]["async_udv_vs_full_w64"] == dict(matched, changed=1)
    assert changed["async_agreement"]["async_udv_vs_full_w64"] == unchanged
    attempt["decision_snapshot_sha256"] = "1" * 64
    changed = probe.summarize_async(altered, sides, 23, 1)
    assert changed["matched_mid_deal_decisions"]["async_udv_vs_full_w64"] == dict(
        matched, matched=matched["matched"] - 1, control_only=1, candidate_only=1)

    altered = copy.deepcopy(rows)
    row = next(entry["row"] for entry in altered if entry["arm"] == "async_full_w64")
    row["visible_declares"].append(dict(seat=1, cards=["BJ", "BJ"]))
    new_banker = (row["banker"] + 1) % 4
    row["banker"] = row["declared_contract"]["banker"] = new_banker
    changed = probe.summarize_async(altered, sides, 23, 1)["async_agreement"]
    assert changed["async_udv_vs_full_w64"] == dict(paired_mirrors=2, declaration_sequence_changed=1,
                                            banker_changed=1, final_contract_changed=1)
    assert changed["async_r55_vs_incumbent"] == unchanged

    altered = copy.deepcopy(rows)
    for record in altered:
        if record["row"]["mirror"] == 1:
            record["row"]["deal_key"] = "deck:" + "a" * 64
    with pytest.raises(ValueError, match="arms and mirrors differ"):
        probe.summarize_async(altered, sides, 23, 1)

    altered = copy.deepcopy(rows)
    row = next(record["row"] for record in altered if record["arm"] == "async_full_w64"
               and any(attempt["seat"] % 2 == record["row"]["mirror"]
                       for attempt in record["row"]["declare_admissions"]))
    attempt = next(attempt for attempt in row["declare_admissions"] if attempt["seat"] % 2 == row["mirror"])
    row["declare_admissions"].append(dict(attempt, final=True, queue_seconds=3,
                                          elapsed_seconds=10, commit_seconds=11,
                                          completed_after_first_card=row["first_card_to_declare_close"]))
    row["committed_declare_count"] += 1
    changed = probe.summarize_async(altered, sides, 23, 1)
    assert changed["timing"]["async_full_w64"]["admitted"] == report["timing"]["async_full_w64"]["admitted"]
    assert changed["timing"]["async_full_w64"]["final_admitted"]["max"] == 7
    assert changed["timing"]["async_full_w64"]["all_queued_to_completed"]["max"] == 10

    candidate = next(entry["row"] for entry in rows if entry["arm"] == "async_full_w64"
                     and entry["row"]["declare_admissions"])
    counterfactual = copy.deepcopy(rows)
    target_room = next(entry["row"] for entry in counterfactual if entry["arm"] == probe.OPTIMIZED_ASYNC_ARM
                       and entry["row"]["declare_admissions"])
    duplicate = target_room["declare_admissions"][0].copy()
    target_room["declare_admissions"].append(duplicate)
    target_room["committed_declare_count"] += "commit_seconds" in duplicate
    with pytest.raises(ValueError, match="duplicate completed declaration measurement"):
        probe.summarize_async(counterfactual, sides, 23, 1)
    target_room["declare_admissions"].pop()
    target_room["committed_declare_count"] -= "commit_seconds" in duplicate

    # Lower the test's sample floor without manufacturing extra admissions.
    monkeypatch.setattr(probe, "MIN_ASYNC_ADMISSIONS", 1)
    samples = [attempt for entry in counterfactual if entry["arm"] == probe.OPTIMIZED_ASYNC_ARM
               for attempt in entry["row"]["declare_admissions"]
               if not attempt["final"] and attempt["seat"] % 2 == entry["row"]["mirror"]]
    for attempt in samples:
        attempt.update(elapsed_seconds=0.200, queue_seconds=0.075, commit_seconds=0.201)
    fast = probe.summarize_async(counterfactual, sides, 23, 1)
    assert fast["sufficient_sample"] and fast["clears_150ms"]
    assert fast["timing"][probe.OPTIMIZED_ASYNC_ARM]["queued_to_completed"]["p99"] > 0.150
    assert not fast["clears_queued_150ms"]
    _check_queued_boundary_and_final_tail(counterfactual, sides)
    for attempt in samples:
        attempt["queue_seconds"] = 0.025
    slow = probe.summarize_async(counterfactual, sides, 23, 1)
    assert slow["sufficient_sample"] and not slow["clears_150ms"]

    altered = copy.deepcopy(rows)
    bad_binding = next(attempt for entry in altered if entry["arm"] == probe.OPTIMIZED_ASYNC_ARM
                       for attempt in entry["row"]["declare_admissions"] if attempt["world_pool_reused"])
    bad_binding["world_pool_reused"] = False
    refused = probe.summarize_async(altered, sides, 23, 1)
    assert not refused["admission_valid"] and not refused["clears_queued_150ms"]
    assert refused["declaration_faults"][probe.OPTIMIZED_ASYNC_ARM]["invalid_site"] == 1

    candidate["declare_admissions"][0].update(worlds=16, worlds_completed=16)
    for arm, status in (("incumbent", "cancelled"), ("async_r55", "error")):
        row = next(entry["row"] for entry in rows if entry["arm"] == arm and entry["row"]["declare_admissions"])
        attempt = row["declare_admissions"][0]
        row["declare_admissions"][0] = dict(status=status, seat=attempt["seat"],
                                           elapsed_seconds=attempt["elapsed_seconds"])
        row["committed_declare_count"] -= 1
    control = next(entry["row"] for entry in rows if entry["arm"] == "sync_full_w64"
                   and entry["row"]["declare_admissions"])
    abandoned = control["declare_admissions"][0]
    abandoned.update(evaluated=False, worlds_completed=16)
    abandoned["receipt"]["fallback"] = "hard_budget"
    failed = probe.summarize_async(rows, sides, 23, 1)
    assert not failed["admission_valid"] and not failed["clears_150ms"]
    assert "timing" not in failed and "async_agreement" not in failed
    assert failed["declaration_faults"] == {
        "incumbent": dict(cancelled=1, worker_error=0, incomplete=0, fallbacks=0, abandons=0, invalid_site=0),
        "async_r55": dict(cancelled=0, worker_error=1, incomplete=0, fallbacks=0, abandons=0, invalid_site=0),
        "sync_full_w64": dict(cancelled=0, worker_error=0, incomplete=1, fallbacks=1, abandons=1, invalid_site=0),
        "async_full_w64": dict(cancelled=0, worker_error=0, incomplete=1, fallbacks=0, abandons=0, invalid_site=0),
        probe.OPTIMIZED_ASYNC_ARM: dict(cancelled=0, worker_error=0, incomplete=0, fallbacks=0, abandons=0, invalid_site=0),
    }


def test_async_room_pacer_uses_real_async_runtime(monkeypatch, tmp_path):
    if not hasattr(probe.timing.srv, "ASYNC_DEAL_DECLARES"):
        pytest.skip("requires the async declare runtime")
    pair = os.environ.get("S208_RT5_PAIR")
    inputs = os.environ.get("S208_R55_INPUTS")
    if not pair or not inputs:
        pytest.skip("set S208_RT5_PAIR and S208_R55_INPUTS for the pinned room fixture")
    sides = probe.build_sides([Path(path) for path in inputs.split(os.pathsep)],
                              json.loads(Path(pair).read_bytes()))
    monkeypatch.setattr(probe.timing.srv, "DEAL_DELAY", 0)
    monkeypatch.setattr(probe.timing.srv, "BOT_DELAY", 0)
    original = probe.timing.srv.ASYNC_DEAL_DECLARES
    room_events = []
    log_event = probe.timing.TimingRoom.log_event

    def observe(room, kind, **fields):
        result = log_event(room, kind, **fields)
        # Publish a legal competing declaration between one result completing
        # and the scheduler deciding whether its snapshot is still current.
        if (probe.timing.srv.ASYNC_DEAL_DECLARES and not room_events
                and kind == "model_search" and fields["phase"] == "declare"
                and fields["event"] == "completed" and room.round.phase in ("deal", "declare")):
            for seat in range(4):
                options = room.round.declare_options(seat)
                if seat != fields["seat"] and options:
                    room.round.declare(seat, options[0])
                    log_event(room, "declare", seat=seat, cards=options[0], bot=False)
                    room_events.append(room)
                    break
        return result

    monkeypatch.setattr(probe.timing.TimingRoom, "log_event", observe)

    async def capture():
        return [row async for row in probe.collect_async(sides, 23, 1, tmp_path, tmp_path / "HOLD")]

    rows = asyncio.run(capture())
    report = probe.summarize_async(rows, sides, 23, 1)
    assert room_events
    assert sum(report["attempts"][arm]["superseded"] for arm in probe.ASYNC_ENABLED) > 0
    for arm, counts in report["attempts"].items():
        arm_rooms = [entry["row"] for entry in rows if entry["arm"] == arm]
        logged_commits = sum(row["committed_declare_count"] for row in arm_rooms)
        assert counts["committed"] == logged_commits
        assert counts["committed"] + counts["superseded"] == counts["completed"]
        target = [attempt for row in arm_rooms for attempt in row["declare_admissions"]
                  if not attempt["final"] and attempt["seat"] % 2 == row["mirror"]]
        metrics = report["timing"][arm]
        assert metrics["admitted"]["max"] == pytest.approx(max(
            attempt["elapsed_seconds"] - attempt["queue_seconds"] for attempt in target))
        assert metrics["queued_to_completed"]["max"] == max(
            attempt["elapsed_seconds"] for attempt in target)
    drain = copy.deepcopy(rows)
    draining_room = next(entry["row"] for entry in drain if entry["async_declare"] and any(
        not attempt["final"] and attempt["completed_after_first_card"] > sum(entry["row"]["card_gaps"]) + 1e-9
        for attempt in entry["row"]["declare_admissions"]))
    draining_room["first_card_to_declare_close"] = sum(draining_room["card_gaps"]) + 1e-9
    with pytest.raises(ValueError, match="timing exceeds the measured deal"):
        probe.summarize_async(drain, sides, 23, 1)
    stale = copy.deepcopy(rows)
    stale_room = next(entry["row"] for entry in stale if any(
        "commit_seconds" not in attempt for attempt in entry["row"]["declare_admissions"]))
    stale_attempt = next(attempt for attempt in stale_room["declare_admissions"]
                         if "commit_seconds" not in attempt)
    stale_attempt["commit_seconds"] = stale_attempt["elapsed_seconds"]
    with pytest.raises(ValueError, match="commits differ from the room log"):
        probe.summarize_async(stale, sides, 23, 1)
    assert not report["clears_150ms"]
    assert set(report["p99_delta_vs_r55_seconds"]) == set(probe.ASYNC_ARMS) - {"incumbent"}
    assert probe.timing.srv.ASYNC_DEAL_DECLARES == original
    root = tmp_path / "async-cohort"
    plan = make_cohort(root, Path(pair), [rows], seed0=23, mode="async")
    register_fixture(monkeypatch, plan)
    path = root / "plan.json"
    pooled = cohort.read_once(root, path, seal_json(path, plan), reader="codex",
                              inputs=[Path(item) for item in inputs.split(os.pathsep)], pair_path=Path(pair))
    assert pooled["timing"] == report["timing"]
    assert not pooled["clears_queued_150ms"]
    assert pooled["async_agreement"] == report["async_agreement"]
    assert pooled["matched_mid_deal_decisions"] == report["matched_mid_deal_decisions"]

    legacy = copy.deepcopy([record for record in rows if record["arm"] != probe.OPTIMIZED_ASYNC_ARM])
    for entry in legacy:
        for attempt in entry["row"]["declare_admissions"]:
            if "commit_seconds" in attempt:
                attempt["commit_seconds"] = attempt["elapsed_seconds"] / 2
    with pytest.raises(ValueError, match=cohort.CLOCK_REFUSAL):
        probe.summarize_async(legacy + [record for record in rows if record["arm"] == probe.OPTIMIZED_ASYNC_ARM],
                              sides, 23, 1)
    recovered = probe.summarize_async(legacy, sides, 23, 1, legacy_commit_clock=True)
    assert recovered["commit_clock"] == "legacy-unavailable"
    assert recovered["attempts"] == {k: v for k, v in report["attempts"].items() if k in recovered["timing"]}
    assert recovered["async_agreement"] == {k: report["async_agreement"][k] for k in recovered["async_agreement"]}
    for arm, metrics in recovered["timing"].items():
        assert metrics == {**report["timing"][arm], "queued_to_commit": None}
