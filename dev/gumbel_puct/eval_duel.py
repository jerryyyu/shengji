"""Executable S166/Step-1 true-deal regret gate and validity-guarded paired DEV duel runner.

Two fail-closed entrypoints:

1. ``evaluate_true_deal_regret`` / ``run_matched_root_gate`` (CLI ``--mode regret``):
   Evaluates matched flat baseline and Gumbel-PUCT on the exact same sampled world
   draw for each cached decision root against a true-deal yardstick. Refuses empty
   cohorts, cohort size mismatches, incomplete world delivery, nonfinite yardstick
   values, or faults on either arm, and reports the S166 gate metrics
   (disagreement >= 10%, regret change 95% upper bound < 0) plus full eval costs.
2. ``run_paired_duel`` (CLI ``--mode duel``):
   Plays rank-mixed, seat-swapped paired deals using engine ``level_change``
   (``validity.engine_level_outcome``), enforcing a per-round play cap and calling
   ``server/scripts/expert_labels/validity.py`` guards symmetrically on BOTH arms
   (``arm_fault_ceilings``, ``worlds_delivered``, ``outcome_consistency``, ``combine``)
   before computing any aggregate outcome.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
from pathlib import Path
import random
import socket
import subprocess
import sys
import time
from typing import Callable, Sequence

import numpy as np

_ROOT = Path(__file__).resolve().parents[2]
_VALIDITY_DIR = str(_ROOT / "server" / "scripts" / "expert_labels")
if _VALIDITY_DIR not in sys.path:
    sys.path.insert(0, _VALIDITY_DIR)

import validity as va  # noqa: E402

from shengji import releases  # noqa: E402
from shengji.ai.env import observe_committed_play, prepare_round  # noqa: E402
from shengji.engine.cards import Ordering, total_points  # noqa: E402
from shengji.engine.game import Game  # noqa: E402
from shengji.engine.round import Round, Trick, TrickPlay  # noqa: E402
from shengji.eval import served_config  # noqa: E402
from shengji.train.leaf_screen import RANKS, _game_factory_for  # noqa: E402
from shengji.train.pv_search_policy import FALLBACK_SCHEMA  # noqa: E402

from .bot import wrap_with_gumbel_puct  # noqa: E402
from .search import GumbelPUCTConfig  # noqa: E402

FIRST_INDICES = (0, 3, 5, 8)
DEFAULT_PLAY_CAP_SECONDS = 300.0
S166_MIN_DISAGREEMENT = 0.10


def _parse_int_tuple(raw: str) -> tuple[int, ...]:
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    if not parts:
        raise argparse.ArgumentTypeError("expected a comma-separated list of positive integers")
    return tuple(int(p) for p in parts)


def _round_plan(index: int) -> tuple[str, str, int | None]:
    if index % 10 in FIRST_INDICES:
        return ("first", "2", None)
    return ("fixed_banker", RANKS[index % 13], index % 4)


def _tree_sha() -> str:
    try:
        out = subprocess.check_output(
            ["git", "-C", str(_ROOT), "rev-parse", "HEAD"],
            stderr=subprocess.DEVNULL,
            text=True,
        )
        return out.strip()
    except Exception:
        return "unknown"


def _percentiles(values: Sequence[float]) -> dict[str, float]:
    if not values:
        return {"p50": math.nan, "p90": math.nan, "max": math.nan}
    arr = np.asarray(values, dtype=np.float64)
    return {
        "p50": float(np.percentile(arr, 50)),
        "p90": float(np.percentile(arr, 90)),
        "max": float(np.max(arr)),
    }


def _round_outcome_row(rnd: Round, ex_team: int) -> dict:
    banker = int(rnd.banker)
    attacker_points = int(rnd.attacker_points)
    kitty_points = int(total_points(rnd.buried))
    last_winner = int(rnd.history[-1].winner)
    last_play_size = len(rnd.history[-1].plays[0].cards)
    attackers_last = (last_winner % 2) != (banker % 2)
    kitty_bonus = kitty_points * va.KITTY_MULTIPLIER * last_play_size if attackers_last else 0
    winner_team, level_change = va.engine_level_outcome(attacker_points, banker)
    ex_levels = level_change if winner_team == ex_team else -level_change
    ex_attacks = ex_team != (banker % 2)
    return {
        "banker": banker,
        "attacker_points": attacker_points,
        "kitty_points": kitty_points,
        "kitty_bonus": kitty_bonus,
        "last_trick_winner": last_winner,
        "winner_team": int(winner_team),
        "level_change": int(level_change),
        "ex_team": int(ex_team),
        "ex_levels": int(ex_levels),
        "ex_role": "attacker" if ex_attacks else "banker",
        "ex_attacker_points_signed": int(attacker_points if ex_attacks else -attacker_points),
    }


def load_cached_roots(path: Path) -> list[dict]:
    """Load cached decision roots from JSON or JSONL for the Step-1/S166 gate.

    Each entry holds a serialized ``Round`` snapshot (``trump_suit``,
    ``trump_rank``, ``banker``, ``turn``, ``hands``, ``buried``,
    ``attacker_points``, ``history``, ``trick``) plus optional
    ``true_action_values`` (mapping sorted card tuples joined by commas to
    true-deal values) and ``seat``.
    """
    raw = path.read_text().strip()
    if not raw:
        raise ValueError(f"cached root file is empty: {path}")
    if raw.startswith("["):
        items = json.loads(raw)
    else:
        items = [json.loads(line) for line in raw.splitlines() if line.strip()]
    if not items:
        raise ValueError(f"cached root file contains zero roots: {path}")
    return items


def deserialize_root(item: dict) -> tuple[Round, int]:
    """Reconstruct a live ``Round`` and acting ``seat`` from a cached root record."""
    r = Round(trump_rank=str(item["trump_rank"]), banker=int(item["banker"]))
    r.trump_suit = item.get("trump_suit")
    r.trump_is_nt = r.trump_suit is None
    r.ordering = Ordering(r.trump_suit, r.trump_rank)
    r.phase = "play"
    r.hands = [list(h) for h in item["hands"]]
    r.buried = list(item["buried"])
    r.attacker_points = int(item.get("attacker_points", 0))
    r.history = []
    for t in item.get("history", []):
        trick = Trick(leader=int(t["leader"]))
        trick.plays = [TrickPlay(seat=int(p["seat"]), cards=list(p["cards"])) for p in t["plays"]]
        trick.winner = int(t["winner"]) if t.get("winner") is not None else None
        r.history.append(trick)
    cur = item.get("trick")
    if cur is not None:
        trick = Trick(leader=int(cur["leader"]))
        trick.plays = [TrickPlay(seat=int(p["seat"]), cards=list(p["cards"])) for p in cur.get("plays", [])]
        r.trick = trick
    else:
        r.trick = Trick(leader=int(item["turn"]))
    r.turn = int(item["turn"])
    seat = int(item.get("seat", r.turn))
    return r, seat


def serialize_root(
    rnd: Round,
    seat: int,
    *,
    true_action_values: dict[str, float] | None = None,
) -> dict:
    """Serialize a live ``Round`` root for reproducible cached-root gates."""
    rec: dict = {
        "seat": int(seat),
        "turn": int(rnd.turn),
        "banker": int(rnd.banker),
        "trump_suit": rnd.trump_suit,
        "trump_rank": str(rnd.trump_rank),
        "hands": [list(h) for h in rnd.hands],
        "buried": list(rnd.buried),
        "attacker_points": int(rnd.attacker_points),
        "history": [
            {
                "leader": int(t.leader),
                "winner": int(t.winner) if t.winner is not None else None,
                "plays": [{"seat": int(p.seat), "cards": list(p.cards)} for p in t.plays],
            }
            for t in rnd.history
        ],
        "trick": (
            {
                "leader": int(rnd.trick.leader),
                "plays": [{"seat": int(p.seat), "cards": list(p.cards)} for p in rnd.trick.plays],
            }
            if rnd.trick is not None
            else None
        ),
    }
    if true_action_values is not None:
        rec["true_action_values"] = {str(k): float(v) for k, v in true_action_values.items()}
    return rec


def evaluate_true_deal_regret(
    roots: Sequence[tuple[Round, int]],
    baseline_fn: Callable[[Round, int], Sequence[str]],
    candidate_fn: Callable[[Round, int], tuple[Sequence[str], dict]],
    true_value_fn: Callable[[Round, int, Sequence[str]], float],
    *,
    expected_count: int | None = None,
    expected_worlds: int | None = None,
    min_disagreement: float = S166_MIN_DISAGREEMENT,
) -> dict:
    """Compare ``candidate_fn`` vs ``baseline_fn`` against ``true_value_fn`` on paired roots.

    Fail-closed checks (all raise before publishing any aggregate):
    - non-empty cohort and exact match to ``expected_count`` when given;
    - finite paired yardstick values (no NaN/Inf);
    - zero candidate or baseline faults (including ``FALLBACK_SCHEMA``);
    - complete delivered worlds matching ``expected_worlds`` when given.

    Reports S166 gate metrics: ``disagreement_rate`` (bar >= ``min_disagreement``),
    ``mean_regret_change`` (``base - cand``, negative = lower regret) with its
    95% CI upper bound (bar < 0), plus ``mean_regret_drop = -mean_regret_change``
    and full halving + depth-2 + view-row counts.
    """
    n = len(roots)
    if n == 0:
        raise ValueError("refusing to evaluate empty root cohort")
    if expected_count is not None and n != int(expected_count):
        raise ValueError(f"cohort size mismatch: got {n} roots, expected {expected_count}")

    regret_drops: list[float] = []
    rows: list[dict] = []
    candidate_faults = 0
    baseline_faults = 0
    world_shortfalls = 0
    halving_evals = 0
    depth2_evals = 0
    total_evals = 0
    policy_view_rows = 0
    infoset_groups = 0
    infoset_shared = 0
    overrides = 0
    changed = 0

    for idx, (rnd, seat) in enumerate(roots):
        base_out = baseline_fn(copy.deepcopy(rnd), seat)
        if isinstance(base_out, tuple) and len(base_out) == 2 and isinstance(base_out[1], dict):
            base_act, base_rec = list(base_out[0]), base_out[1]
            if base_rec.get("schema") == FALLBACK_SCHEMA or base_rec.get("fault"):
                baseline_faults += 1
        else:
            base_act = list(base_out)

        cand_act, fields = candidate_fn(copy.deepcopy(rnd), seat)
        cand_act = list(cand_act)
        if (
            fields.get("schema") == FALLBACK_SCHEMA
            or fields.get("gumbel_depth2_skipped", "").startswith("error:")
            or fields.get("gumbel_skipped") == "fallback"
        ):
            candidate_faults += 1
        if (
            expected_worlds is not None
            and fields.get("gumbel_applied")
            and int(fields.get("gumbel_worlds_used", 0)) != int(expected_worlds)
        ):
            world_shortfalls += 1

        base_val = float(true_value_fn(rnd, seat, base_act))
        cand_val = float(true_value_fn(rnd, seat, cand_act))
        if not (math.isfinite(base_val) and math.isfinite(cand_val)):
            raise ValueError(
                f"nonfinite true-deal yardstick at root {idx}: base={base_val!r}, cand={cand_val!r}"
            )
        drop = cand_val - base_val
        regret_drops.append(drop)
        if sorted(base_act) != sorted(cand_act):
            changed += 1
        halving_evals += int(fields.get("gumbel_halving_evals", 0))
        depth2_evals += int(fields.get("gumbel_depth2_evals", 0))
        total_evals += int(fields.get("gumbel_total_evals", 0))
        policy_view_rows += int(fields.get("gumbel_policy_view_rows", 0))
        infoset_groups += int(fields.get("gumbel_infoset_groups", 0))
        infoset_shared += int(fields.get("gumbel_infoset_shared_decisions", 0))
        overrides += int(bool(fields.get("gumbel_depth2_override")))
        rows.append({
            "index": idx,
            "seat": int(seat),
            "baseline_action": base_act,
            "candidate_action": cand_act,
            "baseline_true_value": base_val,
            "candidate_true_value": cand_val,
            "regret_drop": drop,
            "regret_change": -drop,
        })

    total_faults = candidate_faults + baseline_faults + world_shortfalls
    if total_faults > 0:
        raise RuntimeError(
            f"refusing to publish regret summary with faults: "
            f"candidate={candidate_faults}, baseline={baseline_faults}, world_shortfalls={world_shortfalls}"
        )

    arr = np.asarray(regret_drops, dtype=np.float64)
    mean_drop = float(arr.mean())
    se = float(arr.std(ddof=1) / math.sqrt(n)) if n >= 2 else math.inf
    ci95 = [mean_drop - 1.96 * se, mean_drop + 1.96 * se] if math.isfinite(se) else [math.nan, math.nan]
    mean_regret_change = -mean_drop
    regret_change_ci95 = (
        [mean_regret_change - 1.96 * se, mean_regret_change + 1.96 * se]
        if math.isfinite(se)
        else [math.nan, math.nan]
    )
    disagreement_rate = float(changed) / float(n)
    passes_s166 = bool(
        disagreement_rate >= float(min_disagreement)
        and math.isfinite(regret_change_ci95[1])
        and regret_change_ci95[1] < 0.0
    )
    return {
        "decisions": n,
        "faults": total_faults,
        "baseline_faults": baseline_faults,
        "candidate_faults": candidate_faults,
        "world_shortfalls": world_shortfalls,
        "disagreement_rate": disagreement_rate,
        "changed_decisions": changed,
        "mean_regret_drop": mean_drop,
        "mean_regret_change": mean_regret_change,
        "se": se,
        "ci95": ci95,
        "regret_change_ci95": regret_change_ci95,
        "passes_s166_gate": passes_s166,
        "depth2_overrides": overrides,
        "halving_evals": halving_evals,
        "depth2_evals": depth2_evals,
        "total_evals": total_evals,
        "policy_view_rows": policy_view_rows,
        "infoset_groups": infoset_groups,
        "infoset_shared_decisions": infoset_shared,
        "rows": rows,
    }


def run_matched_root_gate(
    cached_items: Sequence[dict],
    make_baseline: Callable[[int], object],
    make_candidate: Callable[[int], object],
    *,
    true_value_fn: Callable[[Round, int, Sequence[str]], float] | None = None,
    expected_worlds: int | None = None,
    seed: int = 0,
) -> dict:
    """Run matched flat baseline and Gumbel candidate on the EXACT same world draw per root."""
    if not cached_items:
        raise ValueError("refusing to run matched root gate on empty cohort")

    roots = [deserialize_root(item) for item in cached_items]
    base_bot = make_baseline(seed)
    cand_bot = make_candidate(seed)

    # Pre-draw one matched world ensemble per root from the baseline sampler so
    # flat baseline and Gumbel halving see identical sampled worlds.
    shared_worlds: list[list] = []
    for idx, (rnd, seat) in enumerate(roots):
        w_draw, _ = base_bot._worlds(copy.deepcopy(rnd), seat)
        if expected_worlds is not None and len(w_draw) != int(expected_worlds):
            raise RuntimeError(
                f"matched world draw at root {idx} delivered {len(w_draw)}/{expected_worlds} worlds"
            )
        shared_worlds.append(list(w_draw))

    idx_iter_base = iter(range(len(roots)))
    idx_iter_cand = iter(range(len(roots)))

    def _base_decide(rnd: Round, seat: int):
        idx = next(idx_iter_base)
        worlds = shared_worlds[idx]
        anchor = list(base_bot._legal(rnd, seat, [list(rnd.hands[seat][:1])]).actions[0]) if not hasattr(base_bot, "decide_play") else None
        # Evaluate baseline on the exact shared worlds when _value_means/_admit are available.
        from shengji.ai.cwv_policy import default_finisher
        from shengji.harvest.legal import enumerate_legal
        anc = list(default_finisher().decide_play(rnd, seat))
        legal = base_bot._legal(rnd, seat, [anc]) if hasattr(base_bot, "_legal") else enumerate_legal(rnd, seat, cap=base_bot.cap, must_include=[anc])
        actions = list(legal.actions)
        if len(actions) == 1:
            return list(actions[0]), {"worlds": len(worlds)}
        prefs = base_bot.scores(rnd, seat, actions, worlds).mean(axis=0)
        anc_key = tuple(sorted(anc))
        anc_idx = next(i for i, a in enumerate(actions) if tuple(sorted(a)) == anc_key)
        if hasattr(base_bot, "_admission"):
            chosen = base_bot._admission(rnd, seat, actions, prefs, anc_idx, worlds)
        else:
            chosen = base_bot._admit(rnd, seat, actions, prefs, anc_idx)
        admitted = [list(actions[i]) for i in chosen]
        if len(admitted) == 1:
            return admitted[0], {"worlds": len(worlds)}
        if hasattr(base_bot, "_leaf_greedy"):
            base_bot._leaf_greedy = None
        if hasattr(base_bot, "_value_means"):
            means, _ = base_bot._value_means(rnd, seat, admitted, worlds)
        else:
            sums, _ = base_bot._score_leaves(rnd, seat, admitted, worlds)
            means = sums / len(worlds)
        best = int(np.argmax(means))
        return admitted[best], {"worlds": len(worlds)}

    def _cand_decide(rnd: Round, seat: int):
        idx = next(idx_iter_cand)
        return cand_bot.decide_play_gumbel(rnd, seat, worlds=shared_worlds[idx])

    value_lookup = [item.get("true_action_values") for item in cached_items]
    root_pos = {id(r): i for i, (r, _) in enumerate(roots)}

    def _yardstick(rnd: Round, seat: int, action: Sequence[str]) -> float:
        if true_value_fn is not None:
            return float(true_value_fn(rnd, seat, action))
        pos = root_pos.get(id(rnd))
        table = value_lookup[pos] if pos is not None else None
        if not isinstance(table, dict):
            raise ValueError("cached root missing true_action_values and no true_value_fn supplied")
        key = ",".join(sorted(action))
        if key not in table:
            raise ValueError(f"missing true_action_values entry for action {key!r} at root {pos}")
        return float(table[key])

    return evaluate_true_deal_regret(
        roots,
        _base_decide,
        _cand_decide,
        _yardstick,
        expected_count=len(roots),
        expected_worlds=expected_worlds,
    )


def _play_prepared_with_tracking(
    game: Game,
    policies: Sequence,
    cand_team: int,
    play_cap_seconds: float,
    *,
    expected_worlds: dict[str, int] | None = None,
) -> tuple[dict, dict[str, dict[str, int]], list[tuple], dict[str, list[float]]]:
    rnd = game.round
    arm_counts = {
        "baseline": {"decisions": 0, "play_fallback": 0},
        "candidate": {"decisions": 0, "play_fallback": 0},
    }
    world_records: list[tuple] = []
    latencies: dict[str, list[float]] = {"baseline": [], "candidate": []}
    play_started = time.perf_counter()

    while rnd.phase == "play":
        if time.perf_counter() - play_started > play_cap_seconds:
            raise RuntimeError(f"play cap {play_cap_seconds}s exceeded")
        seat = rnd.turn
        arm = "candidate" if (seat % 2) == cand_team else "baseline"
        t0 = time.perf_counter()
        cards = policies[seat].decide_play(rnd, seat)
        latencies[arm].append(time.perf_counter() - t0)
        arm_counts[arm]["decisions"] += 1

        rec = getattr(policies[seat], "last_decision_record", None)
        is_fallback = isinstance(rec, dict) and rec.get("schema") == FALLBACK_SCHEMA
        if is_fallback:
            arm_counts[arm]["play_fallback"] += 1
            if expected_worlds is not None:
                world_records.append((arm, va.FALLBACK, None))
        elif expected_worlds is not None and isinstance(rec, dict):
            gp = rec.get("gumbel_puct") if isinstance(rec.get("gumbel_puct"), dict) else rec
            w_used = gp.get("gumbel_worlds_used") if arm == "candidate" else rec.get("worlds")
            if isinstance(w_used, int) and w_used > 0:
                world_records.append((arm, va.SEARCH, w_used))

        rnd.play(seat, cards)
        observe_committed_play(rnd, policies)

    row = _round_outcome_row(rnd, cand_team)
    return row, arm_counts, world_records, latencies


def run_paired_duel(
    make_baseline: Callable[[int], object],
    make_candidate: Callable[[int], object],
    seeds: Sequence[int],
    *,
    shared_prepare: bool = True,
    rank_mixed: bool = True,
    play_cap_seconds: float = DEFAULT_PLAY_CAP_SECONDS,
    expected_worlds: dict[str, int] | None = None,
    tier: str = "DEV",
) -> dict:
    """Run rank-mixed seat-swapped paired deals with symmetric ``validity.py`` checks.

    Uses engine ``level_change`` (``validity.engine_level_outcome``) and validates
    ``arm_fault_ceilings`` (both arms), ``outcome_consistency``, and optional
    ``worlds_delivered`` BEFORE computing any mean/CI. Refuses to publish an
    aggregate on any validity failure or candidate depth-2 error.
    """
    if not seeds:
        raise ValueError("refusing to run paired duel on empty seed list")

    seed0 = int(seeds[0])
    paired_deltas: list[float] = []
    deal_rows: list[dict] = []
    outcome_rows: list[dict] = []
    per_arm_counts = {
        "baseline": {"decisions": 0, "play_fallback": 0},
        "candidate": {"decisions": 0, "play_fallback": 0},
    }
    all_world_records: list[tuple] = []
    all_latencies: dict[str, list[float]] = {"baseline": [], "candidate": []}

    cand_decisions = 0
    cand_overrides = 0
    cand_depth2_applied = 0
    cand_depth2_errors = 0
    cand_halving_evals = 0
    cand_depth2_evals = 0
    cand_total_evals = 0
    cand_policy_view_rows = 0
    cand_seconds = 0.0
    total_seconds = 0.0

    for seed in seeds:
        s_int = int(seed)
        if rank_mixed:
            kind, rank, fixed = _round_plan(s_int - seed0)
        else:
            kind, rank, fixed = ("first", "2", None)

        def _make_game() -> Game:
            if kind == "first":
                return Game(rng=random.Random(s_int))
            return _game_factory_for(rank, fixed)(random.Random(s_int))

        prepared_game = None
        if shared_prepare:
            base_game = _make_game()
            prep_policies = [make_baseline(s_int * 16 + s + 7) for s in range(4)]
            prepare_round(base_game, prep_policies)
            prepared_game = base_game

        pair_scores: list[float] = []
        for swap in (0, 1):
            policies = [
                make_candidate(s_int * 16 + s + 7)
                if (s % 2) == swap
                else make_baseline(s_int * 16 + s + 7)
                for s in range(4)
            ]
            t0 = time.perf_counter()
            if prepared_game is not None:
                game = copy.deepcopy(prepared_game)
            else:
                game = _make_game()
                prepare_round(game, policies)

            row, arm_counts, w_recs, lats = _play_prepared_with_tracking(
                game,
                policies,
                swap,
                play_cap_seconds=play_cap_seconds,
                expected_worlds=expected_worlds,
            )
            elapsed = time.perf_counter() - t0
            total_seconds += elapsed
            outcome_rows.append(row)
            pair_scores.append(float(row["ex_levels"]))
            for arm in ("baseline", "candidate"):
                per_arm_counts[arm]["decisions"] += arm_counts[arm]["decisions"]
                per_arm_counts[arm]["play_fallback"] += arm_counts[arm]["play_fallback"]
                all_latencies[arm].extend(lats[arm])
            all_world_records.extend(w_recs)

            for s in range(4):
                totals = getattr(policies[s], "_gumbel_totals", None)
                if (s % 2) == swap and isinstance(totals, dict):
                    cand_decisions += int(totals.get("applied", 0))
                    cand_overrides += int(totals.get("depth2_overrides", 0))
                    cand_depth2_applied += int(totals.get("depth2_applied", 0))
                    cand_depth2_errors += int(totals.get("depth2_errors", 0))
                    cand_halving_evals += int(totals.get("halving_evals", 0))
                    cand_depth2_evals += int(totals.get("depth2_evals", 0))
                    cand_total_evals += int(totals.get("total_evals", 0))
                    cand_policy_view_rows += int(totals.get("policy_view_rows", 0))
                    cand_seconds += float(totals.get("seconds", 0.0))

        deal_delta = 0.5 * (pair_scores[0] + pair_scores[1])
        paired_deltas.append(deal_delta)
        deal_rows.append({
            "seed": s_int,
            "round_kind": kind,
            "trump_rank": rank,
            "cand_even_level": pair_scores[0],
            "cand_odd_level": pair_scores[1],
            "paired_delta": deal_delta,
        })

    # Symmetric validity checks BEFORE computing any outcome.
    ceilings = dict(play_fallback=0.001, belief_fallback=None, bury_fallback=None, declare_abandon=None)
    checks = [
        va.arm_fault_ceilings(per_arm_counts, ceilings=ceilings, arms=("baseline", "candidate"), tier=tier),
        va.outcome_consistency(
            outcome_rows,
            tier=tier,
            require=va.CORE_OUTCOME_FIELDS + ("kitty_points", "last_trick_winner", "ex_team", "ex_levels", "ex_role"),
        ),
    ]
    if expected_worlds is not None:
        checks.append(va.worlds_delivered(all_world_records, expected_worlds, tier=tier))
    combined = va.combine(checks, tier=tier)

    if cand_depth2_errors > 0 or combined["verdict"] != va.VALID:
        raise RuntimeError(
            f"refusing to publish paired duel summary "
            f"(verdict={combined['verdict']}, depth2_errors={cand_depth2_errors}, "
            f"reasons={combined['reasons']})"
        )

    arr = np.asarray(paired_deltas, dtype=np.float64)
    n = len(arr)
    mean = float(arr.mean())
    se = float(arr.std(ddof=1) / math.sqrt(n)) if n >= 2 else math.inf
    ci95_lo = mean - 1.96 * se if math.isfinite(se) else math.nan
    ci95_hi = mean + 1.96 * se if math.isfinite(se) else math.nan
    lb80 = mean - 0.8416212335729143 * se if math.isfinite(se) else math.nan
    return {
        "verdict": combined["verdict"],
        "validity": combined,
        "deals": n,
        "rounds": 2 * n,
        "faults": cand_depth2_errors,
        "arm_counts": per_arm_counts,
        "mean_paired_delta": mean,
        "se": se,
        "ci95": [ci95_lo, ci95_hi],
        "lb80": lb80,
        "latency_seconds": {
            "baseline": _percentiles(all_latencies["baseline"]),
            "candidate": _percentiles(all_latencies["candidate"]),
        },
        "cand_decisions_sampled": cand_decisions,
        "cand_depth2_applied": cand_depth2_applied,
        "cand_depth2_overrides": cand_overrides,
        "cand_halving_evals": cand_halving_evals,
        "cand_depth2_evals": cand_depth2_evals,
        "cand_total_evals": cand_total_evals,
        "cand_policy_view_rows": cand_policy_view_rows,
        "cand_seconds": cand_seconds,
        "total_wall_seconds": total_seconds,
        "deal_rows": deal_rows,
        "provenance": {
            "host": socket.gethostname(),
            "tree_sha": _tree_sha(),
            "rank_mixed": bool(rank_mixed),
            "play_cap_seconds": float(play_cap_seconds),
        },
    }


def _rewrite_env_prefixes(env: dict[str, str], prefix_maps: dict[str, str]) -> dict[str, str]:
    out = dict(env)
    for k, val in list(out.items()):
        for src, dst in prefix_maps.items():
            if isinstance(val, str) and (val == src or val.startswith(src.rstrip("/") + "/")):
                out[k] = dst.rstrip("/") + val[len(src.rstrip("/")):]
    return out


def _build_served_factories(args, gumbel_cfg: GumbelPUCTConfig):
    if args.release is not None:
        manifest = releases.load(int(args.release))
        paths = {}
        for directory in args.package_dir:
            paths.update(releases.package_paths(manifest, Path(directory).resolve()))
        env = releases.local_env(manifest, paths)
    else:
        prefix_maps = {}
        for item in args.map:
            if "=" not in item:
                raise ValueError(f"expected --map VOLUME=LOCAL, got {item!r}")
            k, v = item.split("=", 1)
            prefix_maps[k] = v
        env = served_config.served_env(
            fly_toml=args.fly_toml,
            overrides=args.override,
        )
        if prefix_maps:
            env = _rewrite_env_prefixes(env, prefix_maps)

    def make_base(seed: int):
        _, bot = served_config.build_served_bot(env, seed=seed)
        return bot

    def make_cand(seed: int):
        return wrap_with_gumbel_puct(make_base(seed), gumbel_cfg)

    return make_base, make_cand, env


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("regret", "duel"), default="regret",
                        help="Run the Step-1/S166 cached-root regret gate or a paired DEV duel")
    parser.add_argument("--roots-file", type=Path, default=None,
                        help="JSON/JSONL cached root file required for --mode regret")
    parser.add_argument("--expected-worlds", type=int, default=None,
                        help="Require every search decision to deliver this exact world count")
    parser.add_argument("--deals", type=int, default=20, help="Number of paired deals (2 rounds each)")
    parser.add_argument("--seed-start", type=int, default=2990000020, help="Starting deal seed")
    parser.add_argument("--release", type=int, default=None, help="Load pinned release manifest (e.g. 55)")
    parser.add_argument("--package-dir", action="append", default=[], help="Local package directory for --release")
    parser.add_argument("--fly-toml", type=str, default=None, help="Path to fly.toml")
    parser.add_argument("--map", action="append", default=[], help="Path prefix mapping SRC=LOCAL (e.g. /data=./models)")
    parser.add_argument("--override", action="append", default=[],
                        help="Optional named served_config overrides (default: served budgets)")
    parser.add_argument("--initial-k", type=int, default=16)
    parser.add_argument("--world-stages", type=_parse_int_tuple, default=(16, 16, 32))
    parser.add_argument("--keep-counts", type=_parse_int_tuple, default=(8, 4, 2))
    parser.add_argument("--depth2-worlds", type=int, default=32)
    parser.add_argument("--depth2-root-k", type=int, default=4)
    parser.add_argument("--depth2-view-worlds", type=int, default=4)
    parser.add_argument("--depth2-min-group-size", type=int, default=8)
    parser.add_argument("--no-depth2", action="store_true")
    parser.add_argument("--no-heldout-split", action="store_true")
    parser.add_argument("--no-shared-prepare", action="store_true")
    parser.add_argument("--play-cap", type=float, default=DEFAULT_PLAY_CAP_SECONDS)
    parser.add_argument("--zmin", type=float, default=1.0)
    parser.add_argument("--out", type=Path, default=None, help="Optional JSON summary output path")
    args = parser.parse_args(argv)

    cfg = GumbelPUCTConfig(
        initial_k=args.initial_k,
        world_stages=args.world_stages,
        keep_counts=args.keep_counts,
        depth2_enabled=not args.no_depth2,
        depth2_worlds=args.depth2_worlds,
        depth2_root_k=args.depth2_root_k,
        depth2_view_worlds=args.depth2_view_worlds,
        depth2_min_group_size=args.depth2_min_group_size,
        depth2_heldout_split=not args.no_heldout_split,
        zmin=args.zmin,
        fail_closed=True,
    )
    make_base, make_cand, env = _build_served_factories(args, cfg)

    if args.mode == "regret":
        if args.roots_file is None:
            parser.error("--roots-file is required for --mode regret")
        items = load_cached_roots(args.roots_file)
        result = run_matched_root_gate(
            items,
            make_base,
            make_cand,
            expected_worlds=args.expected_worlds,
            seed=args.seed_start,
        )
        print(
            f"S166/Step-1 regret gate ({result['decisions']} roots): "
            f"disagreement={100.0 * result['disagreement_rate']:.1f}%, "
            f"regret_change={result['mean_regret_change']:+.4f} "
            f"(95% CI=[{result['regret_change_ci95'][0]:+.4f}, {result['regret_change_ci95'][1]:+.4f}]), "
            f"passes_s166={result['passes_s166_gate']}, evals={result['total_evals']}"
        )
    else:
        seeds = [args.seed_start + i for i in range(args.deals)]
        exp_w = (
            {"baseline": int(args.expected_worlds), "candidate": int(args.expected_worlds)}
            if args.expected_worlds is not None
            else None
        )
        result = run_paired_duel(
            make_base,
            make_cand,
            seeds,
            shared_prepare=not args.no_shared_prepare,
            rank_mixed=True,
            play_cap_seconds=args.play_cap,
            expected_worlds=exp_w,
        )
        print(
            f"Paired Gumbel-PUCT vs baseline ({result['deals']} deals / {result['rounds']} rounds, "
            f"verdict={result['verdict']}): delta={result['mean_paired_delta']:+.4f} +/- {result['se']:.4f} "
            f"(LB80={result['lb80']:+.4f}, 95% CI=[{result['ci95'][0]:+.4f}, {result['ci95'][1]:+.4f}], "
            f"p90 base={result['latency_seconds']['baseline']['p90']:.3f}s "
            f"cand={result['latency_seconds']['candidate']['p90']:.3f}s)"
        )

    result["config"] = {
        "mode": args.mode,
        "policy": env.get("SHENGJI_BOT"),
        "initial_k": cfg.initial_k,
        "world_stages": list(cfg.world_stages),
        "keep_counts": list(cfg.keep_counts),
        "depth2_enabled": cfg.depth2_enabled,
        "depth2_worlds": cfg.depth2_worlds,
        "depth2_root_k": cfg.depth2_root_k,
        "depth2_view_worlds": cfg.depth2_view_worlds,
        "depth2_min_group_size": cfg.depth2_min_group_size,
        "depth2_heldout_split": cfg.depth2_heldout_split,
        "zmin": cfg.zmin,
        "overrides": list(args.override),
    }
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
