"""S170 admission: the intended data-loop handoff, the canonical queue, and the launcher's sanitized environment."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time

import pytest

import admission

LANES = Path(__file__).resolve().parents[2] / "server/scripts/lanes"
LAUNCHERS = [LANES / "s170/claude_s170.sh", LANES / "s170s/claude_s170s.sh", LANES / "s170c/claude_s170c.sh"]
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


SOURCE = "/Users/jerryyu/.claude/jobs/68f9c8bd/tmp/fl-pilot/tools/fleet_queue.json"
QUEUE_ID = "claude-s170s-v1"
LAUNCHER_PATH = "/Users/jeryyu/fleet/claude-s170s-v1/claude_s170s.sh"


def _entry(**over):
    return dict(dict(id=QUEUE_ID, kind="screen", state="released", sha=IDENTITY, launcher=LAUNCHER_PATH), **over)


def _snapshot(tmp_path, ultra, age=10.0, digest_ok=True, source=SOURCE):
    text = json.dumps({"hosts": {"mini": [], "ultra": ultra}, "history": []})
    d = dict(schema=admission.SNAPSHOT_SCHEMA, source=source, taken_epoch=time.time() - age, queue_text=text,
             source_sha256=hashlib.sha256(text.encode()).hexdigest() if digest_ok else "0" * 64)
    path = tmp_path / "snap.json"
    path.write_text(json.dumps(d))
    return path


def _queue(path):
    return admission.queue(path, SOURCE, QUEUE_ID, LAUNCHER_PATH, IDENTITY)


@pytest.mark.parametrize("ultra", [[_entry()], [_entry(launcher=None)], [_entry(), dict(id="s158b", sha="b" * 64, state="released")],
                                   [dict(id="filler", filler=True, sha="c" * 64, state="released"), _entry()]],
                         ids=["only", "no_launcher", "first_of_two", "after_filler"])
def test_queue_admits_this_lanes_released_first_entry(tmp_path, ultra):
    path = _snapshot(tmp_path, ultra)
    digest, message = _queue(path)
    assert digest == hashlib.sha256(path.read_bytes()).hexdigest() and "releases claude-s170s-v1 first" in message


@pytest.mark.parametrize("case", ["empty", "blocked_same_sha", "blocked_on", "other_id_same_sha", "duplicate",
                                  "duplicate_sha", "not_first", "running_other", "prepared", "wrong_kind", "wrong_launcher",
                                  "other_sha", "stale", "future", "digest", "source", "missing", "symlink", "not_list",
                                  "garbage", "non_dict_entry"])
def test_queue_refuses(tmp_path, case):
    ultra = {
        "empty": [],
        "blocked_same_sha": [_entry(state="blocked")],
        "blocked_on": [_entry(blocked_on="Codex PASS")],
        "other_id_same_sha": [_entry(id="claude-s170-v1")],
        "duplicate": [_entry(), _entry()],
        "duplicate_sha": [_entry(), _entry(id="claude-s170s-v2", filler=True)],
        "not_first": [dict(id="s158b", sha="b" * 64, state="released"), _entry()],
        "running_other": [_entry(), dict(id="y-datagen", filler=True, state="running")],
        "prepared": [_entry(state="prepared")],
        "wrong_kind": [_entry(kind="training")],
        "wrong_launcher": [_entry(launcher="/Users/jeryyu/fleet/other/launch.sh")],
        "other_sha": [_entry(sha="b" * 64)],
    }.get(case, [_entry()])
    kw = {}
    if case == "stale":
        kw["age"] = 901
    elif case == "future":
        kw["age"] = -121
    elif case == "digest":
        kw["digest_ok"] = False
    elif case == "source":
        kw["source"] = "/tmp/other_queue.json"
    if case == "not_list":
        ultra = {"id": QUEUE_ID}
    if case == "non_dict_entry":
        ultra = [_entry(), "x"]
    path = _snapshot(tmp_path, ultra, **kw)
    if case == "missing":
        path = tmp_path / "absent.json"
    elif case == "symlink":
        link = tmp_path / "link.json"
        link.symlink_to(path)
        path = link
    elif case == "garbage":
        path.write_text("{")
    with pytest.raises(admission.Refused):
        _queue(path)


def test_cli_exit_codes(tmp_path, chain):
    write, hold = chain
    assert admission.main(["chain", *write(_attempt(hold))]) == 0
    args = [SOURCE, QUEUE_ID, LAUNCHER_PATH]
    assert admission.main(["queue", str(_snapshot(tmp_path, [_entry()])), *args, IDENTITY]) == 0
    assert admission.main(["queue", str(_snapshot(tmp_path, [])), *args, IDENTITY]) == 1
    assert admission.main(["queue", str(_snapshot(tmp_path, [_entry()])), *args, "short"]) == 1
    assert admission.main(["queue", str(_snapshot(tmp_path, [_entry()])), IDENTITY]) == 2


@pytest.mark.parametrize("launcher", LAUNCHERS, ids=["dev", "screen", "confirmation"])
def test_launcher_drops_inherited_lane_controls(launcher):
    text = launcher.read_text()
    block = text[text.index("# BEGIN SANITIZE"):text.index("# END SANITIZE")]
    assert text.index("# END SANITIZE") < text.index(". \"$W/lanes/lane_lib.sh\"")
    env = dict(os.environ, LANE_USE_LOCK="0", LANE_GATE_PROCEED="/tmp/open", LANE_ARMED_ID="x", LANE_HOSTNAME="h")
    out = subprocess.run(["/bin/bash", "-c", block + "\nenv | grep '^LANE_' || true"], env=env, capture_output=True,
                         text=True, check=True).stdout
    assert out == ""


@pytest.mark.parametrize("launcher", LAUNCHERS, ids=["dev", "screen", "confirmation"])
def test_launcher_runs_admission_before_and_under_the_lock(launcher):
    text = launcher.read_text()
    run = text[text.index("lane_arm; g=$?"):]
    before, lock, under = (run.index("admission before-lock"), run.index("lane_lock_acquire"),
                           run.index("admission under-lock"))
    assert before < lock < under < run.index("run_step")
    assert "LANE_GATES" not in text and "lane_gate" not in text


def _manifest(tmp_path, legs):
    path = tmp_path / "specs.sha256"
    path.write_text("".join(f"{'0' * 64}  /Users/jeryyu/fleet/{leg}/{leg[-6:-3]}.json\n" for leg in legs))
    return str(path)


def test_chain_with_manifest_admits_the_next_leg(chain, tmp_path):
    write, hold = chain
    manifest = _manifest(tmp_path, ["codex-r55-tranche2-leg09-v1", SEALED, HELD, "codex-r55-tranche3-leg02-v1"])
    assert "manifest line 3" in admission.chain(*write(_attempt(hold)), manifest)


@pytest.mark.parametrize("legs", [[HELD, SEALED], [SEALED, "codex-r55-tranche3-leg02-v1", HELD], [SEALED],
                                  [SEALED, HELD, HELD], ["UNSET", HELD]])
def test_chain_with_manifest_refuses_a_non_successor(chain, tmp_path, legs):
    write, hold = chain
    with pytest.raises(admission.Refused):
        admission.chain(*write(_attempt(hold)), _manifest(tmp_path, legs))


def test_unset_legs_fail_closed(chain, tmp_path):
    write, hold = chain
    args = write(_attempt(hold))
    args[1] = args[2] = "UNSET-set-when-the-HOLD-is-placed"
    with pytest.raises(admission.Refused):
        admission.chain(*args, _manifest(tmp_path, [SEALED, HELD]))


def test_screen_launcher_runs_only_screen_kinds_and_passes_the_manifest():
    text = (LANES / "s170s/claude_s170s.sh").read_text()
    cfg = (LANES / "s170s/s170s.cfg").read_text()
    assert 'run_step "$arm" screen_pilot\n  run_step "$arm" screen\n' in text
    assert "*:screen_pilot:PILOT_VALID|run:screen:PASS|run:screen:FAIL)" in text
    assert '"$CHAIN_HOLD" "$CHAIN_MANIFEST"' in text
    assert 'queue "$QUEUE_SNAPSHOT" "$QUEUE_SOURCE" "$QUEUE_ID" "$S/claude_s170s.sh"' in text
    assert "QUEUE_ID=claude-s170s-v1" in cfg
    run = text[text.index("admission under-lock"):]
    assert run.index("admission record") < run.index("run_step")      # published before any read
    assert 'ARMS="BD"' in cfg and "BLOCK_SEED0=2718000000" in cfg and "BLOCK_CLUSTERS=3940" in cfg
