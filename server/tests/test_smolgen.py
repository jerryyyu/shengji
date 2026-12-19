"""Unit, parity, and negative-guard tests for Smolgen card self-attention bias."""
from __future__ import annotations

import json
from types import SimpleNamespace

import numpy as np
import pytest
import torch

from shengji.ai import belief_numpy as bn
from shengji.ai import unified_readout_numpy as rn
from shengji.train import _smolgen as _sg
from shengji.train import belief_seq as bs
from shengji.train import unified_readout as ur
from shengji.train import unified_seq as us
from tests.test_unified_readout import ARCH, READOUT, _readout_ckpt, _train_run, world as world
from tests.test_unified_seq import extract_dir


def test_smolgen_zero_init_matches_control_and_trains_non_zero_bias(world, tmp_path):
    ckpt = _readout_ckpt(tmp_path, seed=3)
    control, saved = ur.load_checkpoint(str(ckpt))
    smolgen = ur._attach_zero_smolgen(saved, smolgen_dim=16)
    control.eval()
    smolgen.eval()
    assert "smolgen_dim" not in control.config["trunk"]
    assert smolgen.config["trunk"]["smolgen_dim"] == 16

    data = extract_dir(world["store"], tmp_path / "data", calib=0.5, task_clusters=1)
    entries = us.entries_for([str(data)], "train")
    part = us.load_unified_part(entries[0], bs._Verified(), us.OutcomeIndex())
    rr, rows = next(bs.round_batches(part, 2, None))
    batch = ur.make_batch(part, rr, rows)
    tb = us.to_device(batch, torch.device("cpu"))
    with torch.no_grad():
        c_out = control(tb)
        s_out = smolgen(tb)
        b_direct = smolgen.trunk(tb)
    assert torch.allclose(b_direct, s_out["belief"], atol=1e-6)
    for key in ("belief", "q", "policy", "leaf_value", "leaf_reply"):
        assert torch.allclose(c_out[key], s_out[key], atol=1e-6), key

    smolgen.train()
    opt = torch.optim.AdamW(smolgen.parameters(), lr=1e-2)
    for step in range(2):
        opt.zero_grad()
        out = smolgen(tb)
        loss = out["leaf_value"].pow(2).mean() + out["belief"].pow(2).mean()
        loss.backward()
        if step == 0:
            assert float(smolgen.trunk.smolgen_out.weight.grad.abs().sum()) > 0
        else:
            assert float(smolgen.trunk.smolgen_compress.weight.grad.abs().sum()) > 0
            assert float(smolgen.trunk.smolgen_fc1.weight.grad.abs().sum()) > 0
            assert float(smolgen.trunk.smolgen_fc2.weight.grad.abs().sum()) > 0
        opt.step()

    smolgen.eval()
    with torch.no_grad():
        after = smolgen(tb)
    assert float((after["leaf_value"] - c_out["leaf_value"]).abs().max()) > 1e-4


@pytest.mark.parametrize("dtype", [np.float32, np.float64])
def test_attention_reuses_scores_without_mutating_inputs(dtype):
    rng = np.random.default_rng(81)
    qkv = rng.normal(size=(2, 54, 3 * 16)).astype(dtype)
    bias = rng.normal(size=(2, 4, 54, 54)).astype(dtype)
    mask = np.tri(54, dtype=bool)
    for array in (qkv, bias, mask):
        array.setflags(write=False)
    q, k, v = np.split(qkv, 3, axis=-1)
    qh, kh, vh = (a.reshape(2, 54, 4, 4).swapaxes(1, 2) for a in (q, k, v))
    scores = qh @ kh.swapaxes(-1, -2) / 2.0

    def reference(z):
        e = np.exp(z - z.max(-1, keepdims=True))
        return ((e / e.sum(-1, keepdims=True)) @ vh).swapaxes(1, 2).reshape(q.shape)

    for m in (None, mask):
        want = reference(scores if m is None else np.where(m, scores, -np.inf))
        assert bn._attend(q, k, v, 4, m).tobytes() == want.tobytes()
    got = bn._sg.attend_biased(qkv, 4, bias, softmax=bn._softmax_inplace)
    assert got.tobytes() == reference(scores + bias).tobytes()


def test_smolgen_numpy_parity_single_and_batched_first_lead(world, tmp_path):
    torch.manual_seed(11)
    model = ur.build({**ARCH, "smolgen_dim": 16}, READOUT)
    with torch.no_grad():
        model.trunk.smolgen_out.weight.normal_(0.0, 0.05)
        model.trunk.smolgen_out.bias.normal_(0.0, 0.05)
    model.eval()

    ckpt = tmp_path / "smolgen.pt"
    pkg_path = tmp_path / "smolgen.npz"
    belief_path = tmp_path / "smolgen-belief.npz"
    torch.save({"schema": ur.CKPT_SCHEMA, "model": model.state_dict(), "config": model.config}, ckpt)
    assert ur.main(["export", "--ckpt", str(ckpt), "--out", str(pkg_path), "--temperature", "1.0"]) == 0

    np_model = rn.load_unified_readout_numpy(pkg_path)
    assert np_model.trunk.config["smolgen_dim"] == 16
    assert np_model.config["trunk"]["smolgen_dim"] == 16
    b_sha = rn.belief_package(np_model, belief_path)
    b_model = bn.load_belief_numpy(belief_path, sha256=b_sha)
    assert b_model.config["smolgen_dim"] == 16

    data = extract_dir(world["store"], tmp_path / "parity-data", calib=0.5, task_clusters=1)
    entries = us.entries_for([str(data)], "train")
    part = us.load_unified_part(entries[0], bs._Verified(), us.OutcomeIndex())
    rr, rows = next(bs.round_batches(part, 2, None))
    batch = ur.make_batch(part, rr, rows)
    tb = us.to_device(batch, torch.device("cpu"))
    with torch.no_grad():
        t_belief, _, t_q, t_g = us.trunk_forward(model.trunk, tb)
        t_out = model(tb)

    first_lead_inps, first_lead_rows = [], []
    rounds = part["_rounds"]
    for idx in range(min(6, len(rows))):
        ri = int(rows[idx])
        r_idx = int(part["row_round"][ri])
        ply = int(part["row_ply"][ri])
        inp = {
            "tok_int": rounds["tok_int"][r_idx, :ply].astype(np.int64),
            "tok_f": rounds["tok_f"][r_idx, :ply].astype(np.float32),
            "tok_cards": rounds["tok_cards"][r_idx, :ply].astype(np.float32),
            "tok_att": rounds["tok_att"][r_idx, :ply].astype(np.float32),
            "card_feat": rounds["card_feat"][r_idx].astype(np.float32),
            "banker": int(rounds["banker"][r_idx]),
            "seat": int(part["row_seat"][ri]),
            "X": batch["X"][idx],
            "row_card": batch["row_card"][idx],
            "M": batch["M"][idx],
        }
        enc = np_model.trunk.encode_history(inp)
        q_np, g_np = np_model.card_states(inp, enc)
        np.testing.assert_allclose(q_np, t_q[idx].numpy(), atol=1e-4)
        np.testing.assert_allclose(g_np, t_g[idx].numpy(), atol=1e-4)
        np.testing.assert_allclose(np_model.belief_logits(inp, enc), t_belief[idx].numpy(), atol=1e-4)
        np.testing.assert_allclose(b_model.logits(inp, enc), t_belief[idx].numpy(), atol=1e-4)
        np.testing.assert_allclose(np_model.policy_from_states(q_np), t_out["policy"][idx].numpy(), atol=1e-4)
        if ply == 0:
            first_lead_inps.append(inp)
            first_lead_rows.append(idx)

    if len(first_lead_inps) == 1:
        first_lead_inps = [first_lead_inps[0], first_lead_inps[0]]
        first_lead_rows = [first_lead_rows[0], first_lead_rows[0]]
    assert first_lead_inps
    q_batched, g_batched = np_model.first_lead_card_states(first_lead_inps)
    for k, idx in enumerate(first_lead_rows):
        np.testing.assert_allclose(q_batched[k], t_q[idx].numpy(), atol=1e-4)
        np.testing.assert_allclose(g_batched[k], t_g[idx].numpy(), atol=1e-4)


def test_smolgen_validation_and_train_warm_start(world, tmp_path):
    with pytest.raises(ValueError, match="non-negative integer"):
        bs.build_model(**ARCH, smolgen_dim=-1)
    with pytest.raises(ValueError, match="card_self_attn=True"):
        bs.build_model(**{**ARCH, "card_self_attn": False}, smolgen_dim=8)
    with pytest.raises(bn.BeliefNumpyError, match="card_self_attn=True"):
        bn.expected_shapes({**ARCH, "card_self_attn": False, "smolgen_dim": 8}, **bn.DIMS)

    data = extract_dir(world["store"], tmp_path / "smolgen-data", calib=0.5, task_clusters=1)
    init = _readout_ckpt(tmp_path, seed=5)
    out = tmp_path / "smolgen-fit"
    _train_run([data], init, out, "--smolgen-dim", "16")
    saved = torch.load(out / "best.pt", weights_only=False)
    assert saved["config"]["trunk"]["smolgen_dim"] == 16
    assert saved["run"]["smolgen_dim"] == 16
    assert json.loads((out / "run.json").read_text())["smolgen_dim"] == 16
    reloaded, _ = ur.load_checkpoint(str(out / "best.pt"))
    assert reloaded.config["trunk"]["smolgen_dim"] == 16


@pytest.mark.parametrize("bad_dim", [-1, True, "16"])
def test_smolgen_numpy_refuses_invalid_dim(bad_dim):
    # NumPy shape/config parser refuses negative, bool, or non-int smolgen_dim.
    with pytest.raises(bn.BeliefNumpyError, match="invalid smolgen_dim"):
        bn.expected_shapes({**ARCH, "smolgen_dim": bad_dim}, **bn.DIMS)


def test_smolgen_attach_and_init_strict_guards(tmp_path):
    ckpt = _readout_ckpt(tmp_path, seed=7)
    _, saved = ur.load_checkpoint(str(ckpt))

    # attach_zero_smolgen refuses a non-zero initial smolgen_out projection.
    def _nonzero_build(trunk_cfg, readout_cfg, **kw):
        m = ur.build(trunk_cfg, readout_cfg, **kw)
        with torch.no_grad():
            m.trunk.smolgen_out.weight.fill_(0.01)
        return m

    with pytest.raises(ur.UnifiedReadoutError, match="must start at zero"):
        _sg.attach_zero_smolgen(saved, 16, build_fn=_nonzero_build, error_cls=ur.UnifiedReadoutError)

    # attach_zero_smolgen refuses missing non-Smolgen keys and unexpected extra keys.
    missing_model = {k: v for k, v in saved["model"].items() if k != "trunk.card_id"}
    with pytest.raises(ur.UnifiedReadoutError, match="cannot attach Smolgen"):
        ur._attach_zero_smolgen({**saved, "model": missing_model}, 16)
    extra_model = {**saved["model"], "trunk.unexpected_extra": torch.zeros(1)}
    with pytest.raises(ur.UnifiedReadoutError, match="cannot attach Smolgen"):
        ur._attach_zero_smolgen({**saved, "model": extra_model}, 16)

    # apply_init with allow_missing_smolgen=True still refuses any missing non-Smolgen trunk weight.
    smolgen_trunk = bs.build_model(**ARCH, smolgen_dim=16)
    base_trunk = bs.build_model(**ARCH)
    base_weights = {k: v.detach().numpy() for k, v in base_trunk.state_dict().items()}
    bs.apply_init(smolgen_trunk, {"weights": base_weights}, allow_missing_smolgen=True)
    missing_trunk = {k: v for k, v in base_weights.items() if k != "card_id"}
    with pytest.raises(bs.BeliefSeqError, match="weights differ from the model"):
        bs.apply_init(smolgen_trunk, {"weights": missing_trunk}, allow_missing_smolgen=True)

    # --init-ckpt trunk check refuses unexpected keys in warm trunk or mismatched weights.
    model_smolgen = ur.build({**ARCH, "smolgen_dim": 16}, READOUT)
    warm_plain = ur.build(ARCH, READOUT)
    warm_plain.trunk.load_state_dict({k: v for k, v in model_smolgen.trunk.state_dict().items()
                                      if k not in bs.SMOLGEN_WEIGHT_NAMES})
    _sg.check_warm_trunk_match(model_smolgen, warm_plain, ur.UnifiedReadoutError)
    bad_warm = SimpleNamespace(trunk=SimpleNamespace(
        state_dict=lambda: {**warm_plain.trunk.state_dict(), "stray_key": torch.zeros(1)},
    ))
    with pytest.raises(ur.UnifiedReadoutError, match="--init-ckpt's trunk is not --init's trunk"):
        _sg.check_warm_trunk_match(model_smolgen, bad_warm, ur.UnifiedReadoutError)

    # Conflicting --smolgen-dim against --init or --scratch-arch smolgen_dim is refused.
    with pytest.raises(ur.UnifiedReadoutError, match="conflicts with --init smolgen_dim=32"):
        _sg.merge_init_smolgen(dict(ARCH), {"smolgen_dim": 32}, 16, error_cls=ur.UnifiedReadoutError)
    with pytest.raises(ur.UnifiedReadoutError, match="conflicts with --scratch-arch smolgen_dim=32"):
        _sg.merge_scratch_smolgen(dict(ARCH), 32, 16, error_cls=ur.UnifiedReadoutError)


def test_smolgen_refuses_joint_declaration_training(world, tmp_path, monkeypatch):
    data = extract_dir(world["store"], tmp_path / "decl-data", calib=0.5, task_clusters=1)
    ckpt = _readout_ckpt(tmp_path, seed=9)
    _, saved = ur.load_checkpoint(str(ckpt))
    smolgen_model = ur._attach_zero_smolgen(saved, 16)
    smolgen_ckpt = tmp_path / "smolgen-init.pt"
    torch.save({"schema": ur.CKPT_SCHEMA, "model": smolgen_model.state_dict(), "config": smolgen_model.config},
               smolgen_ckpt)

    excluded = tmp_path / "excluded.txt"
    excluded.write_text("deck:" + "a" * 64 + "\n")
    excluded_sha = us.sha256_file(excluded)
    fake_leg = [str(tmp_path), str(tmp_path / "terminal.json"), "b" * 64]

    # unified_readout._train refuses --smolgen-dim > 0 when declare training is configured.
    args_ur = ur.build_parser().parse_args([
        "train", "--data", str(data), "--out", str(tmp_path / "ur-out"),
        "--init-readout-ckpt", str(ckpt), "--init-sha256", us.sha256_file(ckpt),
        "--smolgen-dim", "16",
        "--declare-leg", *fake_leg, "--declare-model-sha", "c" * 64,
        "--declare-excluded-keys", str(excluded), excluded_sha, "--declare-weight", "0.5",
    ])
    with pytest.raises(ur.UnifiedReadoutError, match="Smolgen trunk is not supported with joint declaration training"):
        ur._train(args_ur, tmp_path / "ur-out", str(tmp_path / "ur-out" / "status.log"))

    # unified_readout._train also refuses a Smolgen --init-readout-ckpt even without --smolgen-dim.
    monkeypatch.setattr(us, "_open_declare_data", lambda *_a, **_kw: object())
    args_ur_inherited = ur.build_parser().parse_args([
        "train", "--data", str(data), "--out", str(tmp_path / "ur-inherited-out"),
        "--init-readout-ckpt", str(smolgen_ckpt), "--init-sha256", us.sha256_file(smolgen_ckpt),
        "--declare-leg", *fake_leg, "--declare-model-sha", "c" * 64,
        "--declare-excluded-keys", str(excluded), excluded_sha, "--declare-weight", "0.5",
    ])
    with pytest.raises(ur.UnifiedReadoutError, match="Smolgen trunk is not supported with joint declaration training"):
        ur._train(args_ur_inherited, tmp_path / "ur-inherited-out",
                  str(tmp_path / "ur-inherited-out" / "status.log"))

    # unified_seq._train refuses a Smolgen --init checkpoint when declare training is configured.
    smolgen_trunk_ckpt = tmp_path / "smolgen-trunk.pt"
    torch.save({"model": smolgen_model.trunk.state_dict(), "config": smolgen_model.trunk.config}, smolgen_trunk_ckpt)
    args_us = us.build_parser().parse_args([
        "train", "--data", str(data), "--out", str(tmp_path / "us-out"),
        "--init", str(smolgen_trunk_ckpt),
        "--declare-leg", *fake_leg, "--declare-model-sha", "c" * 64,
        "--declare-excluded-keys", str(excluded), excluded_sha, "--declare-weight", "0.5",
    ])
    with pytest.raises(us.UnifiedSeqError, match="Smolgen trunk is not supported with joint declaration training"):
        us._train(args_us, tmp_path / "us-out", str(tmp_path / "us-out" / "status.log"))
