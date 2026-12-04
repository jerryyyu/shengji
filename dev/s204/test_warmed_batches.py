import copy
import sys

import pytest

from dev.s204.warmed_batches import analyze, trace_batches
from shengji.ai.unified_readout_numpy import load_unified_readout_numpy
from shengji.engine import fast
from shengji.train import pv_tree_search as search, unified_slots as us
from tests import test_unified_serving as unified
from tests.test_pv_encode_batch_fast import lgf_bot


def test_warmed_probe_keeps_the_real_fast_finish_and_separates_trace_time(tmp_path, monkeypatch):
    if not fast.is_active():
        pytest.skip("the projected reply path requires the compiled engine")
    model = load_unified_readout_numpy(*unified._random_pair(tmp_path)["unified"])
    (clone, _, _), _ = unified._multi_reply_fixture(1, 2)
    monkeypatch.setattr(search, "greedy_reply_ply", us.readout_reply_ply(search.greedy_reply_ply))

    def finish():
        copies = [copy.deepcopy(clone, {id(clone.ordering): clone.ordering}) for _ in range(2)]
        bot = lgf_bot(7, True, 5)
        bot.unified_fast = True
        bot.batch_size = 3
        us.install_value_readout(bot, model)
        us.install_reply_readout(bot, model)
        bot.unified_frame = frame = us.LeafFrame(bot, clone, clone.trick.leader)
        frame.pos = 0
        stats = search.greedy_finish_current_trick(
            bot, copies, frame.tricks + 1, None, 3, 7, fast_clone=True)
        return [state.history[-1] for state in copies], stats

    actual, batches = trace_batches(finish)
    assert actual == finish()
    assert batches["greedy_finish.projected_items"]
    assert batches["greedy_finish.ahead_leaves"]
    assert batches["greedy_finish.ahead_value_forward"]
    assert batches["greedy_finish.direct_reply_forward"]
    assert not any(name.startswith("other_play") for name in batches)
    plays = actual[0][0].plays
    cards = plays[1].cards
    recorded = dict(played=cards, admitted=[cards])
    steps = iter([9., 1., 3., 2., 8.])

    def replay():
        assert finish() == actual
        return cards, dict(recorded, work_complete=True, worlds=64, seconds=next(steps)), [], {
            "snapshot_match": True,
        }

    report = analyze(replay, recorded)
    assert report["warm_seconds"] == [1, 3, 2]
    assert report["warm_median_seconds"] == 2
    assert report["batches"] == batches


@pytest.mark.parametrize("fault", ["worlds", "snapshot", "drift"])
def test_incomplete_or_changed_execution_refuses_before_returning_a_report(fault):
    cards = ["S8"]
    n = 0
    recorded = dict(played=cards, admitted=[cards])

    def replay():
        nonlocal n
        n += 1
        record = dict(recorded, work_complete=True, worlds=64, seconds=1, value_means=[0.5])
        if n == 2 and fault == "worlds":
            record["worlds"] = 63
        if n == 2 and fault == "drift":
            record["value_means"] = [0.6]
        return cards, record, [], {"snapshot_match": n != 2 or fault != "snapshot"}

    with pytest.raises(ValueError, match="changed"):
        analyze(replay, recorded)
    assert sys.getprofile() is None


def test_trace_releases_profiler_on_error():
    def fail():
        raise RuntimeError("fixture error")

    with pytest.raises(RuntimeError, match="fixture error"):
        trace_batches(fail)
    assert sys.getprofile() is None
