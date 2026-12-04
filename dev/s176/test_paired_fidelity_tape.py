from hashlib import sha256
import json
from random import Random

import numpy as np
import pytest

from dev.s176 import paired_fidelity_readout as reader, paired_fidelity_tape as producer
from shengji import releases
from shengji.ai import belief_numpy as bn
from shengji.ai.heuristic import HeuristicBot
from shengji.engine.game import Game
from shengji.engine.round import actual_play_after
from shengji.ai.env import prepare_round
from shengji.train.data import deal_key


def write(path, text):
    data = text.encode()
    path.write_bytes(data)
    return sha256(data).hexdigest()


def room_log(path, seed, cap, *, policy=None):
    bot = HeuristicBot()
    rnd = prepare_round(Game(rng=Random(seed)), [bot] * 4)
    policy = releases.load(55)["bot_name"] if policy is None else policy
    events = [dict(e="round_start", deck=rnd.deck, banker=None, trump_rank=rnd.trump_rank)]
    events += [dict(e="declare", seat=d["seat"], cards=d["cards"]) for d in rnd.declarations]
    events += [dict(e="trump", banker=rnd.banker), dict(e="bury", cards=rnd.buried)]
    roots = []
    deck = deal_key(rnd.deck)
    for ply in range(2):
        seat, previous = rnd.turn, rnd.last_trick
        rnd.play(seat, bot.decide_play(rnd, seat))
        decision = dict(belief_seed=seed + ply, belief_snapshot=bn.encode_snapshot(np.full((54, 4), .25)),
                        policy=policy)
        events.append(dict(e="play", seat=seat, cards=actual_play_after(rnd, seat, previous), bot=True,
                           decision=decision))
        roots.append(dict(room=path.stem, round=1, ply=ply, deal_key=deck, capacity_max_attempts=cap))
    digest = write(path, "".join(json.dumps(dict(room=path.stem, round=1, **event)) + "\n"
                                 for event in events))
    return [dict(root, log_sha256=digest) for root in roots]


def make_schedule(path, roots):
    return write(path, json.dumps(dict(schema=reader.SCHEDULE_SCHEMA, roots=roots)))


def test_shards_feed_the_real_reader_and_keep_short_roots(tmp_path, capsys):
    roots = room_log(tmp_path / "FX11.jsonl", 11, 64)
    roots += room_log(tmp_path / "FX12.jsonl", 12, 64)[:1]
    roots += room_log(tmp_path / "FX13.jsonl", 13, 1)[:1]
    # An out-of-order ply verifies the producer follows the pinned order, not the room iterator.
    roots[:2] = reversed(roots[:2])
    spec, first, second, full = [tmp_path / name for name in ("schedule.json", "a.jsonl", "b.jsonl", "full.jsonl")]
    digest = make_schedule(spec, roots)
    inputs = ["--schedule", str(spec), "--schedule-sha256", digest]
    assert producer.main([*inputs, "--log-dir", str(tmp_path), "--output", str(first), "--count", "2"]) == 0
    assert producer.main([*inputs, "--log-dir", str(tmp_path), "--output", str(second), "--start", "2"]) == 0
    one, two = first.read_bytes(), second.read_bytes()
    with pytest.raises(FileExistsError):
        producer.run(spec, digest, tmp_path, first, count=2)
    assert first.read_bytes() == one
    with pytest.raises(ValueError):
        reader.main([*inputs, "--tape", str(first), "--tape-sha256", sha256(one).hexdigest()])
    assert capsys.readouterr().out == ""
    full.write_bytes(one + two)
    assert reader.main([*inputs, "--tape", str(full), "--tape-sha256", sha256(one + two).hexdigest()]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["scheduled_roots"] == 4 and report["scheduled_deals"] == 3
    assert report["unavailable_pairs"] == 1
    assert report["paired_tv_on_complete_roots"]["decisions"] == 3
    assert report["arm_worlds"]["capacity"]["independent"] == 193


@pytest.mark.parametrize(("fault", "error"), [
    ("digest", "SHA-256 differs"),
    ("absent", "scheduled roots absent"),
    ("deck", "scheduled deck differs"),
    ("policy", "not the served R55 policy"),
    ("room_conflict", "multiple snapshot digests"),
])
def test_refuses_wrong_binding_before_sampling(tmp_path, monkeypatch, fault, error):
    roots = room_log(tmp_path / "FX11.jsonl", 11, 64, policy="other" if fault == "policy" else None)
    if fault == "room_conflict":
        roots[1]["log_sha256"] = "0" * 64
    else:
        roots = roots[:1]
        if fault == "digest":
            roots[0]["log_sha256"] = "0" * 64
        if fault == "absent":
            roots[0]["ply"] = 99
        if fault == "deck":
            roots[0]["deal_key"] = "deck:" + "0" * 64

    def unexpected(*args):
        pytest.fail("an unbound root reached the samplers")

    monkeypatch.setattr(producer, "compare", unexpected)
    spec, output = tmp_path / "schedule.json", tmp_path / "out.jsonl"
    digest = make_schedule(spec, roots)
    with pytest.raises(ValueError, match=error):
        producer.run(spec, digest, tmp_path, output)
    assert not output.exists() or not output.read_bytes()


def test_native_faithful_cli_uses_kernel_or_refuses_before_claim(tmp_path, monkeypatch):
    from shengji.train import pv_native

    roots = room_log(tmp_path / "FX11.jsonl", 11, 64)
    spec = tmp_path / "schedule.json"
    digest = make_schedule(spec, roots)
    args = ["--schedule", str(spec), "--schedule-sha256", digest, "--log-dir", str(tmp_path)]
    native = tmp_path / "native.jsonl"
    if not pv_native.HAVE_NATIVE:
        with pytest.raises(ValueError, match="kernel is unavailable"):
            producer.main([*args, "--output", str(native), "--faithful-native"])
        assert not native.exists()
        return

    draws = 0
    kernel = pv_native.belief_sample_worlds

    def count_native(*args):
        nonlocal draws
        result = kernel(*args)
        assert result is not None
        draws += 1
        return result

    monkeypatch.setattr(pv_native, "belief_sample_worlds", count_native)
    reference = tmp_path / "reference.jsonl"
    producer.main([*args, "--output", str(reference)])
    assert draws == 0
    producer.main([*args, "--output", str(native), "--faithful-native"])
    assert draws > 0

    def summary(path):
        return reader.summarize(reader.read_schedule(spec, digest),
                                map(json.loads, path.read_text().splitlines()))

    ref_result, native_result = summary(reference), summary(native)
    assert ref_result["faithful_native"] is False
    assert native_result["faithful_native"] is True
    assert ref_result["paired_worlds_sha256"] == native_result["paired_worlds_sha256"]
    rows = [*map(json.loads, native.read_text().splitlines())]
    rows[1]["faithful_native"] = False
    with pytest.raises(ValueError, match="mixed faithful kernel"):
        reader.summarize(reader.read_schedule(spec, digest), rows)
