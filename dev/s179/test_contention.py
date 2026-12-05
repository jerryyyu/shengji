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


def test_measured_producer_and_reader_bind_each_deal_to_load(fixture_tapes, monkeypatch, tmp_path):
    from types import SimpleNamespace

    from shengji.train.pv_search_policy import PVSearchBot
    from dev.s179 import load_witness
    from dev.s179.test_load_witness import load_scope, load_window

    _, tapes = fixture_tapes
    monkeypatch.setattr(contention, "MIN_DEALS", 1)
    monkeypatch.setattr(contention.off_identity, "_source", lambda source, head: None)
    monkeypatch.setattr(contention, "capture_modules",
                        lambda source: (census, SimpleNamespace(PVSearchBot=PVSearchBot)))
    monkeypatch.setattr(load_witness, "describe", lambda host, arm, pids, token: load_scope(arm))
    models = Path(os.environ["S179_TEST_PACKAGE_DIR"])
    paths = [tmp_path / f"{arm}.jsonl" for arm in contention.ARMS]
    for index, (arm, path, tape) in enumerate(zip(contention.ARMS, paths, tapes, strict=True)):
        monkeypatch.setattr(contention, "capture_deal", lambda *args, **kwargs: copy.deepcopy(tape))
        window = load_window(arm, 100 + index * 20)
        if arm == "loaded":
            window["after"]["workers"][0]["runnable"] = False
        samples = iter(window.values())
        monkeypatch.setattr(load_witness, "sample", lambda scope: next(samples))
        scope = load_scope(arm)
        contention.record(path, tmp_path, HEAD, arm, 7, 1, (models,), host="mini",
                          worker_pids=scope["worker_pids"], worker_token=scope["worker_token"])

    def compare(loaded_rows, host="mini"):
        with paths[0].open() as idle:
            return contention.compare(idle, io.StringIO(loaded_rows), HEAD, host=host)

    report = compare(paths[1].read_text())
    assert report["verdict"] == "IDENTICAL" and not report["fixture"]
    assert report["host_load"]["idle"]["workers"] == 0
    assert report["host_load"]["loaded"]["workers"] == 4
    assert report["host_load"]["loaded"]["load1_min"] == 3
    assert report["host_load"]["loaded"]["load5_min"] == 2
    assert len(report["host_load"]["loaded"]["windows_sha256"]) == 64
    with pytest.raises(ValueError, match="wrong host"):
        compare(paths[1].read_text(), host="other-host")
    header, row = map(json.loads, paths[1].read_text().splitlines())

    def render():
        return json.dumps(header) + "\n" + json.dumps(row) + "\n"

    row["load"]["before"]["monotonic_ns"] = 105
    with pytest.raises(ValueError, match="capture windows overlap"):
        compare(render())
    del row["load"]
    with pytest.raises(ValueError, match="missing its host load window"):
        compare(render())
    del header["load"]
    with pytest.raises(ValueError, match="missing or wrong host load scope"):
        compare(render())
