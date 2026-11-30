"""The stack screen and its capacity fixture remain separate at each entry point."""
import json
from pathlib import Path

import pytest

import arms
import sealed_reader
from dev.r55stack import stack_readout, stack_round
from test_stack_round import FIRST_SEED, mirrors, package_sides


def test_screen_and_fixture_reservations_do_not_overlap():
    lo, n = arms.reservation("STACK", "capacity")
    screen, deals = arms.reservation("STACK", "screen")
    entry = json.loads((Path(__file__).resolve().parents[2] /
                        "server/runs/seed_windows.d/r55-stack-screen-2731000000.json").read_text())
    assert (lo, n) == (FIRST_SEED, 8)
    assert lo + n < screen and deals == entry["clusters"] == 3920
    assert entry["span"] == [screen, screen + deals]
    with pytest.raises(ValueError):
        arms.reservation("STACK", "confirmation")


def test_streaming_reader_refuses_bad_round_before_emitting_strength(mirrors):
    names = stack_round.arm_names()
    raw = json.loads(json.dumps(mirrors))
    raw[1]["level_change"] = -1
    record = dict(seed=FIRST_SEED, status="complete", arm="STACK", kind="capacity",
                  names=dict(ex=names["ex"], defender=names["def"]), mirrors=raw)
    result = stack_readout.analyze([(FIRST_SEED, record)], first_seed=FIRST_SEED, deals=1,
                                   names=names, kind="capacity", rehearsal=True)
    assert result["verdict"] == "DEV_INVALID" and "outcome" not in result
    assert "outcome_consistency" in str(result["validity"]["reasons"])


def test_stack_reader_refuses_a_screen_rehearsal_before_open(tmp_path):
    with pytest.raises(ValueError, match="separate capacity"):
        sealed_reader.read_once(tmp_path.resolve(), arm="STACK", kind="screen", rehearsal=True,
                                deals=2, dispatch_sha256="a" * 64, terminal_sha256="b" * 64)
