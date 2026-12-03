from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

import pytest

from dev.s176 import paired_evidence, scheduled_replay
from shengji.engine import fast


EXECUTION = "e" * 64
ROOT = dict(room="9ZY7", round=40, ply=61, max_attempts=7)
ROW = dict(**ROOT, recorded={}, control={}, capacity={}, draws=[], control_matches_recorded=True,
           comparable=False, changed=None)


def schedule_file(tmp_path, schedule):
    path = tmp_path / "schedule.json"
    raw = json.dumps(schedule).encode()
    path.write_bytes(raw)
    return path, sha256(raw).hexdigest()


@pytest.mark.parametrize("entries", [
    [],
    [dict(ROOT, room="a/../9ZY7")],
    [dict(ROOT, round=True)],
    [dict(ROOT, ply=-1)],
    [dict(ROOT, max_attempts=0)],
    [dict(ROOT, extra=True)],
    [ROOT, dict(ROOT, max_attempts=64)],
])
def test_bad_schedules_refuse(entries, tmp_path):
    path, digest = schedule_file(tmp_path, entries)
    with pytest.raises(ValueError):
        scheduled_replay.load_schedule(path, digest)


def test_schedule_pin_and_duplicate_keys(tmp_path):
    path, digest = schedule_file(tmp_path, [ROOT])
    assert scheduled_replay.load_schedule(path, digest) == [ROOT]
    with pytest.raises(ValueError, match="SHA256 differs"):
        scheduled_replay.load_schedule(path, "0" * 64)
    raw = path.read_bytes().replace(b'"ply": 61', b'"ply": 61, "ply": 61')
    path.write_bytes(raw)
    with pytest.raises(ValueError, match="duplicate JSON field"):
        scheduled_replay.load_schedule(path, sha256(raw).hexdigest())


@pytest.mark.parametrize("stdout", [
    b"",
    b"null",
    b"{}\n{}\n",
    b"\xff",
    json.dumps(ROOT).encode(),
    json.dumps(dict(ROW, max_attempts=9)).encode(),
    json.dumps(dict(ROW, ply="61")).encode(),
    json.dumps(dict(ROW, comparable=1)).encode(),
    json.dumps(ROOT).encode().replace(b'"ply": 61', b'"ply": 61, "ply": 61'),
    json.dumps(ROOT).encode().replace(b"}", b', "seconds": 1e999}'),
])
def test_zero_exit_with_bad_stdout_is_a_fault(monkeypatch, tmp_path, stdout):
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: subprocess.CompletedProcess([], 0, stdout))
    terminal = scheduled_replay._run_root(ROOT, tmp_path, [tmp_path], 5)
    assert terminal == dict(status="invalid_output", returncode=0)


@pytest.mark.parametrize(("error", "status"), [
    (subprocess.TimeoutExpired([], 1), "timeout"),
    (OSError("injected spawn fault"), "spawn_error"),
])
def test_subprocess_exceptions_get_distinct_terminal_lines(monkeypatch, tmp_path, error, status):
    def fail(*args, **kwargs):
        assert kwargs["timeout"] == 5
        raise error

    monkeypatch.setattr(subprocess, "run", fail)
    path, digest = schedule_file(tmp_path, [ROOT])
    tape = tmp_path / "fault.jsonl"
    scheduled_replay.run_schedule(path, digest, tmp_path, [tmp_path], tape, 5)
    assert json.loads(tape.read_text()) == dict(schedule_sha256=digest, **ROOT, status=status, returncode=None)


def test_interrupted_tape_has_no_replay_or_overwrite(monkeypatch, tmp_path):
    second = dict(ROOT, ply=62)
    path, digest = schedule_file(tmp_path, [ROOT, second])
    tape = tmp_path / "interrupted.jsonl"
    visited = []

    def run(root, *args):
        visited.append(root)
        if root == second:
            raise KeyboardInterrupt
        return dict(status="exit", returncode=2)

    monkeypatch.setattr(scheduled_replay, "_run_root", run)
    with pytest.raises(KeyboardInterrupt):
        scheduled_replay.run_schedule(path, digest, tmp_path, [tmp_path], tape, 5)
    completed_prefix = tape.read_bytes()
    assert json.loads(completed_prefix) == dict(schedule_sha256=digest, **ROOT, status="exit", returncode=2)
    with pytest.raises(FileExistsError):
        scheduled_replay.run_schedule(path, digest, tmp_path, [tmp_path], tape, 5)
    assert tape.read_bytes() == completed_prefix
    assert visited == [ROOT, second]


@pytest.mark.parametrize("defect", ["checksum", "torn", "legacy", "execution", "order", "invalid-terminal"])
def test_bad_prefix_refuses_before_creating_output_or_launching(monkeypatch, tmp_path, defect):
    second = dict(ROOT, ply=62)
    path, digest = schedule_file(tmp_path, [ROOT, second])
    terminal = dict(schedule_sha256=digest, execution_sha256=EXECUTION, **ROOT,
                    status="exit", returncode=1)
    if defect == "legacy":
        del terminal["execution_sha256"]
    elif defect == "execution":
        terminal["execution_sha256"] = "0" * 64
    elif defect == "order":
        terminal["ply"] = second["ply"]
    elif defect == "invalid-terminal":
        terminal["returncode"] = 0
    raw = (json.dumps(terminal) + ("" if defect == "torn" else "\n")).encode()
    prefix = tmp_path / "interrupted.jsonl"
    prefix.write_bytes(raw)
    output = tmp_path / "continued.jsonl"
    monkeypatch.setattr(scheduled_replay, "_run_root", lambda *_: pytest.fail("opened a worker"))
    with pytest.raises(ValueError):
        scheduled_replay.run_schedule(
            path, digest, tmp_path, [tmp_path], output, 5, execution_sha256=EXECUTION,
            prefix=prefix, prefix_sha256="0" * 64 if defect == "checksum" else sha256(raw).hexdigest(),
        )
    assert not output.exists()
    assert prefix.read_bytes() == raw


def test_reader_refuses_mixed_execution_identities():
    second = dict(ROOT, ply=62)
    digest = "a" * 64
    terminals = [dict(schedule_sha256=digest, execution_sha256=execution,
                      status="exit", returncode=1, **root)
                 for root, execution in ((ROOT, EXECUTION), (second, "b" * 64))]
    with pytest.raises(ValueError, match="mixed execution identities"):
        paired_evidence.summarize_schedule([ROOT, second], digest, terminals)


def test_real_fixture_continues_after_a_terminal_prefix(tmp_path, capsys, monkeypatch):
    packages = [Path.home() / "model-vault" / name for name in ("prod-r52", "rt4-r55", "unified-winner")]
    logs = Path.home() / "Projects/shengji/logs"
    if not fast.is_active() or not all(p.is_dir() for p in packages) or not (logs / "9ZY7.jsonl").is_file():
        pytest.skip("requires a compiled engine, pinned R55 assets and the archived fixture decision")

    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    (log_dir / "9ZY7.jsonl").symlink_to(logs / "9ZY7.jsonl")
    missing = dict(ROOT, room="ABSENT")
    path, digest = schedule_file(tmp_path, [missing, ROOT])
    prefix = tmp_path / "interrupted.jsonl"
    run_root = scheduled_replay._run_root

    def stop_before_second(root, *args):
        if root == ROOT:
            raise KeyboardInterrupt
        return run_root(root, *args)

    with monkeypatch.context() as patch:
        patch.setattr(scheduled_replay, "_run_root", stop_before_second)
        with pytest.raises(KeyboardInterrupt):
            scheduled_replay.run_schedule(path, digest, log_dir, packages, prefix, 60, execution_sha256=EXECUTION)
    saved = prefix.read_bytes()
    tape = tmp_path / "pairs.jsonl"
    cmd = [sys.executable, "-B", str(Path(scheduled_replay.__file__)), "--schedule", str(path),
           "--schedule-sha256", digest, "--log-dir", str(log_dir), "--output", str(tape),
           "--timeout-seconds", "60", "--packages", *map(str, packages),
           "--execution-sha256", EXECUTION, "--prefix", str(prefix), "--prefix-sha256", sha256(saved).hexdigest()]
    continued = subprocess.run(cmd, cwd=tmp_path, capture_output=True, text=True, timeout=75)
    assert continued.returncode == 0, continued.stderr
    assert "ABSENT.jsonl" not in continued.stderr
    assert tape.read_bytes().startswith(saved)
    assert prefix.read_bytes() == saved
    fault, success = map(json.loads, tape.read_text().splitlines())
    assert fault == dict(schedule_sha256=digest, execution_sha256=EXECUTION, **missing, status="exit", returncode=1)
    row = success["row"]
    assert success == dict(schedule_sha256=digest, execution_sha256=EXECUTION, **ROOT, status="row", row=row)
    assert {field: row[field] for field in ROOT} == ROOT
    assert row["draws"][0]["requested"] == 64
    assert row["draws"][0]["accepted"] == 7 and row["draws"][0]["shortfall"] == 57

    rows_digest = sha256(tape.read_bytes()).hexdigest()
    paired_evidence.main([str(tape), "--rows-sha256", rows_digest, "--schedule", str(path),
                          "--schedule-sha256", digest])
    report = json.loads(capsys.readouterr().out)
    assert report["scheduled_roots"] == 2
    assert report["execution_sha256"] == EXECUTION
    assert report["process_faults"] == 1 and report["execution"]["exit"] == report["execution"]["row"] == 1
    assert report["paired_evidence"]["attempted"] == 1
    assert report["paired_evidence"]["comparisons"]["capacity_shortfall_roots"] == 1
