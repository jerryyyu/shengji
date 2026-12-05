import json
from hashlib import sha256
import shutil

import pytest

import rt5_udv_student_evidence as evidence
from shengji import releases
from shengji.luna.benchmark_readout_receipt import run_once


def write(path, value):
    data = json.dumps(value).encode()
    path.write_bytes(data)
    return sha256(data).hexdigest()


def prepare(tmp_path, *, other_head=False, lb=-0.004, cpu=True, p99=0.110, strength_deals=3920, change_timing=None,
            incumbent=None):
    model = "0" * 64
    pilot = tmp_path / "pilot.json"
    selected = write(pilot, dict(
        passed=True, admitted=280, agreement=0.99, mean_positive_w64_regret=0.003,
        model_sha=model, head=dict(model_sha=model, center=[0], scale=[1],
                                   hidden_weight=[[0]], hidden_bias=[0],
                                   output_weight=[[0], [0]], output_bias=[0, 0]),
    ))

    strength = tmp_path / "strength"
    strength.mkdir()
    reader = dict(name="codex", path="/reviewed/strength", sha256="1" * 64)
    bar = dict(lb95_min=-0.010, max_play_fault_share=0.0001)
    reservation = write(strength / "reservation.json", dict(
        root=str(strength), reader=reader, bar=bar, deals=strength_deals,
        student=dict(report_sha256=("2" * 64 if other_head else selected)),
    ))
    terminal = write(strength / "terminal.json", dict(status="LANE DONE", reservation_sha256=reservation))
    run_once(strength / "readout", dict(root=str(strength), reader=reader,
                                      reservation_sha256=reservation, terminal_sha256=terminal),
             lambda: dict(verdict="PASS", bar=bar, paired_delta=dict(n=strength_deals, ci95=[lb, 0.02]),
                          work={}))

    fly = tmp_path / "fly"
    fly.mkdir()
    timing_reader = dict(name="codex", path="/reviewed/fly", sha256="3" * 64)
    plan_sha = write(fly / "plan.json", dict(mode="student", student_sha256=selected,
                                           reader=timing_reader, count=300, shards=[dict(machine="abc")]))
    timings = {army: dict(admitted=dict(n=1000, p99=p99),
                          declare_total=dict(n=600, p99=0.5),
                          longest_gap=dict(n=600, p99=0.3), deal_total=dict(n=600, p99=20),
                          card_gap=dict(n=59400, p99=0.25)) for army in evidence.student.ARMS}
    if change_timing is not None:
        key, fields = change_timing
        timings["distilled"][key].update(fields)
    agreement = dict(matched=950, changed=4, unmatched=50)
    pacing = (dict(keeps_r55_deal_pace=True) if incumbent is None
              else dict(incumbent_release=56, incumbent_policy=incumbent, keeps_r56_deal_pace=True))
    run_once(fly / "readout", dict(root=str(fly), reader=timing_reader, cohort_sha256=plan_sha),
             lambda: dict(mode="student", deals=300, cohort_sha256=plan_sha, timing=timings,
                          agreement_vs_full_w64=agreement, agreement_vs_incumbent=agreement,
                          diagnostic_only=not cpu, clears_150ms=True, **pacing,
                          timing_cpu_evidence=[dict(machine="abc")] if cpu else [],
                          faults=dict(incomplete=0, fallbacks=0, abandons=0)))
    return (pilot, selected, strength, reservation, terminal, fly, plan_sha)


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


@pytest.mark.parametrize("kind", ["r55", "wrong-r56", "served-r56"])
def test_scale_timing_requires_the_exact_served_r56_incumbent(tmp_path, kind):
    actual = releases.load(56)["bot_name"]
    incumbent = {"r55": None, "wrong-r56": "another-policy", "served-r56": actual}[kind]
    _, student, *_, fly, plan = prepare(tmp_path, incumbent=incumbent)
    if kind == "served-r56":
        assert evidence._timing(fly, plan, student, release=56)["passed"]
    else:
        with pytest.raises(ValueError, match="different (incumbent release|R56 policy)"):
            evidence._timing(fly, plan, student, release=56)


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
