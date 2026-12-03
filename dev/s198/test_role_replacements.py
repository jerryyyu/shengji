from contextlib import redirect_stdout
from copy import deepcopy
from hashlib import sha256
from io import StringIO
import json
from random import Random
from statistics import mean

import pytest

from dev.s198 import role_replacements as reader, tape_producer

from shengji import releases, seeds
from shengji.ai.heuristic import HeuristicBot
from shengji.engine.game import Game
from shengji.train.data import deal_key


class FixtureBot(HeuristicBot):
    def __init__(self, policy):
        self.policy_name = policy["bot_name"]
        self.models = policy["models"]
        self.value_declare_worlds = policy["declare_worlds"]
        self.play_worlds = policy["play_worlds"]

    def declare_gate(self, rnd, seat, final=False):
        return None, final

    def declare_cards(self, rnd, seat, final):
        return super().decide_declare(rnd, seat, final=final)

    def decide_declare(self, rnd, seat, final=False):
        self.last_declare_record = None
        if final:
            self.last_declare_record = dict(
                model_ids={"value": self.models["declare"]}, evaluated=True, fallback_reason=None,
                worlds=self.value_declare_worlds, worlds_completed=self.value_declare_worlds, outcome_means=[0.0],
            )
        return self.declare_cards(rnd, seat, final)

    def decide_bury(self, rnd, seat):
        self.last_bury_record = dict(
            model_ids={"value": self.models["bury"]}, fallback_reason=None,
            candidate_count=1, model_worlds=64, model_positions=64,
        )
        return super().decide_bury(rnd, seat)

    def decide_play(self, rnd, seat):
        self.last_decision_record = dict(work_complete=True, worlds=self.play_worlds, belief_fallback=0)
        return super().decide_play(rnd, seat)


class NoDeclare(FixtureBot):
    def declare_cards(self, rnd, seat, final):
        return None


class Side:
    def __init__(self, release, bot_class):
        self.policy = reader.load_policy(release)
        self.name = self.policy["bot_name"]
        self.bot_class = bot_class
        self.env = {}

    def make(self, seed):
        return self.bot_class(self.policy)


@pytest.fixture(scope="module")
def slots(tmp_path_factory):
    path = tmp_path_factory.mktemp("s198")
    seed0 = 1_912_000_000
    registry = registered(path / "seeds.json", seed0, 6)
    common = ["--window", "s198-fixture", "--registry", str(registry), "--package-dir", str(path)]

    def produce(release, *batch):
        with redirect_stdout(StringIO()) as output:
            assert tape_producer.main([*common, "--release", str(release), *batch]) == 0
        return [json.loads(line) for line in output.getvalue().splitlines()]

    def fixture_side(manifest, directories):
        release = manifest["release"]
        return Side(release, FixtureBot if release == 55 else NoDeclare)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(tape_producer.fast, "is_active", lambda: True)
        patch.setattr(tape_producer, "_build_side", fixture_side)
        historical = produce(49)
        baseline = produce(55, "--deals", "2") + produce(55, "--start-seed", str(seed0 + 2))
    return historical, baseline


def registered(path, seed0, n, *, contaminated=False):
    entry = dict(name="s198-fixture", purpose="screen", seed0=seed0, clusters=n,
                 span=[seed0, seed0 + n], created_at="fixture", host="fixture", git_head="fixture", note="synthetic")
    windows = [entry]
    if contaminated:
        windows.append(dict(entry, purpose="trajectory", name="wrong-placement"))
    path.write_text(json.dumps(dict(schema=seeds.SCHEMA, windows=windows)))
    return path


def write_tape(path, rows):
    raw = "".join(json.dumps(row) + "\n" for row in rows).encode()
    path.write_bytes(raw)
    return sha256(raw).hexdigest()


def test_cli_reuses_real_paired_producer_and_keeps_only_fixed_roles(slots, tmp_path, capsys):
    historical, baseline = slots
    seed0 = historical[0]["seed0"]
    expected_deal = deal_key(Game(Random(seed0)).start_round().deck)
    assert {mirror["deal_key"] for tape in (historical, baseline)
            for mirror in tape[0]["mirrors"]} == {expected_deal}
    reg = registered(tmp_path / "seeds.json", seed0, len(historical))
    hist, base = tmp_path / "r49.jsonl", tmp_path / "r55.jsonl"
    hist_sha, base_sha = write_tape(hist, historical), write_tape(base, baseline)
    reader.main(["--historical-release", "49", "--historical-tape", str(hist),
                 "--historical-sha256", hist_sha, "--historical-arm", "r49", "--baseline-tape", str(base),
                 "--baseline-sha256", base_sha, "--baseline-arm", "r55", "--window", "s198-fixture",
                 "--registry", str(reg)])
    report = json.loads(capsys.readouterr().out)
    assert report["fixed_banker_deals"] == report["first_round_deals_excluded"] == 3
    assert report["first_round_mirrors_with_banker_change"] == 3
    assert report["historical_policy"] == reader.load_policy(49)
    assert report["baseline_policy"] == reader.load_policy(55)
    assert report["release_dev_bar"] == dict(required_deals=1000, minimum_role_mean=-0.02,
                                             qualifying_roles=None)
    for role, band in report["roles"].items():
        positions = [next(i for i, row in enumerate(historical[j]["mirrors"]) if row["ex_role"] == role)
                     for j in (1, 2, 4)]
        want = mean(historical[j]["mirrors"][i]["ex_levels"] - baseline[j]["mirrors"][i]["ex_levels"]
                    for i, j in zip(positions, (1, 2, 4), strict=True))
        assert band["n"] == 3 and band["mean"] == want


@pytest.mark.parametrize(("means", "qualifying"), [
    ((-0.02, -0.02000001), ["banker"]),
    ((-0.021, 0), ["attacker"]),
    ((-0.02, -0.02), ["banker", "attacker"]),
    ((-0.021, -0.03), []),
])
def test_dev_bar_is_inclusive_and_local_to_the_validated_release(means, qualifying):
    roles = {role: {"mean": level} for role, level in zip(("banker", "attacker"), means, strict=True)}
    assert reader.release_dev_bar(1000, roles)["qualifying_roles"] == qualifying
    assert reader.release_dev_bar(999, roles)["qualifying_roles"] is None


@pytest.mark.parametrize("fault", ["different-deal", "different-mirror", "missing", "malformed"])
def test_requires_same_dealt_cards_across_both_tapes_and_mirrors(slots, fault):
    historical, baseline = deepcopy(slots)
    seed0 = historical[0]["seed0"]
    if fault == "different-deal":
        for mirror in baseline[0]["mirrors"]:
            mirror["deal_key"] = "deck:" + "0" * 64
    elif fault == "different-mirror":
        historical[1]["mirrors"][1]["deal_key"] = "deck:" + "0" * 64
    elif fault == "missing":
        baseline[1]["mirrors"][0].pop("deal_key", None)
    else:
        historical[1]["mirrors"][0]["deal_key"] = "same-seed"
    with pytest.raises(ValueError, match="deal identity"):
        reader.analyze(historical, baseline, seed0=seed0, deals=len(baseline),
                       historical_policy=reader.load_policy(49), baseline_policy=reader.load_policy(55),
                       historical_arm="r49", baseline_arm="r55")


@pytest.mark.parametrize("fault, message", [
    ("seed", "incompatible"),
    ("missing", "zip"),
    ("role", "inconsistent role or score"),
    ("points", "attacker points disagree"),
    ("mirror", "mirror, sides or banker"),
    ("planned_banker", "mirror, sides or banker"),
    ("wrong_baseline", "incompatible"),
    ("foreign_schema", "incompatible"),
    ("wrong_release", "incompatible"),
    ("wrong_manifest", "incompatible"),
])
def test_incompatible_pair_refuses_before_aggregation(slots, fault, message):
    historical, baseline = deepcopy(slots)
    if fault == "seed":
        baseline[1]["seed"] += 1
    elif fault == "missing":
        baseline.pop()
    elif fault == "role":
        m = historical[1]["mirrors"][0]
        m["ex_role"] = "banker" if m["ex_role"] == "attacker" else "attacker"
    elif fault == "points":
        historical[1]["mirrors"][0]["attacker_points"] += 5
    elif fault == "mirror":
        historical[1]["mirrors"].reverse()
    elif fault == "planned_banker":
        historical[1]["mirrors"][0]["planned_banker"] = True
    elif fault == "wrong_baseline":
        baseline[1]["names"]["ex"] = historical[1]["names"]["ex"]
    elif fault == "foreign_schema":
        historical[1].update(schema=reader.screen_duel.SCHEMA, kind=reader.screen_duel.KIND)
    elif fault == "wrong_release":
        historical[1]["policies"]["ex"]["release"] = 48
    elif fault == "wrong_manifest":
        baseline[1]["policies"]["def"]["manifest_sha256"] = "0" * 64
    with pytest.raises(ValueError, match=message):
        reader.analyze(historical, baseline, seed0=historical[0]["seed0"], deals=6, historical_arm="r49",
                       baseline_arm="r55", historical_policy=reader.load_policy(49),
                       baseline_policy=reader.load_policy(55))


def test_tape_digest_and_seed_registry_are_checked_before_scoring(tmp_path):
    path = tmp_path / "bad.jsonl"
    path.write_text("not json")
    with pytest.raises(ValueError, match="tape SHA-256 differs"):
        next(reader._pinned_slots(path, "0" * 64))
    reg = registered(tmp_path / "seeds.json", 100, 6, contaminated=True)
    with pytest.raises(ValueError, match="overlaps"):
        reader.reservation("s198-fixture", reg)


@pytest.mark.parametrize("offset", [0, 1], ids=["first-round", "fixed-banker"])
@pytest.mark.parametrize("fault", ["historical-uncapped", "control-uncapped", "both-uncapped", "different"])
def test_matched_mirrors_require_same_play_cap(slots, offset, fault):
    historical, baseline = deepcopy(slots)
    replacement = historical[offset]["mirrors"][1]
    control = baseline[offset]["mirrors"][1]
    if fault in {"historical-uncapped", "both-uncapped"}:
        replacement["play_cap"] = None
    if fault in {"control-uncapped", "both-uncapped"}:
        control["play_cap"] = None
    if fault == "different":
        control["play_cap"] += 1
    message = "play caps differ" if fault == "different" else "malformed play wall or cap"
    with pytest.raises(ValueError, match=message):
        reader.analyze(historical, baseline, seed0=historical[0]["seed0"], deals=6, historical_arm="r49",
                       baseline_arm="r55", historical_policy=reader.load_policy(49),
                       baseline_policy=reader.load_policy(55))


@pytest.mark.parametrize("tape", [0, 1])
@pytest.mark.parametrize("side", ["ex", "def"])
@pytest.mark.parametrize("fault, message", [
    ("play-fallback", "play/belief fallback"),
    ("belief-fallback", "play/belief fallback"),
    ("play-worlds", "configured 64"),
    ("declare-short", "evaluated needs all"),
    ("declare-missing", "have no declaration"),
    ("bury-fault", "invalid bury completion receipt"),
    ("wrong-site-model", "invalid bury completion receipt"),
])
def test_execution_fault_refuses_either_side_of_either_tape(slots, tape, side, fault, message):
    historical, baseline = deepcopy(slots)
    mirrors = (historical, baseline)[tape][1]["mirrors"]
    mirror = next(m for m in mirrors if m["bury"]["side"] == side)
    play = next(p for p in mirror["plays"] if p[0] == side)
    declare = next(d for d in mirror["declares"] if d["side"] == side)
    if fault == "play-fallback":
        play[1:3] = ["fallback", None]
    elif fault == "belief-fallback":
        play[3] = 1
    elif fault == "play-worlds":
        play[2] = 0
    elif fault == "declare-short":
        declare["completed"] -= 1
    elif fault == "declare-missing":
        mirror["declares"].remove(declare)
    elif fault == "bury-fault":
        mirror["bury"]["fallback_reason"] = "budget"
    elif fault == "wrong-site-model":
        mirror["bury"]["receipt"]["model"] = "a" * 8
    with pytest.raises(ValueError, match=message):
        reader.analyze(historical, baseline, seed0=historical[0]["seed0"], deals=6, historical_arm="r49",
                       baseline_arm="r55", historical_policy=reader.load_policy(49),
                       baseline_policy=reader.load_policy(55))


def test_side_build_uses_complete_digest_checked_release_packages(tmp_path, monkeypatch):
    manifest, _ = reader.load_manifest(49)
    for name, package in manifest["packages"].items():
        raw = name.encode()
        path = tmp_path / package["basename"]
        path.write_bytes(raw)
        package["sha256"] = sha256(raw).hexdigest()
        for key in package["env_sha256"]:
            manifest["env"][key] = package["sha256"]
    releases.validate(manifest)
    monkeypatch.setattr(reader.screen_duel.duel, "Side", dict)
    env = tape_producer._build_side(manifest, [tmp_path])
    assert env["SHENGJI_BOT"] == manifest["bot_name"]
    for package in manifest["packages"].values():
        for key in package["env_path"]:
            assert env[key] == str(tmp_path / package["basename"])
    path.write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="sha mismatch"):
        tape_producer._build_side(manifest, [tmp_path])
    path.unlink()
    with pytest.raises(ValueError, match="missing local packages"):
        tape_producer._build_side(manifest, [tmp_path])


def test_producer_refuses_outside_window_before_building_bots(tmp_path):
    registry = registered(tmp_path / "seeds.json", 100, 6)
    with pytest.raises(SystemExit) as error:
        tape_producer.main(["--release", "49", "--package-dir", str(tmp_path),
                            "--window", "s198-fixture", "--registry", str(registry),
                            "--start-seed", "105", "--deals", "2"])
    assert error.value.code == 2


def test_producer_keeps_a_fault_with_its_seed_and_release(tmp_path, capsys, monkeypatch):
    seed0 = 100
    registry = registered(tmp_path / "seeds.json", seed0, 2)
    duel = reader.screen_duel.duel
    play_deal = duel.play_deal

    def fault_then_play(seed, *args, **kwargs):
        if seed == seed0:
            raise duel.PlayCapExceeded("fixture cap exceeded")
        return play_deal(seed, *args, **kwargs)

    monkeypatch.setattr(duel, "play_deal", fault_then_play)
    monkeypatch.setattr(tape_producer, "_build_side", lambda manifest, _: Side(manifest["release"], FixtureBot))
    monkeypatch.setattr(tape_producer.fast, "is_active", lambda: True)
    assert tape_producer.main(["--release", "55", "--package-dir", str(tmp_path),
                               "--window", "s198-fixture", "--registry", str(registry)]) == 1
    fault, complete = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert fault["seed"] == seed0 and fault["status"] == "fault"
    assert fault["error"] == "PlayCapExceeded" and "mirrors" not in fault
    assert complete["seed"] == seed0 + 1 and complete["status"] == "complete"
    assert fault["policies"] == complete["policies"]
