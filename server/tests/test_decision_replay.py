"""The served bot decides as recorded, through the server's own deal and bot-turn path
(`scripts/decision_replay.py`).

The replay runs in a fresh process: the server registers the served bot from the
environment at import, which an earlier test in this session may already have done
with another environment.  It inherits this session's engine (`test_checkout.py`), and each engine has its own
recording: the two engines do not make every decision alike on these seeds.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SERVER = Path(__file__).resolve().parents[1]
SCRIPT = SERVER / "scripts" / "decision_replay.py"
ENGINE = "compiled" if os.environ.get("SHENGJI_FAST") == "1" else "pure"
# a subdirectory: readers glob ``releases/r*.json`` as manifests
RECORDING = SERVER / "releases" / "replay" / f"r56.{ENGINE}.json"
REQUIRE_PACKAGE = os.environ.get("SHENGJI_REQUIRE_PV_PACKAGE") == "1"

spec = importlib.util.spec_from_file_location("decision_replay", SCRIPT)
assert spec is not None and spec.loader is not None
replay = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = replay  # a dataclass resolves its module by name
spec.loader.exec_module(replay)


def package_dir() -> Path | None:
    """Where the release's packages are, by basename: the release package directory, or
    the one holding the release-56 unified package."""
    if os.environ.get("SHENGJI_RELEASE_PACKAGE_DIR"):
        return Path(os.environ["SHENGJI_RELEASE_PACKAGE_DIR"])
    unified = os.environ.get("SHENGJI_PV_RT5_UNIFIED_PACKAGE_PATH")
    return Path(unified).parent if unified else None


def test_the_served_bot_decides_as_recorded(tmp_path: Path) -> None:
    directory = package_dir()
    if directory is None:
        if REQUIRE_PACKAGE:
            pytest.fail("SHENGJI_REQUIRE_PV_PACKAGE=1 but no release-56 package directory is set")
        pytest.skip("set SHENGJI_RELEASE_PACKAGE_DIR to a directory holding the r56 packages")
    # CI uploads this file, so a recording made on the CI platform can replace a stale one
    observed = Path(os.environ.get("SHENGJI_REPLAY_OUT_DIR", tmp_path)) / RECORDING.name
    observed.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "check", str(RECORDING), "--package-dir", str(directory),
         "--log-dir", str(tmp_path / "logs"), "--out", str(observed)],
        capture_output=True, text=True, check=False, cwd=SERVER)
    assert result.returncode == 0, result.stdout[-6000:] + result.stderr[-6000:]
    assert "replay holds" in result.stdout


def test_the_recording_names_the_release_and_covers_every_decision_kind() -> None:
    recording = json.loads(RECORDING.read_text())
    assert recording["schema"] == replay.SCHEMA
    assert recording["release"] == replay.RELEASE
    assert recording["games"] == [list(game) for game in replay.GAMES]
    assert {row[0] for row in recording["rows"]} == {"declare", "bury", "play"}
    # a declaration was made, not only passed
    assert any(row[0] == "declare" and row[3] for row in recording["rows"])


def test_the_digest_ignores_wall_clock_fields_only() -> None:
    record = {"seconds": 1.0, "belief_ms": 2, "nested": {"model_seconds": 3, "worlds": 64}}
    timed_again = {"seconds": 9.0, "belief_ms": 7, "nested": {"model_seconds": 8, "worlds": 64}}
    assert replay.record_digest(record) == replay.record_digest(timed_again)
    changed = {"seconds": 1.0, "belief_ms": 2, "nested": {"model_seconds": 3, "worlds": 63}}
    assert replay.record_digest(record) != replay.record_digest(changed)


def test_differences_tell_a_changed_decision_from_a_changed_record() -> None:
    head = {"schema": replay.SCHEMA, "release": 56, "bot_name": "b", "games": [[5, 2]],
            "bot_seed": 13}
    recorded = {**head, "rows": [["play", 0, ["AS"], "d1"], ["play", 1, ["KS"], "d2"]]}
    observed = {**head, "rows": [["play", 0, ["AS"], "d9"], ["play", 1, ["QS"], "d2"]]}
    problems = replay.differences(recorded, observed)
    assert [problem.split(":")[0] for problem in problems] == ["row 0 record", "row 1 decision"]
    assert replay.differences(recorded, recorded) == []
    assert replay.differences(recorded, {**observed, "rows": []}) == ["rows: recorded 2, observed 0"]


def test_dump_is_one_row_per_line_and_round_trips() -> None:
    recording = {"schema": replay.SCHEMA, "release": 56, "rows": [["bury", 0, ["3S"], "d"]]}
    text = replay.dump(recording)
    assert json.loads(text) == recording
    assert '\n["bury", 0, ["3S"], "d"]\n' in text
