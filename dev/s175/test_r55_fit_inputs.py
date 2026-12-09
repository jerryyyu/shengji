import json
import shutil
from pathlib import Path
import subprocess
import sys

import pytest
import torch

from shengji.train import belief_history, belief_labels, belief_seq, unified_readout, unified_seq

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server" / "tests"))
from tests.test_unified_seq import extract_dir, synthetic_cluster, write_store
from tests.test_unified_readout import _readout_ckpt

import heldout_loss
import r55_fit_inputs
import matched_recipe
import screen_duel
import screen_export
import post_fit
import post_fit_plan


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(value).encode()
    path.write_bytes(raw)
    return r55_fit_inputs.digest(raw)


def _seal_leg(root, number, seed, *, materialize=False, deals=1):
    store, extract = root / "store", root / "rt4-extract"
    run_id = f"syn-{seed}"
    source = {"schema": "shengji-trajectory-manifest-v1"}
    if materialize:
        write_store(store, [synthetic_cluster(s) for s in range(seed, seed + deals)], seed0=seed)
        source = json.loads((store / "manifest.json").read_bytes())
        extract_dir(store, extract, calib=.06, test=.04)
        labels = json.loads((extract / "manifest.json").read_bytes())
        history = json.loads((extract / "hist/manifest.json").read_bytes())
    else:
        labels = {"schema": belief_labels.SCHEMA, "status": "complete", "stores": [str(store)],
                  "chunks": [{"files": {"train": {"file": "train-0.npz", "rows": 24, "sha256": "a" * 64}}}],
                  "split": {"calib": .06, "test": .04, "salt": belief_labels.SPLIT_SALT},
                  "cluster_stride": 1, "cluster_offset": 0, "max_clusters_per_store": None,
                  "sampler": {"worlds": 0},
                  "excluded_clusters": [], "failed_clusters": []}
        label_sha = _write(extract / "manifest.json", labels)
        history = {"schema": belief_history.SCHEMA, "source_extract_manifest_sha256": label_sha,
                   "store": str(store), "files": {"train-0.npz": "b" * 64}, "rows": 24, "rounds": 2}
        _write(extract / "hist/manifest.json", history)
    rows = history["rows"]
    source.update(run_id=run_id, seed0=seed, rounds=2 * deals, clusters=deals, counts={"decisions": rows},
                  seed_window={"span": [seed, seed + deals]})
    source_sha = _write(store / "manifest.json", source)
    spec_path = root / f"leg{number:02}.json"
    witness_path = root / "extract.out"
    if root.name == "codex-r55-tranche1-leg02-v1":
        _write(spec_path, {"original": True})
        spec_path = root / "leg02.merged.json"
    if root.name == "codex-r55-tranche1-leg09-v1":
        _write(spec_path, {"original": True})
        witness_path.touch()
        spec_path = root / "leg09-resume1.json"
        witness_path = root / "post1/extract.out"
    spec_sha = _write(spec_path, {"output": str(store), "seed": seed, "rounds": 2 * deals})
    terminal_pin = _write(root / "store.terminal.2.json", {
        "status": "completed", "returncode": 0, "lock_retained": False, "spec_sha256": spec_sha,
        "leg_seal": {"manifest_sha256": source_sha, "run_id": run_id, "seed0": seed, "rounds": 2 * deals},
    })
    _write(witness_path, {
        "status": "PASS", "terminal_sha256": terminal_pin, "store": str(store), "out": str(extract),
        "cluster_stride": 1, "cluster_offset": 0, "required_eval_rows": "all", "excluded_clusters": 0,
        "consumer_rows": rows, "split_rows": r55_fit_inputs._split_coverage(labels, history),
        "trajectory_quality": {"status": "PASS", "terminal_sha256": terminal_pin, "run_id": run_id,
                                  "rounds": 2 * deals, "play_rows": rows},
    })


def _fit_status(fit, init_sha):
    joint = fit / "best.pt"
    timestamp = "2026-01-01T00:00:00Z"
    (fit / "status.log").write_text(
        f"{timestamp} UTR START init=readout-ckpt:{init_sha}\n"
        f"{timestamp} UTR DONE best={joint} sha256={unified_seq.sha256_file(joint)}\n"
    )


def _polish_status(fit, best_epoch, *, epochs=post_fit.POLISH_EPOCHS):
    joint_sha = unified_seq.sha256_file(fit / "best.pt")
    polish_sha = unified_seq.sha256_file(fit / "polish/best.pt")
    timestamp = "2026-01-01T00:00:00Z"
    weighted = bool(json.loads((fit / "run.json").read_text()).get("corpus_weight"))
    (fit / "polish/status.log").write_text(
        f"{timestamp} POLISH START shards=1 epochs={epochs} body_params=16 ckpt={joint_sha} "
        f"corpus_weighted={weighted} init calib {{}}\n"
        f"{timestamp} POLISH DONE best_epoch={best_epoch} calib {{}} sha256={polish_sha}\n"
    )


CPU_A_READER_FIXTURE = """
from pathlib import Path
import runpy
import sys

script, prohibited, *argv = sys.argv[1:]
prohibited = Path(prohibited)

def watch(method):
    def guarded(path, *args, **kwargs):
        assert not path.is_relative_to(prohibited), "reader accessed arm B"
        return method(path, *args, **kwargs)
    return guarded

for name in ("open", "stat", "lstat"):
    setattr(Path, name, watch(getattr(Path, name)))
sys.argv = [script, *argv]
runpy.run_path(script, run_name="__main__")
"""


@pytest.mark.parametrize("epoch", [0, 4])
def test_sealed_cpu_arm_a_heldout_cli_excludes_arm_b(tmp_path, monkeypatch, epoch):
    monkeypatch.setattr(r55_fit_inputs, "LEG_DEALS", 1)
    monkeypatch.setattr(r55_fit_inputs, "LEG_ROUNDS", 2)
    seeds = r55_fit_inputs.TRANCHE_SEEDS
    monkeypatch.setattr(r55_fit_inputs, "TRANCHE_SEEDS", (*seeds[:-1], seeds[-1] + 1))
    fleet = tmp_path / "fleet"
    legs = list(r55_fit_inputs.legs(fleet))
    holdouts = [str(root / "rt4-extract") for root, _, _, heldout in legs if heldout]
    for root, number, seed, heldout in legs:
        _seal_leg(root, number, seed, materialize=heldout)
    pins = tmp_path / "pins.json"
    corpus_sha = _write(pins, r55_fit_inputs.capture(fleet))
    output = fleet / "fit"
    r55_fit_inputs.bind_fit(output, corpus_sha)

    baseline = _readout_ckpt(tmp_path, seed=31)
    saved = torch.load(baseline, weights_only=True)
    saved["run"] = {"data": [str(tmp_path / "legacy")], "calib_data": [str(tmp_path / "calib")]}
    torch.save(saved, baseline)
    init_sha = unified_seq.sha256_file(baseline)
    fit = output / "A"
    joint = fit / "best.pt"
    recipe = dict(saved["run"], device="mps")
    _write(fit / "run.json", recipe)
    saved["run"] = recipe
    torch.save(saved, joint)
    _fit_status(fit, init_sha)
    fit_sha = post_fit.settings_digest(recipe)

    selected = fit / "polish/selected.pt"
    selected.parent.mkdir()
    best = selected.parent / "best.pt"

    def seal_polish(*, cpu_corun):
        saved["run"] = dict(recipe, polish=post_fit.polish_settings(joint, recipe, cpu_corun=cpu_corun))
        saved["calib"] = {"polish_epoch": epoch}
        torch.save(saved, best)
        selected.write_bytes((best if epoch else joint).read_bytes())
        _polish_status(fit, epoch)

    seal_polish(cpu_corun=True)
    report = output / heldout_loss.CPU_A_REPORT_NAME
    argv = [
        "--cpu-corun", "--baseline", str(baseline), "--baseline-sha256", init_sha,
        "--candidate", str(selected), "--fit-settings-sha256", fit_sha, "--data", *holdouts,
        "--fleet", str(fleet), "--out-root", str(output), "--r55-inputs", str(pins),
        "--r55-inputs-sha256", corpus_sha, "--output", str(report),
    ]
    entry = [sys.executable, "-BP", "-c", CPU_A_READER_FIXTURE, heldout_loss.__file__, str(output / "B")]
    if epoch:
        wrong_arm = [str(output / "B/polish/selected.pt") if word == str(selected) else word for word in argv]
        invalid = subprocess.run([*entry, *wrong_arm], capture_output=True, text=True)
        assert invalid.returncode and "requires the local arm A selection" in invalid.stderr
        seal_polish(cpu_corun=False)
        invalid = subprocess.run([*entry, *argv], capture_output=True, text=True)
        assert invalid.returncode and "completed polish settings or winning epoch differ" in invalid.stderr
        assert not report.exists()
        seal_polish(cpu_corun=True)
    run = subprocess.run([*entry, *argv], capture_output=True, text=True, check=True)
    result = json.loads(run.stdout)
    assert report.read_text() == run.stdout
    assert result["schema"] == heldout_loss.CPU_A_REPORT_SCHEMA
    assert result["r55_inputs_sha256"] == corpus_sha and result["baseline_sha256"] == init_sha
    assert list(result["rows_by_extract"]) == holdouts
    identity = heldout_loss.selection_identity(selected, unified_seq.sha256_file(selected), epoch, fit_sha, init_sha)
    assert result["arms"] == {"A": identity}
    assert all(head["deals"] == 2 for head in result["candidates"][str(selected)].values())
    assert result["offline_pass"] == {"A": False}
    joint_report = output / heldout_loss.REPORT_NAME
    assert not joint_report.exists()
    joint_report.write_text(run.stdout)
    with pytest.raises(ValueError, match="differs from the matched corpus or baseline"):
        heldout_loss.require_passing_report(output, "A", identity, corpus_sha, init_sha)

    seal_polish(cpu_corun=False)
    local_fleet = tmp_path / "mini-fleet"
    relocated = local_fleet / "fit"
    for holdout in holdouts:
        leg = Path(holdout).parent
        copy = local_fleet / leg.name
        shutil.copytree(leg, copy)
        for shard in (copy / "store" / "shards").glob("cluster-*.jsonl"):
            shard.unlink()
    shutil.copytree(output / "A", relocated / "A")
    shutil.copyfile(output / "r55-fit-inputs.sha256", relocated / "r55-fit-inputs.sha256")
    a_report = relocated / heldout_loss.A_REPORT_NAME
    relocated_selected = relocated / "A/polish/selected.pt"
    replacements = {
        "--cpu-corun": "--arm-a-only",
        str(output): str(relocated),
        str(report): str(a_report),
        str(selected): str(relocated_selected),
        str(fleet): str(local_fleet),
        **{path: str(local_fleet / Path(path).parent.name / "rt4-extract") for path in holdouts},
    }
    a_argv = [replacements.get(word, word) for word in argv]
    a_entry = [*entry[:-1], str(relocated / "B")]
    invalid = subprocess.run([*a_entry, *a_argv, "--source-root", str(tmp_path / "wrong")],
                             capture_output=True, text=True)
    assert invalid.returncode and "expected a completed fit from the pinned initializer" in invalid.stderr
    run = subprocess.run([*a_entry, *a_argv, "--source-root", str(output)],
                         capture_output=True, text=True, check=True)
    rt5_a = json.loads(run.stdout)
    assert rt5_a["schema"] == heldout_loss.A_REPORT_SCHEMA
    assert set(rt5_a["arms"]) == {"A"} and rt5_a["offline_pass"] == {"A": False}
    with pytest.raises(ValueError, match="did not clear the offline bar"):
        heldout_loss.require_passing_report(
            relocated, "A", rt5_a["arms"]["A"], corpus_sha, init_sha, arm_a_only=True,
        )
    moved_identity = dict(rt5_a["arms"]["A"], selected=str(tmp_path / "moved/A/polish/selected.pt"))
    with pytest.raises(ValueError, match="differs from the selected fit"):
        heldout_loss.require_passing_report(relocated, "A", moved_identity, corpus_sha, init_sha, arm_a_only=True)
    with pytest.raises(ValueError, match="did not clear the offline bar"):
        heldout_loss.require_passing_report(
            relocated, "A", moved_identity, corpus_sha, init_sha,
            arm_a_only=True, report_selected=relocated_selected,
        )
    with pytest.raises(ValueError, match="differs from the selected fit"):
        heldout_loss.require_passing_report(
            relocated, "A", dict(moved_identity, selected_sha256="f" * 64), corpus_sha, init_sha,
            arm_a_only=True, report_selected=relocated_selected,
        )
    with pytest.raises(ValueError, match="cannot qualify arm B"):
        heldout_loss.require_passing_report(
            relocated, "B", rt5_a["arms"]["A"], corpus_sha, init_sha, arm_a_only=True,
        )


    if epoch:
        b_fit = output / "B"
        b_fit.mkdir()
        (tmp_path / "init-b").mkdir()
        b_init = _readout_ckpt(tmp_path / "init-b", seed=45)
        b_pin = unified_seq.sha256_file(b_init)
        b_recipe = dict(recipe, init_readout_ckpt=str(b_init))
        _write(b_fit / "run.json", b_recipe)
        saved["run"] = b_recipe
        b_joint = b_fit / "best.pt"
        torch.save(saved, b_joint)
        _fit_status(b_fit, b_pin)
        b_selected = b_fit / "polish/selected.pt"
        b_selected.parent.mkdir()
        b_best = b_selected.parent / "best.pt"
        saved["run"] = dict(b_recipe, polish=post_fit.polish_settings(b_joint, b_recipe))
        saved["calib"] = {"polish_epoch": epoch}
        torch.save(saved, b_best)
        b_selected.write_bytes(b_best.read_bytes())
        _polish_status(b_fit, epoch)
        shutil.copytree(b_fit, relocated / "B")
        b_report = relocated / heldout_loss.B_REPORT_NAME
        b_argv = [
            {"--arm-a-only": "--arm-b-only", str(a_report): str(b_report), fit_sha: post_fit.settings_digest(b_recipe),
             str(relocated_selected): str(relocated / "B/polish/selected.pt")}.get(word, word)
            for word in a_argv
        ]
        b_entry = [*entry[:-1], str(relocated / "A")]
        run = subprocess.run([*b_entry, *b_argv, "--source-root", str(output), "--medium-init-sha256", b_pin],
                             capture_output=True, text=True, check=True)
        rt5_b = json.loads(run.stdout)
        assert rt5_b["schema"] == heldout_loss.B_REPORT_SCHEMA and set(rt5_b["arms"]) == {"B"}
        assert rt5_b["arms"]["B"]["init_sha256"] == b_pin and rt5_b["baseline_sha256"] == init_sha
        assert list(rt5_b["rows_by_extract"]) == list(rt5_a["rows_by_extract"])
        assert rt5_b["offline_pass"] == {"B": False}
        with pytest.raises(ValueError, match="did not clear the offline bar"):
            heldout_loss.require_passing_report(relocated, "B", rt5_b["arms"]["B"], corpus_sha, init_sha,
                                               arm_b_only=True)

    for holdout in holdouts:
        for shard in (Path(holdout).parent / "store/shards").glob("cluster-*.jsonl"):
            shard.unlink()
    local_report = output / heldout_loss.A_REPORT_NAME
    local_argv = [{"--cpu-corun": "--arm-a-only", str(report): str(local_report)}.get(word, word) for word in argv]
    invalid = subprocess.run([*entry, *local_argv], capture_output=True, text=True, check=False)
    assert invalid.returncode and "no cluster shards" in invalid.stderr
    assert not local_report.exists()
    run = subprocess.run([*entry, *local_argv, "--sidecar-only"], capture_output=True, text=True, check=True)
    local = json.loads(run.stdout)
    assert local["rows_by_extract"] == {original: rt5_a["rows_by_extract"][copied]
                                        for original, copied in zip(holdouts, rt5_a["rows_by_extract"], strict=True)}
    assert local["candidates"][str(selected)] == rt5_a["candidates"][str(relocated_selected)]


def test_matched_fit_rechecks_captured_leg_inputs_on_each_entry(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(r55_fit_inputs, "LEG_DEALS", 1)
    monkeypatch.setattr(r55_fit_inputs, "LEG_ROUNDS", 2)
    fleet = tmp_path / "fleet"
    legs = list(r55_fit_inputs.legs(fleet))
    for idx, (root, number, seed, _) in enumerate(legs):
        _seal_leg(root, number, seed, materialize=(idx == 0))
    # Training CLI dispatches the actual loader boundary without fitting a model.
    fit_calls = []
    precision = []
    modes = []

    def inspect_fit(args):
        new_inputs = [p for p in args.data if Path(p).is_relative_to(fleet)]
        assert new_inputs == [str(leg / "rt4-extract") for leg, _, _, heldout in legs if not heldout]
        [entry] = unified_seq.entries_for(new_inputs[:1], "train")
        index = unified_seq.OutcomeIndex()
        part = unified_seq.load_unified_part(entry, belief_seq._Verified(), index)
        assert len(part["X"]) == entry["rows"]
        fit_calls.append(args.out)
        precision.append(args.bf16)
        modes.append((args.bf16, args.fused_adamw, args.require_finite_grad))
        return 3

    monkeypatch.setattr(unified_readout, "train", inspect_fit)
    monkeypatch.setattr(matched_recipe, "init_digest", lambda path, medium: "b" * 64 if medium else "a" * 64)
    baseline = tmp_path / "rt4.json"
    base_args = unified_readout.build_parser().parse_args([
        "train", "--data", str(tmp_path / "fit"), "--calib-data", str(tmp_path / "calib"), "--out", "old",
        "--init-readout-ckpt", "rt4.pt", "--corpus-weight", f"{tmp_path / 'fit'}=q:0.5",
    ])
    monkeypatch.setattr(matched_recipe, "RECIPE_SHA256", _write(baseline, unified_readout._run_identity(base_args)))
    assert matched_recipe.main(["--fleet", str(fleet), "--capture-inputs"]) == 0
    captured = capsys.readouterr().out
    pins = tmp_path / "pins.json"
    pins.write_text(captured)
    pin = r55_fit_inputs.digest(captured.encode())
    assert len(json.loads(captured)) == 50
    out = tmp_path / "out"
    plan_args = ["--rt4-recipe", str(baseline), "--fleet", str(fleet),
                 "--small-init", str(tmp_path / "small.pt"), "--medium-init", str(tmp_path / "medium.pt"),
                 "--out-root", str(out), "--device", "cpu"]
    assert matched_recipe.main(plan_args) == 0
    preview = json.loads(capsys.readouterr().out)
    assert list(preview["fit_settings"]) == ["A", "B"]
    assert not {"arms", "fit_commands", "heldout_comparison"} & preview.keys() and not out.exists()
    plan_args.extend(["--r55-inputs", str(pins), "--r55-inputs-sha256", pin])
    assert matched_recipe.main(plan_args) == 0
    plan = json.loads(capsys.readouterr().out)
    runs = {arm: argv[1:] for arm, argv in plan["fit_commands"].items()}
    for arm, command in plan["screen_exports"].items():
        assert command == ["dev/s175/screen_export.py", "--out-root", str(out), "--arm", arm,
                           "--r55-inputs-sha256", pin, "--fit-settings-sha256",
                           post_fit.settings_digest(plan["fit_settings"][arm]),
                           "--init-sha256", plan["init_sha256"][arm]]
        assert plan["screen_duel_words"][arm] == [*command, "--duel-words", "--baseline-sha256", "a" * 64]
        assert plan["screen_duels"][arm] == ["dev/s175/screen_duel.py", *command[1:],
                                               "--baseline-sha256", "a" * 64]

    heldout = legs[-1][0] / "rt4-extract"
    history = heldout / "hist/manifest.json"
    original = history.read_bytes()
    history.unlink()
    with pytest.raises(ValueError, match="expected sealed input metadata"):
        matched_recipe.main(runs["A"])
    history.write_bytes(original)
    assert not out.exists()

    labels = heldout / "manifest.json"
    original_labels = labels.read_bytes()
    other = legs[-2][0] / "rt4-extract"
    labels.write_bytes((other / "manifest.json").read_bytes())
    history.write_bytes((other / "hist/manifest.json").read_bytes())
    with pytest.raises(ValueError, match="mismatched label/history extract"):
        matched_recipe.main(runs["A"])
    labels.write_bytes(original_labels)
    history.write_bytes(original)
    assert not out.exists()

    assert matched_recipe.main(runs["A"]) == 3
    assert matched_recipe.main(runs["B"]) == 3
    assert fit_calls == [str(out / "A"), str(out / "B")]
    assert precision == [False, False]
    assert matched_recipe.main([*plan_args, "--bf16"]) == 0
    trial = json.loads(capsys.readouterr().out)
    for arm, command in trial["fit_commands"].items():
        assert trial["fit_settings"][arm] == dict(plan["fit_settings"][arm], bf16=True)
        assert matched_recipe.main(command[1:]) == 3
    assert precision == [False, False, True, True]
    with pytest.raises(ValueError, match="requires MPS"):
        matched_recipe.main([*plan_args, "--small-bf16-fused"])
    mps_args = ["mps" if token == "cpu" else token for token in plan_args]
    assert matched_recipe.main([*mps_args, "--small-bf16-fused"]) == 0
    combined = json.loads(capsys.readouterr().out)
    for arm, command in combined["fit_commands"].items():
        assert matched_recipe.main(command[1:]) == 3
        settings = combined["fit_settings"][arm]
        export = combined["screen_exports"][arm]
        assert export[export.index("--fit-settings-sha256") + 1] == post_fit.settings_digest(settings)
        assert all(settings.get(flag, False) is (arm == "A") for flag in ("bf16", "fused_adamw", "require_finite_grad"))
    assert modes[-2:] == [(True, True, True), (False, False, False)]

    history.write_bytes(original + b"\n")
    with pytest.raises(ValueError, match="differ from captured manifests"):
        matched_recipe.main(runs["A"])
    new_pins = json.dumps(r55_fit_inputs.capture(fleet)).encode()
    pins.write_bytes(new_pins)
    refill = [r55_fit_inputs.digest(new_pins) if token == pin else token for token in runs["A"]]
    with pytest.raises(ValueError, match="differs from the existing fit"):
        matched_recipe.main(refill)
    assert fit_calls == [str(out / "A"), str(out / "B")] * 3


def test_rendered_comparison_uses_the_same_sealed_holdouts_as_the_fits(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(r55_fit_inputs, "LEG_DEALS", 1)
    monkeypatch.setattr(r55_fit_inputs, "LEG_ROUNDS", 2)
    seeds = r55_fit_inputs.TRANCHE_SEEDS
    monkeypatch.setattr(r55_fit_inputs, "TRANCHE_SEEDS", (*seeds[:-1], seeds[-1] + 1))
    fleet = tmp_path / "fleet"
    legs = list(r55_fit_inputs.legs(fleet))
    for root, number, seed, heldout in legs:
        _seal_leg(root, number, seed, materialize=heldout)
    monkeypatch.setattr(matched_recipe, "init_digest", lambda path, medium: unified_seq.sha256_file(path))
    small, medium = (_readout_ckpt(tmp_path, seed=seed) for seed in (0, 1))
    legacy, calib = str(tmp_path / "legacy"), str(tmp_path / "calib")
    saved = torch.load(small, weights_only=True)
    saved["run"] = {"data": [legacy], "calib_data": [calib]}
    saved["initialization"] = {"belief_temperature": screen_export.TEMPERATURE}
    torch.save(saved, small)
    recipe = tmp_path / "rt4.json"
    base = unified_readout.build_parser().parse_args([
        "train", "--data", legacy, "--calib-data", calib, "--init-readout-ckpt", str(small), "--out", "old",
        "--corpus-weight", f"{legacy}=q:0.5",
    ])
    monkeypatch.setattr(matched_recipe, "RECIPE_SHA256", _write(recipe, unified_readout._run_identity(base)))
    assert matched_recipe.main(["--fleet", str(fleet), "--capture-inputs"]) == 0
    pins_path = tmp_path / "pins.json"
    raw = capsys.readouterr().out.encode()
    pins_path.write_bytes(raw)
    pin = r55_fit_inputs.digest(raw)
    original_output = tmp_path / "rt5"
    output = tmp_path / "rt5-recovered"
    assert matched_recipe.main([
        "--fleet", str(fleet), "--rt4-recipe", str(recipe), "--device", "cpu",
        "--small-init", str(small), "--medium-init", str(medium), "--out-root", str(original_output),
        "--r55-inputs", str(pins_path), "--r55-inputs-sha256", pin,
    ]) == 0
    plan = json.loads(capsys.readouterr().out)
    plan_path = tmp_path / "fit-plan.json"
    plan_pin = _write(plan_path, plan)
    assert post_fit_plan.main([
        "--fit-plan", str(plan_path), "--fit-plan-sha256", plan_pin,
        "--fit-root", str(output), "--cache-sample-rows", "2000",
    ]) == 0
    rendered = json.loads(capsys.readouterr().out)
    fit_paths = ("", heldout_loss.REPORT_NAME, "A/polish/selected.pt", "B/polish/selected.pt")
    replacements = {str(original_output / path): str(output / path) for path in fit_paths}
    comparison = [replacements.get(word, word) for word in plan["heldout_comparison"]]
    resume_dir = output / "heldout-parts"
    assert rendered["heldout_comparison"] == [comparison[0], "--resume-dir", str(resume_dir), *comparison[1:]]
    for stage in ("screen_exports", "screen_duel_words", "screen_duels"):
        assert rendered[stage] == {
            arm: [replacements.get(word, word) for word in command] for arm, command in plan[stage].items()
        }
    assert not original_output.exists() and not output.exists()

    r55_fit_inputs.bind_fit(output, pin)
    for arm, init in (("A", small), ("B", medium)):
        fit = output / arm
        selected = fit / "polish/selected.pt"
        selected.parent.mkdir(parents=True)
        run = plan["fit_settings"][arm]
        _write(fit / "run.json", run)
        saved = torch.load(init, weights_only=True)
        joint = fit / "best.pt"
        saved["run"] = run
        torch.save(saved, joint)
        _fit_status(fit, plan["init_sha256"][arm])
        epoch = 4 if arm == "B" else 0
        saved["run"] = dict(run, polish=post_fit.polish_settings(joint, run))
        saved["calib"] = {"polish_epoch": epoch}
        best = selected.parent / "best.pt"
        torch.save(saved, best)
        selected.write_bytes((best if epoch else joint).read_bytes())
        _polish_status(fit, epoch)

    _, *argv = rendered["heldout_comparison"]
    fit_roots = {Path(path).parent for path in plan["r55_fit"]}
    read = Path.read_bytes

    def read_without_fit_legs(path):
        assert not fit_roots.intersection(path.parents)
        return read(path)

    monkeypatch.setattr(Path, "read_bytes", read_without_fit_legs)
    heldout_loss.main(comparison[1:-2])
    uninterrupted = capsys.readouterr().out
    loaded = []
    load_part = unified_seq.load_unified_part

    def interrupt_on_second_part(entry, *args):
        loaded.append(entry["path"])
        if len(loaded) == 2:
            raise InterruptedError("fixture interruption")
        return load_part(entry, *args)

    with monkeypatch.context() as patch:
        patch.setattr(unified_seq, "load_unified_part", interrupt_on_second_part)
        with pytest.raises(InterruptedError, match="fixture interruption"):
            heldout_loss.main(argv)
    assert not (output / heldout_loss.REPORT_NAME).exists()

    def load_remaining(entry, *args):
        assert entry["path"] != loaded[0], "completed part was reopened"
        return load_part(entry, *args)

    with monkeypatch.context() as patch:
        patch.setattr(unified_seq, "load_unified_part", load_remaining)
        patch.chdir(output.parent)
        relative_args = [str(Path(token).relative_to(output.parent))
                         if Path(token).is_absolute() and Path(token).is_relative_to(output) else token
                         for token in argv]
        heldout_loss.main(relative_args)
    result_text = capsys.readouterr().out
    report = output / heldout_loss.REPORT_NAME
    assert report.read_text() == result_text == uninterrupted
    result = json.loads(result_text)
    assert result["schema"] == heldout_loss.REPORT_SCHEMA
    assert result["r55_inputs_sha256"] == pin
    assert result["baseline_sha256"] == plan["init_sha256"]["A"]
    assert set(result["rows_by_extract"]) == set(plan["r55_heldout"])
    for arm in ("A", "B"):
        selected = output / arm / "polish/selected.pt"
        assert result["arms"][arm] == dict(
            selected=str(selected), selected_sha256=unified_seq.sha256_file(selected),
            epoch=0 if arm == "A" else 4,
            fit_settings_sha256=post_fit.settings_digest(plan["fit_settings"][arm]),
            init_sha256=plan["init_sha256"][arm],
        )
        assert all(head["deals"] == 2 for head in result["candidates"][str(selected)].values())
    assert result["offline_pass"]["A"] is False  # Equal belief loss is insufficient.
    exports = []
    monkeypatch.setattr(screen_export, "export_selected", lambda *args, **kwargs: exports.append(args) or 0)
    assert screen_export.main(rendered["screen_exports"]["A"][1:]) == 0
    [(selected, _, _, export, *_)] = exports
    assert selected == output / "A/polish/selected.pt"
    assert export == output / "A/export"
    with pytest.raises(ValueError, match="A: held-out comparison did not clear"):
        screen_export.main(rendered["screen_duel_words"]["A"][1:])
    with pytest.raises(ValueError, match="A: held-out comparison did not clear"):
        screen_duel.main([
            *rendered["screen_duels"]["A"][1:], "--package-dir", str(tmp_path), "--seed0", "10", "--deals", "1",
        ])

    with pytest.raises(FileExistsError):
        heldout_loss.main(argv)
    assert report.read_text() == result_text
    assert argv[-2:] == ["--output", str(report)]
    assert resume_dir.is_dir()
    argv = comparison[1:-2]

    def fail_if_scored(*args, **kwargs):
        pytest.fail("invalid input reached scoring")

    monkeypatch.setattr(heldout_loss, "compare", fail_if_scored)
    baseline_bytes = small.read_bytes()
    changed_baseline = torch.load(small, weights_only=True)
    next(iter(changed_baseline["model"].values())).add_(1)
    torch.save(changed_baseline, small)
    with pytest.raises(ValueError, match="baseline differs from the matched warm initializer"):
        heldout_loss.main(argv)
    small.write_bytes(baseline_bytes)

    bad_root = str(tmp_path / "other")
    with pytest.raises(ValueError, match="requires both reserved"):
        heldout_loss.main([bad_root if token == plan["r55_heldout"][0] else token for token in argv])
    with pytest.raises(ValueError, match="requires both reserved"):
        heldout_loss.main([plan["r55_fit"][0] if token == plan["r55_heldout"][0] else token for token in argv])

    for root, name, message in ((Path(plan["r55_heldout"][1]), "manifest.json", "held-out manifests"),
                                (Path(plan["r55_heldout"][1]), "hist/manifest.json", "held-out manifests"),
                                (legs[-1][0] / "store", "manifest.json", "trajectory manifest")):
        manifest = root / name
        original = manifest.read_bytes()
        manifest.write_bytes(original + b"\n")
        with pytest.raises(ValueError, match=message):
            heldout_loss.main(argv)
        manifest.write_bytes(original)

    for arm in ("A", "B"):
        run_path = output / arm / "run.json"
        before = run_path.read_bytes()
        _write(run_path, dict(plan["fit_settings"][arm], seed=-1))
        with pytest.raises(ValueError, match="fit settings or selection cohort differ"):
            heldout_loss.main(argv)
        run_path.write_bytes(before)
        selected = output / arm / "polish/selected.pt"
        before = selected.read_bytes()
        changed = torch.load(selected, weights_only=True)
        next(iter(changed["model"].values())).add_(1)
        torch.save(changed, selected)
        with pytest.raises(ValueError, match="selected checkpoint differs from the polish selection"):
            heldout_loss.main(argv)
        selected.write_bytes(before)
    def fail_if_opened(*args, **kwargs):
        pytest.fail("invalid fit or polish reached the held-out inputs")

    monkeypatch.setattr(heldout_loss, "_entries", fail_if_opened)
    for arm, epoch in (("A", 0), ("B", 4)):
        fit = output / arm
        checkpoint = fit / "best.pt"
        status = fit / "status.log"
        original, original_status = checkpoint.read_bytes(), status.read_bytes()
        replacement = torch.load(checkpoint, weights_only=True)
        next(iter(replacement["model"].values())).add_(1)
        torch.save(replacement, checkpoint)
        _fit_status(fit, plan["init_sha256"][arm])
        with pytest.raises(ValueError, match="polish did not start from the completed fit checkpoint"):
            heldout_loss.main(argv)
        checkpoint.write_bytes(original)
        _fit_status(fit, "0" * 64)
        with pytest.raises(ValueError, match="completed fit from the pinned initializer"):
            heldout_loss.main(argv)
        status.write_bytes(original_status)

        polish_status = fit / "polish/status.log"
        original_status = polish_status.read_bytes()
        _polish_status(fit, epoch, epochs=post_fit.POLISH_EPOCHS + 1)
        with pytest.raises(ValueError, match="planned epoch count"):
            heldout_loss.main(argv)
        polish_status.write_bytes(original_status.replace(b"corpus_weighted=True", b"corpus_weighted=False"))
        with pytest.raises(ValueError, match="expected one completed polish"):
            heldout_loss.main(argv)
        polish_status.write_bytes(original_status)

        best, selected = fit / "polish/best.pt", fit / "polish/selected.pt"
        original_best, original_selected = best.read_bytes(), selected.read_bytes()
        for bad_field, bad_value in (("lr", 0.01), ("polish_epoch", epoch + 1)):
            changed = torch.load(best, weights_only=True)
            if bad_field == "lr":
                changed["run"]["polish"][bad_field] = bad_value
            else:
                changed["calib"][bad_field] = bad_value
            torch.save(changed, best)
            if epoch:
                selected.write_bytes(best.read_bytes())
            _polish_status(fit, epoch)
            with pytest.raises(ValueError, match="completed polish settings or winning epoch differ"):
                heldout_loss.main(argv)
            best.write_bytes(original_best)
            selected.write_bytes(original_selected)
        polish_status.write_bytes(original_status)
    recorded = output / "r55-fit-inputs.sha256"
    recorded.write_text("0" * 64 + "\n")
    with pytest.raises(ValueError, match="pins differ from the matched fits"):
        heldout_loss.main(argv)
