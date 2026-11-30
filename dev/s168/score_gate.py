"""Offline paired belief metrics for replayed, held-out play positions."""
import numpy as np

from shengji.ai.belief_numpy import belief_memory, decision_inputs
from shengji.ai.memory import Memory
from shengji.train.belief_eval import copy_terms, deal_bootstrap
from shengji.train.belief_labels import belief_labels
from shengji.train.pv_soft_oracle import agreement, hidden_layout


class NoHiddenCopies(ValueError):
    """The position contributes no hidden-copy targets to the paired gate."""


def score_position(rnd, seat, refusals, baseline, r55, refreshed):
    """Use a history-aware non-belief control and both served belief arms on one replay."""
    bots = (baseline, r55, refreshed)
    if ([bot.belief_worlds for bot in bots] != [False, True, True]
            or not all(bot.world_history_legal for bot in bots)
            or len({bot.worlds for bot in bots}) != 1 or baseline.worlds < 1):
        raise ValueError("paired comparison needs matching world counts and the three history-aware arms")
    mem = Memory(rnd, seat, own_kitty=baseline.sampler.BANKER_KITTY)
    layout = hidden_layout(baseline.sampler, rnd, seat, mem, rnd.hands, rnd.buried)
    mem = belief_memory(rnd, seat, refusals, declarations=r55.belief_declarations)
    if r55.belief_declarations != refreshed.belief_declarations:
        raise ValueError("belief arms disagree on declaration memory")
    inp = decision_inputs(rnd, seat, refusals, mem=mem)
    labels = belief_labels(rnd, seat, mem).astype(int) - inp["K"]
    if np.any(labels < 0) or not np.array_equal(labels.sum(axis=1), inp["n_c"]):
        raise ValueError("hidden-copy labels disagree with serving inputs")
    if not labels.sum():
        raise NoHiddenCopies("position has no hidden-copy targets")
    if not layout.hidden:
        raise ValueError("non-belief sampler and belief arms disagree on zero hidden copies")
    losses = []
    for bot in (r55, refreshed):
        prob = bot.belief_model.marginals(inp)
        if (prob.shape != labels.shape or not np.isfinite(prob).all() or np.any(prob < 0)
                or not np.allclose(prob.sum(axis=1)[inp["n_c"] > 0], 1, atol=1e-5)):
            raise ValueError("invalid served probabilities")
        losses.append(float(copy_terms(prob[None], labels[None])["all_ll"][0]))
    accuracy = []
    for bot in bots:
        worlds, _ = bot._worlds(rnd, seat)
        if (len(worlds) != bot.worlds or bot._last_sampling.get("belief_fallback")
                or bot._last_sampling.get("history_fill_worlds")):
            raise ValueError("incomplete or fallback draw")
        accuracy.append(sum(agreement(layout, hands, kitty)[0] for hands, kitty in worlds)
                        / (len(worlds) * layout.hidden))
    return (int(labels.sum()), *losses, *accuracy)


def summarize(deal_ids, points):
    """Both mirrors and every decision for a deal travel together in the bootstrap."""
    rows = np.asarray(points, dtype=float)
    if (rows.shape != (len(deal_ids), 6) or len(set(deal_ids)) < 2
            or not np.isfinite(rows).all()):
        raise ValueError("need finite paired rows from at least two deals")
    copies, control_ll, candidate_ll, baseline, control, candidate = rows.T
    if (np.any(copies <= 0) or np.any(control_ll < 0) or control_ll.sum() == 0 or np.any(candidate_ll < 0)
            or np.any((rows[:, 3:] < 0) | (rows[:, 3:] > 1)) or baseline.mean() >= 1):
        raise ValueError("invalid loss or agreement denominator")
    improvement = 1 - candidate_ll.sum() / control_ll.sum()
    try:
        with np.errstate(divide="raise", invalid="raise"):
            ci, = deal_bootstrap(np.asarray(deal_ids), [candidate_ll], control_ll, seed=168)
    except FloatingPointError as exc:
        raise ValueError("relative loss improvement is undefined in a deal bootstrap resample") from exc
    delta_q = (candidate.mean() - control.mean()) / (1 - baseline.mean())
    return dict(r55_loss_per_copy=control_ll.sum() / copies.sum(),
                refreshed_loss_per_copy=candidate_ll.sum() / copies.sum(),
                improvement=improvement, ci95=ci, delta_q_eff=delta_q,
                clears_metric_bars=bool(improvement >= .01 and ci[0] > 0 and delta_q >= .008))
