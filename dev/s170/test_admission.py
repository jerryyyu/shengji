"""S170 admission: the intended data-loop handoff, the canonical queue, and the launcher's sanitized environment."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time

import pytest

import admission

LAUNCHER = Path(__file__).resolve().parents[2] / "server/scripts/lanes/s170/claude_s170.sh"
SEALED, HELD = "codex-r55-tranche2-leg10-v1", "codex-r55-tranche3-leg01-v1"
PIN = "1015d57d158b138349b4461d4fb1df5e8945e539e535f909165bdd59a12455b9"
IDENTITY = "a" * 64


def _attempt(hold):
    """The chain's real attempt on 2026-11-29: leg 10 sealed, tranche 3 leg 01 refused on its HOLD."""
    return [
        "2026-11-29T09:24:03Z CHAIN START lines 4..40 chain e helper h",
        f"2026-11-29T16:15:49Z STOP {SEALED}: admission gate rc=1",
        "2026-11-29T16:21:55Z CHAIN START lines 10..40 chain e helper h",
        "GATE admit PASS archive=/Volumes/Extreme SSD internal=/System/Volumes/Data",
        f"2026-11-29T16:21:57Z {SEALED} RELEASE written spec 19df; running",
        f"2026-11-29T17:28:51Z {SEALED} run completed; postprocess",
        f"2026-11-29T17:31:34Z {SEALED} post rc=0 archive_rc=0 extract_rc=0 pin={PIN}",
        f"REFUSED admit: HOLD/foreign lock: {hold}",
        f"2026-11-29T17:31:34Z STOP {HELD}: admission gate rc=1",
    ]


@pytest.fixture
def chain(tmp_path):
    hold = tmp_path / HELD / "launcher.HOLD"
    hold.parent.mkdir()
    hold.write_text("held\n")
    status = tmp_path / "chain.status"

    def write(lines):
        status.write_text("\n".join(lines) + "\n")
        return [str(status), SEALED, HELD, str(hold)]
    return write, hold


def test_chain_admits_the_intended_handoff(chain):
    write, hold = chain
    assert "stopped on" in admission.chain(*write(_attempt(hold)))


@pytest.mark.parametrize("case", ["running", "postprocess", "failed_post", "other_leg_stop", "no_hold_line",
                                  "hold_removed", "released_after", "no_start", "foreign_lock_other_path",
                                  "earlier_attempt_only", "chain_done"])
def test_chain_refuses_any_other_state(chain, case):
    write, hold = chain
    lines = _attempt(hold)
    if case == "running":
        lines = lines[:5]
    elif case == "postprocess":
        lines = lines[:6]
    elif case == "failed_post":
        lines[6] = f"2026-11-29T17:31:34Z {SEALED} post rc=1 archive_rc=GATE extract_rc=GATE reason=HOLD present"
        lines[7:] = [f"2026-11-29T17:31:34Z STOP {SEALED}: postprocess rc=1"]
    elif case == "other_leg_stop":
        lines[-1] = f"2026-11-29T17:31:34Z STOP {SEALED}: admission gate rc=1"
    elif case == "no_hold_line":
        del lines[-2]
    elif case == "hold_removed":
        hold.unlink()
    elif case == "released_after":
        lines.insert(7, f"2026-11-29T17:31:40Z {HELD} RELEASE written spec 327d; running")
    elif case == "no_start":
        lines = [l for l in lines if "CHAIN START" not in l]
    elif case == "foreign_lock_other_path":
        lines[-2] = "REFUSED admit: HOLD/foreign lock: /Users/jeryyu/fleet/.claude-host.lock"
    elif case == "earlier_attempt_only":
        lines = lines[:2] + ["2026-11-29T16:21:55Z CHAIN START lines 10..40 chain e helper h"]
    elif case == "chain_done":
        lines[-1] = "2026-11-29T18:00:00Z CHAIN DONE manifest lines 10..40"
    with pytest.raises(admission.Refused):
        admission.chain(*write(lines))


def _snapshot(tmp_path, ultra, age=10.0, digest_ok=True):
    text = json.dumps({"hosts": {"mini": [], "ultra": ultra}, "history": []})
    d = dict(schema=admission.SNAPSHOT_SCHEMA, taken_epoch=time.time() - age, queue_text=text,
             source_sha256=hashlib.sha256(text.encode()).hexdigest() if digest_ok else "0" * 64)
    path = tmp_path / "snap.json"
    path.write_text(json.dumps(d))
    return path


def test_queue_admits_empty_or_own_entry(tmp_path):
    assert "fresh" in admission.queue(_snapshot(tmp_path, []), IDENTITY)
    assert "fresh" in admission.queue(_snapshot(tmp_path, [dict(id="s170", sha=IDENTITY, state="released")]), IDENTITY)


@pytest.mark.parametrize("case", ["other_work", "stale", "future", "digest", "missing", "symlink", "not_list",
                                  "garbage"])
def test_queue_refuses(tmp_path, case):
    if case == "other_work":
        path = _snapshot(tmp_path, [dict(id="s158b", sha="b" * 64, state="released")])
    elif case == "stale":
        path = _snapshot(tmp_path, [], age=901)
    elif case == "future":
        path = _snapshot(tmp_path, [], age=-121)
    elif case == "digest":
        path = _snapshot(tmp_path, [], digest_ok=False)
    elif case == "missing":
        path = tmp_path / "absent.json"
    elif case == "symlink":
        real = _snapshot(tmp_path, [])
        path = tmp_path / "link.json"
        path.symlink_to(real)
    elif case == "not_list":
        path = _snapshot(tmp_path, {"id": "x"})
    elif case == "garbage":
        path = tmp_path / "snap.json"
        path.write_text("{")
    with pytest.raises(admission.Refused):
        admission.queue(path, IDENTITY)


def test_cli_exit_codes(tmp_path, chain):
    write, hold = chain
    assert admission.main(["chain", *write(_attempt(hold))]) == 0
    assert admission.main(["queue", str(_snapshot(tmp_path, [])), IDENTITY]) == 0
    assert admission.main(["queue", str(_snapshot(tmp_path, [dict(sha="b" * 64)])), IDENTITY]) == 1
    assert admission.main(["queue", str(_snapshot(tmp_path, [])), "short"]) == 1


def test_launcher_drops_inherited_lane_controls():
    text = LAUNCHER.read_text()
    block = text[text.index("# BEGIN SANITIZE"):text.index("# END SANITIZE")]
    assert text.index("# END SANITIZE") < text.index(". \"$W/lanes/lane_lib.sh\"")
    env = dict(os.environ, LANE_USE_LOCK="0", LANE_GATE_PROCEED="/tmp/open", LANE_ARMED_ID="x", LANE_HOSTNAME="h")
    out = subprocess.run(["/bin/bash", "-c", block + "\nenv | grep '^LANE_' || true"], env=env, capture_output=True,
                         text=True, check=True).stdout
    assert out == ""


def test_launcher_runs_admission_before_and_under_the_lock():
    text = LAUNCHER.read_text()
    run = text[text.index("lane_arm; g=$?"):]
    before, lock, under = (run.index("admission before-lock"), run.index("lane_lock_acquire"),
                           run.index("admission under-lock"))
    assert before < lock < under < run.index("run_step")
    assert "LANE_GATES" not in text and "lane_gate" not in text
