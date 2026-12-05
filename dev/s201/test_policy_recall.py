from collections import Counter
import copy
from types import SimpleNamespace

import numpy as np
import pytest

from shengji.ai import belief_numpy as bn
from shengji.ai import unified_numpy as un
from shengji.ai import unified_readout_numpy as rn
from shengji.harvest import trajectory
from shengji.harvest.legal import enumerate_legal
from shengji.harvest.rebuild import state_for_record
from tests.test_belief_labels import synthetic_cluster

import policy_recall as recall
from dev.s201.fit_exposure import fit_metadata


@pytest.fixture(scope="module")
def capture():
    return capture_deal(1001)


def capture_deal(seed):
    records = sorted(
        (record for record in synthetic_cluster(seed, throw_rate=0.0)
         if record["source_ref"].split(":")[2] == "0"),
        key=lambda record: len(record["plays_prefix"]),
    )
    for record in records:
        record.update(source="trajectory", ply=len(record["plays_prefix"]))
    # Use a real follow inventory beyond K8 with a single-card target absent
    # from the first eight equally ranked candidates.
    for record in records:
        rnd = state_for_record(record)
        if not rnd.trick.plays or len(rnd.trick.plays[0].cards) != 1:
            continue
        legal = enumerate_legal(rnd, rnd.turn)
        if legal.complete and len(legal.actions) > 8:
            break
    else:
        pytest.fail("no nontrivial single-card follow")
    action = legal.actions[8]
    admitted = [legal.actions[0], action]
    bot = SimpleNamespace(
        last_legal=legal, last_ballot=admitted, last_exploration=None, last_widening=None,
        production_probe=None, WIDEN=False, _capture_served_budget=True,
        last_decision_record={
            "schema": "pv-search-decision-v1", "admitted": admitted, "admitted_indices": [0, 8],
            "selected_index": 8, "played": action, "value_means": [0.0, 1.0],
            "worlds": 10, "work_complete": True, "legal_complete": legal.complete, "legal_count": legal.count,
        },
    )
    base = {key: record[key] for key in ("source", "deck", "setup", "round_seed")}
    from shengji.harvest.schema import SCHEMA
    base["schema"] = SCHEMA
    row = trajectory._play_fields(
        base, "syn", seed, 0, rnd, rnd.turn, record["plays_prefix"], action, bot, 256, Counter(),
    )
    return records[:record["ply"]] + [row], row["source_ref"]


@pytest.fixture(scope="module")
def models(tmp_path_factory):
    path = tmp_path_factory.mktemp("policy")
    trunk = {"d": 16, "heads": 4, "enc_layers": 1, "xattn_layers": 1, "x_hidden": 16,
             "card_self_attn": True}
    config = {"trunk": trunk, "heads": {"q_hidden": 8, "policy_hidden": 8},
              "readout": {"dp": 8, "dc": 12, "width": 24, "hidden": 40, "blocks": 2}}
    rng = np.random.default_rng(5)
    weights = {key: rng.standard_normal(shape).astype(np.float32) * 0.2
               for key, shape in bn.expected_shapes(trunk, **bn.DIMS).items()}
    heads = {key: np.zeros(shape, np.float32) for key, shape in un.head_shapes(config).items()}
    base = path / "base.npz"
    candidate = path / "candidate.npz"
    readout = {key: np.zeros(shape, np.float32) for key, shape in rn.readout_shapes(config).items()}
    base_sha = rn.save_package(base, config, weights, heads, readout, {"temperature": 1.2})
    heads["p_head.0.weight"].fill(1)
    heads["p_head.1.weight"][:] = rng.standard_normal(heads["p_head.1.weight"].shape)
    heads["p_head.3.weight"][:] = rng.standard_normal(heads["p_head.3.weight"].shape)
    candidate_sha = rn.save_package(candidate, config, weights, heads, readout,
                                    {"temperature": 1.2, **fit_metadata(["deck:" + "0" * 64])})
    return base, base_sha, candidate, candidate_sha


def test_scores_entire_captured_inventory(capture, models, monkeypatch):
    from shengji.train.unified_slots import root_prior_preferences

    records, ref = capture
    base, base_sha, candidate, candidate_sha = models
    control = rn.load_unified_readout_numpy(base, base_sha)
    trial = rn.load_unified_readout_numpy(candidate, candidate_sha)
    decision = next(recall.selected_decisions(records, [ref]))
    actions, pick = recall.verified_ballot(decision)
    ranks = []
    for model in (control, trial):
        scores = root_prior_preferences(model, decision.rnd, decision.seat, actions, decision.refusals)
        ranks.append(int(np.flatnonzero(np.argsort(-scores, kind="stable") == pick)[0]) + 1)

    calls = 0
    card_states = control.card_states

    def count_states(*args):
        nonlocal calls
        calls += 1
        return card_states(*args)

    def unexpected_states(*args):
        pytest.fail("candidate must reuse the verified control trunk")

    monkeypatch.setattr(control, "card_states", count_states)
    monkeypatch.setattr(trial, "card_states", unexpected_states)
    report = recall.score(list(reversed(records)), [ref], control, trial)
    assert calls == 1
    [row] = report["decisions"]
    assert [row["baseline_rank"], row["candidate_rank"]] == ranks
    assert report["all"] == report["single_card_pick"] == report["legal_count_gt_k"]
    assert report["all"]["decisions"] == 1
    assert report["all"]["baseline_hits"] == 0
    assert report["all"]["delta_ci95_pp"] is None
    assert report["decisions"][0]["baseline_rank"] == 9
    assert report["decisions"][0]["attempted"] == records[-1]["ballot"][1]
    assert len(records[-1]["ballot"]) == 2 and report["decisions"][0]["legal_count"] > 8


@pytest.mark.parametrize("defect,message", [
    ("incomplete", "complete captured"),
    ("missing", "complete captured"),
    ("false_count", "full engine replay"),
    ("misaligned", "attempted action disagrees"),
    ("ref", "reference disagrees"),
    ("prefix", "prefix drift"),
])
def test_refuses_invalid_boundaries(capture, models, defect, message):
    records, ref = capture
    records = copy.deepcopy(records)
    row = records[-1]
    if defect == "incomplete":
        row["legal_actions_complete"] = False
    elif defect == "missing":
        del row["legal_actions"]
    elif defect == "false_count":
        row["legal_actions"].pop()
        row["legal_actions_count"] -= 1
    elif defect == "misaligned":
        row["allocation"]["played_index"] = 0
    elif defect == "ref":
        row["ply"] += 1
    elif defect == "prefix":
        row["plays_prefix"][0]["seat"] = 3
    base, base_sha, candidate, candidate_sha = models
    with pytest.raises(ValueError, match=message):
        recall.score(records, [ref], rn.load_unified_readout_numpy(base, base_sha),
                     rn.load_unified_readout_numpy(candidate, candidate_sha))


def test_summary_clusters_same_deal_and_preserves_pairing():
    rows = [
        {"deal": "one", "baseline_rank": 9, "candidate_rank": 8},
        {"deal": "one", "baseline_rank": 8, "candidate_rank": 8},
        {"deal": "two", "baseline_rank": 9, "candidate_rank": 8},
    ]
    result = recall._summary(rows)
    assert result == {
        "decisions": 3, "deals": 2, "baseline_hits": 1, "candidate_hits": 3,
        "delta_pp": 200 / 3, "delta_ci95_pp": [50, 100],
    }


@pytest.mark.parametrize(("gain", "lower_bound", "singles", "verdict"), [
    (1.0, 0.1, 0.0, "PASS"),
    (0.99, 0.1, 0.0, "FAIL"),
    (2.0, 0.0, 1.0, "FAIL"),
    (2.0, 0.1, -0.1, "FAIL"),
    (2.0, None, 0.0, "INSUFFICIENT_EVIDENCE"),
    (2.0, 0.1, None, "INSUFFICIENT_EVIDENCE"),
    (None, None, None, "INSUFFICIENT_EVIDENCE"),
])
def test_recall_gate_applies_the_registered_bar(gain, lower_bound, singles, verdict):
    interval = None if lower_bound is None else [lower_bound, gain + 1]
    result = recall._recall_gate({
        "all": {"delta_pp": gain, "delta_ci95_pp": interval},
        "single_card_pick": {"delta_pp": singles},
    })
    assert result["verdict"] == verdict


def test_refused_throw_keeps_attempted_target(models):
    for seed in range(1000, 1005):
        records = sorted(
            (row for row in synthetic_cluster(seed)
             if row["source_ref"].split(":")[2] == "0"),
            key=lambda row: len(row["plays_prefix"]),
        )
        for record in records:
            if "engine_play" not in record:
                continue
            rnd = state_for_record(record)
            legal = enumerate_legal(rnd, rnd.turn)
            if legal.complete:
                break
        else:
            continue
        break
    else:
        pytest.fail("no refused throw with a complete inventory")
    ply = len(record["plays_prefix"])
    attempted = record["action"]
    committed = record["engine_play"]
    admitted = [committed, attempted]
    bot = SimpleNamespace(
        last_legal=legal, last_ballot=admitted, last_exploration=None, last_widening=None,
        production_probe=None, WIDEN=False, _capture_served_budget=True,
        last_decision_record={
            "schema": "pv-search-decision-v1", "admitted": admitted, "admitted_indices": [0, 1],
            "selected_index": 1, "played": attempted, "value_means": [0.0, 1.0],
            "worlds": 10, "work_complete": True, "legal_complete": True, "legal_count": legal.count,
        },
    )
    base_fields = {key: record[key] for key in ("deck", "setup", "round_seed")}
    from shengji.harvest.schema import SCHEMA
    base_fields.update(source="trajectory", schema=SCHEMA)
    row = trajectory._play_fields(base_fields, "syn", seed, 0, rnd, rnd.turn,
                                  record["plays_prefix"], attempted, bot, 256, Counter())
    row["engine_play"] = committed
    for i, previous in enumerate(records[:ply]):
        previous.update(source="trajectory", ply=i)
    base, base_sha, candidate, candidate_sha = models
    result = recall.score(records[:ply] + [row], [row["source_ref"]],
                          rn.load_unified_readout_numpy(base, base_sha),
                          rn.load_unified_readout_numpy(candidate, candidate_sha))
    assert result["decisions"][0]["attempted"] == attempted
    assert result["all"]["decisions"] == 1
    assert result["single_card_pick"]["decisions"] == 0


@pytest.mark.parametrize("defect,message", [
    ("outcome", "outside the policy head"),
    ("readout", "outside the policy head"),
    ("temperature", "serving temperatures"),
    ("activation", "model activations differ"),
])
def test_rejects_nonpolicy_changes(models, defect, message):
    base, base_sha, candidate, candidate_sha = models
    baseline = rn.load_unified_readout_numpy(base, base_sha)
    trial = rn.load_unified_readout_numpy(candidate, candidate_sha)
    if defect == "outcome":
        trial.h["q_head.0.weight"] = np.ones_like(trial.h["q_head.0.weight"])
    elif defect == "readout":
        trial.r["value.bias"] = np.ones_like(trial.r["value.bias"])
    elif defect == "temperature":
        trial.metadata["temperature"] *= 2
    else:
        trial._activation = np.tanh
    with pytest.raises(ValueError, match=message):
        recall._check_frozen_pair(baseline, trial)


def test_all_eligible_accounts_for_skips_and_scores_the_full_inventory(capture, models):
    from shengji.harvest.schema import SCHEMA

    records, ref = copy.deepcopy(capture)
    for previous in records[:-1]:
        previous.update(schema=SCHEMA, allocation=trajectory.point_mass_allocation("single_candidate"))
    # An independent mirror of the same deck can have an unpriced confirmation.
    partial = copy.deepcopy(records[-1])
    partial["source_ref"] = "other:" + ref
    partial["action_values"]["means"][1] = None
    partial["allocation"]["serving_decision"]["lead_confirm_status"] = "complete"
    missing = dict(partial, source_ref="third:" + ref, allocation=dict(partial["allocation"]))
    del missing["allocation"]["serving_decision"]
    rows = [*records, partial, missing]
    base, base_sha, candidate, candidate_sha = models
    report = recall.score(rows, None, rn.load_unified_readout_numpy(base, base_sha),
                          rn.load_unified_readout_numpy(candidate, candidate_sha))
    assert report["coverage"] == {
        "all_plays": len(rows), "deals": 1, "eligible": 1, "eligible_deals": 1, "eligible_singles": 1,
        "exclusions": {"single_candidate": len(records) - 1, "unpriced_lead_confirmation": 1,
                       "missing_serving_decision": 1}}
    assert report["decisions"][0]["source_ref"] == ref
    assert report["decisions"][0]["baseline_rank"] == 9
    # Explicitly naming a row must not bypass the same training contract.
    records[-1]["allocation"]["serving_decision"]["belief_fallback_any"] = 1
    with pytest.raises(ValueError, match="search or belief fault"):
        recall.score(records, [ref], rn.load_unified_readout_numpy(base, base_sha),
                     rn.load_unified_readout_numpy(candidate, candidate_sha))
    selected, coverage = recall.cohort_selection(records)
    assert selected == [] and coverage["exclusions"]["search_or_belief_fault"] == 1

@pytest.mark.parametrize("recipe", [None, {"baseline_sha256": "a" * 64}])
def test_cli_requires_pinned_holdout_before_opening_records(models, tmp_path, capsys, recipe):
    base, base_sha, candidate, candidate_sha = models
    fixture = rn.load_unified_readout_numpy(candidate, candidate_sha)
    if recipe is not None:
        candidate = tmp_path / "without-holdout.npz"
        candidate_sha = rn.save_package(candidate, fixture.config, fixture.trunk.w, fixture.h, fixture.r,
                                        dict(fixture.metadata, s201_fit_recipe=recipe))
    with pytest.raises(SystemExit) as error:
        recall.main(["--all-eligible", "--records", str(tmp_path / "unopened.jsonl"),
                     "--records-sha256", "b" * 64, "--baseline", str(base), "--baseline-sha256", base_sha,
                     "--candidate", str(candidate), "--candidate-sha256", candidate_sha])
    assert error.value.code == 2
    assert "candidate must carry a fit recipe with a pinned held-out cohort" in capsys.readouterr().err
