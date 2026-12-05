import json
from hashlib import sha256
from pathlib import Path
import shutil

import pytest

import rt5_udv_student_evidence as evidence
from shengji.luna.benchmark_readout_receipt import run_once


def write(path, value):
    data = json.dumps(value).encode()
    path.write_bytes(data)
    return sha256(data).hexdigest()


def prepare(tmp_path, *, other_head=False, lb=-0.004, cpu=True, p99=0.110, strength_deals=3920, change_timing=None,
            joint_strength_sha=None, joint_timing_sha=None, joint_pace=True, paired_r56=True, pilot_data=None,
            strength_joint_paths=True):
    model = "0" * 64
    pilot = tmp_path / "pilot.json"
    selected = write(pilot, pilot_data if pilot_data is not None else dict(
        passed=True, admitted=280, agreement=0.99, mean_positive_w64_regret=0.003,
        model_sha=model, head=dict(model_sha=model, center=[0], scale=[1],
                                   hidden_weight=[[0]], hidden_bias=[0],
                                   output_weight=[[0], [0]], output_bias=[0, 0]),
    ))

    strength = tmp_path / "strength"
    strength.mkdir()
    reader = dict(name="codex", path="/reviewed/strength", sha256="1" * 64)
    bar = dict(lb95_min=-0.010, max_play_fault_share=0.0001)
    spec = dict(report_sha256=("2" * 64 if other_head else selected))
    contrast = {}
    if joint_strength_sha is not None:
        spec.update(include_r56=True, source_sha256=dict(joint_candidate=joint_strength_sha))
        if strength_joint_paths:
            spec["joint_artifacts"] = ["/sealed/package.npz", "/sealed/head.json"]
        if paired_r56:
            contrast["vs_r56"] = dict(paired_delta=dict(n=strength_deals))
    reservation = write(strength / "reservation.json", dict(
        root=str(strength), reader=reader, bar=bar, deals=strength_deals,
        student=spec,
    ))
    terminal = write(strength / "terminal.json", dict(status="LANE DONE", reservation_sha256=reservation))
    run_once(strength / "readout", dict(root=str(strength), reader=reader,
                                      reservation_sha256=reservation, terminal_sha256=terminal),
             lambda: dict(verdict="PASS", bar=bar, paired_delta=dict(n=strength_deals, ci95=[lb, 0.02]),
                          work={}, **contrast))

    fly = tmp_path / "fly"
    fly.mkdir()
    timing_reader = dict(name="codex", path="/reviewed/fly", sha256="3" * 64)
    plan = dict(mode="student", student_sha256=selected, reader=timing_reader, count=300,
                shards=[dict(machine="abc")])
    pace = dict(keeps_r55_deal_pace=True)
    if joint_timing_sha is not None:
        plan["joint_candidate_sha256"] = joint_timing_sha
        pace = dict(keeps_r56_deal_pace=True) if joint_pace else pace
    plan_sha = write(fly / "plan.json", plan)
    timings = {army: dict(admitted=dict(n=1000, p99=p99),
                          declare_total=dict(n=600, p99=0.5),
                          longest_gap=dict(n=600, p99=0.3), deal_total=dict(n=600, p99=20),
                          card_gap=dict(n=59400, p99=0.25)) for army in evidence.student.ARMS}
    if change_timing is not None:
        key, fields = change_timing
        timings["distilled"][key].update(fields)
    agreement = dict(matched=950, changed=4, unmatched=50)
    run_once(fly / "readout", dict(root=str(fly), reader=timing_reader, cohort_sha256=plan_sha),
             lambda: dict(mode="student", deals=300, cohort_sha256=plan_sha, timing=timings,
                          agreement_vs_full_w64=agreement, agreement_vs_incumbent=agreement,
                          diagnostic_only=not cpu, clears_150ms=True, **pace,
                          timing_cpu_evidence=[dict(machine="abc")] if cpu else [],
                          faults=dict(incomplete=0, fallbacks=0, abandons=0)))
    return (pilot, selected, strength, reservation, terminal, fly, plan_sha)


def joint_export(tmp_path):
    import torch
    from dev.bd_declare_speed import joint_candidate as joint
    from shengji.train import unified_readout as ur
    arch = dict(d=32, heads=4, enc_layers=1, xattn_layers=1, x_hidden=32, card_self_attn=True)
    model = ur.build(arch, dict(dp=8, dc=12, width=24, hidden=40, blocks=2), declare_width=8)
    checkpoint = tmp_path / "selected.pt"
    terminal = "1" * 64
    lineage = dict(model_sha=joint.MODEL_SHA, legs=[["store", "terminal", terminal]],
                   excluded_keys=["holdout", "2" * 64], play_holdout_checked=True)
    torch.save(dict(schema=ur.CKPT_SCHEMA, model=model.state_dict(), config=model.config,
                    run=dict(declare=lineage)), checkpoint)
    package, head = tmp_path / "joint.npz", tmp_path / "head.json"
    assert ur.main(["export", "--ckpt", str(checkpoint), "--out", str(tmp_path / "play.npz"),
                    "--temperature", "1.0", "--declare-package-out", str(package),
                    "--declare-out", str(head)]) == 0
    window, _, _, keys = joint.SUCCESSOR_RESERVATION
    report = dict(schema=joint.REPORT_SCHEMA, passed=True, invalid=0, admitted=256, agreement=.99,
                  mean_positive_w64_regret=.001, regret_ceiling=joint.REGRET_CEILING,
                  teacher_sha256=joint.MODEL_SHA, panel_window=window, panel_deal_keys_sha256=keys,
                  panel_manifest_sha256="3" * 64, rt6_terminal_sha256=[terminal],
                  model_sha=sha256(package.read_bytes()).hexdigest(), head_sha256=sha256(head.read_bytes()).hexdigest())
    return (package, head), report


def test_combines_only_saved_reports_for_the_same_passing_student(tmp_path):
    args = prepare(tmp_path)
    result = evidence.compare(*args)
    assert result["passes_strength_and_fly"] and result["student_sha256"] == args[1]
    assert result["fly"]["timing"]["distilled"]["admitted"]["p99"] == 0.110
    assert result["strength"]["paired_delta"]["n"] == 3920
    (args[5] / "READOUT.HOLD").touch()
    with pytest.raises(ValueError, match="HOLD"):
        evidence.compare(*args)


def test_refuses_strength_result_from_a_different_student(tmp_path):
    args = prepare(tmp_path, other_head=True)
    with pytest.raises(ValueError, match="selected student"):
        evidence.compare(*args)


@pytest.mark.parametrize("case", ["valid", "wrong_loader", "missing_r56_strength", "legacy_pace"])
def test_joint_acceptance_uses_the_r56_plan_and_existing_sealed_reports(tmp_path, monkeypatch, case):
    from dev.bd_declare_speed import joint_candidate

    loader_sha = sha256(Path(joint_candidate.__file__).read_bytes()).hexdigest()
    if case == "valid":
        artifacts, report = joint_export(tmp_path)
    else:
        artifacts, report = (tmp_path / "package.npz", tmp_path / "head.json"), None
    args = prepare(tmp_path, joint_strength_sha=loader_sha, pilot_data=report,
                   joint_timing_sha="a" * 64 if case == "wrong_loader" else loader_sha,
                   joint_pace=case != "legacy_pace", paired_r56=case != "missing_r56_strength")
    if case != "valid":
        monkeypatch.setattr(evidence.student, "load_candidate", lambda *args: None)
    if case in ("wrong_loader", "missing_r56_strength"):
        with pytest.raises(ValueError, match="joint candidate loader|paired R56 contrast"):
            evidence.compare(*args, joint_artifacts=artifacts)
    else:
        result = evidence.compare(*args, joint_artifacts=artifacts)
        assert result["fly"]["incumbent_release"] == 56
        assert result["passes_strength_and_fly"] is (case == "valid")


@pytest.mark.parametrize("case", ["wrong_strength_loader", "legacy_strength", "joint_strength_as_legacy"])
def test_join_refuses_mismatched_strength_identity(tmp_path, monkeypatch, case):
    from dev.bd_declare_speed import joint_candidate

    loader_sha = sha256(Path(joint_candidate.__file__).read_bytes()).hexdigest()
    timing_sha = None if case == "joint_strength_as_legacy" else loader_sha
    args = prepare(tmp_path, joint_strength_sha="a" * 64 if case == "wrong_strength_loader" else loader_sha,
                   joint_timing_sha=timing_sha, strength_joint_paths=case != "legacy_strength")
    artifacts = None if timing_sha is None else (tmp_path / "package.npz", tmp_path / "head.json")
    if artifacts is not None:
        monkeypatch.setattr(evidence.student, "load_candidate", lambda *args: None)
    with pytest.raises(ValueError, match="strength reservation differs from the joint candidate loader"):
        evidence.compare(*args, joint_artifacts=artifacts)


@pytest.mark.parametrize("fault", [
    dict(lb=-0.010), dict(cpu=False), dict(p99=0.151), dict(strength_deals=3919),
])
def test_a_pass_label_does_not_override_the_acceptance_bars(tmp_path, fault):
    assert not evidence.compare(*prepare(tmp_path, **fault))["passes_strength_and_fly"]


@pytest.mark.parametrize("metric,p99", [("card_gap", 0.251), ("longest_gap", 0.301), ("deal_total", 20.1)])
def test_a_pacing_pass_label_cannot_override_a_measured_regression(tmp_path, metric, p99):
    args = prepare(tmp_path, change_timing=(metric, {"p99": p99}))
    assert not evidence.compare(*args)["passes_strength_and_fly"]


@pytest.mark.parametrize("metric", ["declare_total", "longest_gap", "deal_total", "card_gap"])
def test_a_paired_metric_requires_coverage_of_the_reserved_rounds(tmp_path, metric):
    args = prepare(tmp_path, change_timing=(metric, {"n": 1}))
    with pytest.raises(ValueError, match=f"invalid paired Fly metric {metric}"):
        evidence.compare(*args)


def test_nominated_strength_must_cover_the_paired_r56_comparison(tmp_path, monkeypatch):
    args = prepare(tmp_path)
    monkeypatch.setattr(evidence.student, "NOMINATED_STUDENT_SHA256", args[1])
    with pytest.raises(ValueError, match="paired R56 contrast"):
        evidence.compare(*args)


def test_compares_transported_strength_summary_using_original_claim(tmp_path):
    args = prepare(tmp_path)
    pilot, student, original, reservation_sha, terminal_sha, fly, plan_sha = args
    local = tmp_path / "ultra-summary"
    (local / "readout").mkdir(parents=True)
    for name in ("reservation.json", "terminal.json", "readout/receipt.json", "readout/result.json"):
        shutil.copyfile(original / name, local / name)
    transported = (pilot, student, local, reservation_sha, terminal_sha, fly, plan_sha)
    receipt_sha = sha256((original / "readout/receipt.json").read_bytes()).hexdigest()
    with pytest.raises(ValueError, match="strength reservation"):
        evidence.compare(*transported)
    transfer = (str(original), receipt_sha)
    assert evidence.compare(*transported, strength_transfer=transfer) == evidence.compare(*args)
    with pytest.raises(ValueError, match="strength reservation"):
        evidence.compare(*transported, strength_transfer=(str(local), receipt_sha))
    with pytest.raises(ValueError, match="seal differs"):
        evidence.compare(*transported, strength_transfer=(str(original), "0" * 64))
    receipt = local / "readout/receipt.json"
    recorded = json.loads(receipt.read_bytes())
    recorded["identity"]["root"] = str(local)
    rewritten_sha = write(receipt, recorded)
    with pytest.raises(ValueError, match="different run or reader"):
        evidence.compare(*transported, strength_transfer=(str(original), rewritten_sha))
