import copy
import json

import pytest

from shengji.ai.heuristic import HeuristicBot


def test_paired_producer_pins_candidate_arm_and_symmetric_faults(monkeypatch):
    from dev.bd_declare_speed import declare_duel

    model = "c" * 8
    policy = dict(bot_name="bd-fixture", manifest_sha256="b"*64,
                  unified_model=model, declare_worlds=64, play_worlds=64)

    class Bot(HeuristicBot):
        value_declare_worlds = 64
        last_declare_record = None

        def __init__(self):
            super().__init__()
            self.policy_name = policy["bot_name"]
            self._fd_totals = None

        def declare_gate(self, rnd, seat, final=False):
            return None, final

        def decide_declare(self, rnd, seat, final=False):
            self.last_declare_record = None
            if final:
                self.last_declare_record = dict(
                    evaluated=True, worlds=64, worlds_completed=64, outcome_means=[0, 1],
                    fallback_reason=None, model_ids={"value": model},
                    unified_value=dict(package=model, rows=128, trunk_forwards=128, error=None),
                )
                if self._fd_totals is not None:
                    self._fd_totals["evaluated"] += 1
                    self._fd_totals["stage2_runs"] += 1
            return None

        def decide_bury(self, rnd, seat):
            self.last_bury_record = dict(
                candidate_count=1, model_worlds=32, model_positions=32, fallback_reason=None,
                model_ids={"value": model},
                unified_value=dict(package=model, rows=32, trunk_forwards=1, error=None),
            )
            return rnd.hands[seat][:8]

        def decide_play(self, rnd, seat):
            self.last_decision_record = dict(worlds=64, belief_fallback=0)
            return super().decide_play(rnd, seat)

    class Side:
        env = {}

        def make(self, seed):
            return Bot()

    def wrap(bot, config):
        bot._fd_totals = dict(evaluated=0, stage2_runs=0)
        return bot

    monkeypatch.setattr(declare_duel, "wrap_with_fast_declare", wrap)
    arm = "early_stop_w16"
    row = declare_duel._row(arm, 100, 100, Side(), policy)
    assert declare_duel._validate(row, arm, 100, 100, policy) == row["mirrors"]
    assert declare_duel.summarize([row], arm, 100, 1, policy)["deals"] == 1

    wrong = dict(row, arm="early_stop_w16_gated")
    with pytest.raises(ValueError, match="tape identity"):
        declare_duel._validate(wrong, wrong["arm"], 100, 100, policy)
    play_deal = declare_duel.screen_duel.duel.play_deal
    monkeypatch.setattr(
        declare_duel.screen_duel.duel, "play_deal",
        lambda seed, start, control, candidate, *args, **kw:
            play_deal(seed, start, candidate, control, *args, **kw),
    )
    swapped = declare_duel._row(arm, 100, 100, Side(), policy)
    with pytest.raises(ValueError, match="policy names"):
        declare_duel._validate(swapped, arm, 100, 100, policy)

    for side in ("def", "ex"):
        for fault, index in (("fallback", 1), (1, 3)):
            bad_row = copy.deepcopy(row)
            play = next(play for play in bad_row["mirrors"][0]["plays"] if play[0] == side)
            play[index] = fault
            with pytest.raises(ValueError, match=f"fallback on side {side}"):
                declare_duel._validate(bad_row, arm, 100, 100, policy)


        bad_row = copy.deepcopy(row)
        declare = next(entry for mirror in bad_row["mirrors"] for entry in mirror["declares"]
                       if entry["side"] == side)
        declare["fallback_reason"] = "deadline"
        with pytest.raises(ValueError, match=f"declaration completion on side {side}"):
            declare_duel._validate(bad_row, arm, 100, 100, policy)


def test_profile_accepts_only_the_rt5_a_serving_pair(tmp_path):
    from dev.bd_declare_speed import declare_duel

    pair = {
        "SHENGJI_PV_UNIFIED_CKPT": "/pinned/cand.npz",
        "SHENGJI_PV_BELIEF_CKPT": "/pinned/cand-belief.npz",
        "SHENGJI_PV_UNIFIED_SHA256": "d87eed7e92acc9b17ed1743a47ef282218bd10cd86e19f44c186a2e38ed8456f",
        "SHENGJI_PV_BELIEF_SHA256": "1885595cebbb370409bbec7484e8f2690b769b26b8e9041693e72267aa89fb41",
    }
    path = tmp_path / "pair.json"
    path.write_text(json.dumps(pair))
    assert declare_duel._read_rt5_a_pair(path) == pair
    for field, wrong in (
        ("SHENGJI_PV_UNIFIED_SHA256", "75ab388c624a4ec9a2339aa893906f436cae0a931b80f9b4716f516fabeb97b1"),
        ("SHENGJI_PV_BELIEF_SHA256", "a" * 64),
    ):
        path.write_text(json.dumps(dict(pair, **{field: wrong})))
        with pytest.raises(ValueError, match="exact RT5 A"):
            declare_duel._read_rt5_a_pair(path)
