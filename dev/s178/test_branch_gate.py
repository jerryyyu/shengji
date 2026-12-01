from copy import deepcopy
from io import StringIO
import json
import os
from types import SimpleNamespace

import pytest

from dev.s178 import branch_gate as gate

BASE, HEAD = "a" * 40, "b" * 40
SEED = 1000


def _header(deals=150):
    return dict(schema=gate.SCHEMA, seed0=SEED, deals=deals, warmup=SEED - 1,
                host=os.uname().nodename, arms={
        "base": dict(head=BASE, release=55, compiled=True, policy="r55"),
        "head": dict(head=HEAD, release=55, compiled=True, policy="r55-lgfr"),
    })


def _deal(index, *, widths=(13, 12)):
    def call(kind, seat, *, hand=None, request=None):
        return dict(kind=kind, seat=seat, request=request, hand=hand,
                    ns=1_000_000, fallback=False, greedy_cut=False)

    calls = [call("declare", i % 4) for i in range(100)]
    calls.extend(call("final-declare", i) for i in range(4))
    calls.append(call("bury", 0, request=["D2"] * 8))
    hand = 25
    for width in widths:
        for seat, card in enumerate(("S3", "H3", "C3", "D3")):
            cards = [card] * width
            row = call("lead" if seat == 0 else "follow", seat, hand=hand, request=cards)
            calls.append(dict(row, committed=cards.copy()))
        hand -= width
    base = dict(schema="s171-census-deal-v1", seed=SEED + index, deal_key=f"deck:{index:064x}",
                winner_team=0, level_change=1, banker=0, calls=calls)
    head = deepcopy(base)
    for row in head["calls"]:
        row["ns"] = 2_000_000
    return dict(order=list(gate._arm_order(index)), arms=dict(base=base, head=head))


def _stream(header, rows=()):
    return StringIO("\n".join(map(gate._json, [header, *rows])) + "\n")


def test_gate_measures_wall_time_after_complete_alternating_identity():
    result = gate.read(_stream(_header(), (_deal(i) for i in range(150))), BASE, HEAD)
    assert result["identity"] == "IDENTICAL" and result["deals"] == 150
    assert result["play_decisions_per_arm"] == 1200
    assert result["timing"]["base"]["lead"] == dict(n=300, median_ms=1, p90_ms=1)
    assert result["timing"]["head"]["follow"] == dict(n=900, median_ms=2, p90_ms=2)
    assert result["timing"]["head"]["declare"]["n"] == 15_000
    assert gate._timing([1_000_000, 3_000_000]) == dict(n=2, median_ms=2, p90_ms=2.8)


def test_gate_refuses_a_short_deal_cohort_before_pairing():
    with pytest.raises(ValueError, match="fewer than 150"):
        gate.read(_stream(_header(deals=149)), BASE, HEAD)


def test_gate_refuses_too_few_plays_even_with_enough_deals_and_declarations():
    rows = (_deal(i, widths=(25,)) for i in range(150))
    with pytest.raises(ValueError, match="at least 1000 play decisions"):
        gate.read(_stream(_header(), rows), BASE, HEAD)


def test_gate_rejects_a_missing_tape_or_repeated_deck():
    with pytest.raises(ValueError, match="missing tape row"):
        gate.read(_stream(_header(), [_deal(0)]), BASE, HEAD)
    repeated = _deal(1)
    for arm in gate.ARMS:
        repeated["arms"][arm]["deal_key"] = _deal(0)["arms"][arm]["deal_key"]
    with pytest.raises(ValueError, match="duplicate deal key"):
        gate.read(_stream(_header(), [_deal(0), repeated]), BASE, HEAD)


@pytest.mark.parametrize(("change", "reason"), [
    ("order", "arm order did not alternate"),
    ("request", "requested moves, committed cards or round outcomes differ"),
    ("fault", "invalid clock or fault"),
    ("commit", "invalid play or commit"),
])
def test_pair_refuses_unpaired_decisions(change, reason):
    pair = _deal(0)
    play = pair["arms"]["head"]["calls"][105]
    if change == "order":
        pair["order"].reverse()
    elif change == "request":
        play["request"].append("H3")
    elif change == "fault":
        play["fallback"] = True
    elif change == "commit":
        play["committed"] = ["H3"]
    with pytest.raises(ValueError, match=reason):
        gate._pair(pair, SEED, gate.ARMS)


def test_resume_appends_only_missing_pairs(tmp_path, monkeypatch):
    header = _header(deals=2)
    original = _stream(header, [_deal(0)]).getvalue()
    tape = tmp_path / "capture.jsonl"
    tape.write_text(original)
    requested = []
    args = SimpleNamespace(out=tape, resume=True, base_source=tmp_path, source=tmp_path,
                           base_head=BASE, head=HEAD, inputs=[], deals=2,
                           warmup=SEED - 1, seed0=SEED)

    class Worker:
        def __init__(self, command, **_):
            self.arm = command[command.index("--arm") + 1]
            self.stdin = StringIO()
            self.stdout = StringIO(gate._json(header["arms"][self.arm]) + "\n")

        def __enter__(self):
            return self

        def __exit__(self, *_):
            assert self.stdin.closed

        def wait(self):
            return 0

    def request(worker, seed):
        requested.append((worker.arm, seed))
        return _deal(1)["arms"][worker.arm]

    monkeypatch.setattr(gate, "MIN_DEALS", 2)
    monkeypatch.setattr(gate.subprocess, "Popen", Worker)
    monkeypatch.setattr(gate, "_request", request)
    gate.capture(args)
    assert tape.read_text().startswith(original)
    assert json.loads(tape.read_text().splitlines()[-1]) == _deal(1)
    assert requested == [("base", SEED - 1), ("head", SEED - 1),
                         ("head", SEED + 1), ("base", SEED + 1)]
    requested.clear()
    gate.capture(args)
    assert not requested


def test_resume_keeps_malformed_tail_and_requires_same_header():
    header = _header()
    original = _stream(header, [_deal(0)]).getvalue() + '{"order":'
    tape = StringIO(original)
    with pytest.raises(ValueError, match="partial tape row"):
        gate._existing_pairs(tape, header)
    assert tape.getvalue() == original
    with pytest.raises(ValueError, match="exact saved tape header"):
        gate._existing_pairs(StringIO(original), {**header, "host": "other-host"})
