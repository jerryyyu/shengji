"""Exercise the real paired engine producer and S207 evidence reader."""
from hashlib import sha256
import json

import pytest

import bury_world_duel as trial
from test_bd64_timing import FixtureSide, TimingFixtureBot
from test_s170 import _bury_record


class BuryFixtureBot(TimingFixtureBot):
    def __init__(self, name, bury_unified, worlds):
        super().__init__(name, unified=False)
        self.bury_unified = bury_unified
        self.worlds = worlds

    def decide_bury(self, rnd, seat):
        record = _bury_record(self.bury_unified)
        rows = record["candidate_count"] * self.worlds
        record.update(model_worlds=self.worlds, model_positions=rows,
                      world_counts={"model": self.worlds}, bury_belief_fallbacks=0,
                      leaf_first_trick_fallbacks=0)
        if self.bury_unified:
            record["unified_value"]["rows"] = rows
        self.last_bury_record = record
        return rnd.hands[seat][:8]


class BuryFixtureSide(FixtureSide):
    def __init__(self, name, bury_unified=False, worlds=32):
        super().__init__(name, bury_unified)
        self.worlds = worlds

    def make(self, seed):
        return BuryFixtureBot(self.name, self.unified, self.worlds)


@pytest.fixture(params=trial.WORLDS)
def captured(tmp_path, request):
    arm = request.param
    names = trial.expected_names(arm)
    baseline = BuryFixtureSide(names["def"])
    candidate = BuryFixtureSide(names["ex"], True, trial.WORLDS[arm])
    paths = [tmp_path / f"chunk{i}.jsonl" for i in (0, 1)]
    for i, out in enumerate(paths):
        trial.capture(arm, 100, 100 + i, 1, baseline, candidate, out)
    tape = tmp_path / "sealed.jsonl"
    tape.write_bytes(b"".join(p.read_bytes() for p in paths))
    return arm, tape


def test_paired_producer_reaches_digest_pinned_reader(captured):
    arm, tape = captured
    digest = sha256(tape.read_bytes()).hexdigest()
    result = trial.summarize(trial.matched._pinned_slots(tape, digest), arm, 100, 2)
    assert result["model_worlds"] == trial.WORLDS[arm]
    assert result["deals"] == 2 and result["levels"]["n"] == 2 and result["dev_pass"] is None
    with pytest.raises(ValueError, match="SHA-256 differs"):
        trial.summarize(trial.matched._pinned_slots(tape, "0" * 64), arm, 100, 2)


@pytest.mark.parametrize("fault", ["worlds", "belief", "play", "partial", "schedule"])
def test_reader_refuses_incomplete_evidence(captured, fault):
    arm, tape = captured
    rows = [json.loads(line) for line in tape.read_text().splitlines()]
    row = rows[0]["mirrors"][0]
    if fault == "worlds":
        row["bury"]["receipt"]["work"]["sampled_model_worlds"] -= 1
    elif fault == "belief":
        row["bury"]["receipt"]["work"]["belief_fallbacks"] = 1
    elif fault == "play":
        row["plays"][0][1] = "fallback"
    elif fault == "partial":
        rows.pop()
    else:
        rows.reverse()
    with pytest.raises(ValueError):
        trial.summarize(rows, arm, 100, 2)


def test_capture_stops_before_publishing_a_defender_fallback(tmp_path, monkeypatch):
    original = trial.duel.play_deal

    def faulty(*args, **kwargs):
        mirrors = original(*args, **kwargs)
        play = next(play for play in mirrors[0]["plays"] if play[0] == "def")
        play[3] = 1
        return mirrors

    monkeypatch.setattr(trial.duel, "play_deal", faulty)
    names = trial.expected_names("B256")
    out = tmp_path / "capture.jsonl"
    with pytest.raises(ValueError, match="recorded a fallback"):
        trial.capture("B256", 100, 100, 1, BuryFixtureSide(names["def"]),
                      BuryFixtureSide(names["ex"], True, 256), out)
    assert out.read_bytes() == b""
