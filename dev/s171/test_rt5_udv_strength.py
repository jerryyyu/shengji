import asyncio
import copy
import json
import os
from pathlib import Path
import socket

import pytest
from shengji.engine import fast

import rt5_udv_room as timing
import rt5_udv_strength as strength
import rt5_udv_strength_packet as packet


def test_strength_collect_scores_both_room_modes_with_pinned_bots(monkeypatch, tmp_path):
    if not fast.is_active():
        pytest.skip("the sealed strength producer requires the compiled engine")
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


    faulted = copy.deepcopy(records)
    faulted[-1]["plays"][0]["belief_fallback"] = True
    invalid = strength.summarize(faulted, sides, 23, 1, max_play_fault_share=0)
    assert invalid["verdict"] == "DEV_INVALID"
    assert "paired_delta" not in invalid

    root = tmp_path.resolve()
    window = "udv-strength-fixture"
    monkeypatch.setattr(packet.seeds, "load", lambda _: {
        "windows": [{"name": window, "purpose": "screen", "seed0": 23, "clusters": 1, "span": [23, 24]}]
    })
    reader = Path(packet.__file__).resolve()
    plan = dict(root=str(root), host=socket.gethostname(), seed0=23, deals=1, window=window,
                reader=dict(name="codex", path=str(reader), sha256=packet._sha(reader)),
                producer_sha256=packet._sha(Path(strength.__file__)),
                room_sha256=packet._sha(Path(strength.room.__file__)),
                runtime_sha256=packet._sha(Path(srv.__file__)),
                pair_path=str(Path(pair).resolve()), pair_sha256=packet._sha(Path(pair)),
                package_dirs=inputs.split(os.pathsep), bar=dict(lb95_min=-100, max_play_fault_share=1))
    reservation = root / "reservation.json"
    reservation.write_text(json.dumps(plan))
    reservation_sha = packet._sha(reservation)

    async def replay(*_):
        for row in records:
            yield row

    monkeypatch.setattr(strength, "collect", replay)
    monkeypatch.setattr(srv, "DEAL_DELAY", 0.2)
    terminal_sha = asyncio.run(packet.capture(root, reservation_sha))
    with pytest.raises(ValueError, match="another reader"):
        packet.read(root, reservation_sha, terminal_sha, "other")
    hold = root / "READOUT.HOLD"
    hold.touch()
    with pytest.raises(ValueError, match="HOLD"):
        packet.read(root, reservation_sha, terminal_sha, "codex")
    hold.unlink()
    assert not (root / "readout").exists()
    pooled = packet.read(root, reservation_sha, terminal_sha, "codex")
    assert pooled["verdict"] == "PASS"
    assert pooled["paired_delta"] == report["paired_delta"]
    (root / "rooms.jsonl").unlink()
    assert packet.read(root, reservation_sha, terminal_sha, "codex") == pooled
