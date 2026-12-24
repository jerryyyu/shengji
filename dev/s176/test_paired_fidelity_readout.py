from copy import deepcopy
from hashlib import sha256
import json
from random import Random
from types import SimpleNamespace

import numpy as np
import pytest

from dev.s176 import paired_fidelity as producer, paired_fidelity_readout as reader
from shengji.ai import belief_numpy as bn
from shengji.ai.env import prepare_round
from shengji.ai.heuristic import HeuristicBot
from shengji.engine.game import Game


def produce(seed, *, cap=64, fully_known=False):
    bots = [HeuristicBot() for _ in range(4)]
    rnd = prepare_round(Game(rng=Random(seed)), bots)
    if fully_known:
        while sum(map(len, rnd.hands)) > 1:
            seat = rnd.turn
            rnd.play(seat, bots[seat].decide_play(rnd, seat))
    snapshot = bn.encode_snapshot(np.full((54, 4), 0.25))
    row = producer.compare(rnd, rnd.turn, dict(belief_seed=seed, belief_snapshot=snapshot), cap)
    return dict(row, room=f"FX{seed:02}", round=1, ply=0, log_sha256=f"{seed:064x}")


def schedule(rows):
    return dict(schema=reader.SCHEDULE_SCHEMA,
                roots=[{key: row[key] for key in reader.ROOT_FIELDS} for row in rows])


@pytest.fixture
def cohort():
    rows = [produce(11), produce(12), produce(13, cap=1)]
    return schedule(rows), rows


@pytest.mark.parametrize("replace", [False, True])
def test_read_allows_access_time_but_refuses_a_replaced_tape(cohort, tmp_path, monkeypatch, capsys, replace):
    spec, rows = cohort
    schedule_file, tape = tmp_path / "schedule.json", tmp_path / "rows.jsonl"
    schedule_file.write_text(json.dumps(spec))
    data = "".join(json.dumps(row) + "\n" for row in rows).encode()
    tape.write_bytes(data)
    args = ["--schedule", str(schedule_file), "--schedule-sha256", sha256(schedule_file.read_bytes()).hexdigest(),
            "--tape", str(tape), "--tape-sha256", sha256(data).hexdigest()]
    summarize = reader.summarize

    def during_read(*inputs):
        result = summarize(*inputs)
        if replace:
            other = tmp_path / "replacement"
            other.write_bytes(data)
            other.replace(tape)
        else:
            # A read can advance atime without a write. utime would also change ctime.
            stat = reader.Path.stat

            def accessed(path, **kwargs):
                info = stat(path, **kwargs)
                if path != tape:
                    return info
                fields = {k: getattr(info, k) for k in dir(info) if k.startswith("st_")}
                fields["st_atime"] += 1
                fields["st_atime_ns"] += 10**9
                return SimpleNamespace(**fields)

            monkeypatch.setattr(reader.Path, "stat", accessed)
        return result

    monkeypatch.setattr(reader, "summarize", during_read)
    if replace:
        with pytest.raises(ValueError, match="tape changed"):
            reader.main(args)
        assert capsys.readouterr().out == ""
    else:
        assert reader.main(args) == 0
        assert json.loads(capsys.readouterr().out)["scheduled_roots"] == 3


def test_real_producers_reach_pinned_cohort_reader(cohort, tmp_path, capsys):
    cohort_file, tape = tmp_path / "schedule.json", tmp_path / "rows.jsonl"
    spec, rows = cohort
    cohort_file.write_text(json.dumps(spec))
    tape.write_text("".join(json.dumps(row) + "\n" for row in rows))
    args = ["--schedule", str(cohort_file), "--tape", str(tape),
            "--schedule-sha256", sha256(cohort_file.read_bytes()).hexdigest(), "--tape-sha256"]
    with pytest.raises(ValueError, match="pinned input"):
        reader.main(args + ["0" * 64])
    assert capsys.readouterr().out == ""
    assert reader.main(args + [sha256(tape.read_bytes()).hexdigest()]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["scheduled_roots"] == report["scheduled_deals"] == 3
    assert report["unavailable_pairs"] == 1
    assert report["arm_worlds"]["capacity"]["short_roots"] == 1
    assert report["arm_worlds"]["capacity"]["independent"] == 129
    assert report["true_deal_noninferiority"]["status"] == "unmeasured"
    truth = report["capacity_true_deal_pre_replay"]
    assert truth["supported_roots"] == 3
    assert truth["mean_labelled_log_probability_per_supported_copy"] < 0
    paired = report["paired_tv_on_complete_roots"]
    assert paired["decisions"] == paired["deals"] == 2
    deltas = [row["faithful_minus_capacity_copy_weighted_tv"] for row in rows[:2]]
    assert paired["decision_mean"] == pytest.approx(sum(deltas) / 2)
    assert paired["ci95"] == pytest.approx(sorted(deltas))


@pytest.mark.parametrize("fault", ["missing", "duplicate", "other_deck", "changed_target", "short_with_delta",
                                    "attempts", "fake_delta", "missing_metrics", "capacity_padding"])
def test_bad_rows_refuse_before_summary(cohort, fault):
    spec, saved = cohort
    rows = deepcopy(saved)
    if fault == "missing":
        rows.pop()
    elif fault == "duplicate":
        rows[1] = rows[0]
    elif fault == "other_deck":
        rows[0]["deal_key"] = "deck:" + "0" * 64
    elif fault == "changed_target":
        rows[0]["capacity"]["metrics"]["projected_true_mass"] = 0.999
    elif fault == "short_with_delta":
        rows[2]["faithful_minus_capacity_copy_weighted_tv"] = 0.0
    elif fault == "attempts":
        rows[2]["capacity"]["attempts"] = 64
    elif fault == "missing_metrics":
        rows[0]["faithful"]["metrics"] = None
        rows[0]["faithful_minus_capacity_copy_weighted_tv"] = None
    elif fault == "capacity_padding":
        rows[0]["capacity"].update(independent=63, padding=1, draw_status="short")
        rows[0]["faithful_minus_capacity_copy_weighted_tv"] = None
    else:
        rows[0]["faithful_minus_capacity_copy_weighted_tv"] = -10.0
    with pytest.raises(ValueError):
        reader.summarize(spec, rows)


def test_repeated_deal_is_one_bootstrap_cluster():
    rows = [produce(11), produce(11)]
    rows[1]["ply"] = 1
    report = reader.summarize(schedule(rows), rows)
    assert report["scheduled_deals"] == 1 and report["scheduled_roots"] == 2
    assert report["paired_tv_on_complete_roots"] is None


@pytest.mark.parametrize("arm", reader.ARMS)
def test_invalid_delivered_world_refuses_without_reporting_an_interval(cohort, arm, tmp_path, capsys):
    _, rows = cohort
    rows[2] = produce(13)
    spec = schedule(rows)
    fault = rows[0][arm]
    fault.update(invalid=1, distinct_valid_worlds=min(fault["distinct_valid_worlds"], 63), metrics=None)
    rows[0]["faithful_minus_capacity_copy_weighted_tv"] = None
    schedule_path, tape = tmp_path / "schedule.json", tmp_path / "rows.jsonl"
    schedule_path.write_text(json.dumps(spec))
    tape.write_text("".join(json.dumps(row) + "\n" for row in rows))
    with pytest.raises(ValueError, match=f"invalid delivered worlds.*{arm}=1"):
        reader.main(["--schedule", str(schedule_path), "--tape", str(tape),
                     "--schedule-sha256", sha256(schedule_path.read_bytes()).hexdigest(),
                     "--tape-sha256", sha256(tape.read_bytes()).hexdigest()])
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("bad_value", [None, {"labelled_log_probability": -2.0}])
def test_reader_requires_the_true_deal_evidence(cohort, bad_value):
    spec, rows = cohort
    rows[0]["capacity"]["true_deal_pre_replay"] = bad_value
    with pytest.raises(ValueError, match="proposal likelihood is missing"):
        reader.summarize(spec, rows)


def test_world_identity_excludes_timing_and_binds_both_arms(cohort):
    spec, rows = cohort
    original = reader.summarize(spec, rows)["paired_worlds_sha256"]
    rows[0]["faithful"]["draw_seconds"] += 1
    assert reader.summarize(spec, rows)["paired_worlds_sha256"] == original
    for arm in ("faithful", "capacity"):
        previous = rows[0][arm]["worlds_sha256"]
        rows[0][arm]["worlds_sha256"] = "0" * 64
        assert reader.summarize(spec, rows)["paired_worlds_sha256"] != original
        rows[0][arm]["worlds_sha256"] = previous
    del rows[0]["faithful"]["worlds_sha256"]
    with pytest.raises(ValueError, match="delivered-world identity"):
        reader.summarize(spec, rows)



def test_fully_known_producer_row_counts_for_delivery_and_identity_only(cohort):
    _, rows = cohort
    known = produce(19, fully_known=True)
    assert known["capacity"]["true_deal_pre_replay"]["hidden_copies"] == 0
    for arm in reader.ARMS:
        assert known[arm]["independent"] == producer.WORLDS
        assert known[arm]["metrics"] is None
    base = reader.summarize(schedule(rows), rows)
    both = rows + [known]
    report = reader.summarize(schedule(both), both)
    assert report["fully_known_pairs"] == 1
    assert report["unavailable_pairs"] == base["unavailable_pairs"]
    assert report["paired_tv_on_complete_roots"] == base["paired_tv_on_complete_roots"]
    assert report["paired_worlds_sha256"] != base["paired_worlds_sha256"]
    for arm in reader.ARMS:
        assert report["arm_worlds"][arm]["delivered"] == base["arm_worlds"][arm]["delivered"] + producer.WORLDS

    invalid = deepcopy(known)
    invalid["faithful"]["invalid"] = 1
    with pytest.raises(ValueError, match="invalid delivered worlds"):
        reader.summarize(schedule([invalid]), [invalid])

    fake_metrics = deepcopy(known)
    fake_metrics["capacity"]["metrics"] = rows[0]["capacity"]["metrics"]
    with pytest.raises(ValueError, match="invalid delivered fidelity measurement"):
        reader.summarize(schedule([fake_metrics]), [fake_metrics])
