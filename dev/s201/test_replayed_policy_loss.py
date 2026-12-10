import numpy as np
import torch
import pytest
from dev.s201.replayed_policy_loss import PolicyHeadFit
from dev.s201.fit_exposure import read_fit_deals
from shengji.train.data import deal_key

from dev.s201.replayed_policy_loss import frozen_card_states, replay_policy_batch, replayed_policy_loss
from tests.test_unified_readout import _model
from test_policy_recall import capture, capture_deal  # noqa: F401


def test_harvest_to_frozen_trunk_to_served_policy_scores(capture, tmp_path):
    cluster, ref = capture
    model, served = _model(tmp_path)
    model.eval()
    pairs = replay_policy_batch(cluster, [ref])
    actor = pairs[0][1]
    states = frozen_card_states(model, [actor])
    with torch.no_grad():
        logits = model.p_head(states)[0, :, 0].numpy()
    np.testing.assert_allclose(logits, served.policy_logits(actor), atol=1e-5, rtol=1e-5)
    loss = replayed_policy_loss(model, cluster, [ref], temperature=0.5)
    fit = PolicyHeadFit(model, served, learning_rate=0.01, temperature=0.5)
    fit.step(cluster, [ref])
    assert all((p.grad is not None) == name.startswith("p_head.") for name, p in model.named_parameters())
    assert replayed_policy_loss(model, cluster, [ref], temperature=0.5).item() < loss.item()

    from dev.s201.policy_recall import score
    from shengji.ai import unified_readout_numpy as runtime

    path = tmp_path / "updated.npz"
    updated = runtime.load_unified_readout_numpy(path, fit.export(path))
    assert read_fit_deals(updated.metadata)[0] == {deal_key(cluster[-1]["deck"])}
    assert np.max(np.abs(updated.policy_logits(actor) - logits)) > 1e-6
    with pytest.raises(ValueError, match="used to fit"):
        score(cluster, [ref], served, updated)
    other = dict(cluster[-1], source_ref="mirror:1:51")
    with pytest.raises(ValueError, match="used to fit"):
        score([other], [other["source_ref"]], served, updated)

    fresh, fresh_ref = capture_deal(1010)
    report = score(fresh, [fresh_ref], served, updated)
    assert report["all"]["decisions"] == 1
    assert report["fit_deal_count"] == 1
    assert report["fit_deals_sha256"] == read_fit_deals(updated.metadata)[1]

    resumed = PolicyHeadFit(model, updated, learning_rate=0.01, temperature=0.5)
    resumed.step(fresh, [fresh_ref])
    continued_path = tmp_path / "continued.npz"
    continued = runtime.load_unified_readout_numpy(continued_path, resumed.export(continued_path))
    assert read_fit_deals(continued.metadata)[0] == {deal_key(row[-1]["deck"]) for row in (cluster, fresh)}

    updated.metadata["s201_fit_deals"]["sha256"] = "a" * 64
    with pytest.raises(ValueError, match="invalid policy fit deal manifest"):
        score(fresh, [fresh_ref], served, updated)
    del updated.metadata["s201_fit_deals"]
    with pytest.raises(ValueError, match="missing policy fit deal manifest"):
        score(fresh, [fresh_ref], served, updated)


def test_fit_cli_exports_a_real_held_out_candidate(capture, tmp_path, capsys, monkeypatch):
    import copy
    from hashlib import sha256
    import json

    from dev.s201 import fit_policy_head, materialize_cohort, policy_recall
    from shengji.ai.unified_readout_numpy import load_unified_readout_numpy
    from shengji.harvest.schema import SCHEMA
    from shengji.harvest import trajectory

    rows, _ = copy.deepcopy(capture)
    fresh, _ = capture_deal(1002)
    store = tmp_path / "store"
    config = dict(run_id="s201-test", seed0=1001, round_mix=trajectory.DEFAULT_ROUND_MIX)
    sidecars = {}
    for cluster, samples in enumerate((rows, fresh)):
        for row in samples[:-1]:
            row.update(schema=SCHEMA, allocation=trajectory.point_mass_allocation("single_candidate"))
        pair = []
        stats = []
        for mirror in (0, 1):
            for row in samples:
                seat, ply = row["source_ref"].rsplit(":", 2)[1:]
                pair.append(dict(row, source_ref=f"s201-test:{cluster}:{mirror}:{seat}:{ply}"))
            stats.append(dict(trump_rank="2", banker=None, seed=1001 + cluster, mirror=mirror,
                              counts=dict(rounds=1, records=len(samples), decisions=len(samples)),
                              work={}, attacker_points=0))
        samples[:] = pair
        sidecars[cluster] = trajectory.publish_shard(store, config, cluster, 1001 + cluster, pair, stats)
    manifest = trajectory.build_run_manifest(config, {"git_sha": "a" * 64}, rounds=4, sidecars=sidecars,
                                             merged=None, out_dir=store)
    manifest_bytes = json.dumps(manifest).encode()
    (store / "manifest.json").write_bytes(manifest_bytes)
    terminal = tmp_path / "terminal.json"
    terminal_bytes = json.dumps(dict(status="completed", returncode=0, lock_retained=False,
                                    leg_seal=dict(manifest_sha256=sha256(manifest_bytes).hexdigest()))).encode()
    terminal.write_bytes(terminal_bytes)
    pin = sha256(terminal_bytes).hexdigest()
    cohort = tmp_path / "train.jsonl"
    heldout = tmp_path / "heldout.jsonl"
    materialize = materialize_cohort.materialize
    materialize_cohort.main([
        "--store", str(store), "--terminal", str(terminal), "--terminal-sha256", pin,
        "--start-cluster", "0", "--clusters", "1", "--out", str(cohort),
    ])
    train = json.loads(capsys.readouterr().out)
    fit_pin = sha256(deal_key(rows[0]["deck"]).encode()).hexdigest()
    eval_pin = sha256(deal_key(fresh[0]["deck"]).encode()).hexdigest()
    assert train["deal_keys_sha256"] == fit_pin
    with pytest.raises(ValueError, match="cleared cohort"):
        materialize(store, terminal, pin, 1, 1, heldout, deal_keys_sha=fit_pin)
    assert not heldout.exists()
    test = materialize(store, terminal, pin, 1, 1, heldout, deal_keys_sha=eval_pin)
    assert test["deal_keys_sha256"] == eval_pin
    assert train["seed_span"] == [1001, 1002] and test["seed_span"] == [1002, 1003]
    assert train["records"] == len(rows) and test["records"] == len(fresh)
    assert cohort.read_bytes() == (store / sidecars[0]["path"]).read_bytes()
    assert heldout.read_bytes() == (store / sidecars[1]["path"]).read_bytes()
    with pytest.raises(FileExistsError):
        materialize(store, terminal, pin, 0, 1, cohort)
    with pytest.raises(ValueError, match="terminal digest"):
        materialize(store, terminal, "0" * 64, 0, 1, tmp_path / "bad.jsonl")
    with pytest.raises(ValueError, match="outside"):
        materialize(store, terminal, pin, 2, 1, tmp_path / "bad.jsonl")
    raw_shard = store / sidecars[1]["path"]
    original = raw_shard.read_bytes()
    raw_shard.chmod(0o644)
    altered = original.replace(b'"action"', b'"Action"', 1)
    assert altered != original
    raw_shard.write_bytes(altered)
    corrupt = tmp_path / "corrupt.jsonl"
    with pytest.raises(ValueError, match="sealed trajectory differs"):
        materialize(store, terminal, pin, 1, 1, corrupt)
    assert not corrupt.exists()
    eval_digest = test["records_sha256"]
    digest = train["records_sha256"]
    _, baseline = _model(tmp_path)
    out = tmp_path / "candidate.npz"
    args = ["--records", str(cohort), "--records-sha256", digest,
            "--heldout-sha256", eval_digest, "--baseline", str(tmp_path / "r0.npz"), "--baseline-sha256", baseline.package_sha256,
            "--out", str(out), "--learning-rate", "0.01", "--epochs", "2"]
    bad_args = args.copy()
    bad_args[bad_args.index("--records-sha256") + 1] = "0" * 64
    with pytest.raises(SystemExit):
        fit_policy_head.main(bad_args)
    assert not out.exists()
    original_read_bytes = type(cohort).read_bytes

    def bounded_reads(path):
        assert path not in (cohort, heldout), "fit and recall must stream their tapes"
        return original_read_bytes(path)

    monkeypatch.setattr(type(cohort), "read_bytes", bounded_reads)
    fit_policy_head.main(args)
    report = json.loads(capsys.readouterr().out)
    assert report["coverage"]["eligible"] == 2
    assert report["fit"]["records_sha256"] == digest and report["fit"]["temperature"] == 0.025
    assert report["epoch_loss"][1] < report["epoch_loss"][0]
    candidate = load_unified_readout_numpy(out, report["candidate_sha256"])
    assert report["fit"]["heldout_sha256"] == eval_digest
    with pytest.raises(ValueError, match="used to fit"):
        policy_recall.score(rows, None, baseline, candidate)

    # Even an excluded play can reveal that the holdout contains a training deal.
    with pytest.raises(ValueError, match="used to fit"):
        policy_recall.score([*fresh, rows[0]], None, baseline, candidate)

    recall_args = ["--records", str(heldout), "--records-sha256", eval_digest, "--all-eligible",
                   "--baseline", str(tmp_path / "r0.npz"), "--baseline-sha256", baseline.package_sha256,
                   "--candidate", str(out), "--candidate-sha256", report["candidate_sha256"]]
    wrong_eval = recall_args.copy()
    wrong_eval[wrong_eval.index("--records-sha256") + 1] = digest
    with pytest.raises(SystemExit):
        policy_recall.main(wrong_eval)
    with pytest.raises(SystemExit):
        policy_recall.main([*recall_args[:4], "--decision", fresh[-1]["source_ref"], *recall_args[5:]])
    with pytest.raises(ValueError, match="baseline differs"):
        policy_recall.score(fresh, None, candidate, candidate)
    policy_recall.main(recall_args)
    recall = json.loads(capsys.readouterr().out)
    reference = policy_recall.score(fresh, None, baseline, candidate)
    assert {key: recall[key] for key in reference} == reference
    assert recall["all"]["decisions"] == 2
    assert recall["recall_gate"]["verdict"] == "INSUFFICIENT_EVIDENCE"
    assert recall["recall_gate"]["checks"]["positive_ci95_lower_bound"] is None
    with pytest.raises(SystemExit):
        fit_policy_head.main(args)
    assert sha256(out.read_bytes()).hexdigest() == report["candidate_sha256"]

    from pathlib import Path
    from dev.s201 import run_cohort

    raw_shard.write_bytes(original)
    baseline_path = tmp_path / "r0.npz"
    reservation = tmp_path / "reservation.json"
    reservation.write_text(json.dumps(dict(
        source=dict(run_id=manifest["run_id"], head="a" * 64, manifest_sha256=sha256(manifest_bytes).hexdigest(),
                    terminal_sha256=pin),
        splits={
            name: dict(clusters=[cluster, cluster + 1], rounds=2, seed_span=[1001 + cluster, 1002 + cluster],
                       deal_keys_sha256=digest)
            for cluster, (name, digest) in enumerate((("fit", fit_pin), ("holdout", eval_pin)))
        },
    )))
    reservation_pin = sha256(reservation.read_bytes()).hexdigest()
    cli = ["--store", str(store), "--terminal", str(terminal), "--cohort", str(reservation),
           "--cohort-sha256", reservation_pin]
    original_open = Path.open

    def refuse_raw_open(path, *args, **kwargs):
        assert path.suffix != ".jsonl", "inspect must not open trajectory records"
        return original_open(path, *args, **kwargs)

    with monkeypatch.context() as guard:
        guard.setattr(Path, "open", refuse_raw_open)
        run_cohort.main([*cli, "--inspect"])
        preflight = json.loads(capsys.readouterr().out)
        assert preflight["splits"]["fit"]["bytes"] == sidecars[0]["bytes"]
        assert preflight["splits"]["holdout"]["rounds"] == 2
        with pytest.raises(ValueError, match="reservation sha256 differs"):
            run_cohort.main([*cli[:-1], "0" * 64, "--inspect"])
    output = tmp_path / "payload"
    run_cli = [*cli, "--out", str(output), "--baseline", str(baseline_path),
               "--baseline-sha256", baseline.package_sha256, "--learning-rate", "0.01", "--epochs", "2"]
    run_cohort.main(run_cli)
    result = json.loads(capsys.readouterr().out)
    assert result == json.loads((output / "result.json").read_text())
    assert result["recall_gate"] == recall["recall_gate"]
    fit_report = json.loads((output / "fit-report.json").read_text())
    assert fit_report["fit"]["heldout_sha256"] == eval_digest
    result_digest = sha256((output / "candidate.npz").read_bytes()).hexdigest()
    with pytest.raises(FileExistsError):
        run_cohort.main(run_cli)
    assert sha256((output / "candidate.npz").read_bytes()).hexdigest() == result_digest

    original_step = fit_policy_head.PolicyHeadFit.step

    def modify_input(self, cluster, source_refs):
        loss = original_step(self, cluster, source_refs)
        with cohort.open("ab") as write:
            write.write(b"\n")
        return loss

    monkeypatch.setattr(fit_policy_head.PolicyHeadFit, "step", modify_input)
    rejected = tmp_path / "changed.npz"
    args[args.index("--out") + 1] = str(rejected)
    with pytest.raises(SystemExit):
        fit_policy_head.main(args)
    assert "trajectory JSONL changed during replay" in capsys.readouterr().err
    assert not rejected.exists()


def test_fitted_package_is_installed_in_the_actual_served_root_prior(capture, tmp_path):
    from pathlib import Path
    import os

    from dev.s201.duel_policy import paired_environments
    from shengji import releases
    from shengji.ai import unified_readout_numpy as runtime
    from shengji.engine import fast
    from shengji.eval import served_config
    from shengji.train.unified_slots import root_prior_preferences
    from shengji.harvest.rebuild import state_for_record

    package_dirs = os.environ.get("S171_PACKAGE_DIRS")
    if not package_dirs:
        pytest.skip("requires local release 55 packages")
    manifest = releases.load(55)
    paths = {}
    for directory in package_dirs.split(os.pathsep):
        paths.update(releases.package_paths(manifest, Path(directory)))
    assert paths.keys() == manifest["packages"].keys()
    served = releases.local_env(manifest, paths)

    import torch
    from shengji.train import unified_readout

    baseline_path, baseline_sha = (served["SHENGJI_PV_UNIFIED_CKPT"], served["SHENGJI_PV_UNIFIED_SHA256"])
    baseline = runtime.load_unified_readout_numpy(baseline_path, baseline_sha)
    config = baseline.config
    model = unified_readout.build(config["trunk"], config["readout"],
                                  outcome_history_width=config["heads"].get("outcome_history_width"))
    records, ref = capture
    fit = PolicyHeadFit(model, baseline, learning_rate=0.05, temperature=0.025)
    fit.step(records, [ref])
    path = tmp_path / "trial.npz"
    digest = fit.export(path, fit_recipe={"baseline_sha256": baseline_sha})
    control, trial = paired_environments(served, path, digest)
    assert {key for key in control if control[key] != trial[key]} == {
        "SHENGJI_PV_UNIFIED_CKPT", "SHENGJI_PV_UNIFIED_SHA256", "SHENGJI_BOT",
    }
    state = state_for_record(records[-1])
    expected_scores = []
    for env in (control, trial):
        _, bot = served_config.build_served_bot(env, expected_name=env["SHENGJI_BOT"])
        installed = bot.unified_prior_model
        assert installed.package_sha256 == env["SHENGJI_PV_UNIFIED_SHA256"]
        actions = records[-1]["legal_actions"]
        expected = root_prior_preferences(installed, state, state.turn, actions)
        # The installed standalone scores path is also used when no shared card
        # states are available. A single placeholder world suffices for this prior.
        np.testing.assert_allclose(bot.scores(state, state.turn, actions, [None])[0], expected)
        expected_scores.append(expected)
    assert not np.allclose(*expected_scores)
    if fast.is_active():
        searches = []
        for env in (control, trial):
            _, bot = served_config.build_served_bot(env, seed=13, expected_name=env["SHENGJI_BOT"])
            position = state_for_record(records[-1])
            played = bot.decide_play(position, position.turn)
            decision = bot.last_decision_record
            assert decision["work_complete"] is True, decision
            assert decision["legal_complete"] is True
            assert decision["worlds"] == int(env["SHENGJI_PV_WORLDS"])
            legal = bot._legal(position, position.turn, [played]).actions
            assert {tuple(sorted(a)) for a in legal} == {tuple(sorted(a)) for a in actions}
            assert sorted(played) in [sorted(a) for a in decision["admitted"]]
            assert len(decision["admitted"]) < len(legal)
            prior = root_prior_preferences(bot.unified_prior_model, position, position.turn, decision["admitted"])
            np.testing.assert_allclose(decision["policy_log_odds_admitted"], prior, rtol=1e-5, atol=1e-5)
            searches.append({tuple(sorted(action)) for action in decision["admitted"]})
        assert searches[0] != searches[1]
    with pytest.raises(ValueError, match="paired baseline"):
        paired_environments(trial, path, digest)


@pytest.mark.parametrize("defect, message", [
    ("one_mirror", "lacks one seat mirror"),
    ("wrong_seed", "invalid sealed trajectory membership"),
    ("wrong_cluster", "invalid sealed trajectory membership"),
    ("duplicate_ref", "invalid sealed trajectory membership"),
    ("different_deck", "mirrors do not share the sealed deal"),
])
def test_materializer_refuses_bad_membership_even_with_an_exact_byte_seal(tmp_path, defect, message):
    from hashlib import sha256
    import json

    from dev.s201.materialize_cohort import materialize
    from shengji.engine.cards import make_deck
    from shengji.harvest import trajectory

    store = tmp_path / "store"
    shard, sidecar = trajectory.shard_paths(store, 0)
    shard.parent.mkdir(parents=True)
    rows = [dict(source="trajectory", source_ref=f"fixture:0:{mirror}:0:0",
                 decision_kind="play", seat=0, ply=0, round_seed=1001, deck=make_deck()) for mirror in (0, 1)]
    if defect == "one_mirror":
        rows.pop()
    elif defect == "wrong_seed":
        rows[1]["round_seed"] += 1
    elif defect == "wrong_cluster":
        rows[1]["source_ref"] = "fixture:1:1:0:0"
    elif defect == "duplicate_ref":
        rows[1]["source_ref"] = rows[0]["source_ref"]
    else:
        rows[1]["deck"].reverse()
    raw = "".join(json.dumps(row) + "\n" for row in rows).encode()
    shard.write_bytes(raw)
    manifest = dict(schema=trajectory.MANIFEST_SCHEMA, run_id="fixture", seed0=1001, clusters=1, rounds=2,
                    shards=[dict(cluster=0, seed=1001, path=str(shard.relative_to(store)),
                                 sidecar=str(sidecar.relative_to(store)), sha256=sha256(raw).hexdigest(),
                                 records=len(rows), bytes=len(raw))])
    sealed = json.dumps(manifest).encode()
    (store / "manifest.json").write_bytes(sealed)
    terminal = tmp_path / "terminal.json"
    raw_terminal = json.dumps(dict(status="completed", returncode=0, lock_retained=False,
                                   leg_seal=dict(manifest_sha256=sha256(sealed).hexdigest()))).encode()
    terminal.write_bytes(raw_terminal)
    output = tmp_path / "cohort.jsonl"
    with pytest.raises(ValueError, match=message):
        materialize(store, terminal, sha256(raw_terminal).hexdigest(), 0, 1, output)
    assert not output.exists()
