"""Composable Paired-Ensemble Gumbel-PUCT bot wrapper for PVSearchBot / PVSearchBuryBot.

Composes with the served ``PVSearchBot`` / ``PVSearchBuryBot`` (and subclasses
such as ``SingletonChallengerBuryBot``) without modifying any production file
under ``server/shengji/``.

- Hooks into the served ``_search`` decision pipeline via ``_admission_k``,
  ``_candidate_limit``, ``_admission``, and ``_value_means`` so served
  admission, tie-breaks, doomed-throw reselect, exact lead/follow endgame
  stages, serving deadlines, and ``FALLBACK_SCHEMA`` records remain intact.
- Scopes per-decision and per-stage ``_leaf_greedy`` caches to each exact
  decision and world slice.
- Encodes every depth-2 policy call strictly from the acting seat's own
  information state via complete own-view world draws (fail-closed on short
  draws) and accounts for attempted depth-2 work even when cut by budget.
"""
from __future__ import annotations

import copy
import hashlib
import time
from typing import Sequence

import numpy as np

from shengji.ai.cwv_policy import default_finisher, sample_worlds
from shengji.ai.mcbot import MCBot
from shengji.ai.memory import Memory
from shengji.engine.round import Round
from shengji.harvest.legal import _follow_case, enumerate_legal
from shengji.train.exact_lead_policy_first import view_rows
from shengji.train.policy_prior import CARD_INDEX, N_CARDS
from shengji.train.pv_search_policy import (
    FALLBACK_SCHEMA,
    PVSearchBot,
    PVSearchBudgetExceeded,
    PVSearchBuryBot,
)
from shengji.train.pv_tree_search import (
    depth_override,
    legal_replies,
    single_component_leads,
    team_values,
    top_fill,
)

from .search import (
    Depth2Result,
    GumbelPUCTConfig,
    PairedHalvingResult,
    infoset_depth2_lookahead,
    paired_sequential_halving,
)


class _Depth2BudgetExceeded(RuntimeError):
    """Internal sentinel when info-set depth-2 exceeds its share of play budget."""


def actor_information_key(position: Round, seat: int) -> tuple:
    """Everything ``seat`` legally knows at ``position`` (zero hidden opponent cards)."""
    kitty = tuple(sorted(position.buried)) if seat == position.banker else ()
    history_key = tuple(
        (
            int(t.leader),
            int(t.winner) if t.winner is not None else -1,
            tuple((int(p.seat), tuple(sorted(p.cards))) for p in t.plays),
        )
        for t in position.history
    )
    trick_plays = (
        tuple((int(p.seat), tuple(sorted(p.cards))) for p in position.trick.plays)
        if position.trick is not None
        else ()
    )
    hand_sizes = tuple(len(h) for h in position.hands)
    return (
        int(seat),
        int(position.banker) if position.banker is not None else -1,
        str(position.trump_suit),
        str(position.trump_rank),
        tuple(sorted(position.hands[seat])),
        hand_sizes,
        history_key,
        trick_plays,
        repr(getattr(position, "message", None)),
        kitty,
    )


def _deterministic_view_seed(base_seed: int, info_key: tuple) -> int:
    digest = hashlib.sha256(f"{base_seed}|{repr(info_key)}".encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "little")


class GumbelPUCTMixin:
    """Mixin hooking Paired-Ensemble Sequential Halving + Depth-2 into ``PVSearchBot``.

    Place first in the MRO ahead of ``PVSearchBot`` (or any served subclass) and
    supply ``gumbel_config: GumbelPUCTConfig``.
    """

    gumbel_config: GumbelPUCTConfig
    _gumbel_rng: np.random.Generator | None = None
    _gumbel_started: float | None = None
    _gumbel_halving: PairedHalvingResult | None = None
    _gumbel_depth2: Depth2Result | None = None
    _gumbel_fields: dict | None = None
    _gumbel_totals: dict | None = None
    _gumbel_view_rows: int = 0
    _gumbel_view_cache: dict | None = None
    _gumbel_admission_priors: np.ndarray | None = None
    _gumbel_decision_latencies: list[float] | None = None
    _gumbel_attempted_halving_evals: int = 0
    _gumbel_attempted_depth2_evals: int = 0

    def _reset_decision_caches(self) -> None:
        """Clear every per-decision leaf/tie-break cache owned by PVSearchBot."""
        for attr, value in (
            ("_leaf_greedy", None),
            ("_leaf_greedy_exact_skipped", False),
            ("_leaf_greedy_top", None),
            ("_leaf_greedy_pruned", frozenset()),
            ("_last_seat_points", None),
        ):
            if hasattr(self, attr):
                setattr(self, attr, value)

    def _ensure_totals(self) -> dict:
        if self._gumbel_totals is None:
            self._gumbel_totals = {
                "decisions": 0,
                "applied": 0,
                "fallbacks": 0,
                "depth2_applied": 0,
                "depth2_overrides": 0,
                "depth2_errors": 0,
                "halving_evals": 0,
                "depth2_evals": 0,
                "total_evals": 0,
                "policy_view_rows": 0,
                "seconds": 0.0,
            }
        return self._gumbel_totals

    def _record_gumbel_totals(self, fields: dict, *, fallback: bool = False) -> None:
        t = self._ensure_totals()
        t["decisions"] += 1
        t["seconds"] += float(fields.get("gumbel_seconds", 0.0))
        if fallback:
            t["fallbacks"] += 1
        if fields.get("gumbel_depth2_skipped", "").startswith("error:"):
            t["depth2_errors"] += 1
        if fields.get("gumbel_applied"):
            t["applied"] += 1
            t["depth2_applied"] += int(bool(fields.get("gumbel_depth2_applied")))
            t["depth2_overrides"] += int(bool(fields.get("gumbel_depth2_override")))
        # Always account for attempted halving/depth-2 work even if cut by budget.
        t["halving_evals"] += int(fields.get("gumbel_halving_evals", 0))
        t["depth2_evals"] += int(fields.get("gumbel_depth2_evals", 0))
        t["total_evals"] += int(fields.get("gumbel_total_evals", 0))
        t["policy_view_rows"] += int(fields.get("gumbel_policy_view_rows", 0))

    def _get_gumbel_rng(self) -> np.random.Generator:
        if self._gumbel_rng is None:
            self._gumbel_rng = np.random.default_rng(self.gumbel_config.seed)
        return self._gumbel_rng

    def _private_policy_logits_for_clones(self, clones: Sequence[Round]) -> np.ndarray:
        """Return ``(len(clones), 54)`` card log-odds encoded strictly from each
        acting seat's own information state (own hand + public history + kitty
        only if banker), averaged over a complete own-view world draw.

        Fails closed if the own-view sampler delivers fewer than
        ``gumbel_config.depth2_view_worlds`` worlds.
        """
        ver = int(getattr(self, "version", 5))
        view_w = int(self.gumbel_config.depth2_view_worlds)
        base_seed = int(self.gumbel_config.seed)
        if self._gumbel_view_cache is None:
            self._gumbel_view_cache = {}
        view_cache = self._gumbel_view_cache

        keys = [actor_information_key(c, c.turn) for c in clones]
        missing_keys: list[tuple] = []
        missing_rows: list[np.ndarray] = []
        missing_spans: list[tuple[int, int]] = []

        seen_missing: set[tuple] = set()
        for clone, key in zip(clones, keys):
            if key in view_cache or key in seen_missing:
                continue
            seen_missing.add(key)
            seat = clone.turn
            sampler = MCBot(seed=_deterministic_view_seed(base_seed, key))
            mem = Memory(clone, seat, own_kitty=getattr(sampler, "BANKER_KITTY", True))
            worlds, _ = sample_worlds(sampler, clone, seat, view_w, mem=mem)
            if len(worlds) != view_w:
                raise RuntimeError(
                    f"own-view world sampler returned {len(worlds)}/{view_w} worlds for seat {seat}"
                )
            rows = view_rows(clone, seat, worlds, ver)
            start_idx = len(missing_rows)
            missing_rows.extend(rows)
            missing_spans.append((start_idx, len(missing_rows)))
            missing_keys.append(key)

        if missing_rows:
            self._gumbel_view_rows += len(missing_rows)
            preds = np.empty((len(missing_rows), N_CARDS), dtype=np.float64)
            for start in range(0, len(missing_rows), self.batch_size):
                chunk = np.stack(missing_rows[start:start + self.batch_size]).astype(np.float32)
                logits = np.asarray(self.predict(chunk), dtype=np.float64)
                if logits.shape != (len(chunk), N_CARDS) or not np.isfinite(logits).all():
                    raise ValueError("policy requires finite rows x 54 log-odds")
                preds[start:start + len(chunk)] = logits
            for key, (lo, hi) in zip(missing_keys, missing_spans):
                view_cache[key] = preds[lo:hi].mean(axis=0)

        return np.stack([view_cache[key] for key in keys]).astype(np.float64)

    def _private_policy_actions(self, clones: Sequence[Round]) -> list[list[str]]:
        """Choose one legal action per clone using the acting seat's private policy view."""
        if not clones:
            return []
        cache: dict = {}
        choices: list[list[str] | None] = [None] * len(clones)
        need_indices: list[int] = []
        need_clones: list[Round] = []

        for idx, clone in enumerate(clones):
            seat = clone.turn
            if clone.trick is not None and clone.trick.plays:
                legal, scoring = legal_replies(self, clone, seat, cache)
                if len(legal) == 1:
                    choices[idx] = list(legal[0])
                    continue
            else:
                leads = single_component_leads(clone.hands[seat], clone.ordering)
                if len(leads) == 1:
                    choices[idx] = list(leads[0])
                    continue
            need_indices.append(idx)
            need_clones.append(clone)

        if need_clones:
            logits = self._private_policy_logits_for_clones(need_clones)
            for row, idx in zip(logits, need_indices):
                clone = clones[idx]
                seat = clone.turn
                if clone.trick is not None and clone.trick.plays:
                    case, base, off, n = _follow_case(
                        list(clone.hands[seat]), clone.trick.plays[0].cards, clone.ordering
                    )
                    pick = None
                    if case != "in-suit":
                        pick = top_fill(base, off, n - len(base), row, self.cap)
                    if pick is None:
                        legal, scoring = legal_replies(self, clone, seat, cache)
                        pick = (
                            legal[0]
                            if scoring is None
                            else legal[int(np.argmax(scoring @ row))]
                        )
                    choices[idx] = list(pick)
                else:
                    leads = single_component_leads(clone.hands[seat], clone.ordering)
                    best_lead = max(
                        leads,
                        key=lambda act: float(np.mean([row[CARD_INDEX[c]] for c in act])),
                    )
                    choices[idx] = list(best_lead)

        return [list(a) for a in choices if a is not None]

    def _root_infoset_candidates(
        self, rep: Round, seat: int, max_k: int
    ) -> list[list[str]]:
        """Shared legal candidates for ``seat`` ranked from ``seat``'s private view."""
        cache: dict = {}
        if rep.trick is not None and rep.trick.plays:
            legal, scoring = legal_replies(self, rep, seat, cache)
            if len(legal) <= 1:
                return [list(legal[0])]
            row = self._private_policy_logits_for_clones([rep])[0]
            scores = (
                np.zeros(len(legal), dtype=np.float64)
                if scoring is None
                else np.asarray(scoring @ row, dtype=np.float64)
            )
            order = sorted(range(len(legal)), key=lambda i: (-float(scores[i]), i))
            out = [list(legal[i]) for i in order[:max_k]]
            anchor = list(default_finisher().decide_play(rep, seat))
            if tuple(sorted(anchor)) not in {tuple(sorted(a)) for a in out}:
                if len(out) >= max_k:
                    out[-1] = anchor
                else:
                    out.append(anchor)
            return out

        leads = single_component_leads(rep.hands[seat], rep.ordering)
        if len(leads) <= 1:
            return [list(leads[0])]
        row = self._private_policy_logits_for_clones([rep])[0]
        lead_scores = [
            float(np.mean([row[CARD_INDEX[c]] for c in act])) for act in leads
        ]
        order = sorted(range(len(leads)), key=lambda i: (-lead_scores[i], i))
        out = [list(leads[i]) for i in order[:max_k]]
        anchor = list(default_finisher().decide_play(rep, seat))
        lead_keys = {tuple(sorted(a)) for a in leads}
        anchor_key = tuple(sorted(anchor))
        if anchor_key in lead_keys and anchor_key not in {tuple(sorted(a)) for a in out}:
            if len(out) >= max_k:
                out[-1] = anchor
            else:
                out.append(anchor)
        return out

    def _depth2_gate(self, hard_check=None):
        budget = getattr(self, "serving_budget_seconds", None)
        stop_at = (
            self._gumbel_started + self.gumbel_config.depth2_stop_fraction * budget
            if budget is not None and self._gumbel_started is not None
            else None
        )
        if stop_at is None and hard_check is None:
            return None

        def gate() -> None:
            if hard_check is not None:
                hard_check()
            if stop_at is not None and time.perf_counter() >= stop_at:
                raise _Depth2BudgetExceeded("gumbel-puct depth2 budget reached")

        return gate

    # -- Served PVSearchBot hooks (preserve exact stages, tie-breaks, fallbacks) --

    def _in_exact_stage(self, rnd: Round) -> bool:
        if getattr(self, "_leaf_greedy_exact_skipped", False):
            return True
        if hasattr(self, "_exact_follow_in_range") and self._exact_follow_in_range(rnd):
            return True
        if hasattr(self, "_exact_follow_eight_in_range") and self._exact_follow_eight_in_range(rnd):
            return True
        return False

    def _admission_k(self, rnd, actions, preferences):
        k, applied = super()._admission_k(rnd, actions, preferences)
        if not self._in_exact_stage(rnd):
            target = max(int(k), int(self.gumbel_config.initial_k))
            if target > k:
                return target, True
        return k, applied

    def _candidate_limit(self, rnd):
        limit = super()._candidate_limit(rnd)
        return max(int(limit), int(self.gumbel_config.initial_k))

    def _admission(self, rnd, seat, actions, preferences, anchor_index, worlds,
                   check_budget=None):
        chosen = super()._admission(
            rnd, seat, actions, preferences, anchor_index, worlds, check_budget
        )
        self._gumbel_admission_priors = np.array(
            [float(preferences[i]) for i in chosen], dtype=np.float64
        )
        return chosen

    def _run_halving_and_depth2(
        self,
        rnd: Round,
        seat: int,
        admitted: Sequence[Sequence[str]],
        admitted_logits: np.ndarray,
        worlds: Sequence,
        started: float,
        check_budget=None,
    ) -> tuple[np.ndarray, int, int, dict]:
        """Core paired halving + optional depth-2 lookahead under ``check_budget``."""
        cfg = self.gumbel_config
        batches_total = 0

        def score_stage(subset_actions, world_slice):
            nonlocal batches_total
            if check_budget is not None:
                check_budget()
            if hasattr(self, "_leaf_greedy"):
                self._leaf_greedy = None
            try:
                if (
                    getattr(self, "leaf_greedy_finish", False)
                    and not getattr(self, "_leaf_greedy_exact_skipped", False)
                    and hasattr(self, "_greedy_prefill")
                ):
                    self._greedy_prefill(rnd, seat, subset_actions, world_slice, check_budget)
                mat = np.full(
                    (len(world_slice), len(subset_actions)), np.nan, dtype=np.float64
                )
                _, stage_batches = self._score_leaves(
                    rnd, seat, subset_actions, world_slice, check_budget, capture=mat
                )
                self._gumbel_attempted_halving_evals += len(world_slice) * len(subset_actions)
                batches_total += int(stage_batches)
                return mat
            finally:
                if hasattr(self, "_leaf_greedy"):
                    self._leaf_greedy = None

        halving = paired_sequential_halving(
            admitted,
            admitted_logits,
            worlds,
            score_stage,
            cfg,
            rng=self._get_gumbel_rng(),
            check_budget=check_budget,
        )
        self._gumbel_halving = halving
        winner_idx = int(halving.selected_index)

        depth2_applied = False
        depth2_skipped = ""
        depth2_override = False
        depth2_delta = 0.0
        depth2_z: float | None = None
        infoset_groups = 0
        infoset_shared = 0
        infoset_sparse_skipped = 0
        infoset_max_group = 0
        eval_counter = [0]
        d2_q_final: np.ndarray | None = None

        budget = getattr(self, "serving_budget_seconds", None)
        if not cfg.depth2_enabled:
            depth2_skipped = "disabled"
        elif len(halving.finalists) < 2:
            depth2_skipped = "single-finalist"
        elif (
            budget is not None
            and time.perf_counter() - started > cfg.depth2_budget_fraction * budget
        ):
            depth2_skipped = "budget"
        else:
            v_count = min(int(cfg.depth2_worlds), int(halving.worlds_used))
            finalists = halving.finalists
            v0_sub = halving.v0_matrix[:v_count, finalists]
            full_means = halving.raw_means[finalists]
            gate = self._depth2_gate(hard_check=check_budget)

            def eval_leaves(clones, root_seat):
                vals, _ = team_values(self, clones, root_seat, gate=gate)
                return vals

            try:
                d2 = infoset_depth2_lookahead(
                    rnd,
                    seat,
                    [admitted[i] for i in finalists],
                    worlds[:v_count],
                    v0_sub,
                    policy_action_fn=self._private_policy_actions,
                    root_candidates_fn=self._root_infoset_candidates,
                    value_fn=eval_leaves,
                    full_v0_means=full_means,
                    max_root_k=cfg.depth2_root_k,
                    min_group_size=cfg.depth2_min_group_size,
                    heldout_split=cfg.depth2_heldout_split,
                    follow_infoset=cfg.depth2_follow_infoset,
                    check_budget=gate,
                    eval_counter=eval_counter,
                )
                if gate is not None:
                    gate()
                self._gumbel_depth2 = d2
                depth2_applied = True
                infoset_groups = d2.infoset_groups
                infoset_shared = d2.infoset_shared_decisions
                infoset_sparse_skipped = d2.infoset_skipped_sparse_groups
                infoset_max_group = d2.infoset_max_group_size
                d2_q_final = d2.q_final.copy()

                best_pos = int(np.argmax(d2.q_final))
                halving_pos = finalists.index(winner_idx)
                if best_pos != halving_pos:
                    if cfg.zmin > 0.0:
                        gate_res = depth_override(
                            d2.depth_deltas, best_pos, halving_pos, cfg.zmin
                        )
                        depth2_delta = float(gate_res["delta"])
                        z_val = float(gate_res["z"])
                        depth2_z = z_val if np.isfinite(z_val) else None
                        if gate_res["override"]:
                            winner_idx = finalists[best_pos]
                            depth2_override = True
                    else:
                        depth2_delta = float(d2.q_final[best_pos] - d2.q_final[halving_pos])
                        winner_idx = finalists[best_pos]
                        depth2_override = True
            except _Depth2BudgetExceeded:
                depth2_skipped = "budget"
            except PVSearchBudgetExceeded:
                # Preserve all incurred halving/depth-2 evals before propagating hard cutoff.
                self._gumbel_attempted_depth2_evals = int(eval_counter[0])
                raise
            except Exception as exc:
                self._gumbel_attempted_depth2_evals = int(eval_counter[0])
                if cfg.fail_closed:
                    raise
                depth2_skipped = f"error:{type(exc).__name__}"
            finally:
                self._gumbel_attempted_depth2_evals = int(eval_counter[0])

        depth2_evals = int(eval_counter[0])
        # Build finite per-candidate means compatible with served _select / exact stages.
        means = np.where(
            np.isfinite(halving.calibrated_q),
            halving.calibrated_q,
            halving.completed_q,
        ).astype(np.float64)
        if depth2_override and d2_q_final is not None:
            for pos, arm in enumerate(halving.finalists):
                means[arm] = float(d2_q_final[pos])
        # Ensure pruned/early arms never outrank the selected finalist inside served _select.
        winner_mean = float(means[winner_idx])
        finalist_set = set(halving.finalists)
        for i in range(len(admitted)):
            if i != winner_idx and (i not in finalist_set or not depth2_override):
                if means[i] >= winner_mean:
                    means[i] = np.nextafter(winner_mean, -np.inf)

        fields = {
            "gumbel_applied": True,
            "gumbel_skipped": "",
            "gumbel_admitted": len(admitted),
            "gumbel_worlds_used": int(halving.worlds_used),
            "gumbel_halving_evals": int(halving.total_evaluations),
            "gumbel_depth2_evals": depth2_evals,
            "gumbel_total_evals": int(halving.total_evaluations + depth2_evals),
            "gumbel_policy_view_rows": int(self._gumbel_view_rows),
            "gumbel_finalists": list(halving.finalists),
            "gumbel_halving_winner": int(halving.selected_index),
            "gumbel_winner": int(winner_idx),
            "gumbel_v_mix": float(halving.v_mix),
            "gumbel_completed_q": [float(v) for v in halving.completed_q],
            "gumbel_improved_policy": [float(v) for v in halving.improved_policy],
            "gumbel_depth2_applied": depth2_applied,
            "gumbel_depth2_skipped": depth2_skipped,
            "gumbel_depth2_override": depth2_override,
            "gumbel_depth2_delta": float(depth2_delta),
            "gumbel_depth2_z": depth2_z,
            "gumbel_infoset_groups": int(infoset_groups),
            "gumbel_infoset_shared_decisions": int(infoset_shared),
            "gumbel_infoset_sparse_skipped": int(infoset_sparse_skipped),
            "gumbel_infoset_max_group": int(infoset_max_group),
            "gumbel_seconds": time.perf_counter() - started,
        }
        return means, batches_total, winner_idx, fields

    def _value_means(self, rnd, seat, actions, worlds, check_budget=None):
        """Served ``PVSearchBot._value_means`` override preserving exact stages and deadlines."""
        if self._in_exact_stage(rnd) or len(actions) <= 1:
            means, batches = super()._value_means(rnd, seat, actions, worlds, check_budget)
            self._gumbel_fields = {
                "gumbel_applied": False,
                "gumbel_skipped": "exact-stage" if self._in_exact_stage(rnd) else "single",
                "gumbel_worlds_used": len(worlds),
                "gumbel_halving_evals": 0,
                "gumbel_depth2_evals": 0,
                "gumbel_total_evals": 0,
                "gumbel_policy_view_rows": 0,
                "gumbel_depth2_applied": False,
                "gumbel_depth2_skipped": "",
                "gumbel_depth2_override": False,
                "gumbel_seconds": 0.0,
            }
            return means, batches

        priors = self._gumbel_admission_priors
        if priors is None or len(priors) != len(actions):
            priors = np.zeros(len(actions), dtype=np.float64)
        started = self._gumbel_started if self._gumbel_started is not None else time.perf_counter()
        means, batches, _, fields = self._run_halving_and_depth2(
            rnd, seat, actions, priors, worlds, started, check_budget=check_budget
        )
        self._gumbel_fields = fields
        return means, batches

    def _admit_wide(
        self,
        rnd: Round,
        seat: int,
        actions: Sequence[Sequence[str]],
        preferences: np.ndarray,
        anchor_index: int,
    ) -> list[int]:
        """Admit up to ``max(self.candidates, gumbel_config.initial_k)`` candidates."""
        target_k = min(len(actions), max(int(self.candidates), int(self.gumbel_config.initial_k)))
        if target_k <= int(self.candidates):
            return list(super()._admit(rnd, seat, actions, preferences, anchor_index))
        saved_k = self.candidates
        try:
            self.candidates = target_k
            return list(super()._admit(rnd, seat, actions, preferences, anchor_index))
        finally:
            self.candidates = saved_k

    def decide_play_gumbel(
        self,
        rnd: Round,
        seat: int,
        *,
        worlds: Sequence | None = None,
        check_budget=None,
    ) -> tuple[list[str], dict]:
        """Direct Paired-Ensemble Gumbel-PUCT entrypoint (for offline root probes and stubs).

        Threads any configured ``serving_budget_seconds`` if ``check_budget`` is
        omitted so zero-second budgets never bypass deadline checks.
        """
        started = time.perf_counter()
        self._gumbel_started = started
        self._gumbel_halving = None
        self._gumbel_depth2 = None
        self._gumbel_view_rows = 0
        self._gumbel_view_cache = {}
        self._gumbel_attempted_halving_evals = 0
        self._gumbel_attempted_depth2_evals = 0
        self._reset_decision_caches()

        if check_budget is None:
            budget = getattr(self, "serving_budget_seconds", None)
            if budget is not None:
                def check_budget():
                    if time.perf_counter() - started >= budget:
                        raise PVSearchBudgetExceeded("gumbel-puct serving budget expired")

        try:
            anchor = list(default_finisher().decide_play(rnd, seat))
            if check_budget is not None:
                check_budget()
            if hasattr(self, "_legal"):
                legal = self._legal(rnd, seat, [anchor])
            else:
                legal = enumerate_legal(rnd, seat, cap=self.cap, must_include=[anchor])
            actions = list(legal.actions)
            if len(actions) == 1:
                fields = {
                    "gumbel_applied": False,
                    "gumbel_skipped": "forced",
                    "gumbel_worlds_used": 0,
                    "gumbel_halving_evals": 0,
                    "gumbel_depth2_evals": 0,
                    "gumbel_total_evals": 0,
                    "gumbel_policy_view_rows": 0,
                    "gumbel_depth2_applied": False,
                    "gumbel_depth2_skipped": "",
                    "gumbel_depth2_override": False,
                    "gumbel_seconds": time.perf_counter() - started,
                }
                self._gumbel_fields = fields
                self._record_gumbel_totals(fields)
                return list(actions[0]), fields

            if worlds is None:
                worlds, _ = self._worlds(rnd, seat, check_budget)
            if check_budget is not None:
                check_budget()

            preferences = self.scores(rnd, seat, actions, worlds).mean(axis=0)
            anchor_key = tuple(sorted(anchor))
            anchor_index = next(
                i for i, a in enumerate(actions) if tuple(sorted(a)) == anchor_key
            )
            chosen = self._admit_wide(rnd, seat, actions, preferences, anchor_index)
            admitted = [list(actions[i]) for i in chosen]
            admitted_logits = np.array([float(preferences[i]) for i in chosen], dtype=np.float64)

            if len(admitted) == 1:
                fields = {
                    "gumbel_applied": False,
                    "gumbel_skipped": "single",
                    "gumbel_worlds_used": len(worlds),
                    "gumbel_halving_evals": 0,
                    "gumbel_depth2_evals": 0,
                    "gumbel_total_evals": 0,
                    "gumbel_policy_view_rows": 0,
                    "gumbel_depth2_applied": False,
                    "gumbel_depth2_skipped": "",
                    "gumbel_depth2_override": False,
                    "gumbel_seconds": time.perf_counter() - started,
                }
                self._gumbel_fields = fields
                self._record_gumbel_totals(fields)
                return list(admitted[0]), fields

            _, _, winner_idx, fields = self._run_halving_and_depth2(
                rnd, seat, admitted, admitted_logits, worlds, started, check_budget=check_budget
            )
            self._gumbel_fields = fields
            self._record_gumbel_totals(fields)
            return list(admitted[winner_idx]), fields
        finally:
            self._reset_decision_caches()
            self._gumbel_view_cache = None

    def decide_play(self, rnd: Round, seat: int):
        """Play entrypoint preserving served ``PVSearchBot`` pipeline, deadlines, and fallbacks."""
        started = time.perf_counter()
        self._gumbel_started = started
        self._gumbel_halving = None
        self._gumbel_depth2 = None
        self._gumbel_fields = None
        self._gumbel_view_rows = 0
        self._gumbel_view_cache = {}
        self._gumbel_admission_priors = None
        self._gumbel_attempted_halving_evals = 0
        self._gumbel_attempted_depth2_evals = 0

        if self._gumbel_decision_latencies is None:
            self._gumbel_decision_latencies = []

        if hasattr(super(), "_search"):
            try:
                action = super().decide_play(rnd, seat)
            finally:
                elapsed = time.perf_counter() - started
                self._gumbel_decision_latencies.append(elapsed)
                rec = getattr(self, "last_decision_record", None)
                is_fallback = isinstance(rec, dict) and rec.get("schema") == FALLBACK_SCHEMA
                h_evals = int(self._gumbel_attempted_halving_evals)
                d2_evals = int(self._gumbel_attempted_depth2_evals)
                fields = dict(self._gumbel_fields or {
                    "gumbel_applied": False,
                    "gumbel_skipped": "fallback" if is_fallback else "served-fast",
                    "gumbel_worlds_used": 0,
                    "gumbel_halving_evals": h_evals,
                    "gumbel_depth2_evals": d2_evals,
                    "gumbel_total_evals": h_evals + d2_evals,
                    "gumbel_policy_view_rows": int(self._gumbel_view_rows),
                    "gumbel_depth2_applied": False,
                    "gumbel_depth2_skipped": "budget" if is_fallback and d2_evals > 0 else "",
                    "gumbel_depth2_override": False,
                })
                fields["gumbel_seconds"] = elapsed
                self._gumbel_fields = fields
                self._record_gumbel_totals(fields, fallback=is_fallback)
                if isinstance(rec, dict):
                    rec["gumbel_puct"] = fields
                self._reset_decision_caches()
                self._gumbel_view_cache = None
                self._gumbel_admission_priors = None
            return action

        # Lightweight PolicyValueBot stub fallback (no _search): still enforce serving_budget_seconds.
        budget = getattr(self, "serving_budget_seconds", None)
        anchor = list(default_finisher().decide_play(rnd, seat))
        try:
            action, fields = self.decide_play_gumbel(rnd, seat)
            self._gumbel_decision_latencies.append(time.perf_counter() - started)
            self.last_decision_record = {"schema": "gumbel-puct-decision-v1", **fields}
            return action
        except PVSearchBudgetExceeded as exc:
            elapsed = time.perf_counter() - started
            self._gumbel_decision_latencies.append(elapsed)
            h_evals = int(self._gumbel_attempted_halving_evals)
            d2_evals = int(self._gumbel_attempted_depth2_evals)
            fields = {
                "gumbel_applied": False,
                "gumbel_skipped": "budget",
                "gumbel_worlds_used": 0,
                "gumbel_halving_evals": h_evals,
                "gumbel_depth2_evals": d2_evals,
                "gumbel_total_evals": h_evals + d2_evals,
                "gumbel_policy_view_rows": int(self._gumbel_view_rows),
                "gumbel_depth2_applied": False,
                "gumbel_depth2_skipped": "budget",
                "gumbel_depth2_override": False,
                "gumbel_seconds": elapsed,
            }
            self._gumbel_fields = fields
            self._record_gumbel_totals(fields, fallback=True)
            self.last_decision_record = {
                "schema": FALLBACK_SCHEMA,
                "policy": getattr(self, "policy_name", None),
                "action": list(anchor),
                "played": list(anchor),
                "reason": "budget",
                "error_class": type(exc).__name__,
                "budget_seconds": budget,
                "elapsed_seconds": elapsed,
                "work_complete": False,
                "gumbel_puct": fields,
            }
            return anchor


class GumbelPUCTBot(GumbelPUCTMixin, PVSearchBot):
    """``PVSearchBot`` equipped with Paired-Ensemble Gumbel-PUCT."""

    def __init__(self, *args, gumbel_config: GumbelPUCTConfig | None = None, **kwargs):
        self.gumbel_config = gumbel_config or GumbelPUCTConfig()
        super().__init__(*args, **kwargs)


class GumbelPUCTBuryBot(GumbelPUCTMixin, PVSearchBuryBot):
    """``PVSearchBuryBot`` equipped with Paired-Ensemble Gumbel-PUCT (bury unchanged)."""

    def __init__(self, *args, gumbel_config: GumbelPUCTConfig | None = None, **kwargs):
        self.gumbel_config = gumbel_config or GumbelPUCTConfig()
        super().__init__(*args, **kwargs)


_WRAPPER_CLASS_CACHE: dict[type, type] = {}


def wrap_with_gumbel_puct(bot, gumbel_config: GumbelPUCTConfig | None = None):
    """Return a deep-copied clone of a served ``PVSearchBot`` / ``PVSearchBuryBot``
    subclass with ``GumbelPUCTMixin`` prepended to its exact MRO.

    Preserves served mixins (for example ``_SingletonChallenger`` on
    ``SingletonChallengerBuryBot``), evaluator, belief sampler, and bury policy.
    """
    if not isinstance(bot, PVSearchBot):
        raise TypeError(f"unsupported bot class for Gumbel-PUCT wrapping: {type(bot).__name__}")
    cloned = copy.deepcopy(bot)
    cloned.gumbel_config = gumbel_config or GumbelPUCTConfig()
    base_cls = type(bot)
    if not issubclass(base_cls, GumbelPUCTMixin):
        wrapper_cls = _WRAPPER_CLASS_CACHE.get(base_cls)
        if wrapper_cls is None:
            wrapper_cls = type(f"Gumbel{base_cls.__name__}", (GumbelPUCTMixin, base_cls), {})
            _WRAPPER_CLASS_CACHE[base_cls] = wrapper_cls
        cloned.__class__ = wrapper_cls
    cloned._gumbel_rng = None
    cloned._gumbel_totals = None
    cloned._gumbel_view_cache = None
    cloned._gumbel_decision_latencies = None
    return cloned
