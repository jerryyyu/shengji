"""Unit and integration tests for opt-in RT6+ training recipe upgrades."""
from __future__ import annotations

import json
from types import SimpleNamespace

import numpy as np
import pytest
import torch

from shengji.train import declare_aux as da
from shengji.train import recipe_upgrades as ru
from shengji.train import unified_readout as ur
from test_unified_seq import SMALL, extract_dir, world as world

ARCH = {"d": 32, "heads": 4, "enc_layers": 1, "xattn_layers": 1, "x_hidden": 32, "card_self_attn": True}
READOUT = {"dp": 8, "dc": 12, "width": 24, "hidden": 40, "blocks": 2}


def _tiny_train_batch(model, seed: int = 11):
    rng = np.random.default_rng(seed)
    R, T, B, L = 2, 4, 6, 12
    card_feat_dim = model.trunk.card_feat.in_features
    x_dim = model.trunk.x_mlp[0].in_features
    row_card_dim = model.trunk.row_card.in_features - 4
    tok_f_dim = model.trunk.tok_meta.in_features - 13
    rr = np.array([0, 0, 0, 1, 1, 1], dtype=np.int64)
    leaf_row = np.array([0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5], dtype=np.int64)
    M = rng.random((B, 54, 4)) < 0.5
    M[:, :, 0] = True
    Y = np.zeros((B, 54, 4), dtype=np.float32)
    Y[:, :, 0] = 1.0
    X = np.abs(rng.standard_normal((B, x_dim))).astype(np.float32)
    X[:, :54] = (rng.random((B, 54)) < 0.4).astype(np.float32)
    X[:, 0] = 1.0
    pol = np.zeros((B, 54), dtype=np.float32)
    pol[:, 0] = 1.0
    hand = rng.random((L, 54)) < 0.3
    hand[:, 0] = True
    reply = np.zeros((L, 54), dtype=np.float32)
    reply[:, 0] = 1.0
    has = np.array([True, True, True, False, True, True, True, True, False, True, True, True])
    reply[~has] = 0.0
    scalars = np.zeros((L, 12), dtype=np.float32)
    # Exact n_trick / 4 values (1, 2, 3, 4) and trick-end flags.
    n_tricks = np.array([1, 2, 3, 4, 1, 2, 3, 2, 4, 3, 1, 3], dtype=np.float32)
    scalars[:, 1] = n_tricks / 4.0
    scalars[:, 2] = (n_tricks == 4).astype(np.float32)
    row_w = np.array(
        [
            [0.5, 0.5, 0.5, 0.5, 0.5],
            [1.0, 1.0, 1.0, 1.0, 1.0],
            [2.0, 2.0, 2.0, 2.0, 2.0],
            [0.5, 1.0, 1.5, 2.0, 0.5],
            [1.5, 0.5, 2.0, 1.0, 1.5],
            [2.0, 1.5, 0.5, 1.5, 2.0],
        ],
        dtype=np.float32,
    )
    return {
        "tok_int": np.zeros((R, T, 4), dtype=np.int64),
        "tok_f": np.zeros((R, T, tok_f_dim), dtype=np.float32),
        "tok_cards": np.zeros((R, T, 54), dtype=np.float32),
        "tok_att": np.zeros((R, T, 54), dtype=np.float32),
        "card_feat": np.zeros((R, 54, card_feat_dim), dtype=np.float32),
        "banker": np.array([0, 1], dtype=np.int64),
        "rr": rr,
        "seat": np.array([0, 1, 2, 0, 1, 2], dtype=np.int64),
        "ply": np.array([0, 1, 2, 0, 1, 2], dtype=np.int64),
        "X": X,
        "row_card": np.zeros((B, 54, row_card_dim), dtype=np.float32),
        "M": M,
        "Y": Y,
        "q_target": rng.integers(0, ur.OUTCOME_CLASSES, size=B).astype(np.int64),
        "pol_target": pol,
        "leaf_row": leaf_row,
        "leaf_k": np.arange(L, dtype=np.int64) % 2,
        "leaf_planes": (rng.random((L, 9, 54)) < 0.1).astype(np.float32),
        "leaf_scalars": scalars,
        "leaf_reply": reply,
        "leaf_reply_hand": hand,
        "leaf_has_reply": has,
        "row_w": row_w,
    }


def _polish_part(rng, decisions: int):
    row = np.repeat(np.arange(decisions, dtype=np.int32), 4)
    n = len(row)
    hand = rng.random((n, 54)) < 0.3
    hand[:, 0] = True
    reply = np.zeros((n, 54), dtype=np.uint8)
    reply[:, 0] = 1
    n_trick = np.tile(np.array([1, 2, 3, 4], dtype=np.float32), decisions)
    has = n_trick < 4
    reply[~has] = 0
    scalars = rng.standard_normal((n, 12)).astype(np.float32) * 0.2
    scalars[:, 1] = n_trick / 4.0
    scalars[:, 2] = (n_trick == 4).astype(np.float32)
    return {
        "S": rng.standard_normal((decisions, 54, READOUT["dp"])).astype(np.float16),
        "c": np.abs(rng.standard_normal((decisions, READOUT["dc"]))).astype(np.float16),
        "leaf_row": row,
        "leaf_planes": (rng.random((n, 9, 54)) < 0.1).astype(np.uint8),
        "leaf_scalars": scalars,
        "leaf_target": rng.integers(0, ur.OUTCOME_CLASSES, size=n).astype(np.int16),
        "leaf_reply": reply,
        "leaf_reply_hand": hand,
        "leaf_has_reply": has,
        "leaf_w": rng.choice([0.5, 1.0, 2.0], size=(n, 2)).astype(np.float32),
    }


def test_decoupled_param_groups_splits_norms_biases_and_embeddings():
    torch.manual_seed(0)
    model = ur.build(ARCH, READOUT)
    groups = ru.decoupled_param_groups(model.named_parameters(), lr=1e-3, weight_decay=0.01)
    assert len(groups) == 2
    by_wd = {g["weight_decay"]: {id(p) for p in g["params"]} for g in groups}
    assert set(by_wd) == {0.01, 0.0}
    total = sum(len(g["params"]) for g in groups)
    assert total == len(list(model.parameters()))
    assert by_wd[0.01].isdisjoint(by_wd[0.0])

    named = dict(model.named_parameters())
    assert id(named["trunk.card_id"]) in by_wd[0.0]
    assert id(named["trunk.null_kv"]) in by_wd[0.0]
    assert id(named["trunk.trick_emb.weight"]) in by_wd[0.0]
    assert id(named["readout.out_ln.weight"]) in by_wd[0.0]
    assert id(named["readout.value.bias"]) in by_wd[0.0]
    assert id(named["readout.value.weight"]) in by_wd[0.01]
    assert id(named["readout.stem.weight"]) in by_wd[0.01]


def test_model_ema_update_apply_restore_and_state_dict():
    p = torch.nn.Parameter(torch.tensor([1.0, 2.0]))
    ema = ru.ModelEMA([p], decay=0.9)
    with torch.no_grad():
        p.copy_(torch.tensor([3.0, 6.0]))
    ema.update()
    # First update uses bias-corrected eff = (1 + 1) / (10 + 1) = 2/11.
    expected = (2.0 / 11.0) * torch.tensor([1.0, 2.0]) + (9.0 / 11.0) * torch.tensor([3.0, 6.0])
    assert torch.allclose(ema.shadow[0], expected, atol=1e-6)

    with ema.apply():
        assert torch.allclose(p, expected, atol=1e-6)
    assert torch.allclose(p, torch.tensor([3.0, 6.0]))

    # Restores even if an exception fires inside apply().
    with pytest.raises(RuntimeError), ema.apply():
        raise RuntimeError("boom")
    assert torch.allclose(p, torch.tensor([3.0, 6.0]))

    saved = ema.state_dict()
    ema2 = ru.ModelEMA([torch.nn.Parameter(torch.zeros(2))], decay=0.5)
    ema2.load_state_dict(saved)
    assert ema2.updates == ema.updates
    assert ema2.decay == ema.decay
    assert torch.allclose(ema2.shadow[0], ema.shadow[0])


def test_hl_gauss_targets_and_soft_cross_entropy():
    targets = torch.tensor([0, 100, 203], dtype=torch.long)
    probs = ru.hl_gauss_targets(targets, num_classes=204, sigma=0.75)
    assert probs.shape == (3, 204)
    assert torch.allclose(probs.sum(dim=-1), torch.ones(3), atol=1e-6)
    assert (probs.argmax(dim=-1) == targets).all()
    assert probs[1, 100] > probs[1, 101] > probs[1, 102] > probs[1, 110]

    logits = torch.zeros((3, 204), requires_grad=True)
    ce = ru.soft_cross_entropy(logits, probs)
    assert ce.shape == (3,)
    assert torch.allclose(ce, torch.full((3,), np.log(204.0)), atol=1e-5)
    ce.mean().backward()
    assert torch.isfinite(logits.grad).all()
    assert logits.grad[1, 100] < logits.grad[1, 105]


def test_reply_seat_weights_exact_inverse_multiplicity():
    # One full trick: 1x seat-1, 2x seat-2, 3x seat-3, plus 4x trick-end (has_reply=False).
    n_trick = torch.tensor([1, 2, 2, 3, 3, 3, 4, 4, 4, 4], dtype=torch.float32)
    scalars = torch.zeros((len(n_trick), 12), dtype=torch.float32)
    scalars[:, 1] = n_trick / 4.0
    has = n_trick < 4
    w = ru.reply_seat_weights(scalars, has)
    assert torch.isclose(w[0], torch.tensor(2.0))
    assert torch.allclose(w[1:3], torch.tensor([1.0, 1.0]))
    assert torch.allclose(w[3:6], torch.full((3,), 2.0 / 3.0))
    assert (w[6:] == 0.0).all()
    # Every seat bucket contributes equal total weight (2.0 each), and mean over active leaves is 1.0.
    assert torch.isclose(w[0].sum(), w[1:3].sum())
    assert torch.isclose(w[1:3].sum(), w[3:6].sum())
    assert torch.isclose(w[has].mean(), torch.tensor(1.0))


def test_polish_lr_scale_warmup_and_floor():
    # Default matches plain cosine.
    for step in range(10):
        assert ru.polish_lr_scale(step, 10) == pytest.approx(0.5 * (1.0 + np.cos(np.pi * step / 10)))
    # Linear warmup then cosine to min_lr_ratio.
    assert ru.polish_lr_scale(0, 12, warmup_shards=2, min_lr_ratio=0.1) == pytest.approx(0.5)
    assert ru.polish_lr_scale(1, 12, warmup_shards=2, min_lr_ratio=0.1) == pytest.approx(1.0)
    assert ru.polish_lr_scale(2, 12, warmup_shards=2, min_lr_ratio=0.1) == pytest.approx(1.0)
    assert ru.polish_lr_scale(12, 12, warmup_shards=2, min_lr_ratio=0.1) == pytest.approx(0.1)


def test_fit_value_temperature_recovers_calibration_scale():
    rng = np.random.default_rng(7)
    true_logits = rng.standard_normal((2000, 16)) * 1.5
    probs = np.exp(true_logits - true_logits.max(axis=1, keepdims=True))
    probs /= probs.sum(axis=1, keepdims=True)
    targets = np.array([rng.choice(16, p=p) for p in probs], dtype=np.int64)

    # Overconfident logits (2x too sharp) -> optimal temperature near 2.0.
    t_over = ru.fit_value_temperature(true_logits * 2.0, targets)
    assert 1.75 < t_over < 2.25

    # Underconfident logits (0.5x too flat) -> optimal temperature near 0.5.
    t_under = ru.fit_value_temperature(true_logits * 0.5, targets)
    assert 0.42 < t_under < 0.58


def test_normalize_corpus_weights_and_microbatch_parity():
    torch.manual_seed(3)
    model = ur.build(ARCH, READOUT)
    batch = _tiny_train_batch(model)
    tb = {k: torch.from_numpy(v) for k, v in batch.items()}
    scaled_tb = dict(tb, row_w=tb["row_w"] * 3.0)

    base_args = SimpleNamespace(
        belief_weight=1.0, q_weight=1.0, policy_weight=0.2, value_weight=1.0, reply_weight=0.2,
        normalize_corpus_weights=False, end_of_trick_value_only=False,
        ordinal_sigma=0.5, balance_reply_seats=True, bf16=False, microbatch_rounds=1,
    )
    norm_args = SimpleNamespace(**{**vars(base_args), "normalize_corpus_weights": True, "end_of_trick_value_only": True})

    L1 = ur.losses(model, tb, ordinal_sigma=0.5, balance_reply_seats=True)
    L3 = ur.losses(model, scaled_tb, ordinal_sigma=0.5, balance_reply_seats=True)
    assert torch.isclose(ur.objective(L3, base_args), ur.objective(L1, base_args) * 3.0, rtol=1e-5)
    assert torch.isclose(ur.objective(L3, norm_args), ur.objective(L1, norm_args), rtol=1e-5)

    # Full-batch vs microbatch gradient parity with all new flags active.
    model.zero_grad()
    ur.objective(ur.losses(model, tb, ordinal_sigma=0.5, balance_reply_seats=True), norm_args).backward()
    full_grads = [p.grad.detach().clone() for p in model.parameters() if p.grad is not None]

    model.zero_grad()
    ur._backward_batch(model, batch, torch.device("cpu"), norm_args)
    micro_grads = [p.grad.detach().clone() for p in model.parameters() if p.grad is not None]
    assert len(full_grads) == len(micro_grads)
    for g_full, g_micro in zip(full_grads, micro_grads, strict=True):
        assert torch.allclose(g_full, g_micro, atol=1e-5, rtol=1e-4)


def test_normalized_objective_fractional_single_reply_weight_full_and_microbatch():
    # Exact single-reply check: fractional weight 0.25 must not clamp denominator up to 1.0.
    reply_only_args = SimpleNamespace(
        belief_weight=0.0, q_weight=0.0, policy_weight=0.0, value_weight=0.0, reply_weight=1.0,
        normalize_corpus_weights=True, end_of_trick_value_only=False,
        ordinal_sigma=0.0, balance_reply_seats=False, bf16=False, microbatch_rounds=1,
    )
    for w_reply in (1.0, 0.25):
        L_syn = {
            "belief_sum": torch.tensor(0.0), "belief_n": torch.tensor(1.0),
            "q_sum": torch.tensor(0.0), "p_sum": torch.tensor(0.0), "rows": torch.tensor(1.0),
            "v_sum": torch.tensor(0.0), "leaves": torch.tensor(1.0),
            "ve_sum": torch.tensor(0.0), "ends": torch.tensor(1.0),
            "r_sum": torch.tensor(4.0), "r_sum_w": torch.tensor(4.0 * w_reply),
            "replies": torch.tensor(1.0), "replies_wsum": torch.tensor(w_reply),
        }
        assert torch.isclose(ur.objective(L_syn, reply_only_args), torch.tensor(4.0), atol=1e-6)

    # Full-batch and microbatch gradient invariance on a single-reply batch with weight 0.25 vs 1.0.
    torch.manual_seed(5)
    model = ur.build(ARCH, READOUT)
    base_batch = _tiny_train_batch(model, seed=17)
    # Keep exactly one active reply leaf so replies_wsum == 0.25 (< 1.0).
    base_batch["leaf_has_reply"][:] = False
    base_batch["leaf_has_reply"][0] = True
    base_batch["leaf_reply"][:] = 0.0
    base_batch["leaf_reply"][0, 0] = 1.0
    base_batch["row_w"][:] = 1.0
    frac_batch = {k: v.copy() for k, v in base_batch.items()}
    frac_batch["row_w"][:, 4] = 0.25

    tb_one = {k: torch.from_numpy(v) for k, v in base_batch.items()}
    tb_frac = {k: torch.from_numpy(v) for k, v in frac_batch.items()}
    val_one = ur.objective(ur.losses(model, tb_one), reply_only_args)
    val_frac = ur.objective(ur.losses(model, tb_frac), reply_only_args)
    assert torch.isclose(val_one, val_frac, rtol=1e-5, atol=1e-5)

    model.zero_grad()
    ur._backward_batch(model, base_batch, torch.device("cpu"), reply_only_args)
    grads_one = [p.grad.detach().clone() for p in model.parameters() if p.grad is not None]

    model.zero_grad()
    ur._backward_batch(model, frac_batch, torch.device("cpu"), reply_only_args)
    grads_frac = [p.grad.detach().clone() for p in model.parameters() if p.grad is not None]
    for g1, g2 in zip(grads_one, grads_frac, strict=True):
        assert torch.allclose(g1, g2, atol=1e-5, rtol=1e-4)


def test_polish_default_identity_and_opt_in_recipe_resume(tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    torch.manual_seed(0)
    m = ur.build(ARCH, READOUT)
    ckpt = tmp_path / "init.pt"
    torch.save({"schema": ur.CKPT_SCHEMA, "model": m.state_dict(), "config": m.config}, ckpt)
    rng = np.random.default_rng(19)
    parts = [_polish_part(rng, 24) for _ in range(2)]
    for i, part in enumerate(parts):
        np.savez(cache / f"train-{i:04d}.npz", **part)
    np.savez(cache / "calib-0000.npz", **{k: v for k, v in parts[0].items() if k != "leaf_w"})
    (cache / "DONE.0").write_text(json.dumps({"groups": 2, "chunks": 2}))

    # Default-OFF polish adds none of the new opt-in keys to saved["run"]["polish"].
    out_plain = tmp_path / "plain"
    assert ur.main([
        "polish", "--ckpt", str(ckpt), "--cache", str(cache), "--out", str(out_plain),
        "--epochs", "1", "--lr", "3e-3", "--batch", "32", "--threads", "2", "--seed", "1",
    ]) == 0
    plain_saved = torch.load(out_plain / "best.pt", weights_only=False)
    for key in ("decoupled_wd", "ema_decay", "normalize_corpus_weights",
                "ordinal_sigma", "balance_reply_seats", "warmup_shards", "min_lr_ratio"):
        assert key not in plain_saved["run"]["polish"]

    # Opt-in polish with all new recipe flags + epoch-checkpoint resume.
    out_opt = tmp_path / "opt"
    opt_argv = [
        "polish", "--ckpt", str(ckpt), "--cache", str(cache), "--out", str(out_opt),
        "--epochs", "2", "--lr", "3e-3", "--batch", "32", "--threads", "2", "--seed", "1",
        "--epoch-checkpoint", "--decoupled-wd", "--ema-decay", "0.85",
        "--normalize-corpus-weights", "--ordinal-sigma", "0.5", "--balance-reply-seats",
        "--warmup-shards", "1", "--min-lr-ratio", "0.1",
    ]
    assert ur.main(opt_argv) == 0
    opt_saved = torch.load(out_opt / "best.pt", weights_only=False)
    p_run = opt_saved["run"]["polish"]
    assert p_run["decoupled_wd"] is True
    assert p_run["ema_decay"] == pytest.approx(0.85)
    assert p_run["normalize_corpus_weights"] is True
    assert p_run["ordinal_sigma"] == pytest.approx(0.5)
    assert p_run["balance_reply_seats"] is True
    assert p_run["warmup_shards"] == 1
    assert p_run["min_lr_ratio"] == pytest.approx(0.1)

    # Check that polish-checkpoint.pt persisted EMA shadow weights.
    prog = torch.load(out_opt / ur.POLISH_CHECKPOINT, weights_only=True)
    assert "ema" in prog and prog["ema"]["updates"] > 0


def test_declare_aux_regret_loss_and_shuffled_batches(monkeypatch):
    # Synthetic rows with known W64 values to test regret penalty cleanly without real deal fixtures.
    torch.manual_seed(0)
    trunk = ur.build(ARCH, READOUT).trunk
    head = da.make_head(trunk.config, 16)
    fake_feat = torch.randn(3, head[0].in_features, requires_grad=True)
    monkeypatch.setattr(da, "ballot_features", lambda _t, _r: [fake_feat])

    row = {
        "candidates": [{"cards": [0]}, {"cards": [1]}, {"cards": [2]}],
        "choice": [0],
        "values": [0.20, 0.15, -0.40],
    }
    ce_plain, mse_plain, n = da.auxiliary_loss_terms(trunk, head, [row], regret_weight=0.0)
    ce_reg, mse_reg, n2 = da.auxiliary_loss_terms(trunk, head, [row], regret_weight=1.0)
    assert n == n2 == 3
    assert torch.isclose(mse_plain, mse_reg)
    assert float(ce_reg.detach()) > float(ce_plain.detach())
    (ce_reg + mse_reg).backward()
    assert fake_feat.grad is not None and torch.isfinite(fake_feat.grad).all()

    # Deterministic per-epoch shuffling & unique_prefix alignment.
    class _FakeLeg:
        def __init__(self, n_deals: int):
            self.keys = [f"deal-{i}" for i in range(n_deals)]

        def read(self, idx: int):
            return {"key": self.keys[idx], "rows": [idx]}

    leg = _FakeLeg(8)
    batches = object.__new__(da.JointLabelBatches)
    batches.deals_per_step = 2
    batches.split = {"calib": 0.0, "test": 0.0}
    batches.shuffle_seed = 7
    batches._epoch_orders = {}
    batches.locations = [(leg, i) for i in range(8)]

    epoch0, cursor = [], 0
    for _ in range(4):
        rows, cursor = batches.read(cursor)
        epoch0.extend(rows)
    epoch1 = []
    for _ in range(4):
        rows, cursor = batches.read(cursor)
        epoch1.extend(rows)

    assert sorted(epoch0) == list(range(8))
    assert sorted(epoch1) == list(range(8))
    assert epoch0 != list(range(8))
    assert epoch0 != epoch1

    exposed = [rec["rows"][0] for rec in batches.unique_prefix(5, guard=lambda: None)]
    assert exposed == epoch0[:5]


@pytest.mark.parametrize("decoupled", [False, True])
def test_readout_resume_from_unmarked_optimizer_groups_keeps_warmup_frozen(world, tmp_path, decoupled):
    from shengji.ai import belief_numpy as bn
    from shengji.train import belief_seq as bs, unified_seq as us

    data = extract_dir(world["store"], tmp_path / "warmup-data", calib=0.5, task_clusters=1)
    assert len(us.entries_for([str(data)], "train")) >= 2
    torch.manual_seed(0)
    trunk = bs.build_model(**SMALL)
    init = tmp_path / "warmup-init.npz"
    bn.save_package(init, trunk.config, {k: v.detach().numpy() for k, v in trunk.state_dict().items()},
                    {"temperature": 1.0})
    out = tmp_path / "warmup"
    out.mkdir()
    (out / "STOP").touch()
    argv = ["train", "--data", str(data), "--init", str(init), "--out", str(out),
            "--threads", "1", "--loader-threads", "1", "--rounds-per-batch", "1",
            "--buffer-chunks", "1", "--head-warmup-buffers", "100", "--save-every", "0"]
    if decoupled:
        argv.append("--decoupled-wd")
    assert ur.main(argv) == 3
    checkpoint = out / "checkpoint.pt"
    first = torch.load(checkpoint, weights_only=False)
    assert first["state"]["buffer"] == 1

    # Older checkpoints have optimizer state but no warmup role metadata.
    for group in first["opt"]["param_groups"]:
        group.pop("freeze_in_warmup", None)
    torch.save(first, checkpoint)

    assert ur.main(argv) == 0
    assert "RESUME epoch 0 buffer 1" in (out / "status.log").read_text()
    resumed = torch.load(checkpoint, weights_only=False)
    frozen = [name for name in first["model"] if name.startswith(("trunk.", "q_head.", "p_head."))]
    readout = [name for name in first["model"] if name.startswith("readout.")]
    assert frozen and readout
    assert all(torch.equal(first["model"][name], resumed["model"][name]) for name in frozen)
    assert any(not torch.equal(first["model"][name], resumed["model"][name]) for name in readout)
    assert all("freeze_in_warmup" not in group for group in resumed["opt"]["param_groups"])
