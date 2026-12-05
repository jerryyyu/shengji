"""Exercise the student through the same snapshots, commit and pacing as both controls."""
import asyncio
import copy
from hashlib import sha256
import json
import os
from pathlib import Path

import numpy as np
import pytest

import rt5_udv_student_room as student
from dev.bd_declare_speed.distill_student import DeclareHead, ballot_features
from dev.bd_declare_speed.distill_teacher import actor_view
from shengji.engine.round import Round


def test_load_student_requires_the_pinned_passing_report(tmp_path):
    head = DeclareHead("trunk", np.zeros(1), np.ones(1), np.zeros((1, 1)), np.zeros(1),
                       np.zeros((2, 1)), np.zeros(2))
    fixture = dict(passed=True, admitted=256, agreement=0.99,
                   mean_positive_w64_regret=0.001, model_sha="trunk", head=head.to_payload())
    path = tmp_path / "report.json"
    raw = json.dumps(fixture).encode()
    path.write_bytes(raw)
    loaded = student.load_student(path, sha256(raw).hexdigest())
    assert copy.deepcopy(loaded) is loaded and not loaded.center.flags.writeable
    path.write_text(json.dumps({**fixture, "agreement": 0.97}))
    with pytest.raises(ValueError, match="size or seal differs"):
        student.load_student(path, sha256(raw).hexdigest())
    with pytest.raises(ValueError, match="held-out"):
        student.load_student(path, sha256(path.read_bytes()).hexdigest())
    fixture["head"]["output_bias"] = [0]
    path.write_text(json.dumps(fixture))
    with pytest.raises(ValueError, match="dimensions"):
        student.load_student(path, sha256(path.read_bytes()).hexdigest())


def _denoised_report(head):
    return dict(passed=True, admitted=256, agreement=0.896, mean_positive_w64_regret=0.009,
                model_sha=head.model_sha, head=head.to_payload(), architecture=[128, 128],
                regret_ceiling=0.009, input_manifests={
                    "original": student.ORIGINAL_LABELS_SHA,
                    "repeat": "a" * 64,
                    "panel": student.HELD_OUT_LABELS_SHA,
                })


def test_denoised_report_can_exceed_the_generic_metadata_limit(tmp_path):
    weights = np.full((128, 849), 0.123456789, dtype=np.float32)
    head = DeclareHead("trunk", np.zeros(849), np.ones(849), weights, np.zeros(128),
                       np.zeros((2, 128)), np.zeros(2), np.zeros((128, 128)), np.zeros(128))
    evidence = _denoised_report(head)
    report = tmp_path / "student.json"

    def load():
        raw = json.dumps(evidence).encode()
        assert 1 << 20 < len(raw) < student.STUDENT_REPORT_BYTES
        report.write_bytes(raw)
        return student.load_student(report, sha256(raw).hexdigest())

    loaded = load()
    assert copy.deepcopy(loaded) is loaded
    assert not loaded.second_weight.flags.writeable
    np.testing.assert_equal(loaded.predict(np.zeros((2, 849))), head.predict(np.zeros((2, 849))))
    evidence["mean_positive_w64_regret"] = 0.00901
    with pytest.raises(ValueError, match="held-out bar"):
        load()
    evidence["mean_positive_w64_regret"] = 0.009
    evidence["input_manifests"]["panel"] = "b" * 64
    with pytest.raises(ValueError, match="label manifests"):
        load()
    evidence["input_manifests"]["panel"] = student.HELD_OUT_LABELS_SHA
    evidence["head"]["second_weight"][0].pop()
    with pytest.raises(ValueError):
        load()


def test_only_the_exact_nominated_report_can_retain_an_offline_fail(monkeypatch):
    head = DeclareHead("trunk", np.zeros(849), np.ones(849), np.zeros((128, 849)), np.zeros(128),
                       np.zeros((2, 128)), np.zeros(2), np.zeros((128, 128)), np.zeros(128))
    evidence = _denoised_report(head)
    evidence.update(passed=False, mean_positive_w64_regret=0.020614)
    nominated = json.dumps(evidence).encode()
    monkeypatch.setattr(student, "NOMINATED_STUDENT_SHA256", sha256(nominated).hexdigest())
    assert student.parse_student_report(nominated).second_bias.size == 128
    with pytest.raises(ValueError, match="held-out bar"):
        student.parse_student_report(nominated + b"\n")


def _scale_report(head, worlds):
    report = _denoised_report(head)
    report.update(invalid=0, training_window=student.SCALE_TRAINING_WINDOW,
                  panel_window=student.SCALE_PANEL_WINDOW, variant="plain", epochs=8, schedule="shard",
                  train_shards=3, optimizer_steps=24, shard_order_seed=0,
                  reference_report_sha256=student.NOMINATED_STUDENT_SHA256,
                  input_manifests={"training": "a" * 64, "panel": student.SCALE_PANEL_SHA})
    if worlds:
        report.update(few_worlds=worlds, world_feature_seed=student.few_world.FEATURE_SEED)
    return report


@pytest.mark.parametrize("override,error", [
    ({"input_manifests": {"training": "a" * 64, "panel": "b" * 64}}, "panel or feature recipe"),
    ({"few_worlds": 8, "world_feature_seed": 0}, "panel or feature recipe"),
    ({"few_worlds": 4, "world_feature_seed": student.few_world.FEATURE_SEED}, "weights differ"),
    ({"passed": False}, "held-out bar"),
    ({"optimizer_steps": 8}, "panel or feature recipe"),
    ({"epochs": 60}, "panel or feature recipe"),
])
def test_scale_report_refuses_wrong_cohort_or_feature_shape(override, error):
    width = 128
    features = student.DENOISED_FEATURES
    head = DeclareHead(student.RT5_A_SHA256["UNIFIED"], np.zeros(features), np.ones(features),
                       np.zeros((width, features)), np.zeros(width), np.zeros((2, width)),
                       np.zeros(2), np.zeros((width, width)), np.zeros(width))
    valid = _scale_report(head, 0)
    assert student.parse_student_report(json.dumps(valid).encode()).model_sha == head.model_sha
    with pytest.raises(ValueError, match=error):
        student.parse_student_report(json.dumps({**valid, **override}).encode())


@pytest.mark.parametrize("worlds", [0, 4])
def test_student_and_both_controls_cover_paired_room_admissions(monkeypatch, tmp_path, worlds):
    inputs = os.environ.get("S208_R55_INPUTS")
    pair = os.environ.get("S208_RT5_PAIR")
    if not inputs or not pair:
        pytest.skip("set pinned R55 and RT5 fixture packages")
    directories = [Path(p) for p in inputs.split(os.pathsep)]
    recipe = json.loads(Path(pair).read_bytes())
    base = student.timing.build_sides(directories, recipe)
    full = base["full_w64"]
    trunk = full.make(1).unified_value_model
    rnd = Round("2", None)
    n = ballot_features(trunk, actor_view(rnd, 0, False),
                        [dict(banker=0, trump="flip", cards="PASS")]).shape[1]
    # An untrained first-option head exercises room plumbing without claiming strength.
    if worlds:
        n = student.FEW_WORLD_FEATURES
    head = DeclareHead(trunk.package_sha256, np.zeros(n), np.ones(n), np.zeros((128, n)),
                       np.zeros(128), np.zeros((2, 128)), np.zeros(2), np.zeros((128, 128)), np.zeros(128))
    report_path = tmp_path / "pilot.json"
    payload = _scale_report(head, worlds) if worlds else _denoised_report(head)
    raw = json.dumps(payload).encode()
    report_path.write_bytes(raw)
    sides = student.build_sides(directories, recipe, report_path, sha256(raw).hexdigest())
    srv = student.timing.timing.srv
    monkeypatch.setattr(srv, "DEAL_DELAY", 0)
    monkeypatch.setattr(srv, "BOT_DELAY", 0)

    async def capture():
        return [row async for row in student.collect(sides, 23, 2, tmp_path, tmp_path / "HOLD")]

    rows = asyncio.run(capture())
    report = student.summarize(rows, sides, 23, 2)
    assert report["incumbent_release"] == (56 if worlds else 55)
    assert report["incumbent_policy"] == sides["incumbent"].name
    assert report["agreement_vs_full_w64"]["matched"] > 0
    assert report["agreement_vs_incumbent"]["matched"] > 0
    assert report["diagnostic_only"] and not report["clears_150ms"]
    for arm in student.ARMS:
        assert report["timing"][arm]["declare_total"]["n"] == 4
        assert report["timing"][arm]["longest_gap"]["n"] == 4
    assert report["faults"] == {"incomplete": 0, "fallbacks": 0, "abandons": 0}

    candidate = next(r["row"] for r in rows if r["arm"] == "distilled"
                     and any(d["side"] == "ex" for d in r["row"]["declares"]))
    decision = next(d for d in candidate["declares"] if d["side"] == "ex")
    if worlds:
        assert decision["receipt"]["worlds"] == decision["receipt"]["worlds_completed"] == worlds
        decision["receipt"]["worlds_completed"] -= 1
    else:
        decision["receipt"]["head_sha"] = "wrong"
    with pytest.raises(ValueError, match="invalid distilled declaration receipt"):
        student.summarize(rows, sides, 23, 2)

    def fault(*_):
        raise ValueError("injected student scoring failure")

    monkeypatch.setattr(DeclareHead, "predict", fault)
    bad = asyncio.run(capture())
    assert any(d["fallback_reason"] == "error" for r in bad if r["arm"] == "distilled"
               for d in r["row"]["declares"] if d["side"] == "ex")
    with pytest.raises(ValueError, match="incomplete or faulted declaration"):
        student.summarize(bad, sides, 23, 2)


@pytest.mark.parametrize("worlds", [0, 4])
def test_paired_strength_reaches_the_sealed_reader(monkeypatch, tmp_path, worlds):
    import socket

    import rt5_udv_strength as strength
    import rt5_udv_strength_packet as packet
    from shengji.engine import fast

    inputs = os.environ.get("S208_R55_INPUTS")
    pair = os.environ.get("S208_RT5_PAIR")
    if not fast.is_active() or not inputs or not pair:
        pytest.skip("set compiled engine and pinned R55 and RT5 fixture packages")

    directories = inputs.split(os.pathsep)
    pair_path = Path(pair).resolve()
    recipe = json.loads(pair_path.read_bytes())
    base = student.timing.build_sides([Path(item) for item in directories], recipe)
    trunk = base["full_w64"].make(1).unified_value_model
    rnd = Round("2", None)
    width = ballot_features(trunk, actor_view(rnd, 0, False),
                            [dict(banker=0, trump="flip", cards="PASS")]).shape[1]
    if worlds:
        width = student.FEW_WORLD_FEATURES
    fixture = DeclareHead(trunk.package_sha256, np.zeros(width), np.ones(width),
                          np.zeros((128, width)), np.zeros(128), np.zeros((2, 128)), np.zeros(2),
                          np.zeros((128, 128)), np.zeros(128))
    head_report = tmp_path / "pilot.json"
    head_report.write_text(json.dumps(_scale_report(fixture, worlds) if worlds else _denoised_report(fixture)))
    root = tmp_path.resolve()
    seed = 23
    window = "distilled-strength-fixture"
    monkeypatch.setattr(packet.seeds, "load", lambda _: {
        "windows": [{"name": window, "purpose": "screen", "seed0": seed,
                     "clusters": 1, "span": [seed, seed + 1]}]
    })
    sha = packet._sha
    reader = Path(packet.__file__).resolve()
    srv = strength.room.srv
    source = {"adapter": sha(Path(student.__file__)), "scorer": sha(Path(student.scorer.__file__)),
              "actor_view": sha(Path(student.teacher.__file__)), "admission_trace": sha(Path(student.trace.__file__))}
    settings = {}
    if worlds:
        source["few_world"] = sha(Path(student.few_world.__file__))
        settings["few_worlds"] = worlds
    plan = dict(root=str(root), host=socket.gethostname(), seed0=seed, deals=1, window=window,
                reader=dict(name="codex", path=str(reader), sha256=sha(reader)),
                producer_sha256=sha(Path(strength.__file__)), room_sha256=sha(Path(strength.room.__file__)),
                runtime_sha256=sha(Path(srv.__file__)), pair_path=str(pair_path), pair_sha256=sha(pair_path),
                package_dirs=directories, deal_delay_seconds=0.001,
                bar=dict(lb95_min=-0.010, max_play_fault_share=1 if worlds else 0),
                student=dict(report_path=str(head_report), report_sha256=sha(head_report), source_sha256=source,
                             include_r56=True, **settings))
    reservation = root / "reservation.json"
    reservation.write_text(json.dumps(plan))
    pin = sha(reservation)
    terminal = asyncio.run(packet.capture(root, pin))
    result = packet.read(root, pin, terminal, "codex")
    assert result["paired_delta"]["n"] == result["vs_r56"]["paired_delta"]["n"] == 1
    assert terminal
    assert len(json.loads((root / "terminal.json").read_bytes())["tape_sha256"]) == 64
    assert result["changed_declares"]["total"] == 2
    assert result["work"]["distilled"]["ex"]["async_declare_tasks"] == 0
    assert result["work"]["distilled"]["ex"]["declare_admissions"] > 0

    records = [json.loads(line) for line in (root / "rooms.jsonl").read_text().splitlines()]
    sides = packet._sides(plan)
    if worlds:
        faulted = copy.deepcopy(records)
        faulted[0]["plays"][0]["belief_fallback"] = True
        assert strength.summarize(faulted, sides, seed, 1, max_play_fault_share=0)["verdict"] == "DEV_INVALID"
    wrong = copy.deepcopy(records)
    attempt = next(a for record in wrong if record["mode"] == "distilled"
                   for a in record["row"]["declare_admissions"] if a["receipt"].get("head_sha"))
    attempt["receipt"]["head_sha"] = "wrong"
    with pytest.raises(ValueError, match="invalid distilled declaration receipt"):
        strength.summarize(wrong, sides, seed, 1)
    with pytest.raises(ValueError, match="incomplete paired"):
        strength.summarize(records[:-1], sides, seed, 1)
    missing_commit = copy.deepcopy(records)
    missing_commit[0]["row"]["committed_declare_count"] += 1
    with pytest.raises(ValueError, match="incomplete declaration commits"):
        strength.summarize(missing_commit, sides, seed, 1)
    (root / "rooms.jsonl").unlink()
    assert packet.read(root, pin, terminal, "codex") == result


@pytest.mark.parametrize("worlds", [4, 8])
def test_frozen_few_world_bundle_builds_and_scores_in_an_isolated_guest(tmp_path, monkeypatch, worlds):
    import subprocess
    import sys
    import tarfile
    from types import SimpleNamespace

    import pack_fly_udv
    from shengji.engine import fast
    from dev.bd_declare_speed import scale_fit

    inputs = os.environ.get("S208_R55_INPUTS")
    pair = os.environ.get("S208_RT5_PAIR")
    if not inputs or not pair or not fast.activate():
        pytest.skip("set compiled engine and pinned R55 and RT5 fixture packages")
    repo = Path(__file__).resolve().parents[2]
    models = Path(inputs.split(os.pathsep)[0])
    pytest.importorskip("torch")
    feature_count = student.FEW_WORLD_FEATURES
    batch = tmp_path / "encoded.npz"
    features = np.zeros((2, feature_count), dtype=np.float32)
    features[1, 0] = 1
    np.savez(batch, features=features, lengths=[2], choices=[1], values=np.array([0, 1], dtype=np.float32))
    cache = [batch], 1, 2, np.zeros(feature_count, np.float32), np.ones(feature_count, np.float32)
    trunk = SimpleNamespace(package_sha256=student.RT5_A_SHA256["UNIFIED"])
    epochs = scale_fit.SCALE_SCHEDULE_EPOCHS["shard"]
    guard = lambda: None
    head = scale_fit.fit_cached(trunk, cache, width=128, epochs=epochs, schedule="shard",
                                regret_aware=False, guard=guard)
    # The held-out fields are fixture inputs. The weights are the fitter's actual export.
    evidence = _scale_report(head, worlds)
    evidence.update(train_shards=1, optimizer_steps=epochs,
                    train_metrics=scale_fit.evaluate_training_cache(head, cache, guard=guard))
    report = tmp_path / "head.json"
    raw = json.dumps(evidence).encode()
    report.write_bytes(raw)
    bundle = tmp_path / "guest.tgz"
    guest = tmp_path / "extracted"
    guest.mkdir()
    monkeypatch.setattr(pack_fly_udv, "GUEST_ROOT", guest)
    head_sha = sha256(raw).hexdigest()
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    monkeypatch.chdir(repo)
    pack_fly_udv.freeze(models, Path(pair), bundle, revision, student=(report, head_sha))
    with tarfile.open(bundle) as files:
        files.extractall(guest, filter="data")
    script = """
import json
from pathlib import Path
import random
import sys

guest, runtime, head_sha = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
worlds = int(sys.argv[4])
sys.path[:0] = [str(guest / "dev/s171"), str(guest / "dev/s170"), str(runtime), str(guest)]
from shengji import releases
from shengji.engine import fast
from shengji.engine.round import Round
import rt5_udv_student_room as student
from shengji.eval import served_config

assert fast.activate()
assert Path(student.few_world.__file__).is_relative_to(guest)
releases.RELEASES_DIR = guest / "server/releases"
served_config.FLY_TOML = guest / "fly.toml"
pair = json.loads((guest / "rt5-pair.json").read_bytes())
sides = student.build_sides([guest / "models"], pair, guest / "student-report.json", head_sha)
assert sides["incumbent"].name == releases.load(56)["bot_name"]
assert sides["incumbent"].make(17).unified_value_model.package_sha256 == student.RT5_A_SHA256["UNIFIED"]
bot = sides[student.STUDENT_ARM].make(17)
rnd = Round("2", None, random.Random(7))
rnd.hands[0] = ["S2"]
bot.decide_declare(rnd, 0)
record = student.receipt("declare", bot.last_declare_record)
assert student.valid_student_receipt(record, sides), record
assert record["worlds"] == record["worlds_completed"] == worlds
"""
    result = subprocess.run(
        [sys.executable, "-I", "-c", script, str(guest), str(repo / "server"), head_sha, str(worlds)],
        cwd=guest, capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stdout + result.stderr
