"""Executable S166 two-seed regret gate and validity-guarded paired DEV duel runner.

Two fail-closed entrypoints:

1. ``evaluate_true_deal_regret`` / ``evaluate_s166_two_seed_gate`` / ``run_matched_root_gate``
   (CLI ``--mode regret``):
   Evaluates matched baseline and Gumbel-PUCT on the exact same sampled world
   draw for distinct cached decision roots against a true-deal yardstick.
   - Refuses empty cohorts, duplicate roots, cohort size mismatches, nonfinite
     yardstick values, missing/incomplete world or evaluation evidence, or
     faults on either arm.
   - Single-seed runs never claim an S166 PASS; ``evaluate_s166_two_seed_gate``
     requires two distinct seeds, >= 600 distinct eligible early leads per seed,
     >= 10% disagreement on both seeds, and separate 95% upper bounds < 0 on
     disagreeing leads for both seeds.
   - Records explicit ``baseline_selection_mode`` and ``candidate_selection_mode``
     so it is always unambiguous which policy variant was measured.
2. ``run_paired_duel`` (CLI ``--mode duel``):
   Plays rank-mixed, seat-swapped paired deals using engine ``level_change``
   (``validity.engine_level_outcome``), enforcing a per-round play cap, enabling
   ``validity.worlds_delivered`` by default for search arms (never dropping
   missing or zero world counts), and validating ``arm_fault_ceilings`` and
   ``outcome_consistency`` symmetrically on BOTH arms before publishing.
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
from shengji.ai.cwv_policy import default_finisher  # noqa: E402
from shengji.ai.env import observe_committed_play, prepare_round  # noqa: E402
from shengji.engine.cards import Ordering, total_points  # noqa: E402
from shengji.engine.game import Game  # noqa: E402
from shengji.engine.round import Round, Trick, TrickPlay  # noqa: E402
from shengji.eval import served_config  # noqa: E402
from shengji.harvest.legal import enumerate_legal  # noqa: E402
from shengji.train.leaf_screen import RANKS, _game_factory_for  # noqa: E402
from shengji.train.pv_search_policy import FALLBACK_SCHEMA  # noqa: E402

from .bot import wrap_with_gumbel_puct  # noqa: E402
from .search import GumbelPUCTConfig  # noqa: E402

FIRST_INDICES = (0, 3, 5, 8)
DEFAULT_PLAY_CAP_SECONDS = 300.0
S166_MIN_DISAGREEMENT = 0.10
S166_MIN_DISTINCT_ROOTS = 600
S166_EARLY_LEAD_MAX_COMPLETED_TRICKS = 8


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


def _root_identity_key(rnd: Round, seat: int) -> tuple:
    """Full canonical state identity used to reject duplicate roots in a cohort."""
    hist = tuple(
        (
            int(t.leader),
            int(t.winner) if t.winner is not None else -1,
            int(t.points),
            tuple((int(p.seat), tuple(sorted(p.cards))) for p in t.plays),
        )
        for t in rnd.history
    )
    trick = (
        (
            int(rnd.trick.leader),
            tuple((int(p.seat), tuple(sorted(p.cards))) for p in rnd.trick.plays),
        )
        if rnd.trick is not None
        else None
    )
    decls = tuple(
        (int(d["seat"]), tuple(sorted(d["cards"])), int(d["strength"]))
        for d in getattr(rnd, "declarations", [])
    )
    return (
        int(seat),
        int(rnd.banker) if rnd.banker is not None else -1,
        str(rnd.trump_suit),
        str(rnd.trump_rank),
        tuple(tuple(sorted(h)) for h in rnd.hands),
        tuple(sorted(rnd.buried)),
        int(rnd.attacker_points),
        hist,
        trick,
        decls,
    )


def _is_eligible_early_lead(
    rnd: Round, seat: int, max_completed_tricks: int = S166_EARLY_LEAD_MAX_COMPLETED_TRICKS
) -> bool:
    """True when ``rnd`` is a lead in tricks 1..``max_completed_tricks`` (strictly fewer
    than ``max_completed_tricks`` completed tricks in ``rnd.history``) with >= 2 legal actions."""
    if rnd.phase != "play" or rnd.turn != seat:
        return False
    if rnd.trick is not None and rnd.trick.plays:
        return False
    if len(rnd.history) >= max_completed_tricks:
        return False
    legal = enumerate_legal(rnd, seat, cap=2)
    return len(legal.actions) >= 2


def load_cached_roots(path: Path) -> list[dict]:
    """Load cached decision roots from JSON or JSONL for the S166/Step-1 gate."""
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


def _serialize_trick(t: Trick) -> dict:
    return {
        "leader": int(t.leader),
        "winner": int(t.winner) if t.winner is not None else None,
        "points": int(t.points),
        "plays": [{"seat": int(p.seat), "cards": list(p.cards)} for p in t.plays],
    }


def _deserialize_trick(d: dict) -> Trick:
    plays = [TrickPlay(seat=int(p["seat"]), cards=list(p["cards"])) for p in d.get("plays", [])]
    pts = d.get("points")
    if pts is None:
        pts = total_points([c for p in plays for c in p.cards])
    return Trick(
        leader=int(d["leader"]),
        plays=plays,
        winner=int(d["winner"]) if d.get("winner") is not None else None,
        points=int(pts),
    )


def deserialize_root(item: dict) -> tuple[Round, int]:
    """Losslessly reconstruct a live ``Round`` and acting ``seat`` from a cached root record."""
    r = Round(trump_rank=str(item["trump_rank"]), banker=int(item["banker"]))
    if "deck" in item and item["deck"] is not None:
        r.deck = list(item["deck"])
    if "kitty" in item and item["kitty"] is not None:
        r.kitty = list(item["kitty"])
    if "first_round" in item:
        r.first_round = bool(item["first_round"])
    r.trump_suit = item.get("trump_suit")
    r.trump_is_nt = bool(item.get("trump_is_nt", r.trump_suit is None))
    r.ordering = Ordering(r.trump_suit, r.trump_rank)
    r.phase = str(item.get("phase", "play"))
    r.hands = [list(h) for h in item["hands"]]
    r.buried = list(item["buried"])
    r.attacker_points = int(item.get("attacker_points", 0))
    r.kitty_bonus = int(item.get("kitty_bonus", 0))
    r.last_trick_winner = (
        int(item["last_trick_winner"]) if item.get("last_trick_winner") is not None else None
    )
    r.declarations = [
        {"seat": int(d["seat"]), "cards": list(d["cards"]), "strength": int(d["strength"])}
        for d in item.get("declarations", [])
    ]
    decl = item.get("declaration")
    r.declaration = (
        {"seat": int(decl["seat"]), "cards": list(decl["cards"]), "strength": int(decl["strength"])}
        if isinstance(decl, dict)
        else (dict(r.declarations[-1]) if r.declarations else None)
    )
    r.passed = {int(s) for s in item.get("passed", [])}
    r.message = item.get("message")
    r.notice = copy.deepcopy(item.get("notice"))
    r._notice_plays_left = int(item.get("_notice_plays_left", 0))
    r._notice_seq = int(item.get("_notice_seq", 0))
    r.history = [_deserialize_trick(t) for t in item.get("history", [])]
    if "last_trick" in item and item["last_trick"] is not None:
        r.last_trick = _deserialize_trick(item["last_trick"])
    elif r.history:
        r.last_trick = r.history[-1]
    else:
        r.last_trick = None
    cur = item.get("trick")
    if cur is not None:
        r.trick = _deserialize_trick(cur)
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
    """Losslessly serialize a live ``Round`` root including declarations, last trick,
    resolved trick points, notices, and deck."""
    rec: dict = {
        "seat": int(seat),
        "turn": int(rnd.turn),
        "phase": str(rnd.phase),
        "banker": int(rnd.banker),
        "first_round": bool(rnd.first_round),
        "trump_suit": rnd.trump_suit,
        "trump_is_nt": bool(rnd.trump_is_nt),
        "trump_rank": str(rnd.trump_rank),
        "deck": list(rnd.deck),
        "kitty": list(rnd.kitty),
        "hands": [list(h) for h in rnd.hands],
        "buried": list(rnd.buried),
        "attacker_points": int(rnd.attacker_points),
        "kitty_bonus": int(rnd.kitty_bonus),
        "last_trick_winner": (
            int(rnd.last_trick_winner) if rnd.last_trick_winner is not None else None
        ),
        "declarations": [
            {"seat": int(d["seat"]), "cards": list(d["cards"]), "strength": int(d["strength"])}
            for d in getattr(rnd, "declarations", [])
        ],
        "declaration": (
            {
                "seat": int(rnd.declaration["seat"]),
                "cards": list(rnd.declaration["cards"]),
                "strength": int(rnd.declaration["strength"]),
            }
            if isinstance(getattr(rnd, "declaration", None), dict)
            else None
        ),
        "passed": sorted(int(s) for s in getattr(rnd, "passed", set())),
        "message": rnd.message,
        "notice": copy.deepcopy(getattr(rnd, "notice", None)),
        "_notice_plays_left": int(getattr(rnd, "_notice_plays_left", 0)),
        "_notice_seq": int(getattr(rnd, "_notice_seq", 0)),
        "history": [_serialize_trick(t) for t in rnd.history],
        "last_trick": _serialize_trick(rnd.last_trick) if rnd.last_trick is not None else None,
        "trick": _serialize_trick(rnd.trick) if rnd.trick is not None else None,
    }
    if true_action_values is not None:
        rec["true_action_values"] = {str(k): float(v) for k, v in true_action_values.items()}
    return rec


def _mean_se_ci95(values: Sequence[float]) -> tuple[float, float, list[float]]:
    n = len(values)
    if n == 0:
        return math.nan, math.inf, [math.nan, math.nan]
    arr = np.asarray(values, dtype=np.float64)
    mean = float(arr.mean())
    se = float(arr.std(ddof=1) / math.sqrt(n)) if n >= 2 else math.inf
    ci95 = [mean - 1.96 * se, mean + 1.96 * se] if math.isfinite(se) else [math.nan, math.nan]
    return mean, se, ci95


def evaluate_true_deal_regret(
    roots: Sequence[tuple[Round, int]],
    baseline_fn: Callable[[Round, int], Sequence[str]],
    candidate_fn: Callable[[Round, int], tuple[Sequence[str], dict]],
    true_value_fn: Callable[[Round, int, Sequence[str]], float],
    *,
    expected_count: int | None = None,
    expected_worlds: int | None = None,
    min_distinct_roots: int = S166_MIN_DISTINCT_ROOTS,
    min_disagreement: float = S166_MIN_DISAGREEMENT,
    require_early_leads: bool = False,
    seed: int | None = None,
) -> dict:
    """Compare ``candidate_fn`` vs ``baseline_fn`` against ``true_value_fn`` on distinct roots.

    Fail-closed checks (all raise before publishing any aggregate):
    - non-empty cohort, zero duplicate roots, and exact match to ``expected_count``;
    - optional early-lead eligibility enforcement;
    - finite paired yardstick values (no NaN/Inf);
    - complete candidate world & evaluation evidence whenever ``expected_worlds``
      is given (missing ``gumbel_applied`` / ``gumbel_worlds_used`` / zero evals
      on non-forced roots are faults, never silently accepted);
    - zero faults on BOTH baseline and candidate.

    A single seed NEVER yields ``passes_s166_gate=True`` (the S166 gate requires
    two distinct seeds via ``evaluate_s166_two_seed_gate``).
    """
    n = len(roots)
    if n == 0:
        raise ValueError("refusing to evaluate empty root cohort")
    if expected_count is not None and n != int(expected_count):
        raise ValueError(f"cohort size mismatch: got {n} roots, expected {expected_count}")

    seen_root_keys: set[tuple] = set()
    eligible_early_leads = 0
    for idx, (rnd, seat) in enumerate(roots):
        rk = _root_identity_key(rnd, seat)
        if rk in seen_root_keys:
            raise ValueError(f"duplicate root detected at index {idx}; cohort must contain distinct roots")
        seen_root_keys.add(rk)
        if _is_eligible_early_lead(rnd, seat):
            eligible_early_leads += 1
        elif require_early_leads:
            raise ValueError(f"root {idx} is not an eligible early lead decision")

    if expected_worlds is not None and (type(expected_worlds) is not int or expected_worlds < 1):
        raise ValueError(f"expected_worlds must be a positive int, got {expected_worlds!r}")

    regret_drops: list[float] = []
    disagree_regret_changes: list[float] = []
    rows: list[dict] = []
    candidate_faults = 0
    baseline_faults = 0
    baseline_evidence_faults = 0
    world_shortfalls = 0
    evidence_faults = 0
    halving_evals = 0
    depth2_evals = 0
    total_evals = 0
    policy_view_rows = 0
    infoset_groups = 0
    infoset_shared = 0
    overrides = 0
    changed = 0

    for idx, (rnd, seat) in enumerate(roots):
        is_forced = len(enumerate_legal(rnd, seat, cap=2).actions) <= 1
        base_out = baseline_fn(copy.deepcopy(rnd), seat)
        base_rec: dict | None = None
        if isinstance(base_out, tuple) and len(base_out) == 2 and isinstance(base_out[1], dict):
            base_act, base_rec = list(base_out[0]), base_out[1]
            if base_rec.get("schema") == FALLBACK_SCHEMA or base_rec.get("fault"):
                baseline_faults += 1
        else:
            base_act = list(base_out)

        cand_act, fields = candidate_fn(copy.deepcopy(rnd), seat)
        cand_act = list(cand_act)
        if not isinstance(fields, dict):
            evidence_faults += 1
            fields = {}

        if (
            fields.get("schema") == FALLBACK_SCHEMA
            or str(fields.get("gumbel_depth2_skipped", "")).startswith("error:")
            or fields.get("gumbel_skipped") == "fallback"
        ):
            candidate_faults += 1

        if expected_worlds is not None and not is_forced:
            # Verify matched world & evaluation evidence symmetrically on BOTH arms.
            if not isinstance(base_rec, dict) or type(base_rec.get("worlds")) is not int or base_rec["worlds"] != expected_worlds:
                baseline_evidence_faults += 1
            applied = fields.get("gumbel_applied")
            w_used = fields.get("gumbel_worlds_used")
            h_ev = fields.get("gumbel_halving_evals")
            if applied is not True:
                evidence_faults += 1
            elif type(w_used) is not int or w_used != expected_worlds:
                world_shortfalls += 1
            elif type(h_ev) is not int or h_ev <= 0:
                evidence_faults += 1

        base_val = float(true_value_fn(rnd, seat, base_act))
        cand_val = float(true_value_fn(rnd, seat, cand_act))
        if not (math.isfinite(base_val) and math.isfinite(cand_val)):
            raise ValueError(
                f"nonfinite true-deal yardstick at root {idx}: base={base_val!r}, cand={cand_val!r}"
            )
        drop = cand_val - base_val
        regret_change = -drop
        regret_drops.append(drop)
        disagreed = sorted(base_act) != sorted(cand_act)
        if disagreed:
            changed += 1
            disagree_regret_changes.append(regret_change)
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
            "disagreed": disagreed,
            "baseline_true_value": base_val,
            "candidate_true_value": cand_val,
            "regret_drop": drop,
            "regret_change": regret_change,
        })

    total_faults = (
        candidate_faults + baseline_faults + baseline_evidence_faults + world_shortfalls + evidence_faults
    )
    if total_faults > 0:
        raise RuntimeError(
            f"refusing to publish regret summary with faults: "
            f"candidate={candidate_faults}, baseline={baseline_faults}, "
            f"baseline_evidence={baseline_evidence_faults}, "
            f"world_shortfalls={world_shortfalls}, evidence_faults={evidence_faults}"
        )

    mean_drop, se, ci95 = _mean_se_ci95(regret_drops)
    mean_regret_change = -mean_drop
    regret_change_ci95 = (
        [mean_regret_change - 1.96 * se, mean_regret_change + 1.96 * se]
        if math.isfinite(se)
        else [math.nan, math.nan]
    )
    d_mean, d_se, d_ci95 = _mean_se_ci95(disagree_regret_changes)
    disagreement_rate = float(changed) / float(n)
    gate_eligible = bool(expected_worlds is not None and total_faults == 0 and total_evals > 0)
    # Registered S166 bar checks disagreement >= 10% and disagreeing-leads 95% upper bound < 0
    # (overall regret_change_ci95 is retained in the readout as diagnostic context).
    single_seed_meets_bar = bool(
        gate_eligible
        and n >= int(min_distinct_roots)
        and eligible_early_leads >= int(min_distinct_roots)
        and disagreement_rate >= float(min_disagreement)
        and math.isfinite(d_ci95[1])
        and d_ci95[1] < 0.0
    )
    return {
        "seed": seed,
        "expected_worlds": expected_worlds,
        "gate_eligible": gate_eligible,
        "diagnostic_only": not gate_eligible,
        "decisions": n,
        "distinct_roots": len(seen_root_keys),
        "eligible_early_leads": eligible_early_leads,
        "faults": total_faults,
        "baseline_faults": baseline_faults,
        "baseline_evidence_faults": baseline_evidence_faults,
        "candidate_faults": candidate_faults,
        "world_shortfalls": world_shortfalls,
        "evidence_faults": evidence_faults,
        "disagreement_rate": disagreement_rate,
        "changed_decisions": changed,
        "mean_regret_drop": mean_drop,
        "mean_regret_change": mean_regret_change,
        "se": se,
        "ci95": ci95,
        "regret_change_ci95": regret_change_ci95,
        "disagree_mean_regret_change": d_mean,
        "disagree_se": d_se,
        "disagree_regret_change_ci95": d_ci95,
        "single_seed_meets_bar": single_seed_meets_bar,
        "passes_s166_gate": False,
        "s166_gate_note": "single-seed readout only; call evaluate_s166_two_seed_gate on two distinct gate-eligible seeds",
        "depth2_overrides": overrides,
        "halving_evals": halving_evals,
        "depth2_evals": depth2_evals,
        "total_evals": total_evals,
        "policy_view_rows": policy_view_rows,
        "infoset_groups": infoset_groups,
        "infoset_shared_decisions": infoset_shared,
        "rows": rows,
    }


def evaluate_s166_two_seed_gate(
    seed_a: dict,
    seed_b: dict,
    *,
    min_distinct_roots: int = S166_MIN_DISTINCT_ROOTS,
    min_disagreement: float = S166_MIN_DISAGREEMENT,
) -> dict:
    """Apply the registered S166 two-seed gate across two distinct gate-eligible readouts.

    PASS holds iff BOTH seeds are distinct, gate-eligible (matched ``expected_worlds``
    verified on both arms with nonzero evaluations and zero faults), cover
    >= ``min_distinct_roots`` (600) distinct eligible early leads (tricks 1..8),
    have >= ``min_disagreement`` (10%) disagreement, and each achieves a
    disagreeing-leads 95% upper bound < 0. Overall bounds remain in the readout
    as diagnostic context without adding an extra unapproved gate criterion.
    """
    reasons: list[str] = []
    sa, sb = seed_a.get("seed"), seed_b.get("seed")
    if sa is None or sb is None or sa == sb:
        reasons.append(f"requires two distinct non-null seeds, got {sa!r} and {sb!r}")
    wa, wb = seed_a.get("expected_worlds"), seed_b.get("expected_worlds")
    if type(wa) is not int or wa < 1 or wa != wb:
        reasons.append(f"requires matching positive expected_worlds on both seeds, got {wa!r} and {wb!r}")
    for label, res in (("seed_a", seed_a), ("seed_b", seed_b)):
        if res.get("gate_eligible") is not True:
            reasons.append(f"{label}: not gate_eligible (unchecked diagnostic-only readout)")
        if int(res.get("faults", 1)) != 0:
            reasons.append(f"{label}: nonzero faults={res.get('faults')}")
        if int(res.get("total_evals", 0)) <= 0:
            reasons.append(f"{label}: zero evaluations ({res.get('total_evals', 0)})")
        if int(res.get("distinct_roots", 0)) < int(min_distinct_roots):
            reasons.append(
                f"{label}: distinct_roots={res.get('distinct_roots', 0)} < {min_distinct_roots}"
            )
        if int(res.get("eligible_early_leads", 0)) < int(min_distinct_roots):
            reasons.append(
                f"{label}: eligible_early_leads={res.get('eligible_early_leads', 0)} < {min_distinct_roots}"
            )
        if float(res.get("disagreement_rate", 0.0)) < float(min_disagreement):
            reasons.append(
                f"{label}: disagreement_rate={res.get('disagreement_rate', 0.0):.4f} < {min_disagreement}"
            )
        d_ci = res.get("disagree_regret_change_ci95", [math.nan, math.nan])
        if not (isinstance(d_ci, list) and len(d_ci) == 2 and math.isfinite(d_ci[1]) and d_ci[1] < 0.0):
            reasons.append(f"{label}: disagree_regret_change 95% upper bound {d_ci} not < 0")
    return {
        "passes_s166_gate": len(reasons) == 0,
        "reasons": reasons,
        "seeds": [sa, sb],
        "expected_worlds": wa if wa == wb else None,
        "seed_a": seed_a,
        "seed_b": seed_b,
    }


def run_matched_root_gate(
    cached_items: Sequence[dict],
    make_baseline: Callable[[int], object],
    make_candidate: Callable[[int], object],
    *,
    true_value_fn: Callable[[Round, int, Sequence[str]], float] | None = None,
    expected_worlds: int | None = None,
    seed: int = 0,
    min_distinct_roots: int = S166_MIN_DISTINCT_ROOTS,
    require_early_leads: bool = False,
) -> dict:
    """Run matched baseline and Gumbel candidate on the EXACT same world draw per root.

    Uses ``base_bot._select`` + ``base_bot._swap_doomed_throw`` when available on
    ``base_bot`` (recording ``baseline_selection_mode="served_select"``), else
    standalone argmax (recording ``baseline_selection_mode="standalone_argmax"``).
    """
    if not cached_items:
        raise ValueError("refusing to run matched root gate on empty cohort")

    roots = [deserialize_root(item) for item in cached_items]
    base_bot = make_baseline(seed)
    cand_bot = make_candidate(seed)
    uses_served_select = hasattr(base_bot, "_select")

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
        anc = list(default_finisher().decide_play(rnd, seat))
        legal = (
            base_bot._legal(rnd, seat, [anc])
            if hasattr(base_bot, "_legal")
            else enumerate_legal(rnd, seat, cap=base_bot.cap, must_include=[anc])
        )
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
        if uses_served_select:
            best = base_bot._select(
                rnd, seat, admitted, means, worlds=worlds,
                priors=[float(prefs[i]) for i in chosen],
            )
            played = (
                base_bot._swap_doomed_throw(rnd, seat, admitted[best], worlds)
                if hasattr(base_bot, "_swap_doomed_throw")
                else admitted[best]
            )
            return list(played), {"worlds": len(worlds)}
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

    res = evaluate_true_deal_regret(
        roots,
        _base_decide,
        _cand_decide,
        _yardstick,
        expected_count=len(roots),
        expected_worlds=expected_worlds,
        min_distinct_roots=min_distinct_roots,
        require_early_leads=require_early_leads,
        seed=seed,
    )
    res["baseline_selection_mode"] = "served_select" if uses_served_select else "standalone_argmax"
    res["candidate_selection_mode"] = (
        "gumbel_halving_plus_depth2"
        if getattr(cand_bot, "gumbel_config", None) and cand_bot.gumbel_config.depth2_enabled
        else "gumbel_halving_only"
    )
    res["outer_served_stages_bypassed"] = [
        "exact_lead_endgame",
        "lead_confirm",
        "exact_follow",
        "serving_deadline",
    ]
    return res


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
        is_forced = len(enumerate_legal(rnd, seat, cap=2).actions) <= 1

        t0 = time.perf_counter()
        cards = policies[seat].decide_play(rnd, seat)
        latencies[arm].append(time.perf_counter() - t0)
        arm_counts[arm]["decisions"] += 1

        rec = getattr(policies[seat], "last_decision_record", None)
        is_fallback = isinstance(rec, dict) and rec.get("schema") == FALLBACK_SCHEMA
        if is_fallback:
            arm_counts[arm]["play_fallback"] += 1
            if expected_worlds is not None and arm in expected_worlds:
                world_records.append((arm, va.FALLBACK, None))
        elif expected_worlds is not None and arm in expected_worlds and not is_forced:
            # Never silently drop missing or zero world evidence on non-forced decisions.
            w_used = None
            if isinstance(rec, dict):
                gp = rec.get("gumbel_puct") if isinstance(rec.get("gumbel_puct"), dict) else rec
                w_used = gp.get("gumbel_worlds_used") if arm == "candidate" else rec.get("worlds")
            world_records.append((arm, va.SEARCH, w_used))

        rnd.play(seat, cards)
        observe_committed_play(rnd, policies)

    row = _round_outcome_row(rnd, cand_team)
    return row, arm_counts, world_records, latencies


def _infer_expected_worlds(make_baseline, make_candidate, seed0: int) -> dict[str, int] | None:
    """Automatically infer configured world counts for search arms so world-delivery
    validation runs by default whenever search bots are evaluated."""
    inferred: dict[str, int] = {}
    for arm, factory in (("baseline", make_baseline), ("candidate", make_candidate)):
        probe = factory(seed0 * 16 + 7)
        w = getattr(probe, "worlds", None)
        if type(w) is int and w >= 1:
            if arm == "candidate" and hasattr(probe, "gumbel_config"):
                w = min(w, sum(int(x) for x in probe.gumbel_config.world_stages))
            inferred[arm] = int(w)
    return inferred or None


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

    Automatically infers ``expected_worlds`` from configured search bots when not
    explicitly passed so ``validity.worlds_delivered`` runs by default and never
    silently drops missing or zero world counts.
    """
    if not seeds:
        raise ValueError("refusing to run paired duel on empty seed list")

    seed0 = int(seeds[0])
    resolved_expected_worlds = (
        dict(expected_worlds)
        if expected_worlds is not None
        else _infer_expected_worlds(make_baseline, make_candidate, seed0)
    )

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
                expected_worlds=resolved_expected_worlds,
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

    ceilings = dict(play_fallback=0.001, belief_fallback=None, bury_fallback=None, declare_abandon=None)
    checks = [
        va.arm_fault_ceilings(per_arm_counts, ceilings=ceilings, arms=("baseline", "candidate"), tier=tier),
        va.outcome_consistency(
            outcome_rows,
            tier=tier,
            require=va.CORE_OUTCOME_FIELDS + ("kitty_points", "last_trick_winner", "ex_team", "ex_levels", "ex_role"),
        ),
    ]
    if resolved_expected_worlds is not None:
        checks.append(va.worlds_delivered(all_world_records, resolved_expected_worlds, tier=tier))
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
        "expected_worlds": resolved_expected_worlds,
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
                        help="Run the S166 two-seed regret gate or a paired DEV duel")
    parser.add_argument("--roots-file", type=Path, default=None,
                        help="JSON/JSONL cached root file required for --mode regret")
    parser.add_argument("--seed-b", type=int, default=None,
                        help="Second distinct seed for the S166 two-seed gate in --mode regret")
    parser.add_argument("--expected-worlds", type=int, default=None,
                        help="Require every search decision to deliver this exact world count")
    parser.add_argument("--deals", type=int, default=20, help="Number of paired deals (2 rounds each)")
    parser.add_argument("--seed-start", type=int, default=2990000020, help="Starting deal seed / seed A")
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
        regret_expected_worlds = (
            int(args.expected_worlds)
            if args.expected_worlds is not None
            else sum(int(w) for w in cfg.world_stages)
        )
        seed_a_res = run_matched_root_gate(
            items,
            make_base,
            make_cand,
            expected_worlds=regret_expected_worlds,
            seed=args.seed_start,
            require_early_leads=True,
        )
        if args.seed_b is not None:
            seed_b_res = run_matched_root_gate(
                items,
                make_base,
                make_cand,
                expected_worlds=regret_expected_worlds,
                seed=args.seed_b,
                require_early_leads=True,
            )
            result = evaluate_s166_two_seed_gate(seed_a_res, seed_b_res)
        else:
            result = seed_a_res
        print(
            f"S166 regret gate: passes_s166_gate={result['passes_s166_gate']}"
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
