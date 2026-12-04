"""Composable Fast-Declare wrapper for served BD (ubv + udv) PVSearchBot."""
from __future__ import annotations

from collections import Counter
import copy
import time
import types

import numpy as np

from shengji.train import declare_pass_worlds, value_declare as value_declare_model
from shengji.train.pv_search_policy import PVSearchBot

from .screen import (
    FastDeclareConfig,
    MidDealCacheEntry,
    combine_declare_means,
    round_cache_key,
    screen_declare_outcomes,
    should_skip_mid_deal_reeval,
)


def _options_key(options) -> tuple[tuple[str, ...], ...]:
    return tuple(sorted(tuple(sorted(opt)) for opt in options))


def _decl_key(declaration) -> tuple | None:
    if declaration is None:
        return None
    return (int(declaration["seat"]), tuple(sorted(declaration["cards"])))


def _new_cards_since(prev_hand: tuple[str, ...], cur_hand: list[str]) -> list[str]:
    delta = Counter(cur_hand) - Counter(prev_hand)
    out: list[str] = []
    for card, count in sorted(delta.items()):
        out.extend([card] * count)
    return out


class FastDeclareMixin:
    """Mixin adding two-stage W=16->W=64 declare screening and an approximate mid-deal gate."""

    fast_declare_config: FastDeclareConfig
    _fd_totals: dict | None = None
    _fd_cache: dict[int, MidDealCacheEntry] | None = None
    _fd_last_pruned: list[int] | None = None

    def _ensure_fd_totals(self) -> dict:
        if self._fd_totals is None:
            self._fd_totals = {
                "declare_calls": 0,
                "evaluated": 0,
                "event_skipped": 0,
                "early_stopped": 0,
                "stage2_runs": 0,
                "pruned_outcomes": 0,
                "worlds_scored": 0,
                "worlds_saved": 0,
                "leaves_scored": 0,
                "leaves_saved": 0,
                "unified_rows": 0,
                "unified_trunk_forwards": 0,
                "unified_errors": 0,
                "fallbacks": 0,
                "seconds": 0.0,
            }
        return self._fd_totals

    def _event_gate_skip(self, rnd, seat_i: int, heuristic) -> bool:
        cfg = self.fast_declare_config
        if not cfg.event_gate:
            return False
        cache = self._fd_cache
        if not cache:
            return False
        prev = cache.get(seat_i)
        rkey = round_cache_key(rnd)
        if prev is None or prev.round_key != rkey:
            return False
        heuristic_key = None if heuristic is None else tuple(sorted(heuristic))
        opts_key = _options_key(rnd.declare_options(seat_i))
        d_key = _decl_key(rnd.declaration)
        new_cards = _new_cards_since(prev.hand_snapshot, rnd.hands[seat_i])
        skip, _ = should_skip_mid_deal_reeval(
            prev,
            round_key=rkey,
            hand_size=len(rnd.hands[seat_i]),
            heuristic_key=heuristic_key,
            options_key=opts_key,
            declaration_key=d_key,
            new_cards=new_cards,
            trump_rank=str(rnd.trump_rank),
            refresh_every_cards=cfg.refresh_every_cards,
        )
        return skip

    def declare_gate(self, rnd, seat, final=False):
        heuristic, admitted = super().declare_gate(rnd, seat, final=final)
        if admitted and not final and self._event_gate_skip(rnd, int(seat), heuristic):
            return heuristic, False
        return heuristic, admitted

    def _score_declare_chunk(
        self,
        rnd,
        seat: int,
        candidates,
        world_indices: range,
        rng,
        *,
        leaf,
        buries,
        check_budget,
        pass_stats,
        progress,
    ) -> np.ndarray:
        """Sample ``len(world_indices)`` worlds from ``rng`` and return ``(W_chunk, len(candidates))``."""
        n_w = len(world_indices)
        n_c = len(candidates)
        mat = np.full((n_w, n_c), np.nan, dtype=np.float64)
        pending: list = []
        row_ids: list[int] = []
        col_ids: list[int] = []
        worlds_pending = 0

        def flush():
            nonlocal worlds_pending
            if not pending:
                return
            if check_budget is not None:
                check_budget()
            if leaf is not None:
                try:
                    leaf.play_first_tricks(pending)
                finally:
                    if progress is not None:
                        progress["leaf_first_trick_fallbacks"] = int(leaf.fallbacks)
            scores = np.asarray(self.evaluator.score(list(pending), seat), dtype=np.float64)
            if scores.shape != (len(pending),) or not np.isfinite(scores).all():
                raise ValueError("value evaluator requires one finite root-team score per position")
            for r_i, c_i, val in zip(row_ids, col_ids, scores, strict=True):
                mat[r_i, c_i] = float(val)
            if progress is not None:
                progress["worlds_completed"] += worlds_pending
            worlds_pending = 0
            pending.clear()
            row_ids.clear()
            col_ids.clear()
            if check_budget is not None:
                check_budget()

        for local_w in range(n_w):
            if check_budget is not None:
                check_budget()
            if self.value_declare_pass_worlds:
                hands, kitty = declare_pass_worlds.sample_pass_world(rnd, seat, rng, pass_stats)
            else:
                hands, kitty = value_declare_model.sample_declare_world(rnd, seat, rng)
            for col, option in enumerate(candidates):
                pending.append(
                    value_declare_model.declare_outcome_position(
                        rnd,
                        seat,
                        hands,
                        kitty,
                        option,
                        first_trick=leaf is None,
                        bury=None if buries is None else buries[col],
                    )
                )
                row_ids.append(local_w)
                col_ids.append(col)
            worlds_pending += 1
            if len(pending) >= self.batch_size:
                flush()
        flush()
        return mat

    def _value_declare_means(
        self, rnd, seat, candidates, check_budget=None, progress=None, worlds=None, buries=None
    ):
        """Two-stage W=16->W=64 paired screening using BD's exact world stream and evaluator."""
        cfg = self.fast_declare_config
        total_worlds = self.value_declare_worlds if worlds is None else worlds
        n_c = len(candidates)
        self._fd_last_pruned = []
        if total_worlds <= cfg.screen_worlds or n_c <= 1:
            means = super()._value_declare_means(
                rnd, seat, candidates, check_budget=check_budget, progress=progress,
                worlds=total_worlds, buries=buries,
            )
            t = self._ensure_fd_totals()
            t["worlds_scored"] += total_worlds
            t["leaves_scored"] += total_worlds * n_c
            return means

        rng = value_declare_model.decision_rng(self.seed, rnd, seat)
        pass_stats = None if progress is None else progress.get("pass_worlds")
        leaf = self._policy_first_trick(value_declare_model.default_finisher(), check_budget)

        # Stage 1: paired screen across all C outcomes on the first screen_worlds worlds.
        w1 = cfg.screen_worlds
        s1 = self._score_declare_chunk(
            rnd, seat, candidates, range(w1), rng,
            leaf=leaf, buries=buries, check_budget=check_budget,
            pass_stats=pass_stats, progress=progress,
        )
        screen = screen_declare_outcomes(
            s1,
            early_stop_z=cfg.early_stop_z,
            prune_z=cfg.prune_z,
            value_declare_margin=float(getattr(self, "value_declare_margin", 0.0)),
        )
        t = self._ensure_fd_totals()
        if screen.early_stopped:
            t["early_stopped"] += 1
            t["worlds_scored"] += w1
            t["worlds_saved"] += total_worlds - w1
            t["leaves_scored"] += w1 * n_c
            t["leaves_saved"] += (total_worlds - w1) * n_c
            return s1.mean(axis=0)

        # Stage 2: score only surviving outcomes on the remaining worlds from the SAME rng stream.
        w2 = total_worlds - w1
        surv = screen.survivors
        surv_set = set(surv)
        self._fd_last_pruned = [i for i in range(n_c) if i not in surv_set]
        surv_candidates = [candidates[i] for i in surv]
        surv_buries = None if buries is None else [buries[i] for i in surv]
        s2 = self._score_declare_chunk(
            rnd, seat, surv_candidates, range(w2), rng,
            leaf=leaf, buries=surv_buries, check_budget=check_budget,
            pass_stats=pass_stats, progress=progress,
        )
        t["stage2_runs"] += 1
        t["pruned_outcomes"] += n_c - len(surv)
        t["worlds_scored"] += total_worlds
        t["leaves_scored"] += w1 * n_c + w2 * len(surv)
        t["leaves_saved"] += w2 * (n_c - len(surv))
        return combine_declare_means(s1, s2, surv)

    def _run_fast_declare(self, inner_decide_declare, rnd, seat, final=False, *, check_budget=None):
        cfg = self.fast_declare_config
        t0 = time.perf_counter()
        t = self._ensure_fd_totals()
        t["declare_calls"] += 1

        if self._fd_cache is None:
            self._fd_cache = {}
        seat_i = int(seat)

        heuristic_key: tuple[str, ...] | None = None
        if cfg.event_gate and not final and getattr(self, "value_declare", False):
            heuristic, base_admitted = super().declare_gate(rnd, seat_i, final=False)
            heuristic_key = None if heuristic is None else tuple(sorted(heuristic))
            if base_admitted and self._event_gate_skip(rnd, seat_i, heuristic):
                t["event_skipped"] += 1
                t["seconds"] += time.perf_counter() - t0
                self.last_declare_record = None
                return None

        self._fd_last_pruned = []
        leaves_before = int(t["leaves_scored"])
        if check_budget is None:
            result = inner_decide_declare(rnd, seat, final)
        else:
            result = inner_decide_declare(rnd, seat, final, check_budget=check_budget)

        elapsed = time.perf_counter() - t0
        t["seconds"] += elapsed
        rec = getattr(self, "last_declare_record", None)
        if isinstance(rec, dict):
            t["evaluated"] += 1
            if self._fd_last_pruned:
                # Mark pruned indices whose outcome_means entry holds a synthetic floor clamp.
                rec["fast_declare_pruned"] = list(self._fd_last_pruned)
            if not rec.get("evaluated", True):
                t["fallbacks"] += 1
            else:
                call_leaves = int(t["leaves_scored"]) - leaves_before
                uv = rec.get("unified_value")
                if "declare" in (getattr(self, "unified_sites", ()) or ()):
                    if (
                        not isinstance(uv, dict)
                        or uv.get("error") is not None
                        or int(uv.get("rows", -1)) != call_leaves
                    ):
                        t["unified_errors"] += 1
                    else:
                        t["unified_rows"] += int(uv["rows"])
                        t["unified_trunk_forwards"] += int(uv.get("trunk_forwards", 0))
                if not final and cfg.event_gate:
                    self._fd_cache[seat_i] = MidDealCacheEntry(
                        round_key=round_cache_key(rnd),
                        hand_size=len(rnd.hands[seat_i]),
                        heuristic_key=heuristic_key,
                        options_key=_options_key(rnd.declare_options(seat_i)),
                        declaration_key=_decl_key(rnd.declaration),
                        hand_snapshot=tuple(sorted(rnd.hands[seat_i])),
                        played=None if result is None else tuple(sorted(result)),
                    )
        return result

    def decide_declare(self, rnd, seat, final=False, *, check_budget=None):
        if getattr(self, "_fd_in_decide", False):
            if check_budget is None:
                return super().decide_declare(rnd, seat, final)
            return super().decide_declare(rnd, seat, final, check_budget=check_budget)
        self._fd_in_decide = True
        try:
            return self._run_fast_declare(super().decide_declare, rnd, seat, final, check_budget=check_budget)
        finally:
            self._fd_in_decide = False


_WRAPPED_CLASSES: dict[type, type] = {}


def _make_site_declare_wrapper(inner_func):
    """Build a deepcopy-safe method wrapper around an unbound site-values ``decide_declare``."""
    def _wrapped_decide_declare(self, rnd, seat, final=False, *, check_budget=None, _inner_fn=inner_func):
        self._fd_in_decide = True
        try:
            def _call_inner(r, s, f=False, **kw):
                return _inner_fn(self, r, s, f, **kw)

            return self._run_fast_declare(_call_inner, rnd, seat, final, check_budget=check_budget)
        finally:
            self._fd_in_decide = False

    _wrapped_decide_declare._fast_declare_wrapped = True
    return _wrapped_decide_declare


def wrap_with_fast_declare(
    bot: PVSearchBot,
    config: FastDeclareConfig | None = None,
) -> PVSearchBot:
    """Return a deep-copied clone of served ``bot`` composed with ``FastDeclareMixin``."""
    cfg = config or FastDeclareConfig()
    wrapped = copy.deepcopy(bot)
    base_cls = type(bot)
    if not issubclass(base_cls, FastDeclareMixin):
        sub_cls = _WRAPPED_CLASSES.get(base_cls)
        if sub_cls is None:
            sub_cls = type(
                f"FastDeclare{base_cls.__name__}",
                (FastDeclareMixin, base_cls),
                {},
            )
            _WRAPPED_CLASSES[base_cls] = sub_cls
        wrapped.__class__ = sub_cls
    # Preserve unified_slots's instance-bound decide_declare via its UNBOUND function so
    # subsequent copy.deepcopy(wrapped) calls rebind self cleanly to each copy.
    inst_declare = wrapped.__dict__.get("decide_declare")
    if inst_declare is not None and not getattr(inst_declare, "_fast_declare_wrapped", False):
        inner_func = inst_declare.__func__ if isinstance(inst_declare, types.MethodType) else inst_declare
        wrapped.decide_declare = types.MethodType(_make_site_declare_wrapper(inner_func), wrapped)
    wrapped.fast_declare_config = cfg
    wrapped._fd_totals = None
    wrapped._fd_cache = None
    wrapped._fd_last_pruned = None
    return wrapped
