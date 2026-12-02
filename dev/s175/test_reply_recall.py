import json
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pytest
import torch

from shengji.engine.cards import Ordering
from shengji.rl.encode import CARD_INDEX
from shengji.train import belief_labels as bl
from shengji.train import pv_tree_search as pv

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server" / "tests"))
from tests.test_unified_readout import _readout_ckpt
from tests.test_unified_seq import extract_dir, nt_cluster, synthetic_cluster, write_store

import reply_recall as recall


def _expected(clusters, arms, cap):
    expected = []
    for records in clusters:
        counts = np.zeros(3 + len(arms), dtype=int)
        for decision in bl.iter_decisions(records):
            rnd, seat = decision.rnd, decision.seat
            copies = len(rnd.trick.plays)
            if not copies:
                continue
            legal, scoring = pv.legal_replies(SimpleNamespace(cap=cap), rnd, seat, None)
            target = sorted(decision.record.get("engine_play") or decision.record["action"])
            counts[:3] += np.array([1, target in legal, len(legal) == 1]) * copies
            for i, logits in enumerate(arms):
                order = [0] if scoring is None else np.argsort(-(scoring @ logits), kind="stable")[:4]
                counts[3 + i] += copies * (target in [legal[j] for j in order])
        expected.append(counts)
    return np.stack(expected)


def test_extract_to_paired_legal_reply_recall_without_trajectory_store(tmp_path, capsys, monkeypatch):
    clusters = [synthetic_cluster(1000), synthetic_cluster(1002), nt_cluster(1003)]
    store = write_store(tmp_path / "store", clusters)
    extract = extract_dir(store, tmp_path / "extract", calib=.2, test=.2, task_clusters=1)
    store.rename(tmp_path / "unavailable-store")

    logits = [np.zeros(54), np.arange(54, dtype=float), np.zeros(54)]
    paths = []
    for i, bias in enumerate(logits):
        checkpoint = _readout_ckpt(tmp_path, seed=i)
        saved = torch.load(checkpoint, weights_only=True)
        saved["run"] = {"data": [str(tmp_path / "fit")], "calib_data": [str(tmp_path / "calib")]}
        saved["model"]["readout.reply.weight"].zero_()
        saved["model"]["readout.reply.bias"].copy_(torch.from_numpy(bias))
        torch.save(saved, checkpoint)
        paths.append(str(checkpoint))

    args = ["--baseline", paths[0], "--candidate", paths[1], "--candidate", paths[2],
            "--data", str(extract), "--reply-cap", "5", "--rounds-per-batch", "1"]
    recall.main([*args, "--max-rows", "1000"])
    actual = json.loads(capsys.readouterr().out)
    assert actual["status"] == "DIAGNOSTIC" and actual["external_exposure_clearance_required"] is True
    assert actual["cluster_unit"] == "deal"
    assert set(actual["checkpoint_sha256"]) == set(paths)
    expected = _expected(clusters, logits, cap=5)
    total, listed, singletons, control, first, second = expected.sum(axis=0)
    assert total > listed > singletons > 0
    assert control != first and control == second
    assert [actual[k] for k in ("reply_leaves", "listed_reply_leaves", "singleton_reply_leaves")] == [
        total, listed, singletons,
    ]
    for i, path in enumerate(paths[1:], start=4):
        observed = actual["candidates"][path]
        assert observed["count"] == total and observed["deals"] == len(clusters)
        assert observed["baseline_recall_at_4"] == control / total
        assert observed["candidate_recall_at_4"] == expected[:, i].sum() / total
        differences = expected[:, i] - expected[:, 3]
        delta = differences.sum() / total
        residuals = differences - delta * expected[:, 0]
        se = np.std(residuals, ddof=1) * np.sqrt(len(clusters)) / total
        assert observed["delta"] == delta
        assert observed["delta_ci95"] == pytest.approx([delta - 1.95996398454 * se, delta + 1.95996398454 * se])

    def refuse_payload(*_args):
        pytest.fail("extract shard opened before the row cap check")

    monkeypatch.setattr(recall.bs, "load_part", refuse_payload)
    with pytest.raises(ValueError, match="above the declared cap"):
        recall.main([*args, "--max-rows", "1"])


def test_ties_use_legal_listing_order_and_pair_obligation_masks_singles():
    hand = ["S3", "S3", "S4", "S4", "S5", "S5", "S6", "S6", "S7", "S7", "SA", "HA", "HA"]
    lead, observed = ["S2", "S2"], ["S7", "S7"]
    ordering = Ordering("H", "9")
    policy = SimpleNamespace(cap=5)
    actions, scores, target = recall._legal_reply(hand, lead, observed, ordering, policy)
    assert actions == [[f"S{i}"] * 2 for i in range(3, 8)] and target == 4
    neutral = np.zeros(54)
    favored = neutral.copy()
    favored[CARD_INDEX["S7"]] = 1
    favored[CARD_INDEX["SA"]] = favored[CARD_INDEX["HA"]] = 100
    assert recall._hits([neutral, favored], actions, scores, target) == 1
    omitted = recall._legal_reply(hand, lead, observed, ordering, SimpleNamespace(cap=4))
    assert recall._hits([neutral, favored], *omitted) == 0


def test_mixed_suit_reply_counts_use_enumerator_card_order():
    counts = np.zeros(54, dtype=int)
    counts[[CARD_INDEX["S3"], CARD_INDEX["HA"]]] = 1
    observed = recall._cards(counts)
    actions, _, target = recall._legal_reply(["S3", "HA", "H3"], ["S4", "S4"], observed,
                                             Ordering("D", "9"), SimpleNamespace(cap=5))
    assert observed == actions[target] == ["HA", "S3"]


def test_end_value_joins_pinned_sidecars_and_matches_training_loss(tmp_path, capsys):
    import hashlib
    from statistics import NormalDist
    from shengji.train import unified_readout as ur

    store = write_store(tmp_path / "store", [synthetic_cluster(seed) for seed in range(1000, 1005)])
    extract = extract_dir(store, tmp_path / "extract", calib=.2, test=.2, task_clusters=2)
    manifest = hashlib.sha256((store / "manifest.json").read_bytes()).hexdigest()
    paths = [_readout_ckpt(tmp_path, seed=i) for i in (0, 1)]
    for path in paths:
        state = torch.load(path, weights_only=True)
        state["run"] = {"data": [str(tmp_path / "fit")], "calib_data": None}
        torch.save(state, path)
    args = ["--baseline", str(paths[0]), "--candidate", str(paths[1]), "--data", str(extract),
            "--reply-cap", "8", "--max-rows", "2000", "--end-value-store", str(store)]
    with pytest.raises(ValueError, match="differs from the matched fit pin"):
        recall.main([*args, "0" * 64])
    recall.main([*args, manifest])
    report = json.loads(capsys.readouterr().out)
    stats = report["candidates"][str(paths[1])]["trick_end_value"]
    assert report["outcome_manifest_sha256"] == {str(store): manifest}

    entries, _ = recall.held._entries([str(extract)])
    index, verified = recall.us.OutcomeIndex(), recall.bs._Verified()
    part = recall.bs.concat_parts([recall.us.load_unified_part(entry, verified, index) for entry in entries])
    totals = []
    for path in paths:
        model, _ = ur.load_checkpoint(path)
        model.eval()
        per_deal = []
        with torch.inference_mode():
            for deal in np.unique(part["deal"]):
                rows = np.flatnonzero(part["deal"] == deal)
                rounds = np.unique(part["row_round"][rows])
                batch = recall.us.to_device(ur.make_batch(part, rounds, rows), "cpu")
                terms = ur.losses(model, batch)
                per_deal.append((float(terms["ve_sum"]), int(terms["ends"])))
        totals.append(np.array(per_deal))
    counts = totals[0][:, 1]
    base, cand = (arm[:, 0].sum() / counts.sum() for arm in totals)
    gain = base - cand
    residual = totals[0][:, 0] - totals[1][:, 0] - gain * counts
    se = residual.std(ddof=1) * np.sqrt(len(counts)) / counts.sum()
    assert stats["leaves"] == counts.sum() and stats["deals"] == len(counts)
    assert stats["baseline_nll"] == pytest.approx(base, abs=1e-6)
    assert stats["candidate_nll"] == pytest.approx(cand, abs=1e-6)
    assert stats["relative_improvement"] == pytest.approx(gain / base, abs=1e-6)
    assert stats["absolute_improvement_lower80"] == pytest.approx(gain - NormalDist().inv_cdf(.8) * se, abs=2e-6)
