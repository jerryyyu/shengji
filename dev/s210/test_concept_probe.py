import hashlib
import json
from pathlib import Path
import sys

import numpy as np
import pytest
import torch

# The shared unified fixtures import their sibling test modules by bare name.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server" / "tests"))

from dev.s210 import concept_probe as cp
from shengji.engine.cards import Ordering
from shengji.rl.encode import CARD_INDEX
from shengji.train import belief_history as bh
from shengji.train import belief_seq as bs
from shengji.train import unified_readout as ur
from shengji.train import unified_seq as us
from tests.test_unified_readout import _readout_ckpt
from tests.test_unified_seq import extract_dir, synthetic_cluster, write_store


def _hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _leg(base, seeds):
    store = write_store(base / "store", [synthetic_cluster(seed) for seed in seeds])
    labels = extract_dir(store, base / "rt4-extract", calib=.25, test=.25)
    return [str(base), _hash(labels / "manifest.json"), _hash(labels / "hist/manifest.json"),
            _hash(store / "manifest.json")]


@pytest.fixture(scope="module")
def legs(tmp_path_factory):
    base = tmp_path_factory.mktemp("s210")
    ckpt = _readout_ckpt(base)
    return {"ckpt": ckpt, "sha": _hash(ckpt), "fit": _leg(base / "leg09", range(901, 905)),
            "eval": _leg(base / "leg10", range(905, 909)), "base": base}


def _argv(legs, out, *, holdouts=None, sha=None, max_rows=100000):
    holdouts = [legs["fit"], legs["eval"]] if holdouts is None else holdouts
    argv = ["--checkpoint", str(legs["ckpt"]), "--checkpoint-sha256", sha or legs["sha"],
            "--max-rows", str(max_rows), "--device", "cpu", "--out", str(out)]
    for holdout in holdouts:
        argv += ["--holdout", *holdout]
    return argv


def _parts(leg_root):
    extract = str(Path(leg_root) / "rt4-extract")
    entries = [entry for split in ("train", "calib", "test") for entry in us.entries_for([extract], split)]
    index = us.OutcomeIndex()
    return [us.load_unified_part(entry, bs._Verified(), index) for entry in entries]


def _whole_batch(part):
    rounds = np.unique(part["row_round"])
    rows = np.arange(len(part["X"]))
    return rows, bs.make_batch(part, rounds, rows)


# ------------------------------------------------------------------ concepts by hand

def _counts(cards):
    out = np.zeros(54, np.float32)
    for card in cards:
        out[CARD_INDEX[card]] += 1
    return out


def _planes(*seats):
    planes = np.zeros((1, 9, 54), np.float32)
    for i, cards in enumerate(seats):
        planes[0, i] = _counts(cards)
    return planes


HAND = ["SA", "SA", "S2", "H3", "H4", "LJ", "LJ", "D5"]
OTHERS = (["C3"], [], ["H2"])


@pytest.mark.parametrize(("trump_suit", "expected"), [
    # spades trump, rank 2: SA SA S2 LJ LJ are trump; side suits H D C
    ("S", {"trump_count": 5, "voids": 1 + 2 + 3 + 3, "pair_count": 2, "longest_side_suit": 2}),
    # no-trump, rank 2: S2 LJ LJ are trump; side suits S H D C
    (None, {"trump_count": 3, "voids": 1 + 3 + 4 + 4, "pair_count": 2, "longest_side_suit": 2}),
])
def test_card_concepts_match_a_hand_count(trump_suit, expected):
    feat = bh.card_features(Ordering(trump_suit, "2"))[None]
    got = cp.card_concepts(_planes(HAND, *OTHERS), feat)
    assert {key: int(value[0]) for key, value in got.items()} == expected


def test_kitty_cards_do_not_count_toward_voids_or_the_hand():
    feat = bh.card_features(Ordering("S", "2"))[None]
    planes = _planes(HAND, *OTHERS)
    planes[0, 4] = _counts(["CA", "CA", "DK"])
    planes[0, 5] = _counts(["CK"])
    got = cp.card_concepts(planes, feat)
    assert int(got["voids"][0]) == 9 and int(got["trump_count"][0]) == 5


def _leaf_case(*, attacker_points, trick_points, winner, actor_attacks):
    scalars = ur.leaf_scalars([1], [4], [trick_points], [winner], [winner])
    x = np.zeros((1, cp.IS_ATTACKER_COL + 1), np.float32)
    x[0, cp.ATTACKER_POINTS_COL] = attacker_points / 200.0
    x[0, cp.IS_ATTACKER_COL] = float(actor_attacks)
    batch = {"X": x, "seat": np.array([1 if actor_attacks else 0]), "banker": np.array([0]), "rr": np.array([0]),
             "card_feat": bh.card_features(Ordering("S", "2"))[None]}
    leaves = {"row": np.array([0]), "scalars": scalars, "planes": _planes(HAND, *OTHERS)}
    return batch, leaves


@pytest.mark.parametrize(("before", "trick", "winner", "attacks", "threshold", "lead"), [
    (75, 20, 1, True, 5, 0),     # a defender won: attackers stay at 75
    (75, 20, 2, True, 25, 1),    # the actor's partner (an attacker) won: 95
    (75, 20, 1, False, 25, 0),   # the actor defends and an attacker won: 95
    (60, 20, 0, True, 40, 1),    # exactly 80: a full 40 to the next threshold
    (0, 0, 3, False, 40, 0),
])
def test_points_to_threshold_and_lead_control_by_hand(before, trick, winner, attacks, threshold, lead):
    batch, leaves = _leaf_case(attacker_points=before, trick_points=trick, winner=winner, actor_attacks=attacks)
    got = cp.leaf_concepts(batch, leaves)
    assert int(got["points_to_threshold"][0]) == threshold
    assert int(got["lead_control"][0]) == lead
    assert int(got["trump_count"][0]) == 5


def test_leaf_concepts_refuse_inconsistent_inputs():
    batch, leaves = _leaf_case(attacker_points=75, trick_points=20, winner=1, actor_attacks=True)
    with pytest.raises(ValueError, match="disagrees with the round's banker"):
        cp.leaf_concepts({**batch, "banker": np.array([1])}, leaves)
    mid = {**leaves, "scalars": ur.leaf_scalars([1], [3], [20], [1], [2])}
    with pytest.raises(ValueError, match="trick-end leaves only"):
        cp.leaf_concepts(batch, mid)
    batch["X"][0, cp.ATTACKER_POINTS_COL] = 77 / 200.0
    with pytest.raises(ValueError, match="multiples of five"):
        cp.leaf_concepts(batch, leaves)


# ------------------------------------------------------------------ statistics and the bar

def test_ridge_recovers_a_linear_concept_and_not_noise():
    rng = np.random.default_rng(0)
    h_fit, h_eval = rng.normal(size=(400, 12)), rng.normal(size=(300, 12))
    w = rng.normal(size=12)
    assert cp.ridge_r2(h_fit, h_fit @ w + 3, h_eval=h_eval, y_eval=h_eval @ w + 3) > 0.999
    assert cp.ridge_r2(h_fit, rng.normal(size=400), h_eval=h_eval, y_eval=rng.normal(size=300)) < 0.1
    assert cp.ridge_r2(h_fit, h_fit @ w, h_eval=h_eval, y_eval=np.ones(300)) is None


def test_bin_map_clips_to_sixteen_bins_and_fills_empty_bins_with_the_mean():
    mapping = cp.bin_map(np.array([0, 0, 2, 15, 30]), np.array([1.0, 3.0, 5.0, 7.0, 9.0]))
    assert mapping.shape == (16,)
    assert mapping[0] == 2.0 and mapping[2] == 5.0 and mapping[15] == 8.0
    assert mapping[1] == pytest.approx(5.0)


def test_residual_share_and_its_bootstrap_on_synthetic_deals():
    rng = np.random.default_rng(1)
    deals = np.repeat(np.arange(200, dtype=np.uint64), 5)
    concept = rng.integers(0, 4, size=len(deals))
    nll = 2.0 + 0.5 * concept + rng.normal(scale=0.2, size=len(deals))
    fit = {"deal": deals, "nll": nll, "x": concept, "h": rng.normal(size=(len(deals), 4))}
    held_out = {"deal": deals + 1000, "nll": nll[::-1].copy(), "x": concept[::-1].copy(),
                "h": rng.normal(size=(len(deals), 4))}
    result = cp.concept_result("x", fit, held_out)
    assert result["share"] > 0.5 and result["lb80"] > 0.5
    assert result["lb80"] == cp.concept_result("x", fit, held_out)["lb80"]
    shuffled = {**held_out, "nll": rng.permutation(held_out["nll"])}
    assert cp.concept_result("x", fit, shuffled)["lb80"] < 0.05


def _result(r2, share, lb80):
    return {"r2": r2, "share": share, "lb80": lb80}


def test_the_bar_needs_two_concepts_each_clearing_all_three_parts():
    passing = {"a": _result(0.2, 0.06, 0.01), "b": _result(0.49, 0.05, 0.001), "c": _result(0.9, 0.5, 0.4)}
    assert cp.verdict(passing) == {"clearing_concepts": ["a", "b"], "pass_bar_met": True}
    for broken in (_result(0.5, 0.06, 0.01), _result(0.2, 0.049, 0.01), _result(0.2, 0.06, 0.0),
                   _result(None, 0.06, 0.01)):
        verdict = cp.verdict({**passing, "b": broken})
        assert verdict == {"clearing_concepts": ["a"], "pass_bar_met": False}


# ------------------------------------------------------------------ the hidden layer

def _real_batch(legs):
    part = _parts(legs["fit"][0])[0]
    _, batch = _whole_batch(part)
    leaves = ur.leaf_batch(batch)
    return us.to_device({**batch, **{f"leaf_{key}": value for key, value in leaves.items()}}, "cpu")


def test_the_hook_reads_the_layer_the_value_head_reads(legs, monkeypatch):
    model, _ = ur.load_checkpoint(legs["ckpt"])
    tb = _real_batch(legs)
    with torch.no_grad():
        h, logits = cp.hidden_and_logits(model, tb)
        served = model(tb)["leaf_value"]
    weight = model.readout.value.weight.detach().numpy().astype(np.float64)
    bias = model.readout.value.bias.detach().numpy().astype(np.float64)
    np.testing.assert_allclose(h.numpy().astype(np.float64) @ weight.T + bias, served.numpy(), atol=1e-5)
    assert torch.equal(logits, served)
    assert h.shape == (len(served), model.config["readout"]["width"])
    monkeypatch.setattr(cp, "HIDDEN_LAYER", "stem")
    with torch.no_grad(), pytest.raises(ValueError, match="does not read the captured hidden layer"):
        cp.hidden_and_logits(model, tb)


def test_concepts_agree_with_the_next_decision_on_real_rounds(legs):
    checked = 0
    for part in _parts(legs["fit"][0]):
        _, batch = _whole_batch(part)
        leaves = ur.leaf_batch(batch)
        end = leaves["scalars"][:, 2] == 1
        ends = {key: value[end] for key, value in leaves.items()}
        got = cp.leaf_concepts(batch, ends)
        x, seat, rr, ply = batch["X"], batch["seat"], batch["rr"], batch["ply"]
        x_attacks = x[:, cp.IS_ATTACKER_COL] == 1
        points = cp.attacker_points(x[ends["row"]], ends["scalars"], x_attacks[ends["row"]])
        at = {(int(r), int(p)): i for i, (r, p) in enumerate(zip(rr, ply, strict=True))}
        for i, row in enumerate(ends["row"]):
            nxt = at.get((int(rr[row]), int(ply[row] + ends["k"][i] + 1)))
            if nxt is None:
                continue
            winner = int(ends["scalars"][i, 4:8].argmax())
            assert seat[nxt] == (seat[row] + winner) % 4
            assert points[i] == round(float(x[nxt, cp.ATTACKER_POINTS_COL]) * 200)
            assert got["points_to_threshold"][i] == 40 - points[i] % 40
            assert got["lead_control"][i] == int((seat[nxt] - seat[row]) % 2 == 0)
            np.testing.assert_array_equal(ends["planes"][i, winner], 2 * x[nxt, :54])
            if winner == 0:
                hand = cp.card_concepts(2 * x[nxt, None, None, :54].repeat(4, 1),
                                        batch["card_feat"][rr[nxt]][None])
                assert hand["trump_count"][0] == got["trump_count"][i]
                assert hand["pair_count"][0] == got["pair_count"][i]
                assert hand["longest_side_suit"][0] == got["longest_side_suit"][i]
            checked += 1
    assert checked > 20


# ------------------------------------------------------------------ end to end and refusals

def test_main_writes_one_report_on_two_sealed_legs(legs, tmp_path):
    out = tmp_path / "report.json"
    assert cp.main(_argv(legs, out)) == 0
    report = json.loads(out.read_text())
    assert report["schema"] == cp.SCHEMA and report["status"] == "DIAGNOSTIC"
    assert report["checkpoint_sha256"] == legs["sha"]
    assert set(report["concepts"]) == set(cp.CONCEPTS)
    for role in ("fit", "eval"):
        leg = report["legs"][role]
        assert leg["deals"] == 4 and leg["rows"] > 0 and leg["trick_end_leaves"] > 0
        assert leg["mean_nll"] > 0
    for result in report["concepts"].values():
        assert result["share"] <= 1 and result["lb80"] <= 1
        assert result["clears"] == cp.clears(result["r2"], result["share"], result["lb80"])
        assert {"mean", "std"} <= set(result["eval"])
    assert report["pass_bar_met"] == (len(report["clearing_concepts"]) >= 2)
    assert report["fit_leg"].endswith("leg09") and report["eval_leg"].endswith("leg10")
    with pytest.raises(FileExistsError):
        cp.main(_argv(legs, out))


def _refuse_without_reading(monkeypatch):
    def payload_opened(*_, **__):
        pytest.fail("a refused run opened held-out payload")

    monkeypatch.setattr(cp.us, "load_unified_part", payload_opened)


def test_refusals(legs, tmp_path, monkeypatch):
    _refuse_without_reading(monkeypatch)
    out = tmp_path / "refused.json"
    with pytest.raises(ValueError, match="differs from its pinned sha256"):
        cp.main(_argv(legs, out, sha="0" * 64))
    with pytest.raises(ValueError, match="exactly two"):
        cp.main(_argv(legs, out, holdouts=[legs["fit"]]))
    with pytest.raises(ValueError, match="exactly two"):
        cp.main(_argv(legs, out, holdouts=[legs["fit"], legs["eval"], legs["eval"]]))
    with pytest.raises(ValueError, match="distinct, non-nested"):
        cp.main(_argv(legs, out, holdouts=[legs["fit"], legs["fit"]]))
    with pytest.raises(ValueError, match="row cap"):
        cp.main(_argv(legs, out, max_rows=1))
    wrong_pin = [*legs["eval"][:1], "0" * 64, *legs["eval"][2:]]
    with pytest.raises(ValueError, match="held-out manifests differ"):
        cp.main(_argv(legs, out, holdouts=[legs["fit"], wrong_pin]))
    assert not out.exists()
    out.write_text("{}")
    with pytest.raises(FileExistsError):
        cp.main(_argv(legs, out))


def test_a_copied_leg_refuses_before_scoring(legs, tmp_path):
    copy = _leg(tmp_path / "leg10-copy", range(901, 905))
    with pytest.raises(ValueError, match="duplicate feature/history shard"):
        cp.main(_argv(legs, tmp_path / "out.json", holdouts=[legs["fit"], copy]))
    assert not (tmp_path / "out.json").exists()


def test_a_deal_in_both_legs_refuses():
    rng = np.random.default_rng(2)
    leg = {"deal": np.arange(10, dtype=np.uint64), "nll": rng.random(10), "h": rng.normal(size=(10, 3)),
           "rows": np.asarray(10), **{name: rng.integers(0, 3, size=10) for name in cp.CONCEPTS}}
    other = {**leg, "deal": leg["deal"] + 9}
    with pytest.raises(ValueError, match="a deal appears in both legs"):
        cp.analyse(leg, other)
    assert set(cp.analyse(leg, {**leg, "deal": leg["deal"] + 10})["concepts"]) == set(cp.CONCEPTS)
