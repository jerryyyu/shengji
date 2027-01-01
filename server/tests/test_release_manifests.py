"""The served release (57) and its rollback (56): manifests, ``fly.toml`` and the bot built from them.

* ``fly.toml`` names release 57, and the settings it stands for are that release's ``env``, key for
  key.  Release 57 is release 56 without the JS-M1 and FT1 lines, and release 56
  differs from release 55 only in the unified and belief pair and the unified bury value; each
  release's name is the one the registry derives from its env.
* The schema refuses a manifest whose null value, null prior or non-belief worlds carry no ``why``,
  that names an unknown package, or whose hashes disagree with its env.
* The wiring witness builds each release's served bot from its manifest env as the server builds
  it, plays the seeded round, and finds exactly the manifest's stage table: no package reaches a
  stage the manifest does not list, none it lists is missing, and every decision record's
  ``model_ids`` agree.
* The served bot, built as the server builds it on the hash-pinned packages, binds the RT5 pair
  and no separate prior (its ``predict`` is G3 A's own head), and one served lead goes through the
  server's own snapshot and commit path with every unified slot filled from one trunk forward;
  the rollback's env builds release 56 with FT1 bound, and release 55's on RT4's pair.

The package tests fail, never skip, under ``SHENGJI_REQUIRE_PV_PACKAGE=1`` (the CI package-gate
step, which runs ``SHENGJI_FAST=1`` on the compiled engine, the image's runtime).
"""
import asyncio
import copy
import os
import random
from pathlib import Path

import pytest

from shengji import releases
from shengji.eval import served_config
from release_fixtures import (PRIOR_SHA, RELEASE55, RELEASE56, RT4_BELIEF_SHA, RT4_SHA, RT5_BELIEF_SHA, RT5_SHA,
                              VALUE_SHA, r53_served_bot, release_env)
from release_fixtures import release50_packages, release55_pair, release56_pair  # noqa: F401
from test_unified_serving import served_functions  # noqa: F401
from test_pv_search_serving import _play_state

FLY_TOML = Path(__file__).parents[2] / "fly.toml"
#: a directory holding packages by basename
PACKAGE_DIR = os.environ.get("SHENGJI_RELEASE_PACKAGE_DIR")


def r49():
    return releases.load(49)


def test_fly_toml_env_is_release57_manifest_env():
    manifest = releases.load(57)
    assert releases.fly_env(FLY_TOML) == manifest["env"]
    assert manifest["bot_name"] == manifest["env"]["SHENGJI_BOT"]


def _edited_fly(tmp_path, old, new):
    text = FLY_TOML.read_text()
    assert text.count(old) == 1
    path = tmp_path / "fly.toml"
    path.write_text(text.replace(old, new))
    (tmp_path / "server").mkdir(exist_ok=True)
    if not (tmp_path / "server" / "releases").exists():
        (tmp_path / "server" / "releases").symlink_to(releases.RELEASES_DIR)
    return path


@pytest.mark.parametrize("directory", ["/data/telemetry", "/data/ui-events"])
def test_telemetry_sink_stays_in_server_config_but_out_of_bot_manifest(tmp_path, directory):
    fly = _edited_fly(tmp_path, "SHENGJI_TELEMETRY_DIR = '/data/telemetry'",
                      f"SHENGJI_TELEMETRY_DIR = '{directory}'")
    assert served_config.fly_env(fly)["SHENGJI_TELEMETRY_DIR"] == directory
    assert releases.fly_env(fly) == releases.load(57)["env"]
    edited = copy.deepcopy(releases.load(57))
    edited["env"]["SHENGJI_TELEMETRY_DIR"] = directory
    with pytest.raises(releases.ManifestError, match="enters no bot"):
        releases.validate(edited)


def test_fly_toml_check_fails_when_either_side_is_edited(tmp_path):
    manifest = releases.load(57)
    # fly.toml edited, manifest not
    fly = _edited_fly(tmp_path, "SHENGJI_RELEASE = '57'", "SHENGJI_RELEASE = '56'")
    assert releases.fly_env(fly) == releases.load(56)["env"] != manifest["env"]
    fly = _edited_fly(tmp_path, "OPENBLAS_NUM_THREADS = '1'", "OPENBLAS_NUM_THREADS = '2'")
    assert releases.fly_env(fly) != manifest["env"]
    # a bot setting beside the release refuses rather than changing nothing
    fly = _edited_fly(tmp_path, "SHENGJI_RELEASE = '57'", "SHENGJI_RELEASE = '57'\n  SHENGJI_PV_WORLDS = '48'")
    with pytest.raises(ValueError, match="remove SHENGJI_PV_WORLDS"):
        releases.fly_env(fly)
    # manifest edited, fly.toml not
    edited = copy.deepcopy(manifest)
    edited["env"]["SHENGJI_PV_LEAD_CONFIRM"] = "24"
    assert releases.fly_env(FLY_TOML) != edited["env"]
    # the keys that enter no bot are the only ones left out
    assert set(releases.fly_env(FLY_TOML)) == set(served_config.fly_env(FLY_TOML)) - set(
        releases.NON_BOT_KEYS)


@pytest.mark.parametrize("release", [46, 48, 49, 50, 51, 52, 53, 54, 55, 56, 57])
def test_manifests_validate_and_name_their_packages(release):
    manifest = releases.load(release)
    assert manifest["release"] == release
    assert tuple(manifest["stages"]) == releases.STAGES


def test_release56_candidate_changes_only_the_tested_model_pair_and_bury_scorer():
    before, candidate = releases.load(55), releases.load(56)
    a, b = before["env"], candidate["env"]
    assert {key for key in a.keys() | b.keys() if a.get(key) != b.get(key)} == {
        "SHENGJI_BOT", "SHENGJI_PV_BELIEF_CKPT", "SHENGJI_PV_BELIEF_SHA256",
        "SHENGJI_PV_UNIFIED_CKPT", "SHENGJI_PV_UNIFIED_SHA256", "SHENGJI_PV_UNIFIED_BURY_VALUE",
    }
    assert b["SHENGJI_PV_UNIFIED_BURY_VALUE"] == "1"
    assert b["SHENGJI_PV_UNIFIED_SHA256"] == "d87eed7e92acc9b17ed1743a47ef282218bd10cd86e19f44c186a2e38ed8456f"
    assert b["SHENGJI_PV_BELIEF_SHA256"] == "1885595cebbb370409bbec7484e8f2690b769b26b8e9041693e72267aa89fb41"
    assert candidate["stages"]["declare"] == before["stages"]["declare"]
    assert candidate["stages"]["bury"]["value"] == "ut-rt5-a-d87eed7e"
    assert candidate["stages"]["bury"]["prior"] is None


#: the lines release 57 drops from release 56: JS-M1's (the release-28 shortlist and CWV bury
#: registrations) and FT1's (the separate card-play prior)
RELEASE57_DROPPED = {
    "SHENGJI_CWV_SHORTLIST_CKPT", "SHENGJI_CWV_PRIOR_CKPT", "SHENGJI_CWV_PRIOR_SHA256",
    "SHENGJI_CWV_PRIOR_THRESHOLD", "SHENGJI_CWV_PRIOR_TOP", "SHENGJI_CWV_BURY_ARM",
    "SHENGJI_CWV_BURY_SERVING_BUDGET_SECONDS", "SHENGJI_PV_PRIOR_CKPT", "SHENGJI_PV_PRIOR_SHA256",
}


def test_release57_is_release56_without_the_unconsulted_packages():
    before, after = releases.load(56), releases.load(57)
    a, b = before["env"], after["env"]
    assert set(a) - set(b) == RELEASE57_DROPPED and set(b) <= set(a)
    assert {key for key in b if a[key] != b[key]} == {"SHENGJI_BOT"}
    assert set(before["packages"]) - set(after["packages"]) == {"js-m1-0d17fd03", "p0-ft1-1fa201b2"}
    assert {name: before["packages"][name] for name in after["packages"]} == after["packages"]
    # no stage named either package, so the stage table is release 56's
    for stage, row in after["stages"].items():
        assert {k: v for k, v in row.items() if k != "why"} == {
            k: v for k, v in before["stages"][stage].items() if k != "why"}
    # the name loses the prior's token, and the bury digest moves with the identity's prior
    assert b["SHENGJI_BOT"] == a["SHENGJI_BOT"].replace("-prior-1fa201b2", "").replace(
        "-c66a3d463079-", "-a6b2b21dc5d2-")


def test_release_witness_counts_declare_draws_once_across_both_paths():
    from shengji.engine.round import Round
    from shengji.train import value_declare

    rnd = Round("2", None, random.Random(7))
    rnd.deal_next()
    prepare = value_declare.declare_world_sampler
    rng = random.Random(11)
    expected = random.Random(11)
    witness = releases._Witness({})
    witness.stage = "declare"
    with witness.active():
        draw = value_declare.declare_world_sampler(rnd, 0)
        assert not witness.stage_report("declare")["counts"]
        for _ in range(2):
            assert draw(rng) == prepare(rnd, 0)(expected)
        assert value_declare.sample_declare_world(rnd, 0, rng) == prepare(rnd, 0)(expected)
    assert witness.stage_report("declare")["counts"] == {"worlds uniform-declare": 3}
    assert value_declare.declare_world_sampler is prepare


def test_release_witness_counts_grouped_bury_value_rows(monkeypatch):
    from types import SimpleNamespace

    from shengji.ai.unified_readout_numpy import UnifiedReadoutNumpy

    def grouped(model, caches, planes, scalars, *, group_sizes):
        return group_sizes

    monkeypatch.setattr(UnifiedReadoutNumpy, "leaf_value_probs_grouped", grouped)
    witness = releases._Witness({"test-package": "rt5"})
    witness.stage = "bury"
    with witness.active():
        actual = UnifiedReadoutNumpy.leaf_value_probs_grouped(
            SimpleNamespace(package_sha256="test-package"), [], [1, 2, 3], [], group_sizes=[2, 1],
        )
    assert actual == [2, 1]
    assert witness.stage_report("bury")["counts"]["value rt5"] == 3
    assert UnifiedReadoutNumpy.leaf_value_probs_grouped is grouped


def _refused(manifest, match):
    with pytest.raises(releases.ManifestError, match=match):
        releases.validate(manifest)


def test_schema_refuses_a_missing_why():
    for stage, field in (("declare", "why"), ("bury", "why")):
        bad = copy.deepcopy(r49())
        del bad["stages"][stage][field]
        _refused(bad, f"stage '{stage}' needs a why")
    bad = copy.deepcopy(r49())
    bad["stages"]["lead"]["prior"] = None
    _refused(bad, "stage 'lead' needs a why")
    bad = copy.deepcopy(r49())
    bad["stages"]["follow"]["worlds"] = "mcbot-split"
    _refused(bad, "stage 'follow' needs a why")
    bad = copy.deepcopy(r49())
    bad["stages"]["bury"]["why"] = "  "
    _refused(bad, "stage 'bury' needs a why")
    bad = copy.deepcopy(r49())
    del bad["packages"]["js-m1-0d17fd03"]["why"]
    _refused(bad, "reaches no stage and needs a why")


def test_schema_refuses_an_unknown_package():
    bad = copy.deepcopy(r49())
    bad["stages"]["lead"]["value"] = "g3a-e04-f4f4127e"
    _refused(bad, "unknown package 'g3a-e04-f4f4127e'")
    bad = copy.deepcopy(r49())
    bad["stages"]["lead"]["worlds"] = "belief:s17long-e2-763b5e05"
    _refused(bad, "unknown package 's17long-e2-763b5e05'")
    bad = copy.deepcopy(r49())
    bad["env"]["SHENGJI_PV_PRIOR_CKPT"] = "/data/models/p0-ft1-1fa201b2.npz"
    _refused(bad, "unknown package")
    bad = copy.deepcopy(r49())
    bad["env"]["SHENGJI_PV_PRIOR_SHA256"] = "1" * 64
    _refused(bad, "unknown package")
    bad = copy.deepcopy(r49())
    bad["stages"]["bury"]["worlds"] = "history-legal"
    _refused(bad, "is not belief:<package>")


def test_schema_refuses_a_sha_mismatch():
    bad = copy.deepcopy(r49())
    bad["packages"]["smv3out-491ee4bf"]["sha256"] = "0" * 64
    _refused(bad, "sha mismatch")
    bad = copy.deepcopy(r49())
    bad["env"]["SHENGJI_PV_BELIEF_SHA256"] = "0" * 64
    _refused(bad, "sha mismatch")
    bad = copy.deepcopy(r49())
    bad["packages"]["smv3out-491ee4bf"]["basename"] = "smv3out-other.npz"
    _refused(bad, "not '/data/models/smv3out-other.npz'")
    bad = copy.deepcopy(r49())
    bad["bot_name"] = bad["bot_name"] + "-x"
    _refused(bad, "bot_name must equal")
    bad = copy.deepcopy(r49())
    bad["env"]["SHENGJI_LOG_DIR"] = "/data/logs"
    _refused(bad, "enters no bot")
    bad = copy.deepcopy(r49())
    bad["stages"] = dict(reversed(list(bad["stages"].items())))
    _refused(bad, "stages must be exactly")


def test_local_env_refuses_a_package_with_the_wrong_hash(tmp_path):
    fake = tmp_path / "smv3out-491ee4bf.npz"
    fake.write_bytes(b"not the package")
    with pytest.raises(releases.ManifestError, match="sha mismatch"):
        releases.local_env(r49(), {"smv3out-491ee4bf": fake})


def test_mismatches_name_an_extra_and_a_missing_package():
    manifest = r49()
    report = {"stages": {}}
    for stage, row in releases.expected_wiring(manifest).items():
        report["stages"][stage] = {**copy.deepcopy(row), "decisions": 1,
                                   "model_ids": [releases.expected_model_ids(manifest)[stage]]}
    assert releases.wiring_mismatches(manifest, report) == []
    report["stages"]["bury"]["prior"] = ["smv3out-491ee4bf"]
    report["stages"]["lead"]["worlds"] = ["belief:s58-e6-42444515", "mcbot-split"]
    report["stages"]["follow"]["value"] = []
    report["stages"]["endgame"]["decisions"] = 0
    problems = releases.wiring_mismatches(manifest, report)
    assert [p.split(":")[0] for p in problems] == ["bury prior", "lead worlds", "follow value",
                                                   "endgame"]


def _check_wiring(manifest, paths):
    report = releases.wiring(manifest, paths)
    assert report["bot_name"] == manifest["bot_name"]
    assert releases.wiring_mismatches(manifest, report) == [], report
    # the endgame witness reached the exact stages
    exact = report["stages"]["endgame"]["exact"]
    assert any(row["exact_lead_status"] is not None for row in exact)
    assert any(row["exact_follow_attempted"] for row in exact)
    return report


def test_release55_wiring_matches_its_manifest(release50_packages, release55_pair, served_functions):
    manifest = releases.load(55)
    unified, belief, pair = "ut-rt4-e2951d35", "ut-rt4-belief-35e225cf", release55_pair
    paths = {"g3a-e04-f4f4127e": release50_packages["value"],
             "p0-ft1-1fa201b2": release50_packages["prior"],
             unified: pair["unified"], belief: pair["belief"]}
    if PACKAGE_DIR:
        paths.update(releases.package_paths(manifest, PACKAGE_DIR))
    report = releases.wiring(manifest, paths)
    assert report["bot_name"] == manifest["bot_name"]
    assert releases.wiring_mismatches(manifest, report) == [], report
    for stage in ("lead", "follow", "endgame"):
        assert report["stages"][stage]["value"] == [unified]
        assert report["stages"][stage]["prior"] == [unified]
        counts = report["stages"][stage]["counts"]
        assert counts[f"unified_value {unified}"] > 0
        assert counts[f"unified_root {unified}"] > 0
    assert report["stages"]["lead"]["counts"][f"unified_reply {unified}"] > 0
    exact = report["stages"]["endgame"]["exact"]
    assert any(row["exact_lead_status"] is not None for row in exact)
    assert any(row["exact_follow_attempted"] for row in exact)


@pytest.mark.usefixtures("served_functions")
@pytest.mark.parametrize("release", [56, 57])
def test_pinned_packages_build_the_live_bot(release50_packages, release56_pair, release):
    manifest = releases.load(release)
    paths = {
        "g3a-e04-f4f4127e": release50_packages["value"],
        "p0-ft1-1fa201b2": release50_packages["prior"],
        "ut-rt5-a-d87eed7e": release56_pair["unified"],
        "ut-rt5-a-belief-1885595c": release56_pair["belief"],
    }
    report = _check_wiring(manifest, {k: v for k, v in paths.items() if k in manifest["packages"]})
    assert report["registration"] == "recipe"


class _StampBot:
    """A stand-in served bot for the report producer: the heuristic's decisions, and per
    stage the record ``stamp(stage)`` returns (``model_ids`` from the manifest's table)."""

    def __init__(self, manifest, stamp):
        from shengji.ai.heuristic import HeuristicBot
        self.policy_name = manifest["bot_name"]
        self.heuristic = HeuristicBot()
        self.ids = releases.expected_model_ids(manifest)
        self.stamp = stamp
        self.stage = None

    def record(self, stage):
        return self.stamp(stage, {"schema": "stub-v1", "model_ids": dict(self.ids[stage])})

    def decide_declare(self, rnd, seat, final=False):
        self.last_declare_record = self.record("declare")
        return self.heuristic.decide_declare(rnd, seat, final=final)

    def decide_bury(self, rnd, seat):
        self.last_bury_record = self.record("bury")
        return self.heuristic.decide_bury(rnd, seat)

    def decide_play(self, rnd, seat):
        lead = rnd.trick is None or not rnd.trick.plays
        stage = ("endgame" if len(rnd.hands[seat]) <= releases.ENDGAME_CARDS
                 else "lead" if lead else "follow")
        self.last_decision_record = self.record(stage)
        return self.heuristic.decide_play(rnd, seat)


def _stub_report(monkeypatch, stamp):
    """`releases.wiring` on r49 with the bot replaced by `_StampBot` and the witnessed
    packages and samplers set to the manifest's, so only the records can disagree."""
    manifest = r49()
    want = releases.expected_wiring(manifest)
    monkeypatch.setattr(releases, "local_env", lambda m, paths: dict(m["env"]))
    monkeypatch.setattr(releases, "_build",
                        lambda env, full, seed: ("pv-search", _StampBot(manifest, stamp)))
    monkeypatch.setattr(releases._Witness, "stage_report",
                        lambda self, stage: {**copy.deepcopy(want[stage]), "counts": {}})
    paths = {name: "unused" for name in manifest["packages"]}
    return manifest, releases.wiring(manifest, paths)


def test_a_normal_report_through_the_producer_has_no_mismatch(monkeypatch):
    manifest, report = _stub_report(monkeypatch, lambda stage, record: record)
    ids = releases.expected_model_ids(manifest)
    for stage in releases.STAGES:
        seen = report["stages"][stage]
        assert seen["decisions"] >= 1
        assert seen["model_ids"] == [ids[stage]] * seen["decisions"]
        assert seen["schemas"] == ["stub-v1"] and seen["fallback_reasons"] == []
    assert releases.wiring_mismatches(manifest, report) == []


@pytest.mark.parametrize("stage", ["bury", "lead", "follow", "endgame"])
@pytest.mark.parametrize("bad", ["none", "no-model-ids"])
def test_a_decision_without_a_stamped_record_is_a_mismatch(monkeypatch, stage, bad):
    def stamp(at, record):
        if at != stage:
            return record
        return None if bad == "none" else {"schema": "stub-v1"}
    manifest, report = _stub_report(monkeypatch, stamp)
    assert report["stages"][stage]["decisions"] >= 1
    problems = releases.wiring_mismatches(manifest, report)
    assert problems and all(p.startswith(f"{stage}:") for p in problems), problems
    assert any("no model_ids stamp" in p for p in problems), problems


def test_a_report_with_fewer_stamps_than_decisions_is_a_mismatch():
    manifest = r49()
    report = {"stages": {}}
    for stage, row in releases.expected_wiring(manifest).items():
        report["stages"][stage] = {**copy.deepcopy(row), "decisions": 1,
                                   "model_ids": [releases.expected_model_ids(manifest)[stage]]}
    report["stages"]["lead"]["model_ids"] = []
    report["stages"]["bury"]["model_ids"] = [{"value": "x"}]
    problems = releases.wiring_mismatches(manifest, report)
    assert len(problems) == 2, problems
    assert problems[0].startswith("bury record model_ids {'value': 'x'}")
    assert problems[1] == "lead: 1 decisions witnessed, 0 model_ids stamps"


@pytest.mark.parametrize("fault", [None, "wrong_ids", "missing_ids", "unobserved_value"])
def test_wiring_cli_requires_unified_provenance(
        release50_packages, release56_pair, served_functions, tmp_path, monkeypatch, capsys, fault):
    from shengji.train import pv_search_policy as pv

    manifest = releases.load(57)
    paths = {"g3a-e04-f4f4127e": release50_packages["value"],
             "ut-rt5-a-d87eed7e": release56_pair["unified"],
             "ut-rt5-a-belief-1885595c": release56_pair["belief"]}
    for name, path in paths.items():
        (tmp_path / manifest["packages"][name]["basename"]).symlink_to(path)
    ids = pv.PVSearchBot.model_ids
    if fault in ("wrong_ids", "missing_ids"):
        def changed_ids(self, stage):
            out = ids(self, stage)
            if stage == "play":
                return None if fault == "missing_ids" else {**out, "value": "f4f4127e"}
            return out
        monkeypatch.setattr(pv.PVSearchBot, "model_ids", changed_ids)
    elif fault == "unobserved_value":
        tag = releases._Witness._tag

        def omit_value(self, role, sha, n=1):
            if role != "value" or sha != manifest["packages"]["ut-rt5-a-d87eed7e"]["sha256"]:
                tag(self, role, sha, n)
        monkeypatch.setattr(releases._Witness, "_tag", omit_value)
    rc = releases._main(["wiring", str(Path(__file__).parents[1] / "releases" / "r57.json"),
                         "--package-dir", str(tmp_path)])
    captured = capsys.readouterr()
    assert rc == (0 if fault is None else 1), captured.err
    assert ("MISMATCH" in captured.err) == (fault is not None)


@pytest.mark.parametrize("release", [55, 56, 57])
def test_the_volume_paths_derive_the_served_name(monkeypatch, release):
    """The name the server registers from the release's env (volume paths, hashes standing in
    for the files) is the manifest's, byte for byte."""
    from shengji.train import pv_search_policy as pv
    from shengji.train import unified_serving as serving

    manifest = releases.load(release)
    env = manifest["env"]
    by_path = {releases.VOLUME_PREFIX + package["basename"]: package["sha256"]
               for package in manifest["packages"].values()}
    monkeypatch.setattr(pv, "file_sha256", lambda path: by_path[str(path)])
    served, = pv.singleton_registry_entries(**pv.pv_env_recipe(env))
    path, sha = serving.unified_env(env)
    assert by_path[path] == sha == (RT4_SHA if release == 55 else RT5_SHA)
    name = serving.unified_name(served, sha, fast=serving.unified_fast(env), sites=serving.unified_sites(env))
    assert name == env["SHENGJI_BOT"] == manifest["bot_name"]
    flag = "SHENGJI_PV_POLICY_FALLBACK"
    assert pv.pv_env_recipe({**env, flag: "0"}) == pv.pv_env_recipe(env)
    assert pv.pv_env_recipe({**env, flag: "1"})["policy_fallback"] is True
    with pytest.raises(pv.PVSearchPolicyError, match="POLICY_FALLBACK must be 0 or 1"):
        pv.pv_env_recipe({**env, flag: "true"})


def test_healthz_reports_the_value_package_and_the_latency_switches(release50_packages, tmp_path, monkeypatch):
    from shengji.api import server as srv

    (tmp_path / "g3a-e04-f4f4127e.npz").symlink_to(release50_packages["value"])
    monkeypatch.setenv("SHENGJI_RELEASE", "57")
    monkeypatch.setenv("SHENGJI_MODEL_DIR", str(tmp_path))
    health = asyncio.run(srv.healthz())
    assert health["bot"] == releases.load(57)["bot_name"]
    health = health["pv_search"]
    assert health["sha256"] == VALUE_SHA
    assert health["latency_switches"] == {"single_candidate_fast": False}


@pytest.mark.usefixtures("served_functions")
def test_served_bot_is_release57(release50_packages, release56_pair, monkeypatch):
    import weakref

    import numpy as np

    from shengji.ai import registry
    from shengji.ai.belief_numpy import decision_inputs
    from shengji.eval.singleton_challenger import SingletonChallengerBuryBot
    from shengji.train import pv_search_policy as pv
    from shengji.train.unified_serving import load_unified

    monkeypatch.setattr(pv, "_BELIEF_MODELS", {})
    standalone = pv._load_belief(release56_pair["belief"], RT5_BELIEF_SHA)
    model = load_unified(release56_pair["unified"], RT5_SHA)
    assert all(standalone.w[key] is not weight for key, weight in model.trunk.w.items())
    previous = [weakref.ref(weight) for weight in standalone.w.values()]
    metadata = standalone.metadata.copy()
    temperature = standalone.temperature
    rnd = _play_state()
    inputs = decision_inputs(rnd, rnd.turn, ())
    logits = standalone.logits(inputs)

    name, bot = r53_served_bot(release50_packages, release56_pair, monkeypatch, env=release_env(57))
    assert name == bot.policy_name == releases.load(57)["bot_name"]
    assert isinstance(bot, SingletonChallengerBuryBot)
    # no separate prior: the policy head is G3 A's own, on the encoder version FT1 shared with it
    assert bot.prior_checkpoint is None and bot.prior_sha256 is None
    assert bot.predict.sha256 == VALUE_SHA and int(bot.version) == int(bot.predict.version)
    assert "prior_sha256" not in bot.bury_recipe_identity
    assert bot.public_forced_singleton is False
    assert bot.unified_fast is True and bot.unified_sha256 == RT5_SHA
    assert bot.model_ids("play")["belief"] == RT5_BELIEF_SHA[:8]
    assert bot.model_ids("play")["prior"] == RT5_SHA[:8] != PRIOR_SHA[:8]
    assert bot.model_ids("bury")["value"] == RT5_SHA[:8]
    assert bot.serving_budget_seconds == 3.0 and bot.bury_serving_budget_seconds == 3.0
    assert bot.exact_lead_max_seconds == 1.6 and bot.lead_confirm == 0
    assert pv._load_belief(release56_pair["belief"], RT5_BELIEF_SHA) is standalone
    assert bot.unified_prior_model is model
    assert standalone.w is not model.trunk.w
    assert all(ref() is None for ref in previous)
    assert all(standalone.w[key] is bot.belief_model.w[key] and standalone.w[key] is not weight
               and standalone.w[key].base is weight.base and not weight.flags.writeable
               for key, weight in model.trunk.w.items())
    with pytest.raises(ValueError, match="WRITEABLE flag"):
        standalone.w["null_kv"].setflags(write=True)
    assert standalone.metadata == metadata and standalone.temperature == temperature
    assert standalone.package_sha256 == RT5_BELIEF_SHA
    np.testing.assert_array_equal(standalone.logits(inputs), logits)

    another = registry.make_bot(name, seed=7)
    bot.belief_model.logits(inputs)
    assert bot.belief_model.shared and another.belief_model.shared == {}

    # the rollback, release 56, binds FT1 on the same encoder version; every stage's packages agree
    name, rollback = r53_served_bot(release50_packages, release56_pair, monkeypatch, env=release_env(56))
    assert name == rollback.policy_name == RELEASE56
    assert rollback.prior_sha256 == PRIOR_SHA == rollback.predict.sha256
    assert rollback.bury_recipe_identity["prior_sha256"] == PRIOR_SHA
    assert int(rollback.version) == int(bot.version)
    assert all(rollback.model_ids(stage) == bot.model_ids(stage) for stage in ("declare", "bury", "play"))


@pytest.mark.usefixtures("served_functions")
def test_served_lead_runs_on_the_unified_slots_through_the_server_path(
        release50_packages, release56_pair, tmp_path, monkeypatch):
    """A lead above the exact bound through ``_paced_bot_step`` / ``_commit_bot_turn``: the search
    completes on the belief worlds, and every root prior, value row and reply row of the decision
    comes from the unified package, none left to the served nets."""
    from shengji.ai import belief_numpy as bn
    from shengji.api import server as srv
    from shengji.engine.game import Game
    from shengji.train import pv_search_policy as pv

    served = releases.load(57)["bot_name"]
    monkeypatch.setattr(bn, "PREP_SECONDS", 60.0)
    name, bot = r53_served_bot(release50_packages, release56_pair, monkeypatch, env=release_env(57), seed=7)
    assert name == served
    bot.leaf_greedy_deadline_ms = 0
    bot.serving_budget_seconds = None
    rnd = _play_state()
    assert not rnd.trick.plays and max(map(len, rnd.hands)) > 7
    seat = rnd.turn

    async def scenario():
        game = Game(random.Random(0))
        game.round = rnd
        room = srv.Room(code="R57", game=game, bot=bot,
                        seats=[srv.Seat(str(s), is_bot=True) for s in range(4)], log_dir=tmp_path)
        room.ids = [dict(enumerate(hand)) for hand in rnd.hands]
        room._kitty_given = True
        room.log_event = lambda kind, **data: None
        before = len(rnd.hands[seat])
        prepared = await srv._paced_bot_step(room, seat, minimum_turn_seconds=0)
        assert prepared is not None
        searched = prepared.decision.snapshot.bot_copy
        assert searched.policy_name == served
        record = copy.deepcopy(searched.last_decision_record)
        cards = list(prepared.decision.cards)
        assert srv._commit_bot_turn(room, prepared)
        assert len(rnd.hands[seat]) == before - len(cards)
        return record

    record = asyncio.run(scenario())
    assert record["schema"] == pv.RECORD_SCHEMA and record["work_complete"]
    assert record["belief_fallback"] == 0 and record["belief_proposed"] >= 64
    unified = record["unified"]
    assert unified["package"] == RT5_SHA[:8]
    assert unified["shared"] == 1 and unified["missed"] == 0 and unified["trunk"] == 0
    assert unified["value_rows"] > 0 and unified["value_left"] == 0
    assert unified["reply_left"] == 0
    assert "singleton_challenger_applied" in record and "lead_confirm_status" not in record


def test_rollback_to_release55_restores_the_rt4_pair(
        release50_packages, release55_pair, monkeypatch, served_functions):
    name, bot = r53_served_bot(release50_packages, release55_pair, monkeypatch, env=release_env(55))
    assert name == bot.policy_name == RELEASE55
    assert bot.unified_sha256 == RT4_SHA
    assert bot.model_ids("play")["belief"] == RT4_BELIEF_SHA[:8]
    assert bot.bury_serving_budget_seconds == 3.0


@pytest.mark.usefixtures("served_functions")
def test_declare_pool_from_registry_matches_prepared_worlds(release50_packages, release56_pair,
                                                           monkeypatch):
    from release_fixtures import r53_local_env, served_bot
    from shengji.api import server as srv
    from test_bot_scheduler import _declare_room
    from test_unified_serving import _timeless, declare_chance

    base = r53_local_env(release50_packages, release56_pair, release_env(57))
    plain = served_config.served_env(base_env=base, overrides=("udv",))
    pooled = served_config.served_env(base_env=base, overrides=("udv-pool",))
    assert pooled["SHENGJI_BOT"] == plain["SHENGJI_BOT"] + "-declare-pool"
    _, reference = served_bot(plain, monkeypatch)
    assert not getattr(reference, "unified_declare_reuse_world_pool", False)
    reference.unified_declare_reuse_world_pool = True
    name, candidate = served_bot(pooled, monkeypatch)
    assert candidate.policy_name == name == reference.policy_name + "-declare-pool"
    assert candidate.unified_declare_reuse_world_pool is True
    assert candidate.model_ids("declare")["value"] == RT5_SHA[:8]
    # Compare completed searches independently of host load.
    assert candidate.serving_budget_seconds == reference.serving_budget_seconds == 3
    candidate.serving_budget_seconds = reference.serving_budget_seconds = None
    rnd, seat = declare_chance(reference, 3)
    expected = reference.decide_declare(copy.deepcopy(rnd), seat)
    assert expected
    room = _declare_room()
    room.game.round = rnd
    room.bot = candidate

    async def schedule():
        active = {}
        await srv._schedule_async_mid_deal_declare(room, rnd, seat, active, set(), [False])
        await active[seat]

    witness = releases._Witness({RT5_SHA: "rt5"})
    witness.stage = "declare"
    with witness.active():
        asyncio.run(schedule())
    report = witness.stage_report("declare")
    assert report["worlds"] == ["uniform-declare"]
    assert report["counts"]["worlds uniform-declare"] == 64
    assert report["value"] == ["rt5"]
    completed, = [data for kind, data in room.records if kind == "model_search" and data["event"] == "completed"]
    assert completed["seat"] == seat and completed["policy"] == name and not completed["final"]
    assert rnd.declaration["seat"] == seat and rnd.declaration["cards"] == expected
    assert [(data["seat"], data["cards"]) for kind, data in room.records if kind == "declare"] == [(seat, expected)]
    record, = [data["record"] for kind, data in room.records if kind == "declare_decision"]
    assert record["world_pool_reused"] and record["worlds_completed"] == 64
    assert record["fallback_reason"] is None
    assert _timeless(record) == _timeless(reference.last_declare_record)


@pytest.mark.parametrize("flags", [
    {"UNIFIED_DECLARE_POOL": "yes"},
    {"UNIFIED_DECLARE_POOL": "1"},
    {"UNIFIED_DECLARE_POOL": "1", "UNIFIED_DECLARE_VALUE": "1", "VALUE_DECLARE_PASS_WORLDS": "1"},
])
def test_declare_pool_refuses_ignored_or_incompatible_flags(flags):
    from shengji.train.pv_search_policy import PVSearchPolicyError, pv_env_recipe

    env = release_env(57)
    env.update({"SHENGJI_PV_" + k: v for k, v in flags.items()})
    with pytest.raises(PVSearchPolicyError, match="UNIFIED_DECLARE_POOL"):
        pv_env_recipe(env)
