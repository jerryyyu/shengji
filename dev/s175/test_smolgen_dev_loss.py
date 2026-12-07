import json
from types import SimpleNamespace

import numpy as np
import pytest
import torch

from shengji.train import unified_readout as ur

import heldout_loss
import post_fit
import r55_fit_inputs
import smolgen_dev_loss
from test_r55_fit_inputs import _fit_status, _readout_ckpt, _seal_leg, _write


@pytest.fixture
def paired_smolgen_fits(tmp_path, monkeypatch):
    monkeypatch.setattr(r55_fit_inputs, "LEG_DEALS", 4)
    monkeypatch.setattr(r55_fit_inputs, "LEG_ROUNDS", 8)
    fleet = tmp_path / "fleet"
    reserve, number, seed, _ = next(r55_fit_inputs.legs(fleet))
    _seal_leg(reserve, number, seed, materialize=True, deals=4)
    pin = r55_fit_inputs._leg_pins(reserve, number, seed, heldout_loss.us.OutcomeIndex())
    pins = tmp_path / "r55-inputs.json"
    pin_sha = _write(pins, {reserve.name: pin})
    initializer = "a" * 64
    split = tmp_path / "other-extract"
    source = tmp_path / "other-store"
    _write(split / "manifest.json", {"stores": [str(source)]})
    _write(source / "manifest.json", {"seed0": 1000, "clusters": 2})

    checkpoint = _readout_ckpt(tmp_path)
    recipe = {"data": [str(split)], "calib_data": [str(split)], "store_map": [], "epochs": 1}
    saved = torch.load(checkpoint, weights_only=True)
    saved["epoch"] = 1

    smolgen_model = ur._attach_zero_smolgen(saved, smolgen_dim=16)
    smolgen_saved = {
        "schema": ur.CKPT_SCHEMA,
        "model": smolgen_model.state_dict(),
        "config": smolgen_model.config,
        "epoch": 1,
    }

    fits = []
    settings = []
    for arm, smolgen_dim, payload in (("control", 0, saved), ("treatment", 16, smolgen_saved)):
        fit = tmp_path / arm
        run = {**recipe, **({"smolgen_dim": smolgen_dim} if smolgen_dim else {})}
        _write(fit / "run.json", run)
        torch.save({**payload, "run": run}, fit / "best.pt")
        _fit_status(fit, initializer)
        status = fit / "status.log"
        start, done = status.read_text().splitlines()
        status.write_text(f"{start}\n2026-01-01T00:00:00Z EPOCH 1 train {{}} calib {{}} steps=16 (0s)\n{done}\n")
        fits.append(fit)
        settings.append(post_fit.settings_digest(run))

    args = [
        "--fleet", str(fleet),
        "--reserve-leg", reserve.name,
        "--r55-inputs", str(pins),
        "--r55-inputs-sha256", pin_sha,
        "--control", str(fits[0]),
        "--treatment", str(fits[1]),
        "--fit-settings-sha256", *settings,
        "--init-sha256", initializer,
        "--max-rows", "10000",
        "--timing-roots", "4",
        "--timing-repeats", "4",
    ]
    return args, fits, reserve, source, checkpoint


@pytest.mark.parametrize("batch_size", [1, 2])
def test_real_sealed_extract_scores_zero_init_smolgen_and_times_matched_roots(paired_smolgen_fits, capsys, batch_size):
    args, _, reserve, _, control_ckpt = paired_smolgen_fits
    smolgen_dev_loss.main([*args, "--timing-batch-size", str(batch_size)])
    report = json.loads(capsys.readouterr().out)
    assert report["schema"] == "shengji-smolgen-attention-bias-dev-v2"
    assert report["status"] == "DIAGNOSTIC"
    assert report["smolgen_dim"] == 16
    assert report["deals"] == 4
    assert report["optimizer_steps_by_epoch"] == [16]
    assert len(report["deal_hashes_sha256"]) == 64
    # Zero-init Smolgen produces exact control-equivalent losses on every head.
    assert report["leaf_value_relative_reduction"] == pytest.approx(0.0, abs=1e-6)
    assert report["one_sided_80pct_lower"] == pytest.approx(0.0, abs=1e-6)
    assert not report["loss_threshold_met"]
    assert not report["proxy_threshold_met"]
    for head in ("belief", "q", "policy", "value", "reply"):
        stats = report["heads"][head]
        assert stats["targets"] > 0
        assert stats["baseline_loss"] == pytest.approx(stats["candidate_loss"], abs=1e-5)
    timing = report["inference_timing"]
    assert timing["roots"] == 4
    assert timing["batch_size"] == batch_size
    assert timing["repeats"] == 4
    assert timing["matched_invocations"] == 16 // batch_size
    assert timing["p95_ratio"] > 0.0

    # Verify zero-init helper directly on a batch from the sealed extract.
    extract = reserve / "rt4-extract"
    index = heldout_loss.us.OutcomeIndex()
    entries = heldout_loss.us.entries_for([str(extract)], "train")
    part = heldout_loss.us.load_unified_part(entries[0], heldout_loss.bs._Verified(), index)
    rr, rows = next(heldout_loss.bs.round_batches(part, 2, None))
    batch = ur.make_batch(part, rr, rows)
    diffs = smolgen_dev_loss.verify_zero_init_parity(control_ckpt, 16, batch)
    assert max(diffs.values()) <= 1e-5

    # verify_zero_init_parity refuses non-zero divergence above atol.
    with pytest.raises(ValueError, match="zero-init parity failed"):
        smolgen_dev_loss.verify_zero_init_parity(control_ckpt, 16, batch, atol=-1.0)


def test_refuses_production_holdout_before_fit_or_reserve_access(paired_smolgen_fits):
    args, _, _, _, _ = paired_smolgen_fits
    args[args.index("--reserve-leg") + 1] = "codex-r55-tranche5-leg09-v1"
    with pytest.raises(SystemExit, match="2"):
        smolgen_dev_loss.main(args)


@pytest.mark.parametrize(("reason", "message"), [
    ("overlapping_store", "overlaps the reserved leg"),
    ("row_cap", "above the declared cap"),
    ("optimizer_steps", "differing only in smolgen_dim"),
])
def test_refuses_invalid_smolgen_comparison_before_scoring(paired_smolgen_fits, monkeypatch, reason, message):
    args, fits, _, store, _ = paired_smolgen_fits
    if reason == "overlapping_store":
        _write(store / "manifest.json", {"seed0": r55_fit_inputs.TRANCHE_SEEDS[0], "clusters": 4})
    elif reason == "row_cap":
        args[args.index("--max-rows") + 1] = "1"
    else:
        status = fits[1] / "status.log"
        status.write_text(status.read_text().replace("steps=16", "steps=15"))
    monkeypatch.setattr(smolgen_dev_loss.held, "clustered_losses", lambda *_a, **_kw: pytest.fail("reserve scored"))
    with pytest.raises(ValueError, match=message):
        smolgen_dev_loss.main(args)


def test_preregistered_leaf_value_gate_and_deal_bootstrap():
    val_col = list(heldout_loss.LOSSES).index("value")
    sums = np.zeros((4, 2, len(heldout_loss.LOSSES)))
    counts = np.ones((4, len(heldout_loss.LOSSES)), dtype=int)
    sums[:, 0, val_col] = [10.0, 20.0, 30.0, 40.0]
    sums[:, 1, val_col] = sums[:, 0, val_col] * 0.985
    measured = smolgen_dev_loss._proxy(sums, counts)
    assert measured["leaf_value_relative_reduction"] == pytest.approx(0.015)
    assert measured["one_sided_80pct_lower"] == pytest.approx(0.015)
    assert measured["loss_threshold_met"]

    # One exceptional deal meets the point bar, but the 80% deal bootstrap LB fails.
    sums[:, 1, val_col] = sums[:, 0, val_col]
    sums[-1, 1, val_col] *= 0.9
    measured = smolgen_dev_loss._proxy(sums, counts)
    assert measured["leaf_value_relative_reduction"] == pytest.approx(0.04)
    assert measured["one_sided_80pct_lower"] == 0.0
    assert not measured["loss_threshold_met"]


@pytest.mark.parametrize(("histories", "message"), [
    ([(), (), ()], "whole fixed-size batches"),
    ([(), (1,)], "first-lead roots"),
])
def test_batched_timing_refuses_ineligible_roots_before_inference(histories, message):
    def model(smolgen_dim):
        config = dict.fromkeys(smolgen_dev_loss.bn.CONFIG_KEYS, 1)
        config["smolgen_dim"] = smolgen_dim
        return SimpleNamespace(
            trunk=SimpleNamespace(config=config),
            first_lead_card_states=lambda _: pytest.fail("timing reached inference"),
        )

    roots = [{"tok_int": history} for history in histories]
    with pytest.raises(ValueError, match=message):
        smolgen_dev_loss.measure_inference_timing(
            model(0), model(16), roots, repeats=4, batch_size=2,
        )


@pytest.mark.parametrize("batch_size", [1, 2])
def test_equal_panel_totals_do_not_hide_slow_inference_invocations(monkeypatch, batch_size):
    ticks = 0
    calls = []

    class Model:
        def __init__(self, arm, costs):
            self.arm = arm
            self.costs = costs
            config = dict.fromkeys(smolgen_dev_loss.bn.CONFIG_KEYS, 1)
            config["smolgen_dim"] = arm * 16
            self.trunk = SimpleNamespace(config=config, encode_history=lambda root: root)

        def card_states(self, root, encoded):
            self.charge(root)
            return root, encoded

        def first_lead_card_states(self, roots):
            self.charge(roots[0])
            return roots, roots

        def charge(self, root):
            nonlocal ticks
            ticks += self.costs[root["group"]]
            calls.append((self.arm, "trunk", root["group"]))

        def policy_from_states(self, q):
            calls.append((self.arm, "policy", q["group"]))

        def decision_cache(self, q, g):
            calls.append((self.arm, "cache", q["group"]))

    monkeypatch.setattr(smolgen_dev_loss, "perf_counter_ns", lambda: ticks)
    roots = [{"group": group, "tok_int": ()} for group in (0, 1) for _ in range(batch_size)]
    report = smolgen_dev_loss.measure_inference_timing(
        Model(0, (200, 200)), Model(1, (350, 50)), roots, repeats=4, batch_size=batch_size,
    )
    assert report["matched_invocations"] == 8
    assert report["p95_ratio"] == 1.75
    assert report["timing_threshold_met"] is False
    for arm in (0, 1):
        for group in (0, 1):
            assert calls.count((arm, "trunk", group)) == 5
            assert calls.count((arm, "policy", group)) == 5 * batch_size
            assert calls.count((arm, "cache", group)) == 5 * batch_size


def test_paired_trunk_config_and_timing_arm_config_refusals():
    # Paired reader refuses mismatched base trunk, heads, or readout configs.
    base_cfg = {
        "trunk": {"d": 32, "heads": 4, "enc_layers": 1, "xattn_layers": 1, "x_hidden": 32, "card_self_attn": True},
        "heads": {"q_hidden": 64},
        "readout": {"width": 24},
    }
    left = {"run": {"epochs": 1}, "epoch": 1, "config": base_cfg}
    bad_trunk_right = {
        "run": {"epochs": 1, "smolgen_dim": 16},
        "epoch": 1,
        "config": {**base_cfg, "trunk": {**base_cfg["trunk"], "d": 64, "smolgen_dim": 16}},
    }
    with pytest.raises(ValueError, match="paired trunk configs differing only in smolgen_dim"):
        smolgen_dev_loss._check_paired_smolgen_fits(left, bad_trunk_right, control_steps=[16], treatment_steps=[16])

    # Timing refuses mismatched base trunks or wrong control/treatment smolgen_dim.
    def _pkg(d=32, smolgen_dim=0):
        cfg = dict.fromkeys(smolgen_dev_loss.bn.CONFIG_KEYS, 1)
        cfg["d"] = d
        cfg["smolgen_dim"] = smolgen_dim
        return SimpleNamespace(trunk=SimpleNamespace(config=cfg))

    roots = [{"tok_int": ()}]
    for c_pkg, t_pkg in (
        (_pkg(d=32, smolgen_dim=0), _pkg(d=64, smolgen_dim=16)),
        (_pkg(d=32, smolgen_dim=16), _pkg(d=32, smolgen_dim=16)),
        (_pkg(d=32, smolgen_dim=0), _pkg(d=32, smolgen_dim=0)),
    ):
        with pytest.raises(ValueError, match="equal base trunk"):
            smolgen_dev_loss.measure_inference_timing(c_pkg, t_pkg, roots, repeats=4, batch_size=1)
