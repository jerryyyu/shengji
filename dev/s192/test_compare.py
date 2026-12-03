from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
import random
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from dev.s192 import compare
from shengji.ai.heuristic import HeuristicBot


class FixtureBot(HeuristicBot):
    def __init__(self, seed):
        self.sampler = SimpleNamespace(rng=random.Random(seed))

    def _bury_rng(self):
        return self.sampler.rng

    def declare_gate(self, *args, **kwargs):
        return None, False


@pytest.fixture(scope="module")
def tape():
    side = SimpleNamespace(env={}, make=FixtureBot)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(compare, "_record", lambda bot, stage, cards, admitted: (cards, stage != "declare"))
        rows = [compare._deal(dict.fromkeys(compare.ARMS, side), 8 + i, i) for i in range(2)]
    for row in rows:
        row["load5"] = [0, 2.5]
    return rows


def resume(rows):
    header = dict(deals=2, seed0=8, max_load5=3)
    stream = StringIO("".join(json.dumps(row) + "\n" for row in [header, *rows]))
    return compare._resume(stream, header)


def test_real_deal_driver_round_trips_first_and_fixed_banker(tape):
    assert resume(tape) == tape


@pytest.mark.parametrize("value", [float("nan"), float("-inf"), float("inf"), -1, 4, True, "1"])
def test_unusable_load_samples_refuse_even_in_last_row(tape, value):
    rows = deepcopy(tape)
    rows[-1]["load5"][1] = value
    with pytest.raises(ValueError, match="load5"):
        resume(rows)


@pytest.mark.parametrize("edit", ["digest", "missing", "stage", "seat", "final", "deck", "rank",
                                  "banker", "commit", "winner", "trailing", "truncated"])
def test_corrupt_completed_row_refused(tape, edit):
    row = deepcopy(tape[0])
    first, last = row["calls"][0], row["calls"][-1]
    if edit == "digest":
        last["decision_sha256"] = "invalid"
    elif edit == "missing":
        del first["decision_sha256"]
    elif edit == "commit":
        last["committed"] = []
    elif edit == "trailing":
        row["calls"].append(last)
    elif edit == "truncated":
        row["calls"].pop()
    elif edit in ("stage", "seat", "final"):
        first.update({"stage": {"stage": "play"}, "seat": {"seat": 2}, "final": {"final": True}}[edit])
    else:
        row[edit] = -1
    with pytest.raises(ValueError):
        resume([row])
