import asyncio
import copy
import json
import os
from pathlib import Path

import pytest

import rt5_udv_room as timing
import rt5_udv_strength as strength


def test_strength_collect_scores_both_room_modes_with_pinned_bots(monkeypatch, tmp_path):
    srv = strength.room.srv
    pair = os.environ.get("S208_RT5_PAIR")
    inputs = os.environ.get("S208_R55_INPUTS")
    if not hasattr(srv, "ASYNC_DEAL_DECLARES") or not pair or not inputs:
        pytest.skip("requires async declaration and the pinned RT5/R55 fixtures")
    sides = timing.build_sides([Path(item) for item in inputs.split(os.pathsep)],
                                       json.loads(Path(pair).read_bytes()))
    monkeypatch.setattr(srv, "DEAL_DELAY", 0)

    async def capture():
        return [row async for row in strength.collect(sides, 23, 1, tmp_path, tmp_path / "HOLD")]

    records = asyncio.run(capture())
    assert [(r["mode"], r["row"]["mirror"]) for r in records] == [
        ("sync", 0), ("sync", 1), ("async", 0), ("async", 1)]
    assert len({r["row"]["deal_key"] for r in records}) == 1
    assert all(r["row"]["names"] == {"def": sides["incumbent"].name, "ex": sides["full_w64"].name}
               for r in records)
    assert all(r["outcome"]["winner_team"] in (0, 1) and r["outcome"]["level_change"] >= 0
               for r in records)
    assert all(len(r["bury"]["cards"]) == 8 and r["plays"] for r in records)

    report = strength.summarize(records, sides, 23, 1)
    assert report["paired_delta"]["n"] == 1
    assert all(side["played_turns"] for mode in report["work"].values() for side in mode.values())
    bad = copy.deepcopy(records)
    bad[-1]["outcome"]["level_change"] += 1
    with pytest.raises(ValueError, match="engine scoring"):
        strength.summarize(bad, sides, 23, 1)
    with pytest.raises(ValueError, match="incomplete paired"):
        strength.summarize(records[:-1], sides, 23, 1)
