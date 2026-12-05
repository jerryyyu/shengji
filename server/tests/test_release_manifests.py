"""Per-release model manifests (`shengji.releases`, ``server/releases/r<N>.json``).

* ``fly.toml``'s served env is release 56's manifest env, key for key: editing one
  without the other fails here.
* The schema refuses a manifest whose null value, null prior or non-belief worlds
  carry no ``why``, that names an unknown package, or whose hashes disagree with
  its env.
* The wiring witness builds each release's served bot from its manifest env as the
  server builds it, plays the seeded round, and finds exactly the manifest's stage
  table: no package reaches a stage the manifest does not list, none it lists is
  missing, and every decision record's ``model_ids`` agree.  Release 49's witness
  runs on the hash-pinned CI packages and fails, never skips, under
  ``SHENGJI_REQUIRE_PV_PACKAGE=1``.  The witnesses of releases 50, 51 and 52 run on their
  three ``serving-packages`` assets (``test_release50_fly_config``'s pinned paths, or
  ``SHENGJI_RELEASE_PACKAGE_DIR``) and fails, never skips, under the same flag; release
  53's adds the unified pair (``test_release53_fly_config``'s pinned paths).  Release 53's
  play stages name the unified package, witnessed through its actual value, root-prior
  and reply forwards, with the same model IDs in their records; release 54 is release 53
  with the 3 s bury budget, witnessed the same way; release 55 is release 54 with RT4's
  unified and belief pair (``test_release55_fly_config``'s pinned paths), witnessed the same
  way.
"""
import copy
from hashlib import file_digest
import os
from pathlib import Path

import pytest

from shengji import releases
from shengji.eval import served_config
from test_encoder_round_compat import REQUIRE_PACKAGE, pinned_production_package  # noqa: F401
from test_release48_fly_config import pinned_release48_belief_package  # noqa: F401
from test_release50_fly_config import release50_packages  # noqa: F401
from test_release53_fly_config import release53_pair  # noqa: F401
from test_release55_fly_config import release55_pair  # noqa: F401
from test_unified_serving import served_functions  # noqa: F401

FLY_TOML = Path(__file__).parents[2] / "fly.toml"
#: a directory holding packages by basename (the release-50 candidate's among them)
PACKAGE_DIR = os.environ.get("SHENGJI_RELEASE_PACKAGE_DIR")


@pytest.fixture(scope="module")
def release56_pair():
    env = releases.load(56)["env"]
    pair = {}
    for role in ("unified", "belief"):
        variable = f"SHENGJI_PV_RT5_{role.upper()}_PACKAGE_PATH"
        path = os.environ.get(variable)
        if not path:
            if REQUIRE_PACKAGE:
                pytest.fail(f"SHENGJI_REQUIRE_PV_PACKAGE=1 but {variable} is unset")
            pytest.skip(f"set {variable} to the release-56 {role} package")
        path = Path(path).resolve(strict=True)
        with path.open("rb") as stream:
            assert file_digest(stream, "sha256").hexdigest() == env[f"SHENGJI_PV_{role.upper()}_SHA256"]
        pair[role] = path
    return pair


def r49():
    return releases.load(49)


def test_fly_toml_env_is_release56_manifest_env():
    manifest = releases.load(56)
    assert releases.fly_env(FLY_TOML) == manifest["env"]
    assert manifest["bot_name"] == manifest["env"]["SHENGJI_BOT"]


def _edited_fly(tmp_path, old, new):
    text = FLY_TOML.read_text()
    assert text.count(old) == 1
    path = tmp_path / "fly.toml"
    path.write_text(text.replace(old, new))
    return path


@pytest.mark.parametrize("directory", ["/data/telemetry", "/data/ui-events"])
def test_telemetry_sink_stays_in_server_config_but_out_of_bot_manifest(tmp_path, directory):
    fly = _edited_fly(tmp_path, "SHENGJI_TELEMETRY_DIR = '/data/telemetry'",
                      f"SHENGJI_TELEMETRY_DIR = '{directory}'")
    assert served_config.fly_env(fly)["SHENGJI_TELEMETRY_DIR"] == directory
    assert releases.fly_env(fly) == releases.load(56)["env"]
    edited = copy.deepcopy(releases.load(56))
    edited["env"]["SHENGJI_TELEMETRY_DIR"] = directory
    with pytest.raises(releases.ManifestError, match="enters no bot"):
        releases.validate(edited)


def test_fly_toml_check_fails_when_either_side_is_edited(tmp_path):
    manifest = releases.load(56)
    # fly.toml edited, manifest not
    fly = _edited_fly(tmp_path, "SHENGJI_PV_WORLDS = '64'", "SHENGJI_PV_WORLDS = '48'")
    assert releases.fly_env(fly) != manifest["env"]
    fly = _edited_fly(tmp_path, "SHENGJI_PV_WORLDS = '64'",
                      "SHENGJI_PV_WORLDS = '64'\n  SHENGJI_PV_ADAPTIVE_WORLDS = '1'")
    assert releases.fly_env(fly) != manifest["env"]
    # manifest edited, fly.toml not
    edited = copy.deepcopy(manifest)
    edited["env"]["SHENGJI_PV_LEAD_CONFIRM"] = "24"
    assert releases.fly_env(FLY_TOML) != edited["env"]
    # the keys that enter no bot are the only ones left out
    assert set(releases.fly_env(FLY_TOML)) == set(served_config.fly_env(FLY_TOML)) - set(
        releases.NON_BOT_KEYS)


@pytest.mark.parametrize("release", [46, 48, 49, 50, 51, 52, 53, 54, 55, 56])
def test_manifests_validate_and_name_their_packages(release):
    manifest = releases.load(release)
    assert manifest["release"] == release
    assert tuple(manifest["stages"]) == releases.STAGES


def test_release50_is_release49_with_new_packages_and_belief_bury_worlds():
    a, b = r49(), releases.load(50)
    changed = {k for k in set(a["env"]) | set(b["env"]) if a["env"].get(k) != b["env"].get(k)}
    assert changed == {"SHENGJI_BOT", "SHENGJI_PV_CKPT", "SHENGJI_PV_SHA256",
                       "SHENGJI_PV_PRIOR_CKPT", "SHENGJI_PV_PRIOR_SHA256",
                       "SHENGJI_PV_BELIEF_CKPT", "SHENGJI_PV_BELIEF_SHA256",
                       "SHENGJI_PV_BURY_BELIEF_WORLDS"}
    assert b["packages"]["g3a-e04-f4f4127e"]["sha256"].startswith("f4f4127e")
    assert b["packages"]["p0-ft1-1fa201b2"]["sha256"].startswith("1fa201b2")
    assert b["packages"]["b1a-028131a0"]["sha256"].startswith("028131a0")
    # the belief package moves from S58 to B1a, and the bury draws on it too (bbw)
    for stage in releases.STAGES:
        if stage == "bury":
            assert (a["stages"][stage]["worlds"], b["stages"][stage]["worlds"]) == (
                "mcbot-split", "belief:b1a-028131a0")
        elif stage == "declare":
            assert a["stages"][stage]["worlds"] == b["stages"][stage]["worlds"] == "uniform-declare"
        else:
            assert (a["stages"][stage]["worlds"], b["stages"][stage]["worlds"]) == (
                "belief:s58-e6-42444515", "belief:b1a-028131a0")


def test_release51_is_release50_with_lead_confirmation_off():
    a, b = releases.load(50), releases.load(51)
    changed = {k for k in set(a["env"]) | set(b["env"]) if a["env"].get(k) != b["env"].get(k)}
    assert changed == {"SHENGJI_BOT", "SHENGJI_PV_LEAD_CONFIRM"}
    assert (a["env"]["SHENGJI_PV_LEAD_CONFIRM"], b["env"]["SHENGJI_PV_LEAD_CONFIRM"]) == ("32", "0")
    assert "-lcc32-" in a["bot_name"] and "lcc" not in b["bot_name"]
    # same packages, same stage table
    assert (a["packages"], a["stages"]) == (b["packages"], b["stages"])


def test_release52_is_release51_with_the_combo51_lines():
    a, b = releases.load(51), releases.load(52)
    changed = {k for k in set(a["env"]) | set(b["env"]) if a["env"].get(k) != b["env"].get(k)}
    assert changed == {"SHENGJI_BOT", "SHENGJI_PV_EXACT_LEAD_TIE_BASELINE",
                       "SHENGJI_PV_EXACT_LEAD_FULL_MINIMAX", "SHENGJI_PV_EXACT_LEAD_MAX_SECONDS",
                       "SHENGJI_PV_WORLD_HISTORY_THROWS", "SHENGJI_PV_REFUSAL_EVENT_COMPLETE"}
    assert not set(b["env"]) - changed - set(a["env"]) and set(a["env"]) <= set(b["env"])
    assert {k: b["env"][k] for k in changed - {"SHENGJI_BOT"}} == {
        "SHENGJI_PV_EXACT_LEAD_TIE_BASELINE": "1", "SHENGJI_PV_EXACT_LEAD_FULL_MINIMAX": "1",
        "SHENGJI_PV_EXACT_LEAD_MAX_SECONDS": "1.6", "SHENGJI_PV_WORLD_HISTORY_THROWS": "1",
        "SHENGJI_PV_REFUSAL_EVENT_COMPLETE": "1"}
    assert "-elt-elm-" in b["bot_name"] and "-els1600-" in b["bot_name"]
    # same packages, same stage worlds and packages
    assert a["packages"] == b["packages"]
    for stage in releases.STAGES:
        drop = lambda row: {k: v for k, v in row.items() if k != "why"}
        assert drop(a["stages"][stage]) == drop(b["stages"][stage])


def test_release53_is_release52_with_the_unified_model():
    a, b = releases.load(52), releases.load(53)
    changed = {k for k in set(a["env"]) | set(b["env"]) if a["env"].get(k) != b["env"].get(k)}
    assert changed == {"SHENGJI_BOT", "SHENGJI_PV_BELIEF_CKPT", "SHENGJI_PV_BELIEF_SHA256",
                       "SHENGJI_PV_UNIFIED_CKPT", "SHENGJI_PV_UNIFIED_SHA256", "SHENGJI_PV_UNIFIED_FAST"}
    assert set(a["env"]) <= set(b["env"])
    assert b["bot_name"].endswith("-sc8-ushare97c07be8-uvalue97c07be8-ureply97c07be8-ufast")
    # B1a leaves; the unified pair joins; G3 A, FT1 and JS-M1 stay
    assert set(a["packages"]) - set(b["packages"]) == {"b1a-028131a0"}
    assert set(b["packages"]) - set(a["packages"]) == {"ut-all-97c07be8", "ut-all-belief-1b1fd2de"}
    for name in ("g3a-e04-f4f4127e", "js-m1-0d17fd03"):
        assert a["packages"][name] == b["packages"][name]
    # declare unchanged; bury and play draw on the unified belief package; play runs no served net
    assert a["stages"]["declare"] == b["stages"]["declare"]
    assert b["stages"]["bury"]["value"] == "g3a-e04-f4f4127e"
    for stage in ("bury", "lead", "follow", "endgame"):
        assert b["stages"][stage]["worlds"] == "belief:ut-all-belief-1b1fd2de"
    for stage in ("lead", "follow", "endgame"):
        assert b["stages"][stage]["value"] == b["stages"][stage]["prior"] == "ut-all-97c07be8"


def test_release54_is_release53_with_the_bury_budget_at_3s():
    a, b = releases.load(53), releases.load(54)
    changed = {k for k in set(a["env"]) | set(b["env"]) if a["env"].get(k) != b["env"].get(k)}
    assert changed == {"SHENGJI_BOT", "SHENGJI_PV_BURY_SERVING_BUDGET_SECONDS"}
    assert (a["env"]["SHENGJI_PV_BURY_SERVING_BUDGET_SECONDS"],
            b["env"]["SHENGJI_PV_BURY_SERVING_BUDGET_SECONDS"]) == ("2", "3")
    # the budget enters the bury identity: only the bury digest of the name moves
    assert a["bot_name"].replace("-1b1a47f5dd8b-", "-3a676f3c01ea-") == b["bot_name"]
    # the release-28 rollback keys keep release 28's 2 s budget
    assert b["env"]["SHENGJI_CWV_BURY_SERVING_BUDGET_SECONDS"] == "2"
    assert a["packages"] == b["packages"]
    for stage in releases.STAGES:
        drop = lambda row: {k: v for k, v in row.items() if k != "why"}
        assert drop(a["stages"][stage]) == drop(b["stages"][stage])


def test_release55_is_release54_with_the_rt4_pairs():
    a, b = releases.load(54), releases.load(55)
    changed = {k for k in set(a["env"]) | set(b["env"]) if a["env"].get(k) != b["env"].get(k)}
    assert changed == {"SHENGJI_BOT", "SHENGJI_PV_BELIEF_CKPT", "SHENGJI_PV_BELIEF_SHA256",
                       "SHENGJI_PV_UNIFIED_CKPT", "SHENGJI_PV_UNIFIED_SHA256"}
    names = {"ut-all-97c07be8": "ut-rt4-e2951d35", "ut-all-belief-1b1fd2de": "ut-rt4-belief-35e225cf"}
    assert set(a["packages"]) - set(names) == set(b["packages"]) - set(names.values())
    for old, new in names.items():
        assert a["packages"][old]["env_path"] == b["packages"][new]["env_path"]
        assert a["packages"][old]["env_sha256"] == b["packages"][new]["env_sha256"]
    for stage in releases.STAGES:
        swap = lambda row: {k: names.get(v, v) if isinstance(v, str) and not k == "why" else v
                            for k, v in row.items() if k != "why"}
        renamed = {k: (v.replace("ut-all-belief-1b1fd2de", "ut-rt4-belief-35e225cf") if k == "worlds" and v else v)
                   for k, v in swap(a["stages"][stage]).items()}
        assert renamed == {k: v for k, v in b["stages"][stage].items() if k != "why"}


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


def test_release49_wiring_matches_its_manifest(pinned_production_package,
                                               pinned_release48_belief_package):
    manifest = r49()
    paths = {"smv3out-491ee4bf": pinned_production_package,
             "s58-e6-42444515": pinned_release48_belief_package}
    if PACKAGE_DIR:
        paths.update(releases.package_paths(manifest, PACKAGE_DIR))
    _check_wiring(manifest, paths)


@pytest.mark.parametrize("release", [50, 51, 52])
def test_release50_package_wiring_matches_its_manifest(release50_packages, release):
    manifest = releases.load(release)
    paths = {"g3a-e04-f4f4127e": release50_packages["value"],
             "p0-ft1-1fa201b2": release50_packages["prior"],
             "b1a-028131a0": release50_packages["belief"]}
    if PACKAGE_DIR:
        paths.update(releases.package_paths(manifest, PACKAGE_DIR))
    _check_wiring(manifest, paths)


@pytest.mark.parametrize("release", [53, 54, 55])
def test_release53_wiring_matches_its_manifest(release50_packages, release53_pair, release55_pair,
                                               served_functions, release):
    manifest = releases.load(release)
    unified, belief, pair = (("ut-rt4-e2951d35", "ut-rt4-belief-35e225cf", release55_pair)
                             if release == 55 else
                             ("ut-all-97c07be8", "ut-all-belief-1b1fd2de", release53_pair))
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


def test_release56_pinned_packages_build_the_live_bot(release50_packages, release56_pair):
    manifest = releases.load(56)
    paths = {
        "g3a-e04-f4f4127e": release50_packages["value"],
        "p0-ft1-1fa201b2": release50_packages["prior"],
        "ut-rt5-a-d87eed7e": release56_pair["unified"],
        "ut-rt5-a-belief-1885595c": release56_pair["belief"],
    }
    _check_wiring(manifest, paths)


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
def test_release53_wiring_cli_requires_unified_provenance(
        release50_packages, release53_pair, served_functions, tmp_path, monkeypatch, capsys, fault):
    from shengji.train import pv_search_policy as pv

    manifest = releases.load(53)
    paths = {"g3a-e04-f4f4127e": release50_packages["value"],
             "p0-ft1-1fa201b2": release50_packages["prior"],
             "ut-all-97c07be8": release53_pair["unified"],
             "ut-all-belief-1b1fd2de": release53_pair["belief"]}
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
            if role != "value" or sha != manifest["packages"]["ut-all-97c07be8"]["sha256"]:
                tag(self, role, sha, n)
        monkeypatch.setattr(releases._Witness, "_tag", omit_value)
    rc = releases._main(["wiring", str(Path(__file__).parents[1] / "releases" / "r53.json"),
                         "--package-dir", str(tmp_path)])
    captured = capsys.readouterr()
    assert rc == (0 if fault is None else 1), captured.err
    assert ("MISMATCH" in captured.err) == (fault is not None)
