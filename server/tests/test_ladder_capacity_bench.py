"""The capacity bench's reader (``scripts/ladder_capacity_bench.py``) refuses
evidence that does not cover its arm, before any capacity run counts.

Stub controls: an empty report, partial ones (a room missing, a short
window, too few timings or echoes, a room gone from ``/healthz`` midway),
a dead or restarted worker, model fallbacks, another served bot and a flipped
ladder are each REFUSED with exit 3; a complete report is VALID; the
comparison refuses any input that is not VALID or lacks its container
record, and judges the written bar on pooled samples."""
from __future__ import annotations

import copy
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
        ladder.update(model_tables=1, worker={"alive": alive, "spawns": spawns, "failures": failures,
                                              "answered": answered, "unavailable": unavailable, "rss_mb": 400.0})
    return {"t": t, "rooms": rooms, "bot": bot, "ladder": ladder}


def valid(arm: str, *, scale: float = 1.0, echo: float = 0.002) -> dict[str, Any]:
    """A report that covers its arm: 600 s, two rooms, 150 timings and
    1100 of 1200 echoes each, a sample every 15 s."""
    samples = [_health(15.0 * i, arm=arm, answered=10 * i) for i in range(41)]
    return {
        "arm": arm, "seconds": 600.0, "elapsed_s": 600.2, "rooms": 2, "think_s": 1.0, "expect_bot": BOT,
        "per_room": [{"room": code, "rounds": 6, "pings": 1200, "errors": [],
                      "timings": [scale * (0.05 + i / 1000) for i in range(150)],
                      "echoes": [echo] * 1100} for code in ("AAAA", "BBBB")],
        "model": {"answered": 400 if arm == "on" else 0, "fallbacks": 0, "rss_mb": [400.0],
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


def _crashed(r: dict[str, Any]) -> None:
    r["crashed"] = ["ConnectionClosedError()"]


CONTROLS = {"empty": (_empty, "both"), "one room gone": (_one_room_gone, "both"), "short": (_short, "both"),
            "few timings": (_few_timings, "both"), "few echoes": (_few_echoes, "both"),
            "other served bot": (_other_bot, "both"), "ladder flipped": (_ladder_flipped, "both"),
            "client crashed": (_crashed, "both"), "dead worker": (_dead_worker, "on"),
            "restarted worker": (_restarted_worker, "on"), "fallbacks": (_fallbacks, "on"),
            "no model table": (_no_model_table, "on")}


@pytest.mark.parametrize("name", sorted(CONTROLS))
def test_each_stub_control_is_refused(tmp_path, name):
    spoil, arms = CONTROLS[name]
    for arm in ("off", "on") if arms == "both" else ("on",):
        report = valid(arm)
        spoil(report)
        code, written = _judge(report, tmp_path)
        assert code == bench.REFUSED_EXIT and written["verdict"] == "REFUSED" and written["refusals"], (name, arm)


def test_the_comparison_refuses_what_is_not_evidence():
    ok = {"peak": 900 * 1024**2, "oom_kill": 0, "oom_killed": False}
    off, on = valid("off"), valid("on")
    for r in (off, on):
        r["verdict"] = "VALID"
    refused = copy.deepcopy(on)
    refused["verdict"] = "REFUSED"
    assert bench.compare([off], [refused], [ok, ok])["verdict"] == "REFUSED"
    assert bench.compare([off], [on], [ok])["verdict"] == "REFUSED"
    assert bench.compare([on], [off], [ok, ok])["verdict"] == "REFUSED"


@pytest.mark.parametrize(("scale", "echo", "peak", "verdict"), [
    (1.05, 0.002, 900, "PASS"), (1.2, 0.002, 900, "FAIL"), (1.0, 0.009, 900, "FAIL"),
    (1.0, 0.0065, 900, "PASS"), (1.0, 0.002, 2100, "FAIL")])
def test_the_bar(scale, echo, peak, verdict):
    off, on = valid("off"), valid("on", scale=scale, echo=echo)
    for r in (off, on):
        r["verdict"] = "VALID"
    box = {"peak": peak * 1024**2, "oom_kill": 0, "oom_killed": False}
    assert bench.compare([off], [on], [box, box])["verdict"] == verdict


def test_the_container_record(tmp_path):
    path = tmp_path / "end.txt"
    path.write_text("538288128\nlow 0\nhigh 0\nmax 0\noom 0\noom_kill 0\noom_group_kill 0\nfalse running\n")
    assert bench.container_end(path) == {"peak": 538288128, "oom_kill": 0, "oom_killed": False}
    path.write_text("2147483648\noom 1\noom_kill 1\ntrue exited\n")
    assert bench.container_end(path) == {"peak": 2147483648, "oom_kill": 1, "oom_killed": True}
