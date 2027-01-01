import asyncio
import io
import json
from hashlib import sha256
from pathlib import Path
import tarfile

import pytest

import rt5_udv_cohort as cohort
import rt5_udv_cpu as cpu
import rt5_udv_finalize as acceptance
from fly_declare_admission import APP, GUEST, STUDENT_WAVE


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


def make_cohort(root, pair_path, records, *, seed0=5, mode="serial", student_sha256=None, deals_per_shard=1):
    root.mkdir()
    reader_path = Path(cohort.__file__).resolve()
    producer_path = Path(cohort.room.__file__).resolve()
    image = "sha256:" + "e" * 64
    plan = dict(app=APP, image=image, mode=mode, seed0=seed0, count=deals_per_shard * len(records),
                launcher_id="b" * 64, bundle_sha256="c" * 64, window="fixture-udv",
                reader=dict(name="codex", path=str(reader_path),
                            sha256=sha256(reader_path.read_bytes()).hexdigest()),
                pair_sha256=sha256(pair_path.read_bytes()).hexdigest(),
                producer_sha256=sha256(producer_path.read_bytes()).hexdigest(), shards=[])
    if student_sha256 is not None:
        import rt5_udv_student_room as student

        plan.update(student_sha256=student_sha256,
                    student_adapter_sha256=sha256(Path(student.__file__).read_bytes()).hexdigest())
    for index, rows in enumerate(records):
        start = index * deals_per_shard
        machine = f"{index + 1:04x}"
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
                                              start=start, count=deals_per_shard, seal=receipt, student_sha256=student_sha256))
        plan["shards"].append(dict(machine=machine, start=start, count=deals_per_shard, inventory_sha256=inventory_sha,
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


def test_clock_recovery_reuses_only_the_exact_refused_sealed_cohort(tmp_path, monkeypatch):
    pair = tmp_path / "pair.json"
    pair.write_text("{}")
    root = tmp_path / "cohort"
    with monkeypatch.context() as old_producer:
        old_producer.setattr(cohort.room, "ASYNC_ARMS", cohort.room.ASYNC_ARMS[:-1])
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
    with monkeypatch.context() as original_reader:
        original_reader.setattr(cohort.room, "async_arms", lambda **_: cohort.room.ASYNC_ARMS[:-1])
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
        return dict(clears_150ms=True, clears_queued_150ms=True, keeps_r55_deal_pace=True)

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
        assert report["clears_queued_150ms"] is (witness_kind == "complete")
        assert report["keeps_r55_deal_pace"] is (witness_kind == "complete")
        assert len(report["timing_cpu_evidence"]) == (2 if witness_kind == "complete" else 0)
    else:
        for shard in plan["shards"]:
            (root / shard["machine"] / "tape.jsonl").unlink()
        with pytest.raises(ValueError, match="CPU"):
            cohort.read_once(root, plan_path, digest, reader="codex", inputs=[], pair_path=pair)
        assert not (root / "readout").exists()


@pytest.mark.parametrize("kind", ["complete", "diagnostic", "wrong_report", "wrong_shard_report", "wrong_adapter"])
def test_student_mode_binds_report_and_every_cpu_witness(tmp_path, monkeypatch, kind):
    import rt5_udv_student_room as student

    pair = tmp_path / "pair.json"
    pair.write_text("{}")
    report_path = tmp_path / "student.json"
    report_path.write_text("{}")
    report_sha = sha256(report_path.read_bytes()).hexdigest()
    root = tmp_path / "cohort-student"
    rows = [[dict(seed=seed) for _ in range(6)] for seed in (5, 6)]
    clock = iter([101_000_000_000, 118_500_000_000] * len(rows))
    monkeypatch.setattr(cohort.room, "time_ns", clock.__next__)
    plan = make_cohort(root, pair, rows, mode="student", student_sha256=report_sha)
    register_fixture(monkeypatch, plan)
    assert all(json.loads((root / shard["machine"] / "receipt.json").read_bytes())["student_sha256"]
               == report_sha for shard in plan["shards"])
    if kind == "wrong_shard_report":
        shard = plan["shards"][-1]
        path = root / shard["machine"] / "receipt.json"
        receipt = json.loads(path.read_bytes())
        receipt["student_sha256"] = "a" * 64
        shard["receipt_sha256"] = seal_json(path, receipt)
        seal_terminal(root, plan, shard)

    if kind == "complete":
        samples = root / "sampler.txt"
        samples.write_text(
            "100\ncpu 10 0 10 80 0 0 0 0 0 0\n"
            "110\ncpu 20 0 20 160 0 0 1 0 0 0\n"
            "120\ncpu 30 0 30 240 0 0 2 0 0 0\n"
        )
        for shard in plan["shards"]:
            shard["cpu_sha256"] = cpu.seal(root / shard["machine"], shard["machine"], samples)
    if kind == "wrong_adapter":
        last = plan["shards"][-1]
        receipt_path = root / last["machine"] / "receipt.json"
        receipt = json.loads(receipt_path.read_bytes())
        receipt["student_adapter_sha256"] = "d" * 64
        last["receipt_sha256"] = seal_json(receipt_path, receipt)
        seal_terminal(root, plan, last)
    if kind == "wrong_report":
        report_path.write_text('{"model": "changed"}')

    def build_sides(inputs, pair, path, digest):
        cohort._sealed(path, cohort.META_BYTES, digest)
        assert digest == report_sha
        return {}

    def summarize(records, *_, isolated_cpu_verified):
        assert list(records) == [*rows[0], *rows[1]]
        return dict(clears_150ms=isolated_cpu_verified, keeps_r55_deal_pace=isolated_cpu_verified)

    monkeypatch.setattr(student, "build_sides", build_sides)
    monkeypatch.setattr(student, "summarize", summarize)
    path = root / "plan.json"
    digest = seal_json(path, plan)
    kwargs = dict(reader="codex", inputs=[], pair_path=pair, student_report=report_path)
    if kind in ("wrong_report", "wrong_shard_report", "wrong_adapter"):
        for shard in plan["shards"]:
            (root / shard["machine"] / "tape.jsonl").unlink()
        with pytest.raises(ValueError, match="seal differs|receipt differs"):
            cohort.read_once(root, path, digest, **kwargs)
        assert not (root / "readout").exists()
    else:
        report = cohort.read_once(root, path, digest, **kwargs)
        assert report["clears_150ms"] is (kind == "complete")
        assert report["keeps_r55_deal_pace"] is (kind == "complete")
        assert len(report["timing_cpu_evidence"]) == (2 if kind == "complete" else 0)


@pytest.mark.parametrize("parallel", [False, True])
@pytest.mark.parametrize("joint_export", [False, True])
def test_full_student_dispatch_binds_fly_inventory_before_consumer_reads(tmp_path, monkeypatch, parallel, joint_export):
    import rt5_udv_student_room as student
    from dev.bd_declare_speed import joint_candidate as joint
    from types import SimpleNamespace

    root = tmp_path / "student"
    pair = tmp_path / "pair.json"
    pair.write_text("{}")
    report_data = dict(passed=True, admitted=256, agreement=0.99,
                             mean_positive_w64_regret=0.001, model_sha="fixture",
                             head=dict(model_sha="fixture", center=[0], scale=[1], hidden_weight=[[0]],
                                       hidden_bias=[0], output_weight=[[0], [0]], output_bias=[0, 0]))
    joint_members = ()
    if joint_export:
        joint_members = ((joint.PACKAGE_MEMBER, b"package"), (joint.HEAD_MEMBER, b"head"),
                         ("dev/bd_declare_speed/joint_candidate.py", Path(joint.__file__).read_bytes()))
        report_data.update(model_sha=sha256(b"package").hexdigest(), head_sha256=sha256(b"head").hexdigest())

        def load_candidate(path, digest, artifacts):
            assert cohort._sealed(path, cohort.META_BYTES, digest) == report
            assert tuple(path.read_bytes() for path in artifacts) == (b"package", b"head")
            return SimpleNamespace(package_sha256=report_data["model_sha"]), None

        monkeypatch.setattr(student, "load_candidate", load_candidate)
    report = json.dumps(report_data).encode()
    student_sha = sha256(report).hexdigest()
    final_seed = 645
    records = [[dict(seed=seed) for seed in range(start, start + 10) for _ in range(6)]
               for start in range(5, final_seed, 10)]
    guest_clock = iter([101_000_000_000, 118_000_000_000] * len(records))
    monkeypatch.setattr(cohort.room, "time_ns", guest_clock.__next__)
    plan = make_cohort(root, pair, records, mode="student", student_sha256=student_sha, deals_per_shard=10)
    register_fixture(monkeypatch, plan)
    if joint_export:
        plan["joint_candidate_sha256"] = sha256(joint_members[-1][1]).hexdigest()
        for shard in plan["shards"]:
            receipt_file = root / shard["machine"] / "receipt.json"
            receipt = json.loads(receipt_file.read_bytes())
            receipt["joint_candidate_sha256"] = plan["joint_candidate_sha256"]
            shard["receipt_sha256"] = seal_json(receipt_file, receipt)
        for name, data in joint_members[:2]:
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(data)
    report_path = root / "student-report.json"
    report_path.write_bytes(report)
    (root / "local-pair.json").write_bytes(pair.read_bytes())
    bundle = root / "bundle.tgz"
    with tarfile.open(bundle, "w:gz") as archive:
        for name, data in (
            ("student-report.json", report),
            ("dev/s171/rt5_udv_student_room.py", Path(student.__file__).read_bytes()),
            ("dev/s171/rt5_udv_room.py", Path(cohort.room.__file__).read_bytes()),
            *joint_members,
        ):
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
    plan["bundle_sha256"] = sha256(bundle.read_bytes()).hexdigest()
    if parallel:
        for start in range(0, len(plan["shards"]), 8):
            group = plan["shards"][start:start + 8]
            machines = [shard["machine"] for shard in group]
            paths = [root / machine / "inventory.json" for machine in machines]
            snapshot = dict(schema=STUDENT_WAVE, owned_ids=machines,
                            machines=[json.loads(path.read_bytes())[0] for path in paths])
            for shard, path in zip(group, paths, strict=True):
                shard["inventory_sha256"] = seal_json(path, snapshot)
    samples = root / "sampler.txt"
    samples.write_text("100\ncpu 10 0 10 80 0 0 0 0 0 0\n120\ncpu 30 0 30 240 0 0 2 0 0 0\n")
    for shard in plan["shards"]:
        seal_terminal(root, plan, shard)
        cpu.seal(root / shard["machine"], shard["machine"], samples)
    request = dict(plan, root=str(root),
                   shards=[{k: shard[k] for k in ("machine", "start", "count", "inventory_sha256")}
                           for shard in plan["shards"]])
    dispatch = root / "student-dispatch.json"
    if joint_export:
        with pytest.raises(ValueError, match="requires a reserved joint loader"):
            acceptance.bind_student(root, seal_json(dispatch, {
                k: v for k, v in request.items() if k != "joint_candidate_sha256"}))
    broken = dict(request, shards=[dict(shard, count=11) if i == 0 else shard
                                   for i, shard in enumerate(request["shards"])])
    with pytest.raises(ValueError, match="room cap"):
        acceptance.bind_student(root, seal_json(dispatch, broken))
    assert not (root / "binding.json").exists()
    last = request["shards"][-1]
    inventory = root / last["machine"] / "inventory.json"
    correct_inventory = inventory.read_bytes()
    wrong_cpu = json.loads(correct_inventory)
    guests = wrong_cpu["machines"] if parallel else wrong_cpu
    guests[0]["config"]["guest"]["cpus"] = 2
    wrong_request = dict(request, shards=[*request["shards"][:-1],
                                          dict(last, inventory_sha256=seal_json(inventory, wrong_cpu))])
    with pytest.raises(ValueError, match="geometry"):
        acceptance.bind_student(root, seal_json(dispatch, wrong_request))
    assert not (root / "binding.json").exists()
    if parallel:
        split = [json.loads(correct_inventory)["machines"][-1]]
        split_request = dict(request, shards=[*request["shards"][:-1],
                                              dict(last, inventory_sha256=seal_json(inventory, split))])
        with pytest.raises(ValueError, match="same sealed inventory"):
            acceptance.bind_student(root, seal_json(dispatch, split_request))
        assert not (root / "binding.json").exists()
    inventory.write_bytes(correct_inventory)
    binding_pin = acceptance.bind_student(root, seal_json(dispatch, request))
    digest = acceptance.finalize(root, binding_pin)

    def summarize(rows, *_, isolated_cpu_verified):
        assert isolated_cpu_verified
        assert [row["seed"] for row in rows] == [seed for seed in range(5, final_seed) for _ in range(6)]
        return dict(clears_150ms=False)

    def build_sides(*_, **options):
        expected = dict(paced_joint=True, joint_artifacts=(root / joint.PACKAGE_MEMBER, root / joint.HEAD_MEMBER))
        assert options == (expected if joint_export else {})
        return {}

    monkeypatch.setattr(student, "build_sides", build_sides)
    monkeypatch.setattr(student, "summarize", summarize)
    result = cohort.read_once(root, root / "plan.json", digest, reader="codex", inputs=[],
                              pair_path=pair, student_report=report_path)
    assert result["deals"] == 640
    assert len(result["timing_cpu_evidence"]) == 64
