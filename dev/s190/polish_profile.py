"""Time each stage of the S190 readout polish on a small, read-only subset of cache shards.

Two modes share one model, optimizer and shard subset:

* ``stages`` runs the polish step by hand, synchronizing the device after every stage, so each stage's time is
  its own: read (file bytes), decode (NPZ inflate), prep (permutation and picks), featurize (row gather and
  float16->float32), h2d, forward, backward, optimizer (clip and AdamW), stats (the per-minibatch host reads)
  and shard_end (the trim and memory-diagnostic observer). Synchronizing removes overlap, so the stage sum
  is an upper bound on the plain loop's per-shard wall time.
* ``e2e`` runs the polish's own ``_polish_shard_batches`` / ``_polish_epoch`` (with the speed options and the
  S190 observer it is given) and reports per-shard wall time with no inserted synchronization.

The script imports ``shengji.train.unified_readout`` from ``--src`` and never writes to the cache, its locks
or the fit; it writes only ``--out``. Numbers from a co-run host are contended; record the host load with them.
"""

import argparse
import ctypes
import io
import json
import os
from pathlib import Path
import resource
import sys
import time

import numpy as np


def _sync_fn(torch, device):
    if device.type == "mps":
        return torch.mps.synchronize
    return lambda: None


def _memory_sample(torch, device, log_path):
    """The S190 diagnostic's per-shard sample: proc_pid_rusage, two MPS allocator queries and one status line."""
    if sys.platform != "darwin":
        return lambda completed: None

    class Usage(ctypes.Structure):
        _fields_ = [("uuid", ctypes.c_uint8 * 16)] + [(name, ctypes.c_uint64) for name in (
            "user_time", "system_time", "idle_wakeups", "interrupt_wakeups", "pageins", "wired_size",
            "resident_size", "phys_footprint", "start_abstime", "exit_abstime")]

    libproc = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
    read_usage = libproc.proc_pid_rusage
    read_usage.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.POINTER(Usage))
    usage, pid = Usage(), os.getpid()

    def sample(completed):
        read_usage(pid, 0, ctypes.byref(usage))
        counters = dict(completed_shards=completed, rss_bytes=usage.resident_size, footprint_bytes=usage.phys_footprint)
        if device.type == "mps":
            counters.update(mps_current_bytes=torch.mps.current_allocated_memory(),
                            mps_driver_bytes=torch.mps.driver_allocated_memory())
        with open(log_path, "a") as stream:
            stream.write(json.dumps(counters) + "\n")

    return sample


def _state_sha256(torch, module):
    """Digest of the module's parameters and buffers, for checking that a speed option leaves training unchanged."""
    import hashlib
    digest = hashlib.sha256()
    for name, value in sorted(module.state_dict().items()):
        digest.update(name.encode())
        digest.update(value.detach().cpu().contiguous().numpy().tobytes())
    return digest.hexdigest()


def _setup(args):
    sys.path[:0] = [str(args.src / "server"), str(args.src)]
    import torch
    from shengji.train import unified_readout as ur

    torch.set_num_threads(args.threads)
    torch.manual_seed(1)
    device = ur._device(args.device)
    model, _ = ur.load_checkpoint(str(args.ckpt))
    if device.type != "cpu":
        model.to(device)
    readout = model.readout
    body = [p for n, p in readout.named_parameters() if n.startswith(ur.BODY_PREFIXES)]
    readout.train()
    opt = torch.optim.AdamW(body, lr=1e-3, weight_decay=0.01)
    polish_args = argparse.Namespace(lr=1e-3, reply_weight=0.2, end_of_trick_value_only=args.end_only,
                                     teacher_weight=0.0)
    return torch, ur, device, readout, body, opt, polish_args


def _subset(args):
    shards = sorted(p for p in args.shards_dir.glob("train-*.npz") if p.is_file() and not p.is_symlink())
    if len(shards) < args.shards:
        raise SystemExit(f"only {len(shards)} shards under {args.shards_dir}")
    pick = np.random.default_rng(args.shard_seed).choice(len(shards), args.shards, replace=False)
    return [shards[i] for i in sorted(pick)]


def run_stages(args, out):
    torch, ur, device, readout, body, opt, pargs = _setup(args)
    sync = _sync_fn(torch, device)
    sample = _memory_sample(torch, device, out / "memory.jsonl") if args.observe else None
    rng = np.random.default_rng(1)
    subset = _subset(args)
    preloaded = {p: p.read_bytes() for p in subset} if args.preload else {}
    autocast = (torch.autocast(device.type, dtype=torch.bfloat16) if args.bf16
                else torch.autocast(device.type, enabled=False))
    records = []
    for k, path in enumerate(subset):
        rec = dict(shard=path.name, bytes=path.stat().st_size, warmup=k < args.warmup)
        t = time.perf_counter()
        raw = preloaded.get(path) or path.read_bytes()
        rec["read"] = time.perf_counter() - t
        t = time.perf_counter()
        with np.load(io.BytesIO(raw)) as archive:
            z = {name: archive[name] for name in archive.files}
        rec["decode"] = time.perf_counter() - t
        if args.measure_stored:
            plain = io.BytesIO()
            np.savez(plain, **z)
            plain.seek(0)
            t = time.perf_counter()
            with np.load(plain) as archive:
                _ = {name: archive[name] for name in archive.files}
            rec["decode_if_stored"] = time.perf_counter() - t
            rec["stored_bytes"] = plain.getbuffer().nbytes
            del plain, _
        del raw
        t = time.perf_counter()
        order = rng.permutation(len(z["leaf_row"]))
        picks = [np.sort(order[i:i + args.batch]) for i in range(0, len(order), args.batch)]
        end_rows = z["leaf_scalars"][:, 2] > 0 if args.end_only else None
        rec["prep"] = time.perf_counter() - t
        rec.update(leaves=len(order), batches=len(picks), decisions=int(z["S"].shape[0]), S_shape=list(z["S"].shape))
        for key in ("featurize", "h2d", "forward", "backward", "optimizer", "stats"):
            rec[key] = 0.0
        sums = np.zeros(6)
        for pick in picks:
            t = time.perf_counter()
            tensors = ur._polish_tensors(z, pick)
            lw = z["leaf_w"][pick]
            rec["featurize"] += time.perf_counter() - t
            t = time.perf_counter()
            if device.type != "cpu":
                tensors = tuple(x.to(device) for x in tensors)
            sync()
            rec["h2d"] += time.perf_counter() - t
            t = time.perf_counter()
            with autocast:
                v, r, end, has, _ = ur._polish_terms(readout, tensors)
            v, r = v.float(), r.float()
            loss = ur.polish_objective(v, r, has, pargs.reply_weight, lw, end=end if args.end_only else None)
            sync()
            rec["forward"] += time.perf_counter() - t
            t = time.perf_counter()
            opt.zero_grad()
            loss.backward()
            if end_rows is not None and not end_rows[pick].any():
                readout.value.zero_grad(set_to_none=True)
            sync()
            rec["backward"] += time.perf_counter() - t
            t = time.perf_counter()
            torch.nn.utils.clip_grad_norm_(body, 1.0)
            opt.step()
            sync()
            rec["optimizer"] += time.perf_counter() - t
            t = time.perf_counter()
            sums += [float(v.sum().detach()), len(v), float((v * end).sum().detach()), float(end.sum()),
                     float(r.sum().detach()), float(has.sum())]
            rec["stats"] += time.perf_counter() - t
        t = time.perf_counter()
        if device.type == "mps" and args.trim:
            torch.mps.synchronize()
            torch.mps.empty_cache()
        if sample is not None:
            sample(k + 1)
        rec["shard_end"] = time.perf_counter() - t
        rec["total"] = sum(rec[key] for key in ("read", "decode", "prep", "featurize", "h2d", "forward",
                                                 "backward", "optimizer", "stats", "shard_end"))
        rec["train_loss_sum"] = float(sums[0])
        records.append(rec)
        print(json.dumps({key: (round(v, 4) if isinstance(v, float) else v) for key, v in rec.items()}), flush=True)
        del z, tensors
    records.append(dict(readout_sha256=_state_sha256(torch, readout)))
    return records


def run_e2e(args, out):
    torch, ur, device, readout, body, opt, pargs = _setup(args)
    subset = _subset(args)
    observer = None
    if args.observe or args.trim:
        from dev.s190 import scratch_polish
        observer = scratch_polish._shard_observer(args.device, out / "observer-status.log",
                                                  diagnose=args.observe, trim=args.trim)
    marks = []

    def timed(phase, completed):
        stop = observer(phase, completed) if observer is not None else None
        marks.append((phase, completed, time.perf_counter()))
        return stop

    rng = np.random.default_rng(1)
    stats = ur._PolishStats(args.defer_stats)
    work = ur._polish_shard_batches(subset, np.arange(len(subset)), rng, args.batch, True,
                                    resident=args.resident_shard, end_value_only=args.end_only)
    if args.prefetch:
        work = ur._Prefetch(work, args.prefetch)
    timed("start", 0)
    try:
        ur._polish_epoch(work, readout, body, opt, stats, pargs, device, args.resident_shard, 0, len(subset),
                         out / "STOP-never", shard_observer=timed)
    finally:
        if args.prefetch:
            work.close()
    records = []
    for (_, _, t0), (phase, completed, t1), path in zip(marks, marks[1:], subset):
        records.append(dict(shard=path.name, bytes=path.stat().st_size, warmup=completed <= args.warmup,
                            total=t1 - t0))
        print(json.dumps(records[-1]), flush=True)
    records.append(dict(stats_sums=[float(x) for x in stats.sums], readout_sha256=_state_sha256(torch, readout)))
    return records


def summarize(records):
    rows = [r for r in records if "total" in r and not r["warmup"]]
    keys = [k for k in ("read", "decode", "decode_if_stored", "prep", "featurize", "h2d", "forward", "backward",
                        "optimizer", "stats", "shard_end", "total") if rows and k in rows[0]]
    summary = {k: dict(mean=float(np.mean([r[k] for r in rows])), p50=float(np.median([r[k] for r in rows])),
                       p90=float(np.quantile([r[k] for r in rows], 0.9))) for k in keys}
    if len(rows) > 2:
        summary["corr_bytes_total"] = float(np.corrcoef([r["bytes"] for r in rows], [r["total"] for r in rows])[0, 1])
    summary["timed_shards"] = len(rows)
    tail = [r for r in records if "readout_sha256" in r]
    if tail:
        summary.update(tail[-1])
    return summary


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--src", type=Path, required=True, help="source tree whose unified_readout the polish ran")
    p.add_argument("--ckpt", type=Path, required=True, help="the fit's best.pt (read only)")
    p.add_argument("--shards-dir", type=Path, required=True, help="directory of train-*.npz cache shards (read only)")
    p.add_argument("--out", type=Path, required=True, help="new, empty output directory")
    p.add_argument("--mode", choices=("stages", "e2e"), default="stages")
    p.add_argument("--device", choices=("cpu", "mps"), default="cpu")
    p.add_argument("--threads", type=int, default=1)
    p.add_argument("--shards", type=int, default=12)
    p.add_argument("--warmup", type=int, default=2, help="leading shards left out of the summary")
    p.add_argument("--shard-seed", type=int, default=0)
    p.add_argument("--batch", type=int, default=4096)
    p.add_argument("--end-only", action="store_true", help="the end-only variant's value mask")
    p.add_argument("--trim", action="store_true", help="synchronize and empty the MPS cache at each shard end")
    p.add_argument("--observe", action="store_true", help="take the S190 memory sample at each shard end")
    p.add_argument("--preload", action="store_true", help="stages: read every subset file into RAM before timing")
    p.add_argument("--measure-stored", action="store_true",
                   help="stages: also time decoding the same arrays from an uncompressed NPZ in RAM")
    p.add_argument("--bf16", action="store_true", help="stages: bfloat16 autocast forward (changes numerics)")
    p.add_argument("--prefetch", type=int, default=0, help="e2e: prefetch depth")
    p.add_argument("--defer-stats", action="store_true", help="e2e: read loss sums once per shard")
    p.add_argument("--resident-shard", action="store_true", help="e2e: gather minibatches on the device")
    args = p.parse_args(argv)
    if args.out.exists() and any(args.out.iterdir()):
        raise SystemExit("--out must be new or empty")
    args.out.mkdir(parents=True, exist_ok=True)
    start = time.time()
    records = run_stages(args, args.out) if args.mode == "stages" else run_e2e(args, args.out)
    usage = resource.getrusage(resource.RUSAGE_SELF)
    result = dict(argv=sys.argv, args={k: str(v) for k, v in vars(args).items()}, wall_s=time.time() - start,
                  cpu_user_s=usage.ru_utime, cpu_sys_s=usage.ru_stime, max_rss=usage.ru_maxrss,
                  loadavg=os.getloadavg(), summary=summarize(records), records=records)
    (args.out / "profile.json").write_text(json.dumps(result, indent=1))
    print(json.dumps(dict(summary=result["summary"], wall_s=result["wall_s"], cpu_user_s=usage.ru_utime,
                          cpu_sys_s=usage.ru_stime, loadavg=result["loadavg"]), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
