from hashlib import sha256
import json

import pytest

from shengji.harvest.trajectory import mirror_seat_seeds
from shengji.train.data import deal_key

from . import tranche_teacher as tranche


def test_historical_span_pins_recipe_and_registration(tmp_path):
    start = 2675000000
    name = "r55-leg"
    span = [start, start + 65]
    inventory = tmp_path / "inventory.json"
    manifests = tmp_path / "manifests.json"
    digest = "a" * 64
    entry = dict(span=span, recipe=tranche.SPAN_RECIPE, sha256=digest)
    record = dict(seed0=start, clusters=65, rounds=130, seed_window={"span": span}, sha256=digest)

    def load():
        inventory.write_text(json.dumps({name: entry}))
        manifests.write_text(json.dumps({name: record}))
        return tranche.load_legs(inventory, sha256(inventory.read_bytes()).hexdigest(),
                                 manifests, sha256(manifests.read_bytes()).hexdigest())

    leg, = load()
    assert tuple(leg.shard_seeds(1)) == (start + 64,)
    with pytest.raises(ValueError, match="outside leg"):
        leg.shard_seeds(2)
    with pytest.raises(ValueError, match="input seal differs"):
        tranche.load_legs(inventory, "b" * 64, manifests, sha256(manifests.read_bytes()).hexdigest())
    record["round_mode"] = "sampled"
    with pytest.raises(ValueError, match="first-round recipe"):
        load()
    record["round_mode"] = None
    span[0] -= 1
    span[1] -= 1
    record["seed0"] -= 1
    with pytest.raises(ValueError, match="unregistered"):
        load()


def test_both_seat_mirrors_follow_one_historical_deal(monkeypatch):
    seed = 2675000064
    leg = tranche.Leg("r55-leg", seed - 64, seed + 1)
    expected_key = deal_key(tranche.historical_round(seed).deck)
    seen = []

    class Side:
        def make(self, seed):
            return seed

    def rows(rnd, incumbent, teacher, **kwargs):
        assert rnd.phase == "deal" and not any(rnd.hands)
        assert deal_key(rnd.deck) == expected_key
        assert teacher == incumbent == mirror_seat_seeds(seed, len(seen))
        seen.append(teacher)
        rnd.deal_next()
        return [{"fixture": teacher}]

    monkeypatch.setattr(tranche, "deal_rows", rows)
    packet = tranche.collect_shard(leg, 1, Side(), Side(), "a" * 64)
    assert seen[0] != seen[1]
    assert packet["deals"] == [
        {"seed": seed, "key": expected_key, "rows": [{"fixture": row} for row in seen], "mirror_counts": [1, 1]},
    ]


def test_leg_seal_round_trips_and_refuses_tampering(tmp_path, monkeypatch):
    seed = 2675000064
    leg = tranche.Leg("r55-leg", seed, seed + 1)
    model = "a" * 64

    class Side:
        def make(self, seed):
            return seed

    monkeypatch.setattr(tranche, "deal_rows", lambda *args, **kwargs: [{"fixture": True}])
    packet = tranche.collect_shard(leg, 0, Side(), Side(), model)
    shard = tmp_path / tranche.shard_name(0)
    incomplete = json.loads(json.dumps(packet))
    incomplete["deals"][0]["mirror_counts"].pop()
    shard.write_text(json.dumps(incomplete))
    with pytest.raises(ValueError, match="mirror coverage"):
        tranche.seal_leg(tmp_path, leg, model)
    assert not (tmp_path / "SHA256SUMS").exists()
    shard.write_text(json.dumps(packet))
    seal = tranche.seal_leg(tmp_path, leg, model)
    assert list(tranche.iter_sealed_leg(tmp_path, seal, leg, model)) == [packet]
    with pytest.raises(ValueError, match="already sealed"):
        tranche.seal_leg(tmp_path, leg, model)
    shard.write_text(json.dumps(incomplete))
    with pytest.raises(ValueError, match="differs from leg seal"):
        list(tranche.iter_sealed_leg(tmp_path, seal, leg, model))
