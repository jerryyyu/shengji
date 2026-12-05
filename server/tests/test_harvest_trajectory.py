"""trajectory generator: round-trip, determinism, width invariance,
allocation vs preference, exploration over the full legal set, production
identity, shard manifest, resume witnesses, bury path, class-knob overrides
(``--knob``), ballot widening (``--widen``) and the round mix
(``--round-mix``: every trump rank, banker and first-round case).

Reduced work (N=2 selection worlds, R=30 report worlds -- the LCB minimum)
keeps the whole file around a minute and a half of pure-engine self-play.
"""
import gc
import hashlib
import inspect
import json
import math
import os
import platform
import random
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

from shengji.ai import mcbot
from shengji.ai.env import play_round
from shengji.ai.registry import make_bot
from shengji.engine.cards import RANKS
from shengji.engine.combos import decompose
from shengji.engine.game import Game
from shengji.engine.round import actual_play_after
from shengji.harvest import ballot_capture, legal, rebuild, trajectory
from shengji.harvest.common import action_key, sha256_file, write_jsonl
from shengji.harvest.schema import (SchemaError, canonical_json, finalize_record,
                                    validate_record)

SERVER = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("compiled_requested", [False, True])
def test_provenance_does_not_execute_inactive_native_module(tmp_path, compiled_requested):
    """A discoverable but broken extension must not break pure provenance."""
    native = tmp_path / "stale-native.so"
    native.write_bytes(b"synthetic stale extension")
    code = """
import importlib.abc, importlib.util, json, os, sys
class BrokenNative(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == 'shengji.engine._fast':
            return importlib.util.spec_from_file_location(fullname, sys.argv[1], loader=self)
    def create_module(self, spec):
        return None
    def exec_module(self, module):
        raise RuntimeError('synthetic native execution refused')
sys.meta_path.insert(0, BrokenNative())
from shengji.harvest import trajectory
config = trajectory.build_config(seed0=4100000)
result = trajectory.identity(config)
assert 'shengji.engine.fast' not in sys.modules
assert 'shengji.engine._fast' not in sys.modules
print(json.dumps({'fast': result['fast_engine'],
                  'resolved': result['env']['resolved']['fast_engine'],
                  'digest': result['fast_module_sha256_16']}))
"""
    env = dict(os.environ, PYTHONPATH=str(SERVER))
    env["SHENGJI_FAST"] = "1" if compiled_requested else "0"
    result = subprocess.run([sys.executable, "-P", "-B", "-c", code, str(native)],
                            cwd=tmp_path, env=env, capture_output=True, text=True)
    if compiled_requested:
        assert result.returncode != 0
        assert "synthetic native execution refused" in result.stderr
    else:
        assert result.returncode == 0, result.stdout + result.stderr
        assert json.loads(result.stdout) == {
            "fast": False, "resolved": False,
            "digest": hashlib.sha256(native.read_bytes()).hexdigest()[:16],
        }


def test_provenance_keeps_native_fingerprint_across_activation(tmp_path):
    import importlib.util
    if importlib.util.find_spec("shengji.engine._fast") is None:
        pytest.skip("native extension not built")
    code = """
from pathlib import Path
from shengji.harvest import trajectory
assert not trajectory._fast_engine_active()
path = trajectory._fast_module_path()
before = trajectory._digest(Path(path))
from shengji.engine import fast
assert path == fast._fast.__file__
assert fast.activate()
assert trajectory.environment_identity()['resolved']['fast_engine'] is True
assert trajectory._digest(Path(trajectory._fast_module_path())) == before
fast.deactivate()
assert trajectory.environment_identity()['resolved']['fast_engine'] is False
assert trajectory._digest(Path(trajectory._fast_module_path())) == before
"""
    env = dict(os.environ, PYTHONPATH=str(SERVER), SHENGJI_FAST="0")
    result = subprocess.run([sys.executable, "-P", "-B", "-c", code], cwd=tmp_path,
                            env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


SEED0 = 4_100_000
ROUNDS = 2
WORK = {"select_worlds": 2, "report_worlds": 30}
EXPLORE = {"explore_rate": 0.5, "explore_k": 2}
PLAIN = {"explore_rate": 0.0, "explore_k": 2}
#: the committed anchor of the neutral-byte witness (see ``neutral_fixture``)
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "trajectory_neutral_digest.json"
FIXTURE_CONFIG = {"policy": trajectory.DEFAULT_POLICY, "rounds": ROUNDS, "seed0": SEED0,
                  **WORK, **PLAIN, "cap": legal.DEFAULT_CAP}
#: ``--knob`` overrides of the knobs fixture and their coerced values
KNOBS = ["V3_LEAD_SINGLES=1", "LEAD_MAX_CANDIDATES=64"]
KNOB_VALUES = {"LEAD_MAX_CANDIDATES": 64, "V3_LEAD_SINGLES": True}
#: the Run B data-policy overrides (issue #205 follow-up)
RUN_B_KNOBS = {"V3_LEAD_SINGLES": True, "LEAD_MAX_CANDIDATES": 64,
               "FOLLOW_MAX_CANDIDATES": 64, "TRACTOR_LOCK": False,
               "RETAIN_ALL_LEAD_PAIRS": True}
WIDEN = ["union"]
#: ``--round-mix sampled``; the sampled fixture plays 4 clusters (8 rounds),
#: whose draws at SEED0 cover both banker cases and four trump ranks
SAMPLED = {"round_mix": "sampled"}
SAMPLED_ROUNDS = 8
#: run_id of the PLAIN configuration as generated BEFORE --knob/--widen
#: existed (c82eac20): the neutral witness -- a run without either option
#: must keep the identity its stores already carry
PLAIN_RUN_ID = "traj-s4100000-b8fbc705e8e1"
#: run_id of the Run B configuration (RUN_B_KNOBS, --widen union,
#: --explore-rate 0.1, production work) at seed0 4_100_000, computed at
#: 131f1e81 -- the head Run B launched from; later commits must keep it
RUN_B_RUN_ID = "traj-s4100000-610ab5d18010"
#: the candidate-generator whitelist --knob accepts, each with a legal
#: non-default value
WHITELIST = {"TRACTOR_LOCK": False, "RETAIN_ALL_LEAD_PAIRS": True,
             "V3_LEAD_SINGLES": True, "RISKY_THROWS": True, "TRUMP_BALLOT": True,
             "WIDE_LEAD_BALLOT": False, "LEAD_MAX_CANDIDATES": 64,
             "FOLLOW_MAX_CANDIDATES": 64, "MAX_CANDIDATES": 16,
             "BURY_MAX_CANDIDATES": 64}
#: refused BY NAME: work, sampling, report/statistical, allocation,
#: exact-endgame, bury-search and other controls, plus non-knobs
NOT_KNOBS = ("EXTRA_SELECTION_WORK", "REQUIRE_EXACT_WORK", "SAMPLE_ATTEMPT_FACTOR",
             "SAMPLE_RETRIES", "EXACT_ENDGAME", "EXACT_ENDGAME_MAX_CARDS",
             "EXACT_ENDGAME_MAX_NODES", "REPORT_RULE", "REPORT_MIN_GAIN",
             "REPORT_ALPHA", "REPORT_T_CRITICAL", "MARGIN", "LEAD_MARGIN",
             "POINT_SHY_EPS", "CONFIDENCE_OVERRIDE", "CONFIDENCE_Z",
             "ADAPTIVE_ALLOCATION", "RANDOM_ALLOCATION", "LEVEL_OBJECTIVE",
             "MC_BURY", "N_BURY_WORLDS", "STRUCTURED_BURY", "BURY_MAX_ROLLOUTS",
             "BURY_REQUIRE_EXACT_WORK", "DECLARER_PIN", "V3_LEAD_RANDOM",
             "WIDE_FOLLOW_BALLOT", "NOPE", "decide_play", "rng")


def _read_dir(out):
    manifest = json.loads((out / "manifest.json").read_text())
    shards = {s["cluster"]: (out / s["path"]).read_bytes() for s in manifest["shards"]}
    merged_path = out / "trajectory.jsonl"
    merged = (merged_path.read_bytes() if merged_path.exists()
              else b"".join(shards[c] for c in sorted(shards)))
    records = [json.loads(line) for line in merged.decode("ascii").splitlines()]
    return {"out": out, "manifest": manifest, "records": records, "bytes": merged,
            "shards": shards, "manifest_bytes": (out / "manifest.json").read_bytes(),
            "sidecars": {s["cluster"]: (out / s["sidecar"]).read_bytes()
                         for s in manifest["shards"]}}


def _seed_windows(out):
    """A scratch seed-window registry next to ``out``: these tests deal the
    same tiny windows over and over in fresh directories, which the committed
    registry (server/runs/seed_windows.json) rightly refuses."""
    out = Path(out)
    return out.parent / f"{out.name}.seed_windows.json"


def _generate(out, *, workers=1, policy=trajectory.DEFAULT_POLICY, rounds=ROUNDS,
              seed0=SEED0, merge=True, resume=False, **options):
    trajectory.generate(rounds=rounds, seed0=seed0, out_dir=out, workers=workers,
                        policy=policy, merge=merge, resume=resume, **WORK,
                        seed_windows=_seed_windows(out), **options)
    return _read_dir(out)


def _structural(value):
    """The parsed JSON with every float, and every field derived from exact
    bytes, replaced by a placeholder: the keys, structure, ints, strings and
    card lists a serialization drift changes.  Floats are excluded because
    ``preference.softmax`` comes from ``math.exp``, whose last bit may
    differ between libm implementations (macOS vs the Linux CI runner)."""
    if isinstance(value, float):
        return "<float>"
    if isinstance(value, dict):
        return {k: ("<bytes>" if k in ("record_sha256", "sha256", "bytes")
                    else _structural(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [_structural(v) for v in value]
    return value


def _structural_digest(documents) -> str:
    digest = hashlib.sha256()
    for doc in documents:
        digest.update(canonical_json(_structural(doc)).encode("ascii"))
        digest.update(b"\n")
    return digest.hexdigest()


def fixture_digests(run) -> dict:
    """What the committed fixture pins, from a generated run: the exact
    shard / sidecar digests (platform-exact) and the float-free structural
    digests (portable)."""
    shard = run["manifest"]["shards"][0]
    return {
        "run_id": run["manifest"]["run_id"],
        "shard": {"path": shard["path"],
                  "sha256": hashlib.sha256(run["shards"][0]).hexdigest(),
                  "bytes": len(run["shards"][0]), "records": shard["records"]},
        "sidecar": {"path": shard["sidecar"],
                    "sha256": hashlib.sha256(run["sidecars"][0]).hexdigest()},
        "structural": {
            "records_sha256": _structural_digest(run["records"]),
            "sidecar_sha256": _structural_digest([json.loads(run["sidecars"][0])]),
        },
    }


def neutral_fixture(out_dir) -> dict:
    """Regenerate the content of ``tests/fixtures/trajectory_neutral_digest.json``
    (the fixture file carries the one-liner).  A DELIBERATE record or
    sidecar format change must rewrite that file in the same commit."""
    run = _generate(Path(out_dir), **PLAIN)
    return {
        "schema": "shengji-trajectory-neutral-digest-v1",
        "purpose": "anchor of test_no_knobs_and_no_widen_is_byte_identical: the shard "
                   "and sidecar digests of a fixed tiny plain run, produced by the code "
                   "as committed; a deliberate format change must regenerate this file "
                   "in the same commit",
        "recipe": "cd server && PYTHONPATH=.:tests SHENGJI_REQUIRE_VOIDS=1 python -P -B "
                  "-c \"import json, tempfile, test_harvest_trajectory as t; "
                  "print(json.dumps(t.neutral_fixture(tempfile.mkdtemp()), indent=1))\" "
                  "> tests/fixtures/trajectory_neutral_digest.json",
        "config": dict(FIXTURE_CONFIG),
        "platform": {"system": platform.system(), "machine": platform.machine()},
        "python": platform.python_version(),
        **fixture_digests(run),
    }


def _by_round(records):
    rounds = {}
    for r in records:
        _, cluster, mirror, _, _ = r["source_ref"].split(":")
        rounds.setdefault((int(cluster), int(mirror)), []).append(r)
    return rounds


def _plays(records):
    return sorted((r for r in records if r["decision_kind"] == "play"),
                  key=lambda r: r["ply"])


def _softmax(means, tau):
    top = max(means)
    w = [math.exp((m - top) / tau) for m in means]
    return [x / sum(w) for x in w]


def _median(values):
    s = sorted(values)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


@pytest.fixture(scope="module")
def explore_run(tmp_path_factory):
    return _generate(tmp_path_factory.mktemp("explore") / "run", **EXPLORE)


@pytest.fixture(scope="module")
def plain_run(tmp_path_factory):
    return _generate(tmp_path_factory.mktemp("plain") / "run", **PLAIN)


@pytest.fixture(scope="module")
def clean4(tmp_path_factory):
    """An uninterrupted 4-round (2-cluster) plain run: the reference for the
    resume witnesses."""
    return _generate(tmp_path_factory.mktemp("clean4") / "run", rounds=4, **PLAIN)


#: the retention / timing fixture: 6 clusters on the cheapest MCBot policy
#: (plain ``mc``, one selection world, no report fold: ~0.6 s per cluster)
RETENTION = dict(rounds=12, seed0=4_200_000, policy="mc", select_worlds=1,
                 explore_rate=0.0, explore_k=0)


@pytest.fixture(scope="module")
def retention_run(tmp_path_factory):
    """A 6-cluster run on 2 workers, sampling the parent's live cluster
    results at every publish, plus the same run on 1 worker."""
    live = []

    def progress(event):
        gc.collect()             # only strong references count
        live.append((event["cluster"], len(trajectory.LIVE_RESULTS)))

    out = tmp_path_factory.mktemp("retention") / "w2"
    manifest = trajectory.generate(out_dir=out, workers=2, merge=False,
                                   seed_windows=_seed_windows(out),
                                   progress=progress, **RETENTION)
    single = tmp_path_factory.mktemp("retention") / "w1"
    trajectory.generate(out_dir=single, workers=1, merge=False,
                        seed_windows=_seed_windows(single), **RETENTION)
    return {"out": out, "manifest": manifest, "live": live,
            "runtime": json.loads((out / "runtime.json").read_text()),
            "w2": _read_dir(out), "w1": _read_dir(single)}


@pytest.fixture(scope="module")
def knobs_run(tmp_path_factory):
    """The plain configuration with the V3 lead singles and a 64-slot lead
    cap as class-knob overrides: lead ballots widen, follows do not."""
    return _generate(tmp_path_factory.mktemp("knobs") / "run", knobs=KNOBS, **PLAIN)


@pytest.fixture(scope="module")
def widen_run(tmp_path_factory):
    """The plain configuration widened by ``--widen union``."""
    return _generate(tmp_path_factory.mktemp("widen") / "run", widen=WIDEN, **PLAIN)


@pytest.fixture(scope="module")
def sampled_run(tmp_path_factory):
    """The plain configuration under ``--round-mix sampled``: 4 clusters, each
    at its drawn trump rank and banker."""
    return _generate(tmp_path_factory.mktemp("sampled") / "run", rounds=SAMPLED_ROUNDS,
                     **PLAIN, **SAMPLED)


# 1 ---------------------------------------------------------------- round trip

@pytest.mark.parametrize("run", ["explore_run", "plain_run", "sampled_run"])
def test_round_trip_through_rebuild(run, request):
    run = request.getfixturevalue(run)
    records = run["records"]
    counts = run["manifest"]["counts"]
    seed0 = run["manifest"]["seed0"]
    assert counts["rounds"] == run["manifest"]["rounds"]
    assert counts["decisions"] == len(records) > 0
    assert counts["bury_records"] == 0          # the default policy exposes none
    assert counts["short_searches"] == counts["zero_world"] == 0
    for record in records:
        validate_record(record)
        assert record["source"] == "trajectory"
        assert record["policy"] == trajectory.DEFAULT_POLICY
        assert record["decision_kind"] == "play"
        assert record["hidden_hands"] is None and record["authority"] is None
        assert "state_private" not in record
        assert record["deck"] == rebuild.deck_from_seed(
            record["setup"]["trump_rank"], record["setup"]["banker"],
            record["round_seed"])
        rnd = rebuild.state_for_record(record)
        assert rnd.phase == "play" and rnd.turn == record["seat"]
        assert record["ply"] == len(record["plays_prefix"])
        assert record["trick"] == record["ply"] // 4
        assert record["role"] == rebuild.actor_role(rnd, record["seat"])
        assert legal.is_legal(rnd, record["seat"], record["action"])
        keys = {tuple(a) for a in record["legal_actions"]}
        assert action_key(record["action"]) in keys
        for cand in record["ballot"]:            # the whole ballot is listed
            assert action_key(cand) in keys
            assert legal.is_legal(rnd, record["seat"], cand)
        if record["legal_actions_complete"]:
            assert record["legal_actions_count"] == len(keys)
            assert keys == legal.enumerate_legal(rnd, record["seat"], cap=None).keys()
        else:
            assert record["legal_actions_count"] is None or \
                record["legal_actions_count"] > 256
        rnd.play(record["seat"], record["action"])          # the engine accepts it
    # the seed-only path rebuilds the same state as the explicit deck
    for record in random.Random(1).sample(records, 8):
        a = rebuild.state_for_record(record)
        b = rebuild.state_for_record({**record, "deck": None})
        assert [sorted(h) for h in a.hands] == [sorted(h) for h in b.hands]
    # whole-round replay: the recorded outcome IS the engine's round result
    for (cluster, mirror), recs in _by_round(records).items():
        recs = _plays(recs)
        assert [r["ply"] for r in recs] == list(range(len(recs)))
        assert {r["round_seed"] for r in recs} == {seed0 + cluster}
        rnd = rebuild.round_from_setup(recs[0]["deck"], recs[0]["setup"])
        prefix = []
        for r in recs:
            assert r["plays_prefix"] == prefix
            assert rnd.turn == r["seat"]
            prev_last = rnd.last_trick
            rnd.play(r["seat"], r["action"])
            played = actual_play_after(rnd, r["seat"], prev_last)
            assert action_key(played) == action_key(r.get("engine_play", r["action"]))
            prefix.append({"seat": r["seat"], "cards": played})
        assert rnd.phase == "round_end"
        game = Game(random.Random(0))
        game.round, game.banker = rnd, rnd.banker
        result = game.finish_round()
        for r in recs:
            out = r["outcome"]
            assert out["attacker_points"] == result.attacker_points == rnd.attacker_points
            assert out["winner_team"] == result.winner_team
            assert out["level_change"] == result.level_change
            assert out["kitty_bonus"] == result.kitty_points
            assert out["signed_level_utility"] == rebuild.signed_level_utility(
                result.attacker_points, banker_seat=rnd.banker,
                perspective_seat=r["seat"])


# 2 -------------------------------------------------------------- determinism

def test_rerun_is_byte_identical(explore_run, tmp_path):
    again = _generate(tmp_path / "again", **EXPLORE)
    assert again["bytes"] == explore_run["bytes"]
    assert again["shards"] == explore_run["shards"]
    assert again["sidecars"] == explore_run["sidecars"]
    assert again["manifest_bytes"] == explore_run["manifest_bytes"]


# 3 ---------------------------------------------------------- width invariance

def test_worker_count_does_not_change_bytes(explore_run, tmp_path):
    wide = _generate(tmp_path / "w2", workers=2, **EXPLORE)
    assert wide["bytes"] == explore_run["bytes"]
    assert wide["shards"] == explore_run["shards"]
    assert wide["sidecars"] == explore_run["sidecars"]
    assert wide["manifest_bytes"] == explore_run["manifest_bytes"]
    runtime = json.loads((wide["out"] / "runtime.json").read_text())
    assert runtime["workers"] == 2 and runtime["clusters"]["generated"] == [0]


# 4 ------------------------------------------ allocation vs preference, exploration

def test_allocation_is_search_work_and_preference_is_the_target(explore_run):
    records = explore_run["records"]
    counts = explore_run["manifest"]["counts"]
    fired = added_total = searched_with_added = refined = beyond_listing = 0
    for r in records:
        alloc, pref = r["allocation"], r["preference"]
        k = len(r["ballot"])
        w = alloc["weights"]
        assert alloc["kind"] == trajectory.ALLOCATION_KIND == "search-work"
        assert "NOT a preference" in alloc["counter"]
        assert len(w) == k and all(x >= 0 for x in w)
        assert abs(sum(w) - 1.0) <= 1e-9
        assert len(alloc["selection_worlds"]) == len(alloc["report_worlds"]) == k
        played = alloc["played_index"]
        assert action_key(r["ballot"][played]) == action_key(r["action"])
        worlds = [a + b for a, b in zip(alloc["selection_worlds"], alloc["report_worlds"])]
        # preference: two distributions over the ballot, recomputable
        assert pref["kind"] == trajectory.PREFERENCE_KIND
        for key in ("softmax", "final"):
            assert len(pref[key]) == k and all(0 <= x <= 1 for x in pref[key])
            assert abs(sum(pref[key]) - 1.0) <= 1e-9
        assert pref["final"] == [1.0 if i == played else 0.0 for i in range(k)]
        assert pref["played_index"] == played
        if alloc["searched"]:
            assert alloc["total_worlds"] == sum(worlds) > 0
            assert w == [x / sum(worlds) for x in worlds]
            assert min(alloc["selection_worlds"]) == WORK["select_worlds"]
            assert alloc["work"]["complete"] is True
            values = r["action_values"]
            assert values["kind"] == trajectory.ACTION_VALUES_KIND
            assert len(values["means"]) == len(values["paired_se"]) == k
            assert all(m is not None for m in values["means"])
            fold = values["report"]
            if fold is not None and fold["worlds"]:
                finalists = {0, alloc["report_candidate_index"]}
                assert len(finalists) == 2
                assert {i for i, n in enumerate(alloc["report_worlds"]) if n} == finalists
                assert all(alloc["report_worlds"][i] == fold["worlds"] == WORK["report_worlds"]
                           for i in finalists)
                # the challenger's mean was refined by pooling the report gap
                c = alloc["report_candidate_index"]
                assert pref["refined_indices"] == [c]
                n_sel = alloc["selection_worlds"][c]
                d_sel = values["means"][c] - values["means"][0]
                pooled = (n_sel * d_sel + fold["worlds"] * fold["gap"]) / (n_sel + fold["worlds"])
                assert pref["means"][c] == pytest.approx(values["means"][0] + pooled)
                assert pref["means"][0] == values["means"][0]
                refined += 1
            else:
                assert not any(alloc["report_worlds"])
                assert pref["refined_indices"] == []
                assert pref["means"] == values["means"]
            if pref["tau"] is not None:
                finite = [s for s in pref["paired_se"][1:] if s is not None]
                assert pref["tau"] == max(_median(finite), trajectory.TAU_FLOOR)
                assert pref["softmax"] == pytest.approx(_softmax(pref["means"], pref["tau"]),
                                                        abs=1e-12)
            else:
                assert pref["softmax"] == [1.0 / k] * k
        else:
            assert alloc["reason"] in ("tractor_lock", "single_candidate")
            assert w == [1.0] and r["ballot"] == [r["action"]]
            assert r["action_values"] is None and alloc["total_worlds"] == 0
            assert pref["softmax"] == pref["final"] == [1.0] and pref["tau"] is None
        ex = r["exploration"]
        legal_keys = {tuple(a) for a in r["legal_actions"]}
        ballot_keys = {action_key(c) for c in r["ballot"]}
        if ex is None:
            assert "production_ballot" not in r
            continue
        fired += 1
        assert ex["rate"] == EXPLORE["explore_rate"]
        assert len(ex["added"]) <= EXPLORE["explore_k"]
        added_total += len(ex["added"])
        prod = r["production_ballot"]
        assert r["ballot"] == prod + ex["added"]      # appended after production's list
        prod_keys = {action_key(c) for c in prod}
        assert ex["pool_count"] is not None
        if r["legal_actions_count"] is not None:     # exact: every non-ballot legal action
            assert ex["pool_count"] == r["legal_actions_count"] - len(prod_keys)
        for a in ex["added"]:
            assert action_key(a) in ballot_keys and action_key(a) in legal_keys
            assert action_key(a) not in prod_keys
        if not ex["added"]:
            # nothing was left to add: the ballot already covered the legal set
            assert ex["pool_count"] == 0 and legal_keys <= prod_keys
        elif alloc["searched"]:
            searched_with_added += 1
            for i in range(len(prod), len(r["ballot"])):    # worlds like any other
                assert alloc["selection_worlds"][i] == alloc["selection_worlds"][0] > 0
        if not r["legal_actions_complete"]:
            # the listing is the enumerator's 256-prefix plus the force-included
            # ballot; a draw from the FULL set usually lands beyond that prefix
            prefix = {tuple(a) for a in r["legal_actions"][:256]}
            beyond_listing += sum(1 for a in ex["added"] if action_key(a) not in prefix)
    assert fired == counts["explore_fired"] > 0
    assert added_total == counts["explore_added"] > 0
    assert searched_with_added > 0 and refined > 0
    assert counts["explore_pool_skipped"] == 0
    assert beyond_listing > 0


# 5 ------------------------------------------------------------------ identity

def test_explore_rate_zero_is_production(plain_run):
    records = plain_run["records"]
    counts = plain_run["manifest"]["counts"]
    assert counts["explore_fired"] == counts["explore_added"] == 0
    assert all(r["exploration"] is None and "production_ballot" not in r
               for r in records)
    plain = make_bot(trajectory.DEFAULT_POLICY, seed=0)
    for r in records:
        rnd = rebuild.state_for_record(r)
        if r["allocation"]["reason"] == "tractor_lock":
            pick = plain.canonical_lead(rnd, r["seat"])
            dec = decompose(pick, rnd.ordering)
            assert sorted(pick) == sorted(r["action"])
            assert len(dec.components) == 1 and dec.components[0].pair_len >= 2
        else:
            assert [list(c) for c in plain._candidates(rnd, r["seat"])] == r["ballot"]
    # the chosen actions are the plain bots' choices at the same seeds
    for (cluster, mirror), recs in _by_round(records).items():
        recs = _plays(recs)
        seed = SEED0 + cluster
        bots = []
        for s in trajectory.mirror_seat_seeds(seed, mirror):
            bot = make_bot(trajectory.DEFAULT_POLICY, seed=s)
            bot.N_DETERMINIZATIONS = WORK["select_worlds"]
            bot.REPORT_FOLD_WORLDS = WORK["report_worlds"]
            bots.append(bot)
        log = play_round(Game(random.Random(seed)), bots, record=True)
        assert [(s, sorted(c)) for s, c in log.history] == [
            (r["seat"], sorted(r.get("engine_play", r["action"]))) for r in recs]
        assert log.attacker_points == recs[0]["outcome"]["attacker_points"]
        assert log.winner_team == recs[0]["outcome"]["winner_team"]
        assert log.level_change == recs[0]["outcome"]["level_change"]


# 6 ---------------------------------------------------------- shard manifest

def test_manifest_lists_shards_with_matching_hashes(clean4):
    out = clean4["out"]
    manifest = json.loads((out / "manifest.json").read_text())
    assert manifest["schema"] == trajectory.MANIFEST_SCHEMA
    assert manifest["clusters"] == 2 and manifest["rounds"] == 4
    assert [s["cluster"] for s in manifest["shards"]] == [0, 1]
    total = 0
    for shard in manifest["shards"]:
        path = out / shard["path"]
        assert shard["path"] == f"shards/cluster-{shard['cluster']:06d}.jsonl"
        assert shard["seed"] == SEED0 + shard["cluster"]
        assert shard["sha256"] == sha256_file(path)
        assert shard["bytes"] == path.stat().st_size
        assert shard["records"] == len(path.read_bytes().splitlines())
        assert (path.stat().st_mode & 0o777) == 0o444      # published read-only
        sidecar = json.loads((out / shard["sidecar"]).read_text())
        assert shard["sidecar_sha256"] == sha256_file(out / shard["sidecar"])
        assert sidecar["schema"] == trajectory.SHARD_SCHEMA
        assert sidecar["run_id"] == manifest["run_id"]
        assert sidecar["sha256"] == shard["sha256"] and sidecar["records"] == shard["records"]
        assert sidecar["counts"]["rounds"] == 2
        assert trajectory.verify_shard(out, manifest["config"], shard["cluster"],
                                       shard["seed"])[1] == "ok"
        total += shard["records"]
    assert manifest["counts"]["records"] == total == len(clean4["records"])
    merged = manifest["merged"]
    assert merged["path"] == "trajectory.jsonl"
    assert merged["sha256"] == sha256_file(out / "trajectory.jsonl")
    assert merged["records"] == total
    assert merged["bytes"] == (out / "trajectory.jsonl").stat().st_size
    assert clean4["bytes"] == b"".join(clean4["shards"][c] for c in (0, 1))
    assert len(manifest["identity"]["git_sha"]) == 40
    cfg = manifest["config"]
    assert cfg["policy"] == "mc-s0-report-lcb" and cfg["policy_class"] == "MCS0ReportLCB"
    assert cfg["work"]["registered"] == {"n_determinizations": 30,
                                         "report_fold_worlds": 300,
                                         "report_rule": "lcb"}
    assert cfg["work"]["effective"] == {"n_determinizations": 2,
                                        "report_fold_worlds": 30,
                                        "report_rule": "lcb"}
    assert cfg["work"]["production"] is False
    assert manifest["work_realized"]["rollouts"] > 0
    run = json.loads((out / "run.json").read_text())
    assert run["run_id"] == manifest["run_id"] == trajectory.build_config(
        seed0=SEED0, **WORK, **PLAIN)["run_id"]
    assert all(r["source_ref"].startswith(manifest["run_id"] + ":")
               for r in clean4["records"])
    runtime = json.loads((out / "runtime.json").read_text())
    assert runtime["clusters"] == {"requested": 2, "reused": [], "generated": [0, 1],
                                   "failed": []}
    assert runtime["peak_rss_bytes"]["self"] > 0
    assert "wall_secs" not in manifest and "started" not in manifest    # deterministic


# 7 ------------------------------------------------------------ bury records

def test_bury_records_when_the_bury_path_exposes_a_record(tmp_path):
    run = _generate(tmp_path / "bury", policy="mc-s0-report-lcb-structured-bury",
                    **PLAIN)
    counts = run["manifest"]["counts"]
    buries = [r for r in run["records"] if r["decision_kind"] == "bury"]
    assert len(buries) == counts["bury_records"] == ROUNDS
    assert counts["decisions"] == len(run["records"]) - len(buries)
    for r in buries:
        validate_record(r)
        assert r["policy"] == "mc-s0-report-lcb-structured-bury"
        assert r["source_ref"].endswith(f":{r['seat']}:bury")
        assert r["seat"] == r["setup"]["banker"] and r["role"] == "banker-team"
        assert r["ply"] is None and r["plays_prefix"] == []
        assert r["legal_actions"] is None and r["legal_actions_count"] > 1
        assert sorted(r["action"]) == r["setup"]["buried"]
        assert any(action_key(c) == action_key(r["action"]) for c in r["ballot"])
        k = len(r["ballot"])
        assert len(r["allocation"]["weights"]) == k == len(r["action_values"]["means"])
        assert abs(sum(r["allocation"]["weights"]) - 1.0) <= 1e-9
        pref = r["preference"]
        assert pref["tau"] is None and pref["softmax"] == [1.0 / k] * k   # means, no SEs
        assert sum(pref["final"]) == 1.0 and pref["final"][pref["played_index"]] == 1.0
        rnd = rebuild.state_for_record(r)
        assert rnd.phase == "bury" and rnd.turn == r["seat"]
        rnd.bury(r["seat"], r["action"])
        assert rnd.phase == "play"
    # a bury record precedes its seat's plays in the shard order
    for (_, _), recs in _by_round(run["records"]).items():
        kinds = [(r["seat"], r["decision_kind"]) for r in recs]
        banker = recs[0]["setup"]["banker"]
        assert all(k != (banker, "play") for k in kinds[:kinds.index((banker, "bury"))])


# W1 ---------------------------------- preference differs where allocation cannot

def _codex_case(*, played, gap):
    """Codex's witness: K=4, N=30 selection worlds, R=300 report worlds,
    challenger = candidate 2; only the report outcome differs."""
    return {
        "candidates": [["SA"], ["SK"], ["S2"], ["S3"]],
        "n_by_candidate": [30, 30, 30, 30],
        "means": [10.0, 5.0, 12.0, 3.0],
        "paired_se": [0.0, 4.0, 4.0, 4.0],
        "eligible_indices": [0, 1, 2, 3],
        "raw_winner_index": 2,
        "report_candidate_index": 2,
        "report_fold": {"gap": gap, "se": 2.0, "worlds": 300, "complete": True},
        "played_index": played,
        "played": [["SA"], ["SK"], ["S2"], ["S3"]][played],
        "reason": "report_lcb_override" if played else "report_lcb_below_min_gain",
        "work": {"complete": True},
    }


def test_preference_differs_where_allocation_cannot():
    loss = _codex_case(played=0, gap=-9.0)
    win = _codex_case(played=2, gap=+9.0)
    ballot = loss["candidates"]
    alloc_loss = trajectory.allocation_from_record(loss, ballot)
    alloc_win = trajectory.allocation_from_record(win, ballot)
    expected = [330 / 720, 30 / 720, 330 / 720, 30 / 720]
    assert alloc_loss["weights"] == alloc_win["weights"] == pytest.approx(expected)
    assert [round(x, 4) for x in alloc_win["weights"]] == [0.4583, 0.0417, 0.4583, 0.0417]
    pref_loss = trajectory.preference_from_record(loss)
    pref_win = trajectory.preference_from_record(win)
    for pref in (pref_loss, pref_win):
        assert abs(sum(pref["softmax"]) - 1.0) <= 1e-9
        assert abs(sum(pref["final"]) - 1.0) <= 1e-9
        assert pref["refined_indices"] == [2]
        # recomputable from the stored inputs
        assert pref["softmax"] == pytest.approx(_softmax(pref["means"], pref["tau"]))
    assert pref_loss["softmax"] != pref_win["softmax"]
    assert pref_loss["final"] == [1.0, 0.0, 0.0, 0.0]
    assert pref_win["final"] == [0.0, 0.0, 1.0, 0.0]
    # the refinement: pooled gap over 30 + 300 shared worlds, anchored on candidate 0
    assert pref_loss["means"][2] == pytest.approx(10.0 + (30 * 2.0 + 300 * -9.0) / 330)
    assert pref_win["means"][2] == pytest.approx(10.0 + (30 * 2.0 + 300 * 9.0) / 330)
    assert pref_loss["means"][:2] == pref_win["means"][:2] == [10.0, 5.0]
    se_pooled = math.sqrt((30 * 4.0) ** 2 + (300 * 2.0) ** 2) / 330
    assert pref_win["paired_se"][2] == pytest.approx(se_pooled)
    assert pref_win["tau"] == 4.0                    # median of (4.0, 1.85, 4.0)
    assert pref_loss["softmax"][0] > pref_loss["softmax"][2]
    assert pref_win["softmax"][2] > pref_win["softmax"][0]
    # no report fold: the selection-stage means are used as recorded
    bare = {k: v for k, v in win.items() if k != "report_fold"}
    plain = trajectory.preference_from_record(bare)
    assert plain["refined_indices"] == [] and plain["means"] == [10.0, 5.0, 12.0, 3.0]
    assert plain["softmax"] == pytest.approx(_softmax([10.0, 5.0, 12.0, 3.0], 4.0))
    # edge rules: no finite SE -> uniform; zero-world means -> the decision
    uniform = trajectory.preference_from_evidence([1.0, 2.0], [0.0, math.inf], 1)
    assert uniform["tau"] is None and uniform["softmax"] == [0.5, 0.5]
    none = trajectory.preference_from_evidence([-math.inf] * 2, [0.0, 4.0], 0)
    assert none["softmax"] == none["final"] == [1.0, 0.0]


# W2 ------------------------------------- exploration pool is the FULL legal set

class _LastSlotRng:
    """A stand-in stream whose ``randrange`` always returns 0: reservoir
    slot 0 ends up holding the LAST enumerated action."""

    def randrange(self, n):
        return 0


def test_exploration_pool_is_the_full_legal_set(explore_run):
    capped = [r for r in explore_run["records"]
              if not r["legal_actions_complete"] and r["ply"] % 4 == 0]
    assert capped, "the fixture holds no capped lead state"
    r = max(capped, key=lambda r: r["legal_actions_count"])
    assert r["legal_actions_count"] > 256
    rnd = rebuild.state_for_record(r)
    ballot = r.get("production_ballot", r["ballot"])
    listing = {tuple(a) for a in r["legal_actions"]}
    prefix = {tuple(a) for a in r["legal_actions"][:256]}
    # the deterministic witness: the last enumerated action is reachable
    sample, pool = trajectory.sample_off_ballot(rnd, r["seat"], 2, _LastSlotRng(), ballot)
    assert pool == r["legal_actions_count"] - len(ballot)
    last = legal.enumerate_legal(rnd, r["seat"], cap=None).actions[-1]
    assert tuple(sample[-1]) == tuple(last)
    assert tuple(last) not in prefix and tuple(last) not in listing   # beyond the cap
    assert legal.is_legal(rnd, r["seat"], last)
    assert legal.engine_accepts(rnd, r["seat"], last)
    # the old prefix-only draw (random.sample over the 256 listing) could never
    # return it; the reservoir draw over the full set does, for real seeds too
    outside = 0
    for seed in range(5):
        drawn, pool_again = trajectory.sample_off_ballot(
            rnd, r["seat"], 2, random.Random(seed), ballot)
        assert pool_again == pool and len(drawn) == 2
        for a in drawn:
            assert legal.is_legal(rnd, r["seat"], a)
            assert action_key(a) not in {action_key(c) for c in ballot}
            outside += tuple(a) not in prefix
    assert outside > 0


# W3 ------------------------------ worker failure keeps shards; resume completes

@pytest.mark.parametrize("split_tail", [False, True])
def test_worker_failure_keeps_shards_and_resume_completes_identically(
        clean4, tmp_path, monkeypatch, split_tail):
    out = tmp_path / "interrupted"
    monkeypatch.setenv(trajectory.FAIL_CLUSTERS_ENV, "1")
    with pytest.raises(trajectory.TrajectoryError,
                       match="cluster 1: TrajectoryError: injected"):
        trajectory.generate(rounds=4, seed0=SEED0, out_dir=out, workers=2, merge=True,
                            seed_windows=_seed_windows(out), split_tail_mirrors=split_tail,
                            **WORK, **PLAIN)
    # the cluster that finished is published and verifies; the failed one is absent
    config = trajectory.build_config(seed0=SEED0, **WORK, **PLAIN)
    assert trajectory.verify_shard(out, config, 0, SEED0)[1] == "ok"
    assert trajectory.verify_shard(out, config, 1, SEED0 + 1)[1] == "missing"
    assert not (out / "manifest.json").exists()
    assert not (out / "trajectory.jsonl").exists()
    runtime = json.loads((out / "runtime.json").read_text())
    assert runtime["clusters"]["generated"] == [0]
    assert runtime["clusters"]["failed"][0][0] == 1
    assert (out / "shards" / "cluster-000000.jsonl").read_bytes() == clean4["shards"][0]
    # resume: cluster 0 reused, cluster 1 regenerated; bytes as the clean run
    monkeypatch.delenv(trajectory.FAIL_CLUSTERS_ENV)
    resumed = _generate(out, rounds=4, resume=True, workers=2, split_tail_mirrors=split_tail, **PLAIN)
    runtime = json.loads((out / "runtime.json").read_text())
    assert runtime["resume"] is True
    assert runtime["clusters"] == {"requested": 2, "reused": [0], "generated": [1],
                                   "failed": []}
    assert ("worker_wall_secs" in runtime["per_cluster"]["1"]) == split_tail
    assert resumed["shards"] == clean4["shards"]
    assert resumed["sidecars"] == clean4["sidecars"]
    assert resumed["bytes"] == clean4["bytes"]
    assert resumed["manifest_bytes"] == clean4["manifest_bytes"]


# W4 ------------------------------------------- resume refuses a different run

def test_resume_refuses_a_different_run(clean4, tmp_path):
    out = tmp_path / "copy"
    shutil.copytree(clean4["out"], out)
    with pytest.raises(trajectory.TrajectoryError, match="resume refused"):
        _generate(out, rounds=4, resume=True, seed0=SEED0 + 1, **PLAIN)
    with pytest.raises(trajectory.TrajectoryError, match="resume refused"):
        _generate(out, rounds=4, resume=True, **EXPLORE)
    with pytest.raises(trajectory.TrajectoryError, match="already holds run"):
        _generate(out, rounds=4, resume=False, **PLAIN)
    # nothing was touched
    assert _read_dir(out)["manifest_bytes"] == clean4["manifest_bytes"]


def test_resume_refuses_transitive_source_drift(clean4, tmp_path, monkeypatch):
    out = tmp_path / "source-drift"
    shutil.copytree(clean4["out"], out)
    original_digest = trajectory._source_tree_digest
    monkeypatch.setattr(
        trajectory, "_source_tree_digest",
        lambda root: hashlib.sha256(
            (original_digest(root) + ":changed-transitive-source").encode()
        ).hexdigest(),
    )
    with pytest.raises(trajectory.TrajectoryError,
                       match="source_tree_sha256"):
        _generate(out, rounds=4, resume=True, **PLAIN)
    # Admission fails before any completed artifact is touched.
    assert _read_dir(out)["manifest_bytes"] == clean4["manifest_bytes"]
    assert _read_dir(out)["bytes"] == clean4["bytes"]


# W5 ------------------------------------ a corrupted shard is regenerated on resume

def test_corrupted_shard_is_regenerated_on_resume(clean4, tmp_path):
    out = tmp_path / "corrupt"
    shutil.copytree(clean4["out"], out)
    shard = out / "shards" / "cluster-000000.jsonl"
    os.chmod(shard, 0o644)
    data = bytearray(shard.read_bytes())
    data[100] ^= 0x01                                   # flip one bit
    shard.write_bytes(bytes(data))
    config = trajectory.build_config(seed0=SEED0, **WORK, **PLAIN)
    assert trajectory.verify_shard(out, config, 0, SEED0)[1] == "sha256"
    assert trajectory.verify_shard(out, config, 1, SEED0 + 1)[1] == "ok"
    resumed = _generate(out, rounds=4, resume=True, **PLAIN)
    runtime = json.loads((out / "runtime.json").read_text())
    assert runtime["clusters"] == {"requested": 2, "reused": [1], "generated": [0],
                                   "failed": []}
    assert (shard.stat().st_mode & 0o777) == 0o444
    assert resumed["shards"] == clean4["shards"]
    assert resumed["manifest_bytes"] == clean4["manifest_bytes"]
    assert resumed["bytes"] == clean4["bytes"]


# W6 --------------------------- the parent drops published results (#208)

def test_parent_does_not_retain_published_results(retention_run):
    live = retention_run["live"]
    manifest = retention_run["manifest"]
    assert manifest["clusters"] == 6 and len(live) == 6
    assert retention_run["runtime"]["workers"] == 2
    assert retention_run["runtime"]["clusters"]["generated"] == list(range(6))
    # at every publish the parent holds at most the in-flight window of
    # results (the one being published + those completed but not yet
    # consumed), never every cluster published so far
    window = trajectory.INFLIGHT_PER_WORKER * 2
    assert max(n for _, n in live) <= window < 6
    assert live[-1][1] <= 2                       # nothing accumulated by the end
    assert len(trajectory.LIVE_RESULTS) == 0      # and nothing outlives the pool
    # the bounded window changes scheduling only: bytes as on one worker
    assert retention_run["w2"]["shards"] == retention_run["w1"]["shards"]
    assert retention_run["w2"]["sidecars"] == retention_run["w1"]["sidecars"]
    assert retention_run["w2"]["manifest_bytes"] == retention_run["w1"]["manifest_bytes"]


def test_split_tail_keeps_cluster_shards_and_only_splits_the_final_wave(retention_run, tmp_path):
    out = tmp_path / "split"
    trajectory.generate(out_dir=out, workers=2, split_tail_mirrors=True, merge=False,
                        seed_windows=_seed_windows(out), **RETENTION)
    split = _read_dir(out)
    for key in ("shards", "sidecars", "manifest_bytes"):
        assert split[key] == retention_run["w2"][key]
    timing = json.loads((out / "runtime.json").read_text())["per_cluster"]
    assert {c for c, t in timing.items() if "worker_wall_secs" in t} == {"4", "5"}
    for c in ("4", "5"):
        assert timing[c]["worker_wall_secs"] >= sum(timing[c]["round_wall_secs"]) - 0.001


def test_per_cluster_wall_secs_is_the_clusters_own_duration(retention_run):
    per_cluster = retention_run["runtime"]["per_cluster"]
    assert sorted(per_cluster) == [str(c) for c in range(6)]
    finished = {}
    for c, t in per_cluster.items():
        # the task's own clock: both rounds plus the task's few ms of
        # overhead -- not the time since the pool started
        rounds = sum(t["round_wall_secs"])
        assert len(t["round_wall_secs"]) == 2 and rounds > 0
        # (each value is rounded to 4 decimals on its own, hence the slack)
        assert -1e-3 <= t["wall_secs"] - rounds < 0.25, (c, t)
        assert t["finished_at"] - t["started_at"] == pytest.approx(t["wall_secs"], abs=0.05)
        finished[int(c)] = t["finished_at"]
    # two workers: the sixth cluster cannot start before four others finished
    assert per_cluster["5"]["started_at"] >= sorted(finished.values())[3]
    total = retention_run["runtime"]["wall_secs"]
    assert max(t["wall_secs"] for t in per_cluster.values()) < total


# ------------------------------------------------------------ fail closed

def test_refuses_unsupported_configurations(tmp_path):
    with pytest.raises(trajectory.TrajectoryError):
        trajectory.build_config(seed0=1, select_worlds=2, report_worlds=10)  # LCB < 30
    with pytest.raises(trajectory.TrajectoryError):
        trajectory.build_config(seed0=1, policy="smart")             # no ballot
    with pytest.raises(trajectory.TrajectoryError):
        trajectory.build_config(seed0=1, explore_rate=1.5)
    config = trajectory.build_config(seed0=1, **WORK)
    with pytest.raises(trajectory.TrajectoryError):
        trajectory.run_clusters(config, rounds=3, seed0=1, out_dir=tmp_path)   # odd
    with pytest.raises(trajectory.TrajectoryError):
        trajectory.run_clusters(config, rounds=2, seed0=1, out_dir=tmp_path, workers=0)


def _schema_base():
    return {
        "source": "trajectory", "source_ref": "r:0:0:1:1", "policy": "p",
        "round_seed": 7, "deck": None,
        "setup": {"trump_rank": "2", "banker": 0, "declarations": [],
                  "declaration": None, "trump_suit": "S", "trump_is_nt": False,
                  "buried": None},
        "plays_prefix": [{"seat": 0, "cards": ["SA"]}], "seat": 1, "ply": 1,
        "trick": 0, "role": "attacker-team",
        "legal_actions": [["S3"], ["S4"]], "legal_actions_complete": True,
        "legal_actions_count": 2, "ballot": [["S3"], ["S4"]],
        "allocation": None, "action_values": None, "action": ["S4"],
        "outcome": None, "hidden_hands": None,
    }


def test_schema_exploration_and_preference_fields():
    base = _schema_base()
    ex = {"rate": 0.1, "added": [["S4"]], "pool_count": 1}
    ok = finalize_record({**base, "exploration": ex})
    assert ok["exploration"] == ex
    assert finalize_record({**base, "exploration": None})["exploration"] is None
    assert "exploration" not in finalize_record(base)
    for bad in ({"rate": 1.5, "added": [], "pool_count": 0}, {"rate": 0.1, "added": []},
                {"rate": 0.1, "added": [["S9"]], "pool_count": 1},
                {"rate": 0.1, "added": "S4", "pool_count": 1},
                {"rate": 0.1, "added": [], "pool_count": -1}):
        with pytest.raises(SchemaError):
            finalize_record({**base, "exploration": bad})
    pref = {"kind": "trajectory-preference-v1", "softmax": [0.25, 0.75],
            "final": [0.0, 1.0], "tau": 1.5, "means": [1.0, 2.0],
            "paired_se": [0.0, 1.5], "refined_indices": [], "played_index": 1}
    assert finalize_record({**base, "preference": pref})["preference"] == pref
    assert finalize_record({**base, "preference": None})["preference"] is None
    for bad in ({**pref, "softmax": [0.5, 0.6]}, {**pref, "final": [1.0]},
                {**pref, "softmax": [1.5, -0.5]}, "nope"):
        with pytest.raises(SchemaError):
            finalize_record({**base, "preference": bad})


def test_schema_widening_field():
    base = _schema_base()
    wd = {"variants": ["union"], "added": [["S4"]]}
    assert finalize_record({**base, "widening": wd})["widening"] == wd
    assert finalize_record({**base, "widening": None})["widening"] is None
    assert "widening" not in finalize_record(base)          # sources that do not widen
    empty = {"variants": ["points"], "added": []}
    assert finalize_record({**base, "widening": empty})["widening"] == empty
    for bad in ({"variants": [], "added": []}, {"variants": ["union"]},
                {"variants": ["union"], "added": [["S9"]]},        # not on the ballot
                {"variants": "union", "added": []}, {"variants": ["union"], "added": "S4"},
                {"variants": [""], "added": []},
                {"variants": ["union"], "added": [], "extra": 1}, "nope"):
        with pytest.raises(SchemaError):
            finalize_record({**base, "widening": bad})


# K1 ------------------------------------ no --knob / --widen: bytes as today

def test_no_knobs_and_no_widen_is_byte_identical(plain_run, tmp_path):
    neutral = _generate(tmp_path / "neutral", knobs=[], widen=[], round_mix="first", **PLAIN)
    assert neutral["manifest"]["run_id"] == plain_run["manifest"]["run_id"] == PLAIN_RUN_ID
    assert neutral["bytes"] == plain_run["bytes"]
    assert neutral["shards"] == plain_run["shards"]
    assert neutral["sidecars"] == plain_run["sidecars"]
    assert neutral["manifest_bytes"] == plain_run["manifest_bytes"]
    for spec in ({}, {"knobs": None}, {"knobs": []}, {"knobs": {}}, {"widen": None},
                 {"widen": []}, {"knobs": [], "widen": []}, {"round_mix": "first"},
                 {"knobs": [], "widen": [], "round_mix": "first"}):
        cfg = trajectory.build_config(seed0=SEED0, **WORK, **PLAIN, **spec)
        assert cfg["run_id"] == PLAIN_RUN_ID
        assert cfg["knobs"] == {} and cfg["widen"] == [] and cfg["round_mix"] == "first"
        assert cfg["trajectory_class"] == "Trajectory_MCS0ReportLCB"
    cfg = plain_run["manifest"]["config"]
    assert cfg["knobs"] == {} and cfg["widen"] == [] and cfg["round_mix"] == "first"
    assert all("widening" not in r and "production_ballot" not in r
               for r in plain_run["records"])
    # Anchored: both arms above come from the same code, so a serialization
    # drift they share would pass.  The digests committed under
    # tests/fixtures/ were produced by the code as committed (recipe in the
    # file); a DELIBERATE record/sidecar format change must regenerate that
    # file in the same commit.  The exact shard/sidecar digests are enforced
    # on the platform that produced them; the float-free structural digests
    # (keys, ints, strings, card lists) everywhere -- see ``_structural``.
    fixture = json.loads(FIXTURE.read_text())
    assert fixture["config"] == FIXTURE_CONFIG
    same_platform = fixture["platform"] == {"system": platform.system(),
                                            "machine": platform.machine()}
    for run in (neutral, plain_run):
        got = fixture_digests(run)
        assert got["run_id"] == fixture["run_id"] == PLAIN_RUN_ID
        assert got["structural"] == fixture["structural"]
        assert got["shard"]["records"] == fixture["shard"]["records"]
        assert got["shard"]["path"] == fixture["shard"]["path"]
        if same_platform:
            assert got["shard"] == fixture["shard"]
            assert got["sidecar"] == fixture["sidecar"]


# K9 --------------------- resume refuses a different sampling environment

def test_identity_binds_the_sampling_environment(plain_run, tmp_path):
    run_json = json.loads((plain_run["out"] / "run.json").read_text())
    env = run_json["identity"]["env"]
    assert "env" in trajectory.CODE_IDENTITY_KEYS
    assert set(env["raw"]) == set(trajectory.ENV_IDENTITY_KEYS)
    for name in trajectory.ENV_IDENTITY_KEYS:          # as given, null when unset
        assert env["raw"][name] == os.environ.get(name)
    assert env["raw"]["SHENGJI_REQUIRE_VOIDS"] == "1"
    assert env["resolved"] == {
        "weighted_splits": bool(mcbot.WEIGHTED_SPLITS),
        "uniform_deal": bool(mcbot.UNIFORM_DEAL),
        "physical_fills": bool(mcbot.PHYSICAL_FILLS),
        "fast_engine": run_json["identity"]["fast_engine"],
        "require_voids": True,
    }
    assert trajectory._env_drift(None, env) == sorted(env["raw"]) + sorted(env["resolved"])
    assert trajectory._env_drift(env, env) == []
    # a store generated under one sampling environment refuses --resume under
    # another.  The switches are read when mcbot is imported, so the resume
    # runs in a fresh interpreter through the command line.
    out = tmp_path / "env"
    shutil.copytree(plain_run["out"], out)
    cli = [sys.executable, "-P", "-B", str(SERVER / "scripts" / "trajectory.py"),
           "--rounds", str(ROUNDS), "--seed", str(SEED0), "--out", str(out),
           "--select-worlds", str(WORK["select_worlds"]),
           "--report-worlds", str(WORK["report_worlds"]),
           "--explore-rate", "0", "--explore-k", "2", "--merge", "--resume"]
    base_env = {**os.environ, "PYTHONPATH": str(SERVER), "PYTHONDONTWRITEBYTECODE": "1"}
    # control: the same environment (and options) resumes and reuses the shard
    ok = subprocess.run(cli, env=base_env, capture_output=True, text=True)
    assert ok.returncode == 0, ok.stderr
    assert json.loads((out / "runtime.json").read_text())["clusters"]["reused"] == [0]
    for name in ("SHENGJI_WEIGHTED_SPLITS", "SHENGJI_UNIFORM_DEAL", "SHENGJI_PHYSICAL_FILLS"):
        other = dict(base_env)
        if other.get(name):
            other.pop(name)
        else:
            other[name] = "1"
        bad = subprocess.run(cli, env=other, capture_output=True, text=True)
        assert bad.returncode == 2, (name, bad.stderr)
        assert "resume refused" in bad.stderr and name in bad.stderr, (name, bad.stderr)
    # nothing was touched
    assert _read_dir(out)["shards"] == plain_run["shards"]
    assert _read_dir(out)["manifest_bytes"] == plain_run["manifest_bytes"]


# K2 ----------------------------------------------- refusals before any round

def test_knob_and_widen_refusals_happen_before_any_round(tmp_path, capsys):
    def refuses(match, **kw):
        with pytest.raises(trajectory.TrajectoryError, match=match):
            trajectory.build_config(seed0=1, **WORK, **kw)

    assert set(trajectory.KNOB_WHITELIST) == set(WHITELIST)
    assert set(trajectory.KNOB_CAP_NAMES) < set(WHITELIST)
    # everything outside the candidate-generator whitelist refuses BY NAME
    for name in NOT_KNOBS:
        refuses(f"knob {name}: not on the candidate-generator whitelist",
                knobs=[f"{name}=1"])
    refuses("search work is not a policy knob", knobs=["N_DETERMINIZATIONS=5"])
    refuses("search work is not a policy knob", knobs=["REPORT_FOLD_WORLDS=30"])
    refuses("not a public attribute name", knobs=["_rng=1"])
    refuses("expected NAME=VALUE", knobs=["LEAD_MAX_CANDIDATES"])
    refuses("given more than once", knobs=["LEAD_MAX_CANDIDATES=64",
                                           "LEAD_MAX_CANDIDATES=32"])
    # values are coerced to the attribute's own type ...
    refuses("not a bool", knobs=["V3_LEAD_SINGLES=maybe"])
    refuses("not an int", knobs=["LEAD_MAX_CANDIDATES=1.5"])
    # ... and bounded: a candidate cap is an int >= 1 (0 would crash at
    # candidates[0] on the first decision), and retaining every lead pair
    # needs the slots MCBot's guarantee assumes
    for name in trajectory.KNOB_CAP_NAMES:
        refuses("candidate cap must be >= 1", knobs=[f"{name}=0"])
        refuses("candidate cap must be >= 1", knobs=[f"{name}=-3"])
    refuses("RETAIN_ALL_LEAD_PAIRS needs LEAD_MAX_CANDIDATES >= 13",
            knobs=["RETAIN_ALL_LEAD_PAIRS=1", "LEAD_MAX_CANDIDATES=8"])
    for ok in (["RETAIN_ALL_LEAD_PAIRS=1"], ["LEAD_MAX_CANDIDATES=8"],
               ["RETAIN_ALL_LEAD_PAIRS=1", "LEAD_MAX_CANDIDATES=13"]):
        assert trajectory.build_config(seed0=1, **WORK, knobs=ok)["knobs"]
    refuses("unknown widen variant", widen=["nope"])
    refuses("unknown widen variant", widen=["production"])
    # every whitelisted knob is accepted, in any spelling of its value
    cfg = trajectory.build_config(seed0=1, **WORK,
                                  knobs=[f"{n}={v}" for n, v in WHITELIST.items()])
    assert cfg["knobs"] == dict(sorted(WHITELIST.items()))
    spelled = trajectory.build_config(seed0=1, **WORK, knobs=[
        "V3_LEAD_SINGLES=true", "LEAD_MAX_CANDIDATES= 64 ", "TRACTOR_LOCK=0"])
    assert spelled["knobs"] == {"LEAD_MAX_CANDIDATES": 64, "TRACTOR_LOCK": False,
                                "V3_LEAD_SINGLES": True}
    assert spelled["knobs"] == trajectory.build_config(seed0=1, **WORK, knobs={
        "TRACTOR_LOCK": 0, "V3_LEAD_SINGLES": 1, "LEAD_MAX_CANDIDATES": 64})["knobs"]
    # the coercion rules themselves (no whitelisted knob is a float/str/None)
    assert trajectory._coerce_knob("X", 1.5, "2") == 2.0
    assert trajectory._coerce_knob("X", "lcb", "mean") == "mean"
    for current, raw in ((1.5, "nan"), (1.5, "abc"), (None, "3"), ("lcb", 3),
                         (5, True), (True, "yes")):
        with pytest.raises(trajectory.TrajectoryError):
            trajectory._coerce_knob("X", current, raw)
    assert trajectory.parse_widen(["union", "wide", "union"]) == ["union", "wide"]
    assert trajectory.widen_extensions(["union"]) == ballot_capture.UNION_OF
    # the command line refuses the same way, before touching the out dir
    out = tmp_path / "never"
    base = ["--rounds", "2", "--seed", "1", "--out", str(out),
            "--select-worlds", "2", "--report-worlds", "30"]
    for extra in (["--knob", "MARGIN=2"], ["--knob", "EXTRA_SELECTION_WORK=1"],
                  ["--knob", "LEAD_MAX_CANDIDATES=0"], ["--knob", "N_DETERMINIZATIONS=5"],
                  ["--knob", "V3_LEAD_SINGLES=1", "--knob", "V3_LEAD_SINGLES=0"],
                  ["--widen", "nope"]):
        assert trajectory.main([*base, *extra]) == 2
        assert "REFUSING: " in capsys.readouterr().err
    assert not out.exists()


# K3 ----------------- knobs widen the search; production_ballot stays production

def _independent_knobs_bot(overrides, seed=0):
    """The overridden class rebuilt from scratch, without the generator."""
    bot = make_bot(trajectory.DEFAULT_POLICY, seed=seed)
    bot.__class__ = type("IndependentKnobs", (type(bot),), dict(overrides))
    return bot


def test_knobs_widen_the_search_ballot_and_keep_production_ballot(knobs_run, plain_run):
    records = knobs_run["records"]
    manifest = knobs_run["manifest"]
    assert manifest["run_id"] != plain_run["manifest"]["run_id"]
    assert manifest["config"]["knobs"] == KNOB_VALUES
    assert manifest["config"]["policy_class"] == "MCS0ReportLCB"
    assert manifest["config"]["trajectory_class"] == "Trajectory_Knobs_MCS0ReportLCB"
    assert manifest["counts"]["explore_fired"] == 0
    production = make_bot(trajectory.DEFAULT_POLICY, seed=0)
    knobbed = _independent_knobs_bot(KNOB_VALUES)
    widened = 0
    for r in records:
        validate_record(r)
        assert r["policy"] == trajectory.DEFAULT_POLICY   # make_bot(policy) builds production
        assert "widening" not in r
        rnd = rebuild.state_for_record(r)
        if r["allocation"]["reason"] == "tractor_lock":
            assert "production_ballot" not in r
            continue
        prod = r["production_ballot"]                      # on EVERY decision with a ballot
        # production's list, computed independently from the base class ...
        assert prod == [list(c) for c in production._candidates(rnd, r["seat"])]
        # ... and the searched ballot is the overridden class's list
        assert r["ballot"] == [list(c) for c in knobbed._candidates(rnd, r["seat"])]
        assert r["ballot"][:len(prod)] == prod             # production first, then the widening
        assert {action_key(c) for c in prod} <= {action_key(c) for c in r["ballot"]}
        k = len(r["ballot"])
        pref, alloc = r["preference"], r["allocation"]
        for key in ("softmax", "final"):
            assert len(pref[key]) == k and abs(sum(pref[key]) - 1.0) <= 1e-9
        assert len(alloc["weights"]) == len(alloc["selection_worlds"]) == k
        assert action_key(r["ballot"][alloc["played_index"]]) == action_key(r["action"])
        if alloc["searched"]:
            assert alloc["selection_worlds"] == [WORK["select_worlds"]] * k
            assert len(r["action_values"]["means"]) == k
        if k > len(prod):
            widened += 1
            assert r["ply"] % 4 == 0        # these overrides only touch LEAD ballots
    assert widened > 0


# K4 --------------------------------- manifest / run.json stamp the identity

def test_manifest_and_run_json_stamp_knobs_and_widen(knobs_run, widen_run, plain_run):
    for run, knobs, widen in ((knobs_run, KNOB_VALUES, []), (widen_run, {}, WIDEN),
                              (plain_run, {}, [])):
        manifest = run["manifest"]
        run_json = json.loads((run["out"] / "run.json").read_text())
        for cfg in (manifest["config"], run_json["config"]):
            assert cfg["knobs"] == knobs and cfg["widen"] == widen
        expected = trajectory.build_config(seed0=SEED0, **WORK, **PLAIN,
                                           knobs=knobs, widen=widen)["run_id"]
        assert run_json["run_id"] == manifest["run_id"] == expected
        assert all(s["run_id"] == manifest["run_id"] for s in
                   (json.loads(b) for b in run["sidecars"].values()))
        assert all(r["source_ref"].startswith(manifest["run_id"] + ":")
                   for r in run["records"])
    ids = {plain_run["manifest"]["run_id"], knobs_run["manifest"]["run_id"],
           widen_run["manifest"]["run_id"]}
    assert len(ids) == 3
    # the override SET is the identity, not its spelling or order
    for spelling in (["V3_LEAD_SINGLES=true", "LEAD_MAX_CANDIDATES=64"],
                     ["LEAD_MAX_CANDIDATES=64", "V3_LEAD_SINGLES=1"], KNOB_VALUES):
        cfg = trajectory.build_config(seed0=SEED0, **WORK, **PLAIN, knobs=spelling)
        assert cfg["run_id"] == knobs_run["manifest"]["run_id"]
    for other in (["V3_LEAD_SINGLES=1"], ["V3_LEAD_SINGLES=1", "LEAD_MAX_CANDIDATES=32"],
                  [*KNOBS, "TRACTOR_LOCK=0"]):
        assert trajectory.build_config(seed0=SEED0, **WORK, **PLAIN,
                                       knobs=other)["run_id"] not in ids
    assert trajectory.build_config(seed0=SEED0, **WORK, **PLAIN, widen=["union", "union"]
                                   )["run_id"] == widen_run["manifest"]["run_id"]
    assert trajectory.build_config(seed0=SEED0, **WORK, **PLAIN, widen=["wide"]
                                   )["run_id"] not in ids
    assert trajectory.build_config(seed0=SEED0, **WORK, **PLAIN, knobs=KNOBS,
                                   widen=WIDEN)["run_id"] not in ids
    # policy_flags describe the DATA policy; work.registered stays production's
    cfg = trajectory.build_config(seed0=1, **WORK, knobs=["TRACTOR_LOCK=0"])
    assert cfg["policy_flags"]["tractor_lock"] is False and cfg["policy_flags"]["mc_bury"] is False
    assert cfg["work"]["registered"] == knobs_run["manifest"]["config"]["work"]["registered"]
    assert cfg["work"]["registered"]["n_determinizations"] == 30


# K8 ---------------- every accepted knob leaves the work vector production's

def _non_default(base_cls, name):
    """A legal value that differs from the class default, by type."""
    current = inspect.getattr_static(base_cls, name)
    if isinstance(current, bool):
        return not current
    if isinstance(current, int):
        return current + 1
    if isinstance(current, float):
        return current + 1.0
    return str(current) + "x"


def test_accepted_knobs_keep_the_effective_work_vector(knobs_run):
    base_cls = type(make_bot(trajectory.DEFAULT_POLICY, seed=0))
    production = trajectory.build_config(seed0=1)["work"]
    assert production["effective"] == production["registered"] == {
        "n_determinizations": 30, "report_fold_worlds": 300, "report_rule": "lcb"}
    # one whitelisted knob at a time, then all of them: N, R and the report
    # rule are production's -- no accepted knob touches the search
    for name in trajectory.KNOB_WHITELIST:
        work = trajectory.build_config(seed0=1, knobs={name: _non_default(base_cls, name)})["work"]
        assert work["effective"] == work["registered"] == production["registered"], name
        assert work["production"] is True, name
    everything = {n: _non_default(base_cls, n) for n in trajectory.KNOB_WHITELIST}
    work = trajectory.build_config(seed0=1, knobs=everything)["work"]
    assert work["effective"] == production["registered"] and work["production"] is True
    # the manifest stamps exactly that vector (plus the requested reduced work)
    cfg = knobs_run["manifest"]["config"]
    assert cfg["work"] == trajectory.build_config(seed0=SEED0, **WORK, **PLAIN,
                                                  knobs=KNOBS)["work"]
    assert cfg["work"]["registered"] == production["registered"]
    assert cfg["work"]["effective"] == {**production["registered"],
                                        "n_determinizations": WORK["select_worlds"],
                                        "report_fold_worlds": WORK["report_worlds"]}
    # the Run B knob set: all five on the whitelist, work and identity unchanged
    run_b = trajectory.build_config(seed0=SEED0, knobs=RUN_B_KNOBS, widen=WIDEN,
                                    explore_rate=0.1, explore_k=2)
    assert run_b["knobs"] == dict(sorted(RUN_B_KNOBS.items()))
    assert run_b["work"]["effective"] == production["registered"]
    assert run_b["work"]["production"] is True
    assert run_b["run_id"] == RUN_B_RUN_ID


# K5 ------------------------------ resume refuses a different knob / widen set

def test_resume_refuses_a_different_knob_or_widen_set(knobs_run, widen_run, clean4,
                                                      tmp_path):
    knobs_copy, widen_copy, plain_copy = (tmp_path / n for n in ("knobs", "widen", "plain"))
    shutil.copytree(knobs_run["out"], knobs_copy)
    shutil.copytree(widen_run["out"], widen_copy)
    shutil.copytree(clean4["out"], plain_copy)
    cases = [
        (knobs_copy, {}),                                                  # no overrides
        (knobs_copy, {"knobs": ["V3_LEAD_SINGLES=1"]}),                   # a subset
        (knobs_copy, {"knobs": [*KNOBS, "TRACTOR_LOCK=0"]}),               # a superset
        (knobs_copy, {"knobs": ["V3_LEAD_SINGLES=1", "LEAD_MAX_CANDIDATES=32"]}),
        (knobs_copy, {"knobs": KNOBS, "widen": WIDEN}),                    # widening added
        (widen_copy, {}),
        (widen_copy, {"widen": ["wide"]}),
        (widen_copy, {"widen": [*WIDEN, "points"]}),
        (widen_copy, {"widen": WIDEN, "knobs": KNOBS}),
        (plain_copy, {"knobs": KNOBS}),
        (plain_copy, {"widen": WIDEN}),
    ]
    for out, options in cases:
        rounds = 4 if out is plain_copy else ROUNDS
        with pytest.raises(trajectory.TrajectoryError, match="resume refused"):
            _generate(out, rounds=rounds, resume=True, **PLAIN, **options)
    # nothing was touched
    assert _read_dir(knobs_copy)["manifest_bytes"] == knobs_run["manifest_bytes"]
    assert _read_dir(widen_copy)["manifest_bytes"] == widen_run["manifest_bytes"]
    assert _read_dir(plain_copy)["manifest_bytes"] == clean4["manifest_bytes"]
    # the same set, in another spelling, resumes and reuses every shard
    for out, run, options in ((knobs_copy, knobs_run,
                               {"knobs": ["LEAD_MAX_CANDIDATES=64", "V3_LEAD_SINGLES=true"]}),
                              (widen_copy, widen_run, {"widen": ["union", "union"]})):
        resumed = _generate(out, resume=True, **PLAIN, **options)
        runtime = json.loads((out / "runtime.json").read_text())
        assert runtime["clusters"] == {"requested": 1, "reused": [0], "generated": [],
                                       "failed": []}
        assert resumed["shards"] == run["shards"] and resumed["bytes"] == run["bytes"]
        assert resumed["manifest_bytes"] == run["manifest_bytes"]


# K6 -------------------------- --widen union: every variant's candidates, work

def test_widen_union_appends_every_variant_candidate(widen_run, plain_run):
    records = widen_run["records"]
    manifest = widen_run["manifest"]
    counts = manifest["counts"]
    assert manifest["run_id"] != plain_run["manifest"]["run_id"]
    assert manifest["config"]["widen"] == ["union"] and manifest["config"]["knobs"] == {}
    assert manifest["config"]["trajectory_class"] == "Trajectory_MCS0ReportLCB"
    assert counts["explore_fired"] == 0
    production = make_bot(trajectory.DEFAULT_POLICY, seed=0)
    decisions = added_total = played_added = lead_widened = follow_widened = 0
    for r in records:
        validate_record(r)
        assert r["policy"] == trajectory.DEFAULT_POLICY
        rnd = rebuild.state_for_record(r)
        seat = r["seat"]
        if r["allocation"]["reason"] == "tractor_lock":
            assert r["widening"] is None and "production_ballot" not in r
            continue
        decisions += 1
        prod = r["production_ballot"]
        assert prod == [list(c) for c in production._candidates(rnd, seat)]
        wd = r["widening"]
        assert wd["variants"] == ["union"]
        assert r["ballot"] == prod + wd["added"]       # production first, then the widening
        keys = {action_key(c) for c in r["ballot"]}
        prod_keys = {action_key(c) for c in prod}
        assert len(keys) == len(r["ballot"])           # no duplicates
        # every variant's set, recomputed here, is covered -- and nothing else
        expected = set()
        for name in ballot_capture.UNION_OF:
            expected |= {action_key(k) for k in ballot_capture.EXTENSIONS[name](rnd, seat)}
        expected = {k for k in expected if legal.is_legal(rnd, seat, list(k))}
        assert expected <= keys
        assert {action_key(a) for a in wd["added"]} == expected - prod_keys
        assert wd["added"] == [list(k) for k in sorted(action_key(a) for a in wd["added"])]
        listing = {tuple(a) for a in r["legal_actions"]}
        for a in wd["added"]:
            assert legal.is_legal(rnd, seat, a) and legal.engine_accepts(rnd, seat, a)
            assert action_key(a) in listing
        added_total += len(wd["added"])
        if action_key(r["action"]) in {action_key(a) for a in wd["added"]}:
            played_added += 1
        k = len(r["ballot"])
        pref, alloc = r["preference"], r["allocation"]
        for key in ("softmax", "final"):
            assert len(pref[key]) == k and abs(sum(pref[key]) - 1.0) <= 1e-9
        assert len(alloc["weights"]) == len(alloc["selection_worlds"]) == k
        if alloc["searched"]:
            # work accounting: N selection worlds for every widened candidate
            assert alloc["selection_worlds"] == [WORK["select_worlds"]] * k
            assert alloc["total_worlds"] == WORK["select_worlds"] * k + sum(alloc["report_worlds"])
            assert len(r["action_values"]["means"]) == k
        if wd["added"]:
            if r["ply"] % 4 == 0:
                lead_widened += 1
            else:
                follow_widened += 1
    assert counts["widen_decisions"] == decisions > 0
    assert counts["widen_added"] == added_total > 0
    assert counts["widen_played"] == played_added
    assert lead_widened > 0 and follow_widened > 0


# K7 ----------------- knobs + widening + exploration compose on one decision

def test_knobs_widening_and_exploration_compose(widen_run):
    """The Run B shape without rollouts: one contested lead state, the bot's
    ``_candidates`` called directly."""
    config = trajectory.build_config(seed0=SEED0, **WORK, explore_rate=1.0, explore_k=2,
                                     knobs=RUN_B_KNOBS, widen=WIDEN)
    assert config["knobs"] == dict(sorted(RUN_B_KNOBS.items()))
    assert config["policy_flags"]["tractor_lock"] is False
    r = next(r for r in _plays(widen_run["records"])
             if r["ply"] % 4 == 0 and len(r["production_ballot"]) > 1)
    rnd = rebuild.state_for_record(r)
    seat = r["seat"]
    bot = trajectory.make_trajectory_bot(config, seed=7, explore_rng=random.Random(1))
    assert type(bot).__name__ == "Trajectory_Knobs_MCS0ReportLCB"
    assert type(bot.production_probe).__name__ == "MCS0ReportLCB"
    ballot = bot._candidates(rnd, seat)
    prod = bot.last_production_ballot
    assert prod == r["production_ballot"]
    assert prod == [list(c) for c in make_bot(trajectory.DEFAULT_POLICY, seed=0)
                    ._candidates(rnd, seat)]
    own = [list(c) for c in _independent_knobs_bot(RUN_B_KNOBS)._candidates(rnd, seat)]
    wd, ex = bot.last_widening, bot.last_exploration
    assert ex is not None and ex["rate"] == 1.0
    assert ballot == own + wd["added"] + ex["added"]      # overrides, widening, exploration
    parts = [own, wd["added"], ex["added"]]
    assert len({action_key(a) for part in parts for a in part}) == len(ballot)
    assert len(own) > len(prod) and len(ballot) > len(own)
    assert wd["variants"] == ["union"]
    expected = set()
    for name in ballot_capture.UNION_OF:
        expected |= {action_key(k) for k in ballot_capture.EXTENSIONS[name](rnd, seat)}
    assert {k for k in expected if legal.is_legal(rnd, seat, list(k))} <= {
        action_key(c) for c in ballot}
    assert {action_key(c) for c in ballot} <= bot.last_legal.keys()
    assert bot.explore_fired == 1 and bot.widen_added == len(wd["added"])
    with pytest.raises(trajectory.TrajectoryError, match="consulted twice"):
        bot._candidates(rnd, seat)


# R1 ------------------------------- --round-mix first: today's bytes, anchored

def test_round_mix_first_is_byte_identical(plain_run):
    """``first`` (the default) is what every cluster played before the option
    existed: a fresh game's first round -- trump rank 2, no banker until the
    first declaration.  ``plain_run`` is generated under the default and the
    anchored fixture pins its shard and sidecar bytes, so a draw applied
    under ``first`` shows up here (K1 regenerates the same store with an
    explicit ``round_mix="first"`` and compares byte for byte)."""
    assert trajectory.DEFAULT_ROUND_MIX == "first"
    assert trajectory.ROUND_MIXES == ("first", "sampled")
    manifest = plain_run["manifest"]
    run_json = json.loads((plain_run["out"] / "run.json").read_text())
    assert manifest["config"]["round_mix"] == run_json["config"]["round_mix"] == "first"
    assert manifest["identity"]["round_mix"] == run_json["identity"]["round_mix"] == "first"
    assert manifest["seeds"]["round_mix"].startswith("first: Game.start_round()")
    for spec in ({}, {"round_mix": "first"}, {"knobs": [], "widen": [], "round_mix": "first"}):
        cfg = trajectory.build_config(seed0=SEED0, **WORK, **PLAIN, **spec)
        assert cfg["run_id"] == PLAIN_RUN_ID and cfg["round_mix"] == "first"
    # every cluster is a fresh game's first round: rank 2, and the banker the
    # engine resolves at finalize_declare (the declarer; seat 0 when nobody did)
    for seed0 in (SEED0, SEED0 + 1, 40_260_904):
        assert all(trajectory.round_mix_draw("first", seed0, c) == ("2", None)
                   for c in range(260))
    records = plain_run["records"]
    assert {r["setup"]["trump_rank"] for r in records} == {"2"}
    for r in records:
        declaration = r["setup"]["declaration"]
        assert r["setup"]["banker"] == (declaration["seat"] if declaration else 0)
    # the sidecar carries no round-mix key: its bytes are as before the option
    sidecar = json.loads(plain_run["sidecars"][0])
    assert not {"round_mix", "trump_rank", "banker"} & set(sidecar)
    assert all("banker" not in entry for entry in sidecar["rounds"])
    assert trajectory.verify_shard(plain_run["out"], manifest["config"], 0, SEED0)[1] == "ok"
    # the anchored digests: platform-exact where they were produced, the
    # float-free structural ones everywhere (as K1 enforces them)
    fixture = json.loads(FIXTURE.read_text())
    got = fixture_digests(plain_run)
    assert got["run_id"] == fixture["run_id"] == PLAIN_RUN_ID
    assert got["structural"] == fixture["structural"]
    if fixture["platform"] == {"system": platform.system(), "machine": platform.machine()}:
        assert got["shard"] == fixture["shard"] and got["sidecar"] == fixture["sidecar"]


# R2 --------- sampled: every rank, both banker cases, a function of (seed0, cluster)

def test_sampled_round_mix_covers_every_rank_and_both_banker_cases():
    clusters = 260
    draws = [trajectory.round_mix_draw("sampled", SEED0, c) for c in range(clusters)]
    ranks = Counter(rank for rank, _ in draws)
    bankers = Counter(banker for _, banker in draws)
    assert set(ranks) == set(RANKS)                     # all 13 trump ranks ...
    assert min(ranks.values()) >= 10                    # ... each well represented (20 expected)
    assert set(bankers) == {None, 0, 1, 2, 3}           # first rounds and every banker seat
    assert 0.15 <= bankers[None] / clusters <= 0.35     # FIRST_ROUND_SHARE = 0.25
    # a deterministic function of (seed0, cluster) that depends on both ...
    assert draws == [trajectory.round_mix_draw("sampled", SEED0, c) for c in range(clusters)]
    assert len(set(draws)) > len(RANKS)
    assert draws != [trajectory.round_mix_draw("sampled", SEED0 + 1, c) for c in range(clusters)]
    # ... pinned: the stream is the identity of every sampled store's rounds
    assert draws[:4] == [("A", 0), ("2", 3), ("4", None), ("Q", 2)]
    # the documented stream, in the documented order (rank, then banker)
    for c in (0, 1, 2, 3, clusters - 1):
        rng = random.Random(mcbot._child_seed((SEED0, c), trajectory.ROUND_MIX_STREAM))
        rank = RANKS[rng.randrange(len(RANKS))]
        banker = None if rng.random() < trajectory.FIRST_ROUND_SHARE else rng.randrange(4)
        assert draws[c] == (rank, banker)
    # the deal rng is untouched: at ONE seed every draw deals the same cards
    # (Round shuffles before it reads the rank), so ranks vary across the
    # clusters' distinct seeds only -- the reason there is no fixed-seed cycle
    assert len({tuple(rebuild.deck_from_seed(r, b, SEED0)) for r, b in draws}) == 1
    assert rebuild.deck_from_seed(*draws[0], SEED0) == rebuild.deck_from_seed("2", None, SEED0)
    # start_round_at deals that deck at the drawn rank/banker; game and round agree
    for c in range(4):
        rank, banker = draws[c]
        game = Game(random.Random(SEED0 + c))
        rnd = trajectory.start_round_at(game, rank, banker)
        assert rnd.deck == rebuild.deck_from_seed(rank, banker, SEED0 + c)
        assert (rnd.trump_rank, rnd.banker, rnd.first_round) == (rank, banker, banker is None)
        assert game.banker == banker and game.round is rnd and game.round_no == 1
        assert game.levels == ((rank, rank) if banker is None else
                               tuple(rank if t == banker % 2 else "2" for t in (0, 1)))
    # unknown mixes refuse before any round, from the API and the command line
    with pytest.raises(trajectory.TrajectoryError, match="unknown round mix"):
        trajectory.round_mix_draw("cycle", SEED0, 0)
    with pytest.raises(trajectory.TrajectoryError, match="unknown round mix"):
        trajectory.build_config(seed0=1, **WORK, round_mix="cycle")
    with pytest.raises(SystemExit):
        trajectory.build_parser().parse_args(["--rounds", "2", "--seed", "1", "--out", "x",
                                              "--round-mix", "cycle"])
    assert trajectory.build_parser().parse_args(
        ["--rounds", "2", "--seed", "1", "--out", "x"]).round_mix == "first"


# R3 ------------------------ both mirrors of a cluster share rank, banker and deck

def test_both_mirrors_share_the_clusters_rank_banker_and_deck(sampled_run):
    manifest = sampled_run["manifest"]
    assert manifest["config"]["round_mix"] == "sampled"
    assert manifest["clusters"] == SAMPLED_ROUNDS // 2
    rounds = _by_round(sampled_run["records"])
    draws = {}
    for cluster in range(manifest["clusters"]):
        rank, banker = draws[cluster] = trajectory.round_mix_draw("sampled", SEED0, cluster)
        deck = rebuild.deck_from_seed(rank, banker, SEED0 + cluster)
        resolved = []
        for mirror in (0, 1):
            recs = rounds[(cluster, mirror)]
            assert {r["setup"]["trump_rank"] for r in recs} == {rank}
            assert all(r["deck"] == deck and r["round_seed"] == SEED0 + cluster for r in recs)
            assert len({r["setup"]["banker"] for r in recs}) == 1
            seat = recs[0]["setup"]["banker"]
            declaration = recs[0]["setup"]["declaration"]
            if banker is None:          # a first round: the declarer takes the deal
                assert seat == (declaration["seat"] if declaration else 0)
            else:                       # the drawn banker keeps it, whoever declared
                assert seat == banker
            resolved.append(seat)
        # the sidecar names the draw and the resolved banker of each mirror
        sidecar = json.loads(sampled_run["sidecars"][cluster])
        assert (sidecar["round_mix"], sidecar["trump_rank"], sidecar["banker"]) == (
            "sampled", rank, banker)
        assert [(e["mirror"], e["banker"]) for e in sidecar["rounds"]] == list(enumerate(resolved))
    # the fixture's clusters exercise both banker cases and ranks other than 2
    assert {b is None for _, b in draws.values()} == {True, False}
    assert len({r for r, _ in draws.values()}) >= 3


# R4 ----- a sampled dry run rebuilds, verifies, stamps round_mix; a corrupt rank refuses

def _restamp(out, cluster, *, record=None, sidecar=None):
    """Rewrite one published shard/sidecar in place with a mutation, keeping the
    sidecar's sha256 / byte size / record count consistent, so that only the
    round checks of ``verify_shard`` can refuse it."""
    jsonl, side = trajectory.shard_paths(out, cluster)
    records = [json.loads(line) for line in jsonl.read_bytes().splitlines()]
    if record is not None:
        record(records)
    os.chmod(jsonl, 0o644)
    n, digest = write_jsonl(jsonl, records)
    meta = json.loads(side.read_text())
    meta.update(sha256=digest, bytes=jsonl.stat().st_size, records=n)
    if sidecar is not None:
        sidecar(meta)
    os.chmod(side, 0o644)
    side.write_text(json.dumps(meta, indent=1, sort_keys=True) + "\n")


def test_sampled_dry_run_rebuilds_verifies_and_stamps_round_mix(sampled_run, tmp_path):
    out, manifest, records = sampled_run["out"], sampled_run["manifest"], sampled_run["records"]
    config = manifest["config"]
    run_json = json.loads((out / "run.json").read_text())
    assert manifest["clusters"] == 4 and manifest["counts"]["rounds"] == SAMPLED_ROUNDS
    assert config["round_mix"] == run_json["config"]["round_mix"] == "sampled"
    assert manifest["identity"]["round_mix"] == run_json["identity"]["round_mix"] == "sampled"
    assert manifest["seeds"]["round_mix"].startswith(
        "sampled: random.Random(_child_seed((seed0, cluster), 'round-mix-v1'))")
    expected = trajectory.build_config(seed0=SEED0, **WORK, **PLAIN, **SAMPLED)
    assert run_json["run_id"] == manifest["run_id"] == expected["run_id"] != PLAIN_RUN_ID
    for shard in manifest["shards"]:
        assert trajectory.verify_shard(out, config, shard["cluster"], shard["seed"])[1] == "ok"
        sidecar = json.loads(sampled_run["sidecars"][shard["cluster"]])
        assert sidecar["run_id"] == manifest["run_id"] and sidecar["round_mix"] == "sampled"
        assert (sidecar["trump_rank"], sidecar["banker"]) == trajectory.round_mix_draw(
            "sampled", SEED0, shard["cluster"])
    # every record rebuilds at its stored rank and banker (the whole round-trip
    # battery runs on this store too: test_round_trip_through_rebuild[sampled_run])
    for r in records:
        validate_record(r)
        rnd = rebuild.state_for_record(r)
        assert rnd.phase == "play" and rnd.turn == r["seat"]
        assert (rnd.trump_rank, rnd.banker) == (r["setup"]["trump_rank"], r["setup"]["banker"])
        assert legal.is_legal(rnd, r["seat"], r["action"])
    # at explore_rate 0 the four bots make production's decisions at the
    # sampled round: the plain policy replays the game started at the draw
    # (one round per banker case; the whole store is the same code path)
    first_round = next(c for c in range(4)
                       if trajectory.round_mix_draw("sampled", SEED0, c)[1] is None)
    with_banker = next(c for c in range(4)
                       if trajectory.round_mix_draw("sampled", SEED0, c)[1] is not None)
    rounds = _by_round(records)
    for cluster, mirror in ((first_round, 0), (with_banker, 0)):
        recs = _plays(rounds[(cluster, mirror)])
        seed = SEED0 + cluster
        rank, banker = trajectory.round_mix_draw("sampled", SEED0, cluster)
        bots = []
        for s in trajectory.mirror_seat_seeds(seed, mirror):
            bot = make_bot(trajectory.DEFAULT_POLICY, seed=s)
            bot.N_DETERMINIZATIONS = WORK["select_worlds"]
            bot.REPORT_FOLD_WORLDS = WORK["report_worlds"]
            bots.append(bot)
        game = Game(random.Random(seed))
        game.start_round = lambda game=game: trajectory.start_round_at(game, rank, banker)
        log = play_round(game, bots, record=True)
        assert (log.trump_rank, log.banker) == (rank, recs[0]["setup"]["banker"])
        assert [(s, sorted(c)) for s, c in log.history] == [
            (r["seat"], sorted(r.get("engine_play", r["action"]))) for r in recs]
        assert log.attacker_points == recs[0]["outcome"]["attacker_points"]
        assert log.winner_team == recs[0]["outcome"]["winner_team"]
        assert log.level_change == recs[0]["outcome"]["level_change"]
    # a record whose stored rank or banker is not the cluster's draw refuses,
    # and so does a sidecar that names another round

    def tampered(name, cluster, **mutation):
        copy = tmp_path / name
        shutil.copytree(out, copy)
        _restamp(copy, cluster, **mutation)
        return trajectory.verify_shard(copy, config, cluster, SEED0 + cluster)[1]

    rank, banker = trajectory.round_mix_draw("sampled", SEED0, with_banker)
    other_rank = RANKS[(RANKS.index(rank) + 1) % len(RANKS)]
    assert tampered("untouched", with_banker) == "ok"           # the restamp itself is neutral
    assert tampered("rank", with_banker, record=lambda recs: recs[-1]["setup"].__setitem__(
        "trump_rank", other_rank)) == "trump rank"
    assert tampered("banker", with_banker, record=lambda recs: recs[0]["setup"].__setitem__(
        "banker", (banker + 1) % 4)) == "banker"

    def other_seat(recs):
        declaration = recs[0]["setup"]["declaration"]
        recs[0]["setup"]["banker"] = ((declaration["seat"] if declaration else 0) + 1) % 4

    assert tampered("first-round-banker", first_round, record=other_seat) == "banker"
    assert tampered("sidecar-rank", with_banker, sidecar=lambda s: s.__setitem__(
        "trump_rank", other_rank)) == "round mix"
    assert tampered("sidecar-banker", with_banker, sidecar=lambda s: s.pop("banker")) == "round mix"
    assert tampered("sidecar-mix", with_banker, sidecar=lambda s: s.__setitem__(
        "round_mix", "first")) == "round mix"
    # --resume regenerates the refused cluster and reproduces the clean bytes
    copy = tmp_path / "rank"
    resumed = _generate(copy, rounds=SAMPLED_ROUNDS, resume=True, **PLAIN, **SAMPLED)
    runtime = json.loads((copy / "runtime.json").read_text())
    assert runtime["clusters"] == {"requested": 4, "reused": sorted({0, 1, 2, 3} - {with_banker}),
                                   "generated": [with_banker], "failed": []}
    assert resumed["shards"] == sampled_run["shards"]
    assert resumed["sidecars"] == sampled_run["sidecars"]
    assert resumed["manifest_bytes"] == sampled_run["manifest_bytes"]


# R5 --------------------------------- --resume refuses a different round mix

def test_resume_refuses_a_different_round_mix(sampled_run, clean4, tmp_path):
    sampled_copy, plain_copy = tmp_path / "sampled", tmp_path / "plain"
    shutil.copytree(sampled_run["out"], sampled_copy)
    shutil.copytree(clean4["out"], plain_copy)
    for out, rounds, options in ((sampled_copy, SAMPLED_ROUNDS, {}),
                                 (sampled_copy, SAMPLED_ROUNDS, {"round_mix": "first"}),
                                 (plain_copy, 4, SAMPLED)):
        with pytest.raises(trajectory.TrajectoryError, match="resume refused.*round mix"):
            _generate(out, rounds=rounds, resume=True, **PLAIN, **options)
    # nothing was touched
    assert _read_dir(sampled_copy)["manifest_bytes"] == sampled_run["manifest_bytes"]
    assert _read_dir(plain_copy)["manifest_bytes"] == clean4["manifest_bytes"]
    # the mix is part of the run identity when it is not first; first keeps
    # every id the existing stores carry
    first = trajectory.build_config(seed0=SEED0, **WORK, **PLAIN, round_mix="first")
    sampled = trajectory.build_config(seed0=SEED0, **WORK, **PLAIN, round_mix="sampled")
    assert first["run_id"] == PLAIN_RUN_ID
    assert sampled["run_id"] == sampled_run["manifest"]["run_id"] != PLAIN_RUN_ID
    run_b = dict(seed0=SEED0, knobs=RUN_B_KNOBS, widen=WIDEN, explore_rate=0.1, explore_k=2)
    assert trajectory.build_config(**run_b, round_mix="first")["run_id"] == RUN_B_RUN_ID
    assert trajectory.build_config(**run_b, round_mix="sampled")["run_id"] != RUN_B_RUN_ID
    # a store's own mix resumes and reuses every shard
    resumed = _generate(sampled_copy, rounds=SAMPLED_ROUNDS, resume=True, **PLAIN, **SAMPLED)
    runtime = json.loads((sampled_copy / "runtime.json").read_text())
    assert runtime["clusters"] == {"requested": 4, "reused": [0, 1, 2, 3], "generated": [],
                                   "failed": []}
    assert resumed["shards"] == sampled_run["shards"]
    assert resumed["manifest_bytes"] == sampled_run["manifest_bytes"]
    # the command line refuses the same way (exit 2), before touching the store
    cli = [sys.executable, "-P", "-B", str(SERVER / "scripts" / "trajectory.py"),
           "--rounds", "4", "--seed", str(SEED0), "--out", str(plain_copy),
           "--select-worlds", str(WORK["select_worlds"]),
           "--report-worlds", str(WORK["report_worlds"]),
           "--explore-rate", "0", "--explore-k", "2", "--merge", "--resume",
           "--round-mix", "sampled"]
    proc = subprocess.run(cli, env={**os.environ, "PYTHONPATH": str(SERVER),
                                    "PYTHONDONTWRITEBYTECODE": "1"},
                          capture_output=True, text=True)
    assert proc.returncode == 2, proc.stderr
    assert "resume refused" in proc.stderr and "round mix" in proc.stderr
    assert _read_dir(plain_copy)["manifest_bytes"] == clean4["manifest_bytes"]
    # a store from before the option (no round_mix stamped anywhere) is a
    # first store: sampled refuses it, first resumes it and reuses every shard
    run_path = plain_copy / "run.json"
    stored = json.loads(run_path.read_text())
    del stored["config"]["round_mix"], stored["identity"]["round_mix"]
    run_path.write_text(json.dumps(stored, indent=2, sort_keys=True) + "\n")
    with pytest.raises(trajectory.TrajectoryError, match="resume refused.*round mix"):
        _generate(plain_copy, rounds=4, resume=True, **PLAIN, **SAMPLED)
    resumed = _generate(plain_copy, rounds=4, resume=True, **PLAIN)
    assert json.loads((plain_copy / "runtime.json").read_text())["clusters"]["reused"] == [0, 1]
    assert resumed["shards"] == clean4["shards"]
    assert resumed["manifest_bytes"] == clean4["manifest_bytes"]


def test_runtime_receipt_records_the_engine_that_ran_the_search(monkeypatch):
    """A generation run is ~99% search, so which engine ran it is the run's
    cost story. manifest.json has carried it as a code-identity key all
    along, but nobody reads the identity block while a 16-hour run is in
    flight -- Run F generated 358 clusters on pure Python before anyone
    noticed, at 4.6x the cost of the validated-identical fast path.
    """
    from shengji.harvest import trajectory

    receipt = {"requested": 1, "reused": 0, "generated": [0], "failed": [],
               "timing": {}}
    for resolved in (True, False):
        monkeypatch.setattr(
            trajectory, "environment_identity",
            lambda resolved=resolved: {"raw": {}, "resolved": {"fast_engine": resolved}})
        out = trajectory.runtime_receipt(argv=["trajectory"], workers=1, resume=False,
                                         merge=False, wall_secs=1.0, receipt=receipt)
        assert out["fast_engine"] is resolved


def test_declare_teacher_labels_follow_the_generator_without_changing_its_moves(tmp_path, monkeypatch):
    from types import SimpleNamespace

    import numpy as np

    monkeypatch.syspath_prepend(str(SERVER.parent))
    from dev.bd_declare_speed import rt6_labels, scale_fit, trajectory_capture
    from dev.bd_declare_speed.distill_teacher import actor_view

    config = trajectory.build_config(seed0=SEED0, **WORK, **PLAIN)
    control, _ = trajectory.play_trajectory_cluster(config, 0, SEED0)
    model_sha = "a" * 64

    def label(bot, rnd, seat, final, model):
        assert model == model_sha
        if final:
            return dict(actor=actor_view(rnd, seat, final),
                        candidates=[{"banker": 0, "trump": "flip", "cards": "PASS"}],
                        choice="PASS", values=[0.0])
        return None

    monkeypatch.setattr(trajectory_capture, "teacher_bots", lambda _config, seeds: list(seeds))
    monkeypatch.setattr(trajectory_capture, "capture_row", label)
    labelled = dict(config, declare_teacher={"model_sha": model_sha})
    assert trajectory.run_id_for(labelled) != config["run_id"]
    records, stats = trajectory.play_trajectory_cluster(labelled, 0, SEED0)
    assert records == control

    side = trajectory.publish_shard(tmp_path, labelled, 0, SEED0, records, stats)
    capture = side["declare_teacher"]
    assert capture["model_sha"] == model_sha
    assert [(round_labels["mirror"], round_labels["seed"])
            for round_labels in capture["rounds"]] == [(0, SEED0), (1, SEED0)]
    for round_labels in capture["rounds"]:
        assert [row["actor"]["seat"] for row in round_labels["rows"]] == list(range(4))
    checked, reason = trajectory.verify_shard(tmp_path, labelled, 0, SEED0)
    assert reason == "ok" and checked == json.loads(json.dumps(side))

    manifest = trajectory.build_run_manifest(labelled, {}, rounds=2, sidecars={0: side},
                                             merged=None, out_dir=tmp_path)
    _, side_path = trajectory.shard_paths(tmp_path, 0)
    assert manifest["shards"][0]["sidecar_sha256"] == sha256_file(side_path)

    original = side_path.read_bytes()
    side_path.chmod(0o644)
    side_path.write_text(json.dumps(dict(side, declare_teacher=dict(capture, rounds=capture["rounds"][:1]))))
    assert trajectory.verify_shard(tmp_path, labelled, 0, SEED0) == (None, "declare teacher coverage")
    side_path.write_bytes(original)

    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest))
    terminal = tmp_path / "terminal.json"
    terminal.write_text(json.dumps(dict(
        status="completed", returncode=0, lock_retained=False,
        leg_seal=dict(manifest_sha256=sha256_file(manifest_path), run_id=labelled["run_id"],
                      seed0=SEED0, rounds=2),
    )))
    terminal_sha = sha256_file(terminal)
    trajectory.shard_paths(tmp_path, 0)[0].unlink()
    deals = list(rt6_labels.iter_deals(tmp_path, terminal, terminal_sha, model_sha=model_sha))
    assert len(deals) == 1
    deal = deals[0]
    assert deal["mirror_counts"] == [4, 4]
    assert deal["key"] == rt6_labels.deal_key(control[0]["deck"])
    cache = tmp_path / "features"
    cache.mkdir()
    paths, ballots, candidates, _, _ = scale_fit.prepare_rt6_features(
        SimpleNamespace(package_sha256=model_sha), [(tmp_path, terminal, terminal_sha)],
        cache, guard=lambda: None, holdout_keys=set(),
        feature_encoder=lambda _trunk, actor, _ballot: np.asarray([[actor["seat"]]], dtype=np.float32),
    )
    assert ballots == candidates == 8 and len(paths) == 1
    with np.load(paths[0], allow_pickle=False) as encoded:
        assert encoded["features"][:, 0].tolist() == list(range(4)) * 2
        assert encoded["lengths"].tolist() == [1] * 8
        assert encoded["choices"].tolist() == encoded["values"].tolist() == [0] * 8
    with pytest.raises(ValueError, match="excluded deal"):
        list(rt6_labels.iter_deals(tmp_path, terminal, terminal_sha, model_sha=model_sha,
                                  excluded_keys={deal["key"]}))

    capture["rounds"].pop()
    side_path.chmod(0o644)
    side_path.write_text(json.dumps(side))
    with pytest.raises(ValueError, match="label source digest differs"):
        list(rt6_labels.iter_deals(tmp_path, terminal, terminal_sha, model_sha=model_sha))
