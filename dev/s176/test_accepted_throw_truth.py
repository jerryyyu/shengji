import json
import subprocess
import sys
from collections import Counter
from dataclasses import replace
from itertools import combinations, product
from types import SimpleNamespace

import pytest

from dev.s176 import accepted_throw_truth as audit
from dev.s176 import audit_reports, historical_replay
from shengji.ai import belief_constraints
from shengji.ai.heuristic import HeuristicBot
from shengji.ai.refusal import Refusal, refusal_consistent
from shengji.engine.cards import Ordering
from shengji.engine.legal import validate_lead
from shengji.engine.round import Trick, TrickPlay
from shengji.harvest import trajectory
from shengji.harvest.common import sha256_file


class FixtureBot(HeuristicBot):
    WIDEN = False
    last_decision_record = last_ballot = last_legal = last_exploration = last_widening = None
    explore_opportunities = short_search_decisions = zero_world_decisions = search_calls = rollouts = 0

    def __init__(self, *, bury_show=False):
        self.bury_show = bury_show

    def decide_bury(self, rnd, seat):
        cards = super().decide_bury(rnd, seat)
        if self.bury_show:
            cards[0] = rnd.declaration["cards"][0]
        return cards

    def decide_play(self, rnd, seat):
        if not rnd.trick.plays:
            want_refusal = not rnd.history
            if want_refusal and not self.bury_show:
                # The keeper attempts the show with a weaker trump the engine forces.
                return ["C2", "H2"]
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
    seed = 8
    # This deal's banker is seat 1. Only its second-mirror bot buries the show.
    burier_seed = trajectory.mirror_seat_seeds(seed, 1)[1]
    monkeypatch.setattr(trajectory, "make_trajectory_bot",
                        lambda config, *, seed, **kw: FixtureBot(bury_show=seed == burier_seed))
    published = _publish_cluster(tmp_path, seed)
    assert any("engine_play" in record for record in published[2])
    return published


def _publish_cluster(tmp_path, seed):
    config = trajectory.build_config(seed0=seed, cap=8, explore_rate=0)
    records, stats = trajectory.play_trajectory_cluster(config, 0, seed)
    sidecar = trajectory.publish_shard(tmp_path, config, 0, seed, records, stats)
    manifest = trajectory.build_run_manifest(config, {}, rounds=2, sidecars={0: sidecar},
                                             merged=None, out_dir=tmp_path)
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    return tmp_path, manifest, records


def _manifest_pin(root):
    return sha256_file(root / "manifest.json")


@pytest.fixture
def historical_checkout(tmp_path, monkeypatch):
    tree = tmp_path / "historical"
    module = tree / "server/shengji/harvest/rebuild.py"
    module.parent.mkdir(parents=True)
    (tree / ".gitignore").write_text("__pycache__/\n")
    module.write_text(
        "from shengji.harvest.rebuild import round_from_setup as current\n"
        "calls = []\n"
        "def round_from_setup(deck, setup):\n"
        "    calls.append(setup)\n"
        "    return current(deck, setup)\n"
    )
    git = ["git", "-C", str(tree)]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "--", ".gitignore", "server/shengji/harvest/rebuild.py"], check=True)
    subprocess.run([*git, "-c", "user.email=test@example.invalid", "-c", "user.name=Fixture",
                    "commit", "-qm", "historical fixture"], check=True)
    head = subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()
    monkeypatch.setattr(historical_replay, "R55_HEAD", head)
    yield tree, module, head
    for name in list(sys.modules):
        if name == historical_replay.PACKAGE or name.startswith(historical_replay.PACKAGE + "."):
            sys.modules.pop(name)


def test_historical_factory_requires_matching_manifest_and_clean_exact_checkout(historical_checkout, monkeypatch):
    tree, module, head = historical_checkout
    manifest = {"identity": {"git_sha": head}}
    for wrong in ({}, {"identity": {"git_sha": "0" * 40}}):
        with pytest.raises(ValueError, match="requires an R55 trajectory manifest"):
            historical_replay.round_factory(tree, wrong)
    with monkeypatch.context() as wrong_head:
        wrong_head.setattr(historical_replay, "R55_HEAD", "0" * 40)
        with pytest.raises(ValueError, match="clean pinned R55 checkout"):
            historical_replay.round_factory(tree, {"identity": {"git_sha": "0" * 40}})
    unchanged = module.read_text()
    module.write_text(unchanged + "# tracked edit\n")
    with pytest.raises(ValueError, match="clean pinned R55 checkout"):
        historical_replay.round_factory(tree, manifest)
    module.write_text(unchanged)
    untracked = tree / "untracked.py"
    untracked.touch()
    with pytest.raises(ValueError, match="clean pinned R55 checkout"):
        historical_replay.round_factory(tree, manifest)
    untracked.unlink()
    factory = historical_replay.round_factory(tree, manifest)
    assert factory.__module__ == f"{historical_replay.PACKAGE}.harvest.rebuild"
    assert factory.__code__.co_filename == str(module)
    assert not any(str(tree) in str(getattr(mod, "__file__", "")) for name, mod in sys.modules.items()
                   if name == "shengji" or name.startswith("shengji."))


def test_historical_factory_routes_diagnostic_and_audit_and_binds_aggregate(store, historical_checkout, monkeypatch):
    root, manifest, _ = store
    tree, _, head = historical_checkout
    manifest["identity"]["git_sha"] = head
    (root / "manifest.json").write_text(json.dumps(manifest))
    pin = _manifest_pin(root)
    factory = historical_replay.round_factory(tree, manifest)
    calls = sys.modules[factory.__module__].calls
    diagnostic = audit.locate_replay_refusal(root, pin, 0, 1, historical_tree=tree)
    assert diagnostic["replay_head"] == head
    assert len(calls) == 2
    report = audit.audit_store(root, pin, historical_tree=tree, check_banker_declarations=True,
                               check_pair_witnesses=True,
                               check_follow_bounds=True, check_accepted_bounds=True, check_refusal_clauses=True)
    assert report["replay_head"] == head
    assert len(calls) == 4

    report["producer_head"] = "a" * 40
    inventory = {"fixture": {key: report[key] for key in audit_reports.IDENTITY}}
    monkeypatch.setattr(audit_reports, "PRIMARY_LEGS", {"fixture"})
    monkeypatch.setattr(audit_reports, "LEG_ROUNDS", 2)
    monkeypatch.setattr(audit_reports, "PRIMARY_DECISIONS", report["play_decisions"])
    path = root / "report.json"
    path.write_text(json.dumps(report))
    kwargs = dict(require_s180=True, producer_head=report["producer_head"])
    assert audit_reports.summarize(inventory, [path], replay_head=head, **kwargs)["replay_head"] == head
    with pytest.raises(ValueError, match="replay head differs"):
        audit_reports.summarize(inventory, [path], **kwargs)
    del report["replay_head"]
    path.write_text(json.dumps(report))
    with pytest.raises(ValueError, match="replay head differs"):
        audit_reports.summarize(inventory, [path], replay_head=head, **kwargs)


def test_replay_diagnostic_uses_the_published_shard_and_rejects_wrong_span(store, capsys):
    root, manifest, _ = store
    args = [str(root), "--manifest-sha256", _manifest_pin(root), "--locate-replay-refusal"]
    assert audit.main([*args, "0", "1"]) == 0
    assert json.loads(capsys.readouterr().out) == dict(
        scope="replay_only", run_id=manifest["run_id"], start=0, count=1,
        play_decisions=manifest["counts"]["decisions"],
    )
    with pytest.raises(SystemExit) as refusal:
        audit.main([*args, "1", "1"])
    assert refusal.value.code == 2
    assert "outside the pinned manifest" in capsys.readouterr().err


def test_aggregate_consumes_full_producer_report(store, tmp_path, capsys, monkeypatch):
    root, manifest, records = store
    leg = "fixture"
    inventory_path = tmp_path / "inventory.json"
    report_path = tmp_path / "report.json"
    decisions = manifest["counts"]["decisions"]
    inventory = {leg: {"manifest_sha256": _manifest_pin(root), "run_id": manifest["run_id"],
                       "policy": manifest["config"]["policy"], "rounds": manifest["rounds"],
                       "play_decisions": decisions}}
    inventory_path.write_text(json.dumps(inventory))
    monkeypatch.setattr(audit_reports, "PRIMARY_LEGS", {leg})
    monkeypatch.setattr(audit_reports, "LEG_ROUNDS", 2)
    monkeypatch.setattr(audit_reports, "PRIMARY_DECISIONS", decisions)
    monkeypatch.setattr(audit_reports, "PRIMARY_INVENTORY_SHA256", sha256_file(inventory_path))
    real_git = subprocess.check_output
    producer_head = real_git(["git", "rev-parse", "HEAD"], text=True).strip()
    dirty = False

    def git_output(cmd, **kwargs):
        if cmd[-2:] == ["status", "--porcelain"]:
            return " M dev/s176/accepted_throw_truth.py\n" if dirty else ""
        return real_git(cmd, **kwargs)

    monkeypatch.setattr(audit.subprocess, "check_output", git_output)
    producer = [str(root), "--manifest-sha256", _manifest_pin(root), "--check-pair-witnesses",
                "--check-banker-declarations", "--check-follow-bounds"]
    reader = ["--inventory", str(inventory_path), "--inventory-sha256", sha256_file(inventory_path)]

    assert audit.main(producer) == 0
    legacy = capsys.readouterr().out
    report_path.write_text(legacy)
    assert audit_reports.main([*reader, str(report_path)]) == 0
    assert "producer_head" not in json.loads(capsys.readouterr().out)
    reader += ["--producer-head", producer_head]
    with pytest.raises(SystemExit) as exc:
        audit_reports.main([*reader, str(report_path)])
    assert exc.value.code == 2
    assert "report producer head differs" in capsys.readouterr().err

    with pytest.raises(SystemExit) as exc:
        audit.main([*producer, "--producer-head", "0" * 40])
    assert exc.value.code == 2
    assert "audit checkout differs" in capsys.readouterr().err
    producer += ["--producer-head", producer_head]
    dirty = True
    with pytest.raises(SystemExit) as exc:
        audit.main(producer)
    assert exc.value.code == 2
    assert "audit checkout has local changes" in capsys.readouterr().err
    dirty = False

    assert audit.main(producer) == 0
    report_path.write_text(capsys.readouterr().out)
    report = json.loads(report_path.read_text())
    assert report["producer_head"] == producer_head
    with pytest.raises(SystemExit) as exc:
        audit_reports.main([*reader[:-2], str(report_path)])
    assert exc.value.code == 2
    assert "tagged report requires an expected producer head" in capsys.readouterr().err
    assert audit_reports.main([*reader, str(report_path)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert (result["status"], result["rounds"], result["play_decisions"]) == ("PASS", 2, decisions)
    for section in ("refusal_replay", "banker_declaration", "follow_bounds", "pair_witness"):
        assert result["checks"][section] == report[section]
    assert result["checks"]["banker_declaration"]["legacy_false_hand_pins"] > 0
    assert result["producer_head"] == producer_head

    for patch, message in (
        ({"manifest_sha256": "0" * 64}, "unapproved leg report"),
        ({"producer_head": "0" * 40}, "report producer head differs"),
        ({"play_decisions": decisions - 1}, "denominator differs"),
        ({"follow_bounds": {}}, "invalid or unapproved leg report"),
        ({"pair_witness": {"play_decisions": 0}}, "pair witness decision denominator"),
    ):
        report_path.write_text(json.dumps(report | patch))
        with pytest.raises(SystemExit) as exc:
            audit_reports.main([*reader, str(report_path)])
        assert exc.value.code == 2
        captured = capsys.readouterr()
        assert not captured.out and message in captured.err

    ref = next(record["source_ref"] for record in records if record.get("ply") == 0)
    for section, patch, message in (
        (audit_reports.SCOPE, {"play_decisions_with_exclusions": decisions + 1},
         "play_decisions_with_exclusions exceeds play_decisions"),
        (audit_reports.SCOPE, {"truth_forbidden_assignments": 1, "first_violation": ref},
         "truth_violating_decisions disagrees with truth_forbidden_assignments"),
        (audit_reports.SCOPE, {"truth_violating_decisions": 1, "first_violation": ref},
         "truth_violating_decisions disagrees with truth_forbidden_assignments"),
        ("refusal_replay",
         {"failed_engine_checks": report["refusal_replay"]["engine_checks"] + 1, "first_violation": ref},
         "failed_engine_checks exceeds engine_checks"),
        ("refusal_replay", {"refused_throws": 0}, "refusal ledger without any refused throws"),
        ("banker_declaration", {"decisions_with_bounds": decisions + 1},
         "decisions_with_bounds exceeds play_decisions"),
        ("follow_bounds", {"pair_violations": report["follow_bounds"]["pair_checks"] + 1,
                           "truth_violating_decisions": 1, "first_violation": ref},
         "pair_violations exceeds pair_checks"),
        ("follow_bounds", {"void_violations": 1, "first_violation": ref},
         "truth_violating_decisions disagrees with void_violations"),
        ("pair_witness", {"base_truth_excluded_copies": 1, "first_base_violation": ref},
         "base_truth_violating_decisions disagrees with base_false_pinned_copies"),
        ("pair_witness", {"decisions_with_pair_refusals": 1,
                          "pair_refusal_checks": report["refusal_replay"]["engine_checks"] + 1},
         "pair refusal counts exceed refusal_replay counts"),
    ):
        corrupted = (report | patch if section == audit_reports.SCOPE
                     else report | {section: report[section] | patch})
        report_path.write_text(json.dumps(corrupted))
        with pytest.raises(SystemExit) as exc:
            audit_reports.main([*reader, str(report_path)])
        assert exc.value.code == 2
        captured = capsys.readouterr()
        assert not captured.out and message in captured.err

    report_path.write_text(json.dumps(report))
    with pytest.raises(ValueError, match="duplicate report"):
        audit_reports.summarize(inventory, [report_path, report_path], producer_head=producer_head)
    with pytest.raises(ValueError, match="missing leg reports"):
        audit_reports.summarize(inventory, [])
    inventory_path.write_text(json.dumps(inventory, indent=2))
    with pytest.raises(SystemExit) as exc:
        audit_reports.main([*reader, str(report_path)])
    assert exc.value.code == 2
    assert "inventory differs" in capsys.readouterr().err

    with pytest.raises(SystemExit) as exc:
        audit_reports.main(["--inventory", str(inventory_path), "--inventory-sha256",
                            sha256_file(inventory_path), *reader[-2:], str(report_path)])
    assert exc.value.code == 2
    assert "fixed primary inventory pin" in capsys.readouterr().err
    inventory_path.write_text(json.dumps(inventory))

    monkeypatch.setattr(audit, "refusal_consistent", lambda *args: False)
    assert audit.main(producer) == 1
    report_path.write_text(capsys.readouterr().out)
    assert audit_reports.main([*reader, str(report_path)]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "FAIL" and result["play_decisions"] == decisions
    assert result["checks"]["refusal_replay"]["failed_engine_checks"] > 0
    assert result["checks"]["refusal_replay"]["first_violation"].startswith(manifest["run_id"] + ":")


def test_checked_in_primary_inventory_matches_scope_and_pin():
    inventory = audit_reports._read(audit_reports.PRIMARY_INVENTORY,
                                    audit_reports.PRIMARY_INVENTORY_SHA256)
    assert len(audit_reports._index_inventory(inventory)) == 34


def test_primary_leg_inventory_checks_scope_and_denominator():
    inventory = {leg: {"manifest_sha256": f"{index:064x}", "run_id": leg, "policy": "fixture",
                       "rounds": 10_000, "play_decisions": 630_000}
                 for index, leg in enumerate(sorted(audit_reports.PRIMARY_LEGS))}
    first, second = list(inventory)[:2]
    inventory[first]["play_decisions"] += 21_708_688 - 34 * 630_000
    assert len(audit_reports._index_inventory(inventory)) == 34
    extra = "codex-r55-tranche4-leg05-v1"
    with pytest.raises(ValueError, match="wrong primary leg inventory"):
        audit_reports._index_inventory(inventory | {extra: inventory[first]})
    with pytest.raises(ValueError, match="wrong primary leg inventory"):
        audit_reports._index_inventory({leg: row for leg, row in inventory.items() if leg != first})
    with pytest.raises(ValueError, match="duplicate manifest or run"):
        audit_reports._index_inventory(inventory | {second: inventory[first]})
    inventory[first]["play_decisions"] -= 1
    with pytest.raises(ValueError, match="wrong primary play decision denominator"):
        audit_reports._index_inventory(inventory)


def test_generated_shards_audit_complete_true_plays(store, capsys):
    root, manifest, _ = store
    assert audit.main([str(root), "--manifest-sha256", _manifest_pin(root)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["rounds"] == 2
    assert report["play_decisions"] == manifest["counts"]["decisions"]
    assert report["play_decisions_with_exclusions"] > 0
    assert report["truth_violating_decisions"] == report["truth_forbidden_assignments"] == 0
    assert "banker_declaration" not in report
    assert "pair_witness" not in report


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


def test_banker_declaration_audit_covers_retained_and_buried_shows(store, capsys):
    root, manifest, records = store
    eligible_decisions = 0
    buried_show_decisions = 0
    for mirror in ("0", "1"):
        plays = sorted((r for r in records if r["source_ref"].split(":")[2] == mirror),
                       key=lambda r: r["ply"])
        setup = plays[0]["setup"]
        banker = setup["banker"]
        assert setup["declaration"]["seat"] == banker == 1
        assert setup["declaration"]["cards"] == ["H2"]
        assert ("H2" in setup["buried"]) == (mirror == "1")
        eligible = sum(r["seat"] != banker
                       and not any(p["seat"] == banker and "H2" in p["cards"]
                                   for p in r["plays_prefix"])
                       for r in plays)
        observers = sum(r["seat"] != banker for r in plays)
        if mirror == "0":
            assert "H2" in plays[0]["action"] and "H2" not in plays[0]["engine_play"]
            assert 0 < eligible < observers
        else:
            assert eligible == observers > 0
            buried_show_decisions = observers
        eligible_decisions += eligible

    args = [str(root), "--manifest-sha256", _manifest_pin(root), "--check-banker-declarations",
            "--check-refusals"]
    assert audit.main(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["rounds"] == 2
    assert report["play_decisions"] == manifest["counts"]["decisions"]
    assert report["refusal_replay"]["failed_engine_checks"] == 0
    assert report["banker_declaration"] == {
        "decisions_with_bounds": eligible_decisions,
        "bound_assignments": eligible_decisions,
        "legacy_false_hand_pins": buried_show_decisions,
        "decisions_with_legacy_false_hand_pins": buried_show_decisions,
        "truth_violating_decisions": 0,
        "first_violation": None,
    }


def test_missing_banker_declaration_bound_refuses_instead_of_vacuous_pass(store, capsys, monkeypatch):
    root, _, _ = store
    monkeypatch.setattr(audit.banker_support, "banker_kitty_bounds", lambda *a: {})
    args = [str(root), "--manifest-sha256", _manifest_pin(root), "--check-banker-declarations"]
    with pytest.raises(SystemExit) as exc:
        audit.main(args)
    assert exc.value.code == 2
    result = capsys.readouterr()
    assert result.out == ""
    assert "banker declaration bounds differ from committed plays" in result.err


def test_hand_only_banker_predicate_fails_when_the_show_is_buried(store, capsys, monkeypatch):
    root, manifest, _ = store
    matches = audit.banker_support._matches
    monkeypatch.setattr(audit.banker_support, "_matches",
                        lambda hands, kitty, banker, bounds: matches(hands, (), banker, bounds))
    args = [str(root), "--manifest-sha256", _manifest_pin(root), "--check-banker-declarations"]
    assert audit.main(args) == 1
    report = json.loads(capsys.readouterr().out)["banker_declaration"]
    assert report["truth_violating_decisions"] == report["decisions_with_legacy_false_hand_pins"] > 0
    assert report["first_violation"].startswith(manifest["run_id"] + ":0:1:")


def test_follow_bounds_use_previous_committed_plays_and_true_hands(store, capsys, monkeypatch):
    root, _, _ = store
    args = [str(root), "--manifest-sha256", _manifest_pin(root), "--check-follow-bounds",
            "--check-banker-declarations", "--check-refusals"]
    assert audit.main(args) == 0
    report = json.loads(capsys.readouterr().out)["follow_bounds"]
    assert report["void_checks"] > 0 and report["pair_checks"] > 0
    assert report["truth_violating_decisions"] == 0
    assert report["first_violation"] is None

    class MissingVoids(audit.Memory):
        def __init__(self, rnd, seat):
            super().__init__(rnd, seat)
            self.voids = {s: set() for s in range(4)}

    monkeypatch.setattr(audit, "Memory", MissingVoids)
    with pytest.raises(ValueError, match="earlier committed follows"):
        audit.audit_store(root, _manifest_pin(root), check_follow_bounds=True)


def test_follow_bounds_exercises_pair_and_tractor_failure(store, capsys, monkeypatch):
    root, _, _ = store

    class Overrestricted(audit.Memory):
        def __init__(self, rnd, seat):
            super().__init__(rnd, seat)
            for other, hand in enumerate(rnd.hands):
                if other != seat:
                    for code, count in Counter(hand).items():
                        if count >= 2:
                            suit = rnd.ordering.eff_suit(code)
                            self.pair_cap[other][suit] = 0
                            self.run_cap[other][suit] = 0

    monkeypatch.setattr(audit, "Memory", Overrestricted)
    assert audit.main([str(root), "--manifest-sha256", _manifest_pin(root), "--check-follow-bounds"]) == 1
    report = json.loads(capsys.readouterr().out)["follow_bounds"]
    assert report["pair_violations"] > 0 and report["tractor_violations"] > 0
    assert report["truth_violating_decisions"] > 0 and report["first_violation"]


def test_public_tractor_bound_reaches_the_store_reader(tmp_path, monkeypatch):
    from shengji.engine.combos import decompose

    class TractorLead(FixtureBot):
        def decide_play(self, rnd, seat):
            if not rnd.trick.plays:
                pairs = [c for c, n in Counter(rnd.hands[seat]).items() if n == 2]
                for low, high in combinations(pairs, 2):
                    cards = [low, low, high, high]
                    if (rnd.ordering.eff_suit(low) == rnd.ordering.eff_suit(high)
                            and decompose(cards, rnd.ordering).max_pair_run() == 2):
                        return cards
            return HeuristicBot.decide_play(self, rnd, seat)

    monkeypatch.setattr(trajectory, "make_trajectory_bot", lambda *args, **kw: TractorLead())
    _publish_cluster(tmp_path, seed=1)
    counts = audit.audit_store(tmp_path, _manifest_pin(tmp_path), check_follow_bounds=True)["follow_bounds"]
    assert counts["tractor_checks"] > 0
    assert counts["truth_violating_decisions"] == 0


class PairLead(FixtureBot):
    def decide_play(self, rnd, seat):
        if not rnd.trick.plays:
            hand = rnd.hands[seat]
            pairs = [card for card, count in Counter(hand).items() if count == 2]
            opponents = [other for s, other in enumerate(rnd.hands) if s != seat]
            for pair, single in product(pairs, sorted(set(hand))):
                if pair == single or rnd.ordering.eff_suit(pair) != rnd.ordering.eff_suit(single):
                    continue
                cards = [pair, pair, single]
                forced, message = validate_lead(cards, hand, opponents, rnd.ordering)
                if message and len(forced) == 2:
                    return cards
            return [hand[0]]
        return HeuristicBot.decide_play(self, rnd, seat)



def test_pair_witness_reaches_the_store_reader(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(trajectory, "make_trajectory_bot", lambda *a, **kw: PairLead())
    root, manifest, _ = _publish_cluster(tmp_path, seed=15)
    args = [str(root), "--manifest-sha256", _manifest_pin(root), "--check-pair-witnesses",
            "--check-refusal-clauses"]
    assert audit.main(args) == 0
    report = json.loads(capsys.readouterr().out)
    result = report["pair_witness"]
    assert result["play_decisions"] == report["play_decisions"] == manifest["counts"]["decisions"]
    assert result["pins"] >= result["decisions_with_pins"] > 0
    assert result["excluded_receivers"] > 0
    assert result["pair_refusal_checks"] >= result["decisions_with_pair_refusals"] > 0
    assert result["truth_violating_decisions"] == result["truth_excluded_copies"] == 0
    assert result["base_truth_violating_decisions"] == 0
    assert report["refusal_replay"]["failed_engine_checks"] == 0
    clauses = report["refusal_clauses"]
    assert clauses["pair_clause_checks"] == result["pair_refusal_checks"]
    assert sum(clauses[key] for key in ("single_clause_checks", "pair_clause_checks", "residual_checks")) == (
        report["refusal_replay"]["engine_checks"]
    )
    assert clauses["oracle_mismatches"] == clauses["truth_exclusions"] == 0

    unique_pin = audit.pair_witness.unique_pair_pin

    def wrong_holder(*args):
        pin = unique_pin(*args)
        if pin is not None:
            card, receiver = pin
            return card, (receiver + 1) % 3
        return None

    monkeypatch.setattr(audit.pair_witness, "unique_pair_pin", wrong_holder)
    assert audit.main(args) == 1
    failed = json.loads(capsys.readouterr().out)["pair_witness"]
    assert failed["play_decisions"] == result["play_decisions"]
    assert failed["base_truth_violating_decisions"] == 0
    assert failed["truth_excluded_copies"] >= failed["truth_violating_decisions"] > 0
    assert failed["first_violation"].startswith(manifest["run_id"] + ":0:")

    monkeypatch.setattr(audit.pair_witness, "unique_pair_pin", unique_pin)
    original_inputs = audit.belief_numpy.decision_inputs

    def false_memory_pin(rnd, seat, refusals, mem):
        inp = original_inputs(rnd, seat, refusals, mem)
        truth = audit.belief_labels(rnd, seat, mem)
        for row, free in enumerate(inp["n_c"]):
            if free != 1 or inp["K"][row].any():
                continue
            for receiver, actual in enumerate(truth[row]):
                if actual == 0 and inp["M"][row, receiver]:
                    inp["K"][row, receiver] = 1
                    inp["n_c"][row] = 0
                    inp["sizes"][receiver] -= 1
                    inp["M"][row] = False
                    return inp
        return inp

    monkeypatch.setattr(audit.belief_numpy, "decision_inputs", false_memory_pin)
    assert audit.main(args) == 1
    failed = json.loads(capsys.readouterr().out)["pair_witness"]
    assert failed["play_decisions"] == result["play_decisions"]
    assert failed["base_false_pinned_copies"] > 0
    assert failed["base_truth_excluded_copies"] > 0
    assert failed["base_truth_violating_decisions"] > 0
    assert failed["first_base_violation"].startswith(manifest["run_id"] + ":0:")

    compile_refusal = audit.compile_refusal

    def remove_pair_witness(rnd, refusal):
        constraint = compile_refusal(rnd, refusal)
        if isinstance(constraint, belief_constraints.PairRefusalConstraints):
            return replace(constraint, witness=())
        return constraint

    monkeypatch.setattr(audit, "compile_refusal", remove_pair_witness)
    assert audit.main([str(root), "--manifest-sha256", _manifest_pin(root),
                       "--check-refusal-clauses"]) == 1
    failed_clauses = json.loads(capsys.readouterr().out)["refusal_clauses"]
    assert failed_clauses["oracle_mismatches"] == failed_clauses["truth_exclusions"] == clauses["pair_clause_checks"]
    assert failed_clauses["first_violation"]


@pytest.mark.parametrize("lead", ["D7 D7 DA", "D3 D5", "D3 D3 D4 D4 DA"])
def test_copy_bounds_match_engine_on_all_small_allocations(lead):
    from shengji.ai.history_legality import ThrowEvent, first_throw_violation

    order = Ordering("S", "2")
    cards = tuple(lead.split())
    played = ("H8",) if cards == ("D3", "D5") else ("D8",)
    event = ThrowEvent(0, cards, (cards, played, (), ()), 0)
    bounds = audit.compile_accepted_throws([event], order)
    assert not bounds.residual
    assert bool(bounds.forbidden_tractors) == ("D4" in cards)
    if cards == ("D7", "D7", "DA"):
        assert bounds.upper[1, "D8"] == 0
        assert bounds.upper[2, "D8"] == bounds.upper[3, "DJ"] == 1
        assert (0, "DJ") not in bounds.upper
    outcomes = set()
    for holders in product(range(5), repeat=4):
        slots = [[] for _ in range(5)]
        for holder, card in zip(holders, ("D8", "D9", "D9", "H9"), strict=True):
            slots[holder].append(card)
        hands = slots[:4]
        expected = first_throw_violation([event], hands, order) is None
        outcomes.add(expected)
        assert bounds.accepts(hands) == expected
    assert outcomes == {False, True}


def test_tractor_clauses_match_engine_with_alternative_trump_pairs(monkeypatch):
    from shengji.ai.history_legality import ThrowEvent, first_throw_violation

    order = Ordering("S", "2")
    lead = ("SK", "SK", "SA", "SA", "BJ")
    event = ThrowEvent(0, lead, (lead, ("C2", "S2"), (), ()), 0)
    bounds = audit.compile_accepted_throws([event], order)
    assert bounds.forbidden_tractors and not bounds.residual

    def no_replay(*args):
        pytest.fail("a compiled accepted tractor called the engine")

    monkeypatch.setattr(belief_constraints, "first_throw_violation", no_replay)
    pool = ("C2", "D2", "D2", "S2", "LJ", "LJ")
    outcomes = set()
    for holders in product(range(5), repeat=len(pool)):
        slots = [[] for _ in range(5)]
        for holder, card in zip(holders, pool, strict=True):
            slots[holder].append(card)
        hands = slots[:4]
        expected = first_throw_violation([event], hands, order) is None
        outcomes.add(expected)
        assert bounds.accepts(hands) == expected
    assert outcomes == {False, True}

    assert not bounds.accepts([[], ["C2", "S2"], [], []])
    assert not bounds.accepts([[], ["D2", "D2", "S2"], [], []])
    assert bounds.accepts([[], ["C2"], ["S2"], []])
    assert bounds.accepts([[], ["D2", "S2"], ["D2"], []])

    public_run = replace(event, later=(lead, ("D2", "D2", "S2", "S2"), (), ()))
    assert not audit.compile_accepted_throws([public_run], order).accepts([[] for _ in range(4)])
    assert first_throw_violation([public_run], [[] for _ in range(4)], order) == 0


def test_incomplete_lead_ownership_stays_with_replay():
    from shengji.ai.history_legality import ThrowEvent

    event = ThrowEvent(0, ("D3", "D5"), (("D3",), (), (), ()), 0)
    bounds = audit.compile_accepted_throws([event], Ordering("S", "2"))
    assert bounds.residual == (event,)
    assert bounds.accepts([["D5"], [], [], []])
    assert not bounds.accepts([[], [], [], []])


def test_accepted_copy_bounds_reach_store_reader(store, capsys, monkeypatch):
    root, manifest, _ = store
    assert audit.main([str(root), "--manifest-sha256", _manifest_pin(root),
                       "--check-accepted-bounds"]) == 0
    report = json.loads(capsys.readouterr().out)["accepted_bounds"]
    assert report["decisions"] == manifest["counts"]["decisions"]
    assert report["with_events"] >= report["with_copy_caps"] > 0
    assert report["truth_exclusions"] == report["oracle_mismatches"] == 0

    compile_bounds = audit.compile_accepted_throws

    def exclude_true_assignment(events, order):
        constraints = compile_bounds(events, order)
        if events:
            constraints.upper[0, "SJ"] = -1
        return constraints

    monkeypatch.setattr(audit, "compile_accepted_throws", exclude_true_assignment)
    assert audit.main([str(root), "--manifest-sha256", _manifest_pin(root),
                       "--check-accepted-bounds"]) == 1
    bad = json.loads(capsys.readouterr().out)["accepted_bounds"]
    assert bad["truth_exclusions"] == bad["oracle_mismatches"] == report["with_events"]
    assert bad["first_violation"]


def test_accepted_and_refusal_clauses_reach_cohort_merger(tmp_path, capsys, monkeypatch):
    lead = ["D2", "D2", "C2", "C2", "BJ"]

    class TractorFixtureBot(PairLead):
        def decide_play(self, rnd, seat):
            if not rnd.trick.plays and not (Counter(lead) - Counter(rnd.hands[seat])):
                opponents = [hand for holder, hand in enumerate(rnd.hands) if holder != seat]
                if rnd.ordering.trump_suit == "C" and rnd.ordering.trump_rank == "2":
                    actual, message = validate_lead(lead.copy(), rnd.hands[seat], opponents, rnd.ordering)
                    if message is None:
                        return actual
            proposed = super().decide_play(rnd, seat)
            if not rnd.trick.plays and len(proposed) == 1:
                hand = rnd.hands[seat]
                opponents = [other for holder, other in enumerate(rnd.hands) if holder != seat]
                for first, second in combinations(sorted(set(hand)), 2):
                    if rnd.ordering.eff_suit(first) == rnd.ordering.eff_suit(second):
                        cards = [first, second]
                        _, message = validate_lead(cards, hand, opponents, rnd.ordering)
                        if message:
                            return cards
            return proposed

    monkeypatch.setattr(trajectory, "make_trajectory_bot", lambda *args, **kwargs: TractorFixtureBot())
    root, manifest, _ = _publish_cluster(tmp_path, seed=15)
    manifest_pin = _manifest_pin(root)
    decisions = manifest["counts"]["decisions"]
    inventory = {"full": dict(manifest_sha256=manifest_pin, run_id=manifest["run_id"],
                              policy=manifest["config"]["policy"], rounds=2, play_decisions=decisions)}
    inventory_path = tmp_path / "inventory.json"
    inventory_path.write_text(json.dumps(inventory))
    inventory_pin = sha256_file(inventory_path)
    monkeypatch.setattr(audit_reports, "PRIMARY_LEGS", set(inventory))
    monkeypatch.setattr(audit_reports, "LEG_ROUNDS", 2)
    monkeypatch.setattr(audit_reports, "PRIMARY_DECISIONS", decisions)
    monkeypatch.setattr(audit_reports, "PRIMARY_INVENTORY_SHA256", inventory_pin)
    producer_head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    # Head provenance enforcement itself is exercised by the full producer test.
    monkeypatch.setattr(audit, "_verify_producer_head", lambda expected: None)
    produce = [str(root), "--manifest-sha256", manifest_pin, "--producer-head", producer_head,
               "--check-accepted-bounds", "--check-refusal-clauses", "--check-pair-witnesses",
               "--check-banker-declarations", "--check-follow-bounds"]
    report_path = tmp_path / "leg-report.json"
    merge = ["--inventory", str(inventory_path), "--inventory-sha256", inventory_pin,
             "--require-s180", "--producer-head", producer_head, str(report_path)]
    assert audit.main(produce) == 0
    report_path.write_text(capsys.readouterr().out)
    report = json.loads(report_path.read_text())
    accepted = report["accepted_bounds"]
    assert accepted["decisions"] == decisions
    assert 0 < accepted["with_tractor_clauses"] <= accepted["with_events"]
    assert report["refusal_clauses"]["pair_clause_checks"] > 0
    assert report["refusal_clauses"]["single_clause_checks"] > 0
    assert audit_reports.main(merge) == 0
    result = json.loads(capsys.readouterr().out)
    for section in ("accepted_bounds", "refusal_clauses"):
        assert result["checks"][section] == report[section]

    accepted_fallback = report | {"accepted_bounds": accepted | {"with_replay_fallback": 1}}
    report_path.write_text(json.dumps(accepted_fallback))
    assert audit_reports.main(merge) == 0
    assert json.loads(capsys.readouterr().out)["checks"]["accepted_bounds"]["with_replay_fallback"] == 1

    clauses = report["refusal_clauses"]
    replay_only = report | {
        "accepted_bounds": accepted | {"with_tractor_clauses": 0},
        "refusal_clauses": clauses | {"single_clause_checks": 0, "pair_clause_checks": 0,
                                      "residual_checks": report["refusal_replay"]["engine_checks"]},
    }
    report_path.write_text(json.dumps(replay_only))
    assert audit_reports.main(merge) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["checks"]["accepted_bounds"]["with_tractor_clauses"] == 0
    assert result["checks"]["refusal_clauses"]["pair_clause_checks"] == 0
    # Old producer reports counted every single in replay.
    del replay_only["refusal_clauses"]["single_clause_checks"]
    report_path.write_text(json.dumps(replay_only))
    assert audit_reports.main(merge) == 0
    assert json.loads(capsys.readouterr().out)["checks"]["refusal_clauses"]["single_clause_checks"] == 0

    def refuse(corrupted, message):
        report_path.write_text(json.dumps(corrupted))
        with pytest.raises(SystemExit) as exc:
            audit_reports.main(merge)
        assert exc.value.code == 2
        captured = capsys.readouterr()
        assert not captured.out and message in captured.err

    for section in ("accepted_bounds", "refusal_clauses"):
        refuse({key: value for key, value in report.items() if key != section}, section)
    refuse(report | {"accepted_bounds": accepted | {"decisions": decisions - 1}},
           "decision denominator differs")
    refuse(report | {"accepted_bounds": accepted | {"with_tractor_clauses": decisions + 1}},
           "with_tractor_clauses exceeds with_events")
    incomplete = {key: value for key, value in accepted.items() if key != "with_tractor_clauses"}
    refuse(report | {"accepted_bounds": incomplete}, "with_tractor_clauses")
    for field in ("pair_clause_checks", "single_clause_checks"):
        refuse(report | {"refusal_clauses": clauses | {field: 0}}, "checks do not cover refusal replay")
    omitted_single = {key: value for key, value in clauses.items() if key != "single_clause_checks"}
    refuse(report | {"refusal_clauses": omitted_single}, "checks do not cover refusal replay")
    refuse(report | {"refusal_clauses": clauses | {"truth_exclusions": 1}},
           "invalid first_violation")

    compile_bounds = audit.compile_accepted_throws

    def false_tractor(events, order):
        constraints = compile_bounds(events, order)
        if constraints.forbidden_tractors:
            return replace(constraints, forbidden_tractors=((),))
        return constraints

    monkeypatch.setattr(audit, "compile_accepted_throws", false_tractor)
    assert audit.main(produce) == 1
    report_path.write_text(capsys.readouterr().out)
    assert audit_reports.main(merge) == 1
    corrupted = json.loads(capsys.readouterr().out)
    assert corrupted["status"] == "FAIL"
    mutant = corrupted["checks"]["accepted_bounds"]
    assert mutant["truth_exclusions"] == mutant["oracle_mismatches"] == accepted["with_tractor_clauses"]
    assert mutant["first_violation"]
    monkeypatch.setattr(audit, "compile_accepted_throws", compile_bounds)
    compile_refusal = audit.compile_refusal

    for compiled_type, count in (
        (belief_constraints.PairRefusalConstraints, "pair_clause_checks"),
        (belief_constraints.SingleRefusalConstraints, "single_clause_checks"),
    ):
        def missing_witness(rnd, refusal):
            constraint = compile_refusal(rnd, refusal)
            if isinstance(constraint, compiled_type):
                return replace(constraint, witness=())
            return constraint

        monkeypatch.setattr(audit, "compile_refusal", missing_witness)
        assert audit.main(produce) == 1
        report_path.write_text(capsys.readouterr().out)
        assert audit_reports.main(merge) == 1
        corrupted = json.loads(capsys.readouterr().out)
        assert corrupted["status"] == "FAIL"
        mutant = corrupted["checks"]["refusal_clauses"]
        assert mutant["truth_exclusions"] == mutant["oracle_mismatches"] == clauses[count]
        assert mutant["first_violation"]


def _refusal_prefix(attempted, forced, later=()):
    refusal = Refusal(0, tuple(attempted.split()), tuple(forced.split()), 0)
    plays = [TrickPlay(0, list(refusal.forced)), *later]
    return SimpleNamespace(ordering=Ordering("S", "2"), history=[], trick=Trick(0, plays)), refusal


@pytest.mark.parametrize("higher_component", ["DJ", "DJ DJ"])
def test_forced_pair_clause_matches_engine_on_small_allocations(higher_component, monkeypatch):
    rnd, refusal = _refusal_prefix(
        f"D7 D7 {higher_component}", "D7 D7",
        [TrickPlay(1, ["D4", "D4"]), TrickPlay(2, ["D5", "D5"]), TrickPlay(3, ["D6", "D6"])],
    )
    rnd.history.append(rnd.trick)
    rnd.trick = Trick(0, [TrickPlay(0, ["D3"]), TrickPlay(1, ["D8"])])
    constraint = belief_constraints.compile_refusal(rnd, refusal)
    assert isinstance(constraint, belief_constraints.PairRefusalConstraints)
    assert belief_constraints.CopyMinimum(1, "D8", 1) in constraint.witness
    assert belief_constraints.CopyMinimum(2, "D8", 2) in constraint.witness
    assert all(literal.holder != 0 and literal.code != "H8" for literal in constraint.witness)
    assert constraint.ownership == (belief_constraints.CopyMinimum(0, "DJ", len(higher_component.split())),)
    if higher_component == "DJ":
        assert constraint.upper[1, "DQ"] == 0
    else:
        assert constraint.upper == {}

    def replay(*args):
        pytest.fail("a compiled pair clause called the engine")

    monkeypatch.setattr(belief_constraints, "validate_lead", replay)
    fixed = higher_component.split()[:-1]
    outcomes = set()
    for holders in product(range(5), repeat=5):
        slots = [list(fixed), [], [], [], []]
        for holder, card in zip(holders, ("DJ", "D8", "D9", "D9", "DQ"), strict=True):
            slots[holder].append(card)
        hands = slots[:4]
        expected = refusal_consistent(rnd, hands, refusal)
        outcomes.add(expected)
        assert constraint.accepts(hands) == expected
    assert outcomes == {False, True}

    held = higher_component.split()
    assert constraint.accepts([held, [], ["D9", "D9"], []])
    assert not constraint.accepts([held, [], ["D9"], ["D9"]])
    assert constraint.accepts([held, ["D8"], [], []])
    assert not constraint.accepts([held, [], ["D8"], []])
    assert not constraint.accepts([[], ["D8"], [], []])
    assert constraint.accepts([held, ["D8"], [], ["DQ"]]) == (higher_component == "DJ DJ")


def test_forced_pair_clause_can_be_satisfied_by_public_plays_alone():
    rnd, refusal = _refusal_prefix("D7 D7 DA", "D7 D7", [TrickPlay(1, ["D8", "D8"])])
    constraint = belief_constraints.compile_refusal(rnd, refusal)
    hands = [["DA"], [], [], []]
    assert belief_constraints.CopyMinimum(1, "D8", 0) in constraint.witness
    assert constraint.accepts(hands) == refusal_consistent(rnd, hands, refusal) is True


def test_forced_pair_clause_uses_canonical_pair_at_tied_trump_levels():
    rnd, refusal = _refusal_prefix("D2 D2 C2 C2", "C2 C2")
    constraint = belief_constraints.compile_refusal(rnd, refusal)
    assert isinstance(constraint, belief_constraints.PairRefusalConstraints)
    assert all(literal.code != "H2" for literal in constraint.witness)
    for code, expected in [("H2", False), ("S2", True)]:
        hands = [["D2", "D2"], [code, code], [], []]
        assert constraint.accepts(hands) == refusal_consistent(rnd, hands, refusal) == expected


@pytest.mark.parametrize(("attempted", "forced", "retained", "pool"), [
    ("D3 DA", "DA", ["D3"], ("D8",)),
    ("D3 D3 D4 D4 DA", "D3 D3 D4 D4", ["DA"], ("D5", "D5", "D6", "D6")),
    ("C2 C2 D2 D2", "D2 D2", ["C2", "C2"], ("S2", "S2")),
])
def test_unsupported_refusals_replay_engine(attempted, forced, retained, pool):
    rnd, refusal = _refusal_prefix(attempted, forced)
    constraint = belief_constraints.compile_refusal(rnd, refusal)
    assert isinstance(constraint, belief_constraints.RefusalReplay)
    outcomes = set()
    for holders in product(range(5), repeat=len(pool)):
        slots = [list(retained), [], [], [], []]
        for holder, card in zip(holders, pool, strict=True):
            slots[holder].append(card)
        expected = refusal_consistent(rnd, slots[:4], refusal)
        outcomes.add(expected)
        assert constraint.accepts(slots[:4]) == expected
    assert outcomes == ({False, True} if forced.startswith("D3 D3") else {False})


def test_forced_single_clause_matches_engine_with_later_plays_and_alternative_witnesses(monkeypatch):
    rnd, refusal = _refusal_prefix("D7 DJ DA DA", "D7")
    rnd.history.append(rnd.trick)
    rnd.trick = Trick(0, [TrickPlay(0, ["DA"])])
    clause = belief_constraints.compile_refusal(rnd, refusal)
    assert isinstance(clause, belief_constraints.SingleRefusalConstraints)
    assert clause.ownership == (
        belief_constraints.CopyMinimum(0, "DJ", 1),
        belief_constraints.CopyMinimum(0, "DA", 1),
    )

    def replay(*args):
        pytest.fail("a compiled single clause called the engine")

    monkeypatch.setattr(belief_constraints, "validate_lead", replay)
    outcomes = set()
    for holders in product(range(5), repeat=5):
        slots = [[], [], [], [], []]
        for holder, card in zip(holders, ("DJ", "DA", "D8", "D9", "H8"), strict=True):
            slots[holder].append(card)
        hands = slots[:4]
        expected = refusal_consistent(rnd, hands, refusal)
        outcomes.add(expected)
        assert clause.accepts(hands) == expected
    assert outcomes == {False, True}

    rnd.trick.plays.append(TrickPlay(1, ["D8"]))
    clause = belief_constraints.compile_refusal(rnd, refusal)
    assert belief_constraints.CopyMinimum(1, "D8", 0) in clause.witness
    hands = [["DJ", "DA"], [], [], []]
    assert clause.accepts(hands) == refusal_consistent(rnd, hands, refusal) is True
    assert not clause.accepts([["DJ"], [], [], []])


def test_forced_single_uses_canonical_tied_trump_component():
    rnd, refusal = _refusal_prefix("D2 C2", "C2")
    clause = belief_constraints.compile_refusal(rnd, refusal)
    assert isinstance(clause, belief_constraints.SingleRefusalConstraints)
    for card, expected in (("H2", False), ("S2", True)):
        hands = [["D2"], [card], [], []]
        assert clause.accepts(hands) == refusal_consistent(rnd, hands, refusal) == expected
