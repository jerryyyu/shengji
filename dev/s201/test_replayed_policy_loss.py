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


def test_fit_cli_exports_a_real_held_out_candidate(capture, tmp_path, capsys):
    import copy
    from hashlib import sha256
    import json

    from dev.s201 import fit_policy_head, policy_recall
    from shengji.ai.unified_readout_numpy import load_unified_readout_numpy
    from shengji.harvest.schema import SCHEMA
    from shengji.harvest.trajectory import point_mass_allocation

    rows, ref = copy.deepcopy(capture)
    for row in rows[:-1]:
        row.update(schema=SCHEMA, allocation=point_mass_allocation("single_candidate"))
    raw = b"".join((json.dumps(row) + "\n").encode() for row in rows)
    cohort = tmp_path / "train.jsonl"
    cohort.write_bytes(raw)
    fresh, _ = capture_deal(1010)
    for row in fresh[:-1]:
        row.update(schema=SCHEMA, allocation=point_mass_allocation("single_candidate"))
    eval_raw = b"".join((json.dumps(row) + "\n").encode() for row in fresh)
    heldout = tmp_path / "heldout.jsonl"
    heldout.write_bytes(eval_raw)
    eval_digest = sha256(eval_raw).hexdigest()
    _, baseline = _model(tmp_path)
    out = tmp_path / "candidate.npz"
    digest = sha256(raw).hexdigest()
    args = ["--records", str(cohort), "--records-sha256", digest,
            "--heldout-sha256", eval_digest, "--baseline", str(tmp_path / "r0.npz"), "--baseline-sha256", baseline.package_sha256,
            "--out", str(out), "--learning-rate", "0.01", "--epochs", "2"]
    bad_args = args.copy()
    bad_args[bad_args.index("--records-sha256") + 1] = "0" * 64
    with pytest.raises(SystemExit):
        fit_policy_head.main(bad_args)
    assert not out.exists()
    fit_policy_head.main(args)
    report = json.loads(capsys.readouterr().out)
    assert report["coverage"]["eligible"] == 1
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
    assert recall["all"]["decisions"] == 1
    assert recall["recall_gate"]["verdict"] == "INSUFFICIENT_EVIDENCE"
    assert recall["recall_gate"]["checks"]["positive_ci95_lower_bound"] is None
    with pytest.raises(SystemExit):
        fit_policy_head.main(args)
    assert sha256(out.read_bytes()).hexdigest() == report["candidate_sha256"]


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
