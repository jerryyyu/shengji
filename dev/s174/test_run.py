import hashlib
import json
from pathlib import Path

import pytest

from dev.s174 import probe, run, sealed, stage_a
from dev.s174.test_stage_a import slots


def test_reserved_publication_is_read_once(monkeypatch, tmp_path):
    records = slots()
    monkeypatch.setattr(probe, "play", lambda seed, dirs, fixture: records[seed])
    root = tmp_path.resolve() / "out"
    dispatch = "a" * 64
    run.run(root, [], dispatch)
    assert len((root / "progress").read_text().splitlines()) == stage_a.DEALS

    def digest(path):
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    reader = Path(sealed.__file__).resolve()
    spec = dict(schema="s174-handoff-v1", root=str(root), reader="codex", reader_path=str(reader),
                reader_sha256=digest(reader), analysis_sha256=digest(stage_a.__file__),
                terminal_sha256=digest(root / "terminal.json"), dispatch_sha256=dispatch,
                arm_name=records[stage_a.FIRST_SEED]["arm_name"], hold_paths=[],
                dependencies=dict(sealed_reader=digest(sealed.sealed_reader.__file__),
                                  shared_analysis=digest(stage_a.shared.__file__),
                                  validity=digest(stage_a.shared.validity.__file__)))
    handoff = root.parent / "handoff.json"
    handoff.write_text(json.dumps(spec))
    hold = root / "READOUT.HOLD"
    hold.touch()
    with pytest.raises(ValueError, match="HOLD"):
        sealed.read_once(handoff, digest(handoff))
    hold.unlink()
    result = sealed.read_once(handoff, digest(handoff))
    assert result["verdict"] == "PASS"
    assert result["regret"]["full_vs_served"]["upper95"] == -5
    monkeypatch.setattr(stage_a, "analyze", lambda *a, **kw: pytest.fail("repeat read"))
    assert sealed.read_once(handoff, digest(handoff)) == result
    with pytest.raises(FileExistsError):
        run.run(root, [], dispatch)
