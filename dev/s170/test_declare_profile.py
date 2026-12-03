import pytest

import arms
import declare_profile as profile
from test_bd64_timing import FixtureSide, TimingFixtureBot
from test_s170 import _declare_record


class WaitingBot(TimingFixtureBot):
    def _declare_gate_name(self, rnd, seat, final, heuristic):
        if rnd.declare_options(seat):
            return "final" if final else "every"

    def declare_gate(self, rnd, seat, final=False):
        return None, bool(rnd.declare_options(seat))

    def decide_declare(self, rnd, seat, final=False):
        self.last_declare_record = _declare_record(self.unified) if rnd.declare_options(seat) else None
        return None


class WaitingSide(FixtureSide):
    def make(self, seed):
        return WaitingBot(self.name, self.unified)


@pytest.fixture
def pairs():
    names = arms.expected_names("BD")
    return list(profile.capture(123, 2, WaitingSide(names["def"]), WaitingSide(names["ex"], True)))


def test_real_deal_emits_profile_for_both_sides(pairs):
    report = profile.summarize(pairs)
    assert report["deals"] == 2
    for side in report["sides"].values():
        assert side["calls"] == 208
        assert side["timing_all"]["n"] == side["calls"]
        assert side["timing_model"]["n"] == side["model_calls"]
        assert side["model_calls_per_deal"] == side["model_calls"] / 2
        assert 0 < side["same_options_no_declaration"] <= side["consecutive_model_calls"]
        assert 0 < side["same_options_share"] <= 1
        assert side["verdict_changes"] == side["conditional_verdict_change_rate"] == 0


@pytest.mark.parametrize("bad", ["missing", "fault", "ordering", "public_declaration"])
def test_profile_refuses_incomplete_or_inconsistent_evidence(pairs, bad):
    row = pairs[0][0]
    if bad == "missing":
        row["declare_details"].pop()
    elif bad == "fault":
        row["declares"][0]["fallback_reason"] = "hard_budget"
    elif bad == "ordering":
        row["declare_details"][0]["call"] = 10
    else:
        row["declare_details"][0]["public_declares"] = 1
    with pytest.raises(ValueError):
        profile.summarize(pairs)
