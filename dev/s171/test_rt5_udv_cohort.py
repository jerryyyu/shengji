import asyncio
import json
from hashlib import sha256
from pathlib import Path

import pytest

import rt5_udv_cohort as cohort
import rt5_udv_cpu as cpu
import rt5_udv_finalize as acceptance
from fly_declare_admission import APP, GUEST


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
    plan = dict(app=APP, image=image, mode=mode, seed0=seed0, count=len(records),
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
    guest_clock = iter([101_000_000_000, 118_500_000_000] * len(records))
    monkeypatch.setattr(cohort.room, "time_ns", guest_clock.__next__)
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


@pytest.mark.parametrize("witness_kind", [
    "complete", "missing", "partial", "wrong_terminal", "counter_rollback", "outside_guest_epochs",
])
def test_acceptance_requires_sealed_cpu_observations_for_every_shard(cohort_inputs, monkeypatch, witness_kind):
    root, pair, plan = cohort_inputs
    samples = root / "sampler.txt"
    samples.write_text(
        "100\ncpu 10 0 10 80 0 0 0 0 0 0\n"
        "110\ncpu 20 0 20 160 0 0 0 1 0 0\n"
        "120\ncpu 30 0 30 240 0 0 0 2 0 0\n"
    )
    if witness_kind != "missing":
        for shard in plan["shards"]:
            machine = shard["machine"]
            shard["cpu_sha256"] = cpu.seal(root / machine, machine, samples)
    last = plan["shards"][-1]
    if witness_kind == "partial":
        del last["cpu_sha256"]
    if witness_kind in ("wrong_terminal", "counter_rollback", "outside_guest_epochs"):
        path = root / last["machine"] / "cpu-observation.json"
        witness = json.loads(path.read_bytes())
        if witness_kind == "wrong_terminal":
            witness["terminal_sha256"] = plan["shards"][0]["terminal_sha256"]
        elif witness_kind == "counter_rollback":
            witness["samples"][-1][-1] = 0
        else:
            for sample in witness["samples"]:
                sample[0] += 100
        last["cpu_sha256"] = seal_json(path, witness)

    def summarize(records, *_):
        assert len(list(records)) == 12
        return dict(clears_150ms=True, keeps_r55_deal_pace=True)

    monkeypatch.setattr(cohort.room, "build_sides", lambda *_: {})
    monkeypatch.setattr(cohort.room, "summarize", summarize)
    plan_path = root / "plan.json"
    if witness_kind == "complete":
        shard_fields = ("machine", "start", "count", "inventory_sha256")
        binding = dict(plan, shards=[{key: shard[key] for key in shard_fields} for shard in plan["shards"]])
        binding_sha = seal_json(root / "binding.json", binding)
        hold = root / "HOLD"
        hold.touch()
        with pytest.raises(ValueError, match="HOLD"):
            acceptance.finalize(root, binding_sha)
        hold.unlink()
        assert not plan_path.exists()

        witness_path = root / plan["shards"][-1]["machine"] / "cpu-observation.json"
        witness = witness_path.read_bytes()
        witness_path.unlink()
        with pytest.raises(ValueError, match="cpu-observation"):
            acceptance.finalize(root, binding_sha)
        assert not plan_path.exists()
        witness_path.write_bytes(witness)

        digest = acceptance.finalize(root, binding_sha)
        assert json.loads(plan_path.read_bytes()) == plan
        with pytest.raises(FileExistsError):
            acceptance.finalize(root, binding_sha)
    else:
        digest = seal_json(plan_path, plan)

    if witness_kind in ("complete", "missing"):
        report = cohort.read_once(root, plan_path, digest, reader="codex", inputs=[], pair_path=pair)
        assert report["clears_150ms"] is (witness_kind == "complete")
        assert report["keeps_r55_deal_pace"] is (witness_kind == "complete")
        assert len(report["timing_cpu_evidence"]) == (2 if witness_kind == "complete" else 0)
    else:
        for shard in plan["shards"]:
            (root / shard["machine"] / "tape.jsonl").unlink()
        with pytest.raises(ValueError, match="CPU"):
            cohort.read_once(root, plan_path, digest, reader="codex", inputs=[], pair_path=pair)
        assert not (root / "readout").exists()
