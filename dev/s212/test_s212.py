from hashlib import sha256
import json
import os
from pathlib import Path

import pytest

from dev.s212 import generality, reader

from shengji.ai.heuristic import HeuristicBot
from shengji.ai.smart import SmartBot

ENV_KEY = "SHENGJI_PV_S212_PROBE"


class FixtureBot(HeuristicBot):
    """A served-release stand-in: records the environment each decision saw."""

    def __init__(self, name, seen, faults=()):
        super().__init__()
        self.policy_name, self.seen, self.faults = name, seen, set(faults)
        self.last_declare_record = self.last_decision_record = self.last_bury_record = None

    def declare_gate(self, rnd, seat, final=False):
        return None, False

    def decide_bury(self, rnd, seat):
        self.seen.append(("bury", self.policy_name, os.environ.get(ENV_KEY)))
        self.last_bury_record = {"fallback_reason": "bury" if "bury" in self.faults else None}
        return super().decide_bury(rnd, seat)

    def decide_play(self, rnd, seat):
        self.seen.append(("play", self.policy_name, os.environ.get(ENV_KEY)))
        fallback = "play" in self.faults
        self.last_decision_record = {"schema": "pv-search-fallback-v1" if fallback else "x",
                                         "work_complete": True, "worlds": 64, "belief_fallback": 0}
        return super().decide_play(rnd, seat)


class FixtureSide:
    def __init__(self, member, seen, faults=()):
        self.member, self.seen, self.faults = member, seen, faults
        self.anchor = isinstance(member, str)
        self.name = member if self.anchor else f"fixture-r{member}"
        self.env = {"SHENGJI_FAST": os.environ.get("SHENGJI_FAST", "")}
        if not self.anchor:
            self.env[ENV_KEY] = self.name

    def identity(self):
        return {"kind": "anchor", "name": self.name} if self.anchor else \
            {"kind": "release", "release": self.member, "name": self.name, "manifest_sha256": "0" * 64}

    def make(self, seed):
        if self.anchor:
            bot = SmartBot()
            bot.policy_name = self.name
        else:
            bot = FixtureBot(self.name, self.seen, self.faults)
        return generality.ScopedBot(bot, self.env, anchor=self.anchor)


def registry_file(tmp_path, t1=4, t2=4):
    entries = [("s212-transitivity-3120000000", 3120000000, t1), ("s212-anchors-3120010000", 3120010000, t2),
               ("s212-rehearsal-3120020000", 3120020000, 40)]
    path = tmp_path / "seed_windows.json"
    path.write_text(json.dumps({"schema": "shengji-seed-windows-v1", "windows": [
        {"name": n, "purpose": "screen", "seed0": s, "clusters": c, "span": [s, s + c], "created_at": "2026-12-07T00:00:00Z",
             "host": "test", "git_head": "0" * 40, "note": "test"} for n, s, c in entries]}))
    return path


@pytest.fixture
def fixture_sides(monkeypatch):
    seen, faults = [], {}
    monkeypatch.setattr(generality, "_SIDES", {})
    monkeypatch.setattr(generality, "build_side", lambda member, directories: FixtureSide(
        member, seen, faults.get(member, ())))
    monkeypatch.setattr(reader, "expected_identity", lambda member: FixtureSide(member, [], ()).identity())
    return seen, faults


def tsha(root):
    return sha256((root / "terminal.json").read_bytes()).hexdigest()


def reseal(root):
    """Recompute terminal.json's digests over the slots as they now are (what a forger would do)."""
    terminal = json.loads((root / "terminal.json").read_text())
    digests = {name: sha256((root / "slots" / f"{name}.json").read_bytes()).hexdigest()
               for name in terminal["digests"]}
    terminal.update(digests=digests, slots_sha256=sha256(json.dumps(digests, sort_keys=True).encode()).hexdigest())
    (root / "terminal.json").write_text(json.dumps(terminal))


def produce(tmp_path, pairings, registry, rehearsal=False):
    root = tmp_path / "run"
    terminal = generality.run(root, pairings, [tmp_path], workers=1, rehearsal=rehearsal, registry=registry,
                              progress=lambda *a, **k: None)
    return root, terminal


def test_registry_loads_with_the_committed_windows():
    assert generality.reservation("T1") == (3120000000, 2000)
    assert generality.reservation("A56-smart") == (3120010000, 1000)
    assert generality.reservation("A50-mc-strong", rehearsal=True) == (3120020000, generality.REHEARSAL_DEALS)


def test_every_decision_runs_under_its_own_side_environment(tmp_path, fixture_sides):
    seen, _ = fixture_sides
    registry = registry_file(tmp_path, t1=2)
    produce(tmp_path, ["T1"], registry)
    assert seen and all(env == name for _, name, env in seen)
    assert {name for _, name, _ in seen} == {"fixture-r56", "fixture-r52"}


def test_anchor_plays_its_own_moves_with_serving_switches_cleared(tmp_path, fixture_sides, monkeypatch):
    seen, _ = fixture_sides
    monkeypatch.setenv(ENV_KEY, "ambient")
    registry = registry_file(tmp_path, t2=2)
    root, _ = produce(tmp_path, ["A56-smart"], registry)
    slot = json.loads(generality.slot_path(root, "A56-smart", 3120010000).read_text())
    assert slot["status"] == "complete"
    assert slot["mirrors"][0]["names"] == {"ex": "fixture-r56", "def": "smart"}
    assert all(env == "fixture-r56" for _, _, env in seen)


def test_reader_gives_verdicts_once_and_refuses_rehearsals_and_tampering(tmp_path, fixture_sides):
    registry = registry_file(tmp_path)
    root, terminal = produce(tmp_path, list(generality.ORDER), registry)
    assert terminal["slots"] == 4 + 8 * 4
    report = reader.read(root, registry, terminal_sha256=tsha(root))
    assert set(report["verdicts"]) == {"T1", "T2"}
    assert report["verdicts"]["T1"]["step_sum"] == pytest.approx(0.16075)
    assert report["verdicts"]["T1"]["bar_mean"] == pytest.approx(0.080375)
    assert all(p["valid"] for p in report["pairings"].values())
    with pytest.raises(reader.ReadError, match="already been read"):
        reader.read(root, registry, terminal_sha256=tsha(root))

    other = tmp_path / "rehearse"
    other.mkdir()
    _, _ = produce(other, ["T1"], registry, rehearsal=True)
    with pytest.raises(reader.ReadError, match="rehearsal"):
        reader.read(other / "run", registry, terminal_sha256=tsha(other / "run"))


def test_tampered_slot_is_refused(tmp_path, fixture_sides):
    registry = registry_file(tmp_path)
    root, _ = produce(tmp_path, list(generality.ORDER), registry)
    path = generality.slot_path(root, "T1", 3120000001)
    path.write_text(path.read_text().replace('"complete"', '"complete" '))
    with pytest.raises(reader.ReadError, match="digest"):
        reader.read(root, registry, terminal_sha256=tsha(root))


def test_fault_ceiling_is_the_same_for_every_side(tmp_path, fixture_sides):
    _, faults = fixture_sides
    faults[52] = ("play",)
    registry = registry_file(tmp_path)
    root, _ = produce(tmp_path, list(generality.ORDER), registry)
    report = reader.read(root, registry, terminal_sha256=tsha(root))
    t1 = report["pairings"]["T1"]
    assert not t1["valid"] and not t1["fault_ceilings"]["def.play_fallback"]["ok"]
    assert t1["fault_ceilings"]["ex.play_fallback"]["count"] == 0
    assert report["verdicts"]["T1"]["verdict"] == "INVALID"


def test_partial_plan_is_refused(tmp_path, fixture_sides):
    registry = registry_file(tmp_path)
    root, _ = produce(tmp_path, list(generality.ORDER), registry)
    terminal = json.loads((root / "terminal.json").read_text())
    terminal["plan"][0]["deals"] = 3
    (root / "terminal.json").write_text(json.dumps(terminal))
    with pytest.raises(reader.ReadError, match="full registered reservations"):
        reader.read(root, registry, terminal_sha256=tsha(root))
    assert not (root / "read.claimed").exists()


def test_omitted_whole_pairing_is_refused_before_the_claim(tmp_path, fixture_sides):
    registry = registry_file(tmp_path)
    root, _ = produce(tmp_path, [p for p in generality.ORDER if p != "A55-mc-strong"], registry)
    with pytest.raises(reader.ReadError, match="nine pairings"):
        reader.read(root, registry, terminal_sha256=tsha(root))
    assert not (root / "read.claimed").exists()


def test_resealed_wrong_score_is_refused(tmp_path, fixture_sides):
    registry = registry_file(tmp_path)
    root, _ = produce(tmp_path, list(generality.ORDER), registry)
    path = generality.slot_path(root, "T1", 3120000000)
    slot = json.loads(path.read_text())
    for mirror in slot["mirrors"]:
        mirror["ex_levels"] = 999
    path.write_text(json.dumps(slot))
    reseal(root)
    with pytest.raises(reader.ReadError, match="completed hand"):
        reader.read(root, registry, terminal_sha256=tsha(root))


def test_wrong_release_identity_is_refused(tmp_path, fixture_sides, monkeypatch):
    registry = registry_file(tmp_path)
    root, _ = produce(tmp_path, list(generality.ORDER), registry)
    monkeypatch.setattr(reader, "expected_identity", lambda member: {"kind": "anchor", "name": member}
                        if isinstance(member, str) else {"kind": "release", "release": member, "name": "other",
                                                         "manifest_sha256": "1" * 64})
    with pytest.raises(reader.ReadError, match="'name': 'other'"):
        reader.read(root, registry, terminal_sha256=tsha(root))


def test_committed_manifests_give_the_expected_release_identity():
    identity = reader.expected_identity(56)
    assert identity["name"].endswith("-ushared87eed7e-uvalued87eed7e-ureplyd87eed7e-ufast-ubv")
    assert len(identity["manifest_sha256"]) == 64


def test_verdict_rules():
    def pairing(mean):
        return {"valid": True, "summary": {"mean": mean, "ci95": [mean - 0.02, mean + 0.02], "lb80": mean - 0.01}}
    seeds = range(10)
    results = {"T1": pairing(0.09)}
    scores = {"T1": dict.fromkeys(seeds, 0.09)}
    keys = {"T1": {s: str(s) for s in seeds}}
    for anchor in generality.ANCHORS:
        for i, release in enumerate(generality.RELEASES):
            name = f"A{release}-{anchor}"
            results[name] = pairing(0.1 * i)
            scores[name] = {s: 0.1 * i + (0.01 if s % 2 else -0.01) for s in seeds}
            keys[name] = {s: str(s) for s in seeds}
    out = reader.verdicts(results, scores, keys)
    assert out["T1"]["verdict"] == "PASS" and out["T2"]["verdict"] == "PASS"
    results["T1"] = pairing(0.07)
    results["A55-smart"] = pairing(0.35)
    out = reader.verdicts(results, scores, keys)
    assert out["T1"]["verdict"] == "FAIL"
    assert out["T2"]["anchors"]["smart"]["monotone"] is False and out["T2"]["verdict"] == "FAIL"


def test_release_sides_build_from_the_manifests_when_packages_exist():
    directories = [Path.home() / "model-vault" / d for d in ("prod-r52", "rt4-r55", "rt5-r56")]
    if not all(d.is_dir() for d in directories):
        pytest.skip("model vault not on this host")
    for release in generality.RELEASES:
        side = generality.ReleaseSide(release, directories)
        assert side.name == generality.manifest(release)[0]["bot_name"]


def test_terminal_must_be_the_one_the_launcher_sealed(tmp_path, fixture_sides):
    registry = registry_file(tmp_path)
    root, _ = produce(tmp_path, list(generality.ORDER), registry)
    with pytest.raises(reader.ReadError, match="launcher sealed"):
        reader.read(root, registry, terminal_sha256="0" * 64)
    assert not (root / "read.claimed").exists()


def test_admitted_declaration_without_a_record_makes_the_pairing_invalid(tmp_path, fixture_sides):
    registry = registry_file(tmp_path)
    root, _ = produce(tmp_path, list(generality.ORDER), registry)
    path = generality.slot_path(root, "T1", 3120000000)
    slot = json.loads(path.read_text())
    mirror = slot["mirrors"][0]
    seat = next(s for s in range(4) if s % 2 == mirror["ex_team"])
    final = next(call for call in mirror["declare_calls"] if call[2] and call[1] == seat)
    final[3] = True
    path.write_text(json.dumps(slot))
    reseal(root)
    report = reader.read(root, registry, terminal_sha256=tsha(root))
    t1 = report["pairings"]["T1"]
    assert not t1["valid"] and t1["declaration_census"]["problems"] == 1
    assert report["verdicts"]["T1"]["verdict"] == "INVALID"


def test_declaration_on_the_wrong_side_is_a_census_problem(tmp_path, fixture_sides):
    registry = registry_file(tmp_path)
    root, _ = produce(tmp_path, list(generality.ORDER), registry)
    path = generality.slot_path(root, "T1", 3120000000)
    slot = json.loads(path.read_text())
    mirror = slot["mirrors"][0]
    seat = next(s for s in range(4) if s % 2 == mirror["ex_team"])
    final = next(call for call in mirror["declare_calls"] if call[2] and call[1] == seat)
    final[3] = True
    mirror["declares"].append({"call": final[0], "seat": seat, "side": "def", "final": True, "seconds": 0.0,
                               "fallback_reason": None, "receipt": {}})
    path.write_text(json.dumps(slot))
    reseal(root)
    report = reader.read(root, registry, terminal_sha256=tsha(root))
    assert report["pairings"]["T1"]["declaration_census"]["problems"] == 1
    assert report["verdicts"]["T1"]["verdict"] == "INVALID"
