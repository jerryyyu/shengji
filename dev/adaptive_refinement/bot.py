"""Composable Adaptive Contender Refinement + Cached-Proposal LCC32 wrapper.

Composes over a served ``PVSearchBot`` / ``PVSearchBuryBot`` without modifying
any production module under ``server/shengji/``.

- Captures the root ``BeliefProposal`` built during the base W=64 draw so extra
  paired world batches refill directly from its already-computed belief
  marginals ``Q`` with ZERO extra trunk forwards.
- Preserves R56's exact W=64 x K=8 base pass, exact lead/follow endgame stages
  (``ed7``/``xf7``), serving deadlines, and ``FALLBACK_SCHEMA`` records.
- Uses an anytime soft deadline for both contender refinement and held-out
  lead confirmation so budget pressure cleanly keeps completed chunks (or the
  finalized base decision) with zero fallbacks.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
import copy
import time
import types
from typing import Any, override

import numpy as np

from shengji.ai.declaration_pins import pin_prior_declarations
from shengji.ai.history_legality import sample_worlds_history_legal
from shengji.ai.memory import Memory
from shengji.engine.round import Round
from shengji.train.optional_stage import OptionalStage
from shengji.train.policy_value_search import leading
from shengji.train.pv_native import world_completion
from shengji.train.pv_search_policy import (
    FALLBACK_SCHEMA,
    LEAD_CONFIRM_RULE_STATE,
    PVSearchBot,
    PVSearchBudgetExceeded,
    PVSearchPolicyError,
    _AdaptiveWorldsExpired,
    _LeadConfirmLeafCut,
)

from .refinement import (
    AdaptiveRefinementConfig,
    combine_contender_means,
    evaluate_heldout_challengers,
    select_contenders,
)


class _RefinementSoftExpired(RuntimeError):
    """Internal sentinel when an optional refinement stage hits its soft deadline."""


def _empty_totals() -> dict[str, Any]:
    return {
        "decisions": 0,
        "applied": 0,
        "triggered": 0,
        "winner_changed": 0,
        "extra_worlds": 0,
        "extra_evals": 0,
        "cached_proposal_draws": 0,
        "fallback_world_draws": 0,
        "lead_confirm_attempted": 0,
        "lead_confirm_completed": 0,
        "lead_confirm_applied": 0,
        "lead_confirm_independent_worlds": 0,
        "soft_stops": 0,
        "errors": 0,
        "fallbacks": 0,
        "seconds": 0.0,
    }


def _default_ref_fields(*, skipped: str) -> dict[str, Any]:
    return {
        "refinement_applied": False,
        "refinement_skipped": skipped,
        "refinement_triggered": False,
        "refinement_contenders": 0,
        "refinement_extra_worlds": 0,
        "refinement_extra_evals": 0,
        "refinement_winner_changed": False,
        "refinement_cached_draws": 0,
        "refinement_fallback_draws": 0,
        "refinement_soft_stopped": False,
        "refinement_error": "",
    }


def _empty_confirm_state() -> dict[str, Any]:
    return {
        "lead_confirm_status": None,
        "lead_confirm_pool": 0,
        "lead_confirm_screen_worlds": 0,
        "lead_confirm_challengers": [],
        "lead_confirm_screen_margins": [],
        "lead_confirm_worlds": 0,
        "lead_confirm_deltas": [],
        "lead_confirm_ses": [],
        "lead_confirm_completed": False,
        "lead_confirm_applied": False,
        "lead_confirm_to": None,
        "lead_confirm_seconds": 0.0,
        "lead_confirm_independent_worlds": 0,
        "lead_confirm_cached_draws": 0,
    }


def _accumulate_totals(totals: dict[str, Any], fields: dict[str, Any], *, elapsed: float, is_fallback: bool) -> None:
    totals["decisions"] += 1
    totals["seconds"] += elapsed
    if is_fallback:
        totals["fallbacks"] += 1
    for flag, key in (
        ("refinement_applied", "applied"),
        ("refinement_triggered", "triggered"),
        ("refinement_winner_changed", "winner_changed"),
        ("lead_confirm_attempted", "lead_confirm_attempted"),
        ("lead_confirm_completed", "lead_confirm_completed"),
        ("lead_confirm_applied", "lead_confirm_applied"),
        ("refinement_soft_stopped", "soft_stops"),
        ("refinement_error", "errors"),
    ):
        if fields.get(flag):
            totals[key] += 1
    for src, dst in (
        ("refinement_extra_worlds", "extra_worlds"),
        ("refinement_extra_evals", "extra_evals"),
        ("refinement_cached_draws", "cached_proposal_draws"),
        ("refinement_fallback_draws", "fallback_world_draws"),
        ("lead_confirm_independent_worlds", "lead_confirm_independent_worlds"),
    ):
        totals[dst] += int(fields.get(src, 0))


class AdaptiveRefinementMixin:
    """Mixin adding zero-trunk-cost contender refinement and held-out LCC32."""

    refinement_config: AdaptiveRefinementConfig
    _ref_started: float | None = None
    _ref_proposal: Any = None
    _ref_proposal_rnd: Any = None
    _ref_proposal_seat: int | None = None
    _ref_fields: dict[str, Any] | None = None
    _ref_totals: dict[str, Any] | None = None
    _ref_latencies: list[float] | None = None

    def _ensure_ref_totals(self) -> dict[str, Any]:
        if self._ref_totals is None:
            self._ref_totals = _empty_totals()
        return self._ref_totals

    def _make_belief_proposal(self, *args: Any, **kwargs: Any) -> Any:  # noqa: ANN401
        proposal = super()._make_belief_proposal(*args, **kwargs)
        self._ref_proposal = proposal
        self._ref_proposal_rnd = proposal.rnd
        self._ref_proposal_seat = int(proposal.seat)
        return proposal

    def _in_exact_stage(self, rnd: Round, actions: Sequence[Any]) -> bool:
        if getattr(self, "_leaf_greedy_exact_skipped", False):
            return True
        if getattr(self, "exact_lead_endgame", False) and leading(rnd):
            gate = getattr(self, "_exact_lead_gate", None)
            if gate is not None and gate(rnd, list(actions)) is None:
                return True
        if getattr(self, "exact_follow", False) and not leading(rnd):
            elig = getattr(self, "_exact_follow_eligible", None)
            if elig is not None and elig(rnd, list(actions)):
                return True
        return False

    def _can_reuse_proposal(self, rnd: Round, seat: int, saved_sampling: Any) -> bool:  # noqa: ANN401
        return (
            self._ref_proposal is not None
            and self._ref_proposal_rnd is rnd
            and self._ref_proposal_seat == int(seat)
            and (not isinstance(saved_sampling, dict) or saved_sampling.get("belief_fallback", 0) == 0)
        )

    def _draw_from_cached_proposal(
        self, rnd: Round, seat: int, check_budget: Callable[[], None] | None,
    ) -> list[Any]:
        mem = Memory(rnd, seat, own_kitty=getattr(self.sampler, "BANKER_KITTY", True))
        refusals = self._refusals.observe(rnd) if getattr(self, "refusal_constraints", False) else ()
        if getattr(self, "belief_declarations", False):
            pin_prior_declarations(mem, rnd, seat)
        complete = world_completion(self.sampler, rnd, seat) if getattr(self, "world_fast", False) else None
        worlds, _, _ = sample_worlds_history_legal(
            self.sampler, rnd, seat, self.worlds, refusals,
            mem=mem, check_budget=check_budget, propose=self._ref_proposal, constrain=True,
            **({"complete": complete} if complete is not None else {}),
            **self._history_throws_kw(),
        )
        if len(worlds) != self.worlds:
            raise PVSearchPolicyError(
                f"cached refinement world draw short: {len(worlds)}/{self.worlds}",
                stage="refinement_world_draw_short",
            )
        constrained = [(s, mem.voids[s]) for s in range(4) if s != seat and mem.voids[s]]
        if constrained and any(
            rnd.ordering.eff_suit(c) in voids
            for hands, _ in worlds
            for s, voids in constrained
            for c in hands[s]
        ):
            raise PVSearchPolicyError(
                "cached refinement world draw violates public voids",
                stage="refinement_void_check",
            )
        return worlds

    def _draw_cached_belief_worlds(
        self, rnd: Round, seat: int, check_budget: Callable[[], None] | None,
    ) -> tuple[list[Any], bool]:
        """Draw one fresh W-world batch reusing the cached root ``BeliefProposal``."""
        if check_budget is not None:
            check_budget()
        saved_sampling = getattr(self, "_last_sampling", None)
        try:
            if self._can_reuse_proposal(rnd, seat, saved_sampling):
                return self._draw_from_cached_proposal(rnd, seat, check_budget), True
            worlds, _ = super()._worlds(rnd, seat, check_budget)
            return worlds, False
        finally:
            self._last_sampling = saved_sampling

    def _score_matrix_on_worlds(
        self,
        rnd: Round,
        seat: int,
        subset_actions: Sequence[Any],
        *,
        worlds: Sequence[Any],
        check_budget: Callable[[], None] | None,
    ) -> tuple[np.ndarray, int]:
        """Score ``subset_actions`` on ``worlds`` through R56's served leaf pipeline."""
        if check_budget is not None:
            check_budget()
        if getattr(self, "leaf_greedy_finish", False) and not getattr(self, "_leaf_greedy_exact_skipped", False):
            self._greedy_prefill(rnd, seat, subset_actions, worlds, check_budget)
            lg = getattr(self, "_leaf_greedy", None)
            if isinstance(lg, dict) and lg.get("deadline_cut"):
                raise _LeadConfirmLeafCut("greedy finish cut by deadline")
        if hasattr(self, "_leaf_greedy_pruned"):
            self._leaf_greedy_pruned = frozenset()
        mat = np.full((len(worlds), len(subset_actions)), np.nan, dtype=np.float64)
        _, batches = self._score_leaves(rnd, seat, subset_actions, worlds, check_budget, capture=mat)
        if not np.isfinite(mat).all():
            raise PVSearchPolicyError("refinement score matrix has non-finite entries",
                                      stage="refinement_matrix")
        return mat, int(batches)

    def _make_soft_guard(
        self, hard_check: Callable[[], None] | None, started: float, soft_fraction: float,
    ) -> Callable[[], None]:
        budget = getattr(self, "serving_budget_seconds", None)
        soft_deadline = started + soft_fraction * budget if budget is not None else None

        def guard() -> None:
            if hard_check is not None:
                hard_check()
            if soft_deadline is not None and time.perf_counter() >= soft_deadline:
                raise _RefinementSoftExpired("refinement soft deadline reached")

        return guard

    def _score_base_pass(
        self,
        rnd: Round,
        seat: int,
        actions: Sequence[Any],
        *,
        worlds: Sequence[Any],
        check_budget: Callable[[], None] | None,
    ) -> tuple[np.ndarray, np.ndarray, int]:
        base_mat = np.full((len(worlds), len(actions)), np.nan, dtype=np.float64)
        if getattr(self, "_leaf_greedy_top_applies", None) and self._leaf_greedy_top_applies(actions):
            base_sums, base_batches = self._leaf_greedy_top_sums(
                rnd, seat, actions, worlds, check_budget, capture=base_mat,
            )
        else:
            if getattr(self, "leaf_greedy_finish", False) and not getattr(self, "_leaf_greedy_exact_skipped", False):
                self._greedy_prefill(rnd, seat, actions, worlds, check_budget)
            base_sums, base_batches = self._score_leaves(
                rnd, seat, actions, worlds, check_budget, capture=base_mat,
            )
        if not np.isfinite(base_mat).all():
            raise PVSearchPolicyError("base score matrix has non-finite entries", stage="refinement_base")
        return base_mat, base_sums / len(worlds), int(base_batches)

    def _run_extra_rounds(
        self,
        rnd: Round,
        seat: int,
        contender_actions: Sequence[Any],
        *,
        soft_guard: Callable[[], None],
        cfg: AdaptiveRefinementConfig,
    ) -> tuple[list[np.ndarray], int, dict[str, Any]]:
        kept = (getattr(self, "_leaf_greedy", None), getattr(self, "_leaf_greedy_pruned", frozenset()))
        chunks: list[np.ndarray] = []
        extra_batches = 0
        meta: dict[str, Any] = {"cached_draws": 0, "fallback_draws": 0, "soft_stopped": False, "err_name": ""}
        try:
            for _ in range(cfg.extra_rounds):
                soft_guard()
                chunk_worlds, used_cached = self._draw_cached_belief_worlds(rnd, seat, soft_guard)
                meta["cached_draws"] += int(used_cached)
                meta["fallback_draws"] += int(not used_cached)
                chunk_mat, chunk_batches = self._score_matrix_on_worlds(
                    rnd, seat, contender_actions, worlds=chunk_worlds, check_budget=soft_guard,
                )
                soft_guard()
                chunks.append(chunk_mat)
                extra_batches += chunk_batches
        except (_RefinementSoftExpired, _LeadConfirmLeafCut):
            meta["soft_stopped"] = True
        except PVSearchBudgetExceeded:
            raise
        except Exception as exc:
            meta["err_name"] = type(exc).__name__
            if cfg.fail_closed:
                raise
        finally:
            if hasattr(self, "_leaf_greedy"):
                self._leaf_greedy = kept[0]
            if hasattr(self, "_leaf_greedy_pruned"):
                self._leaf_greedy_pruned = kept[1]
        return chunks, extra_batches, meta

    def _finalize_refined_means(
        self,
        base_mat: np.ndarray,
        base_means: np.ndarray,
        sel: Any,  # noqa: ANN401
        *,
        chunks: list[np.ndarray],
        meta: dict[str, Any],
    ) -> np.ndarray:
        if chunks:
            extra_mat = np.concatenate(chunks, axis=0)
            means = combine_contender_means(base_mat, extra_mat, sel.contenders)
            refined_winner = int(np.argmax(means))
            extra_worlds_count, extra_evals = int(extra_mat.shape[0]), int(extra_mat.size)
        else:
            means, refined_winner, extra_worlds_count, extra_evals = base_means, sel.leader, 0, 0
        self._ref_fields = {
            "refinement_applied": True,
            "refinement_skipped": "",
            "refinement_triggered": True,
            "refinement_margin": float(sel.margin),
            "refinement_se": float(sel.se),
            "refinement_contenders": len(sel.contenders),
            "refinement_extra_worlds": extra_worlds_count,
            "refinement_extra_evals": extra_evals,
            "refinement_winner_changed": bool(refined_winner != sel.leader),
            "refinement_cached_draws": meta["cached_draws"],
            "refinement_fallback_draws": meta["fallback_draws"],
            "refinement_soft_stopped": meta["soft_stopped"],
            "refinement_error": meta["err_name"],
        }
        return means

    @override
    def _value_means(
        self,
        rnd: Round,
        seat: int,
        actions: Sequence[Any],
        worlds: Sequence[Any],
        check_budget: Callable[[], None] | None = None,
    ) -> tuple[np.ndarray, int]:
        """Served ``PVSearchBot._value_means`` with paired contender refinement."""
        cfg = self.refinement_config
        if self._in_exact_stage(rnd, actions) or len(actions) <= 1 or cfg.extra_rounds == 0:
            means, batches = super()._value_means(rnd, seat, actions, worlds, check_budget)
            skipped = "exact-stage" if self._in_exact_stage(rnd, actions) else (
                "single" if len(actions) <= 1 else "disabled"
            )
            self._ref_fields = _default_ref_fields(skipped=skipped)
            return means, batches

        started = self._ref_started if self._ref_started is not None else time.perf_counter()
        base_mat, base_means, base_batches = self._score_base_pass(
            rnd, seat, actions, worlds=worlds, check_budget=check_budget,
        )
        sel = select_contenders(
            base_mat, z_trigger=cfg.z_trigger, contender_z=cfg.contender_z, max_contenders=cfg.max_contenders,
        )
        if not sel.triggered or self._over_start_budget(started):
            self._ref_fields = {
                **_default_ref_fields(skipped="budget" if sel.triggered else "resolved"),
                "refinement_applied": True,
                "refinement_triggered": bool(sel.triggered),
                "refinement_margin": float(sel.margin),
                "refinement_se": float(sel.se),
                "refinement_contenders": len(sel.contenders),
            }
            return base_means, base_batches

        chunks, extra_batches, meta = self._run_extra_rounds(
            rnd, seat, [actions[i] for i in sel.contenders],
            soft_guard=self._make_soft_guard(check_budget, started, cfg.soft_fraction), cfg=cfg,
        )
        return self._finalize_refined_means(base_mat, base_means, sel, chunks=chunks, meta=meta), base_batches + extra_batches

    def _over_start_budget(self, started: float) -> bool:
        budget = getattr(self, "serving_budget_seconds", None)
        return budget is not None and (time.perf_counter() - started) >= self.refinement_config.start_fraction * budget

    def _confirm_skip_reason(
        self,
        rnd: Round,
        admitted: Sequence[Any],
        context: dict[str, Any],
    ) -> str | None:
        if context["single_fast"]:
            return "single_candidate"
        if getattr(self, "exact_lead_endgame", False) and self._exact_lead_gate(rnd, admitted) is None:
            return "exact"
        if sorted(context["played"]) != sorted(admitted[context["winner"]]):
            return "override"
        budget = getattr(self, "serving_budget_seconds", None)
        if budget is not None and time.perf_counter() - context["started"] >= self.refinement_config.start_fraction * budget:
            return "skipped_budget"
        return None

    def _screen_challengers(
        self,
        rnd: Round,
        seat: int,
        context: dict[str, Any],
        *,
        guard: Callable[[], None],
        state: dict[str, Any],
    ) -> tuple[list[int], int]:
        cfg = self.refinement_config
        actions, pool, worlds, served = context["actions"], context["pool"], context["worlds"], context["served"]
        screen = list(worlds[:min(cfg.lead_screen_worlds, len(worlds))])
        state["lead_confirm_screen_worlds"] = len(screen)
        screen_mat, _ = self._score_matrix_on_worlds(
            rnd, seat, [served, *(actions[i] for i in pool)], worlds=screen, check_budget=guard,
        )
        margins = screen_mat[:, 1:].mean(axis=0) - screen_mat[:, 0].mean()
        order = sorted(range(len(pool)), key=lambda j: (-float(margins[j]), j))
        picks = [j for j in order if float(margins[j]) > 0.0][:cfg.lead_max_challengers]
        if getattr(self, "doomed_throw_reselect", False):
            picks = [j for j in picks if self._doomed_component(rnd, seat, actions[pool[j]], worlds, guard) is None]
        state.update(
            lead_confirm_challengers=[list(actions[pool[j]]) for j in picks],
            lead_confirm_screen_margins=[float(margins[j]) for j in picks],
        )
        return picks, int(screen_mat.size)

    def _evaluate_independent_confirm(
        self,
        rnd: Round,
        seat: int,
        context: dict[str, Any],
        *,
        guard: Callable[[], None],
        state: dict[str, Any],
    ) -> tuple[int | None, dict[str, int]]:
        cfg = self.refinement_config
        picks = context["picks"]
        confirm_worlds: list[Any] = []
        counts = {"evals": 0, "cached": 0, "fallback": 0, "worlds": 0}
        for _ in range(cfg.lead_confirm_rounds):
            chunk_w, used_cached = self._draw_cached_belief_worlds(rnd, seat, guard)
            counts["cached"] += int(used_cached)
            counts["fallback"] += int(not used_cached)
            confirm_worlds.extend(chunk_w)
        counts["worlds"] = len(confirm_worlds)
        state["lead_confirm_worlds"] = counts["worlds"]
        state["lead_confirm_independent_worlds"] = counts["worlds"]
        state["lead_confirm_cached_draws"] = counts["cached"]
        chall_actions = [context["actions"][context["pool"][j]] for j in picks]
        joint, _ = self._score_matrix_on_worlds(
            rnd, seat, [context["served"], *chall_actions], worlds=confirm_worlds, check_budget=guard,
        )
        counts["evals"] = int(joint.size)
        res = evaluate_heldout_challengers(
            joint[:, 0], joint[:, 1:], z_threshold=cfg.lead_confirm_z, margin=cfg.lead_confirm_margin,
        )
        state.update(lead_confirm_deltas=list(res.deltas), lead_confirm_ses=list(res.ses))
        winner_idx = context["pool"][picks[res.winner_pos]] if res.winner_pos is not None else None
        return winner_idx, counts

    def _run_confirm_stage(
        self,
        rnd: Round,
        seat: int,
        context: dict[str, Any],
        *,
        stage: OptionalStage,
        state: dict[str, Any],
    ) -> tuple[int | None, bool, dict[str, int]]:
        kept = (getattr(self, "_leaf_greedy", None), getattr(self, "_leaf_greedy_pruned", frozenset()))
        confirmed, evaluated_confirm = None, False
        counts = {"evals": 0, "cached": 0, "fallback": 0, "worlds": 0}
        try:
            with stage:
                picks, screen_evals = self._screen_challengers(rnd, seat, context, guard=stage.guard, state=state)
                counts["evals"] += screen_evals
                if picks:
                    context["picks"] = picks
                    confirmed, eval_counts = self._evaluate_independent_confirm(
                        rnd, seat, context, guard=stage.guard, state=state,
                    )
                    counts = {k: counts[k] + eval_counts[k] for k in counts}
                    evaluated_confirm = True
                stage.publish(changed=confirmed is not None)
        finally:
            if hasattr(self, "_leaf_greedy"):
                self._leaf_greedy = kept[0]
            if hasattr(self, "_leaf_greedy_pruned"):
                self._leaf_greedy_pruned = kept[1]
        return confirmed, evaluated_confirm, counts

    def _record_confirm_fields(self, counts: dict[str, int], *, completed: bool, applied: bool) -> None:
        if self._ref_fields is None:
            return
        self._ref_fields["refinement_extra_evals"] = (
            int(self._ref_fields.get("refinement_extra_evals", 0)) + counts["evals"]
        )
        self._ref_fields["refinement_cached_draws"] = (
            int(self._ref_fields.get("refinement_cached_draws", 0)) + counts["cached"]
        )
        self._ref_fields["refinement_fallback_draws"] = (
            int(self._ref_fields.get("refinement_fallback_draws", 0)) + counts["fallback"]
        )
        self._ref_fields["lead_confirm_independent_worlds"] = counts["worlds"]
        self._ref_fields["lead_confirm_attempted"] = True
        self._ref_fields["lead_confirm_completed"] = completed
        self._ref_fields["lead_confirm_applied"] = applied

    def _build_confirm_pool(
        self, actions: Sequence[Any], preferences: Sequence[float], chosen: Sequence[int],
    ) -> list[int]:
        taken = set(chosen)
        ranked = sorted(range(len(actions)), key=lambda i: (-float(preferences[i]), i))
        k_used = int(self._adaptive["k_used"]) if getattr(self, "_adaptive", None) else len(chosen)
        limit = max(0, self.refinement_config.lead_confirm_k - k_used)
        return [i for i in ranked if i not in taken and np.isfinite(preferences[i])][:limit]

    @override
    def _lead_confirm_decision(
        self,
        rnd: Round,
        seat: int,
        actions: Sequence[Any],
        preferences: Sequence[float],
        chosen: Sequence[int],
        worlds: Sequence[Any],
        started: float,
        check_budget: Callable[[], None] | None,
        winner: int,
        played: Sequence[str],
        single_fast: bool,
    ) -> int | None:
        """Cached-proposal held-out lead confirmation on an independent world sample."""
        cfg = self.refinement_config
        if cfg.lead_confirm_k <= 0:
            return super()._lead_confirm_decision(
                rnd, seat, actions, preferences, chosen, worlds, started,
                check_budget, winner, played, single_fast,
            )

        t0 = time.perf_counter()
        state = _empty_confirm_state()
        self._lead_confirm = state

        def finish(status: str, index: int | None = None) -> int | None:
            state.update(
                lead_confirm_status=status,
                lead_confirm_applied=index is not None,
                lead_confirm_to=None if index is None else list(actions[index]),
                lead_confirm_seconds=time.perf_counter() - t0,
            )
            return index

        admitted = [actions[i] for i in chosen]
        skip = self._confirm_skip_reason(
            rnd, admitted, {"single_fast": single_fast, "played": played, "winner": winner, "started": started},
        )
        pool = [] if skip is not None else self._build_confirm_pool(actions, preferences, chosen)
        state["lead_confirm_pool"] = len(pool)
        if skip is not None or not pool:
            return finish(skip or "no_pool")

        budget = getattr(self, "serving_budget_seconds", None)
        stage = OptionalStage(
            self, LEAD_CONFIRM_RULE_STATE,
            hard_check=check_budget, budget_errors=PVSearchBudgetExceeded,
            soft_deadline=(started + cfg.lead_confirm_soft_fraction * budget if budget is not None else None),
            clock=time.perf_counter, soft_error=_AdaptiveWorldsExpired,
            final_check=check_budget, abandon_on=Exception, restore_always=("_last_sampling",),
        )
        confirmed, evaluated_confirm, counts = self._run_confirm_stage(
            rnd, seat, {"actions": actions, "pool": pool, "worlds": worlds, "served": admitted[winner]},
            stage=stage, state=state,
        )
        completed = bool(evaluated_confirm and not stage.abandoned)
        state["lead_confirm_completed"] = completed
        self._record_confirm_fields(counts, completed=completed, applied=bool(confirmed is not None and not stage.abandoned))
        if stage.abandoned:
            self._record_confirm_abandon(stage, state)
            return finish("abandoned")
        if confirmed is not None:
            return finish("applied", confirmed)
        return finish("rejected" if state["lead_confirm_challengers"] else "no_challenger")

    def _record_confirm_abandon(self, stage: OptionalStage, state: dict[str, Any]) -> None:
        is_leaf_cut = stage.reason == "error" and stage.error == _LeadConfirmLeafCut.__name__
        state.update(
            lead_confirm_abandon_reason="leaf_deadline" if is_leaf_cut else stage.reason,
            lead_confirm_abandon_error=stage.error,
        )
        if self._ref_fields is None:
            return
        if stage.reason == "error" and not is_leaf_cut:
            self._ref_fields["refinement_error"] = stage.error or "confirm_error"
        else:
            self._ref_fields["refinement_soft_stopped"] = True

    def _run_decide_play(self, inner_decide_play: Callable[[Round, int], Any], rnd: Round, seat: int) -> Any:  # noqa: ANN401
        """Play entrypoint preserving served ``PVSearchBot`` and ``unified_slots`` wrappers."""
        started = time.perf_counter()
        self._ref_started = started
        self._ref_proposal = None
        self._ref_proposal_rnd = None
        self._ref_proposal_seat = None
        self._ref_fields = None
        if self._ref_latencies is None:
            self._ref_latencies = []
        try:
            action = inner_decide_play(rnd, seat)
        finally:
            elapsed = time.perf_counter() - started
            self._ref_latencies.append(elapsed)
            rec = getattr(self, "last_play_record", None) or getattr(self, "last_decision_record", None)
            is_fallback = isinstance(rec, dict) and rec.get("schema") == FALLBACK_SCHEMA
            fields = dict(self._ref_fields or _default_ref_fields(skipped="fallback" if is_fallback else "served-fast"))
            fields["refinement_seconds"] = elapsed
            _accumulate_totals(self._ensure_ref_totals(), fields, elapsed=elapsed, is_fallback=is_fallback)
            if isinstance(rec, dict):
                rec["adaptive_refinement"] = fields
            self._ref_started = None
            self._ref_proposal = None
            self._ref_proposal_rnd = None
            self._ref_proposal_seat = None
        return action

    def decide_play(self, rnd: Round, seat: int) -> Any:  # noqa: ANN401
        if self._ref_started is not None:
            return super().decide_play(rnd, seat)
        return self._run_decide_play(super().decide_play, rnd, seat)


_WRAPPED_CLASSES: dict[type, type] = {}


def _make_play_wrapper(inner_func: Callable[..., Any]) -> Callable[..., Any]:
    """Build a deepcopy-safe method wrapper around an unbound ``decide_play``."""
    def _wrapped_decide_play(self: Any, rnd: Round, seat: int, _inner_fn: Callable[..., Any] = inner_func) -> Any:  # noqa: ANN401
        return self._run_decide_play(lambda r, s: _inner_fn(self, r, s), rnd, seat)

    _wrapped_decide_play._adaptive_refinement_wrapped = True
    return _wrapped_decide_play


def wrap_with_adaptive_refinement(
    bot: PVSearchBot,
    config: AdaptiveRefinementConfig | None = None,
) -> PVSearchBot:
    """Return a deep-copied clone of served ``bot`` composed with ``AdaptiveRefinementMixin``."""
    if not isinstance(bot, PVSearchBot):
        raise TypeError(f"adaptive refinement requires a PVSearchBot play bot, got {type(bot).__name__}")
    cfg = config or AdaptiveRefinementConfig()
    wrapped = copy.deepcopy(bot)
    base_cls = type(bot)
    if not issubclass(base_cls, AdaptiveRefinementMixin):
        sub_cls = _WRAPPED_CLASSES.get(base_cls)
        if sub_cls is None:
            sub_cls = type(f"AdaptiveRefinement{base_cls.__name__}", (AdaptiveRefinementMixin, base_cls), {})
            _WRAPPED_CLASSES[base_cls] = sub_cls
        wrapped.__class__ = sub_cls
    inst_decide = wrapped.__dict__.get("decide_play")
    if inst_decide is not None and not getattr(inst_decide, "_adaptive_refinement_wrapped", False):
        inner_func = inst_decide.__func__ if isinstance(inst_decide, types.MethodType) else inst_decide
        wrapped.decide_play = types.MethodType(_make_play_wrapper(inner_func), wrapped)
    wrapped.refinement_config = cfg
    if cfg.lead_confirm_k > 0:
        wrapped.lead_confirm = int(cfg.lead_confirm_k)
        wrapped.lead_confirm_screen_worlds = int(cfg.lead_screen_worlds)
        wrapped.lead_confirm_challengers = int(cfg.lead_max_challengers)
        wrapped.lead_confirm_rounds = int(cfg.lead_confirm_rounds)
        wrapped.lead_confirm_z = float(cfg.lead_confirm_z)
        wrapped.lead_confirm_margin = float(cfg.lead_confirm_margin)
        wrapped.lead_confirm_start_fraction = float(cfg.start_fraction)
        wrapped.lead_confirm_soft_fraction = float(cfg.lead_confirm_soft_fraction)
    wrapped._ref_totals = None
    wrapped._ref_latencies = None
    wrapped._ref_fields = None
    wrapped._ref_proposal = None
    wrapped._ref_proposal_rnd = None
    wrapped._ref_proposal_seat = None
    return wrapped
