"""S62 step 1: where does a release-46 served play decision spend its time?

Measurement only.  Builds the served bot from fly.toml exactly as the deploy
smoke does (`cwv_serving_smoke.build_production_bot`: pv_env_recipe ->
registry.register_pv_search_policies -> make_bot(SHENGJI_BOT)), then plays full
first rounds through the server path (`smoke_release45_bury._one_round`:
declarations via `_bot_declares`, bury and every play via `_paced_bot_step` ->
`_commit_bot_turn`).  Nothing in the served source is edited; this driver only
wraps functions in its own process.

Modes (one per process; run them separately so instrumentation does not stack):
  timers   -- exclusive wall time per stage, by call path, per play decision
              (thread-local stack of wrapped functions; innermost wrapper owns time)
  cprofile -- cProfile of each play decision's worker-thread compute, pooled by bucket
  sample   -- in-process stack sampler on the worker thread (sys._current_frames),
              no wrappers; an independent check on the timer breakdown

    cd server && SHENGJI_FAST=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 \
      python ../fl-pilot/s62/profile_s62.py --mode timers --rounds 4 --first-seed 6200 \
        --out ../fl-pilot/s62/out/timers
"""
from __future__ import annotations

import argparse
import asyncio
import collections
import cProfile
import json
import marshal
import os
import pstats
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SERVER = HERE.parent.parent / "server"
sys.path.insert(0, str(SERVER))
PKG = Path.home() / "Projects/shengji-wt/pkg"
MAPS = {
    "/data/models/smv3out-491ee4bf.npz": str(PKG / "smv3out-491ee4bf.npz"),
    "/data/models/js-m1-0d17fd03.npz": str(PKG / "js-m1-0d17fd03.npz"),
    "/data/models/s17long-e2-763b5e05.npz": str(PKG / "s17long-e2-763b5e05.npz"),
}
R46 = ("pv-search-491ee4bf-w64-k8-div-rc-whl-whd-bw-tb-ele-la-dtr-vd-vdef-ed7-xf7-"
       "xfcompactlevel-r73993d62-bury-hybrid-bwv-cf77a93949b0")

TL = threading.local()
DECISIONS: list[dict] = []
SNAPSHOT_SECONDS: list[float] = []


def bucket_of(max_cards: int) -> str:
    return "le7" if max_cards <= 7 else ("eq8" if max_cards == 8 else "gt8")


# ------------------------------------------------------------------ timers mode

def _wrap(owner, attr, label, *, parent=None, on_call=None):
    orig = owner.__dict__[attr] if isinstance(owner, type) else getattr(owner, attr)
    if isinstance(orig, (staticmethod, classmethod)):
        raise TypeError(f"{owner}.{attr} is a {type(orig).__name__}")

    def wrapper(*args, **kwargs):
        st = getattr(TL, "stack", None)
        if st is None or (parent is not None and st[-1][0] != parent):
            return orig(*args, **kwargs)
        frame = [label, time.perf_counter(), 0.0]
        st.append(frame)
        try:
            out = orig(*args, **kwargs)
            if on_call is not None:
                on_call(TL.rec, args, kwargs, out)
            return out
        finally:
            st.pop()
            elapsed = time.perf_counter() - frame[1]
            path = "/".join(f[0] for f in st) + "/" + label
            rec = TL.rec
            rec["excl"][path] = rec["excl"].get(path, 0.0) + elapsed - frame[2]
            rec["calls"][path] = rec["calls"].get(path, 0) + 1
            st[-1][2] += elapsed

    wrapper.__wrapped__ = orig
    setattr(owner, attr, wrapper)


def _note_value_batch(rec, args, kwargs, out):
    rec.setdefault("value_net_rows", []).append(int(len(args[1])))


def _note_prior_batch(rec, args, kwargs, out):
    rec.setdefault("prior_net_rows", []).append(int(len(args[1])))


def install_timers():
    from shengji.ai import belief_numpy, cwv_numpy, cwv_policy, endgame, endgame_compact
    from shengji.ai.heuristic import HeuristicBot
    from shengji.train import pv_exact_deep, pv_exact_follow, pv_search_policy, policy_value_search
    P = pv_search_policy.PVSearchBot
    V = policy_value_search.PolicyValueBot
    _wrap(P, "decide_play", "decide")
    _wrap(HeuristicBot, "decide_play", "anchor", parent="decide")
    _wrap(P, "_legal", "legal")
    _wrap(P, "_worlds", "worlds")
    _wrap(belief_numpy.BeliefProposal, "__init__", "belief_prep")
    _wrap(belief_numpy.BeliefProposal, "_refill", "belief_refill")
    _wrap(belief_numpy.BeliefProposal, "__call__", "belief_draw")
    _wrap(belief_numpy.BeliefNumpy, "encode_history", "belief_net")
    _wrap(belief_numpy.BeliefNumpy, "logits", "belief_net")
    _wrap(P, "scores", "prior")
    _wrap(pv_search_policy.NumpyPriorPredict, "__call__", "prior_net")
    _wrap(P, "_admission", "admission")
    _wrap(P, "_value_means", "value_pass")
    _wrap(V, "_leaf", "leaf")
    _wrap(cwv_policy, "finish_current_trick", "leaf_finish")
    _wrap(cwv_policy.CompleteWorldEvaluator, "score_many", "value_score")
    _wrap(cwv_numpy.CWVNumpyMLP, "probabilities", "value_net", on_call=_note_value_batch)
    _wrap(cwv_numpy.CWVNumpyMLP, "policy_log_odds", "prior_mlp", on_call=_note_prior_batch)
    _wrap(V, "_select", "select")
    _wrap(V, "_swap_doomed_throw", "doomed_throw")
    _wrap(P, "_exact_lead_decision", "exact_lead")
    _wrap(pv_exact_deep, "exact_root_means", "exact_root_means")
    _wrap(pv_exact_follow, "rerank_follow", "exact_follow")
    _wrap(endgame_compact.CompactWorldSession, "__init__", "exact_session_init")
    _wrap(endgame_compact.CompactWorldSession, "solve_level", "exact_solve")
    _wrap(endgame_compact.CompactWorldSession, "solve", "exact_solve")
    _wrap(endgame_compact.CompactWorldSession, "play_key", "exact_play_key")
    _wrap(endgame.ExactWorldSession, "solve", "exact_solve_py")


# ------------------------------------------------------------------ sample mode

class Sampler(threading.Thread):
    def __init__(self, interval):
        super().__init__(daemon=True)
        self.interval = interval
        self.target = None          # (thread ident, bucket) while a play decision runs
        self.leaf = {b: collections.Counter() for b in ("gt8", "eq8", "le7")}
        self.stack = {b: collections.Counter() for b in ("gt8", "eq8", "le7")}
        self.n = collections.Counter()
        self.stop = False

    def run(self):
        while not self.stop:
            time.sleep(self.interval)
            tgt = self.target
            if tgt is None:
                continue
            frame = sys._current_frames().get(tgt[0])
            if frame is None:
                continue
            names = []
            f = frame
            while f is not None:
                c = f.f_code
                names.append(f"{Path(c.co_filename).name}:{c.co_name}")
                f = f.f_back
            b = tgt[1]
            self.n[b] += 1
            self.leaf[b][names[0]] += 1
            for name in set(names):
                self.stack[b][name] += 1


# ------------------------------------------------------------------ driver

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=("timers", "cprofile", "sample", "plain"), required=True)
    ap.add_argument("--rounds", type=int, default=4)
    ap.add_argument("--first-seed", type=int, default=6200)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--interval", type=float, default=0.001)
    ap.add_argument("--worlds", type=int, default=None,
                    help="DEV scaling check only: override SHENGJI_PV_WORLDS (not the served recipe)")
    args = ap.parse_args()
    assert os.environ.get("SHENGJI_FAST") == "1", "run with SHENGJI_FAST=1"
    args.out.mkdir(parents=True, exist_ok=False)

    sys.path.insert(0, str(SERVER / "scripts"))
    from scripts.cwv_serving_smoke import build_production_bot, env_from_fly_toml
    from scripts import smoke_release45_bury as smoke
    env = env_from_fly_toml(str(SERVER.parent / "fly.toml"), MAPS)
    assert env["SHENGJI_BOT"] == R46, env["SHENGJI_BOT"]
    from shengji.api import server as srv
    from shengji.engine import combos, fast
    if args.worlds is None:
        name, bot = build_production_bot(env)
        assert name == R46
    else:
        from shengji.ai import registry
        env["SHENGJI_PV_WORLDS"] = str(args.worlds)
        try:
            build_production_bot(env)
        except SystemExit:
            pass
        head = R46.split("-r73993d62-")[0].replace("-w64-", f"-w{args.worlds}-")
        names = [n for n in registry.REGISTRY if n.startswith(head + "-r") and n.endswith(
            "-bury-hybrid-bwv-" + n.rsplit("-", 1)[-1]) and "-bury-hybrid-bwv-" in n]
        assert len(names) == 1, names
        name = names[0]
        bot = registry.make_bot(name, seed=13)
    compiled = bool(fast.HAVE_FAST and combos.decompose is fast.decompose)
    from shengji.ai import endgame_compact
    info = {"policy": name, "bot_class": type(bot).__name__, "compiled_engine": compiled,
            "endgame_backend": endgame_compact.default_backend(),
            "python": sys.version, "mode": args.mode, "rounds": args.rounds,
            "first_seed": args.first_seed,
            "budget": env["SHENGJI_PV_SERVING_BUDGET_SECONDS"], "worlds": env["SHENGJI_PV_WORLDS"],
            "candidates": env["SHENGJI_PV_CANDIDATES"], "batch": env["SHENGJI_PV_BATCH_SIZE"]}
    print(json.dumps(info), flush=True)
    assert compiled and info["endgame_backend"] == "compiled"

    if args.mode == "timers":
        install_timers()
    profiles = {}
    sampler = None
    if args.mode == "sample":
        sys.setswitchinterval(0.0005)
        sampler = Sampler(args.interval)
        sampler.start()

    orig_snapshot = srv._snapshot_bot_turn

    def snapshot(room, seat, mode):
        t = time.perf_counter()
        out = orig_snapshot(room, seat, mode)
        if out is not None and out.phase == "play":
            SNAPSHOT_SECONDS.append(time.perf_counter() - t)
        return out
    srv._snapshot_bot_turn = snapshot

    orig_compute = srv._compute_bot_turn

    def compute(snapshot):
        if snapshot.phase != "play":
            return orig_compute(snapshot)
        rnd = snapshot.round_copy
        max_cards = max(map(len, rnd.hands))
        b = bucket_of(max_cards)
        rec = {"max_cards": max_cards, "own_cards": len(rnd.hands[snapshot.seat]),
               "bucket": b, "lead": not (rnd.trick and rnd.trick.plays),
               "excl": {}, "calls": {}}
        TL.rec = rec
        t0 = time.perf_counter()
        prof = None
        if args.mode == "timers":
            TL.stack = [["turn", t0, 0.0]]
        elif args.mode == "cprofile":
            prof = profiles.setdefault(b, cProfile.Profile())
            prof.enable()
        elif args.mode == "sample":
            sampler.target = (threading.get_ident(), b)
        try:
            return orig_compute(snapshot)
        finally:
            wall = time.perf_counter() - t0
            if prof is not None:
                prof.disable()
            if sampler is not None:
                sampler.target = None
            if args.mode == "timers":
                st = TL.stack
                rec["excl"]["turn"] = wall - st[0][2]
                TL.stack = None
            rec["wall"] = wall
            dr = snapshot.bot_copy.last_decision_record or {}
            for k in ("schema", "worlds", "actions", "legal_count", "value_batches",
                      "value_evaluations", "exact_lead_status", "exact_lead_nodes",
                      "exact_follow_attempted", "exact_follow_nodes", "exact_follow_abandoned",
                      "reason", "seconds", "belief_ms", "belief_fallback", "admission_k_used"):
                if k in dr:
                    rec[k] = dr[k]
            rec["admitted"] = len(dr.get("admitted") or [])
            DECISIONS.append(rec)
    srv._compute_bot_turn = compute

    logs = args.out / "roomlogs"
    logs.mkdir()
    rows = []

    async def scenario():
        for i in range(args.rounds):
            row = await smoke._one_round(srv, bot, args.first_seed + i, 0, logs, full_round=True)
            rows.append({k: row[k] for k in ("deal_seed", "banker", "trump", "play_stop")}
                        | {"plays": len(row["plays"]),
                           "play_wall": [p["seconds"] for p in row["plays"]]})
            print(f"round {args.first_seed + i}: {len(row['plays'])} plays", flush=True)

    t = time.perf_counter()
    asyncio.run(scenario())
    info["elapsed"] = time.perf_counter() - t
    (args.out / "info.json").write_text(json.dumps(info, indent=1))
    with open(args.out / "decisions.jsonl", "w") as fh:
        for rec in DECISIONS:
            fh.write(json.dumps(rec) + "\n")
    (args.out / "rounds.json").write_text(json.dumps(
        {"rows": rows, "snapshot_seconds": SNAPSHOT_SECONDS}))
    for b, prof in profiles.items():
        prof.dump_stats(str(args.out / f"cprofile_{b}.pstats"))
        with open(args.out / f"cprofile_{b}.txt", "w") as fh:
            s = pstats.Stats(prof, stream=fh)
            s.sort_stats("tottime").print_stats(60)
            s.sort_stats("cumulative").print_stats(60)
    if sampler is not None:
        sampler.stop = True
        (args.out / "samples.json").write_text(json.dumps(
            {"n": sampler.n, "interval": args.interval,
             "leaf": {b: c.most_common(80) for b, c in sampler.leaf.items()},
             "stack": {b: c.most_common(200) for b, c in sampler.stack.items()}}))
    print(json.dumps({"decisions": len(DECISIONS), "elapsed": info["elapsed"]}), flush=True)


if __name__ == "__main__":
    main()
