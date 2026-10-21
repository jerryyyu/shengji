"""Tables for S62 step 1 from profile_s62.py output (timers, plain, cprofile, sample)."""
from __future__ import annotations

import collections
import json
import pstats
import statistics
import sys
from pathlib import Path

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).parent / "out")
BUCKETS = ("gt8", "eq8", "le7")


def load(mode):
    return [json.loads(l) for l in open(OUT / mode / "decisions.jsonl")]


def q(xs, p):
    xs = sorted(xs)
    if not xs:
        return float("nan")
    k = (len(xs) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def category(path: str) -> str:
    parts = path.split("/")
    last = parts[-1]
    ctx = "exact" if any(p in ("exact_lead", "exact_follow") for p in parts[:-1]) else \
          "select" if "select" in parts[:-1] or "doomed_throw" in parts[:-1] else \
          "admission" if "admission" in parts[:-1] else "main"
    if last == "belief_net":
        return "belief: S17 net forward"
    if last in ("belief_prep", "belief_refill", "belief_draw"):
        return "belief: featurize + draw"
    if last == "worlds":
        return "world construction (history-legal draw, memory, checks)"
    if last in ("prior_net", "prior_mlp"):
        return "policy prior: net forward"
    if last == "prior":
        return "policy prior: root featurize"
    if last in ("anchor", "legal", "admission"):
        return "admission: heuristic anchor + legal + ballot"
    if last in ("leaf", "leaf_finish"):
        tail = "trick finish" if last == "leaf_finish" else "clone + play"
        if ctx == "exact":
            return f"exact: leaf {tail}"
        if ctx == "select":
            return f"select: leaf {tail}"
        return f"leaf: {tail}"
    if last == "value_score":
        return ("exact: " if ctx == "exact" else "select: " if ctx == "select" else "") + \
            "value: afterstate encode"
    if last == "value_net":
        return ("exact: " if ctx == "exact" else "select: " if ctx == "select" else "") + \
            "value: net forward"
    if last in ("select", "doomed_throw"):
        return "select / tie-break / doomed-throw (own)"
    if last == "exact_solve":
        return "exact: compiled solver (solve_level)"
    if last == "exact_solve_py":
        return "exact: python solver"
    if last in ("exact_lead", "exact_root_means", "exact_follow", "exact_session_init",
                "exact_play_key"):
        return "exact: python driver (session, keys, roots)"
    return "python overhead (decide/search/value_pass own)"


def stage_table(decs):
    out = {}
    for b in BUCKETS:
        rows = [d for d in decs if d["bucket"] == b]
        if not rows:
            continue
        acc = collections.Counter()
        for d in rows:
            for path, t in d["excl"].items():
                acc[category(path)] += t
        total = sum(d["wall"] for d in rows)
        out[b] = {"n": len(rows), "mean_wall_ms": 1e3 * total / len(rows),
                  "stages": {k: {"mean_ms": 1e3 * v / len(rows), "share": v / total}
                             for k, v in acc.most_common()}}
    return out


def wall_stats(decs, key="wall"):
    out = {}
    for b in BUCKETS + ("all",):
        xs = [d[key] for d in decs if b == "all" or d["bucket"] == b]
        if xs:
            out[b] = {"n": len(xs), "mean": statistics.fmean(xs), "p50": q(xs, .5),
                      "p95": q(xs, .95), "p99": q(xs, .99), "max": max(xs)}
    return out


def value_batches(decs):
    out = {}
    for b in BUCKETS:
        rows = [d for d in decs if d["bucket"] == b]
        calls = [len(d.get("value_net_rows", [])) for d in rows]
        nrows = [sum(d.get("value_net_rows", [])) for d in rows]
        sizes = [s for d in rows for s in d.get("value_net_rows", [])]
        net_t = [sum(t for p, t in d["excl"].items() if p.endswith("value_net")) for d in rows]
        enc_t = [sum(t for p, t in d["excl"].items() if p.endswith("value_score")) for d in rows]
        out[b] = {"forward_calls_mean": statistics.fmean(calls), "rows_mean": statistics.fmean(nrows),
                  "batch_size_mean": statistics.fmean(sizes) if sizes else None,
                  "batch_size_hist": collections.Counter(sizes).most_common(6),
                  "net_us_per_row": 1e6 * sum(net_t) / max(1, sum(nrows)),
                  "encode_us_per_row": 1e6 * sum(enc_t) / max(1, sum(nrows)),
                  "admitted_mean": statistics.fmean(d["admitted"] for d in rows),
                  "single_candidate_share": sum(d["admitted"] <= 1 for d in rows) / len(rows)}
    return out


def kind_table(decs):
    """<=7 decisions split by which exact stage ran."""
    out = {}
    for d in decs:
        if d["bucket"] != "le7":
            continue
        if d.get("exact_lead_status") == "complete":
            k = "exact lead (complete)"
        elif d.get("exact_follow_attempted"):
            k = "exact follow"
        elif d["admitted"] <= 1:
            k = "single candidate"
        else:
            k = f"other ({d.get('exact_lead_status')})"
        out.setdefault(k, []).append(d)
    res = {}
    for k, rows in out.items():
        ex = [sum(t for p, t in d["excl"].items() if "exact" in category(p)) for d in rows]
        res[k] = {"n": len(rows), "mean_ms": 1e3 * statistics.fmean(d["wall"] for d in rows),
                  "p95_ms": 1e3 * q([d["wall"] for d in rows], .95),
                  "max_ms": 1e3 * max(d["wall"] for d in rows),
                  "exact_mean_ms": 1e3 * statistics.fmean(ex), "exact_max_ms": 1e3 * max(ex),
                  "exact_share": sum(ex) / sum(d["wall"] for d in rows)}
    return res


def cprofile_top(b, n=25):
    p = OUT / "cprofile" / f"cprofile_{b}.pstats"
    if not p.exists():
        return []
    st = pstats.Stats(str(p))
    total = st.total_tt
    rows = []
    for (fn, line, name), (cc, nc, tt, ct, callers) in st.stats.items():
        rows.append({"func": f"{Path(fn).name}:{line}:{name}", "ncalls": nc,
                     "tottime_s": tt, "cumtime_s": ct, "tot_share": tt / total})
    rows.sort(key=lambda r: -r["tottime_s"])
    return {"total_s": total, "top": rows[:n]}


def sample_top(n=25):
    s = json.loads((OUT / "sample" / "samples.json").read_text())
    return {b: {"n": s["n"].get(b, 0),
                "leaf": [(k, c / max(1, s["n"].get(b, 0))) for k, c in s["leaf"][b][:n]]}
            for b in BUCKETS}


def main():
    timers, plain = load("timers"), load("plain")
    res = {"stages": stage_table(timers), "wall_timers": wall_stats(timers),
           "wall_plain": wall_stats(plain), "value_batches": value_batches(timers),
           "le7_kinds": kind_table(timers),
           "cprofile": {b: cprofile_top(b) for b in BUCKETS}, "sample": sample_top()}
    snap = json.loads((OUT / "plain" / "rounds.json").read_text())["snapshot_seconds"]
    res["snapshot_deepcopy_ms"] = {"mean": 1e3 * statistics.fmean(snap), "p95": 1e3 * q(snap, .95)}
    rounds = json.loads((OUT / "plain" / "rounds.json").read_text())["rows"]
    walls = [w for r in rounds for w in r["play_wall"]]
    res["server_play_wall_plain"] = {"mean": statistics.fmean(walls), "p95": q(walls, .95),
                                     "max": max(walls)}
    (OUT.parent / "tables.json").write_text(json.dumps(res, indent=1))
    for b, t in res["stages"].items():
        print(f"\n== {b}: n={t['n']} mean wall {t['mean_wall_ms']:.1f} ms")
        for k, v in t["stages"].items():
            print(f"  {v['mean_ms']:8.2f} ms  {100 * v['share']:5.1f}%  {k}")
    print(json.dumps({k: res[k] for k in ("wall_timers", "wall_plain", "value_batches", "le7_kinds",
                                          "snapshot_deepcopy_ms", "server_play_wall_plain")},
                     indent=1))
    for b in BUCKETS:
        c = res["cprofile"][b]
        print(f"\n== cProfile tottime {b} (total {c['total_s']:.2f} s)")
        for r in c["top"][:20]:
            print(f"  {r['tottime_s']:7.3f} {100 * r['tot_share']:5.1f}% {r['ncalls']:8d}  {r['func']}")
        print(f"== sampled leaf frames {b} (n={res['sample'][b]['n']})")
        for k, s in res["sample"][b]["leaf"][:15]:
            print(f"  {100 * s:5.1f}%  {k}")


if __name__ == "__main__":
    main()
