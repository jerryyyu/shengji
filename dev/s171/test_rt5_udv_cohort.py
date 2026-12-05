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


def seal_terminal(root, plan, shard):
    terminal = " ".join([plan["launcher_id"], plan["bundle_sha256"], plan["image"],
                         shard["inventory_sha256"], shard["machine"], plan["window"], str(plan["seed0"]),
                         str(shard["start"]), str(shard["count"]), plan["mode"], shard["receipt_sha256"],
                         "rc=0"]) + "\n"
    (root / shard["machine"] / "producer.done").write_text(terminal)
    shard["terminal_sha256"] = sha256(terminal.encode()).hexdigest()


def make_cohort(root, pair_path, records, *, seed0=5, mode="serial"):
    root.mkdir()
    reader_path = Path(cohort.__file__).resolve()
    producer_path = Path(cohort.room.__file__).resolve()
    image = "sha256:" + "e" * 64
    plan = dict(app="isolated-timing", image=image, mode=mode, seed0=seed0, count=len(records),
                launcher_id="b" * 64, bundle_sha256="c" * 64, window="fixture-udv",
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
        seal_terminal(root, plan, plan["shards"][-1])
    return plan


def register_fixture(monkeypatch, plan):
    lo = plan["seed0"]
    count = plan["count"]
    monkeypatch.setattr(cohort.room.seeds, "load", lambda: {
        "windows": [{"name": plan["window"], "purpose": "screen", "seed0": lo,
                     "clusters": count, "span": [lo, lo + count]}]})
    cohort.room.require_registered_span(plan["window"], lo, 0, count)
    with pytest.raises(ValueError, match="registered screen window"):
        cohort.room.require_registered_span(plan["window"], lo, count, 1)


@pytest.fixture
def cohort_inputs(tmp_path, monkeypatch):
    pair = tmp_path / "pair.json"
    pair.write_text("{}")
    root = tmp_path / "cohort"
    records = [[dict(seed=seed) for _ in range(6)] for seed in (5, 6)]
    plan = make_cohort(root, pair, records)
    register_fixture(monkeypatch, plan)
    return root, pair, plan


def test_checks_readout_hold_and_all_shard_identity_before_claim(cohort_inputs):
    root, pair, plan = cohort_inputs
    path = root / "plan.json"
    plan["shards"][1]["receipt_sha256"] = "c" * 64
    seal_terminal(root, plan, plan["shards"][1])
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
    seal_terminal(root, plan, plan["shards"][1])
    path = root / "plan.json"
    digest = seal_json(path, plan)
    monkeypatch.setattr(cohort.room, "build_sides", lambda *_: {})
    monkeypatch.setattr(cohort.room, "summarize", lambda records, *_: list(records))
    with pytest.raises(ValueError, match="outside its producing Fly shard"):
        cohort.read_once(root, path, digest, reader="codex", inputs=[], pair_path=pair)
    assert (root / "readout" / "refusal.json").is_file()
    assert not (root / "readout" / "result.json").exists()


def test_refuses_a_receipt_without_matching_supervisor_completion(cohort_inputs):
    root, pair, plan = cohort_inputs
    shard = plan["shards"][1]
    terminal = root / shard["machine"] / "producer.done"
    raw = terminal.read_bytes().replace(b"rc=0", b"rc=1")
    terminal.write_bytes(raw)
    shard["terminal_sha256"] = sha256(raw).hexdigest()
    path = root / "plan.json"
    digest = seal_json(path, plan)
    with pytest.raises(ValueError, match="supervisor terminal"):
        cohort.read_once(root, path, digest, reader="codex", inputs=[], pair_path=pair)
    assert not (root / "readout").exists()


def test_clock_recovery_reuses_only_the_exact_refused_sealed_cohort(tmp_path, monkeypatch):
    pair = tmp_path / "pair.json"
    pair.write_text("{}")
    root = tmp_path / "cohort"
    plan = make_cohort(root, pair, [[dict(seed=5)] * 8], mode="async")
    register_fixture(monkeypatch, plan)
    path = root / "plan.json"
    plan_sha = seal_json(path, plan)
    terminal = root / "U.terminal"
    terminal.write_text(f"SEALED plan_sha256={plan_sha} driver=fixture rc=0\n")
    monkeypatch.setattr(cohort.room, "build_sides", lambda *_: {})
    calls = []

    def summarize(records, sides, seed0, count, *, legacy_commit_clock=False):
        calls.append(len(list(records)))
        if not legacy_commit_clock:
            raise ValueError(cohort.CLOCK_REFUSAL)
        return {"fixture": "recovered"}

    monkeypatch.setattr(cohort.room, "summarize_async", summarize)
    args = dict(reader="codex", inputs=[], pair_path=pair)
    with pytest.raises(ValueError, match=cohort.CLOCK_REFUSAL):
        cohort.read_once(root, path, plan_sha, **args)
    refusal = root / "readout/refusal.json"
    binding = dict(root=str(root), cohort_sha256=plan_sha, reader=plan["reader"],
                   producer_sha256=plan["producer_sha256"],
                   analysis_sha256=sha256(Path(cohort.room.__file__).read_bytes()).hexdigest(),
                   supervisor_terminal_sha256=sha256(terminal.read_bytes()).hexdigest(),
                   refusal_sha256=sha256(refusal.read_bytes()).hexdigest())
    approval = root / "clock-recovery.json"
    wrong = seal_json(approval, dict(binding, refusal_sha256="0" * 64))
    with pytest.raises(ValueError, match="seal differs"):
        cohort.read_once(root, path, plan_sha, **args, clock_recovery=(approval, wrong))
    assert not (root / "readout-clock-recovery").exists()
    pin = seal_json(approval, binding)
    recovered = cohort.read_once(root, path, plan_sha, **args, clock_recovery=(approval, pin))
    assert recovered["fixture"] == "recovered"
    assert cohort.read_once(root, path, plan_sha, **args, clock_recovery=(approval, pin)) == recovered
    assert calls == [8, 8]
    assert sha256(refusal.read_bytes()).hexdigest() == binding["refusal_sha256"]
