import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import screen_batches as batches
import screen_readout as reader
from test_screen_readout import produced, sealed  # noqa: F401


def wire(produced, monkeypatch, *, fault=False):
    root, raw, slots = produced
    pins = sealed(root, raw)
    (root / reader.SLOT_NAME).unlink()
    (root / "terminal.json").unlink()
    reservation = json.loads((root / "reservation.json").read_text())
    plan = root / "plan.json"
    prefix = ["dev/s175/screen_duel.py", "--arm", "A", "--seed0", "10", "--package-dir", str(root),
              "--out-root", str(root), "--r55-inputs-sha256", "a"*64, "--fit-settings-sha256", "b"*64,
              "--init-sha256", "c"*64, "--baseline-sha256", "c"*64]
    plan.write_text(json.dumps({"producer_prefix": prefix}))
    monkeypatch.setattr(reader.screen_duel, "verified_duel_env", lambda *a, **k: reservation["package_env"])

    diagnostics = root / "fault-fixture.stderr"
    lines = diagnostics.read_text().splitlines() if diagnostics.exists() else []

    def process(argv, *, stdout, stderr, **kwargs):
        assert Path(argv[2]).name == "screen_duel.py"
        start = int(argv[argv.index("--start-seed") + 1])
        assert argv[-2:] == ["--deals", "1"]
        stdout.write(json.dumps(slots[start - 10]).encode() + b"\n")
        for line in lines:
            if json.loads(line.removeprefix("S175_PLAY_FAULT "))["seed"] == start:
                stderr.write((line + "\n").encode())
        return SimpleNamespace(returncode=3 if fault and start == 11 else 0)

    monkeypatch.setattr(batches.subprocess, "run", process)
    return root, raw, dict(
        arm="A", reader="codex", reservation_sha=pins["reservation_sha256"], plan_path=plan,
        plan_sha=reader._sha(plan.read_bytes()), workers=2, batch=1, max_slot_bytes=65536,
    )


def test_two_producer_batches_seal_and_reach_named_reader(produced, monkeypatch):
    root, raw, args = wire(produced, monkeypatch)
    terminal = batches.run(root, **args)
    assert (root / reader.SLOT_NAME).read_bytes() == raw
    result = reader.read_once(root, arm="A", reader="codex",
                              reservation_sha256=args["reservation_sha"], terminal_sha256=terminal)
    assert result["validated_deals"] == 2 and result["verdict"] == "REHEARSAL_VALID"
    with pytest.raises(FileExistsError):
        batches.run(root, **args)


def test_failed_chunk_is_preserved_without_a_terminal(produced, monkeypatch):
    root, _, args = wire(produced, monkeypatch, fault=True)
    with pytest.raises(ValueError, match="chunk at 11 exited 3"):
        batches.run(root, **args)
    assert (root / "chunks/11.partial").is_file()
    assert not (root / "terminal.json").exists()
    assert not (root / reader.SLOT_NAME).exists()


def test_foreign_candidate_refuses_before_any_chunk(produced, monkeypatch):
    root, _, args = wire(produced, monkeypatch)
    monkeypatch.setattr(reader.screen_duel, "verified_duel_env", lambda *a, **k: {})
    with pytest.raises(ValueError, match="eligible candidate package pair"):
        batches.run(root, **args)
    assert not (root / "chunks").exists()


def test_success_status_with_missing_rows_preserves_partial(produced, monkeypatch):
    root, _, args = wire(produced, monkeypatch)
    monkeypatch.setattr(batches.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0))
    with pytest.raises(ValueError, match="missing, torn or oversized"):
        batches.run(root, **args)
    assert sorted(p.suffix for p in (root / "chunks").iterdir()) == [
        ".partial", ".partial", ".stderr", ".stderr",
    ]
    assert not (root / "terminal.json").exists()


@pytest.mark.parametrize("produced", ["fault-fixture"], indirect=True)
def test_chunk_stderr_preserves_fault_reasons_and_reader_stays_strict(produced, monkeypatch):
    root, _, args = wire(produced, monkeypatch)
    terminal = batches.run(root, **args)
    events = (root / "chunks/10.stderr").read_text().splitlines()
    assert len(events) == 8 and all(event.startswith("S175_PLAY_FAULT ") for event in events)
    result = reader.read_once(root, arm="A", reader="codex",
                              reservation_sha256=args["reservation_sha"], terminal_sha256=terminal)
    assert result["verdict"] == "DEV_INVALID"
    assert "outcome" not in result
