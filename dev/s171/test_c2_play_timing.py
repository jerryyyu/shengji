"""Join each committed play to its measured turn without dropping rare faults."""

import json

import c2_busy
import pytest
from scripts import ladder_capacity_bench as bench
from test_c2_busy import _busy_report, _room_events


def _events(room, pooled, fault):
    rows = list(_room_events(room, pooled, timeout=False))
    i = next(index for index, row in enumerate(rows) if row["e"] == "play")
    if fault in ("budget", "search-error"):
        rows[i]["decision"] = {
            "model_ids": rows[i]["decision"]["model_ids"],
            "schema": "pv-search-fallback-v1",
            "work_complete": False,
            "reason": fault,
        }
        rows[i + 1].update(t=105, compute_seconds=3.1)
    if fault == "belief":
        rows[i]["decision"]["belief_fallback_any"] = 1
    if fault == "seat":
        rows[i]["seat"] = 1
    if fault == "missing":
        rows.pop(i)
    return rows


@pytest.mark.parametrize("pooled", [False, True])
@pytest.mark.parametrize("fault", ["budget", "search-error", "belief", "missing", "seat"])
def test_one_bad_play_among_three_hundred(tmp_path, pooled, fault):
    reports = [_busy_report(False), _busy_report(True)]
    report = reports[int(pooled)]
    for room in report["per_room"]:
        rows = _events(room, pooled, fault if room["room"] == "ABCD" else None)
        (tmp_path / (room["room"] + ".jsonl")).write_text("".join(json.dumps(r) + "\n" for r in rows))
        room.update(bench.room_timings(tmp_path, room["room"], 100, elapsed=600))
    if fault in ("missing", "seat"):
        with pytest.raises(ValueError, match="play"):
            c2_busy.check_work(tmp_path, report, pooled=pooled, since=100)
        return
    c2_busy.check_work(tmp_path, report, pooled=pooled, since=100)
    result = c2_busy.busy_tails(reports, baseline="served", candidate="pooled")
    assert not result["timing_bars_met"]
    arm = "candidate" if pooled else "baseline"
    assert result["tails"][arm]["play"] == {"n": 300, "p99_s": 0.11}
    assert result["play_counts"][arm][fault] == 1
    assert result["timing_verdict"] == ("FAIL" if fault == "budget" else "NOT CLEARED" if fault else "PASS")
    assert result["clears_150ms"]


@pytest.mark.parametrize(
    "change", [{"worlds": 63}, {"work_complete": False}, {"belief_fallback": None}, {"schema": "unknown"}]
)
def test_inconsistent_play_refused(change):
    from test_c2_busy import _play, _timed

    play = _play("ABCD")
    play["decision"].update(change)
    with pytest.raises(ValueError, match="play work"):
        c2_busy._play_status(play, _timed("ABCD"), "ABCD")


def test_reader_reconciles_play_counts():
    reports = [_busy_report(False), _busy_report(True)]
    reports[0]["play_counts"]["complete"] -= 1
    with pytest.raises(ValueError, match="counts"):
        c2_busy.busy_tails(reports, baseline="served", candidate="pooled")


@pytest.mark.parametrize("pooled", [False, True])
@pytest.mark.parametrize("fault", [None, "budget", "search-error"])
@pytest.mark.parametrize("role", ["value", "prior", "belief", None])
def test_refuse_wrong_play_models_even_on_fallback(tmp_path, pooled, fault, role):
    report = _busy_report(pooled)
    for room in report["per_room"]:
        rows = _events(room, pooled, fault if room["room"] == "DEFG" else None)
        if room["room"] == "DEFG":
            decision = next(row["decision"] for row in rows if row["e"] == "play")
            if role is None:
                del decision["model_ids"]
            else:
                decision["model_ids"][role] = "f4f4127e"
        (tmp_path / (room["room"] + ".jsonl")).write_text("".join(json.dumps(r) + "\n" for r in rows))
        room.update(bench.room_timings(tmp_path, room["room"], 100, elapsed=600))
    with pytest.raises(ValueError, match="play model"):
        c2_busy.check_work(tmp_path, report, pooled=pooled, since=100)
