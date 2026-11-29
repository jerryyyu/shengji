"""Run the real model and seal path on a fixed fixture outside the reserved window."""
import copy
import json
import os
from pathlib import Path

import numpy as np
import pytest

from dev.s158screen import pairs, screen


FIXTURE = 1011400000
DISPATCH = "f" * 64


@pytest.fixture(scope="module")
def written(tmp_path_factory):
    package_dirs = os.environ.get("S158_PACKAGE_DIRS", "").split(os.pathsep)
    if not package_dirs[0]:
        if os.environ.get("SHENGJI_REQUIRE_PV_PACKAGE") == "1":
            pytest.fail("S158_PACKAGE_DIRS is required")
        pytest.skip("set S158_PACKAGE_DIRS to the R55 package directories")
    root = tmp_path_factory.mktemp("s158").resolve() / "output"
    screen.produce(root, DISPATCH, 1, package_dirs, first_seed=FIXTURE, deals=1)
    return root


def test_producer_to_once_only_readout(written, monkeypatch):
    terminal, _ = screen.checked_terminal(written, DISPATCH, 1, first_seed=FIXTURE, deals=1)
    hold = written / "READOUT.HOLD"
    reader = Path(screen.__file__).resolve()
    handoff = written.parent / "handoff.json"
    raw = json.dumps(dict(schema=screen.HANDOFF_SCHEMA, reader="codex", reader_path=str(reader),
                          reader_sha256=screen.digest(reader.read_bytes()), root=str(written),
                          dispatch_sha256=DISPATCH, terminal_sha256=terminal, workers=1,
                          analysis_sha256=screen.digest(Path(pairs.__file__).read_bytes()),
                          hold_paths=[])).encode()
    handoff.write_bytes(raw)

    def read():
        return screen.read_once(handoff, screen.digest(raw), first_seed=FIXTURE, deals=1, rehearsal=True)

    hold.touch()
    try:
        with pytest.raises(ValueError, match="readout HOLD"):
            read()
        assert not (written / "codex-readout").exists()
    finally:
        hold.unlink()

    real_terminal = screen.checked_terminal

    def hold_after_terminal(*args, **kwargs):
        sealed = real_terminal(*args, **kwargs)
        hold.touch()
        return sealed

    with monkeypatch.context() as patch:
        patch.setattr(screen, "checked_terminal", hold_after_terminal)
        with pytest.raises(ValueError, match="readout HOLD"):
            read()
        assert not (written / "codex-readout").exists()
    hold.unlink()

    result = read()
    assert result["verdict"] == "REHEARSAL_VALID", result
    assert result["exact"]["attempts"] > 0
    assert result["max_play_seconds"] <= 300
    assert "levels" not in result
    assert read() == result


def test_full_validity_refuses_missing_evidence_and_wrong_cap(written):
    path = written / "slots" / str(FIXTURE) / "result.json"
    original = json.loads(path.read_bytes())
    for change in ("stage", "worlds", "cap", "outcome", "admission", "hand"):
        row = copy.deepcopy(original)
        mirror = next(m for m in row["mirrors"] if any(p[-1] for p in m["exact_by_play"]))
        if change == "stage":
            next(p for p in mirror["exact_by_play"] if p[-1])[-1] = None
        elif change == "worlds":
            exact = next(i for i, p in enumerate(mirror["exact_by_play"]) if p[-1])
            mirror["plays"][exact][2] = 63
        elif change == "cap":
            mirror["play_wall"] = 300.001
        elif change == "hand":
            mirror["exact_by_play"][0][3] -= 1
        elif change == "admission":
            mirror["declares"].pop()
        else:
            mirror["ex_levels"] *= -1
        invalid = pairs.summarize({FIXTURE: row}, FIXTURE, 1, rehearsal=True)
        assert invalid["verdict"] == "INVALID", invalid
        assert "levels" not in invalid


def test_bar_requires_size_mean_and_strictly_positive_lb80():
    with pytest.raises(ValueError, match="full paired reservation"):
        pairs.score(np.ones(pairs.DEALS - 1))
    values = np.zeros(pairs.DEALS)
    values[:19] = 1
    below = pairs.score(values)
    assert below["levels"]["lb80"] > 0 and below["levels"]["mean"] < .005
    assert below["verdict"] == "FAIL"
    values[19] = 1
    above = pairs.score(values)
    assert above["levels"]["lb80"] > 0 and above["levels"]["mean"] >= .005
    assert above["verdict"] == "PASS"
    values[1:] = 0
    values[0] = 20
    uncertain = pairs.score(values)
    assert uncertain["levels"]["mean"] >= .005 and uncertain["levels"]["lb80"] == 0
    assert uncertain["verdict"] == "FAIL"
