"""Composable Adaptive Contender Refinement + Cached-Proposal LCC32 wrapper.

Composes over a served ``PVSearchBot`` / ``PVSearchBuryBot`` without modifying
any production module under ``server/shengji/``.

- Captures the root ``BeliefProposal`` built during the base W=64 draw so extra
  paired world batches refill directly from its already-computed belief
  marginals ``Q`` with ZERO extra trunk forwards.
- Preserves R55's exact W=64 x K=8 base pass, exact lead/follow endgame stages
  (``ed7``/``xf7``), serving deadlines, and ``FALLBACK_SCHEMA`` records.
- Uses an anytime soft deadline for both contender refinement and held-out
  lead confirmation so budget pressure cleanly keeps completed chunks (or the
  finalized base decision) with zero fallbacks.
"""
from __future__ import annotations

import copy
import time
import types
from typing import Sequence

import numpy as np

from shengji.ai.declaration_pins import pin_prior_declarations
from shengji.ai.history_legality import sample_worlds_history_legal
from shengji.ai.memory import Memory
from shengji.engine.round import Round
from shengji.train.policy_value_search import leading
from shengji.train.optional_stage import OptionalStage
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


def _action_key(cards: Sequence[str]) -> tuple[str, ...]:
    return tuple(sorted(cards))


class AdaptiveRefinementMixin:
    """Mixin adding zero-trunk-cost contender refinement and held-out LCC32."""

    refinement_config: AdaptiveRefinementConfig
    _ref_started: float | None = None
    _ref_proposal = None
    _ref_proposal_rnd = None
    _ref_proposal_seat: int | None = None
    _ref_fresh_cache: dict | None = None
    _ref_fields: dict | None = None
    _ref_totals: dict | None = None
    _ref_latencies: list[float] | None = None

    def _ensure_ref_totals(self) -> dict:
        if self._ref_totals is None:
            self._ref_totals = {
                "decisions": 0,
                "applied": 0,
                "triggered": 0,
                "winner_changed": 0,
                "extra_worlds": 0,
                "extra_evals": 0,
                "cached_proposal_draws": 0,
                "fallback_world_draws": 0,
                "lead_confirm_attempted": 0,
                "lead_confirm_applied": 0,
                "lead_confirm_reused_worlds": 0,
                "soft_stops": 0,
                "errors": 0,
                "fallbacks": 0,
                "seconds": 0.0,
            }
        return self._ref_totals

    def _make_belief_proposal(self, *args, **kwargs):
        proposal = super()._make_belief_proposal(*args, **kwargs)
        self._ref_proposal = proposal
        self._ref_proposal_rnd = proposal.rnd
        self._ref_proposal_seat = int(proposal.seat)
        return proposal

    def _in_exact_stage(self, rnd: Round, actions: Sequence) -> bool:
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

    def _draw_cached_belief_worlds(
        self, rnd: Round, seat: int, check_budget
    ) -> tuple[list, bool]:
        """Draw one fresh W-world batch reusing the cached root ``BeliefProposal``.

        Returns ``(worlds, used_cached_proposal)``. Preserves ``self._last_sampling``
        and enforces exact world count plus public-void invariants.
        """
        if check_budget is not None:
            check_budget()
        saved_sampling = getattr(self, "_last_sampling", None)
        propose = self._ref_proposal
        base_ok = (
            propose is not None
            and self._ref_proposal_rnd is rnd
            and self._ref_proposal_seat == int(seat)
            and (not isinstance(saved_sampling, dict) or saved_sampling.get("belief_fallback", 0) == 0)
        )
        try:
            if base_ok:
                mem = Memory(rnd, seat, own_kitty=getattr(self.sampler, "BANKER_KITTY", True))
                refusals = self._refusals.observe(rnd) if getattr(self, "refusal_constraints", False) else ()
                declarations = getattr(self, "belief_declarations", False)
                if declarations:
                    pin_prior_declarations(mem, rnd, seat)
                complete = None
                if getattr(self, "world_fast", False):
                    from shengji.train.pv_native import world_completion
                    complete = world_completion(self.sampler, rnd, seat)
                worlds, _, _ = sample_worlds_history_legal(
                    self.sampler,
                    rnd,
                    seat,
                    self.worlds,
                    refusals,
                    mem=mem,
                    check_budget=check_budget,
                    propose=propose,
                    constrain=True,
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
                return worlds, True

            # Non-belief test double or belief-fallback root: fall back to base _worlds.
            worlds, _ = super()._worlds(rnd, seat, check_budget)
            return worlds, False
        finally:
            self._last_sampling = saved_sampling

    def _score_matrix_on_worlds(
        self, rnd: Round, seat: int, subset_actions: Sequence, worlds: Sequence, check_budget
    ) -> tuple[np.ndarray, int]:
        """Score ``subset_actions`` on ``worlds`` through R55's served leaf pipeline."""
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

    def _make_soft_guard(self, hard_check, started: float, soft_fraction: float):
        budget = getattr(self, "serving_budget_seconds", None)
        soft_deadline = started + soft_fraction * budget if budget is not None else None

        def guard():
            if hard_check is not None:
                hard_check()
            if soft_deadline is not None and time.perf_counter() >= soft_deadline:
                raise _RefinementSoftExpired("refinement soft deadline reached")

        return guard

    def _value_means(self, rnd, seat, actions, worlds, check_budget=None):
        """Served ``PVSearchBot._value_means`` with paired contender refinement."""
        cfg = self.refinement_config
        self._ref_fresh_cache = None

        if self._in_exact_stage(rnd, actions) or len(actions) <= 1 or cfg.extra_rounds == 0:
            means, batches = super()._value_means(rnd, seat, actions, worlds, check_budget)
            self._ref_fields = {
                "refinement_applied": False,
                "refinement_skipped": "exact-stage" if self._in_exact_stage(rnd, actions) else (
                    "single" if len(actions) <= 1 else "disabled"
                ),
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
            return means, batches

        started = self._ref_started if self._ref_started is not None else time.perf_counter()
        # Base W=64 x K=8 pass: identical leaves, greedy prefill, and tie-break state to served R55.
        base_mat = np.full((len(worlds), len(actions)), np.nan, dtype=np.float64)
        if getattr(self, "_leaf_greedy_top_applies", None) and self._leaf_greedy_top_applies(actions):
            base_sums, base_batches = self._leaf_greedy_top_sums(
                rnd, seat, actions, worlds, check_budget, capture=base_mat
            )
        else:
            if getattr(self, "leaf_greedy_finish", False) and not getattr(self, "_leaf_greedy_exact_skipped", False):
                self._greedy_prefill(rnd, seat, actions, worlds, check_budget)
            base_sums, base_batches = self._score_leaves(
                rnd, seat, actions, worlds, check_budget, capture=base_mat
            )
        base_means = base_sums / len(worlds)
        if not np.isfinite(base_mat).all():
            raise PVSearchPolicyError("base score matrix has non-finite entries", stage="refinement_base")

        sel = select_contenders(
            base_mat,
            z_trigger=cfg.z_trigger,
            contender_z=cfg.contender_z,
            max_contenders=cfg.max_contenders,
        )
        budget = getattr(self, "serving_budget_seconds", None)
        over_start = budget is not None and (time.perf_counter() - started) >= cfg.start_fraction * budget

        if not sel.triggered or over_start:
            self._ref_fields = {
                "refinement_applied": True,
                "refinement_skipped": "budget" if (sel.triggered and over_start) else "resolved",
                "refinement_triggered": bool(sel.triggered),
                "refinement_margin": float(sel.margin),
                "refinement_se": float(sel.se),
                "refinement_contenders": len(sel.contenders),
                "refinement_extra_worlds": 0,
                "refinement_extra_evals": 0,
                "refinement_winner_changed": False,
                "refinement_cached_draws": 0,
                "refinement_fallback_draws": 0,
                "refinement_soft_stopped": False,
                "refinement_error": "",
            }
            return base_means, base_batches

        # Preserve base _leaf_greedy and _leaf_greedy_pruned so downstream tie-breaks stay exact.
        kept_lg = getattr(self, "_leaf_greedy", None)
        kept_pruned = getattr(self, "_leaf_greedy_pruned", frozenset())
        contender_actions = [actions[i] for i in sel.contenders]
        soft_guard = self._make_soft_guard(check_budget, started, cfg.soft_fraction)

        extra_worlds_chunks: list[list] = []
        extra_mat_chunks: list[np.ndarray] = []
        total_batches = int(base_batches)
        cached_draws = 0
        fallback_draws = 0
        soft_stopped = False
        err_name = ""

        try:
            for _ in range(cfg.extra_rounds):
                soft_guard()
                chunk_worlds, used_cached = self._draw_cached_belief_worlds(rnd, seat, soft_guard)
                if used_cached:
                    cached_draws += 1
                else:
                    fallback_draws += 1
                chunk_mat, chunk_batches = self._score_matrix_on_worlds(
                    rnd, seat, contender_actions, chunk_worlds, soft_guard
                )
                soft_guard()
                extra_worlds_chunks.append(chunk_worlds)
                extra_mat_chunks.append(chunk_mat)
                total_batches += chunk_batches
        except (_RefinementSoftExpired, _LeadConfirmLeafCut):
            soft_stopped = True
        except PVSearchBudgetExceeded:
            raise
        except Exception as exc:
            err_name = type(exc).__name__
            if cfg.fail_closed:
                raise
        finally:
            if hasattr(self, "_leaf_greedy"):
                self._leaf_greedy = kept_lg
            if hasattr(self, "_leaf_greedy_pruned"):
                self._leaf_greedy_pruned = kept_pruned

        if extra_mat_chunks:
            all_extra_worlds = [w for chunk in extra_worlds_chunks for w in chunk]
            extra_mat = np.concatenate(extra_mat_chunks, axis=0)
            means = combine_contender_means(base_mat, extra_mat, sel.contenders)
            refined_winner = int(np.argmax(means))
            extra_worlds_count = len(all_extra_worlds)
            extra_evals = int(extra_mat.size)
            self._ref_fresh_cache = {
                "rnd": rnd,
                "seat": int(seat),
                "worlds": all_extra_worlds,
                "scores_by_key": {
                    _action_key(actions[arm]): extra_mat[:, pos].copy()
                    for pos, arm in enumerate(sel.contenders)
                },
            }
        else:
            means = base_means
            refined_winner = sel.leader
            extra_worlds_count = 0
            extra_evals = 0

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
            "refinement_cached_draws": cached_draws,
            "refinement_fallback_draws": fallback_draws,
            "refinement_soft_stopped": soft_stopped,
            "refinement_error": err_name,
        }
        return means, total_batches

    def _lead_confirm_decision(
        self, rnd, seat, actions, preferences, chosen, worlds, started,
        check_budget, winner, played, single_fast,
    ):
        """Cached-proposal held-out lead confirmation reusing Arm 1's fresh worlds."""
        cfg = self.refinement_config
        if cfg.lead_confirm_k <= 0:
            return super()._lead_confirm_decision(
                rnd, seat, actions, preferences, chosen, worlds, started,
                check_budget, winner, played, single_fast,
            )

        t0 = time.perf_counter()
        state = {
            "lead_confirm_status": None,
            "lead_confirm_pool": 0,
            "lead_confirm_screen_worlds": 0,
            "lead_confirm_challengers": [],
            "lead_confirm_screen_margins": [],
            "lead_confirm_worlds": 0,
            "lead_confirm_deltas": [],
            "lead_confirm_ses": [],
            "lead_confirm_applied": False,
            "lead_confirm_to": None,
            "lead_confirm_seconds": 0.0,
            "lead_confirm_reused_worlds": 0,
            "lead_confirm_cached_draws": 0,
        }
        self._lead_confirm = state

        def finish(status, index=None):
            state.update(
                lead_confirm_status=status,
                lead_confirm_applied=index is not None,
                lead_confirm_to=None if index is None else list(actions[index]),
                lead_confirm_seconds=time.perf_counter() - t0,
            )
            return index

        admitted = [actions[i] for i in chosen]
        if single_fast:
            return finish("single_candidate")
        if getattr(self, "exact_lead_endgame", False) and self._exact_lead_gate(rnd, admitted) is None:
            return finish("exact")
        if sorted(played) != sorted(admitted[winner]):
            return finish("override")
        budget = getattr(self, "serving_budget_seconds", None)
        if budget is not None and time.perf_counter() - started >= cfg.start_fraction * budget:
            return finish("skipped_budget")

        taken = set(chosen)
        ranked = sorted(range(len(actions)), key=lambda i: (-float(preferences[i]), i))
        pool = [i for i in ranked if i not in taken and np.isfinite(preferences[i])]
        k_used = int(self._adaptive["k_used"]) if getattr(self, "_adaptive", None) else len(chosen)
        pool = pool[:max(0, cfg.lead_confirm_k - k_used)]
        state["lead_confirm_pool"] = len(pool)
        if not pool:
            return finish("no_pool")

        stage = OptionalStage(
            self,
            LEAD_CONFIRM_RULE_STATE,
            hard_check=check_budget,
            budget_errors=PVSearchBudgetExceeded,
            soft_deadline=(started + cfg.lead_confirm_soft_fraction * budget if budget is not None else None),
            clock=time.perf_counter,
            soft_error=_AdaptiveWorldsExpired,
            final_check=check_budget,
            abandon_on=Exception,
            restore_always=("_last_sampling",),
        )
        kept = (getattr(self, "_leaf_greedy", None), getattr(self, "_leaf_greedy_pruned", frozenset()))
        served = admitted[winner]
        served_key = _action_key(served)
        confirmed = None
        extra_evals_lc = 0
        cached_draws_lc = 0
        fallback_draws_lc = 0
        reused_worlds = 0

        try:
            with stage:
                guard = stage.guard
                screen = list(worlds[:min(cfg.lead_screen_worlds, len(worlds))])
                state["lead_confirm_screen_worlds"] = len(screen)
                screen_mat, _ = self._score_matrix_on_worlds(
                    rnd, seat, [served] + [actions[i] for i in pool], screen, guard
                )
                extra_evals_lc += int(screen_mat.size)
                margins = screen_mat[:, 1:].mean(axis=0) - screen_mat[:, 0].mean()
                order = sorted(range(len(pool)), key=lambda j: (-float(margins[j]), j))
                picks = [j for j in order if float(margins[j]) > 0.0][:cfg.lead_max_challengers]
                if getattr(self, "doomed_throw_reselect", False):
                    picks = [
                        j for j in picks
                        if self._doomed_component(rnd, seat, actions[pool[j]], worlds, guard) is None
                    ]
                state.update(
                    lead_confirm_challengers=[list(actions[pool[j]]) for j in picks],
                    lead_confirm_screen_margins=[float(margins[j]) for j in picks],
                )
                if picks:
                    fresh_worlds: list = []
                    served_fresh_chunks: list[np.ndarray] = []
                    cache = self._ref_fresh_cache
                    if cache is not None and cache["rnd"] is rnd and cache["seat"] == int(seat):
                        fresh_worlds = list(cache["worlds"])
                        reused_worlds = len(fresh_worlds)
                        cached_served = cache["scores_by_key"].get(served_key)
                        if cached_served is not None and len(cached_served) == len(fresh_worlds):
                            served_fresh_chunks.append(cached_served)

                    min_fresh = cfg.lead_confirm_rounds * self.worlds
                    extra_needed_worlds: list = []
                    while len(fresh_worlds) + len(extra_needed_worlds) < min_fresh:
                        chunk_w, used_cached = self._draw_cached_belief_worlds(rnd, seat, guard)
                        if used_cached:
                            cached_draws_lc += 1
                        else:
                            fallback_draws_lc += 1
                        extra_needed_worlds.extend(chunk_w)

                    all_fresh = fresh_worlds + extra_needed_worlds
                    state["lead_confirm_worlds"] = len(all_fresh)
                    state["lead_confirm_reused_worlds"] = reused_worlds
                    state["lead_confirm_cached_draws"] = cached_draws_lc
                    chall_actions = [actions[pool[j]] for j in picks]

                    if served_fresh_chunks and not extra_needed_worlds:
                        # Reuse served scores from Arm 1 directly; score only challengers!
                        served_fresh = served_fresh_chunks[0]
                        chall_fresh, _ = self._score_matrix_on_worlds(
                            rnd, seat, chall_actions, all_fresh, guard
                        )
                        extra_evals_lc += int(chall_fresh.size)
                    elif served_fresh_chunks and extra_needed_worlds:
                        # Score served only on the newly added worlds; challengers on all_fresh.
                        served_add, _ = self._score_matrix_on_worlds(
                            rnd, seat, [served], extra_needed_worlds, guard
                        )
                        served_fresh = np.concatenate([served_fresh_chunks[0], served_add[:, 0]], axis=0)
                        chall_fresh, _ = self._score_matrix_on_worlds(
                            rnd, seat, chall_actions, all_fresh, guard
                        )
                        extra_evals_lc += int(served_add.size + chall_fresh.size)
                    else:
                        joint, _ = self._score_matrix_on_worlds(
                            rnd, seat, [served] + chall_actions, all_fresh, guard
                        )
                        extra_evals_lc += int(joint.size)
                        served_fresh = joint[:, 0]
                        chall_fresh = joint[:, 1:]

                    res = evaluate_heldout_challengers(
                        served_fresh,
                        chall_fresh,
                        z_threshold=cfg.lead_confirm_z,
                        margin=cfg.lead_confirm_margin,
                    )
                    state.update(
                        lead_confirm_deltas=list(res.deltas),
                        lead_confirm_ses=list(res.ses),
                    )
                    if res.winner_pos is not None:
                        confirmed = pool[picks[res.winner_pos]]
                stage.publish(changed=confirmed is not None)
        finally:
            if hasattr(self, "_leaf_greedy"):
                self._leaf_greedy = kept[0]
            if hasattr(self, "_leaf_greedy_pruned"):
                self._leaf_greedy_pruned = kept[1]

        if self._ref_fields is not None:
            self._ref_fields["refinement_extra_evals"] = (
                int(self._ref_fields.get("refinement_extra_evals", 0)) + extra_evals_lc
            )
            self._ref_fields["refinement_cached_draws"] = (
                int(self._ref_fields.get("refinement_cached_draws", 0)) + cached_draws_lc
            )
            self._ref_fields["refinement_fallback_draws"] = (
                int(self._ref_fields.get("refinement_fallback_draws", 0)) + fallback_draws_lc
            )
            self._ref_fields["lead_confirm_reused_worlds"] = reused_worlds
            self._ref_fields["lead_confirm_attempted"] = True
            self._ref_fields["lead_confirm_applied"] = confirmed is not None

        if stage.abandoned:
            reason = stage.reason
            if reason == "error" and stage.error == _LeadConfirmLeafCut.__name__:
                reason = "leaf_deadline"
            state.update(lead_confirm_abandon_reason=reason, lead_confirm_abandon_error=stage.error)
            if self._ref_fields is not None:
                self._ref_fields["refinement_soft_stopped"] = True
            return finish("abandoned")
        if confirmed is not None:
            return finish("applied", confirmed)
        return finish("rejected" if state["lead_confirm_challengers"] else "no_challenger")

    def _run_decide_play(self, inner_decide_play, rnd: Round, seat: int):
        """Play entrypoint preserving served ``PVSearchBot`` and ``unified_slots`` wrappers."""
        started = time.perf_counter()
        self._ref_started = started
        self._ref_proposal = None
        self._ref_proposal_rnd = None
        self._ref_proposal_seat = None
        self._ref_fresh_cache = None
        self._ref_fields = None
        if self._ref_latencies is None:
            self._ref_latencies = []

        try:
            action = inner_decide_play(rnd, seat)
        finally:
            elapsed = time.perf_counter() - started
            self._ref_latencies.append(elapsed)
            rec = getattr(self, "last_play_record", None)
            if rec is None:
                rec = getattr(self, "last_decision_record", None)
            is_fallback = isinstance(rec, dict) and rec.get("schema") == FALLBACK_SCHEMA
            fields = dict(self._ref_fields or {
                "refinement_applied": False,
                "refinement_skipped": "fallback" if is_fallback else "served-fast",
                "refinement_triggered": False,
                "refinement_contenders": 0,
                "refinement_extra_worlds": 0,
                "refinement_extra_evals": 0,
                "refinement_winner_changed": False,
                "refinement_cached_draws": 0,
                "refinement_fallback_draws": 0,
                "refinement_soft_stopped": False,
                "refinement_error": "",
            })
            fields["refinement_seconds"] = elapsed
            t = self._ensure_ref_totals()
            t["decisions"] += 1
            t["seconds"] += elapsed
            if is_fallback:
                t["fallbacks"] += 1
            if fields.get("refinement_applied"):
                t["applied"] += 1
            if fields.get("refinement_triggered"):
                t["triggered"] += 1
            if fields.get("refinement_winner_changed"):
                t["winner_changed"] += 1
            t["extra_worlds"] += int(fields.get("refinement_extra_worlds", 0))
            t["extra_evals"] += int(fields.get("refinement_extra_evals", 0))
            t["cached_proposal_draws"] += int(fields.get("refinement_cached_draws", 0))
            t["fallback_world_draws"] += int(fields.get("refinement_fallback_draws", 0))
            if fields.get("lead_confirm_attempted"):
                t["lead_confirm_attempted"] += 1
            if fields.get("lead_confirm_applied"):
                t["lead_confirm_applied"] += 1
            t["lead_confirm_reused_worlds"] += int(fields.get("lead_confirm_reused_worlds", 0))
            if fields.get("refinement_soft_stopped"):
                t["soft_stops"] += 1
            if fields.get("refinement_error"):
                t["errors"] += 1
            if isinstance(rec, dict):
                rec["adaptive_refinement"] = fields
            self._ref_started = None
            self._ref_proposal = None
            self._ref_proposal_rnd = None
            self._ref_proposal_seat = None
            self._ref_fresh_cache = None
        return action

    def decide_play(self, rnd: Round, seat: int):
        if self._ref_started is not None:
            return super().decide_play(rnd, seat)
        return self._run_decide_play(super().decide_play, rnd, seat)


_WRAPPED_CLASSES: dict[type, type] = {}


def wrap_with_adaptive_refinement(
    bot: PVSearchBot,
    config: AdaptiveRefinementConfig | None = None,
) -> PVSearchBot:
    """Return a deep-copied clone of served ``bot`` composed with ``AdaptiveRefinementMixin``.

    Preserves instance-bound methods installed by ``unified_slots`` (such as
    ``decide_play``, ``_belief_worlds``, ``scores``, and ``_search``) so the
    shared trunk forward and fast unified readout stay active.
    """
    cfg = config or AdaptiveRefinementConfig()
    wrapped = copy.deepcopy(bot)
    base_cls = type(bot)
    if not issubclass(base_cls, AdaptiveRefinementMixin):
        sub_cls = _WRAPPED_CLASSES.get(base_cls)
        if sub_cls is None:
            sub_cls = type(
                f"AdaptiveRefinement{base_cls.__name__}",
                (AdaptiveRefinementMixin, base_cls),
                {},
            )
            _WRAPPED_CLASSES[base_cls] = sub_cls
        wrapped.__class__ = sub_cls
    # If unified_slots bound an instance decide_play, wrap it instead of being shadowed by it.
    inst_decide = wrapped.__dict__.get("decide_play")
    if inst_decide is not None and not getattr(inst_decide, "_adaptive_refinement_wrapped", False):
        def _wrapped_decide_play(self, rnd, seat, _inner=inst_decide):
            return self._run_decide_play(_inner, rnd, seat)

        _wrapped_decide_play._adaptive_refinement_wrapped = True
        wrapped.decide_play = types.MethodType(_wrapped_decide_play, wrapped)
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
    wrapped._ref_fresh_cache = None
    return wrapped
