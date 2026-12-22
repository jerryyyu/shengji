"""Bury deadline evidence must survive the guest log to timing comparison."""

import json

import c2_busy
import pytest
from scripts import ladder_capacity_bench as bench
from test_c2_busy import _bury, _busy_report, _room_events


@pytest.mark.parametrize("fault_arm", [False, True])
@pytest.mark.parametrize("fault", ["budget", "belief", "search-error", None])
def test_bury_work_survives_timing_window(tmp_path, fault_arm, fault):
    reports = []
    for pooled in (False, True):
        report = _busy_report(pooled)
        logs = tmp_path / report["run_id"]
        logs.mkdir()
        for room in report["per_room"]:
            rows = list(_room_events(room, pooled, timeout=False))
            bury = rows.pop()
            clean = dict(bury, t=105, bury_search_status="complete", bury_belief_fallbacks=0)
            failed = dict(
                bury, t=105, compute_seconds=3.1, bury_search_status="fallback", bury_fallback_reason="budget"
            )
            rows.extend([clean] * 40)
            # Late log after pacing, but the turn started before the measured window.
            rows.extend([dict(failed, t=103, turn_seconds=4), dict(failed, acted=False)])
            if pooled == fault_arm and room["room"] == "ABCD" and fault:
                rows.append(
                    dict(clean, bury_belief_fallbacks=1)
                    if fault == "belief"
                    else dict(failed, bury_fallback_reason=fault)
                )
            path = logs / (room["room"] + ".jsonl")
            path.write_text("".join(json.dumps(row) + "\n" for row in rows))
            room.update(bench.room_timings(logs, room["room"], 100, elapsed=600))
        c2_busy.check_work(logs, report, pooled=pooled, since=100)
        report["model"] = {}
        assert bench.finish(report, bench.Floors(), logs / "report.json") == 0
        reports.append(json.loads((logs / "report.json").read_text()))
    result = c2_busy.busy_tails(reports, baseline="served", candidate="pooled")
    assert result["timing_bars_met"] is (fault is None)
    arm = "candidate" if fault_arm else "baseline"
    assert result["tails"][arm]["bury"]["p99_s"] == 0.4
    assert result["timing_verdict"] == ("FAIL" if fault == "budget" else "NOT CLEARED" if fault else "PASS")
    assert result["clears_150ms"]
    if fault:
        assert result["bury_counts"][arm][fault] == 1


@pytest.mark.parametrize("missing", [None, False, -1])
def test_unknown_bury_belief_work_refuses(missing):
    with pytest.raises(ValueError, match="bury evidence"):
        c2_busy._bury_status(dict(_bury(), bury_belief_fallbacks=missing))


def test_reader_rejects_missing_bury_work():
    reports = [_busy_report(False), _busy_report(True)]
    reports[0]["bury_counts"]["complete"] -= 1
    with pytest.raises(ValueError, match="counts"):
        c2_busy.busy_tails(reports, baseline="served", candidate="pooled")


@pytest.mark.parametrize(
    "change",
    [
        {"bury_model_ids": None},
        {"bury_requested_arm": "mc"},
        {"bury_model_ids": {"value": "f4f4127e", "prior": None, "belief": "1885595c"}},
    ],
)
@pytest.mark.parametrize("fallback", [False, True])
def test_wrong_bury_binding_refused(change, fallback):
    row = _bury()
    if fallback:
        row.update(bury_search_status="fallback", bury_fallback_reason="budget")
        for key in ("bury_wide_k", "bury_worlds", "bury_belief_fallbacks"):
            del row[key]
        assert c2_busy._bury_status(row) == "budget"
    with pytest.raises(ValueError, match="bury binding"):
        c2_busy._bury_status(dict(row, **change))


@pytest.mark.parametrize("change", [{"bury_wide_k": 32}, {"bury_worlds": 31}, {"bury_worlds": None}])
def test_refuse_incomplete_wide_bury(change):
    with pytest.raises(ValueError, match="bury work"):
        c2_busy._bury_status(dict(_bury(), **change))
