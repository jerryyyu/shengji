"""S62 step 1: scaling check (W64/W128/W256) and the width-that-fits model.

Stage groups (exclusive timer time, analyze_s62.category):
  per-row   scales with worlds x admitted candidates: value encode, value net, leaf finish,
            leaf clone, select-stage leaves
  per-world scales with worlds: belief (featurize, draw, net), world construction,
            prior featurize, prior net
  fixed     admission/anchor/legal, select own, python overhead
  exact     every exact-stage path (held at its measured time: "keep the exact stage intact")
"""
from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from analyze_s62 import category, q  # noqa: E402

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).parent / "out")
TOP3 = ("value: afterstate encode", "policy prior: root featurize", "belief: featurize + draw")
SPEEDUP = 5.0
BUDGET = 3.0
EXACT_SOFT = 0.8 * BUDGET          # exact lead / follow soft deadline (started + 0.8 budget)
EXACT_LEAD_START = 0.5 * BUDGET    # exact lead starts only before 0.5 budget


def group(cat: str) -> str:
    if cat.startswith("exact:"):
        return "exact"
    if cat.startswith(("value:", "leaf:", "select: leaf", "select: value")):
        return "row"
    if cat.startswith(("belief", "world construction", "policy prior")):
        return "world"
    return "fixed"


def split(d, speed=None):
    g = {"row": 0.0, "world": 0.0, "fixed": 0.0, "exact": 0.0}
    for path, t in d["excl"].items():
        c = category(path)
        if speed and c in speed:
            t = t / SPEEDUP
        g[group(c)] += t
    return g


def load(mode):
    p = OUT / mode / "decisions.jsonl"
    return [json.loads(l) for l in open(p)] if p.exists() else []


def scaling():
    res = {}
    for mode, w in (("timers", 64), ("timers_w128", 128), ("timers_w256", 256)):
        decs = load(mode)
        if not decs:
            continue
        for b in ("gt8", "le7"):
            rows = [d for d in decs if d["bucket"] == b]
            gs = [split(d) for d in rows]
            res.setdefault(b, {})[w] = {
                "n": len(rows),
                **{k + "_ms": 1e3 * statistics.fmean(g[k] for g in gs) for k in gs[0]},
                "wall_mean_ms": 1e3 * statistics.fmean(d["wall"] for d in rows),
                "wall_p95_ms": 1e3 * q([d["wall"] for d in rows], .95),
                "wall_p99_ms": 1e3 * q([d["wall"] for d in rows], .99),
                "wall_max_ms": 1e3 * max(d["wall"] for d in rows),
                "exact_follow_abandoned": sum(bool(d.get("exact_follow_abandoned")) for d in rows),
                "exact_lead_not_complete": sum(
                    d.get("exact_lead_status") not in (None, "complete", "ineligible",
                                                       "single_candidate") for d in rows),
            }
    return res


def iso_latency(decs, speed):
    """Width multiplier m (on worlds, i.e. worlds and rows both scale; K fixed) and m_K (rows
    only) such that the mean non-exact time after the speed-up equals today's."""
    out = {}
    for b in ("gt8", "eq8", "le7", "all"):
        rows = [d for d in decs if b == "all" or d["bucket"] == b]
        base = [split(d) for d in rows]
        fast = [split(d, speed) for d in rows]
        T0 = sum(g["row"] + g["world"] + g["fixed"] for g in base)
        F = sum(g["fixed"] for g in fast)
        Pw = sum(g["world"] for g in fast)
        Pr = sum(g["row"] for g in fast)
        out[b] = {"today_nonexact_ms": 1e3 * T0 / len(rows),
                  "after_speedup_ms": 1e3 * (F + Pw + Pr) / len(rows),
                  "m_worlds": (T0 - F) / (Pw + Pr), "m_K": (T0 - F - Pw) / Pr}
    return out


def budget_fill(decs, speed, host, quantile):
    """Largest worlds multiplier m such that, on a host `host` times slower than this Mini, the
    `quantile` decision still meets: non-exact + exact(held) <= 0.8 budget for exact decisions
    (and non-exact <= 0.5 budget for exact leads), total <= budget otherwise."""
    def ok(m):
        slack = []
        for d in decs:
            g = split(d, speed)
            ne = host * (g["fixed"] + m * (g["world"] + g["row"]))
            ex = host * g["exact"]
            if g["exact"] > 0:
                lim = EXACT_SOFT - ex
                if d.get("exact_lead_status") == "complete":
                    lim = min(lim, EXACT_LEAD_START)
            else:
                lim = BUDGET
            slack.append(ne / lim if lim > 0 else float("inf"))
        return q(slack, quantile) <= 1.0
    lo, hi = 0.0, 1000.0
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if ok(mid) else (lo, mid)
    return lo


def main():
    decs = load("timers")
    res = {"scaling": scaling(), "top3": TOP3, "speedup": SPEEDUP}
    res["iso_latency_today"] = iso_latency(decs, None)
    res["iso_latency_top3x5"] = iso_latency(decs, set(TOP3))
    res["iso_latency_top3x5_plus_leaf"] = iso_latency(
        decs, set(TOP3) | {"leaf: trick finish", "leaf: clone + play"})
    # host factors: duel host under workers (s60dW R46 p50 0.1089 s) and the v93lat perf core
    # (R46 p95 0.187 s), each against this Mini's matching R46 statistic
    mini_p50 = q([d["wall"] for d in decs], .5)
    mini_p95 = q([d["wall"] for d in decs], .95)
    hosts = {"mini": 1.0, "duel_host_s60dW": 0.1089 / mini_p50, "perf_core_v93lat": 0.187 / mini_p95}
    res["host_factors"] = hosts
    res["budget_fill"] = {
        h: {f"q{qq}": {"today": budget_fill(decs, None, f, qq),
                       "top3x5": budget_fill(decs, set(TOP3), f, qq)}
            for qq in (0.99, 1.0)} for h, f in hosts.items()}
    (OUT.parent / "width_model.json").write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
