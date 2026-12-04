import asyncio
import json
from hashlib import sha256
from pathlib import Path

import pytest

import rt5_udv_cohort as cohort
from fly_declare_admission import GUEST


def seal_json(path, value):
    raw = json.dumps(value).encode()
    path.write_bytes(raw)
    return sha256(raw).hexdigest()


def make_cohort(root, pair_path, records, *, seed0=5, mode="serial"):
    root.mkdir()
    reader_path = Path(cohort.__file__).resolve()
    producer_path = Path(cohort.room.__file__).resolve()
    image = "sha256:" + "e" * 64
    plan = dict(app="isolated-timing", image=image, mode=mode, seed0=seed0, count=len(records),
                reader=dict(name="codex", path=str(reader_path),
                            sha256=sha256(reader_path.read_bytes()).hexdigest()),
                pair_sha256=sha256(pair_path.read_bytes()).hexdigest(),
                producer_sha256=sha256(producer_path.read_bytes()).hexdigest(), shards=[])
    for start, rows in enumerate(records):
        machine = f"{start + 1:04x}"
        shard = root / machine
        shard.mkdir()
        inventory = [dict(id=machine, state="started", region="ewr", image_ref=dict(digest=image),
                          config=dict(guest=dict(GUEST), auto_destroy=True, restart={"policy": "no"},
                                      init={"cmd": ["/bin/sleep", "3600"]}))]
        inventory_sha = seal_json(shard / "inventory.json", inventory)

        async def stream():
            for row in rows:
                yield row

        receipt = shard / "receipt.json"
        asyncio.run(cohort.room.capture_shard(stream(), shard / "tape.jsonl", shard / "HOLD",
                                              app=plan["app"], machine=machine, mode=mode, seed0=seed0,
                                              start=start, count=1, seal=receipt))
        plan["shards"].append(dict(machine=machine, start=start, count=1, inventory_sha256=inventory_sha,
                                   receipt_sha256=sha256(receipt.read_bytes()).hexdigest()))
    return plan


@pytest.fixture
def cohort_inputs(tmp_path):
    pair = tmp_path / "pair.json"
    pair.write_text("{}")
    root = tmp_path / "cohort"
    records = [[dict(seed=seed) for _ in range(6)] for seed in (5, 6)]
    return root, pair, make_cohort(root, pair, records)


def test_checks_readout_hold_and_all_shard_identity_before_claim(cohort_inputs):
    root, pair, plan = cohort_inputs
    path = root / "plan.json"
    plan["shards"][1]["receipt_sha256"] = "c" * 64
    digest = seal_json(path, plan)
    (root / "READOUT.HOLD").touch()
    with pytest.raises(ValueError, match="HOLD"):
        cohort.read_once(root, path, digest, reader="codex", inputs=[], pair_path=pair)
    (root / "READOUT.HOLD").unlink()
    with pytest.raises(ValueError, match="wrong reader"):
        cohort.read_once(root, path, digest, reader="other", inputs=[], pair_path=pair)
    with pytest.raises(ValueError, match="seal differs"):
        cohort.read_once(root, path, digest, reader="codex", inputs=[], pair_path=pair)
    assert not (root / "readout").exists()


def test_rejects_seed_outside_producing_shard_even_with_a_valid_tape_seal(cohort_inputs, monkeypatch):
    root, pair, plan = cohort_inputs
    wrong = root / "0002"
    raw = (json.dumps({"seed": 5}) + "\n").encode() * 6
    (wrong / "tape.jsonl").write_bytes(raw)
    receipt = json.loads((wrong / "receipt.json").read_bytes())
    receipt.update(sha256=sha256(raw).hexdigest(), bytes=len(raw))
    plan["shards"][1]["receipt_sha256"] = seal_json(wrong / "receipt.json", receipt)
    path = root / "plan.json"
    digest = seal_json(path, plan)
    monkeypatch.setattr(cohort.room, "build_sides", lambda *_: {})
    monkeypatch.setattr(cohort.room, "summarize", lambda records, *_: list(records))
    with pytest.raises(ValueError, match="outside its producing Fly shard"):
        cohort.read_once(root, path, digest, reader="codex", inputs=[], pair_path=pair)
    assert (root / "readout" / "refusal.json").is_file()
    assert not (root / "readout" / "result.json").exists()
