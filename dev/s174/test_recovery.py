import fcntl
import hashlib
import json
from pathlib import Path

import pytest

from dev.s174 import probe, run, sealed, stage_a
from dev.s174.test_stage_a import slots


DISPATCH = "a" * 64
FIRST = stage_a.FIRST_SEED


@pytest.fixture
def interrupted(monkeypatch, tmp_path):
    root = tmp_path.resolve() / "run"
    records = slots()
    played = []
    caught = run._publish_progress

    def play(seed, dirs, fixture):
        played.append(seed)
        return records[seed]

    def interrupt(path, seals):
        if len(seals) == 2:
            raise OSError("interrupted after atomic slot publication")
        caught(path, seals)

    monkeypatch.setattr(probe, "play", play)
    monkeypatch.setattr(run, "_publish_progress", interrupt)
    with pytest.raises(OSError, match="interrupted"):
        run.run(root, [], DISPATCH)
    assert played == [FIRST, FIRST + 1]
    assert len((root / "progress").read_text().splitlines()) == 1
    monkeypatch.setattr(run, "_publish_progress", caught)
    return root, played


def _seal(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def test_recovers_published_slot_and_reads_full_reservation(interrupted):
    root, played = interrupted
    first_two = [root / "slots" / str(seed) / "result.json" for seed in range(FIRST, FIRST + 2)]
    previous = [(p.stat().st_ino, _seal(p)) for p in first_two]
    terminal = run.run(root, [], DISPATCH, resume=True)
    assert played == list(range(FIRST, FIRST + stage_a.DEALS))
    assert [(p.stat().st_ino, _seal(p)) for p in first_two] == previous
    assert terminal["status"] == "LANE DONE"

    reader = Path(sealed.__file__).resolve()
    handoff = root.parent / "handoff.json"
    handoff.write_text(json.dumps(dict(
        schema="s174-handoff-v1", root=str(root), reader="codex", reader_path=str(reader),
        reader_sha256=_seal(reader), analysis_sha256=_seal(stage_a.__file__),
        terminal_sha256=_seal(root / "terminal.json"), dispatch_sha256=DISPATCH,
        arm_name=terminal["arm_name"], hold_paths=[],
        dependencies=dict(sealed_reader=_seal(sealed.sealed_reader.__file__),
                          shared_analysis=_seal(stage_a.shared.__file__), validity=_seal(stage_a.shared.validity.__file__)),
    )))
    result = sealed.read_once(handoff, _seal(handoff))
    assert result["verdict"] == "PASS"
    assert result["deals"] == stage_a.DEALS
    with pytest.raises(ValueError, match="matching FAULT"):
        run.run(root, [], DISPATCH, resume=True)


@pytest.mark.parametrize("damage", ["prefix", "orphan", "wrong-orphan-seed", "extra", "dispatch", "hold", "terminal"])
def test_refuses_damage_before_replaying_any_seed(interrupted, damage):
    root, played = interrupted
    dispatch = DISPATCH
    if damage == "prefix":
        (root / "slots" / str(FIRST) / "result.json").write_text("{}")
    elif damage == "orphan":
        path = root / "slots" / str(FIRST + 1) / "result.json"
        path.write_text(json.dumps(dict(json.loads(path.read_text()), attacker_points=105)))
    elif damage == "wrong-orphan-seed":
        slot = root / "slots" / str(FIRST + 1)
        prior = root / "slots" / str(FIRST)
        for name in ("result.json", "result.sha256"):
            (slot / name).write_bytes((prior / name).read_bytes())
    elif damage == "extra":
        (root / "slots" / str(FIRST + 2)).mkdir()
    elif damage == "dispatch":
        dispatch = "b" * 64
    elif damage == "hold":
        (root / "HOLD").touch()
    else:
        terminal = root / "terminal.json"
        terminal.write_text(json.dumps(dict(json.loads(terminal.read_text()), workers=2)))
    with pytest.raises(ValueError):
        run.run(root, [], dispatch, resume=True)
    assert played == [FIRST, FIRST + 1]


def test_resume_requires_bound_root_and_exclusive_lock(interrupted, tmp_path):
    root, played = interrupted
    unbound = tmp_path.resolve() / "legacy"
    unbound.mkdir()
    with pytest.raises(ValueError, match="bound run root"):
        run.run(unbound, [], DISPATCH, resume=True)
    assert not (unbound / "supervisor.lock").exists()
    with (root / "supervisor.lock").open() as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(BlockingIOError):
            run.run(root, [], DISPATCH, resume=True)
    assert played == [FIRST, FIRST + 1]


def test_can_resume_before_first_slot_and_without_terminal(monkeypatch, tmp_path):
    root = tmp_path.resolve() / "run"
    records = slots()

    def interrupt(seed, dirs, fixture):
        raise KeyboardInterrupt

    monkeypatch.setattr(probe, "play", interrupt)
    with pytest.raises(KeyboardInterrupt):
        run.run(root, [], DISPATCH)
    assert not (root / "terminal.json").exists()
    assert not (root / "progress").exists()
    monkeypatch.setattr(probe, "play", lambda seed, dirs, fixture: records[seed])
    assert run.run(root, [], DISPATCH, resume=True)["status"] == "LANE DONE"
