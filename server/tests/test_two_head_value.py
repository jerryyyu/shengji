"""#373: a second 204-class head on the mlp trunk trained on the search-mean
soft target, selectable per consumer.  Every model trained before the option
existed must keep its payload and bytes; the new head must reach the evaluator
by name, refuse when absent, and export as one package head."""
import json

import numpy as np
import pytest
import torch

from shengji.ai import cwv_policy
from shengji.rl.douzero_micro import HISTORY_EVENT_DIM
from shengji.rl.encode import N_CARDS
from shengji.rl.value_afterstate import OUTCOME_CLASSES, PERSPECTIVE_DIM, WORLD_RECEIVERS
from shengji.rl.value_checkpoint import load_checkpoint, save_checkpoint
from shengji.rl.value_model import (ValueModelConfig, ValueModelError, ValueNetwork,
                                    _LEGACY_HEAD, model_state_sha256, mlp_input_dim)
from tests.test_grid_trunk import mlp_config


def _cfg(hidden=64, **kw):
    return mlp_config(hidden, **kw)


def _inputs(cfg, n=5, seed=0):
    g = torch.Generator().manual_seed(seed)
    public = torch.rand((n, cfg.public_dim), generator=g)
    world = torch.rand((n, WORLD_RECEIVERS, N_CARDS), generator=g)
    perspective = torch.zeros((n, PERSPECTIVE_DIM)); perspective[:, 0] = 1.0
    history = torch.zeros((n, 1, HISTORY_EVENT_DIM)); mask = torch.ones((n, 1), dtype=torch.bool)
    return public, history, mask, world, perspective


def test_legacy_payload_carries_no_head_fields_and_still_loads():
    cfg = _cfg()
    assert (cfg.search_head, cfg.value_head) == (False, "outcome") == tuple(_LEGACY_HEAD.values())
    payload = cfg.payload()
    assert "search_head" not in payload and "value_head" not in payload
    assert ValueModelConfig.from_payload(payload) == cfg
    legacy = {k: v for k, v in payload.items() if k not in ("public_dim", "enc_version")}
    assert ValueModelConfig.from_payload(legacy).search_head is False
    # a single-head net has no search_head parameters: bytes and state hash unchanged
    assert not any(k.startswith("search_head") for k in ValueNetwork(cfg).state_dict())


def test_two_head_config_round_trips_and_refuses_nonsense():
    cfg = _cfg(search_head=True)
    payload = cfg.payload()
    assert payload["search_head"] is True and payload["value_head"] == "outcome"
    assert ValueModelConfig.from_payload(payload) == cfg
    served = ValueModelConfig.from_payload({**payload, "value_head": "search-mean"})
    assert served.value_head == "search-mean"
    with pytest.raises(ValueModelError, match="search-mean head this net does not have"):
        ValueModelConfig.from_payload({**_cfg().payload(), "search_head": False,
                                       "value_head": "search-mean"})
    with pytest.raises(ValueModelError):
        ValueModelConfig.from_payload({**payload, "value_head": "aux"})
    with pytest.raises(ValueModelError, match="schema drift"):
        ValueModelConfig.from_payload({**payload, "search_head_weight": 1.0})
    with pytest.raises(ValueModelError, match="mlp trunk"):
        ValueModelConfig(architecture="transformer", search_head=True).validate()


def test_forward_selects_the_named_head_and_refuses_a_missing_one():
    torch.manual_seed(1)
    cfg = _cfg(search_head=True)
    net = ValueNetwork(cfg).eval()
    x = _inputs(cfg)
    with torch.no_grad():
        default = net(*x)
        outcome = net(*x, head="outcome")
        search = net(*x, head="search-mean")
    assert torch.equal(default, outcome) and outcome.shape == search.shape == (5, OUTCOME_CLASSES)
    assert not torch.allclose(outcome, search)
    served = ValueNetwork(ValueModelConfig.from_payload({**cfg.payload(), "value_head": "search-mean"}))
    served.load_state_dict(net.state_dict())
    with torch.no_grad():
        assert torch.equal(served.eval()(*x), search)  # value_head decides the default
    single = ValueNetwork(_cfg()).eval()
    with pytest.raises(ValueModelError, match="no search-mean head"):
        single(*_inputs(_cfg()), head="search-mean")
    # the state hash covers the second head: same trunk, different head -> different hash
    h0 = model_state_sha256(net)
    with torch.no_grad():
        net.search_head.bias.add_(1.0)
    assert model_state_sha256(net) != h0


def test_checkpoint_round_trip_keeps_both_heads(tmp_path):
    torch.manual_seed(2)
    cfg = _cfg(search_head=True)
    net = ValueNetwork(cfg)
    save_checkpoint(tmp_path / "two.pt", net, metadata={"note": "test"})
    back, _meta = load_checkpoint(tmp_path / "two.pt")
    assert back.config == cfg and set(back.state_dict()) == set(net.state_dict())
    x = _inputs(cfg)
    with torch.no_grad():
        assert torch.equal(back.eval()(*x, head="search-mean"), net.eval()(*x, head="search-mean"))


@pytest.fixture(scope="module")
def two_head_run(tmp_path_factory):
    """A two-head checkpoint and a single-head one, saved the way serving loads them."""
    tmp_path = tmp_path_factory.mktemp("twohead")
    encoder = cwv_policy.local_encoder_identity(2)
    for name, search_head in (("plain", False), ("two", True)):
        torch.manual_seed(7)
        net = ValueNetwork(_cfg(hidden=32, search_head=search_head)).eval()
        (tmp_path / name).mkdir()
        save_checkpoint(tmp_path / name / "best.pt", net,
                        metadata={"encoder": encoder, "sees_hidden_hands": True})
    return {"tmp": tmp_path}


def test_evaluator_reads_the_named_head_and_binds_it_in_its_identity(two_head_run):
    ckpt = two_head_run["tmp"] / "two" / "best.pt"
    default = cwv_policy.CompleteWorldEvaluator(ckpt, threads=1)
    search = cwv_policy.CompleteWorldEvaluator(ckpt, threads=1, value_head="search-mean")
    assert default.value_head == "outcome" and "value_head" not in default.identity()
    assert search.value_head == "search-mean" and search.identity()["value_head"] == "search-mean"
    cfg = default.model.config
    public, _h, _m, world, persp = _inputs(cfg, n=4, seed=3)
    from shengji.rl.value_afterstate import ValueAfterstateTensors
    rows = [ValueAfterstateTensors(public[i].numpy(), np.zeros((1, HISTORY_EVENT_DIM), np.float32),
                                   world[i].numpy(), persp[i].numpy()) for i in range(4)]
    p0, p1 = default.probabilities(rows), search.probabilities(rows)
    assert p0.shape == p1.shape == (4, OUTCOME_CLASSES) and not np.allclose(p0, p1)
    with torch.no_grad():
        want = torch.softmax(default.model(public, _h, _m, world, persp, head="search-mean"), 1)
    assert np.allclose(p1, want.numpy(), atol=1e-6)
    # the shared cache keys on the head: two entries, never one reused
    a = cwv_policy.shared_evaluator(ckpt, threads=1)
    b = cwv_policy.shared_evaluator(ckpt, threads=1, value_head="search-mean")
    assert a is not b and a.value_head == "outcome" and b.value_head == "search-mean"
    assert cwv_policy.shared_evaluator(ckpt, threads=1, value_head="search-mean") is b
    single = two_head_run["tmp"] / "plain" / "best.pt"
    with pytest.raises(cwv_policy.CWVError, match="no search-mean head"):
        cwv_policy.CompleteWorldEvaluator(single, threads=1, value_head="search-mean")


def test_export_packages_the_named_head(two_head_run, tmp_path):
    import sys
    sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "scripts"))
    from export_cwv_numpy import export_cwv_numpy
    ckpt = two_head_run["tmp"] / "two" / "best.pt"
    export_cwv_numpy(ckpt, tmp_path / "outcome.npz")
    export_cwv_numpy(ckpt, tmp_path / "search.npz", value_head="search-mean")
    model, _m, _s = cwv_policy.load_cwv_checkpoint(ckpt)
    a, b = np.load(tmp_path / "outcome.npz"), np.load(tmp_path / "search.npz")
    assert np.array_equal(a["head_weight"], model.head.weight.detach().numpy())
    assert np.array_equal(b["head_weight"], model.search_head.weight.detach().numpy())
    assert json.loads(str(a["metadata"]))["metadata"]["exported_value_head"] == "outcome"
    assert json.loads(str(b["metadata"]))["metadata"]["exported_value_head"] == "search-mean"
    with pytest.raises(ValueError, match="no search-mean head"):
        export_cwv_numpy(two_head_run["tmp"] / "plain" / "best.pt", tmp_path / "bad.npz",
                         value_head="search-mean")
    # export -> reopen -> identity (Codex HOLD on #374): the numpy evaluator binds
    # the exported head, names it in identity(), and computes with those weights;
    # an outcome package keeps the legacy omission
    outcome_eval = cwv_policy.shared_evaluator(tmp_path / "outcome.npz", threads=1)
    search_eval = cwv_policy.shared_evaluator(tmp_path / "search.npz", threads=1)
    assert outcome_eval.value_head == "outcome" and "value_head" not in outcome_eval.identity()
    assert search_eval.value_head == "search-mean" and search_eval.identity()["value_head"] == "search-mean"
    cfg = model.config
    public, _h, _m, world, persp = _inputs(cfg, n=3, seed=9)
    from shengji.rl.value_afterstate import ValueAfterstateTensors
    rows = [ValueAfterstateTensors(public[i].numpy(), np.zeros((1, HISTORY_EVENT_DIM), np.float32),
                                   world[i].numpy(), persp[i].numpy()) for i in range(3)]
    torch_search = cwv_policy.CompleteWorldEvaluator(ckpt, threads=1, value_head="search-mean")
    assert np.allclose(search_eval.probabilities(rows), torch_search.probabilities(rows), atol=1e-5)
    assert not np.allclose(search_eval.probabilities(rows), outcome_eval.probabilities(rows))
    with pytest.raises(cwv_policy.CWVError, match="cannot be overridden"):
        cwv_policy.shared_evaluator(tmp_path / "outcome.npz", threads=1, value_head="search-mean")
    # a package naming a head this schema does not know is refused at open
    import shutil
    z = dict(np.load(tmp_path / "search.npz"))
    meta = json.loads(str(z["metadata"])); meta["metadata"]["exported_value_head"] = "aux"
    z["metadata"] = np.asarray(json.dumps(meta, sort_keys=True))
    np.savez_compressed(tmp_path / "unknown.npz", **z)
    with pytest.raises(cwv_policy.CWVError, match="unknown exported value head"):
        cwv_policy.shared_evaluator(tmp_path / "unknown.npz", threads=1)
