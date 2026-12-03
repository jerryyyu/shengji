import copy
from hashlib import sha256
import json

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
