import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import screen_batches as batches
import screen_readout as reader
from test_screen_readout import produced, sealed  # noqa: F401


def registry_entry(name, start, deals):
    return dict(name=name, purpose="screen", seed0=start, clusters=deals, span=[start, start + deals],
                created_at="fixture", host="fixture", git_head="a"*40, note="fixture")


def rt6_reservation(root, raw, slots, monkeypatch, *, waiver):
    duel = reader.screen_duel
    monkeypatch.setattr(duel, "SCREEN_DEALS", len(slots))
    registry = root / "seed_windows.json"
    entry = registry_entry(duel.RT6_WINDOW, 10, len(slots))
    registry.write_text(json.dumps({"schema": reader.seeds.SCHEMA, "windows": [entry]}))
    monkeypatch.setattr(reader.seeds, "DEFAULT_REGISTRY", registry)
    return sealed(root, raw, rehearsal=False, reservation_change=lambda reservation:
                  reservation.update(arm=duel.RT6_ARM, window=entry["name"],
                                     fault_policy=duel.REVISED_FAULT_POLICY,
                                     source_sha256=reader.source_digests(duel.RT6_ARM),
                                     **({"heldout_waiver": duel.waiver_identity()} if waiver else {})))


def wire(produced, monkeypatch, *, fault=False, confirmation=False, waiver=False):
    root, raw, slots = produced
    arm = slots[0]["arm"]
    if confirmation:
        monkeypatch.setattr(reader.screen_duel, "CONFIRM_DEALS", len(slots))
        registry = root / "seed_windows.json"
        original = reader.screen_duel.RT6_WINDOW if arm == reader.screen_duel.RT6_ARM else "original-screen"
        entries = [registry_entry(original, 8, 2), registry_entry("fresh-confirmation", 10, len(slots))]
        registry.write_text(json.dumps(dict(schema=reader.seeds.SCHEMA, windows=entries)))
        monkeypatch.setattr(reader.seeds, "DEFAULT_REGISTRY", registry)
        pins = sealed(root, raw, rehearsal=False, reservation_change=lambda reservation:
                      reservation.update(arm=arm, stage="confirmation", window="fresh-confirmation",
                                         source_sha256=reader.source_digests(arm),
                                         fault_policy=reader.screen_duel.REVISED_FAULT_POLICY))
    elif arm == reader.screen_duel.RT6_ARM:
        pins = rt6_reservation(root, raw, slots, monkeypatch, waiver=waiver)
    else:
        pins = sealed(root, raw)
    (root / reader.SLOT_NAME).unlink()
    (root / "terminal.json").unlink()
    reservation = json.loads((root / "reservation.json").read_text())
    plan = root / "plan.json"
    prefix = ["dev/s175/screen_duel.py", "--arm", arm, "--seed0", "10", "--package-dir", str(root),
              "--out-root", str(root), "--r55-inputs-sha256", "a"*64, "--fit-settings-sha256", "b"*64,
              "--init-sha256", "c"*64, "--baseline-sha256", "c"*64]
    r56_package = root / "served-r56.npz"
    if arm == reader.screen_duel.RT6_ARM:
        prefix.extend(("--r56-initializer-package", str(r56_package)))
    if waiver:
        with pytest.raises(ValueError, match="omits the reserved RT6 waiver"):
            batches._producer_args({"producer_prefix": prefix}, reservation)
        prefix.extend(("--rt6-screen-waiver", reader.screen_duel.RT6_WINDOW))
    plan.write_text(json.dumps({"producer_prefix": prefix}))

    def verified(*args, **options):
        if arm == reader.screen_duel.RT6_ARM:
            assert args[1] == "A" and options["arm_a_only"]
            assert options["r56_initializer_package"] == r56_package
            assert options.get("rt6_screen_waiver") == (reader.screen_duel.RT6_WINDOW if waiver else None)
        return reservation["package_env"]

    monkeypatch.setattr(reader.screen_duel, "verified_duel_env", verified)

    diagnostics = root / "fault-fixture.stderr"
    lines = diagnostics.read_text().splitlines() if diagnostics.exists() else []

    def process(argv, *, stdout, stderr, **kwargs):
        assert Path(argv[2]).name == "screen_duel.py"
        start = int(argv[argv.index("--start-seed") + 1])
        assert argv[-2:] == ["--deals", "1"]
        assert ("--confirmation" in argv) is confirmation
        stdout.write(json.dumps(slots[start - 10]).encode() + b"\n")
        for line in lines:
            if json.loads(line.removeprefix("S175_PLAY_FAULT "))["seed"] == start:
                stderr.write((line + "\n").encode())
        return SimpleNamespace(returncode=3 if fault and start == 11 else 0)

    monkeypatch.setattr(batches.subprocess, "run", process)
    return root, raw, dict(
        arm=arm, reader="codex", reservation_sha=pins["reservation_sha256"], plan_path=plan,
        plan_sha=reader._sha(plan.read_bytes()), workers=2, batch=1, max_slot_bytes=65536,
    )


def test_two_producer_batches_seal_and_reach_named_reader(produced, monkeypatch):
    root, raw, args = wire(produced, monkeypatch)
    terminal = batches.run(root, **args)
    assert (root / reader.SLOT_NAME).read_bytes() == raw
    result = reader.read_once(root, arm="A", reader="codex",
                              reservation_sha256=args["reservation_sha"], terminal_sha256=terminal)
    assert result["validated_deals"] == 2 and result["verdict"] == "REHEARSAL_VALID"
    with pytest.raises(FileExistsError):
        batches.run(root, **args)


@pytest.mark.usefixtures("produced")
@pytest.mark.parametrize("produced", [reader.screen_duel.RT6_ARM], indirect=True)
@pytest.mark.parametrize("waiver", [False, True])
def test_rt6_batches_and_readout_bind_r56_comparator(request, monkeypatch, waiver):
    root, raw, args = wire(request.getfixturevalue("produced"), monkeypatch, waiver=waiver)
    terminal = batches.run(root, **args)
    assert (root / reader.SLOT_NAME).read_bytes() == raw
    result = reader.read_once(root, arm=args["arm"], reader="codex",
                              reservation_sha256=args["reservation_sha"], terminal_sha256=terminal)
    assert result["validated_deals"] == 2
    assert result["window"] == reader.screen_duel.RT6_WINDOW
    assert result.get("heldout_waiver") == (reader.screen_duel.waiver_identity() if waiver else None)
    assert result["play_timing"]["R56"]["n"] > 0
    assert "R55" not in result["play_timing"]


def test_failed_chunk_is_preserved_without_a_terminal(produced, monkeypatch):
    root, _, args = wire(produced, monkeypatch, fault=True)
    with pytest.raises(ValueError, match="chunk at 11 exited 3"):
        batches.run(root, **args)
    assert (root / "chunks/11.partial").is_file()
    assert not (root / "terminal.json").exists()
    assert not (root / reader.SLOT_NAME).exists()


def test_foreign_candidate_refuses_before_any_chunk(produced, monkeypatch):
    root, _, args = wire(produced, monkeypatch)
    monkeypatch.setattr(reader.screen_duel, "verified_duel_env", lambda *a, **k: {})
    with pytest.raises(ValueError, match="eligible candidate package pair"):
        batches.run(root, **args)
    assert not (root / "chunks").exists()


def test_success_status_with_missing_rows_preserves_partial(produced, monkeypatch):
    root, _, args = wire(produced, monkeypatch)
    monkeypatch.setattr(batches.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0))
    with pytest.raises(ValueError, match="missing, torn or oversized"):
        batches.run(root, **args)
    assert sorted(p.suffix for p in (root / "chunks").iterdir()) == [
        ".partial", ".partial", ".stderr", ".stderr",
    ]
    assert not (root / "terminal.json").exists()


@pytest.mark.parametrize("produced", ["fault-fixture"], indirect=True)
def test_chunk_stderr_preserves_fault_reasons_and_reader_stays_strict(produced, monkeypatch):
    root, _, args = wire(produced, monkeypatch)
    terminal = batches.run(root, **args)
    events = (root / "chunks/10.stderr").read_text().splitlines()
    assert len(events) == 8 and all(event.startswith("S175_PLAY_FAULT ") for event in events)
    result = reader.read_once(root, arm="A", reader="codex",
                              reservation_sha256=args["reservation_sha"], terminal_sha256=terminal)
    assert result["verdict"] == "DEV_INVALID"
    assert "outcome" not in result



@pytest.mark.parametrize("produced", [reader.screen_duel.UNIFIED_BURY_ARM], indirect=True)
def test_confirmation_reservation_reaches_the_95_percent_bar(produced, monkeypatch):
    root, _, args = wire(produced, monkeypatch, confirmation=True)
    terminal = batches.run(root, **args)
    assert json.loads((root / "terminal.json").read_bytes())["stage"] == "confirmation"
    # A positive LB80 with a crossed 95% interval clears a screen only.
    monkeypatch.setattr(reader.screen_duel.readout, "boot",
                        lambda values: dict(mean=0.02, lb80=0.01, ci95=[-0.001, 0.03]))
    pins = dict(arm=args["arm"], reader="codex", reservation_sha256=args["reservation_sha"], terminal_sha256=terminal)
    result = reader.read_once(root, **pins)
    assert result["validated_deals"] == 2
    assert result["declare_timing"]["R55"]["n"] > 0
    assert result["declare_timing"]["candidate"]["p99"] >= 0
    assert result["bury_timing"]["ex"]["p99"] >= 0
    assert result["stage"] == "confirmation" and result["verdict"] == "FAIL"
    assert result["window"] == "fresh-confirmation"
    assert result["fault_policy"] == reader.screen_duel.REVISED_FAULT_POLICY
    assert set(result["validity"]["detail"]["ceilings"].values()) == {0.0001}
    assert result["bar"] == {"mean": 0.005, "lb95_two_sided": 0.0}
    (root / reader.SLOT_NAME).unlink()
    assert reader.read_once(root, **pins, saved_only=True) == result


def test_confirmation_size_needs_explicit_stage():
    duel = reader.screen_duel
    with pytest.raises(ValueError, match="screen requires"):
        duel._reservation("A", 1, 7_840, False)
    with pytest.raises(ValueError, match="confirmation requires"):
        duel._reservation("A", 1, 3_920, False, confirmation=True)
    duel._reservation(duel.UNIFIED_BURY_ARM, 1, 7_840, False, confirmation=True)
    duel._reservation(duel.RT6_ARM, 1, 7_840, False, confirmation=True)
    with pytest.raises(ValueError, match="confirmation requires"):
        duel._reservation(duel.RT6_ARM, 1, 3_920, False, confirmation=True)
    with pytest.raises(ValueError, match=r"requires A\+ubv"):
        duel._reservation(duel.WIDE_BURY_ARM, 1, 7_840, False, confirmation=True)



@pytest.mark.parametrize("produced", [reader.screen_duel.UNIFIED_BURY_ARM, reader.screen_duel.RT6_ARM], indirect=True)
@pytest.mark.parametrize("defect", ["overlap", "missing", "wrong-range"])
def test_confirmation_refuses_wrong_registry_before_creating_chunks(produced, monkeypatch, defect):
    root, _, args = wire(produced, monkeypatch, confirmation=True)
    registry = reader.seeds.DEFAULT_REGISTRY
    document = json.loads(registry.read_bytes())
    if defect == "overlap":
        document["windows"].append(registry_entry("used", 11, 2))
        expected = "overlaps"
    else:
        document["windows"].pop()
        if defect == "wrong-range":
            document["windows"].append(registry_entry("fresh-confirmation", 9, 2))
        expected = "does not match its registered window"
    registry.write_text(json.dumps(document))
    with pytest.raises(ValueError, match=expected):
        batches.run(root, **args)
    assert not (root / "chunks").exists()



@pytest.mark.parametrize("produced", [reader.screen_duel.UNIFIED_BURY_ARM], indirect=True)
@pytest.mark.parametrize("extra", [0, 1])
def test_confirmation_belief_allowance_binds_to_both_sides(produced, monkeypatch, extra):
    from fractions import Fraction

    _, _, slots = produced
    plays = {side: [play for slot in slots for mirror in slot["mirrors"] for play in mirror["plays"]
                    if play[0] == side] for side in ("ex", "def")}
    assert len(plays["ex"]) == len(plays["def"])
    monkeypatch.setattr(reader.screen_duel, "REVISED_FAULT_SHARE", Fraction(1, len(plays["ex"])))
    plays["ex"][0][3] = plays["def"][0][3] = 1
    plays["def"][1][3] = extra
    root, _, args = wire(produced, monkeypatch, confirmation=True)
    terminal = batches.run(root, **args)
    result = reader.read_once(root, arm=args["arm"], reader="codex", reservation_sha256=args["reservation_sha"],
                              terminal_sha256=terminal)
    assert ("outcome" in result) is (extra == 0)
    assert result["validity"]["detail"]["counts"]["def/belief_fallback"][0] == 1 + extra


@pytest.mark.usefixtures("produced")
@pytest.mark.parametrize("produced", [reader.screen_duel.RT6_ARM], indirect=True)
@pytest.mark.parametrize("mean, lower, verdict", [(0.004, 0.001, "FAIL"), (0.005, 0.001, "PASS"),
                                                  (0.005, 0.0, "FAIL")])
def test_rt6_confirmation_reaches_its_r56_bar(request, monkeypatch, mean, lower, verdict):
    root, _, args = wire(request.getfixturevalue("produced"), monkeypatch, confirmation=True)
    terminal = batches.run(root, **args)
    monkeypatch.setattr(reader.screen_duel.readout, "boot",
                        lambda values, **opts: {"mean": mean, "lb80": 0.003, "ci95": [lower, 0.008]})
    pins = {
        "arm": args["arm"], "reader": "codex", "reservation_sha256": args["reservation_sha"],
        "terminal_sha256": terminal,
    }
    result = reader.read_once(root, **pins)
    assert result["verdict"] == verdict and result["stage"] == "confirmation"
    assert result["bar"] == {"mean": 0.005, "lb95_two_sided": 0.0}
    assert result["window"] == "fresh-confirmation"
    assert result["validated_deals"] == 2
    assert result["declare_timing"]["R56"]["n"] > 0
    assert "R56" in result["play_timing"]
    (root / reader.SLOT_NAME).unlink()
    assert reader.read_once(root, **pins, saved_only=True) == result


@pytest.mark.usefixtures("produced")
@pytest.mark.parametrize("produced", [reader.screen_duel.RT6_ARM], indirect=True)
def test_rt6_confirmation_cannot_reuse_the_screen_window(request, monkeypatch):
    root, _, args = wire(request.getfixturevalue("produced"), monkeypatch, confirmation=True)
    path = root / "reservation.json"
    reservation = json.loads(path.read_bytes())
    reservation["window"] = reader.screen_duel.RT6_WINDOW
    path.write_text(json.dumps(reservation))
    args["reservation_sha"] = reader._sha(path.read_bytes())
    with pytest.raises(ValueError, match="requires a fresh window"):
        batches.run(root, **args)
    assert not (root / "chunks").exists()


@pytest.mark.parametrize("confirmation, waiver, seed", [
    (True, reader.screen_duel.RT6_WINDOW, "3010010000"),
    (False, reader.screen_duel.RT6_CONFIRM_WINDOW, "3010000000"),
    (True, reader.screen_duel.RT6_CONFIRM_WINDOW, "3010020000"),
])
def test_rt6_waiver_refuses_wrong_stage_or_window(capsys, confirmation, waiver, seed):
    duel = reader.screen_duel
    argv = ["--arm", duel.RT6_ARM, "--rt6-screen-waiver", waiver,
            "--seed0", seed, "--deals", "1", "--out-root", "/unused",
            "--package-dir", "/unused", "--r55-inputs-sha256", "a" * 64, "--fit-settings-sha256", "b" * 64,
            "--init-sha256", "c" * 64, "--baseline-sha256", "c" * 64]
    if confirmation:
        argv.append("--confirmation")
    with pytest.raises(SystemExit) as error:
        duel.main(argv)
    assert error.value.code == 2
    assert "restricted to its registered stage and window" in capsys.readouterr().err
