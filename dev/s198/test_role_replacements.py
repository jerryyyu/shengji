from copy import deepcopy
from hashlib import sha256
import json
from statistics import mean

import pytest

from dev.s198 import role_replacements as reader

from shengji import seeds
from shengji.ai.heuristic import HeuristicBot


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
def slots():
    seeds0 = range(1_912_000_000, 1_912_000_006)
    baseline, historical = Side(55, FixtureBot), Side(49, NoDeclare)

    def produce(candidate, arm):
        return [
            dict(schema=reader.screen_duel.SCHEMA, kind="screen", status="complete", arm=arm,
                 seed=seed, seed0=seeds0.start, names=dict(ex=candidate.name, defender=baseline.name),
                 mirrors=reader.screen_duel.duel.play_deal(seed, seeds0.start, baseline, candidate,
                                                           reader.screen_duel.PLAY_CAP_SECONDS,
                                                           record_tricks=True))
            for seed in seeds0
        ]

    return produce(historical, "r49"), produce(baseline, "r55")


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
    for role, band in report["roles"].items():
        positions = [next(i for i, row in enumerate(historical[j]["mirrors"]) if row["ex_role"] == role)
                     for j in (1, 2, 4)]
        want = mean(historical[j]["mirrors"][i]["ex_levels"] - baseline[j]["mirrors"][i]["ex_levels"]
                    for i, j in zip(positions, (1, 2, 4), strict=True))
        assert band["n"] == 3 and band["mean"] == want


@pytest.mark.parametrize("fault, message", [
    ("seed", "incompatible"),
    ("missing", "zip"),
    ("role", "inconsistent role or score"),
    ("points", "attacker points disagree"),
    ("mirror", "mirror, sides or banker"),
    ("planned_banker", "mirror, sides or banker"),
    ("wrong_baseline", "incompatible"),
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
