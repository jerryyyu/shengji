import copy
from fractions import Fraction
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import screen_duel as duel
import screen_readout as reader
import screen_seal
from shengji.ai.heuristic import HeuristicBot


@pytest.fixture
def produced(tmp_path, capsys, monkeypatch, request):
    """Capture the real paired producer, using a small fixture bot on the real engine."""
    arm = getattr(request, "param", "A")
    emit_faults = arm == "fault-fixture"
    if emit_faults:
        arm = "A"

    class FixtureBot(HeuristicBot):
        value_declare_worlds = 64
        worlds = 64
        last_decision_record = dict(worlds=64, belief_fallback=False)
        last_bury_record = dict(candidate_count=1, model_worlds=64, model_positions=64,
                                model_ids={"value": "f4f4127e"}, fallback_reason=None)
        reported_fault = False
        last_declare_record = None

        def __init__(self, name):
            self.policy_name = name
            if arm == duel.PAIRED_BURY_ARM:
                self.last_bury_record = dict(
                    self.last_bury_record, model_worlds=32, model_positions=32,
                    world_counts=dict(model=32), bury_belief_fallbacks=0,
                    wide_value=dict(k=64 if name == "fixture-control" else 256),
                    leaf_first_trick_fallbacks=0, model_ids={"value": "c"*8},
                    unified_value=dict(package="c"*8, rows=32, trunk_forwards=1, error=None),
                )
            elif (arm in (duel.UNIFIED_DECLARE_ARM, duel.CAPACITY_ARM, *duel.WINDOWED_DEV_ARMS, duel.RT6_ARM)
                  or (name == "fixture-challenger" and arm in duel.BURY_ARMS)):
                self.last_bury_record = dict(self.last_bury_record, model_ids={"value": "c"*8},
                                             unified_value=dict(package="c"*8, rows=64, trunk_forwards=1, error=None))
                if arm in duel.R56_ARMS and name == "fixture-control":
                    self.last_bury_record["model_ids"]["value"] = "d87eed7e"
                    self.last_bury_record["unified_value"]["package"] = "d87eed7e"

        def decide_play(self, rnd, seat):
            if hasattr(self, "capacity_draw_receipts"):
                self.capacity_draw_receipts.append(dict(requested=64, accepted=64, shortfall=0))
            if emit_faults and not self.reported_fault:
                self.reported_fault = True
                if self.policy_name == "fixture-control":
                    self.last_decision_record = dict(
                        schema="pv-search-fallback-v1", reason="budget", error_class="PVSearchBudgetExceeded",
                        error_stage="search", action=["secret-card"], error_message="secret-error",
                    )
                else:
                    self.last_decision_record = dict(
                        worlds=64, belief_fallback=1, belief_error="BeliefPreparationTimeout",
                        belief_error_stage="preparation", belief_fallback_by_stage={"base": 1},
                        action=["secret-card"], value=99.9,
                    )
            else:
                self.last_decision_record = dict(worlds=64, belief_fallback=0)
            return super().decide_play(rnd, seat)

        def declare_gate(self, rnd, seat, final=False):
            return None, final

        def decide_declare(self, rnd, seat, final=False):
            self.last_declare_record = (dict(evaluated=True, worlds=64, worlds_completed=64,
                                             outcome_means=[0], model_ids={"value": "f4f4127e"},
                                             fallback_reason=None) if final else None)
            if (final and arm == duel.UNIFIED_DECLARE_ARM
                    and self.policy_name == "fixture-challenger"):
                self.last_declare_record.update(
                    model_ids={"value": "c"*8},
                    unified_value=dict(package="c"*8, rows=64, trunk_forwards=1, error=None),
                )
            return super().decide_declare(rnd, seat, final=final)

    control, challenger = ({"SHENGJI_BOT": name} for name in ("fixture-control", "fixture-challenger"))
    monkeypatch.setattr(duel, "side_envs", lambda *args: (control, challenger))
    monkeypatch.setattr(duel, "verified_duel_env", lambda *args, **kwargs: {})
    if not duel.fast.is_active():
        monkeypatch.setattr(duel.fast, "is_active", lambda: True)

    def side(env):
        name = env["SHENGJI_BOT"]
        return SimpleNamespace(name=name, env=env, make=lambda _: FixtureBot(name))

    monkeypatch.setattr(duel.duel, "Side", side)
    if arm == duel.CAPACITY_ARM:
        from dev.s176 import capacity_search

        def bind(bot, *, max_attempts):
            assert max_attempts == 512
            bot.policy_name += duel.CAPACITY_SUFFIX
            return []

        monkeypatch.setattr(capacity_search, "_bind_capacity_draw", bind)
    root = tmp_path.resolve()
    argv = ["--out-root", str(root), "--arm", arm, "--r55-inputs-sha256", "0"*64,
            "--fit-settings-sha256", "0"*64, "--init-sha256", "0"*64, "--baseline-sha256", "0"*64,
            "--package-dir", str(root), "--seed0", "10", "--deals", "1"]
    if arm == duel.COMBO_ARM:
        del argv[4:12]
    if arm == duel.RT6_ARM:
        argv.extend(("--r56-initializer-package", str(root / "served-r56.npz")))
    for seed in ("10", "11"):
        assert duel.main([*argv, "--start-seed", seed]) == 0
    captured = capsys.readouterr()
    if emit_faults:
        (root / "fault-fixture.stderr").write_text(captured.err)
    raw = captured.out.encode()
    slots = [json.loads(line) for line in raw.splitlines()]
    assert len(slots) == 2
    return root, raw, slots


def reserve(root, *, reservation_change=None, rehearsal=True):
    path = Path(reader.__file__).resolve()
    reservation = dict(schema=reader.RESERVATION_SCHEMA, root=str(root), arm="A",
                       reader=dict(name="codex", path=str(path), sha256=reader._sha(path.read_bytes())),
                       source_head="a"*40, source_sha256=reader.source_digests(),
                       seed0=10, deals=2, rehearsal=rehearsal, package_dirs=[str(root)],
                       package_env={key: "c"*64 if key.endswith("_SHA256") else str(root / key)
                                    for key in duel.PAIR_KEYS})
    if reservation_change:
        reservation_change(reservation)
    contents = json.dumps(reservation).encode()
    reservation_sha = reader._sha(contents)
    (root / "reservation.json").write_bytes(contents)
    return reservation, reservation_sha


def sealed(root, raw, *, reservation_change=None, terminal_change=None, rehearsal=True):
    reservation, reservation_sha = reserve(root, reservation_change=reservation_change, rehearsal=rehearsal)
    terminal = dict(schema=reader.TERMINAL_SCHEMA, status="LANE DONE", root=str(root), arm=reservation["arm"],
                    source_head=reservation["source_head"], seed0=reservation["seed0"], deals=reservation["deals"],
                    rehearsal=reservation["rehearsal"], reservation_sha256=reservation_sha,
                    slots_sha256=reader._sha(raw), slots_bytes=len(raw),
                    max_slot_bytes=max(map(len, raw.splitlines(keepends=True))))
    if "stage" in reservation:
        terminal.update(stage=reservation["stage"], window=reservation["window"], fault_policy=reservation["fault_policy"])
    elif "fault_policy" in reservation:
        terminal["fault_policy"] = reservation["fault_policy"]
        if "window" in reservation:
            terminal["window"] = reservation["window"]
    if terminal_change:
        terminal_change(terminal)
    contents = json.dumps(terminal).encode()
    terminal_sha = reader._sha(contents)
    (root / "terminal.json").write_bytes(contents)
    (root / reader.SLOT_NAME).write_bytes(raw)
    return dict(arm="A", reader="codex", reservation_sha256=reservation_sha, terminal_sha256=terminal_sha)


def test_exact_producer_to_cli_and_saved_reuse(produced, capsys, monkeypatch):
    root, raw, slots = produced
    _, reservation_sha = reserve(root)
    (root / reader.SLOT_NAME).write_bytes(raw)
    pins = dict(arm="A", reader="codex", reservation_sha256=reservation_sha)
    seal_args = [str(root), "--arm", "A", "--reader", "codex", "--reservation-sha256", reservation_sha,
                 "--max-slot-bytes", str(len(raw))]
    assert screen_seal.main(seal_args) == 0
    pins["terminal_sha256"] = capsys.readouterr().out.strip()
    assert screen_seal.main(seal_args) == 3
    assert reader._sha((root / "terminal.json").read_bytes()) == pins["terminal_sha256"]
    argv = [str(root), *(word for key, value in pins.items() for word in ("--" + key.replace("_", "-"), value))]
    # Force disk spooling without increasing the fixture size.
    monkeypatch.setattr(reader, "SPOOL_BYTES", 64)
    assert reader.main(argv) == 0
    assert json.loads(capsys.readouterr().out)["verdict"] == "REHEARSAL_VALID"
    result = json.loads((root / "readout/result.json").read_bytes())
    direct = duel.analyze({slot["seed"]: slot for slot in slots}, arm="A", seed0=10, deals=2,
                          package_dirs=[], package_env={}, rehearsal=True)
    assert result["outcome"] == direct["outcome"]
    assert result["play_timing"] == direct["play_timing"]
    rows = [play for slot in slots for mirror in slot["mirrors"] for play in mirror["plays"]]
    for policy, side in (("R55", "def"), ("candidate", "ex")):
        assert result["play_timing"][policy] == duel.readout.latency(
            [p[4] for p in rows if p[0] == side]
        )
    assert result["play_timing"]["p90_delta_seconds"] == (
        result["play_timing"]["candidate"]["p90"] - result["play_timing"]["R55"]["p90"]
    )
    assert result["validated_deals"] == 2
    assert result["slots_sha256"] == reader._sha(raw)
    assert "bar" not in result

    (root / reader.SLOT_NAME).unlink()
    monkeypatch.setattr(reader, "_sealed_snapshot", lambda *_: pytest.fail("saved result reopened raw slots"))
    assert reader.read_once(root, **pins) == result
    assert reader.main([*argv, "--saved-only"]) == 0
    assert json.loads(capsys.readouterr().out)["verdict"] == "REHEARSAL_VALID"


@pytest.mark.parametrize("defect,reason", [
    ("arm", "root and arm"), ("reader", "named reader"), ("source", "reserved screen source"),
    ("terminal", "completed reservation"), ("reservation-seal", "reservation.json seal differs"),
    ("hold", "readout HOLD"), ("symlink", "expected canonical directory"),
])
def test_refuses_before_raw_or_claim(produced, monkeypatch, defect, reason):
    root, raw, _ = produced

    def wrong_reservation(record):
        if defect == "reader":
            record["reader"]["path"] = "/another/screen_readout.py"
        elif defect == "source":
            key = next(iter(record["source_sha256"]))
            record["source_sha256"][key] = "0"*64

    def wrong_terminal(record):
        if defect == "terminal":
            record["status"] = "LANE PAUSED"

    pins = sealed(root, raw, reservation_change=wrong_reservation, terminal_change=wrong_terminal)
    if defect == "arm":
        pins["arm"] = "B"
    if defect == "reservation-seal":
        pins["reservation_sha256"] = "0"*64
    if defect == "hold":
        (root / "READOUT.HOLD").touch()
    actual = root
    if defect == "symlink":
        actual = root / "link"
        actual.symlink_to(root, target_is_directory=True)

    monkeypatch.setattr(reader, "_sealed_snapshot", lambda *_: pytest.fail("raw slots opened before authorization"))
    with pytest.raises(ValueError, match=reason):
        reader.read_once(actual, **pins)
    assert not (root / "readout").exists()


@pytest.mark.parametrize("produced", [duel.RT6_ARM], indirect=True)
@pytest.mark.parametrize("dependency", ["dev/s175/screen_batches.py", "dev/s175/screen_export.py",
                                       "dev/s175/heldout_loss.py",
                                       "server/shengji/ai/unified_readout_numpy.py"])
def test_rt6_refuses_changed_eligibility_source_before_read(produced, monkeypatch, dependency):
    root, raw, _ = produced
    source = reader.source_digests(duel.RT6_ARM)
    assert dependency in source
    source[dependency] = "0" * 64
    pins = sealed(root, raw, reservation_change=lambda record:
                  record.update(arm=duel.RT6_ARM, source_sha256=source))
    pins["arm"] = duel.RT6_ARM
    monkeypatch.setattr(reader, "_sealed_snapshot", lambda *_: pytest.fail("raw slots opened before source check"))
    with pytest.raises(ValueError, match="reserved screen source differs"):
        reader.read_once(root, **pins)
    assert not (root / "readout").exists()


@pytest.mark.parametrize("produced", [duel.RT6_ARM], indirect=True)
def test_rt6_refuses_a_different_registered_window_without_reading_slots(produced, monkeypatch):
    root, raw, slots = produced
    monkeypatch.setattr(duel, "SCREEN_DEALS", len(slots))
    monkeypatch.setattr(reader.seeds, "load", lambda _: {"windows": [
        {"name": "another-screen", "purpose": "screen", "seed0": 10, "clusters": 2, "span": [10, 12]},
    ]})

    def reserve_other_window(row):
        row.update(arm=duel.RT6_ARM, window="another-screen", fault_policy=duel.REVISED_FAULT_POLICY,
                   source_sha256=reader.source_digests(duel.RT6_ARM))

    pins = sealed(root, raw, rehearsal=False, reservation_change=reserve_other_window)
    pins["arm"] = duel.RT6_ARM
    monkeypatch.setattr(reader, "_sealed_snapshot", lambda *_: pytest.fail("raw slots opened before window check"))
    with pytest.raises(ValueError, match="RT6 requires its registered screen window"):
        reader.read_once(root, **pins)
    assert not (root / "readout").exists()


@pytest.mark.parametrize("defect,reason", [
    ("hash", "slot content seal"), ("duplicate", "duplicate, out-of-order"),
    ("missing", "incomplete S175 reservation"), ("bad-json", "malformed producer slot"),
    ("overflow", "nonfinite JSON number"),
])
def test_sealed_but_bad_input_never_bootstraps(produced, monkeypatch, defect, reason):
    root, raw, slots = produced
    if defect == "duplicate":
        raw = raw.splitlines(keepends=True)[0] * 2
    elif defect == "missing":
        raw = raw.splitlines(keepends=True)[0]
    elif defect == "bad-json":
        raw = raw.splitlines(keepends=True)[0] + b"{\n"
    elif defect == "overflow":
        first, later = raw.splitlines(keepends=True)
        raw = first + later.rstrip()[:-1] + b', "overflow": 1e999}\n'
    pins = sealed(root, raw)
    if defect == "hash":
        (root / reader.SLOT_NAME).write_bytes(raw.replace(b"fixture-control", b"mutated-control"))
    monkeypatch.setattr(duel.readout, "boot", lambda _: pytest.fail("invalid reservation reached bootstrap"))
    with pytest.raises(ValueError, match=reason):
        reader.read_once(root, **pins)
    assert not (root / "readout/receipt.json").exists()
    assert (root / "readout/refusal.json").is_file()
    monkeypatch.setattr(reader, "_sealed_snapshot", lambda *_: pytest.fail("claimed reservation was retried"))
    with pytest.raises(FileNotFoundError):
        reader.read_once(root, **pins)


@pytest.mark.parametrize("produced", ["fault-fixture"], indirect=True)
def test_fault_reasons_reach_the_chunk_stderr_without_scores(produced):
    root, _, slots = produced
    stderr = (root / "fault-fixture.stderr").read_text()
    assert "secret" not in stderr
    events = [json.loads(line.removeprefix("S175_PLAY_FAULT ")) for line in stderr.splitlines()]
    assert len(events) == 16
    expected = {(slot["seed"], m["mirror"], ply, side)
                for slot in slots for m in slot["mirrors"]
                for ply, (side, status, _, belief, _) in enumerate(m["plays"])
                if status == "fallback" or belief}
    assert {(row["seed"], row["mirror"], row["ply"], row["side"]) for row in events} == expected
    for event in events:
        assert event["arm"] == "A"
        assert "value" not in event and "action" not in event and "error_message" not in event
        if event["side"] == "def":
            assert event["fallback"] and event["reason"] == "budget" and event["error_stage"] == "search"
        else:
            assert event["belief_fallback"] and event["belief_error"] == "BeliefPreparationTimeout"
            assert event["belief_fallback_by_stage"] == {"base": 1}

@pytest.mark.parametrize("fault", ["producer", "belief"])
def test_faults_suppress_all_outcomes(produced, monkeypatch, fault):
    root, _, slots = produced
    slots = copy.deepcopy(slots)
    if fault == "producer":
        slots[1]["status"] = "fault"
    else:
        slots[1]["mirrors"][0]["plays"][0][3] = 1
    raw = b"".join(json.dumps(slot).encode() + b"\n" for slot in slots)
    pins = sealed(root, raw)
    monkeypatch.setattr(duel.readout, "boot", lambda _: pytest.fail("faulted reservation reached bootstrap"))
    result = reader.read_once(root, **pins)
    assert result["verdict"] == "DEV_INVALID"
    assert "outcome" not in result


def test_missing_play_timing_refuses_without_a_strength_verdict(produced, monkeypatch):
    root, _, slots = produced
    slots[0]["mirrors"][0]["plays"][0].pop()
    raw = b"".join(json.dumps(slot).encode() + b"\n" for slot in slots)
    pins = sealed(root, raw)
    monkeypatch.setattr(duel.readout, "boot", lambda _: pytest.fail("untimed reservation reached bootstrap"))
    with pytest.raises(ValueError, match="incomplete play timing"):
        reader.read_once(root, **pins)



def test_official_path_uses_the_same_paired_bar(produced, monkeypatch):
    root, raw, slots = produced
    monkeypatch.setattr(duel, "SCREEN_DEALS", 2)
    pins = sealed(root, raw, rehearsal=False)
    direct = duel.analyze({slot["seed"]: slot for slot in slots}, arm="A", seed0=10, deals=2,
                          package_dirs=[], package_env={}, rehearsal=False)
    result = reader.read_once(root, **pins)
    assert result["verdict"] in ("PASS", "FAIL")
    assert result["verdict"] == direct["verdict"]
    assert result["outcome"] == direct["outcome"]
    assert result["bar"] == direct["bar"] == {"mean": 0.005, "lb80": 0.0}


@pytest.mark.parametrize("defect,reason", [
    ("missing", "missing, truncated or oversized"),
    ("torn", "missing, truncated or oversized"),
    ("duplicate", "unexpected producer slot"),
    ("wrong-arm", "unexpected producer slot"),
    ("extra", "exceeds the reserved seed range"),
    ("oversized", "missing, truncated or oversized"),
])
def test_unfinished_or_wrong_producer_data_cannot_publish_done(produced, defect, reason):
    root, raw, _ = produced
    _, reservation_sha = reserve(root)
    first, second = raw.splitlines(keepends=True)
    candidate = {
        "missing": first, "torn": raw[:-1], "duplicate": first * 2,
        "wrong-arm": first + second.replace(b'"arm": "A"', b'"arm": "B"'),
        "extra": raw + second, "oversized": raw,
    }[defect]
    (root / reader.SLOT_NAME).write_bytes(candidate)
    with pytest.raises(ValueError, match=reason):
        screen_seal.seal(root, arm="A", reader="codex", reservation_sha256=reservation_sha,
                         max_slot_bytes=1 if defect == "oversized" else len(raw))
    assert not (root / "terminal.json").exists()
    assert (root / reader.SLOT_NAME).read_bytes() == candidate


@pytest.mark.parametrize("produced", [duel.UNIFIED_BURY_ARM, duel.WIDE_BURY_ARM], indirect=True)
def test_unified_bury_producer_seal_and_reader(produced, capsys):
    root, raw, slots = produced
    arm = slots[0]["arm"]
    _, digest = reserve(root, reservation_change=lambda row: row.update(arm=arm))
    (root / reader.SLOT_NAME).write_bytes(raw)
    pins = ["--arm", arm, "--reader", "codex", "--reservation-sha256", digest]
    assert screen_seal.main([str(root), *pins, "--max-slot-bytes", str(len(raw))]) == 0
    terminal = capsys.readouterr().out.strip()
    assert reader.main([str(root), *pins, "--terminal-sha256", terminal]) == 0
    assert json.loads(capsys.readouterr().out)["verdict"] == "REHEARSAL_VALID"
    result = json.loads((root / "readout/result.json").read_bytes())
    assert result["bury_timing"]["ex"]["p99"] >= 0

    records = [(row["seed"], row) for row in slots]
    names = {"ex": "fixture-challenger", "def": "fixture-control"}
    wrong = duel.analyze_records(records, arm=arm, seed0=10, deals=2, names=names,
                                 rehearsal=True, unified_model="b"*8)
    assert wrong["verdict"] != "REHEARSAL_VALID"
    assert "outcome" not in wrong


def test_unified_bury_only_consumes_a_eligibility(monkeypatch):
    monkeypatch.setattr(duel, "verified_duel_env", lambda root, arm, *pins, **kw: (arm, kw))
    assert duel.eligible_screen_env(None, duel.UNIFIED_BURY_ARM) == ("A", {"arm_a_only": True})


def test_unified_bury_time_gate():
    samples = {"def": [0.1], "ex": [0.1], "bury": {"def": [0.1], "ex": [3.01]}}
    result = {"arm": duel.UNIFIED_BURY_ARM, "rehearsal": False}
    assert duel._score(result, {}, [0.1, 0.1], [0, 0], samples)["verdict"] == "FAIL"
    samples["bury"]["ex"] = [3.0]
    assert duel._score(result, {}, [0.1, 0.1], [0, 0], samples)["verdict"] == "PASS"


@pytest.mark.parametrize("side", ["ex", "def"])
@pytest.mark.parametrize("faults", [1, 2])
def test_revised_reader_checks_each_side_at_exact_boundary(produced, monkeypatch, side, faults):
    root, _, slots = produced
    monkeypatch.setattr(duel, "SCREEN_DEALS", len(slots))
    eligible = [play for slot in slots for m in slot["mirrors"] for play in m["plays"] if play[0] == side]
    for play in eligible[:faults]:
        play[1:4] = ["fallback", None, 0]
    # Exercise one exact allowance in the small producer fixture.
    monkeypatch.setattr(duel, "REVISED_FAULT_SHARE", Fraction(1, len(eligible)))

    original_tree = root / "original"
    original_digests = reader.source_digests()
    for rel in [*original_digests, "dev/s175/screen_readout.py"]:
        original = original_tree / rel
        original.parent.mkdir(parents=True, exist_ok=True)
        original.write_bytes((duel.ROOT / rel).read_bytes())
    original_reader = original_tree / "dev/s175/screen_readout.py"
    raw = b"".join(json.dumps(slot).encode() + b"\n" for slot in slots)
    with monkeypatch.context() as original:
        original.setattr(reader, "__file__", str(original_reader))
        original.setattr(reader, "source_digests", lambda: original_digests)
        pins = sealed(root, raw, rehearsal=False)
        strict = reader.read_once(root, **pins)
    assert strict["verdict"] == "DEV_INVALID" and "outcome" not in strict

    revised = dict(pins, producer_reader=original_reader,
                   reviewed_reader_sha256=reader._sha(Path(reader.__file__).read_bytes()))
    with pytest.raises(ValueError, match="revised reader seal"):
        reader.read_once(root, **(revised | {"reviewed_reader_sha256": "0"*64}))
    (root / "READOUT.HOLD").touch()
    with pytest.raises(ValueError, match="readout HOLD"):
        reader.read_once(root, **revised)
    (root / "READOUT.HOLD").unlink()
    assert not (root / "readout-fault-allowance").exists()
    result = reader.read_once(root, **revised)
    assert result["fault_policy"] == duel.REVISED_FAULT_POLICY
    assert result["validity"]["detail"]["counts"][f"{side}/play_fallback"][:2] == [faults, len(eligible)]
    assert ("outcome" in result) is (faults == 1)
    assert (root / "readout/receipt.json").is_file()
    (root / reader.SLOT_NAME).unlink()
    assert reader.read_once(root, **revised, saved_only=True) == result


def test_revised_policy_counts_one_structurally_recorded_declare_abandon(produced, monkeypatch):
    root, _, slots = produced
    monkeypatch.setattr(duel, "SCREEN_DEALS", len(slots))
    record = next(d for slot in slots for m in slot["mirrors"] for d in m["declares"])
    reason = "fixture deadline"
    record.update(evaluated=False, completed=0, fallback_reason=reason,
                  receipt=dict(stage="declare", fault="ValueError: incomplete declaration",
                               fallback=reason, evaluated=False))
    args = dict(arm="A", seed0=10, deals=2, names=duel._names([root], {}), rehearsal=False,
                fault_policy=duel.REVISED_FAULT_POLICY)
    result = duel.analyze_records(((slot["seed"], slot) for slot in slots), **args)
    assert result["verdict"] == "DEV_INVALID" and "outcome" not in result
    assert result["validity"]["detail"]["counts"][f"{record['side']}/declare_abandon"][0] == 1
    record["receipt"]["fault"] = "admitted declaration left no record"
    result = duel.analyze_records(((slot["seed"], slot) for slot in slots), **args)
    assert result["verdict"] == "DEV_INVALID" and result["invalid_seed"] == 10



@pytest.mark.parametrize("produced", ["B"], indirect=True)
def test_arm_b_screen_binds_the_reserved_fault_policy(produced, monkeypatch):
    root, raw, slots = produced
    monkeypatch.setattr(duel, "SCREEN_DEALS", len(slots))
    policy = duel.REVISED_FAULT_POLICY
    pins = sealed(root, raw, rehearsal=False,
                  reservation_change=lambda row: row.update(arm="B", fault_policy=policy))
    pins["arm"] = "B"
    result = reader.read_once(root, **pins)
    assert result["fault_policy"] == policy
    assert set(result["validity"]["detail"]["ceilings"].values()) == {0.0001}
    (root / reader.SLOT_NAME).unlink()
    assert reader.read_once(root, **pins, saved_only=True) == result


def test_wide_bury_requires_full_dev_window_and_bar():
    arm = duel.WIDE_BURY_ARM
    duel._reservation(arm, 10, 1000, False)
    with pytest.raises(ValueError, match="1000"):
        duel._reservation(arm, 10, 999, False)
    samples = {"def": [0.1], "ex": [0.1], "bury": {"def": [0.1], "ex": [2.5]}}
    result = {"arm": arm, "rehearsal": False}
    assert duel._score(result, {}, [0.009, 0.009], [0, 0], samples)["verdict"] == "FAIL"
    assert duel._score(result, {}, [0.01, 0.01], [0, 0], samples)["verdict"] == "PASS"


@pytest.mark.parametrize("produced", [duel.PAIRED_BURY_ARM], indirect=True)
def test_paired_bury_producer_and_sealed_reader_require_both_arms(produced, monkeypatch):
    root, raw, slots = produced
    arm = duel.PAIRED_BURY_ARM
    policy = duel.REVISED_FAULT_POLICY
    monkeypatch.setattr(duel, "WIDE_BURY_DEALS", len(slots))
    pins = sealed(root, raw, rehearsal=False,
                  reservation_change=lambda row: row.update(arm=arm, fault_policy=policy))
    pins["arm"] = arm
    result = reader.read_once(root, **pins)
    assert result["verdict"] in {"PASS", "FAIL"}
    assert result["bar"]["mean"] == 0.005
    assert result["bury_bar"] == {"p99_seconds": 1.0, "fallbacks": 0}
    assert result["candidate_caps"] == {"def": 64, "ex": 256}
    assert set(result["bury_timing"]) == {"def", "ex"}

    control = next(mirror["bury"] for row in slots for mirror in row["mirrors"]
                   if mirror["bury"]["side"] == "def")
    control["receipt"]["value"]["package"] = "bad00000"
    args = dict(arm=arm, seed0=10, deals=len(slots), names=duel._names([], {}, arm),
                rehearsal=False, unified_model="c"*8, fault_policy=policy)
    invalid = duel.analyze_records(((row["seed"], row) for row in slots), **args)
    assert "outcome" not in invalid
    control["receipt"]["value"]["package"] = "c"*8
    control["receipt"]["work"]["candidate_count"] = 65
    with pytest.raises(ValueError, match="incomplete paired bury work"):
        duel.analyze_records(((row["seed"], row) for row in slots), **args)


@pytest.mark.parametrize("produced", [duel.UNIFIED_DECLARE_ARM], indirect=True)
def test_s208_sealed_pair_and_matched_state_report(produced, monkeypatch):
    root, raw, slots = produced
    arm = duel.UNIFIED_DECLARE_ARM
    policy = duel.REVISED_FAULT_POLICY
    monkeypatch.setattr(duel, "SCREEN_DEALS", len(slots))
    monkeypatch.setattr(reader.seeds, "load", lambda _: {
        "windows": [{"name": duel.S208_WINDOW, "purpose": "screen", "seed0": 10,
                     "clusters": len(slots), "span": [10, 10 + len(slots)]}],
    })
    pins = sealed(root, raw, rehearsal=False,
                  reservation_change=lambda row: row.update(arm=arm, fault_policy=policy))
    pins["arm"] = arm
    result = reader.read_once(root, **pins)
    assert result["bar"] == {"lb95_two_sided": -0.010}
    assert "ci80" in result["outcome"]["levels"]
    assert set(result["declare_timing"]) == {"A_ubv", "A_ubv_udv"}
    assert result["declare_comparison"]["matched"] > 0

    args = dict(arm=arm, seed0=10, deals=len(slots), names=duel._names([], {}, arm),
                rehearsal=False, unified_model="c"*8, fault_policy=policy)
    def analyze(rows):
        return duel.analyze_records(((row["seed"], row) for row in rows), **args)

    for side in ("def", "ex"):
        bad = copy.deepcopy(slots)
        entry = next(entry for mirror in bad[0]["mirrors"] for entry in mirror["declares"] if entry["side"] == side)
        entry.update(evaluated=False, fallback_reason="deadline", completed=0,
                     receipt=dict(stage="declare", fault="ValueError: incomplete declaration",
                                  fallback="deadline", evaluated=False))
        with pytest.raises(ValueError, match="incomplete S208 declaration"):
            analyze(bad)

    changed = copy.deepcopy(slots)
    traces = [mirror["declare_comparison"] for mirror in changed[0]["mirrors"]]
    for left, right in zip(*traces, strict=True):
        if left[1] is not None and left[1] == right[1]:
            right[2] = ["C2"] if left[2] is None else None
            break
    different = analyze(changed)["declare_comparison"]
    assert different["changed"] >= 1 and different["differing_deals"] >= 1
    assert different["paired_levels_on_differing_deals"]["n"] >= 1

    traces[0].pop()
    with pytest.raises(ValueError, match="incomplete S208 declaration"):
        analyze(changed)


@pytest.mark.parametrize("produced", [duel.CAPACITY_ARM], indirect=True)
def test_s181_sealed_pair_requires_capacity_delivery_and_distinct_arms(produced, monkeypatch):
    root, raw, slots = produced
    arm = duel.CAPACITY_ARM
    monkeypatch.setattr(duel, "WIDE_BURY_DEALS", len(slots))
    monkeypatch.setattr(reader.seeds, "load", lambda _: {
        "windows": [{"name": duel.S181_WINDOW, "purpose": "screen", "seed0": 10,
                     "clusters": len(slots), "span": [10, 10 + len(slots)]}],
    })
    pins = sealed(root, raw, rehearsal=False, reservation_change=lambda row: row.update(
        arm=arm, fault_policy=duel.REVISED_FAULT_POLICY, source_sha256=reader.source_digests(arm)))
    pins["arm"] = arm
    result = reader.read_once(root, **pins)
    assert result["bar"]["mean"] == 0.01
    assert result["names"]["ex"].endswith(duel.CAPACITY_SUFFIX)
    assert not result["names"]["defender"].endswith(duel.CAPACITY_SUFFIX)
    args = dict(arm=arm, seed0=10, deals=len(slots), names=duel._names([], {}, arm),
                rehearsal=False, unified_model="c"*8, fault_policy=duel.REVISED_FAULT_POLICY)
    slots[0]["mirrors"][0]["capacity_delivery"]["complete"] = 0
    with pytest.raises(ValueError, match="missing capacity draw delivery"):
        duel.analyze_records(((row["seed"], row) for row in slots), **args)

@pytest.mark.parametrize("produced", [duel.PLAY_RIDER_ARM], indirect=True)
def test_play_riders_use_the_registered_pair_and_symmetric_strength_bar(produced, monkeypatch):
    root, raw, slots = produced
    arm = duel.PLAY_RIDER_ARM
    window = "fixture-play-riders"
    monkeypatch.setattr(duel, "WIDE_BURY_DEALS", len(slots))
    registry = {"windows": [{"name": window, "purpose": "screen", "seed0": 10,
                             "clusters": len(slots), "span": [10, 10 + len(slots)]}]}
    monkeypatch.setattr(reader.seeds, "load", lambda _: registry)
    pins = sealed(root, raw, rehearsal=False, reservation_change=lambda row: row.update(
        arm=arm, window=window, fault_policy=duel.REVISED_FAULT_POLICY))
    pins["arm"] = arm
    monkeypatch.setitem(registry["windows"][0], "seed0", 11)
    with pytest.raises(ValueError, match="does not match its registered window"):
        reader.read_once(root, **pins)
    monkeypatch.setitem(registry["windows"][0], "seed0", 10)
    result = reader.read_once(root, **pins)
    assert result["bar"] == {"mean": 0.010, "lb80": 0}
    assert result["window"] == window
    assert result["play_timing"]["A_ubv"]["n"] > 0
    assert reader.read_once(root, saved_only=True, **pins) == result

@pytest.mark.parametrize("produced", [duel.COMBO_ARM], indirect=True)
@pytest.mark.parametrize("window", [duel.COMBO_WINDOW, duel.COMBO_R2_WINDOW, "other-screen"])
def test_combo_sealed_readout_binds_per_arm_model_and_new_bar(produced, monkeypatch, window):
    root, _, slots = produced
    arm = duel.COMBO_ARM
    monkeypatch.setattr(duel, "COMBO_SHA256", "c" * 64)
    monkeypatch.setattr(duel, "WIDE_BURY_DEALS", len(slots))
    monkeypatch.setattr(reader.seeds, "load", lambda _: {"windows": [
        {"name": window, "purpose": "screen", "seed0": 10, "clusters": 2, "span": [10, 12]},
    ]})

    def combo_reservation(row):
        row.update(arm=arm, window=window, fault_policy=duel.REVISED_FAULT_POLICY,
                   source_sha256=reader.source_digests(arm),
                   package_env={"SHENGJI_PV_UNIFIED_CKPT": str(root / "combo.npz"),
                                "SHENGJI_PV_UNIFIED_SHA256": "c" * 64})

    pins = sealed(root, b"".join(json.dumps(row).encode() + b"\n" for row in slots),
                  rehearsal=False, reservation_change=combo_reservation)
    pins["arm"] = arm
    if window == "other-screen":
        with pytest.raises(ValueError, match="the combo requires its own reserved window"):
            reader.read_once(root, **pins)
        assert not (root / "readout").exists()
        return

    outcome = reader.read_once(root, **pins)
    assert outcome["bar"] == {"mean": 0.015, "lb80": 0}
    assert outcome["play_timing"]["R56"]["n"] > 0 and outcome["window"] == window
    assert reader.read_once(root, saved_only=True, **pins) == outcome

    bury = next(mirror["bury"] for row in slots for mirror in row["mirrors"] if mirror["bury"]["side"] == "def")
    bury["receipt"]["model"] = "c" * 8
    invalid = duel.analyze_records(((row["seed"], row) for row in slots), arm=arm, seed0=10, deals=2,
                                  names=duel._names([], {}, arm), rehearsal=False,
                                  unified_model=duel.bury_model(arm, {"SHENGJI_PV_UNIFIED_SHA256": "c" * 64}),
                                  fault_policy=duel.REVISED_FAULT_POLICY)
    assert invalid["verdict"] == "DEV_INVALID" and "outcome" not in invalid
