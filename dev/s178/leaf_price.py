"""Witness the R55 play-value dispatch on fixed legal roots.

Run ``python -m dev.s178.leaf_price --inputs PACKAGE_DIR`` from the repository
root with the compiled engine. Repeat ``--inputs`` for packages split across
directories. These unbudgeted fixtures include injected faults at the existing
deadline boundaries. They measure model dispatch, with no latency estimate.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import ExitStack
from copy import deepcopy
import json
from unittest.mock import patch

from dev.s170.site_evidence import G3, RT4
from dev.s171 import census
from dev.s178 import lead_anchor, reply_inventory
from dev.s178.lead_anchor import _world_snapshot
from shengji import releases
from shengji.ai.heuristic import HeuristicBot
from shengji.eval import served_config
from shengji.train.policy_value_search import LeafGreedyDeadline
from shengji.train.pv_search_policy import PVSearchBudgetExceeded

_STAGES = {"proxy": "_admit", "greedy_replies": "_greedy_finish", "root": "_score_leaves"}
_PARITY = ("work_complete", "reason", "model_ids", "admitted", "admitted_indices",
           "policy_log_odds_admitted", "selected_index", "value_means", "unified")


class _ValueWitness(releases._Witness):
    def __init__(self, manifest):
        super().__init__({row["sha256"]: name for name, row in manifest["packages"].items()})
        self.value_calls = Counter()
        self.stage = "outside"

    def _tag(self, role, sha, n=1):
        super()._tag(role, sha, n)
        if role == "unified_value":
            self.value_calls[self.stage] += 1


def _decision(side, root, seed, fault, witness=None):
    bot, rnd = side.make(seed), deepcopy(root)
    evaluator = bot.evaluator
    if evaluator.ckpt8 != G3 or bot.unified_sha256[:8] != RT4 or getattr(bot, "unified_sites", ()):
        raise ValueError("expected R55's G3 base and RT4 play readout")
    if bot.serving_budget_seconds is not None or bot.leaf_greedy_deadline_ms:
        raise ValueError("the fixture requires the teacher-unbudgeted override")
    if fault == "budget":
        bot.serving_budget_seconds = releases.WITNESS_BUDGET_SECONDS
    seat = rnd.turn
    sample, draws = bot._worlds, []
    g3_calls, stages = [], {}

    def draw(*args, **kwargs):
        worlds, attempts = sample(*args, **kwargs)
        draws.append((_world_snapshot(worlds), attempts))
        return worlds, attempts

    def refuse_g3(*args, **kwargs):
        g3_calls.append(witness.stage)
        raise RuntimeError("G3 value forward during R55 play")

    def totals():
        return bot.unified_value_rows, bot.unified_value_memo, evaluator.terminal_rows

    def wrap(stage, method):
        def run(*args, **kwargs):
            before = totals()
            if witness is not None:
                witness.stage = stage
            try:
                if fault == "leaf_deadline" and stage == "greedy_replies":
                    raise LeafGreedyDeadline
                if fault == "budget" and stage == "root":
                    raise PVSearchBudgetExceeded("fixture play budget cut")
                return method(*args, **kwargs)
            finally:
                if witness is not None:
                    if stage in stages:
                        raise ValueError(f"unexpected repeated value stage {stage}")
                    stages[stage] = tuple(b - a for a, b in zip(before, totals(), strict=True))
                    witness.stage = "outside"
        return run

    with ExitStack() as stack:
        stack.enter_context(served_config.process_env(side.env))
        stack.enter_context(patch.object(bot, "_worlds", draw))
        if witness is not None:
            stack.enter_context(witness.active())
            stack.enter_context(patch.object(evaluator.model, "probabilities", refuse_g3))
        if witness is not None or fault:
            for stage, name in _STAGES.items():
                stack.enter_context(patch.object(bot, name, wrap(stage, getattr(bot, name))))
        played = bot.decide_play(rnd, seat)
    if g3_calls:
        raise ValueError(f"G3 value forward at {g3_calls[0]}")
    if len(draws) != 1 or len(draws[0][0]) != 64:
        raise ValueError("expected one full R55 draw")
    record = bot.last_decision_record or {}
    if record.get("played") != played:
        raise ValueError("the decision record disagrees with the requested play")
    finish = bot._leaf_greedy
    cut = 0 if finish is None else finish["deadline_cut"]
    if (cut > 0) != (fault == "leaf_deadline"):
        raise ValueError("the requested greedy deadline path was not exercised")
    if fault == "budget":
        if (record.get("work_complete") is not False or record.get("reason") != "budget"
                or record.get("error_message") != "fixture play budget cut"
                or played != HeuristicBot().decide_play(rnd, seat)):
            raise ValueError("the injected budget failure did not return the heuristic")
    elif record.get("work_complete") is not True or record.get("belief_fallback_any") != 0:
        raise ValueError("the R55 value decision did not complete")
    rnd.play(seat, played)
    return record, draws, stages, cut


def measure_root(side, root, seed, *, fault=None):
    """Compare a control to the same draw and decision with a G3 forward forbidden."""
    if fault not in (None, "leaf_deadline", "budget"):
        raise ValueError("unknown fixture fault")
    if root.phase != "play" or root.trick is None:
        raise ValueError("the fixture requires a legal play root")
    manifest = releases.load(census.RELEASE)
    witness = _ValueWitness(manifest)
    base, draws, _, base_cut = _decision(side, root, seed, fault)
    seen, traced_draws, stages, cut = _decision(side, root, seed, fault, witness)
    if draws != traced_draws or cut != base_cut or seen["played"] != base["played"] or any(
        seen.get(k) != base.get(k) for k in _PARITY
    ):
        raise ValueError("the G3 guard changed the draw or R55 decision")
    unified = seen["unified"]
    if unified["package"] != RT4 or unified["value_left"] or unified["reply_left"]:
        raise ValueError("R55 left nonterminal value or reply rows uncovered")
    rt4_package = manifest["stages"]["follow"]["value"]
    rt4_key = f"unified_value {rt4_package}"
    if witness.stage_report("outside")["value"]:
        raise ValueError("a model scored values outside the witnessed play stages")
    report = {}
    for stage, (rows, memo, exact) in stages.items():
        live = witness.stage_report(stage)
        forwarded = live["counts"].get(rt4_key, 0)
        if forwarded != rows - memo or live["value"] not in ([], [rt4_package]):
            raise ValueError(f"unexpected model coverage at {stage}")
        report[stage] = dict(rt4_rows=rows, rt4_memo=memo, rt4_calls=witness.value_calls[stage],
                             rt4_forwarded_rows=forwarded, exact_rows=exact)
    if sum(r["rt4_rows"] for r in report.values()) != unified["value_rows"]:
        raise ValueError("play value count disagrees with the decision record")
    if fault != "budget":
        expected = {
            "proxy": seen.get("singleton_probe_evaluations", 0),
            "greedy_replies": seen["leaf_greedy_reply_evaluations"],
            "root": seen["value_evaluations"],
        }
        for stage, count in expected.items():
            row = report.get(stage, {})
            if row.get("rt4_rows", 0) + row.get("exact_rows", 0) != count:
                raise ValueError(f"scored row count disagrees with the {stage} record")
    return dict(played=seen["played"], admitted=seen.get("admitted"), worlds=len(draws[0][0]),
                complete=seen["work_complete"], cut_leaves=cut, stages=report,
                model_ids=seen["model_ids"], g3_calls=0, value_left=unified["value_left"])


def terminal_fixture():
    """Play the reply fixture to the last seat of its final trick."""
    root = reply_inventory.fixture()
    bot = HeuristicBot()
    while root.phase == "play":
        plays = root.trick.plays
        if len(plays) == 3 and len(root.hands[root.turn]) == len(plays[0].cards):
            return root
        root.play(root.turn, bot.decide_play(root, root.turn))
    raise ValueError("the fixed round did not reach a terminal last-seat follow")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", action="append", required=True)
    args = parser.parse_args(argv)
    side = census.Side(census.served_env(args.inputs, overrides=("teacher-unbudgeted",)))
    lead, follow, terminal = lead_anchor.fixture(), reply_inventory.fixture(), terminal_fixture()
    lead_seed = census.seat_seed(lead_anchor.FIXTURE_SEED, lead.turn)
    follow_seed = census.seat_seed(reply_inventory.FIXTURE_SEED, follow.turn)
    report = {
        "greedy_lead": measure_root(side, lead, lead_seed),
        "leaf_deadline_follow": measure_root(side, follow, follow_seed, fault="leaf_deadline"),
        "play_budget_follow": measure_root(side, follow, follow_seed, fault="budget"),
        "terminal_follow": measure_root(
            side, terminal, census.seat_seed(reply_inventory.FIXTURE_SEED, terminal.turn)),
    }
    print(json.dumps(report, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
