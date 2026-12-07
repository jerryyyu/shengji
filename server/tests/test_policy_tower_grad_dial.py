"""Policy tower (off by default).

``policy_tower_layers N`` adds N policy-ONLY residual blocks between the shared trunk
and the 54 card logits.  Witnesses:

* defaults are the net and the package of before the option;
* the value / search-mean heads never see the tower;
* export + NumPy inference: a tower package is its own schema (v3), reproduces the Torch
  policy scores, leaves the value probabilities untouched, and a pre-tower runtime refuses it.
"""
from __future__ import annotations

import hashlib
import json

import numpy as np
import pytest
import torch

from shengji.ai import cwv_numpy
from shengji.ai.cwv_numpy import (CWVNumpyError, PACKAGE_SCHEMA_V2, PACKAGE_SCHEMA_V3,
                                  load_cwv_numpy)
from shengji.rl.value_model import ValueModelConfig, ValueModelError, ValueNetwork
from shengji.train import policy_prior as pp

WIDTH, FFW, DIN = 32, 64, 833
BASE = dict(architecture="mlp", width=WIDTH, history_layers=1, attention_heads=1,
            feedforward_width=FFW, public_dim=561, enc_version=2, trunk_block="residual",
            trunk_layers=2, search_head=True, policy_head=True)
TOWER = dict(policy_tower_layers=2, policy_tower_width=FFW)
PARITY = dict(rtol=2e-5, atol=2e-6)          # the tolerance of tests/test_cwv_numpy_joint.py


def _net(seed=11, **extra):
    torch.manual_seed(seed)
    return ValueNetwork(ValueModelConfig(**{**BASE, **extra}))


def _wake(net, seed=3):
    """Give the (identity-initialised) tower a real function, as training would."""
    gen = torch.Generator().manual_seed(seed)
    with torch.no_grad():
        for block in net.policy_tower:
            block.down.weight.copy_(torch.randn(block.down.weight.shape, generator=gen) * 0.05)
            block.down.bias.copy_(torch.randn(block.down.bias.shape, generator=gen) * 0.05)
    return net


def _roots(n=24, seed=5, ballot=6, cards=3):
    rng = np.random.default_rng(seed)
    ball = rng.integers(0, 54, (n, ballot, cards)).astype(np.int64)
    ball[:, :, -1][rng.random((n, ballot)) < 0.4] = -1          # ragged actions
    mask = np.ones((n, ballot), bool)
    mask[:, -1] = rng.random(n) < 0.5                           # ragged ballots
    tgt = rng.integers(0, ballot - 1, n)
    tgt[:3] = -1                                                # rows with no ballot target
    return {"x": torch.from_numpy(rng.standard_normal((n, DIN)).astype(np.float32)),
            "y": torch.from_numpy((rng.random((n, 54)) < 0.06).astype(np.float32)),
            "ball": torch.from_numpy(ball), "mask": torch.from_numpy(mask),
            "tgt": torch.from_numpy(tgt)}


# ------------------------------------------------------------------ defaults

def test_defaults_build_the_net_and_payload_of_before_the_option():
    plain = ValueModelConfig(**BASE)
    assert not {"policy_tower_layers", "policy_tower_width"} & set(plain.payload())
    assert ValueModelConfig.from_payload(plain.payload()) == plain
    net = _net()
    assert not hasattr(net, "policy_tower")
    assert not any(k.startswith("policy_tower") for k in net.state_dict())
    # the legacy forward, written out: the head reads the trunk features directly
    x = _roots()["x"]
    assert torch.equal(net.policy_logits(net.features_flat(x)), net.policy_head(net.trunk(x)))

    tower_cfg = ValueModelConfig(**{**BASE, **TOWER})
    assert tower_cfg.payload()["policy_tower_layers"] == 2
    assert ValueModelConfig.from_payload(tower_cfg.payload()) == tower_cfg
    for bad in (dict(policy_tower_layers=1, policy_tower_width=FFW, policy_head=False),
                dict(policy_tower_layers=0, policy_tower_width=FFW),
                dict(policy_tower_layers=1, policy_tower_width=WIDTH - 1),
                dict(policy_tower_layers=-1, policy_tower_width=0)):
        with pytest.raises(ValueModelError):
            ValueModelConfig(**{**BASE, **bad}).validate()


def test_the_tower_is_built_last_so_every_other_weight_draws_the_same_init():
    """Initialisation order / RNG consumption: the tower net's trunk, value heads and policy
    head are the towerless net's tensors for the same seed, and the tower itself starts as an
    exact identity on the policy path."""
    plain, tower = _net(seed=4), _net(seed=4, **TOWER)
    a, b = plain.state_dict(), tower.state_dict()
    assert set(b) - set(a) == {f"policy_tower.{i}.{part}.{kind}" for i in range(2)
                               for part in ("norm", "up", "down") for kind in ("weight", "bias")}
    assert set(a) <= set(b) and all(torch.equal(a[k], b[k]) for k in a)
    assert all(not b[f"policy_tower.{i}.down.{kind}"].any() for i in range(2) for kind in ("weight", "bias"))
    assert b["policy_tower.0.up.weight"].any()
    x = _roots()["x"]
    plain.eval(); tower.eval()
    with torch.no_grad():
        assert torch.equal(plain.policy_logits(plain.features_flat(x)),
                           tower.policy_logits(tower.features_flat(x)))


def test_the_value_heads_never_see_the_tower():
    tower = _wake(_net(seed=4, **TOWER))
    plain = _net(seed=4)
    plain.load_state_dict({k: v for k, v in tower.state_dict().items() if not k.startswith("policy_tower.")})
    tower.eval(); plain.eval()
    rng = np.random.default_rng(2)
    public = torch.from_numpy(rng.standard_normal((6, 561)).astype(np.float32))
    world = torch.from_numpy((rng.integers(0, 3, (6, 5, 54)) * 0.5).astype(np.float32))
    persp = torch.from_numpy(np.eye(2, dtype=np.float32)[rng.integers(0, 2, 6)])
    with torch.no_grad():
        feats_t, feats_p = tower.features(public, world, persp), plain.features(public, world, persp)
        assert torch.equal(feats_t, feats_p)
        for head in ("outcome", "search-mean"):
            assert torch.equal(tower.head_logits(feats_t, head), plain.head_logits(feats_p, head))
        # while the policy path does read it
        assert not torch.equal(tower.policy_logits(feats_t), plain.policy_logits(feats_p))


# -------------------------------------------------------- export + inference

@pytest.fixture(scope="module")
def packages(tmp_path_factory):
    from scripts.export_cwv_numpy import export_cwv_numpy
    from shengji.ai.cwv_policy import local_encoder_identity
    from shengji.rl.value_checkpoint import save_checkpoint
    d = tmp_path_factory.mktemp("tower")
    tower = _wake(_net(seed=4, **TOWER))
    plain = _net(seed=4)
    plain.load_state_dict({k: v for k, v in tower.state_dict().items() if not k.startswith("policy_tower.")})
    out = {}
    for name, net in (("tower", tower), ("plain", plain)):
        net.eval()
        ckpt, pkg = d / f"{name}.pt", d / f"{name}.npz"
        save_checkpoint(ckpt, net, metadata={"encoder": local_encoder_identity(2), "sees_hidden_hands": True})
        export_cwv_numpy(ckpt, pkg)
        out[name] = (net, str(ckpt), str(pkg))
    return out


def _flat(n=9, seed=5):
    rng = np.random.default_rng(seed)
    public = rng.standard_normal((n, 561)).astype(np.float32)
    world = (rng.integers(0, 3, (n, 5, 54)) * 0.5).astype(np.float32)
    persp = np.eye(2, dtype=np.float32)[rng.integers(0, 2, n)]
    return public, world, persp, np.concatenate((public, world.reshape(n, -1), persp), axis=1)


def test_a_towerless_export_is_the_package_of_before_the_option(packages):
    """Array-level identity (an .npz's bytes carry zip timestamps): the key set, every array,
    the schema and the config keys of a towerless joint package, enumerated here by hand."""
    net, _ckpt, pkg = packages["plain"]
    z = np.load(pkg)
    legacy = {"head_weight": "search_head.weight", "head_bias": "search_head.bias",
              "stem_weight": "trunk.0.weight", "stem_bias": "trunk.0.bias",
              "final_norm_weight": "trunk.3.weight", "final_norm_bias": "trunk.3.bias",
              "policy_weight": "policy_head.weight", "policy_bias": "policy_head.bias"}
    for i in range(2):
        for part in ("norm", "up", "down"):
            for kind in ("weight", "bias"):
                legacy[f"block{i}_{part}_{kind}"] = f"trunk.{i + 1}.{part}.{kind}"
    meta = json.loads(str(z["metadata"].item()))
    head = meta["metadata"]["exported_value_head"]
    if head == "outcome":
        legacy.update(head_weight="head.weight", head_bias="head.bias")
    assert set(z.files) == set(legacy) | {"metadata"}
    state = net.state_dict()
    for dst, src in legacy.items():
        assert z[dst].dtype == np.float32 and np.array_equal(z[dst], state[src].numpy()), dst
    assert meta["schema"] == PACKAGE_SCHEMA_V2
    assert set(meta["config"]) == {"architecture", "width", "feedforward_width", "public_dim", "enc_version",
                                   "trunk_block", "trunk_layers", "policy_head"}
    assert set(meta) == {"schema", "config", "metadata", "original_checkpoint_sha256"}


def test_a_tower_package_reproduces_the_torch_policy_scores_and_leaves_the_value_alone(packages):
    net, _ckpt, pkg = packages["tower"]
    _plain_net, _pckpt, plain_pkg = packages["plain"]
    model, plain = load_cwv_numpy(pkg), load_cwv_numpy(plain_pkg)
    meta = json.loads(str(np.load(pkg)["metadata"].item()))
    assert meta["schema"] == PACKAGE_SCHEMA_V3
    assert meta["config"]["policy_tower_layers"] == 2 and meta["config"]["policy_tower_width"] == FFW
    assert model.config.policy_tower_layers == 2 and plain.config.policy_tower_layers == 0
    assert {k for k in np.load(pkg).files if k.startswith("policy_tower")} \
        == {f"policy_tower{i}_{part}_{kind}" for i in range(2) for part in ("norm", "up", "down")
            for kind in ("weight", "bias")}
    public, world, persp, flat = _flat()
    with torch.no_grad():
        want = net.policy_logits(net.features_flat(torch.from_numpy(flat))).numpy()
    np.testing.assert_allclose(model.policy_log_odds(flat), want, **PARITY)
    # the tower matters: the towerless package (same trunk, same head) scores differently
    assert np.abs(plain.policy_log_odds(flat) - want).max() > 1e-3
    # the value path is the towerless package's, exactly
    assert np.array_equal(model.probabilities(public, world, persp), plain.probabilities(public, world, persp))
    # the admission's action scores (card log-odds summed per action) agree as well
    from shengji.train.cwv_prior_admission import action_scores
    cards = list(pp.CARD_INDEX)
    actions = [[cards[0]], [cards[3], cards[3]], [cards[7], cards[8], cards[20]]]
    np.testing.assert_allclose(action_scores(model.policy_log_odds(flat), actions),
                               action_scores(want, actions), rtol=2e-5, atol=2e-5)
    # the package survives the IPC / snapshot paths
    import copy
    import pickle
    for clone in (copy.deepcopy(model), pickle.loads(pickle.dumps(model))):
        assert np.array_equal(clone.policy_log_odds(flat), model.policy_log_odds(flat))


def test_a_runtime_from_before_the_tower_refuses_the_package(packages, tmp_path, monkeypatch):
    _net_, _ckpt, pkg = packages["tower"]
    # the runtime of before this change knew two schemas
    monkeypatch.setattr(cwv_numpy, "PACKAGE_SCHEMAS", (cwv_numpy.PACKAGE_SCHEMA, PACKAGE_SCHEMA_V2))
    with pytest.raises(CWVNumpyError, match="invalid package metadata schema"):
        load_cwv_numpy(pkg)
    monkeypatch.undo()
    load_cwv_numpy(pkg)

    def rewrite(name, edit_meta=None, drop=()):
        z = dict(np.load(pkg))
        meta = json.loads(str(z["metadata"].item()))
        if edit_meta:
            edit_meta(meta)
        z["metadata"] = np.asarray(json.dumps(meta, sort_keys=True))
        np.savez_compressed(tmp_path / name, **{k: v for k, v in z.items() if k not in drop})
        return tmp_path / name

    # relabelled as v2 (what a pre-tower runtime accepts): refused, never served headless-of-tower
    with pytest.raises(CWVNumpyError, match="v3 package feature"):
        load_cwv_numpy(rewrite("v2.npz", lambda m: m.update(schema=PACKAGE_SCHEMA_V2)))
    # a v2 package with the tower keys stripped from the config: the arrays give it away
    def strip(m):
        m["schema"] = PACKAGE_SCHEMA_V2
        for k in ("policy_tower_layers", "policy_tower_width"):
            del m["config"][k]
    with pytest.raises(CWVNumpyError, match="schema drift"):
        load_cwv_numpy(rewrite("stripped.npz", strip))
    # a tower package missing a tower array
    with pytest.raises(CWVNumpyError, match="schema drift"):
        load_cwv_numpy(rewrite("short.npz", drop=("policy_tower1_down_bias",)))
    # v3 names a tower and nothing else
    _p, _c, plain_pkg = packages["plain"]
    z = dict(np.load(plain_pkg))
    meta = json.loads(str(z["metadata"].item())); meta["schema"] = PACKAGE_SCHEMA_V3
    z["metadata"] = np.asarray(json.dumps(meta, sort_keys=True))
    np.savez_compressed(tmp_path / "v3plain.npz", **z)
    with pytest.raises(CWVNumpyError, match="v3 package feature"):
        load_cwv_numpy(tmp_path / "v3plain.npz")
    # a tower without its policy head is not a configuration
    with pytest.raises(CWVNumpyError):
        cwv_numpy.CWVNumpyConfig(architecture="mlp", width=WIDTH, feedforward_width=FFW, public_dim=561,
                                 enc_version=2, trunk_block="residual", trunk_layers=2,
                                 policy_tower_layers=1, policy_tower_width=FFW).validate()


def _prior_log_odds(path):
    """The served prior path, as `pv_search_policy.NumpyPriorPredict` drives it."""
    from types import SimpleNamespace

    from shengji.train.cwv_prior_admission import (CWVPriorAdmissionBot, load_prior_checked,
                                                   prior_encoder_version)
    sha = hashlib.sha256(open(path, "rb").read()).hexdigest()
    kind, model, payload = load_prior_checked(str(path), sha)
    assert prior_encoder_version(kind, model, payload) == 2
    holder = SimpleNamespace(_prior_kind=kind, _prior_net=model, _prior_payload=payload)
    return kind, CWVPriorAdmissionBot._prior_log_odds(holder, _flat()[3])


def test_the_prior_admission_reads_the_tower_from_the_served_package(packages):
    """`load_prior_checked` / `prior_encoder_version` / `_prior_log_odds` need no change:
    the served kind (``joint-numpy``) scores through the tower."""
    net, _ckpt, pkg = packages["tower"]
    kind, got = _prior_log_odds(pkg)
    assert kind == "joint-numpy"
    with torch.no_grad():
        want = net.policy_logits(net.features_flat(torch.from_numpy(_flat()[3]))).numpy()
    np.testing.assert_allclose(got, want, **PARITY)
