"""Witness the learned-prior admission (#425 step 4) on real game states."""
from __future__ import annotations

from dataclasses import asdict
import hashlib
import json
import math

import numpy as np
import pytest

from shengji.ai.registry import REGISTRY
from shengji.harvest.legal import enumerate_legal
from shengji.rl.encode import CARD_INDEX
from shengji.train import policy_prior as pp
from shengji.train.cwv_prior_admission import CWVPriorAdmissionBot, CWVPriorAdmissionConfig, SCHEMA
from shengji.train.cwv_shortlist import CWVShortlistConfig
from shengji.train.screen_deadline import _phases
from tests.test_cwv_shortlist import Values
from tests.game_state_helpers import play_state, round_signature


@pytest.fixture(scope="module")
def prior_ckpt(tmp_path_factory):
    """A real (tiny, one-epoch) prior checkpoint plus its SHA256."""
    d = tmp_path_factory.mktemp("prior")
    rng = np.random.default_rng(0)
    X = rng.standard_normal((16, pp.INPUT_DIM)).astype(np.float32); Y = np.zeros((16, 54), np.float32)
    rows = [{"n_legal": 3, "legal": [[0], [1], [2]], "ballot": [[0]], "taken": [0], "complete": True,
             "deal": "d" * 16} for _ in range(16)]
    np.savez_compressed(d / "t.npz", X=X, Y=Y)
    with open(d / "t.meta.jsonl", "w") as fh:
        for r in rows: fh.write(json.dumps(r) + "\n")
    ck = d / "prior.pt"; pp.train(d / "t", ck, epochs=1, listwise_weight=0.0, threads=1, log=None)
    with open(ck, "rb") as fh:
        sha = hashlib.file_digest(fh, "sha256").hexdigest()
    return str(ck), sha


def recipe(prior_ckpt, **over):
    path, sha = prior_ckpt
    return CWVPriorAdmissionConfig(checkpoint=path, checkpoint_sha256=sha, **over)


def test_recipe_is_strict_and_checkpoint_is_verified(prior_ckpt, tmp_path):
    path, sha = prior_ckpt
    assert asdict(recipe(prior_ckpt)) == {"checkpoint": path, "checkpoint_sha256": sha,
                                          "threshold": 10_000, "top": 256, "schema": SCHEMA}
    with pytest.raises(ValueError):
        CWVPriorAdmissionConfig(checkpoint=path, checkpoint_sha256="short")
    with pytest.raises(ValueError):
        recipe(prior_ckpt, top=0)
    with pytest.raises(ValueError, match="incumbent plus alternatives"):
        CWVPriorAdmissionBot(Values(), prior=recipe(prior_ckpt, top=4))
    with pytest.raises(ValueError, match="SHA256 mismatch"):
        CWVPriorAdmissionBot(Values(), prior=CWVPriorAdmissionConfig(checkpoint=path, checkpoint_sha256="0" * 64))
    with pytest.raises(ValueError, match="capture"):
        CWVPriorAdmissionBot(Values(), prior=recipe(prior_ckpt), capture_full_legal_scores=True)
    with pytest.raises(ValueError, match="learned"):
        CWVPriorAdmissionBot(None, prior=recipe(prior_ckpt), config=CWVShortlistConfig(uniform=True))


def test_below_threshold_is_the_unchanged_one_stage_path(prior_ckpt):
    rnd = play_state()
    calls = []

    class Traced(CWVPriorAdmissionBot):
        def _means(self, rnd, seat, actions, worlds):
            calls.append((len(actions), len(worlds)))
            return super()._means(rnd, seat, actions, worlds)

        def _prior_scores(self, *args):
            raise AssertionError("the prior must not run below the threshold")

    bot = Traced(Values(), seed=13, prior=recipe(prior_ckpt, threshold=10 ** 9),
                 config=CWVShortlistConfig(worlds=2))
    selected = bot._candidates(rnd, rnd.turn)
    assert len(selected) == 5 and calls == [(bot.last_shortlist["legal_count"], 2)]
    assert "prior_admission" not in bot.last_shortlist
    assert bot.shortlist_counts["prior_decisions"] == 0


def test_wide_decision_pool_is_the_union_of_per_world_top_lists_plus_anchors(prior_ckpt):
    rnd = play_state()
    before = round_signature(rnd)
    seat = rnd.turn
    legal = enumerate_legal(rnd, seat, cap=None).actions
    production = REGISTRY["mc-s0-report-lcb"](seed=13)._candidates(rnd, seat)
    production_keys = {tuple(sorted(a)) for a in production}
    singles = [a for a in legal if len(a) == 1 and tuple(a) not in production_keys]
    favourite_a, favourite_b = singles[0], singles[1]
    calls = []

    recorded = []

    class Controlled(CWVPriorAdmissionBot):
        def _means(self, rnd, seat, actions, worlds):
            calls.append((len(actions), len(worlds), [tuple(sorted(a)) for a in actions]))
            return super()._means(rnd, seat, actions, worlds)

        def _prior_scores(self, rnd, seat, actions, worlds):
            scores = super()._prior_scores(rnd, seat, actions, worlds)
            recorded.append(scores)
            return scores

        def _prior_log_odds(self, X):
            # World 0 wants favourite_a's card, world 1 wants favourite_b's card.
            assert X.shape == (2, pp.INPUT_DIM)
            rows = np.zeros((2, 54)); rows[0, CARD_INDEX[favourite_a[0]]] = 10.0; rows[1, CARD_INDEX[favourite_b[0]]] = 10.0
            return rows

    bot = Controlled(Values(), seed=13, prior=recipe(prior_ckpt, threshold=1, top=8),
                     config=CWVShortlistConfig(worlds=2))
    rng = bot.rng.getstate()
    selected = bot._candidates(rnd, seat)
    detail = bot.last_shortlist
    diag = detail["prior_admission"]
    assert len(selected) == 5 and len(calls) == 1                     # one value-ranking pass, over the pool only
    pool_keys = set(calls[0][2])
    assert calls[0][1] == 2 and calls[0][0] == diag["pool_action_count"] == len(pool_keys)
    assert diag["legal_count"] == len(legal) > diag["pool_action_count"]
    assert diag["union_size"] <= 2 * 8 and diag["top"] == 8 and diag["worlds"] == 2
    assert tuple(favourite_a) in pool_keys and tuple(favourite_b) in pool_keys   # each world's favourite survives
    assert production_keys <= pool_keys                                    # every production anchor is protected
    # Expected union from the recorded per-world scores, computed independently of the bot.
    scores = recorded[0]
    expected_union = set()
    for row in scores:
        order = sorted(range(len(legal)), key=lambda i: (-row[i], i))[:8]
        expected_union.update(tuple(sorted(legal[i])) for i in order)
    anchors = set(production_keys)
    assert pool_keys == expected_union | anchors
    assert diag["union_size"] == len(expected_union)
    assert diag["anchors_added"] == len(anchors - expected_union)
    assert {tuple(sorted(a)) for a in selected} <= pool_keys              # the shortlist is drawn from the pool
    assert all(math.isfinite(v) for v in detail["shortlist_means"])
    assert detail["ranking_basis"] == "prior-union-then-world-mean"
    assert detail["full_legal_world_means_complete"] is False
    assert diag["prior_seconds"] >= 0 and diag["prior_checkpoint_sha256"] == prior_ckpt[1]
    assert bot.shortlist_counts["prior_decisions"] == 1 and bot.shortlist_counts["prior_forwards"] == 2
    assert bot.shortlist_counts["prior_pool_actions"] == diag["pool_action_count"]
    assert bot.rng.getstate() == rng                                       # ranking never consumes search RNG
    assert round_signature(rnd) == before


def test_prior_inputs_are_the_sampled_worlds_and_ignore_the_true_hidden_hands(prior_ckpt):
    """Codex HOLD on #427: witness the privacy claim on the tensors the network receives.
    Two controlled worlds redistribute the non-actor hands and the kitty; X must equal the
    mover-relative root tensors of each world clone, and must not change when only the TRUE
    round's hidden hands and kitty change with the worlds held fixed."""
    from shengji.train.cwv_prior_admission import root_clone
    from shengji.train.policy_prior import flat_input, root_tensors
    rnd = play_state()
    seat = rnd.turn
    others = [s for s in range(4) if s != seat]
    actions = enumerate_legal(rnd, seat, cap=None).actions[:6]
    # World A: the truth.  World B: two non-actor hands swapped and the kitty exchanged with
    # the first len(buried) cards of the third non-actor's hand (deck conserved).
    a_hands, a_buried = [list(h) for h in rnd.hands], list(rnd.buried)
    b_hands = [list(h) for h in rnd.hands]
    b_hands[others[0]], b_hands[others[1]] = list(rnd.hands[others[1]]), list(rnd.hands[others[0]])
    k = len(rnd.buried)
    b_buried = sorted(b_hands[others[2]][:k]); b_hands[others[2]] = b_hands[others[2]][k:] + list(rnd.buried)
    worlds = [(a_hands, a_buried), (b_hands, b_buried)]
    seen = []

    class Watch(CWVPriorAdmissionBot):
        def _prior_log_odds(self, X):
            seen.append(np.array(X, copy=True))
            return super()._prior_log_odds(X)

    bot = Watch(Values(), seed=13, prior=recipe(prior_ckpt, threshold=1, top=8), config=CWVShortlistConfig(worlds=2))
    scores = bot._prior_scores(rnd, seat, actions, worlds)
    assert scores.shape == (2, 6) and np.isfinite(scores).all() and len(seen) == 1
    X = seen[0]
    expected = np.stack([flat_input(root_tensors(root_clone(rnd, hands, buried), seat)) for hands, buried in worlds])
    assert X.shape == (2, pp.INPUT_DIM) and np.array_equal(X, expected)
    assert not np.array_equal(X[0], X[1])                                  # hand ownership and kitty are encoded
    assert not np.array_equal(X[1], flat_input(root_tensors(rnd, seat)))    # world B is not the truth

    # Mutate ONLY the true round's hidden information (actor's hand untouched), worlds fixed.
    rnd.hands[others[0]], rnd.hands[others[2]] = rnd.hands[others[2]], rnd.hands[others[0]]
    swapped = rnd.hands[others[1]][:k]
    rnd.hands[others[1]] = rnd.hands[others[1]][k:] + list(rnd.buried); rnd.buried = sorted(swapped)
    assert not np.array_equal(flat_input(root_tensors(rnd, seat)), flat_input(root_tensors(root_clone(rnd, a_hands, a_buried), seat)))
    scores_after = bot._prior_scores(rnd, seat, actions, worlds)
    assert len(seen) == 2 and np.array_equal(seen[1], X)                    # a bypass of root_clone would change this
    assert np.array_equal(scores_after, scores)


def test_deadline_instrumentation_marks_the_prior_phase_with_the_full_population():
    marks = []

    class Bot:
        def _prior_scores(self, rnd, seat, actions, worlds):
            return None

        def _means(self, rnd, seat, actions, worlds):
            return None

    bot = Bot()
    with _phases(bot, lambda name, n: marks.append((name, n))):
        bot._prior_scores(None, 0, list(range(12_000)), [1, 2])
        bot._means(None, 0, list(range(300)), [1, 2])
    assert ("prior", 12_000) in marks
    assert marks[-1] == ("ranking", 12_000)      # the pool call keeps the largest population for attribution


def test_numpy_prior_package_matches_torch_and_serves_admission_without_torch(prior_ckpt, tmp_path):
    """#435 item 2: the exported prior package reproduces the Torch log-odds, the admission loads it
    as kind 'separate-numpy' with no Torch import, and the admitted pool is identical to the Torch
    prior's on a real wide decision; hostile packages are refused."""
    import hashlib, subprocess, sys
    from pathlib import Path
    from scripts.export_policy_prior_numpy import export_policy_prior_numpy
    from shengji.ai.cwv_prior_numpy import load_numpy_prior
    from shengji.ai.cwv_numpy import CWVNumpyError
    from shengji.train.policy_prior import load_prior, predict_log_odds
    path, sha = prior_ckpt
    pkg = tmp_path / "prior.npz"
    assert export_policy_prior_numpy(path, pkg) == sha
    net, payload = load_prior(path)
    prior = load_numpy_prior(pkg)
    rng = np.random.default_rng(0); X = rng.standard_normal((9, pp.INPUT_DIM)).astype(np.float32)
    np.testing.assert_allclose(prior.log_odds(X), predict_log_odds(net, payload, X), rtol=2e-5, atol=2e-6)
    psha = hashlib.file_digest(open(pkg, "rb"), "sha256").hexdigest()
    rnd = play_state(); seat = rnd.turn
    pools = []
    for ck, cs in ((str(pkg), psha), (path, sha)):
        calls = []
        class Traced(CWVPriorAdmissionBot):
            def _means(self, rnd_, seat_, actions, worlds):
                calls.append([tuple(sorted(a)) for a in actions]); return super()._means(rnd_, seat_, actions, worlds)
        bot = Traced(Values(), seed=13, config=CWVShortlistConfig(worlds=2),
                     prior=CWVPriorAdmissionConfig(checkpoint=ck, checkpoint_sha256=cs, threshold=1, top=8))
        sel = bot._candidates(rnd, seat); pools.append((sel, calls[0], bot.last_shortlist["prior_admission"]["prior_kind"]))
    assert pools[0][2] == "separate-numpy" and pools[1][2] == "separate"
    assert pools[0][1] == pools[1][1] and pools[0][0] == pools[1][0]          # same pool, same shortlist
    with open(pkg, "rb") as fh: data = fh.read()
    with pytest.raises(ValueError, match="SHA256 mismatch"):
        CWVPriorAdmissionBot(Values(), prior=CWVPriorAdmissionConfig(checkpoint=str(pkg), checkpoint_sha256="0" * 64))
    z = dict(np.load(pkg)); z.pop("mu"); np.savez_compressed(tmp_path / "bad.npz", **z)
    with pytest.raises(CWVNumpyError, match="schema drift"):
        load_numpy_prior(tmp_path / "bad.npz")
    # Codex HOLD on #442: the witness must drive the REAL consumer path (a real engine state,
    # _candidates with the prior activated) under a blocked Torch, not only the loader.
    code = f"""
import sys, random
class Block:
    def find_spec(self, fullname, path=None, target=None):
        if fullname == 'torch' or fullname.startswith('torch.'):
            raise RuntimeError('torch import blocked')
sys.meta_path.insert(0, Block())
import numpy as np
from shengji.ai.heuristic import HeuristicBot
from shengji.engine.game import Game
from shengji.train.cwv_shortlist import CWVShortlistConfig
from shengji.train.cwv_prior_admission import CWVPriorAdmissionBot, CWVPriorAdmissionConfig
rnd = Game(random.Random(431)).start_round(); h = HeuristicBot()
while rnd.phase == 'deal':
    seat, _, _ = rnd.deal_next(); c = h.decide_declare(rnd, seat)
    if c: rnd.declare(seat, c)
for seat in range(4):
    c = h.decide_declare(rnd, seat, final=True)
    if c: rnd.declare(seat, c)
rnd.finalize_declare(); rnd.bury(rnd.banker, h.decide_bury(rnd, rnd.banker))
class Values:
    def score(self, states, seat):
        return np.asarray([r.attacker_points for r in states], dtype=float)
bot = CWVPriorAdmissionBot(Values(), seed=13, config=CWVShortlistConfig(worlds=2),
                           prior=CWVPriorAdmissionConfig(checkpoint={str(pkg)!r}, checkpoint_sha256={psha!r}, threshold=1, top=8))
selected = bot._candidates(rnd, rnd.turn)
d = bot.last_shortlist['prior_admission']
assert len(selected) == 5 and d['triggered'] and d['prior_kind'] == 'separate-numpy' and d['worlds'] == 2
assert 'torch' not in sys.modules, [m for m in sys.modules if m.startswith('torch')]
print('ok')
"""
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=str(Path(__file__).resolve().parents[1]))
    assert out.returncode == 0 and out.stdout.strip() == "ok", out.stderr[-1200:]


def test_the_prior_encoder_version_is_read_from_the_prior_and_a_lying_width_is_refused(prior_ckpt):
    """The admission builds a prior's rows at the encoder version the prior itself declares; a
    prior whose declared version disagrees with its width is refused."""
    from shengji.train.cwv_prior_admission import load_prior_checked, prior_encoder_version
    assert prior_encoder_version(*load_prior_checked(prior_ckpt[0], prior_ckpt[1])) == 2

    class Lying:
        enc_version = 5
        public_dim = 561   # v2 width under a v5 declaration
    with pytest.raises(ValueError, match="declares encoder v5"):
        prior_encoder_version("joint-numpy", Lying(), None)
