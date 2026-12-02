import copy
import io
import json
import os
from pathlib import Path

import pytest

from dev.s171 import census
from dev.s179 import contention
from dev.s179.decision_trace import capture_deal

HEAD = "a" * 40


@pytest.fixture(scope="module")
def fixture_tapes():
    from shengji.train.pv_search_policy import PVSearchBot

    directory = os.environ.get("S179_TEST_PACKAGE_DIR")
    if not directory:
        pytest.skip("set S179_TEST_PACKAGE_DIR to a local release 55 package directory")
    side = census.Side(census.served_env((Path(directory),), overrides=("bwpt",)))
    assert side.make(0).belief_prep_telemetry is True
    tapes = [capture_deal(census, side, PVSearchBot, 7, 7, preparation_clock=contention._fixture_clock(arm))
             for arm in contention.ARMS]
    return side.name, tapes


def _compare(policy, idle, loaded, *, fixture=True, **loaded_header):
    def stream(arm, tape, **changes):
        header = dict(schema=contention.SCHEMA, release=census.RELEASE, policy=policy,
                      deals=1, seed0=7, arm=arm, head=HEAD, packages={"fixture": "c" * 64},
                      clock=contention.FIXTURE_CLOCK)
        header.update(changes)
        return io.StringIO(json.dumps(header) + "\n" + json.dumps(tape) + "\n")

    return contention.compare(stream("idle", idle), stream("loaded", loaded, **loaded_header), HEAD, fixture=fixture)


def test_fixture_exercises_the_slow_threshold_and_preserves_identity(fixture_tapes):
    policy, tapes = fixture_tapes
    report = _compare(policy, *tapes)
    assert report["verdict"] == "IDENTICAL"
    assert report["fixture"] and report["deals"] == 1
    assert report["searched_plays"] > 0
    idle, loaded = (report["preparation"][arm] for arm in contention.ARMS)
    assert idle["bury_timed"] == loaded["bury_timed"] == 1
    assert idle["play_timed"] == loaded["play_timed"] >= report["searched_plays"]
    assert idle["bury_slow"] == idle["play_slow"] == 0
    assert loaded["bury_slow"] == 1 and loaded["play_slow"] == loaded["play_timed"]
    assert idle["play_max_ms"] == 10 and loaded["play_max_ms"] == 270


def test_fixture_refuses_missing_coverage_and_semantic_drift(fixture_tapes):
    policy, (idle, loaded) = fixture_tapes
    changed = copy.deepcopy(loaded)
    changed["decision_trace"][-1]["record_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="gameplay, record or model/world identity failed"):
        _compare(policy, idle, changed)
    changed = copy.deepcopy(loaded)
    sampled = next(index for index, sample in enumerate(changed["preparation"]) if sample is not None)
    changed["preparation"][sampled] = None
    with pytest.raises(ValueError, match="missing belief preparation timing"):
        _compare(policy, idle, changed)
    with pytest.raises(ValueError, match="slow threshold"):
        _compare(policy, idle, idle)
    with pytest.raises(ValueError, match="requested comparison"):
        _compare(policy, idle, loaded, fixture=False)
    with pytest.raises(ValueError, match="capture scopes disagree"):
        _compare(policy, idle, loaded, seed0=8)
