"""The per-world readout on the unified trunk (`train.unified_readout`, `ai.unified_readout_numpy`) and its
serving wiring (`train.unified_slots`): the training leaves read from tokens equal the leaves read from
round states, the NumPy runtime equals the torch model, and the value and reply slots change only the bot
they are installed on."""
from __future__ import annotations

import copy
import json

import numpy as np
import pytest

torch = pytest.importorskip("torch")

from shengji.ai import belief_numpy as bn  # noqa: E402
from shengji.ai import unified_readout_numpy as rn  # noqa: E402
from shengji.ai.heuristic import HeuristicBot  # noqa: E402
from shengji.rl.encode import CARD_INDEX  # noqa: E402
from shengji.train import pv_search_policy as pv  # noqa: E402
from shengji.train import pv_tree_search as pts  # noqa: E402
from shengji.train import unified_readout as ur  # noqa: E402
from shengji.train import unified_slots as us  # noqa: E402
from shengji.train.belief_eval import known_counts  # noqa: E402
from tests.test_pv_search_serving import SMALL as PV_SMALL  # noqa: E402
from tests.test_pv_search_serving import _play_state, package  # noqa: E402,F401
from tests.test_unified_seq import world  # noqa: E402,F401

ARCH = dict(d=32, heads=4, enc_layers=1, xattn_layers=1, x_hidden=32, card_self_attn=True)
READOUT = {"dp": 8, "dc": 12, "width": 24, "hidden": 40, "blocks": 2}
WHL = dict(world_history_legal=True, world_history_draw=True, belief_worlds=True)


def _counts(cards):
    out = np.zeros(54, np.float32)
    for c in cards:
        out[CARD_INDEX[c]] += 1
    return out


def _game():
    """Every play state of one heuristic game, and the finished round."""
    rnd = _play_state()
    h = HeuristicBot()
    states = []
    while rnd.phase == "play":
        states.append(copy.deepcopy(rnd))
        rnd.play(rnd.turn, h.decide_play(rnd, rnd.turn))
    return states, rnd


def _batch(states, final):
    """The rows of one round as `unified_seq.make_unified_batch` lays them out, labels from the true hands."""
    tok = bn.history_tokens(final)
    X, Y, seats = [], [], []
    for rnd in states:
        seat = rnd.turn
        x = bn.decision_inputs(rnd, seat, ())["X"]
        K = known_counts(x[None])[0]
        y = np.zeros((54, 4), np.float32)
        for rel in (1, 2, 3):
            y[:, rel - 1] = _counts(rnd.hands[(seat + rel) % 4]) - K[:, rel - 1]
        if seat != rnd.banker:
            y[:, 3] = _counts(rnd.buried)
        X.append(x)
        Y.append(y)
        seats.append(seat)
    n = len(states)
    return {"tok_int": tok["tok_int"][None], "tok_f": tok["tok_f"][None], "tok_cards": tok["tok_cards"][None],
            "X": np.stack(X), "Y": np.stack(Y), "rr": np.zeros(n, np.int64), "ply": np.arange(n, dtype=np.int64),
            "seat": np.asarray(seats, np.int64)}


def test_training_leaves_from_tokens_equal_the_leaves_of_the_round_states():
    states, final = _game()
    b = _batch(states, final)
    L = ur.leaf_batch(b)
    after = states[1:] + [final]
    assert len(L["row"]) > len(states) and set(L["k"]) == {0, 1, 2, 3}
    compared = 0
    for row, k, planes, scalars, reply, hand, has in zip(L["row"], L["k"], L["planes"], L["scalars"], L["reply"],
                                                         L["reply_hand"], L["has_reply"]):
        leaf = after[row + k]
        frame = us.LeafFrame(None, states[row], states[row].turn)
        got = us.leaf_features(frame, leaf)
        if leaf.phase != "play":
            assert got is None and not has
            continue
        assert np.array_equal(got[0], planes) and np.array_equal(got[1], scalars)
        assert bool(has) == bool(leaf.trick.plays)
        if has:
            played = states[row + k + 1].turn
            assert np.array_equal(reply, _counts(leaf.hands[played]) - _counts(after[row + k + 1].hands[played]))
            assert np.array_equal(hand, _counts(leaf.hands[played]) > 0)
        compared += 1
    assert compared > 80
    # a state outside the decision's trick is not a leaf of it
    assert us.leaf_features(us.LeafFrame(None, states[0], states[0].turn), states[9]) is None
    assert us.leaf_features(us.LeafFrame(None, states[4], states[4].turn), states[4]) is None


def _model(tmp_path, seed=0):
    torch.manual_seed(seed)
    m = ur.build(ARCH, READOUT)
    sd = {k: v.detach().float().numpy() for k, v in m.state_dict().items()}
    path = tmp_path / f"r{seed}.npz"
    sha = rn.save_package(path, m.config, {k[6:]: v for k, v in sd.items() if k.startswith("trunk.")},
                          {k: v for k, v in sd.items() if k.startswith(("q_head.", "p_head."))},
                          {k[8:]: v for k, v in sd.items() if k.startswith("readout.")}, {"temperature": 1.2})
    return m, rn.load_unified_readout_numpy(path, sha)


def test_numpy_readout_equals_the_torch_readout_and_exports_its_belief_package(tmp_path):
    m, model = _model(tmp_path)
    states, final = _game()
    b = _batch(states[:12], final)
    L = ur.leaf_batch(b)
    rnd = states[5]
    inp = bn.decision_inputs(rnd, rnd.turn, ())
    q, g = model.card_states(inp, model.trunk.encode_history(inp))
    pick = np.nonzero(L["row"] == 5)[0]
    with torch.no_grad():
        tv, tr = m.readout(torch.from_numpy(q)[None], torch.from_numpy(g)[None], torch.zeros(len(pick), dtype=torch.long),
                           torch.from_numpy(L["planes"][pick]), torch.from_numpy(L["scalars"][pick]))
    cache = model.decision_cache(q, g)
    assert np.allclose(model.leaf_value_logits(cache, L["planes"][pick], L["scalars"][pick]), tv.numpy(), atol=1e-4)
    assert np.allclose(model.leaf_reply_logits(cache, L["planes"][pick], L["scalars"][pick]), tr.numpy(), atol=1e-4)
    p = model.leaf_value_probs(cache, L["planes"][pick], L["scalars"][pick])
    assert p.shape == (len(pick), 204) and np.allclose(p.sum(-1), 1.0)
    sha = rn.belief_package(model, tmp_path / "belief.npz")
    belief = bn.load_belief_numpy(tmp_path / "belief.npz", sha)
    assert belief.temperature == 1.2 and all(np.array_equal(belief.w[k], model.trunk.w[k]) for k in belief.w)


def test_losses_run_on_a_batch_and_reach_the_trunk(tmp_path):
    m, _ = _model(tmp_path)
    states, final = _game()
    b = _batch(states[:20], final)
    T = b["tok_int"].shape[1]
    b.update(tok_att=np.zeros((1, T, 54), np.float32), banker=np.asarray([final.banker]),
             card_feat=bn.decision_inputs(states[0], states[0].turn, ())["card_feat"][None],
             row_card=np.stack([bn.decision_inputs(s, s.turn, ())["row_card"] for s in states[:20]]),
             M=np.stack([bn.decision_inputs(s, s.turn, ())["M"] for s in states[:20]]),
             q_target=np.full(20, 7, np.int64), pol_target=np.stack([_counts(final.history[0].plays[0].cards)] * 20))
    b["tok_int"] = b["tok_int"].astype(np.int64)
    b["pol_target"] = b["tok_cards"][0, :20].astype(np.float32)
    for k, v in ur.leaf_batch(b).items():
        b["leaf_" + k] = v
    L = ur.losses(m, {k: torch.from_numpy(np.ascontiguousarray(v)) for k, v in b.items()})
    means = ur.means([float(L[k].detach()) for k in ur.SUM_KEYS])
    assert all(np.isfinite(v) for v in means.values()) and L["replies"] > 0
    (L["v_sum"] + L["r_sum"]).backward()
    assert m.trunk.card_id.grad is not None and float(m.trunk.card_id.grad.abs().sum()) > 0


# ---- serving

def _bot(package, belief=None, seed=3, **kw):
    extra = dict(WHL, belief_checkpoint=belief[0], belief_sha256=belief[1]) if belief else {}
    return pv.make_pv_search_bot(package[0], sha256=package[1], seed=seed, **PV_SMALL, serving_budget_seconds=30.0,
                                 **extra, **kw)


def _record(bot):
    return {k: v for k, v in bot.last_decision_record.items() if "seconds" not in k and not k.endswith("_ms") and k != "policy"}


def test_value_readout_scores_the_decisions_own_trick_and_leaves_other_bots_alone(package, tmp_path):
    _, model = _model(tmp_path)
    rnd = _play_state()
    seat = rnd.turn
    before = _bot(package)
    played = before.decide_play(copy.deepcopy(rnd), seat)
    record = _record(before)
    bot = us.install_value_readout(_bot(package), model)
    assert bot.policy_name.endswith(f"-{us.VALUE_TOKEN}{model.package_sha256[:8]}")
    bot.decide_play(copy.deepcopy(rnd), seat)
    assert bot.last_decision_record["schema"] == pv.RECORD_SCHEMA
    assert bot.unified_value_rows > 0 and bot.unified_trunk_forwards == 1 and bot.unified_frame is None
    assert bot.unified_value_other == 0
    after = _bot(package)
    assert type(after.evaluator) is type(before.evaluator) and "_search" not in vars(after)
    assert after.decide_play(copy.deepcopy(rnd), seat) == played and _record(after) == record
    # outside a framed decision every position is the served evaluator's
    leaf = copy.deepcopy(rnd)
    leaf.play(seat, played)
    n = bot.unified_value_rows
    assert bot.evaluator.score([leaf], seat)[0] == before.evaluator.score([leaf], seat)[0] and bot.unified_value_rows == n
    # inside one: the readout's expected level, negated for the other team
    bot.unified_frame = us.LeafFrame(bot, rnd, seat)
    feats = us.leaf_features(bot.unified_frame, leaf)
    want = float(model.leaf_value_probs(bot.unified_frame.cache(model), feats[0][None], feats[1][None])[0] @ bot.evaluator.support)
    got = bot.evaluator.score_many([leaf, leaf], [seat, (seat + 1) % 4])
    assert got[0] == pytest.approx(want) and got[1] == pytest.approx(-want)
    with pytest.raises(us.UnifiedSlotError):
        us.install_value_readout(bot, model)


def test_value_readout_takes_the_shared_forwards_states(package, tmp_path):
    _, model = _model(tmp_path)
    belief = (str(tmp_path / "b.npz"), rn.belief_package(model, tmp_path / "b.npz"))
    rnd = _play_state()
    bot = us.install_value_readout(us.install_shared_forward(_bot(package, belief), model), model)
    bot.decide_play(copy.deepcopy(rnd), rnd.turn)
    assert bot.last_decision_record["schema"] == pv.RECORD_SCHEMA
    assert (bot.unified_shared_hits, bot.unified_trunk_shared, bot.unified_trunk_forwards) == (1, 1, 0)
    assert bot.unified_value_rows > 0


def test_reply_readout_ranks_follows_only_for_the_marked_bot(package, tmp_path, monkeypatch):
    _, model = _model(tmp_path)
    rnd = _play_state()
    seat = rnd.turn
    rules = dict(leaf_greedy_finish=True)
    before = _bot(package, **rules)
    played = before.decide_play(copy.deepcopy(rnd), seat)
    record = _record(before)
    monkeypatch.setattr(pts, "greedy_reply_ply", us.readout_reply_ply(pts.greedy_reply_ply))
    same = _bot(package, **rules)
    assert same.decide_play(copy.deepcopy(rnd), seat) == played and _record(same) == record
    assert record["schema"] == pv.RECORD_SCHEMA and record.get("tree_policy_rows", 1) > 0
    bot = us.install_reply_readout(_bot(package, **rules), model)
    assert bot.policy_name.endswith(f"-{us.REPLY_TOKEN}{model.package_sha256[:8]}")
    served_predict = bot.predict
    bot.decide_play(copy.deepcopy(rnd), seat)
    assert bot.last_decision_record["schema"] == pv.RECORD_SCHEMA
    assert bot.unified_reply_rows > 0 and bot.predict is served_predict


def test_value_readout_under_the_prefix_encoder_takes_the_leaves_as_states(package, tmp_path, monkeypatch):
    from shengji.train import pv_encode_prefix as pep
    _, model = _model(tmp_path)
    rnd = _play_state()
    seat = rnd.turn
    before = _bot(package)
    before.encode_prefix_cache = True
    played = before.decide_play(copy.deepcopy(rnd), seat)
    record = _record(before)
    monkeypatch.setattr(pep, "score_leaves", us.readout_score_leaves(pep.score_leaves))
    same = _bot(package)
    same.encode_prefix_cache = True
    assert same.decide_play(copy.deepcopy(rnd), seat) == played and _record(same) == record
    off = us.install_value_readout(_bot(package), model)
    bot = _bot(package)
    bot.encode_prefix_cache = True
    us.install_value_readout(bot, model, keep_prefix=True)
    assert bot.encode_prefix_cache and bot.decide_play(copy.deepcopy(rnd), seat) == off.decide_play(copy.deepcopy(rnd), seat)
    assert _record(bot) == {**_record(off), **{k: v for k, v in _record(bot).items() if k not in _record(off) or "prefix" in k}}
    assert bot.unified_value_rows == off.unified_value_rows > 0 and bot.unified_value_other == 0


def test_polish_trains_only_the_per_leaf_body_and_equals_the_joint_forward(tmp_path):
    m, _ = _model(tmp_path)
    states, final = _game()
    b = _batch(states[:20], final)
    T = b["tok_int"].shape[1]
    b.update(tok_att=np.zeros((1, T, 54), np.float32), banker=np.asarray([final.banker]),
             card_feat=bn.decision_inputs(states[0], states[0].turn, ())["card_feat"][None],
             row_card=np.stack([bn.decision_inputs(s, s.turn, ())["row_card"] for s in states[:20]]),
             M=np.stack([bn.decision_inputs(s, s.turn, ())["M"] for s in states[:20]]))
    b["tok_int"] = b["tok_int"].astype(np.int64)
    L = ur.leaf_batch(b)
    tb = {k: torch.from_numpy(np.ascontiguousarray(v)) for k, v in b.items()}
    with torch.no_grad():
        _, _, q, g = ur.us.trunk_forward(m.trunk, tb)
        S, c = m.readout.project(q, g)
        row = torch.from_numpy(L["row"])
        joint = m.readout(q, g, row, torch.from_numpy(L["planes"]), torch.from_numpy(L["scalars"]))
    z = {"S": S.numpy().astype(np.float16), "c": c.numpy().astype(np.float16), "leaf_row": L["row"].astype(np.int32),
         "leaf_planes": L["planes"].astype(np.uint8), "leaf_scalars": L["scalars"], "leaf_target": np.full(len(L["row"]), 7, np.int16),
         "leaf_reply": L["reply"].astype(np.uint8), "leaf_reply_hand": L["reply_hand"], "leaf_has_reply": L["has_reply"]}
    t = ur._polish_tensors(z)
    with torch.no_grad():
        v, r = m.readout.body(*t[:4])
    assert torch.allclose(v, joint[0], atol=2e-2) and torch.allclose(r, joint[1], atol=2e-2)     # float16 cache
    v_ce, r_ce, end, has = ur.polish_losses(m.readout, t)
    assert v_ce.shape == r_ce.shape == end.shape and int(end.sum()) > 0 and bool((r_ce[~has] == 0).all())
    body = {n for n, _ in m.readout.named_parameters() if n.startswith(ur.BODY_PREFIXES)}
    assert {n for n, _ in m.readout.named_parameters()} - body == {"card_ln.weight", "card_ln.bias", "card_proj.weight",
                                                                    "card_proj.bias", "ctx.weight", "ctx.bias"}
    ev = ur.polish_eval(m.readout, z)
    assert set(ev) == {"leaf_value", "leaf_value_end", "reply"} and all(np.isfinite(x) for x in ev.values())


def test_mixture_nll_is_the_nll_of_the_mean_distribution_and_reaches_the_body(tmp_path):
    m, _ = _model(tmp_path)
    rng = np.random.default_rng(3)
    n, K = 5, 4
    logits = torch.from_numpy(rng.standard_normal((n, K, 204)).astype(np.float32))
    target = torch.from_numpy(rng.integers(0, 204, n))
    want = -torch.log(torch.softmax(logits, -1).mean(1)[torch.arange(n), target])
    assert torch.allclose(ur.mixture_nll(logits, target), want, atol=1e-5)
    same = logits[:, :1].expand(-1, K, -1)
    assert torch.allclose(ur.mixture_nll(same, target), torch.nn.functional.cross_entropy(logits[:, 0], target, reduction="none"), atol=1e-5)
    dp, dc = READOUT["dp"], READOUT["dc"]
    z = {"S": rng.standard_normal((n, 54, dp)).astype(np.float16), "c": rng.random((n, dc)).astype(np.float16),
         "planes": (rng.random((n, K, 9, 54)) < 0.2).astype(np.uint8), "scalars": rng.random((n, K, 12)).astype(np.float32),
         "tplanes": (rng.random((n, 9, 54)) < 0.2).astype(np.uint8), "tscalars": rng.random((n, 12)).astype(np.float32),
         "target": rng.integers(0, 204, n).astype(np.int16)}
    v, tv, t = ur.mix_forward(m.readout, z, np.arange(n))
    assert v.shape == (n, K, 204) and tv.shape == (n, 204)
    with torch.no_grad():                         # each world's row is the body on that world's own leaf
        one, _ = m.readout.body(torch.from_numpy(z["S"][2:3].astype(np.float32)), torch.from_numpy(z["c"][2:3].astype(np.float32)),
                                torch.from_numpy(z["planes"][2, 3:4].astype(np.float32)), torch.from_numpy(z["scalars"][2, 3:4]))
    assert torch.allclose(v[2, 3], one[0], atol=1e-5)
    ur.mixture_nll(v, t).mean().backward()
    assert float(m.readout.stem.weight.grad.abs().sum()) > 0


# ---- per-corpus loss weights

def test_corpus_weights_parse_tag_every_entry_and_refuse_ambiguity():
    spec = ur.parse_corpus_weights(["/x/utg=policy:2,reply:2", "/x/pvs/=policy:0.5,reply:0.5,value:0.5"])
    assert spec == [("/x/utg", [1.0, 1.0, 2.0, 1.0, 2.0]), ("/x/pvs", [1.0, 1.0, 0.5, 0.5, 0.5])]
    for bad in ("/x/utg", "/x/utg=", "=policy:2", "/x/utg=polcy:2", "/x/utg=policy", "/x/utg=policy:-1", "/x/utg=policy:nan"):
        with pytest.raises(ur.UnifiedReadoutError):
            ur.parse_corpus_weights([bad])
    entries = [{"dir": d, "rows": 10} for d in ("/x/utg-L01-train", "/x/pvs1-train", "/x/y/part-00")]
    assert ur.weight_entries([dict(e) for e in entries], []) == entries          # no spec: untouched
    tagged = ur.weight_entries([dict(e) for e in entries], ur.parse_corpus_weights(["/x/utg=policy:2", "/x/pvs=value:0.5"]))
    assert [e["corpus_w"] for e in tagged] == [[1, 1, 2, 1, 1], [1, 1, 1, 0.5, 1], [1, 1, 1, 1, 1]]
    assert ur.weight_summary(tagged)["belief:1,q:1,policy:2,value:1,reply:1"] == 10
    with pytest.raises(ur.UnifiedReadoutError, match="more than one"):
        ur.weight_entries([dict(e) for e in entries], ur.parse_corpus_weights(["/x/utg=policy:2", "/x/u=policy:3"]))
    with pytest.raises(ur.UnifiedReadoutError, match="match no data dir"):
        ur.weight_entries([dict(e) for e in entries], ur.parse_corpus_weights(["/x/pvz=policy:2"]))


def _readout_ckpt(tmp_path, seed=0):
    torch.manual_seed(seed)
    m = ur.build(ARCH, READOUT)
    path = tmp_path / f"init{seed}.pt"
    torch.save({"schema": ur.CKPT_SCHEMA, "model": m.state_dict(), "config": m.config}, path)
    return path


def _train_run(data, init, out, *extra):
    args = ["train", "--data", *[str(d) for d in data], "--init-readout-ckpt", str(init), "--out", str(out), "--threads", "1",
            "--loader-threads", "1", "--rounds-per-batch", "2", "--buffer-chunks", "1", "--calib-rows", "100000", *extra]
    assert ur.main(args) == 0, (out / "status.log").read_text()
    return torch.load(out / "best.pt", weights_only=False)["model"]


def test_joint_fit_relabels_training_targets_and_preserves_calibration(world, tmp_path, monkeypatch):
    from tests.test_unified_seq import extract_dir
    from shengji.train import suit_perm

    data = extract_dir(world["store"], tmp_path / "data", calib=0.5)
    original = ur.make_batch
    seen = set()

    def check_batch(part, round_ids, rows, *, perm=None):
        batch = original(part, round_ids, rows, perm=perm)
        seen.add(perm)
        if perm is not None:
            plain = original(part, round_ids, rows)
            cards = suit_perm.card_gather(perm)
            for key in ("pol_target", "leaf_planes", "leaf_reply", "leaf_reply_hand"):
                np.testing.assert_array_equal(batch[key], plain[key][..., cards])
            for key in ("leaf_scalars", "leaf_row", "q_target"):
                np.testing.assert_array_equal(batch[key], plain[key])
        return batch

    monkeypatch.setattr(ur, "make_batch", check_batch)
    out = tmp_path / "augmented"
    init = _readout_ckpt(tmp_path)
    _train_run([data], init, out, "--suit-aug")
    assert None in seen and seen.difference({None, suit_perm.PERMS[0]})
    checkpoint = torch.load(out / "checkpoint.pt", weights_only=False)
    assert checkpoint["run"]["suit_aug"] is True
    assert json.loads((out / "run.json").read_text())["suit_aug"] is True


def test_corpus_weights_are_per_row_loss_multipliers_and_ones_change_nothing(world, tmp_path):
    from tests.test_unified_seq import extract_dir
    data = extract_dir(world["store"], tmp_path / "xw", calib=0.5, task_clusters=1)
    init = _readout_ckpt(tmp_path)
    plain = _train_run([data], init, tmp_path / "plain")
    assert "corpus_weight" not in json.loads((tmp_path / "plain" / "run.json").read_text())
    ones = _train_run([data], init, tmp_path / "ones", "--corpus-weight", f"{data}=belief:1,q:1,policy:1,value:1,reply:1")
    assert all(torch.equal(plain[k], ones[k]) for k in plain)
    assert "corpus_weights=" in (tmp_path / "ones" / "status.log").read_text()
    # a weight w on every row of a head is that head's loss weight times w
    zeroed = _train_run([data], init, tmp_path / "zw", "--corpus-weight", f"{data}=policy:0,reply:0")
    headless = _train_run([data], init, tmp_path / "zh", "--policy-weight", "0", "--reply-weight", "0")
    assert all(torch.equal(zeroed[k], headless[k]) for k in zeroed)
    doubled = _train_run([data], init, tmp_path / "dw", "--corpus-weight", f"{data}=value:2")
    scaled = _train_run([data], init, tmp_path / "dh", "--value-weight", "2")
    assert all(torch.allclose(doubled[k], scaled[k], atol=1e-6) for k in doubled)
    assert not all(torch.equal(plain[k], doubled[k]) for k in plain)


def test_objective_weighs_only_the_rows_of_the_weighted_corpus(world):
    from tests.test_unified_seq import _loaded
    part, _ = _loaded(world)
    n = len(part["X"])
    w = np.ones((n, 5), np.float32)
    w[: n // 2, 2] = 3.0                              # policy x3 on the first half of the rows
    w[: n // 2, 3] = 0.0                              # value off on their leaves
    torch.manual_seed(0)
    m = ur.build(ARCH, READOUT)
    b = ur.make_batch(dict(part, row_w=w), np.unique(part["row_round"]), np.arange(n))
    assert np.array_equal(b["row_w"], w)
    tb = ur.us.to_device(b, "cpu")
    L = ur.losses(m, tb)
    out = L["out"]
    p_ce = ur.us.policy_loss_terms(out["policy"], tb)
    v_ce = torch.nn.functional.cross_entropy(out["leaf_value"], tb["q_target"][tb["leaf_row"]], reduction="none")
    first = tb["leaf_row"] < n // 2
    assert torch.allclose(L["p_sum_w"], 3 * p_ce[: n // 2].sum() + p_ce[n // 2:].sum())
    assert torch.allclose(L["v_sum_w"], v_ce[~first].sum())
    assert torch.equal(L["belief_sum_w"], L["belief_sum"]) and torch.equal(L["q_sum_w"], L["q_sum"])

    class A:
        belief_weight, q_weight, policy_weight, value_weight, reply_weight = 1.0, 1.0, 0.2, 1.0, 0.2
    m_w = ur.means([L[k + "_w"] if k + "_w" in L else L[k] for k in ur.SUM_KEYS])
    assert torch.allclose(ur.objective(L, A), m_w["belief"] + m_w["q"] + 0.2 * m_w["policy"] + m_w["leaf_value"] + 0.2 * m_w["reply"])
    plain = {k: v for k, v in L.items() if not k.endswith("_w")}
    m_p = ur.means([plain[k] for k in ur.SUM_KEYS])
    assert torch.allclose(ur.objective(plain, A), m_p["belief"] + m_p["q"] + 0.2 * m_p["policy"] + m_p["leaf_value"] + 0.2 * m_p["reply"])


def test_the_cache_carries_leaf_weights_and_the_polish_uses_them(world, tmp_path):
    from tests.test_unified_seq import extract_dir
    data = extract_dir(world["store"], tmp_path / "xc", calib=0.5, task_clusters=1)
    init = _readout_ckpt(tmp_path)
    common = ["cache", "--ckpt", str(init), "--data", str(data), "--threads", "1", "--group-chunks", "1"]
    assert ur.main(common + ["--out", str(tmp_path / "c0")]) == 0
    assert ur.main(common + ["--out", str(tmp_path / "c1"), "--corpus-weight", f"{data}=value:0.5,reply:2,policy:7"]) == 0
    z0 = np.load(sorted((tmp_path / "c0").glob("train-*.npz"))[0])
    z1 = np.load(sorted((tmp_path / "c1").glob("train-*.npz"))[0])
    assert "leaf_w" not in z0.files and set(z1.files) - set(z0.files) == {"leaf_w"}
    assert z1["leaf_w"].shape == (len(z1["leaf_row"]), 2) and np.all(z1["leaf_w"] == [0.5, 2.0])
    assert all(np.array_equal(z0[k], z1[k]) for k in z0.files)
    assert "leaf_w" not in np.load(tmp_path / "c1" / "calib-0000.npz").files       # selection stays unweighted
    v, r, has = torch.tensor([1.0, 2.0, 3.0]), torch.tensor([0.5, 0.0, 1.5]), torch.tensor([True, False, True])
    assert torch.isclose(ur.polish_objective(v, r, has, 0.2), torch.tensor(2.0 + 0.2 * 2.0 / 2))
    assert torch.isclose(ur.polish_objective(v, r, has, 0.2, np.ones((3, 2))), ur.polish_objective(v, r, has, 0.2))
    assert torch.isclose(ur.polish_objective(v, r, has, 0.2, [[0.5, 2], [0.5, 2], [0.5, 2]]), torch.tensor(1.0 + 0.2 * 4.0 / 2))
    end = torch.tensor([False, True, True])
    weights = [[9, 2], [0.5, 2], [1.5, 2]]
    end_only = ur.polish_objective(v, r, has, 0.2, weights, end=end)
    assert torch.isclose(end_only, torch.tensor((2 * 0.5 + 3 * 1.5) / 2 + 0.2 * 4.0 / 2))
    reply_only = ur.polish_objective(v, r, has, 0.2, weights, end=torch.zeros_like(end))
    assert torch.isclose(reply_only, torch.tensor(0.2 * 4.0 / 2))
    pol = ["polish", "--ckpt", str(init), "--epochs", "1", "--threads", "1", "--batch", "64"]
    assert ur.main(pol + ["--cache", str(tmp_path / "c1"), "--out", str(tmp_path / "p1")]) == 0
    assert "corpus_weighted=True" in (tmp_path / "p1" / "status.log").read_text()
    assert ur.main(pol + ["--cache", str(tmp_path / "c0"), "--out", str(tmp_path / "p0")]) == 0
    assert "corpus_weighted=False" in (tmp_path / "p0" / "status.log").read_text()
    for f in (tmp_path / "c0").glob("train-*.npz"):
        f.rename(tmp_path / "c1" / f"train-9{f.name[6:]}")     # mixed shards refuse
    with pytest.raises(ur.UnifiedReadoutError, match="mixes"):
        ur.main(pol + ["--cache", str(tmp_path / "c1"), "--out", str(tmp_path / "p2")])


def test_accumulated_rounds_preserve_weighted_gradient_and_batch_totals(world):
    from types import SimpleNamespace
    from tests.test_unified_seq import _loaded

    part, _ = _loaded(world)
    rids = np.unique(part["row_round"])[:3]
    rows = np.concatenate([np.flatnonzero(part["row_round"] == r)[:5 + i] for i, r in enumerate(rids)])
    assert len(rids) == 3
    part["row_w"] = np.ones((len(part["X"]), 5), np.float32)
    part["row_w"][rows[::2], 3:] = 0.25
    b = ur.make_batch(part, rids, rows)
    args = SimpleNamespace(belief_weight=1., q_weight=1., policy_weight=.2, value_weight=1., reply_weight=.2)
    torch.manual_seed(12)
    whole = ur.build(ARCH, READOUT)
    split = copy.deepcopy(whole)
    loss = ur.losses(whole, ur.us.to_device(b, "cpu"))
    ur.objective(loss, args).backward()
    expected = [float(loss[k].detach()) for k in ur.SUM_KEYS]
    args.microbatch_rounds = 2
    actual = ur._backward_batch(split, b, "cpu", args)
    np.testing.assert_allclose(actual, expected, rtol=2e-6, atol=2e-6)
    for p, q in zip(whole.parameters(), split.parameters()):
        torch.testing.assert_close(p.grad, q.grad, rtol=2e-4, atol=2e-6)


def test_trainer_reads_loss_vectors_at_buffer_boundaries(world, tmp_path, monkeypatch):
    from tests.test_unified_seq import extract_dir

    data = extract_dir(world["store"], tmp_path / "data", calib=0.5, task_clusters=1)
    reads = []
    read_totals = ur._buffer_totals

    def record(vectors):
        assert all(v.shape == (len(ur.SUM_KEYS),) and not v.requires_grad for v in vectors)
        totals = read_totals(vectors)
        reads.append((len(vectors), totals))
        return totals

    monkeypatch.setattr(ur, "_buffer_totals", record)
    out = tmp_path / "train"
    _train_run([data], _readout_ckpt(tmp_path), out, "--microbatch-rounds", "1",
               "--buffer-chunks", "1", "--report-buffer", "1")
    report = json.loads((out / "epoch-1-buffer-1.json").read_text())
    assert len(reads) > 1 and reads[0][0] > 1
    assert report["rows"] == reads[0][1][ur.SUM_KEYS.index("rows")]
    assert report["train"] == ur.means(reads[0][1])
    state = torch.load(out / "checkpoint.pt", weights_only=False)["state"]
    np.testing.assert_allclose(list(state["history"][0]["train"].values()),
                               list(ur.means(np.sum([v for _, v in reads], axis=0)).values()))


@pytest.mark.parametrize("batch_options", [
    pytest.param((), id="fp32"),
    pytest.param(("--bf16", "--microbatch-rounds", "1"), id="bf16-microbatch"),
    pytest.param(("--device", "mps", "--bf16", "--fused-adamw", "--bind-optimizer-mode", "--microbatch-rounds", "1"),
                 id="mps-bf16-fused", marks=pytest.mark.skipif(not torch.backends.mps.is_available(), reason="requires MPS")),
])
def test_joint_fit_requires_finite_gradients_before_updates(world, tmp_path, monkeypatch, batch_options):
    from tests.test_unified_seq import extract_dir

    data = extract_dir(world["store"], tmp_path / "data", calib=0.5, task_clusters=1)
    init = _readout_ckpt(tmp_path)
    argv = ["train", "--data", str(data), "--init-readout-ckpt", str(init), "--threads", "1",
            "--loader-threads", "1", "--rounds-per-batch", "2", "--buffer-chunks", "1",
            "--report-buffer", "1", "--capacity-stats", *batch_options]
    run = tmp_path / "guarded"
    assert ur.main([*argv, "--out", str(run), "--require-finite-grad", "--pause-at-report"]) == 7
    checkpoint = run / "checkpoint.pt"
    saved = torch.load(checkpoint, weights_only=False)
    assert saved["run"] == json.loads((run / "run.json").read_text())
    assert saved["run"]["require_finite_grad"] is True
    if "--bind-optimizer-mode" in argv:
        assert saved["run"]["fused_adamw"] is True
        assert all(group["fused"] is True for group in saved["opt"]["param_groups"])
        changed = [flag for flag in argv if flag != "--fused-adamw"]
        assert ur.main([*changed, "--out", str(run), "--require-finite-grad"]) == 1
        assert "resume: the run's settings differ" in (run / "status.log").read_text()
    status = (run / "status.log").read_text().splitlines()
    sample, = [json.loads(line.split(" CAPACITY ", 1)[1]) for line in status if " CAPACITY " in line]
    assert sample["grad_checked"] is True and sample["steps"] > 0
    assert ur.main([*argv, "--out", str(run)]) == 1
    assert "resume: the run's settings differ" in (run / "status.log").read_text()

    load_checkpoint = ur.load_checkpoint

    def load_with_nonfinite_grad(path):
        model, saved = load_checkpoint(path)
        model.readout.reply.bias.register_hook(lambda grad: torch.full_like(grad, float("inf")))
        return model, saved

    def unexpected_step(*args, **kwargs):
        pytest.fail("nonfinite gradients reached the optimizer")

    monkeypatch.setattr("shengji.train.unified_readout.load_checkpoint", load_with_nonfinite_grad)
    monkeypatch.setattr("torch.optim.AdamW.step", unexpected_step)
    before = checkpoint.read_bytes()
    assert ur.main([*argv, "--out", str(run), "--require-finite-grad", "--expect-resume-buffer", "1"]) == 1
    assert "non-finite" in (run / "status.log").read_text()
    assert checkpoint.read_bytes() == before
    assert not (run / "best.pt").exists()


@pytest.mark.skipif(not torch.backends.mps.is_available(), reason="requires MPS")
def test_microbatch_cli_preserves_optimizer_step_count_on_mps(world, tmp_path, monkeypatch):
    from tests.test_unified_seq import extract_dir
    data = extract_dir(world["store"], tmp_path / "batch-data", calib=0.5)
    init = _readout_ckpt(tmp_path)
    calls = []
    evaluate = ur.evaluate

    def record(*args, **kwargs):
        calls.append(kwargs["rounds_per_batch"])
        return evaluate(*args, **kwargs)

    monkeypatch.setattr(ur, "evaluate", record)
    for tag, extra in (("whole", []), ("micro", ["--microbatch-rounds", "1"])):
        calls.clear()
        _train_run([data], init, tmp_path / tag, "--device", "mps", *extra)
        assert len(calls) >= 2 and set(calls) == ({1} if extra else {32})
    def steps(tag):
        saved = torch.load(tmp_path / tag / "checkpoint.pt", weights_only=False)
        return [int(p["step"]) for p in saved["opt"]["state"].values()]
    assert steps("micro") == steps("whole") and min(steps("whole")) > 0
    assert json.loads((tmp_path / "micro/run.json").read_text())["microbatch_rounds"] == 1

def test_four_round_calibration_matches_full_calibration(world):
    from tests.test_unified_seq import _loaded
    part, _ = _loaded(world)
    assert len(np.unique(part["row_round"])) > 4
    torch.manual_seed(12)
    model = ur.build(ARCH, READOUT)
    ref = ur.evaluate(model, part, rounds_per_batch=32)
    actual = ur.evaluate(model, part, rounds_per_batch=4)
    assert actual.keys() == ref.keys()
    for key in ref:
        assert actual[key] == pytest.approx(ref[key], abs=5e-6), key


@pytest.mark.parametrize("medium", [False, True])
def test_warm_depth_growth_preserves_all_logits_and_trains_new_blocks(world, tmp_path, medium):
    import hashlib
    from scripts.rt4m_deepen import deepen
    from tests.test_unified_seq import _loaded

    torch.manual_seed(41)
    original = ur.build(dict(ARCH, d=192, heads=4, enc_layers=4, xattn_layers=4, x_hidden=256)).eval()
    source = tmp_path / "source.pt"
    target = tmp_path / "depth.pt"
    torch.save(dict(schema=ur.CKPT_SCHEMA, model=original.state_dict(), config=original.config), source)
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match="SHA256 mismatch"):
        deepen(source, "0" * 64, target, seed=19, medium_keep_outcome_history=medium)
    assert not target.exists()
    deepen(source, digest, target, seed=19, medium_keep_outcome_history=medium)
    with pytest.raises(FileExistsError):
        deepen(source, digest, target, seed=19, medium_keep_outcome_history=medium)
    deepened, saved = ur.load_checkpoint(target)
    assert saved["initialization"] == dict(source_sha256=digest, depth_seed=19)
    part, _ = _loaded(world)
    rounds = np.unique(part["row_round"])[:2]
    rows = np.concatenate([np.flatnonzero(part["row_round"] == r)[::13] for r in rounds])
    batch = ur.us.to_device(ur.make_batch(part, rounds, rows), "cpu")
    with torch.no_grad():
        expected = original(batch)
        actual = deepened(batch)
    assert expected.keys() == actual.keys() == {"belief", "q", "policy", "leaf_value", "leaf_reply"}
    for name in expected:
        torch.testing.assert_close(actual[name], expected[name], atol=1e-5 if medium else 0, rtol=0)

    out = tmp_path / "train"
    assert ur.main(["train", "--init-readout-ckpt", str(target), "--data", str(world["data"]),
                    "--out", str(out), "--threads", "1", "--loader-threads", "1",
                    "--rounds-per-batch", "1", "--max-steps", "1", "--epochs", "1"]) == 0
    trained, _ = ur.load_checkpoint(out / "best.pt")
    for i in (4, 5):
        enc = trained.trunk.encoder.layers[i]
        for projection in (enc.self_attn.out_proj, enc.linear2, trained.trunk.xattn[i].o, trained.trunk.ff[i][-1]):
            assert torch.count_nonzero(projection.weight) > 0

    if medium:
        from scripts.sz2_export_parity import measure_parity
        assert trained.config["heads"]["outcome_history_width"] == 192
        package = tmp_path / "warm.npz"
        assert ur.main(["export", "--ckpt", str(out / "best.pt"), "--out", str(package), "--temperature", "1.0189738579997958"]) == 0
        result = measure_parity(out / "best.pt", package, str(world["data"]), 12, root_heads=True)
        assert result["parity"] == "OK" and result["rows"] == 12


def _history_width_errors(original, batch):
    from scripts.rt4m_history_width import widen_history

    medium = ur.build(dict(original.config["trunk"], d=288, heads=6, enc_layers=6, xattn_layers=6)).eval()
    widen_history(original.trunk, medium.trunk)

    def history_inputs(model):
        kv = []
        hooks = [layer.register_forward_hook(lambda module, args, out: kv.append(out))
                 for layer in model.trunk.kv]
        try:
            _, enc, _, _ = ur.us.trunk_forward(model.trunk, batch)
            return enc, kv
        finally:
            for hook in hooks:
                hook.remove()

    with torch.no_grad():
        enc, kv = history_inputs(original)
        wide_enc, wide_kv = history_inputs(medium)
    errors = [(wide_enc[..., :192] - enc).abs().max().item()]
    assert len(kv) == 4 and len(wide_kv) == 6
    for old, new in zip(kv, wide_kv):
        for ref, actual in zip(old.chunk(2, dim=-1), new.chunk(2, dim=-1)):
            errors.append((actual[..., :192] - ref).abs().max().item())
    return errors


def test_medium_history_preserves_normalized_tokens_and_attention_keys_values(world):
    from tests.test_unified_seq import _loaded

    torch.manual_seed(43)
    model = ur.build(dict(ARCH, d=192, heads=4, enc_layers=4, xattn_layers=4, x_hidden=256)).eval()
    with torch.no_grad():
        for layer in model.trunk.modules():
            if isinstance(layer, torch.nn.LayerNorm):
                layer.weight.uniform_(0.6, 1.4)
                layer.bias.normal_(std=0.3)
        model.trunk.null_kv.normal_()
    part, _ = _loaded(world)
    rounds = np.unique(part["row_round"])[:2]
    rows = np.concatenate([np.flatnonzero(part["row_round"] == r)[::13] for r in rounds])
    batch = ur.us.to_device(ur.make_batch(part, rounds, rows), "cpu")
    assert max(_history_width_errors(model, batch)) < 1e-5


def _card_width_errors(model, batch, grouped):
    from scripts.rt4m_history_width import widen_card_outputs

    medium = ur.build(dict(model.config["trunk"], d=288, heads=6, enc_layers=6, xattn_layers=6),
                      model.config["readout"]).eval()
    widen_card_outputs(model, medium)
    model.trunk.grouped_xattn = medium.trunk.grouped_xattn = grouped
    with torch.no_grad():
        expected, actual = model(batch), medium(batch)
    return {head: (actual[head] - expected[head]).abs().max().item()
            for head in ("belief", "policy", "leaf_value", "leaf_reply")}


@pytest.mark.parametrize("grouped", [False, True])
def test_medium_card_outputs_preserve_four_heads(world, grouped):
    from tests.test_unified_seq import _loaded

    torch.manual_seed(45)
    model = ur.build(dict(ARCH, d=192, heads=4, enc_layers=4, xattn_layers=4, x_hidden=256)).eval()
    with torch.no_grad():
        for layer in model.modules():
            if isinstance(layer, torch.nn.LayerNorm):
                layer.weight.uniform_(0.6, 1.4)
                layer.bias.normal_(std=0.3)
    part, _ = _loaded(world)
    rounds = np.unique(part["row_round"])[:2]
    rows = np.concatenate([np.flatnonzero(part["row_round"] == r)[::13] for r in rounds])
    batch = ur.us.to_device(ur.make_batch(part, rounds, rows), "cpu")
    assert max(_card_width_errors(model, batch, grouped).values()) < 1e-5


def _sparse_polish_fixture(world, tmp_path):
    from shengji.train.sparse_leaf_teacher import write_targets
    from tests.test_unified_seq import extract_dir

    data = extract_dir(world["store"], tmp_path / "extract", calib=0.5, task_clusters=1)
    fit = tmp_path / "fit"
    _train_run([data], _readout_ckpt(tmp_path), fit)
    init = fit / "best.pt"
    cache, teacher, output = (tmp_path / name for name in ("cache", "teacher", "polished"))
    assert ur.main(["cache", "--ckpt", str(init), "--data", str(data), "--threads", "1",
                    "--group-chunks", "1", "--out", str(cache)]) == 0
    teacher.mkdir()
    shards = sorted(cache.glob("train-*.npz"))
    assert shards
    labeled = 0
    for shard in shards:
        with np.load(shard) as z:
            eligible = np.flatnonzero((z["leaf_scalars"][:, 2] == 1) & z["leaf_planes"][:, :4].any(axis=(1, 2)))
            indices = eligible[:4] if not labeled else eligible[:0]
            classes = (z["leaf_target"][indices] + 17) % ur.OUTCOME_CLASSES
            labeled += len(indices)
        write_targets(teacher, shard, indices, classes)
    assert labeled > 0
    argv = ["polish", "--ckpt", str(init), "--cache", str(cache), "--out", str(output),
            "--epochs", "1", "--threads", "1", "--batch", "64", "--epoch-checkpoint"]
    return argv, output, teacher, shards


def test_sparse_teacher_polish_keeps_zero_weight_and_resident_cpu_exact(world, tmp_path):
    argv, output, teacher, _ = _sparse_polish_fixture(world, tmp_path)

    def train(tag, options=()):
        assert ur.main([*argv, *options]) == 0
        paths = [output / name for name in ("best.pt", ur.POLISH_CHECKPOINT)]
        raw = [path.read_bytes() for path in paths]
        saved = [torch.load(path, weights_only=True) for path in paths]
        output.rename(output.with_name(tag))
        return raw, saved

    original, (_, baseline) = train("baseline")
    zero, _ = train("zero", ["--teacher-weight", "0", "--teacher-dir", str(tmp_path / "absent")])
    assert zero == original
    use_teacher = ["--teacher-weight", "1", "--teacher-dir", str(teacher)]
    active, (winner, trained) = train("teacher-plain", use_teacher)
    optimized, _ = train("teacher-resident", [*use_teacher, "--prefetch", "2", "--resident-shard"])
    assert optimized == active
    assert not torch.equal(trained["model"]["readout.value.bias"], baseline["model"]["readout.value.bias"])
    for key, value in baseline["model"].items():
        if not key.startswith(tuple("readout." + prefix for prefix in ur.BODY_PREFIXES)):
            assert torch.equal(trained["model"][key], value), key
    assert trained["best"]["calib"].keys() == baseline["best"]["calib"].keys()
    assert trained["identity"]["teacher_sidecars"] == {
        path.name: ur.us.sha256_file(path) for path in teacher.glob("train-*.npz")
    }
    assert winner["run"]["polish_teacher_sidecars"] == trained["identity"]["teacher_sidecars"]
    assert not (teacher / "calib-0000.npz").exists()


def test_sparse_teacher_polish_resume_refuses_missing_or_changed_sidecar(world, tmp_path):
    argv, output, teacher, shards = _sparse_polish_fixture(world, tmp_path)
    options = ["--teacher-weight", "0.5", "--teacher-dir", str(teacher)]
    output.mkdir()
    stop = output / "STOP"
    stop.touch()
    assert ur.main([*argv, *options, "--prefetch", "1"]) == 3
    stop.unlink()
    checkpoint = output / ur.POLISH_CHECKPOINT
    saved = checkpoint.read_bytes()
    path = teacher / shards[0].name
    raw = path.read_bytes()
    complete = path.with_suffix(".saved")
    path.rename(complete)
    with pytest.raises(ur.UnifiedReadoutError, match="cover exactly"):
        ur.main([*argv, *options])
    # A byte change is meaningful even when NumPy would still read the same arrays.
    path.write_bytes(raw + b"changed")
    with pytest.raises(ur.UnifiedReadoutError, match="teacher sidecars differ"):
        ur.main([*argv, *options])
    assert checkpoint.read_bytes() == saved
    path.write_bytes(raw)
    assert ur.main([*argv, *options, "--prefetch", "2", "--resident-shard"]) == 0
    assert "POLISH RESUME completed_epochs=0" in (output / "status.log").read_text()


def test_sparse_teacher_polish_rejects_changed_sidecar_inside_prefetch(world, tmp_path, monkeypatch):
    argv, output, teacher, shards = _sparse_polish_fixture(world, tmp_path)
    work = ur._polish_shard_batches

    def drift(*args, **kwargs):
        sidecar = teacher / shards[0].name
        sidecar.write_bytes(sidecar.read_bytes() + b"changed inside admitted epoch")
        return work(*args, **kwargs)

    monkeypatch.setattr(ur, "_polish_shard_batches", drift)
    with pytest.raises(ValueError, match="teacher sidecar SHA-256 differs"):
        ur.main([*argv, "--teacher-weight", "0.5", "--teacher-dir", str(teacher),
                 "--prefetch", "2", "--resident-shard"])
    assert not (output / "best.pt").exists()
    assert torch.load(output / ur.POLISH_CHECKPOINT, weights_only=True)["epoch"] == 0


def test_smolgen_zero_init_matches_control_and_trains_non_zero_bias(world, tmp_path):
    from shengji.train import belief_seq as bs
    from shengji.train import unified_seq as us
    from tests.test_unified_seq import extract_dir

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
        # HistoryBelief.forward and unified_seq.trunk_forward must match identically.
        b_direct = smolgen.trunk(tb)
    assert torch.allclose(b_direct, s_out["belief"], atol=1e-6)
    for key in ("belief", "q", "policy", "leaf_value", "leaf_reply"):
        assert torch.allclose(c_out[key], s_out[key], atol=1e-6), key

    # Two optimizer steps verify gradient flow through smolgen_out into the bottleneck MLP.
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


def test_smolgen_numpy_parity_single_and_batched_first_lead(world, tmp_path):
    from shengji.ai import belief_numpy as bn
    from shengji.ai import unified_readout_numpy as rn
    from shengji.train import belief_seq as bs
    from shengji.train import unified_seq as us
    from tests.test_unified_seq import extract_dir

    torch.manual_seed(11)
    model = ur.build({**ARCH, "smolgen_dim": 16}, READOUT)
    # Populate non-zero Smolgen output weights so the dynamic attention bias is active.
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

    # Check single-decision parity across both non-empty history and first-lead rows.
    first_lead_inps = []
    first_lead_rows = []
    R = part["_rounds"]
    for idx in range(min(6, len(rows))):
        ri = int(rows[idx])
        r_idx = int(part["row_round"][ri])
        ply = int(part["row_ply"][ri])
        seat = int(part["row_seat"][ri])
        inp = {
            "tok_int": R["tok_int"][r_idx, :ply].astype(np.int64),
            "tok_f": R["tok_f"][r_idx, :ply].astype(np.float32),
            "tok_cards": R["tok_cards"][r_idx, :ply].astype(np.float32),
            "tok_att": R["tok_att"][r_idx, :ply].astype(np.float32),
            "card_feat": R["card_feat"][r_idx].astype(np.float32),
            "banker": int(R["banker"][r_idx]),
            "seat": seat,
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

    # Verify batched first_lead_card_states parity (with at least two inputs).
    if len(first_lead_inps) == 1:
        first_lead_inps = [first_lead_inps[0], first_lead_inps[0]]
        first_lead_rows = [first_lead_rows[0], first_lead_rows[0]]
    assert first_lead_inps
    q_batched, g_batched = np_model.first_lead_card_states(first_lead_inps)
    for k, idx in enumerate(first_lead_rows):
        np.testing.assert_allclose(q_batched[k], t_q[idx].numpy(), atol=1e-4)
        np.testing.assert_allclose(g_batched[k], t_g[idx].numpy(), atol=1e-4)


def test_smolgen_validation_and_train_warm_start(world, tmp_path):
    from shengji.ai import belief_numpy as bn
    from shengji.train import belief_seq as bs
    from tests.test_unified_seq import extract_dir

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
