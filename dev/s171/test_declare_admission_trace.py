import asyncio
from time import perf_counter

import pytest

from declare_admission_trace import DeclareAdmissionTrace


def test_parallel_tasks_keep_their_own_receipt_and_only_count_committed_work():
    trace = DeclareAdmissionTrace(lambda stage, record: dict(stage=stage, **record))

    async def run():
        first_queued = asyncio.Event()
        other_committed = asyncio.Event()

        async def stale():
            trace.event(0, "queued", 0)
            trace.event(0, "running", 0.01)
            first_queued.set()
            await other_committed.wait()
            await asyncio.to_thread(trace.evaluated, 0, {"rows": 16}, final=False, hand_cards=7)
            trace.event(0, "completed", 0.04)

        async def committed():
            await first_queued.wait()
            trace.event(2, "queued", 0)
            trace.event(2, "running", 0.02)
            await asyncio.to_thread(trace.evaluated, 2, {"rows": 64}, final=True, hand_cards=25)
            trace.event(2, "completed", 0.03)
            trace.committed(2, {"rows": 64}, hand_cards=25)
            other_committed.set()

        await asyncio.gather(stale(), committed())

    first_card = perf_counter()
    asyncio.run(run())
    stale, committed = trace.finish(first_card)
    assert (stale["seat"], stale["receipt"]["rows"], stale["elapsed_seconds"]) == (0, 16, 0.04)
    assert stale["final"] is False
    assert stale["queue_seconds"] == 0.01
    assert stale["completed_after_first_card"] > committed["completed_after_first_card"] >= 0
    assert "commit_seconds" not in stale
    assert (committed["seat"], committed["receipt"]["rows"]) == (2, 64)
    assert committed["final"] is True
    assert committed["commit_seconds"] >= committed["elapsed_seconds"]
    assert committed["snapshot_hand_cards"] == committed["commit_hand_cards"] == 25
    assert stale["snapshot_hand_cards"] == 7 and "commit_hand_cards" not in stale


def test_missing_outcome_and_mismatched_commit_refuse_evidence():
    trace = DeclareAdmissionTrace(lambda stage, record: record)
    trace.event(1, "queued", 0)
    with pytest.raises(ValueError, match="still live"):
        trace.finish(0)
    trace.event(1, "running", 0.01)
    trace.event(1, "completed", 0.04)
    with pytest.raises(ValueError, match="no outcome"):
        trace.finish(0)

    trace.event(2, "queued", 0)
    trace.event(2, "running", 0.01)
    trace.evaluated(2, {"rows": 64}, final=False, hand_cards=7)
    trace.event(2, "completed", 0.03)
    with pytest.raises(ValueError, match="differs"):
        trace.committed(2, {"rows": 16}, hand_cards=25)
