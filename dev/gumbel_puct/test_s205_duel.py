from copy import deepcopy
from hashlib import sha256

import pytest

from dev.gumbel_puct import s205_duel as packet
from dev.s198.test_role_replacements import FixtureBot, Side


@pytest.fixture(scope="module")
def tapes(tmp_path_factory):
    root = tmp_path_factory.mktemp("s205")
    baseline = Side(55, FixtureBot)
    policy = baseline.policy

    def wrap(bot, recipe):
        telemetry = dict.fromkeys(packet._TELEMETRY, 0)
        play = bot.decide_play

        def decide(rnd, seat):
            telemetry["decisions"] += 1
            telemetry["applied"] += 1
            telemetry["depth2_applied"] += int(recipe.depth2_enabled)
            return play(rnd, seat)

        bot._gumbel_totals = telemetry
        bot.decide_play = decide
        return bot

    first, second = root / "first.jsonl", root / "second.jsonl"
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(packet, "wrap_with_gumbel_puct", wrap)
        packet.capture("depth2", 1200, 1200, 1, baseline, policy, first)
        packet.capture("depth2", 1200, 1201, 1, baseline, policy, second)
        packet.capture("halving", 1200, 1200, 2, baseline, policy, root / "halving.jsonl")
        with pytest.raises(FileExistsError):
            packet.capture("depth2", 1200, 1200, 1, baseline, policy, first)
    data = first.read_bytes() + second.read_bytes()
    destination = root / "full.jsonl"
    destination.write_bytes(data)
    return destination, sha256(data).hexdigest(), policy, root / "halving.jsonl"


def test_real_paired_chunks_preserve_plan_and_feed_whole_sample_statistics(tapes):
    path, digest, policy, halving = tapes
    rows = list(packet.matched._pinned_slots(path, digest))
    assert rows[1]["mirrors"][0]["round_kind"] == "fixed_banker"
    assert rows[1]["mirrors"][0]["planned_banker"] == 1
    report = packet.summarize(iter(rows), "depth2", 1200, 2, policy)
    assert report["deals"] == 2 and report["depth2_applications"] > 0
    assert report["levels"]["mean"] == 0
    assert report["dev_pass"] is None
    hrows = list(packet.matched._pinned_slots(halving, sha256(halving.read_bytes()).hexdigest()))
    assert packet.summarize(hrows, "halving", 1200, 2, policy)["depth2_applications"] == 0
    assert [row["mirrors"][0]["deal_key"] for row in rows] == [row["mirrors"][0]["deal_key"] for row in hrows]


@pytest.mark.parametrize("fault", ["missing", "depth2", "baseline_worlds", "candidate_worlds", "cap"])
def test_faults_cannot_reach_summary(tapes, fault):
    path, digest, policy, _ = tapes
    rows = deepcopy(list(packet.matched._pinned_slots(path, digest)))
    if fault == "missing":
        rows.pop()
    elif fault == "depth2":
        rows[0]["candidate"]["depth2_errors"] = 1
    elif fault == "cap":
        rows[0]["mirrors"][0]["play_cap"] = 301
    else:
        side = "def" if fault == "baseline_worlds" else "ex"
        play = next(play for play in rows[0]["mirrors"][0]["plays"] if play[0] == side)
        play[2] = 63
    with pytest.raises(ValueError):
        packet.summarize(rows, "depth2", 1200, 2, policy)
