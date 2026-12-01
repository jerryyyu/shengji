import json
from itertools import combinations

import pytest

from dev.s176 import accepted_throw_truth as audit
from shengji.ai.heuristic import HeuristicBot
from shengji.engine.legal import validate_lead
from shengji.harvest import trajectory
from shengji.harvest.common import sha256_file


class FixtureBot(HeuristicBot):
    WIDEN = False
    last_decision_record = last_ballot = last_legal = last_exploration = last_widening = None
    explore_opportunities = short_search_decisions = zero_world_decisions = search_calls = rollouts = 0

    def decide_play(self, rnd, seat):
        if not rnd.trick.plays:
            want_refusal = not rnd.history
            opponents = [hand for i, hand in enumerate(rnd.hands) if i != seat]
            for first, second in combinations(sorted(set(rnd.hands[seat])), 2):
                if rnd.ordering.eff_suit(first) == rnd.ordering.eff_suit(second):
                    cards = [first, second]
                    _, message = validate_lead(cards, rnd.hands[seat], opponents, rnd.ordering)
                    if bool(message) == want_refusal:
                        return cards
        return super().decide_play(rnd, seat)


@pytest.fixture
def store(tmp_path, monkeypatch):
    # Only the fixture bot is substituted. The trajectory producer, JSONL
    # shard writer, manifest and both replay engines are the real ones.
    monkeypatch.setattr(trajectory, "make_trajectory_bot", lambda *a, **kw: FixtureBot())
    seed = 8
    config = trajectory.build_config(seed0=seed, cap=8, explore_rate=0)
    records, stats = trajectory.play_trajectory_cluster(config, 0, seed)
    assert any("engine_play" in record for record in records)
    sidecar = trajectory.publish_shard(tmp_path, config, 0, seed, records, stats)
    manifest = trajectory.build_run_manifest(config, {}, rounds=2, sidecars={0: sidecar},
                                             merged=None, out_dir=tmp_path)
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    return tmp_path, manifest, records


def _manifest_pin(root):
    return sha256_file(root / "manifest.json")


def test_generated_shards_audit_complete_true_plays(store, capsys):
    root, manifest, _ = store
    assert audit.main([str(root), "--manifest-sha256", _manifest_pin(root)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["rounds"] == 2
    assert report["play_decisions"] == manifest["counts"]["decisions"]
    assert report["play_decisions_with_exclusions"] > 0
    assert report["truth_violating_decisions"] == report["truth_forbidden_assignments"] == 0


def test_unsound_exclusion_counts_as_truth_violation(store, monkeypatch, capsys):
    root, manifest, _ = store
    real_forbidden = audit.accepted_throw_forbidden

    def unsound(rnd, seat, codes):
        table = real_forbidden(rnd, seat, codes)
        opponent = (seat + 1) % 4
        if any(table.values()) and rnd.hands[opponent]:
            table[opponent].add(rnd.hands[opponent][0])
        return table

    monkeypatch.setattr(audit, "accepted_throw_forbidden", unsound)
    assert audit.main([str(root), "--manifest-sha256", _manifest_pin(root)]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["play_decisions"] == manifest["counts"]["decisions"]
    assert report["truth_violating_decisions"] == report["truth_forbidden_assignments"] > 0
    assert report["first_violation"].startswith(manifest["run_id"] + ":0:")


def test_bad_pin_and_truncated_mirror_refuse(store):
    root, manifest, records = store
    with pytest.raises(ValueError, match="bytes differ"):
        audit.audit_store(root, "0" * 64)

    # Simulate a faulty publisher that seals a shard missing its last play.
    last_ply = max(record.get("ply") or 0 for record in records)
    omitted = False
    missing_last = []
    for record in records:
        if not omitted and record.get("ply") == last_ply:
            omitted = True
            continue
        missing_last.append(record)
    path = root / manifest["shards"][0]["path"]
    path.unlink()
    n, digest = trajectory.write_jsonl(path, missing_last)
    manifest["shards"][0].update(sha256=digest, records=n, bytes=path.stat().st_size)
    manifest["counts"]["decisions"] -= 1
    (root / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="truncated mirror"):
        audit.audit_store(root, _manifest_pin(root))


def test_refusal_audit_replays_committed_throws_and_rejects_false_negatives(store, capsys, monkeypatch):
    root, _, records = store
    args = [str(root), "--manifest-sha256", _manifest_pin(root), "--check-refusals"]
    assert audit.main(args) == 0
    result = json.loads(capsys.readouterr().out)["refusal_replay"]
    expected = sum("engine_play" in r and sorted(r["action"]) != sorted(r["engine_play"])
                   for r in records)
    assert result["refused_throws"] == expected > 0
    assert result["engine_checks"] >= result["decisions_with_refusals"] > expected
    assert result["failed_engine_checks"] == 0
    monkeypatch.setattr(audit, "refusal_consistent", lambda *args: False)
    assert audit.main(args) == 1
    failed = json.loads(capsys.readouterr().out)["refusal_replay"]
    assert failed["failed_engine_checks"] == result["engine_checks"]
    assert failed["first_violation"]


def test_lost_refusal_notice_refuses_instead_of_vacuous_pass(store, monkeypatch):
    from shengji.ai.refusal import RefusalLedger

    root, _, _ = store
    monkeypatch.setattr(RefusalLedger, "observe", lambda self, rnd: [])
    with pytest.raises(ValueError, match="refusal ledger differs"):
        audit.audit_store(root, _manifest_pin(root), check_refusals=True)
