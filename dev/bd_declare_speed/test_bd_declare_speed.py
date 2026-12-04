"""Unit and integration tests for fast two-stage + approximate event-gated BD declarations."""
from __future__ import annotations

import asyncio
import copy
import random
import types

import numpy as np
import pytest

from dev.bd_declare_speed.bot import wrap_with_fast_declare
from dev.bd_declare_speed.declare_duel import profile_deals
from dev.bd_declare_speed.screen import (
    ARMS,
    SCHEMA,
    FastDeclareConfig,
    MidDealCacheEntry,
    arm_config,
    combine_declare_means,
    load_bd64_policy,
    round_cache_key,
    screen_declare_outcomes,
    should_skip_mid_deal_reeval,
    validate_tape_identity,
)
from shengji.api import server as srv
from shengji.engine.game import Game
from shengji.train.pv_search_policy import PVSearchBot


def _make_stub_bot(
    *,
    value_declare_worlds: int = 64,
    value_declare_margin: float = 0.0,
    score_fn=None,
    with_instance_site: bool = False,
) -> PVSearchBot:
    """Build a minimal deterministic PVSearchBot with a custom evaluator for declare tests."""

    class _StubEval:
        def __init__(self, fn):
            self._fn = fn
            self.calls = 0
            self.rows = 0

        def score(self, positions, seat):
            self.calls += 1
            self.rows += len(positions)
            return np.asarray([self._fn(pos, seat) for pos in positions], dtype=np.float64)

    class _StubBot(PVSearchBot):
        def __init__(self):
            self.seed = 42
            self.rng = random.Random(42)
            self.policy_name = "stub-bd64"
            self.evaluator = _StubEval(score_fn or (lambda pos, seat: 0.0))
            self.batch_size = 256
            self.serving_budget_seconds = None
            self.value_declare = True
            self.value_declare_worlds = value_declare_worlds
            self.value_declare_margin = value_declare_margin
            self.value_declare_every_first = True
            self.value_declare_every = False
            self.value_declare_pass_worlds = False
            self.value_declare_served_bury = False
            self.value_declare_wait = False
            self.declare_asap_first = False
            self.partner_declare_margin_milli = 0
            self.leaf_policy_first_trick = False
            self.last_declare_record = None
            self.unified_sites = ()

        def _policy_first_trick(self, finisher, check_budget):
            return None

        def model_ids(self, stage):
            return {"value": "stub1234"}

    bot = _StubBot()
    if with_instance_site:
        bot.unified_sites = ("declare",)
        bot.unified_value_model = types.SimpleNamespace(package_sha256="stub1234")
        base_decide = type(bot).decide_declare

        def _site_wrap(self, rnd, seat, *args, **kw):
            before = self.evaluator.rows
            res = base_decide(self, rnd, seat, *args, **kw)
            rec = getattr(self, "last_declare_record", None)
            if isinstance(rec, dict) and rec.get("evaluated"):
                rec["unified_value"] = {
                    "package": "stub1234",
                    "rows": self.evaluator.rows - before,
                    "trunk_forwards": max(1, (self.evaluator.rows - before) // 2),
                    "error": None,
                }
            return res

        bot.decide_declare = types.MethodType(_site_wrap, bot)
    return bot


@pytest.mark.parametrize("fault_arm", [None, "baseline", "matched candidate", "end-to-end candidate"])
def test_profile_validates_declaration_completion_on_every_pass(fault_arm):
    class Baseline:
        env = {}

        def __init__(self):
            self.built = 0

        def make(self, seed):
            arm = ("baseline", "matched candidate", "end-to-end candidate")[self.built // 4]
            self.built += 1

            def score(position, seat):
                if arm == fault_arm:
                    raise RuntimeError("scorer failed")
                return 0.0

            return _make_stub_bot(score_fn=score, with_instance_site=True)

    if fault_arm is None:
        report = profile_deals("early_stop_w16", 2941180000, 1, Baseline())
        assert report["matched_calls"] > 0
        assert report["matched_agreement_rate"] == 1.0
        assert report["deal_final_declaration_agreement_rate"] == 1.0
    else:
        with pytest.raises(ValueError, match=rf"{fault_arm} deal .*: incomplete declaration"):
            profile_deals("early_stop_w16", 2941180000, 1, Baseline())


def _find_multi_option_state(seed: int = 17):
    """Advance a first-round deal until some seat has >= 2 legal declaration options."""
    game = Game(random.Random(seed))
    rnd = game.start_round()
    while rnd.phase == "deal":
        seat, _, _ = rnd.deal_next()
        opts = rnd.declare_options(seat)
        if len(opts) >= 2:
            return rnd, seat, opts
    raise AssertionError("expected a state with >= 2 declare options")


def test_config_validation():
    cfg = FastDeclareConfig()
    assert cfg.screen_worlds == 16
    assert cfg.early_stop_z == 1.5
    assert cfg.prune_z == 2.0
    assert cfg.event_gate is False
    assert cfg.refresh_every_cards == 4

    with pytest.raises(ValueError):
        FastDeclareConfig(screen_worlds=1)
    with pytest.raises(ValueError):
        FastDeclareConfig(early_stop_z=-0.1)
    with pytest.raises(ValueError):
        FastDeclareConfig(early_stop_z=3.0, prune_z=2.0)
    with pytest.raises(ValueError):
        FastDeclareConfig(event_gate="yes")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        FastDeclareConfig(refresh_every_cards=0)


def test_screen_declare_outcomes_early_stops_on_clear_separation():
    rng = np.random.default_rng(7)
    base = rng.normal(0.0, 0.2, size=(16, 1))
    mat = np.hstack([base, base + 0.50 + rng.normal(0.0, 0.02, (16, 1)), base - 0.30 + rng.normal(0.0, 0.02, (16, 1))])
    res = screen_declare_outcomes(mat, early_stop_z=2.5, prune_z=3.0)
    assert res.early_stopped is True
    assert res.leader == 1
    assert res.runner_up == 0
    assert res.survivors == (1,)


def test_screen_declare_outcomes_respects_value_declare_margin():
    rng = np.random.default_rng(11)
    base = rng.normal(0.0, 0.1, size=(16, 1))
    mat = np.hstack([base, base + 0.12 + rng.normal(0.0, 0.03, (16, 1))])
    res_no_margin = screen_declare_outcomes(mat, early_stop_z=2.5, prune_z=3.0, value_declare_margin=0.0)
    res_with_margin = screen_declare_outcomes(mat, early_stop_z=2.5, prune_z=3.0, value_declare_margin=0.11)
    assert res_no_margin.early_stopped is True
    assert res_with_margin.early_stopped is False
    assert res_with_margin.survivors == (0, 1)


def test_screen_declare_outcomes_prunes_dominated_and_always_keeps_slot_zero():
    rng = np.random.default_rng(13)
    base = rng.normal(0.0, 0.2, size=(16, 1))
    mat = np.hstack([
        base - 0.80 + rng.normal(0.0, 0.01, (16, 1)),
        base + 0.40 + rng.normal(0.0, 0.05, (16, 1)),
        base + 0.39 + rng.normal(0.0, 0.05, (16, 1)),
        base - 0.90 + rng.normal(0.0, 0.01, (16, 1)),
    ])
    res = screen_declare_outcomes(mat, early_stop_z=2.5, prune_z=3.0)
    assert res.early_stopped is False
    assert 0 in res.survivors
    assert 1 in res.survivors and 2 in res.survivors
    assert 3 not in res.survivors


def test_combine_declare_means_matches_full_64_worlds_and_clamps_pruned():
    rng = np.random.default_rng(19)
    full = rng.normal(0.0, 0.5, size=(64, 4))
    full[:16, 3] = 2.0
    full[16:, :3] = -1.0
    means = combine_declare_means(full[:16], full[16:, [0, 1, 2]], (0, 1, 2))
    np.testing.assert_allclose(means[:3], full[:, :3].mean(axis=0), rtol=0, atol=1e-12)
    assert means[3] < min(means[0], means[1], means[2])


def test_should_skip_mid_deal_reeval_all_triggers():
    prev = MidDealCacheEntry(
        round_key="rnd-100",
        hand_size=6,
        heuristic_key=None,
        options_key=(("H2",),),
        declaration_key=None,
        hand_snapshot=("C4", "C7", "D5", "H2", "S6", "S9"),
        played=None,
    )
    assert should_skip_mid_deal_reeval(
        prev, round_key="rnd-100", hand_size=7, heuristic_key=None, options_key=(("H2",),),
        declaration_key=None, new_cards=["C8"], trump_rank="2", refresh_every_cards=4,
    ) == (True, "cached-pass")
    assert should_skip_mid_deal_reeval(
        prev, round_key="rnd-100", hand_size=7, heuristic_key=None, options_key=(("H2",),),
        declaration_key=None, new_cards=["H9"], trump_rank="2", refresh_every_cards=4,
    ) == (False, "relevant-card")
    assert should_skip_mid_deal_reeval(
        prev, round_key="rnd-100", hand_size=7, heuristic_key=None, options_key=(("H2",),),
        declaration_key=None, new_cards=["LJ"], trump_rank="2", refresh_every_cards=4,
    ) == (False, "relevant-card")
    assert should_skip_mid_deal_reeval(
        prev, round_key="rnd-100", hand_size=7, heuristic_key=None, options_key=(("H2",),),
        declaration_key=None, new_cards=["BJ"], trump_rank="2", refresh_every_cards=4,
    ) == (False, "relevant-card")
    assert should_skip_mid_deal_reeval(
        prev, round_key="rnd-100", hand_size=7, heuristic_key=None, options_key=(("H2",),),
        declaration_key=None, new_cards=["C2"], trump_rank="2", refresh_every_cards=4,
    ) == (False, "relevant-card")
    assert should_skip_mid_deal_reeval(
        prev, round_key="rnd-100", hand_size=10, heuristic_key=None, options_key=(("H2",),),
        declaration_key=None, new_cards=["C8"], trump_rank="2", refresh_every_cards=4,
    ) == (False, "refresh-interval")
    assert should_skip_mid_deal_reeval(
        prev, round_key="rnd-100", hand_size=7, heuristic_key=("H2",), options_key=(("H2",),),
        declaration_key=None, new_cards=["C8"], trump_rank="2", refresh_every_cards=4,
    ) == (False, "heuristic-changed")
    assert should_skip_mid_deal_reeval(
        prev, round_key="rnd-100", hand_size=7, heuristic_key=None, options_key=(("H2",),),
        declaration_key=(1, ("S2",)), new_cards=["C8"], trump_rank="2", refresh_every_cards=4,
    ) == (False, "declaration-changed")
    prev_decl = MidDealCacheEntry(**{**prev.__dict__, "played": ("H2",)})
    assert should_skip_mid_deal_reeval(
        prev_decl, round_key="rnd-100", hand_size=7, heuristic_key=None, options_key=(("H2",),),
        declaration_key=None, new_cards=["C8"], trump_rank="2", refresh_every_cards=4,
    ) == (False, "prev-declared")


def test_exact_64_world_parity_when_all_outcomes_survive():
    rnd, seat, _ = _find_multi_option_state(seed=23)

    def noisy_score(pos, s):
        h = hash((pos.trump_suit, pos.banker, tuple(sorted(pos.hands[s]))))
        return ((h % 1000) - 500) / 1000.0

    base = _make_stub_bot(score_fn=noisy_score, with_instance_site=True)
    fast_bot = wrap_with_fast_declare(
        base,
        FastDeclareConfig(screen_worlds=16, early_stop_z=1e6, prune_z=1e6, event_gate=False),
    )

    c_base = base.decide_declare(rnd, seat, final=False)
    c_fast = fast_bot.decide_declare(rnd, seat, final=False)
    assert c_fast == c_base
    np.testing.assert_allclose(
        fast_bot.last_declare_record["outcome_means"],
        base.last_declare_record["outcome_means"],
        rtol=0,
        atol=1e-12,
    )
    t = fast_bot._fd_totals
    assert t["declare_calls"] == 1
    assert t["evaluated"] == 1
    assert t["stage2_runs"] == 1
    assert t["early_stopped"] == 0
    assert t["unified_errors"] == 0
    assert t["unified_rows"] == t["leaves_scored"]


def test_early_stop_saves_48_worlds_and_preserves_decision():
    rnd, seat, opts = _find_multi_option_state(seed=23)
    target_suit = opts[0][0][0]

    def strong_pref(pos, s):
        jitter = (hash(tuple(sorted(pos.hands[s]))) % 17) * 0.001
        return (1.2 if pos.trump_suit == target_suit else -0.4) + jitter

    base = _make_stub_bot(score_fn=strong_pref, with_instance_site=True)
    fast_bot = wrap_with_fast_declare(base, FastDeclareConfig(screen_worlds=16, early_stop_z=2.5, prune_z=3.0))

    c_base = base.decide_declare(rnd, seat, final=False)
    c_fast = fast_bot.decide_declare(rnd, seat, final=False)
    assert c_fast == c_base
    assert fast_bot.last_declare_record["worlds_completed"] == 16
    assert fast_bot.evaluator.rows < base.evaluator.rows
    t = fast_bot._fd_totals
    assert t["early_stopped"] == 1
    assert t["worlds_scored"] == 16
    assert t["worlds_saved"] == 48
    assert t["unified_errors"] == 0
    assert t["unified_rows"] == t["leaves_scored"]


def test_deepcopy_wrapped_bot_isolates_records_and_totals():
    """Deep-copying a wrapped site-values bot must rebind decide_declare to the copy."""
    rnd, seat, _ = _find_multi_option_state(seed=23)
    base = _make_stub_bot(score_fn=lambda pos, s: -0.5 if pos.trump_suit else 0.5, with_instance_site=True)
    wrapped = wrap_with_fast_declare(base, FastDeclareConfig(event_gate=True))
    clone = copy.deepcopy(wrapped)

    clone.decide_declare(copy.deepcopy(rnd), seat, final=False)
    assert clone.last_declare_record is not None
    assert clone._fd_totals["evaluated"] == 1
    assert clone._fd_totals["unified_errors"] == 0
    assert clone._fd_totals["unified_rows"] == clone._fd_totals["leaves_scored"]
    assert wrapped.last_declare_record is None
    assert wrapped._fd_totals is None
    assert wrapped._fd_cache is None


def test_event_gate_fires_on_server_bot_declares_copy_path(monkeypatch):
    """On server._bot_declares (which deep-copies both bot and round), round_cache_key
    persists across copies so event_skipped > 0 and declare_decision records are logged."""
    async def scenario():
        room = srv.Room(code="FD01")
        events: list[tuple[str, dict]] = []
        room.log_event = lambda kind, **kw: events.append((kind, kw))
        room.seats = [srv.Seat(name=f"Bot {i}", is_bot=True) for i in range(4)]
        room.game = Game(random.Random(31))
        room.game.start_round()
        room.ids = [{}, {}, {}, {}]
        base = _make_stub_bot(score_fn=lambda pos, s: -1.0 if pos.trump_suit else 1.0, with_instance_site=True)
        room.bot = wrap_with_fast_declare(base, FastDeclareConfig(event_gate=True, refresh_every_cards=4))
        assert round_cache_key(room.round) == round_cache_key(copy.deepcopy(room.round))

        async def _noop(_room):
            return None

        monkeypatch.setattr(srv, "broadcast", _noop)
        while room.round.phase == "deal":
            seat, idx, code = room.round.deal_next()
            room.ids[seat][idx] = code
            await srv._bot_declares(room, [seat], final=False)

        t = room.bot._fd_totals
        assert t is not None
        assert t["evaluated"] > 0
        assert t["event_skipped"] > 0
        assert t["unified_errors"] == 0
        decl_records = [rec for kind, rec in events if kind == "declare_decision"]
        assert len(decl_records) == t["evaluated"]

    asyncio.run(scenario())


def test_event_gate_skips_irrelevant_mid_deal_and_never_skips_final():
    base = _make_stub_bot(score_fn=lambda pos, s: -1.0 if pos.trump_suit else 1.0, with_instance_site=True)
    gated = wrap_with_fast_declare(base, FastDeclareConfig(event_gate=True, refresh_every_cards=4))

    game = Game(random.Random(31))
    rnd = game.start_round()
    while rnd.phase == "deal":
        seat, _, _ = rnd.deal_next()
        cards = gated.decide_declare(rnd, seat, final=False)
        if cards:
            rnd.declare(seat, cards)

    t = gated._fd_totals
    assert t["event_skipped"] > 0
    assert t["evaluated"] > 0
    assert t["unified_errors"] == 0

    skips_before = t["event_skipped"]
    evals_before = t["evaluated"]
    for seat in range(4):
        _, admitted = gated.declare_gate(rnd, seat, final=True)
        gated.decide_declare(rnd, seat, final=True)
        if admitted:
            assert gated.last_declare_record is not None
    assert t["event_skipped"] == skips_before
    assert t["evaluated"] >= evals_before


def test_duel_arm_config_and_validation_guard():
    assert ARMS == ("early_stop_w16", "early_stop_w16_gated")
    assert arm_config("early_stop_w16").event_gate is False
    assert arm_config("early_stop_w16_gated").event_gate is True
    policy = load_bd64_policy()
    assert policy["release"] == 55
    assert policy["bot_name"].endswith("-ubv-udv")
    assert policy["declare_worlds"] == 64
    assert len(policy["unified_model"]) == 8
    with pytest.raises(ValueError):
        arm_config("unknown_arm")
    with pytest.raises(ValueError):
        validate_tape_identity({"schema": "wrong"}, "early_stop_w16", 0, 0, {"manifest_sha256": "abc"})
    assert SCHEMA == "bd-declare-speed-paired-duel-v2"
