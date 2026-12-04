import copy
from hashlib import sha256
import json
import random
import shutil
from types import SimpleNamespace

import pytest

import arms
import bd64_timing as timing
from shengji.ai.heuristic import HeuristicBot

from test_s170 import _bury_record, _declare_record


class TimingFixtureBot(HeuristicBot):
    value_declare_worlds = 64

    def __init__(self, name, unified):
        super().__init__()
        self.policy_name = name
        self.unified = unified
        self.last_declare_record = None

    def declare_gate(self, rnd, seat, final=False):
        return None, final

    def decide_declare(self, rnd, seat, final=False):
        self.last_declare_record = _declare_record(self.unified) if final else None
        return None

    def decide_bury(self, rnd, seat):
        self.last_bury_record = _bury_record(self.unified)
        return rnd.hands[seat][:8]

    def decide_play(self, rnd, seat):
        self.last_decision_record = dict(worlds=64, belief_fallback=False)
        return super().decide_play(rnd, seat)


class FixtureSide:
    env = {}

    def __init__(self, name, unified=False):
        self.name = name
        self.unified = unified

    def make(self, seed):
        return TimingFixtureBot(self.name, self.unified)


@pytest.fixture
def tape(tmp_path):
    names = arms.expected_names("BD")
    return list(timing.collect(100, 2, FixtureSide(names["def"]), FixtureSide(names["ex"], True),
                               tmp_path / "HOLD"))


def test_real_round_producer_reaches_timing_reader(tape):
    assert [(r["seed"], r["arm"]) for r in tape] == [(100, "R55"), (100, "BD"), (101, "BD"), (101, "R55")]
    report = timing.summarize(tape, 100, 2)
    assert report["deals"] == 2
    for arm in timing.ARMS:
        assert report["timing"][arm]["declare"]["n"] == 8
        assert report["timing"][arm]["bury"]["n"] >= 1
        assert report["timing"][arm]["play"]["n"] >= 12


@pytest.mark.parametrize("fault", ["schedule", "deck", "worlds", "declare", "play_seconds", "short"])
def test_bad_tape_yields_no_timing_summary(tape, fault):
    row = tape[1]["mirrors"][0]
    if fault == "schedule":
        tape.reverse()
    elif fault == "deck":
        row["deal_key"] = "deck:" + "0" * 64
    elif fault == "worlds":
        row["plays"][0][2] = 63
    elif fault == "declare":
        row["declares"].pop()
    elif fault == "play_seconds":
        next(p for p in row["plays"] if p[0] == "ex")[4] = float("nan")
    else:
        tape.pop()
    with pytest.raises(ValueError):
        timing.summarize(tape, 100, 2)


def test_timing_bar_boundary(tape):
    def set_admitted_seconds(records, seconds):
        for row in records:
            if row["arm"] == "BD":
                for mirror in row["mirrors"]:
                    for decision in mirror["declares"]:
                        decision["seconds"] = seconds
    set_admitted_seconds(tape, timing.P99_LIMIT_SECONDS)
    assert timing.summarize(tape, 100, 2)["bd_declare_bury_within_limit"]
    slower = copy.deepcopy(tape)
    set_admitted_seconds(slower, timing.P99_LIMIT_SECONDS + 0.0001)
    assert not timing.summarize(slower, 100, 2)["bd_declare_bury_within_limit"]

def test_read_command_requires_exact_tape_and_honors_hold(tape, tmp_path, capsys):
    raw = "".join(json.dumps(row) + "\n" for row in tape).encode()
    path = tmp_path / "tape.jsonl"
    path.write_bytes(raw)
    hold = tmp_path / "HOLD"
    args = ["read", "--seed0", "100", "--deals", "2", "--tape", str(path), "--hold", str(hold),
            "--tape-sha256"]
    assert timing.main(args + [sha256(raw).hexdigest()]) == 0
    assert json.loads(capsys.readouterr().out)["deals"] == 2
    with pytest.raises(ValueError, match="reviewed digest"):
        timing.main(args + ["0" * 64])
    hold.touch()
    with pytest.raises(SystemExit):
        timing.main(args + [sha256(raw).hexdigest()])


def test_bury_deadline_is_a_fallback_without_a_completed_ballot(tmp_path):
    from shengji.train.cwv_bury_policy import BuryBudgetExceeded, CWVBuryMixin

    class ExpiringBot(CWVBuryMixin, TimingFixtureBot):
        bury_arm = "value"
        bury_serving_budget_seconds = 3

        def _decide_bury(self, *args, **kwargs):
            raise BuryBudgetExceeded("fixture deadline")

        def decide_bury(self, rnd, seat):
            # The served wrapper adds the attempted model ID even on fallback.
            cards = super().decide_bury(rnd, seat)
            self.last_bury_record["model_ids"] = {"value": "f4f4127e"}
            return cards

    class ExpiringSide(FixtureSide):
        def make(self, seed):
            bot = ExpiringBot(self.name, self.unified)
            bot.rng = random.Random(seed)
            return bot

    names = arms.expected_names("BD")
    rows = list(timing.collect(100, 1, ExpiringSide(names["def"]),
                               FixtureSide(names["ex"], True), tmp_path / "HOLD"))
    for mirror in rows[0]["mirrors"]:
        bury = mirror["bury"]
        assert bury["fallback_reason"] == "budget"
        assert bury["receipt"] == dict(stage="bury", model="f4f4127e", expected_rows=None,
                                       fallback="budget", value=None)
    with pytest.raises(ValueError, match="timing evidence invalid"):
        timing.summarize(rows, 100, 1)


@pytest.mark.parametrize("status", ["validated", "validation_failed", "collect_failed"])
def test_guest_keeps_resources_even_without_a_result(tape, tmp_path, monkeypatch, status):
    import bd64_fly_guest as guest

    releases = tmp_path / "server" / "releases"
    releases.mkdir(parents=True)
    shutil.copyfile(guest.releases.manifest_path(55), releases / "r55.json")
    monkeypatch.setattr(guest, "root", tmp_path)
    monkeypatch.setattr(guest, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setenv("FLY_APP_NAME", guest.APP)
    monkeypatch.setenv("FLY_MACHINE_ID", "fixture-machine")
    monkeypatch.setattr(guest.fast, "is_active", lambda: True)
    monkeypatch.setattr(guest.belief_numpy, "_native_erf", object())
    monkeypatch.setattr(guest.releases, "RELEASES_DIR", guest.releases.RELEASES_DIR)
    monkeypatch.setattr(guest.served_config, "FLY_TOML", guest.served_config.FLY_TOML)
    monkeypatch.setattr(guest.seeds, "load", lambda path: [])
    monkeypatch.setattr(guest.seeds, "find",
                        lambda registry, window: dict(purpose="screen", seed0=100, clusters=2))
    monkeypatch.setitem(guest.WINDOWS, "rehearsal", ("fixture", 100, 2))

    def collect(args):
        rows = tape if status == "validated" else tape[:-1]
        (tmp_path / "tape.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
        if status == "collect_failed":
            raise ValueError("producer refused")

    monkeypatch.setattr(timing, "main", collect)
    result_path = tmp_path / "result.json"
    if status == "validated":
        assert guest.main("rehearsal") == 0
        assert json.loads(result_path.read_bytes())["deals"] == 2
    else:
        with pytest.raises(ValueError, match="producer refused|timing evidence invalid"):
            guest.main("rehearsal")
        assert not result_path.exists()
    report = json.loads((tmp_path / "resources.json").read_bytes())
    assert report["status"] == status
    assert report["tape_bytes"] == (tmp_path / "tape.jsonl").stat().st_size
    assert report["max_rss_kib"] > 0
    assert report["wall_seconds"] > 0
    assert report["free_after_bytes"] > 0


def test_paced_producer_and_reader_require_the_same_cadence(tmp_path, monkeypatch):
    names = arms.expected_names("BD")
    slept = []
    monkeypatch.setattr(timing.time, "sleep", slept.append)
    rows = list(timing.collect(100, 2, FixtureSide(names["def"]), FixtureSide(names["ex"], True),
                               tmp_path / "HOLD", human_turn_seconds=0.5))
    assert slept and set(slept) == {0.5}
    assert [row["pacing"] for row in rows] == [
        dict(seat=seat, human_turn_seconds=0.5) for seat in (0, 0, 1, 1)
    ]
    report = timing.summarize(rows, 100, 2, human_turn_seconds=0.5)
    assert report["human_turn_seconds"] == 0.5
    with pytest.raises(ValueError, match="reviewed cadence"):
        timing.summarize(rows, 100, 2, human_turn_seconds=1)
    with pytest.raises(ValueError, match="reviewed cadence"):
        timing.summarize(rows, 100, 2)


def test_pace_refuses_a_hold_during_the_human_turn(tmp_path, monkeypatch):
    hold = tmp_path / "HOLD"
    names = arms.expected_names("BD")
    monkeypatch.setattr(timing.time, "sleep", lambda seconds: hold.touch())
    with pytest.raises(ValueError, match="HOLD before play"):
        list(timing.collect(100, 1, FixtureSide(names["def"]), FixtureSide(names["ex"], True),
                            hold, human_turn_seconds=3))


def test_rt5_paced_rounds_bind_only_unified_bury(tmp_path, monkeypatch):
    candidate_sha = "a" * 64

    class Rt5BuryFixture(TimingFixtureBot):
        def decide_declare(self, rnd, seat, final=False):
            self.last_declare_record = _declare_record(False) if final else None
            return None

        def decide_bury(self, rnd, seat):
            cards = super().decide_bury(rnd, seat)
            record = self.last_bury_record
            record["model_ids"]["value"] = candidate_sha[:8]
            record["unified_value"]["package"] = candidate_sha[:8]
            return cards

    class Rt5Side(FixtureSide):
        def make(self, seed):
            return Rt5BuryFixture(self.name, unified=True)

    paced = []
    monkeypatch.setattr(timing.time, "sleep", paced.append)
    envs = ({"SHENGJI_BOT": "fixture-r55"},
            {"SHENGJI_BOT": "fixture-a-ubv", "SHENGJI_PV_UNIFIED_SHA256": candidate_sha})
    rows = list(timing.collect(100, 2, FixtureSide("fixture-r55"), Rt5Side("fixture-a-ubv"),
                               tmp_path / "HOLD", human_turn_seconds=0.1, rt5=True))
    assert [(r["arm"], r["pacing"]["seat"]) for r in rows] == [
        ("R55", 0), ("A-ubv", 0), ("A-ubv", 1), ("R55", 1)]
    assert paced and set(paced) == {0.1}
    result = timing.summarize(rows, 100, 2, human_turn_seconds=0.1, rt5_env=envs)
    assert set(result["timing"]) == {"A-ubv", "R55"}
    assert result["timing"]["A-ubv"]["declare"]["n"] > 0
    assert result["candidate_bury_within_budget"]
    with pytest.raises(ValueError, match="invalid"):
        wrong = (envs[0], dict(envs[1], SHENGJI_PV_UNIFIED_SHA256="b" * 64))
        timing.summarize(rows, 100, 2, human_turn_seconds=0.1, rt5_env=wrong)


def test_timing_shard_preserves_the_full_round_and_pacing_schedule(tmp_path, monkeypatch, capsys):
    names = arms.expected_names("BD")
    sides = FixtureSide(names["def"]), FixtureSide(names["ex"], True)
    monkeypatch.setattr(timing.time, "sleep", lambda _: None)
    active_paces = []
    pace_turn = timing._pace_human_turn

    def observe_pace(hold, human_seat, seconds, seat):
        active_paces.append(human_seat)
        pace_turn(hold, human_seat, seconds, seat)

    monkeypatch.setattr(timing, "_pace_human_turn", observe_pace)
    options = {"human_turn_seconds": 0.5}
    first = list(timing.collect(100, 4, *sides, tmp_path / "HOLD", count=1, **options))
    assert set(active_paces) == {0}
    active_paces.clear()
    rest = list(timing.collect(100, 4, *sides, tmp_path / "HOLD", start=1, count=3, **options))

    assert [(row["seed"], row["arm"], row["pacing"]["seat"]) for row in rest] == [
        (101, "BD", 1), (101, "R55", 1), (102, "R55", 2), (102, "BD", 2), (103, "BD", 3), (103, "R55", 3),
    ]
    expected_paces = [row["pacing"]["seat"] for row in rest
                      for mirror in row["mirrors"] for _ in mirror["plays"]]
    assert active_paces == expected_paces
    for shard, duration in ((first, 0.05), (rest, 0.01)):
        for row in shard:
            for mirror in row["mirrors"]:
                for play in mirror["plays"]:
                    play[4] = duration

    assert rest[0]["mirrors"][0]["planned_banker"] == 1
    part = timing.summarize(rest, 100, 4, start=1, count=3, **options)
    assert part["shard"] == dict(start_index=1, reservation_seed0=100, reservation_deals=4)
    tape_path = tmp_path / "part.jsonl"
    body = "".join(json.dumps(row) + "\n" for row in rest).encode()
    tape_path.write_bytes(body)
    assert timing.main(["read", "--seed0", "100", "--deals", "4", "--start-index", "1", "--count", "3",
                        "--human-turn-seconds", "0.5", "--tape", str(tape_path),
                        "--hold", str(tmp_path / "HOLD"), "--tape-sha256", sha256(body).hexdigest()]) == 0
    assert json.loads(capsys.readouterr().out) == part
    pooled = timing.summarize(first + rest, 100, 4, **options)
    initial = timing.summarize(first, 100, 4, count=1, **options)
    assert pooled["deals"] == 4
    for arm in timing.ARMS:
        values = [play[4] for row in first + rest if row["arm"] == arm
                  for mirror in row["mirrors"] for play in mirror["plays"] if play[0] == "ex"]
        expected = timing.readout.latency(values)
        assert pooled["timing"][arm]["play"] == expected
        first_median = initial["timing"][arm]["play"]["median"]
        rest_median = part["timing"][arm]["play"]["median"]
        assert expected["median"] != (first_median + rest_median) / 2
    for bad, match in ((rest, "alternating schedule"), (first + rest[:-1], "timing evidence invalid"),
                       (first + rest[:2] + rest, "alternating schedule")):
        with pytest.raises(ValueError, match=match):
            timing.summarize(bad, 100, 4, **options)
    with pytest.raises(ValueError, match="inside the reserved deals"):
        list(timing.collect(100, 4, *sides, tmp_path / "HOLD", start=2, count=3, **options))
