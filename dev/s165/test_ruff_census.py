from hashlib import sha256
import json

import pytest

from shengji import releases
from shengji.ai.heuristic import HeuristicBot

from dev.s165.r55_ballot_witness import position
from dev.s165.ruff_census import count_snapshot


def test_census_tracks_trick_shapes_and_verified_r55_anchor_opportunity(tmp_path):
    rnd, ruff = position()
    name = releases.load(55)["bot_name"]
    rows = [
        dict(e="round_start", trump_rank="2", banker=0, deck=rnd.deck),
        dict(e="declare", seat=3, cards=["H2", "H2"]),
        dict(e="trump", banker=0, rank="2", suit="H"),
        dict(e="bury", seat=0, cards=rnd.buried),
    ]

    def log_trick(plays):
        rows.extend(dict(e="play", bot=False, **play) for play in plays)
        rows.append(dict(e="trick", plays=plays))

    def card_plays(trick):
        return [dict(seat=play.seat, cards=play.cards) for play in trick.plays]

    log_trick(card_plays(rnd.last_trick))
    plays = card_plays(rnd.trick)
    baseline = HeuristicBot().decide_play(rnd, 3)
    assert sorted(baseline) != ruff
    plays.append(dict(seat=3, cards=baseline))
    log_trick(plays)
    rows[-2].update(bot=True, decision=dict(policy=name, admitted=[baseline], legal_complete=False))
    room = tmp_path / "fixture.jsonl"
    raw = "".join(json.dumps(dict(round=1, **row)) + "\n" for row in rows).encode()
    room.write_bytes(raw)
    manifest = tmp_path / "fly.sha256"
    manifest.write_text(f"{sha256(raw).hexdigest()}  {room.name}\n")

    report = count_snapshot(manifest, tmp_path)
    assert report["counts"] == dict(files=1, rounds_with_aligned_plays=1, completed_rounds=0,
                                    completed_tricks=2, candidate_rounds=1)
    assert report["all"]["leads"] == 2 and report["all"]["follows"] == 6
    assert report["all"]["mixed_tractor_leads"] == report["all"]["unequal_tractor_leads"] == 1
    r55 = report["by_policy"]["R55"]
    assert r55["follows"] == r55["mixed_tractor_follows"] == 1
    assert r55["exact_anchor_replacements"] == r55["replacements_on_logged_nonwinning_play"] == 1
    assert r55["missing_winners_on_capped_enumeration"] == 1
    room.write_bytes(raw + b"\n")
    with pytest.raises(ValueError, match="checksum"):
        count_snapshot(manifest, tmp_path)
