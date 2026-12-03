"""Composable Paired-Ensemble Gumbel-PUCT bot wrapper for PVSearchBot / PVSearchBuryBot.

Composes cleanly with the served ``PVSearchBot`` and ``PVSearchBuryBot`` classes
without modifying any production file under ``server/shengji/``.  Every halving
stage scopes per-decision leaf caches to that exact decision and world slice,
and every depth-2 policy call encodes only the acting seat's own information
state (actor hand, public history, and kitty only if banker) via own-view
world sampling so hidden cards never leak into policy inputs.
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
from shengji.train.pv_search_policy import PVSearchBot, PVSearchBuryBot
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
    """Mixin replacing flat ``K x W`` evaluation with Paired-Ensemble Gumbel-PUCT.

    Place first in the MRO ahead of ``PVSearchBot`` or ``PVSearchBuryBot`` and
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

    def _record_gumbel_totals(self, fields: dict) -> None:
        if self._gumbel_totals is None:
            self._gumbel_totals = {
                "decisions": 0,
                "applied": 0,
                "depth2_applied": 0,
                "depth2_overrides": 0,
                "depth2_errors": 0,
                "halving_evals": 0,
                "depth2_evals": 0,
                "total_evals": 0,
                "policy_view_rows": 0,
                "seconds": 0.0,
            }
        t = self._gumbel_totals
        t["decisions"] += 1
        t["seconds"] += float(fields.get("gumbel_seconds", 0.0))
        if fields.get("gumbel_depth2_skipped", "").startswith("error:"):
            t["depth2_errors"] += 1
        if fields.get("gumbel_applied"):
            t["applied"] += 1
            t["depth2_applied"] += int(bool(fields.get("gumbel_depth2_applied")))
            t["depth2_overrides"] += int(bool(fields.get("gumbel_depth2_override")))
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
        only if banker), averaged over own-view sampled worlds.

        Two clones differing only in hidden opponent cards or non-banker kitty
        produce bit-identical input rows and bit-identical log-odds.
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
            if not worlds:
                raise RuntimeError(f"own-view world sampler returned no worlds for seat {seat}")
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
        """Shared legal candidates for ``seat`` valid across every world in the info-set.

        Uses only ``seat``'s own private information state to rank candidates.
        """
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

    def _depth2_gate(self):
        budget = getattr(self, "serving_budget_seconds", None)
        if budget is None or self._gumbel_started is None:
            return None
        stop_at = self._gumbel_started + self.gumbel_config.depth2_stop_fraction * budget

        def gate() -> None:
            if time.perf_counter() >= stop_at:
                raise _Depth2BudgetExceeded("gumbel-puct depth2 budget reached")

        return gate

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
        """Run Paired-Ensemble Gumbel-PUCT on ``rnd`` for ``seat``.

        Returns ``(action, telemetry)`` where ``telemetry`` reports halving and
        depth-2 evaluation counts separately alongside calibrated completed
        Q-values, improved policy targets, and info-set statistics.
        """
        cfg = self.gumbel_config
        started = time.perf_counter()
        self._gumbel_started = started
        self._gumbel_halving = None
        self._gumbel_depth2 = None
        self._gumbel_view_rows = 0
        self._gumbel_view_cache = {}
        self._reset_decision_caches()

        try:
            anchor = list(default_finisher().decide_play(rnd, seat))
            if hasattr(self, "_legal"):
                legal = self._legal(rnd, seat, [anchor])
            else:
                legal = enumerate_legal(rnd, seat, cap=self.cap, must_include=[anchor])
            actions = list(legal.actions)
            if len(actions) == 1:
                fields = {
                    "gumbel_applied": False,
                    "gumbel_skipped": "forced",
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

            def score_stage(subset_actions, world_slice):
                # Scope per-stage leaf caches strictly to this world_slice so
                # world_index=0..len(world_slice)-1 never collides with an earlier stage.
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
                    self._score_leaves(
                        rnd, seat, subset_actions, world_slice, check_budget, capture=mat
                    )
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
            infoset_max_group = 0
            depth2_evals = 0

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
                gate = self._depth2_gate()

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
                        follow_infoset=cfg.depth2_follow_infoset,
                        check_budget=gate,
                    )
                    if gate is not None:
                        gate()
                    self._gumbel_depth2 = d2
                    depth2_applied = True
                    infoset_groups = d2.infoset_groups
                    infoset_shared = d2.infoset_shared_decisions
                    infoset_max_group = d2.infoset_max_group_size
                    depth2_evals = d2.depth2_evaluations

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
                except Exception as exc:
                    if cfg.fail_closed:
                        raise
                    depth2_skipped = f"error:{type(exc).__name__}"

            fields = {
                "gumbel_applied": True,
                "gumbel_skipped": "",
                "gumbel_admitted": len(admitted),
                "gumbel_worlds_used": halving.worlds_used,
                "gumbel_halving_evals": halving.total_evaluations,
                "gumbel_depth2_evals": int(depth2_evals),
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
                "gumbel_infoset_max_group": int(infoset_max_group),
                "gumbel_seconds": time.perf_counter() - started,
            }
            self._gumbel_fields = fields
            self._record_gumbel_totals(fields)
            return list(admitted[winner_idx]), fields
        finally:
            self._reset_decision_caches()
            self._gumbel_view_cache = None

    def decide_play(self, rnd: Round, seat: int):
        """Play entrypoint compatible with ``PVSearchBot`` and duel harnesses."""
        action, fields = self.decide_play_gumbel(rnd, seat)
        self.last_decision_record = {"schema": "gumbel-puct-decision-v1", **fields}
        return action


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


def wrap_with_gumbel_puct(bot, gumbel_config: GumbelPUCTConfig | None = None):
    """Return a deep-copied clone of an existing ``PVSearchBot`` / ``PVSearchBuryBot``
    rebound to ``GumbelPUCTBot`` / ``GumbelPUCTBuryBot`` so the served package,
    evaluator, belief sampler, and bury policy are reused verbatim."""
    cloned = copy.deepcopy(bot)
    cloned.gumbel_config = gumbel_config or GumbelPUCTConfig()
    if isinstance(cloned, PVSearchBuryBot):
        cloned.__class__ = GumbelPUCTBuryBot
    elif isinstance(cloned, PVSearchBot):
        cloned.__class__ = GumbelPUCTBot
    else:
        raise TypeError(f"unsupported bot class for Gumbel-PUCT wrapping: {type(bot).__name__}")
    cloned._gumbel_rng = None
    cloned._gumbel_totals = None
    cloned._gumbel_view_cache = None
    return cloned
