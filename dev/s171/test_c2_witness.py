import json
import os

import c2_witness as witness
import pytest

BASE = "1 0.0 launchd\n42 1.0 python3 -I -B - before\n"


@pytest.mark.parametrize(
    "line", ["", "42 0 python", "1 0 launchd", BASE + "3 nan foo", BASE + "1 0 duplicate", BASE + "2 0"]
)
def test_partial(line):
    with pytest.raises(ValueError):
        witness.census(line, 42)


@pytest.mark.parametrize(
    ("command", "reason"),
    [
        ("zsh /tmp/catan-gen2/qwait.sh", "catan"),
        ("uv run scripts/onpolicy_rows.py --workers 28", "catan"),
        ("zsh -c cd ladder-load-1222; nice -n 19 venv/bin/python bots.py", "ladder"),
        ("python bots.py https://shengji-ladder-load-1222.fly.dev/api/ladder keys.json", "ladder"),
        ("python humans_seeded.py --url https://shengji-ladder-load-1222.fly.dev --tables 6", "ladder"),
        ("python scripts/ladder_capacity_bench.py --arm off", "ladder"),
        ("bash claude_post_leg.r2.sh", "census"),
        ("python scripts/launch.py", "census"),
        ("python y_datagen.py", "census"),
        ("python -c from multiprocessing.spawn import spawn_main", "spawn"),
        ("bash /tmp/c2_smoke.sh execute", "producer"),
        ("python /tmp/c2_duel.py capture", "producer"),
    ],
)
def test_idle_conflict(command, reason):
    assert witness.census(BASE + f"3 0.0 {command}", 42) == {reason: [3]}


def test_operator(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(witness.socket, "gethostname", lambda: witness.HOST)
    monkeypatch.setattr(witness, "FLEET", tmp_path / "fleet")
    monkeypatch.setattr(os, "getloadavg", lambda: (1, 2, 3))
    sample = BASE.replace("42 ", f"{os.getpid()} ")
    monkeypatch.setattr(witness.subprocess, "check_output", lambda *_a, **_kw: sample)
    assert witness.main("before") == 0
    sample += "123456 98.2 other --secret\n"
    assert witness.main("before") == 2
    out = capsys.readouterr().out
    assert "secret" not in out
    assert json.loads(out.splitlines()[-1])["review_pids"] == {"busy": [123456]}
    sample += "123457 0 bash qwait-catan.sh\n"
    assert witness.main("before") == 3
    sample = sample.split("123456 ")[0]
    (tmp_path / ".claude-host.lock").mkdir()
    assert witness.main("before") == 3


@pytest.mark.parametrize(
    ("loads", "expected"),
    [
        ((8, 8, 29), 0),
        ((26, 28, 29), 3),
        ((8.01, 1, 1), 3),
        ((1, 8.01, 1), 3),
        ((float("nan"), 1, 1), 3),
    ],
)
def test_load_without_named_conflicts(tmp_path, monkeypatch, loads, expected):
    monkeypatch.setattr(witness.socket, "gethostname", lambda: witness.HOST)
    monkeypatch.setattr(witness, "FLEET", tmp_path / "fleet")
    monkeypatch.setattr(os, "getloadavg", lambda: loads)
    sample = BASE.replace("42 ", f"{os.getpid()} ") + "123456 42.0 other"
    monkeypatch.setattr(witness.subprocess, "check_output", lambda *_a, **_kw: sample)
    assert witness.main("before") == expected


def test_liveness(tmp_path):
    root = tmp_path.resolve()
    path = root / "progress.jsonl"
    with pytest.raises(FileNotFoundError):
        witness.heartbeat(root, 100)
    path.write_text("counts")
    os.utime(path, (100, 100))
    assert not witness.heartbeat(root, 190)["blocked"]
    assert witness.heartbeat(root, 191)["blocked"]
    assert witness.heartbeat(root, 99)["blocked"]
    (root / "terminal.json").touch()
    with pytest.raises(ValueError):
        witness.heartbeat(root, 101)
