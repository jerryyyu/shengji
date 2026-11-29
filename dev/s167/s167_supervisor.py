"""Bounded execution of one S167 reservation (the pilot or the duel) into a fresh root, on a shared host.

`dev/s170/supervisor.py` (spawned workers that exit when the supervisor dies, a kernel alarm per seed,
one sealed slot per seed, one terminal record) with a load gate between deals: before each new deal is
submitted the 5-minute load average is read; above `PAUSE_ABOVE` no new deal starts until it falls below
`RESUME_BELOW` (deals in flight finish).  Every pause and resume is a line in ``<root>/load.log``, and the
terminal records the pause count and the paused seconds.  A decision that overruns the serving budget under
load is a fallback and fails the arm, so the gate is part of the measurement, not only of host courtesy.
The caller (the lane launcher) owns the host lock, the admission load check, HOLD and RELEASE guards.
"""
import argparse
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
import hashlib
import json
import math
import multiprocessing
import os
from pathlib import Path
import re
import time

import s167_arms
from s167_worker import write_seed
from supervisor import SEED_WALL_SECONDS, _bounded_seed, _terminal, _watch_supervisor

TERMINAL_SCHEMA = "s167-terminal-v1"
MAX_WORKERS = 10
PAUSE_ABOVE = 8.0
RESUME_BELOW = 6.0
LOAD_POLL = 15.0


def _utc():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


class LoadGate:
    """``gate()`` is True when a new deal may start.  Hysteresis: pause above ``pause_above``, resume
    below ``resume_below``, both on the 5-minute load average (``os.getloadavg()[1]``)."""

    def __init__(self, log_path, pause_above=PAUSE_ABOVE, resume_below=RESUME_BELOW, poll=LOAD_POLL,
                 load=os.getloadavg, clock=time.monotonic):
        if not (math.isfinite(pause_above) and 0 < resume_below <= pause_above):
            raise ValueError("resume_below must be positive and at most pause_above")
        self.log_path, self.pause_above, self.resume_below, self.poll = Path(log_path), pause_above, resume_below, poll
        self.load, self.clock = load, clock
        self.paused_since, self.pauses, self.paused_seconds = None, 0, 0.0

    def _log(self, word, loads):
        with self.log_path.open("a") as f:
            f.write(f"{_utc()} {word} load1={loads[0]:.2f} load5={loads[1]:.2f} load15={loads[2]:.2f}\n")

    def __call__(self):
        loads = tuple(self.load())
        if self.paused_since is not None:
            if loads[1] < self.resume_below:
                self.paused_seconds += self.clock() - self.paused_since
                self.paused_since = None
                self._log("LOAD RESUME", loads)
                return True
            return False
        if loads[1] > self.pause_above:
            self.paused_since = self.clock()
            self.pauses += 1
            self._log("LOAD PAUSE", loads)
            return False
        return True

    def start(self):
        """The first line of the log: the load when the step starts."""
        self._log("LOAD START", tuple(self.load()))

    def record(self):
        open_for = self.clock() - self.paused_since if self.paused_since is not None else 0.0
        return dict(load_pauses=self.pauses, load_paused_seconds=round(self.paused_seconds + open_for, 1),
                    load_pause_above=self.pause_above, load_resume_below=self.resume_below)


def _collect(pool, submit_seed, seeds, workers, progress, gate, sleep=time.sleep):
    todo = iter(seeds)
    upcoming = [next(todo, None)]
    pending = {}
    seals = {}

    def fill():
        while len(pending) < workers and upcoming[0] is not None:
            if not gate():
                return
            pending[submit_seed(pool, upcoming[0])] = upcoming[0]
            upcoming[0] = next(todo, None)

    try:
        fill()
        while pending or upcoming[0] is not None:
            if not pending:
                sleep(gate.poll)
                fill()
                continue
            done, _ = wait(pending, timeout=gate.poll, return_when=FIRST_COMPLETED)
            for future in done:
                expected = pending.pop(future)
                seed, digest = future.result()
                if (type(seed) is not int or seed != expected or seed in seals
                        or not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest)):
                    raise ValueError("worker returned an invalid result seal")
                seals[seed] = digest
                print(seed, digest, file=progress, flush=True)
            fill()
    finally:
        for future in pending:
            future.cancel()
    return seals


def run_reserved(root, arm, kind, directories, dispatch_sha256, *, workers, deals=None, rehearsal=False, gate=None):
    """Claim a fresh root and play the reservation (its first ``deals`` seeds when given, which needs
    the explicit ``rehearsal`` marker; the terminal records the count, the marker and the load pauses)."""
    if type(workers) is not int or not 1 <= workers <= MAX_WORKERS:
        raise ValueError(f"S167 needs one to {MAX_WORKERS} workers")
    if not re.fullmatch("[0-9a-f]{64}", dispatch_sha256):
        raise ValueError("missing dispatch digest")
    seed0, reserved = s167_arms.reservation(arm, kind)
    deals = reserved if deals is None else deals
    if type(deals) is not int or not 1 <= deals <= reserved:
        raise ValueError(f"deals must be 1..{reserved}")
    if type(rehearsal) is not bool or (deals != reserved and not rehearsal):
        raise ValueError("a count short of the reservation is a rehearsal and must be marked as one")
    root = Path(root).resolve()
    root.mkdir()
    slots = root / "slots"
    gate = LoadGate(root / "load.log") if gate is None else gate
    identity = dict(schema=TERMINAL_SCHEMA, root=str(root), dispatch_sha256=dispatch_sha256, arm=arm,
                    kind=kind, first_seed=seed0, deals=deals, reserved_deals=reserved, workers=workers,
                    play_cap_seconds=s167_arms.play_cap(kind), rehearsal=rehearsal)
    try:
        slots.mkdir()
        gate.start()
        directories = [str(Path(d).resolve()) for d in directories]
        _, _, wiring = s167_arms.side_envs(arm, directories)
        wiring_raw = json.dumps(wiring, sort_keys=True).encode()
        (root / "wiring.json").write_bytes(wiring_raw)
        identity.update(defender_name=wiring["defender_name"], exploiter_name=wiring["exploiter_name"],
                        wiring_sha256=hashlib.sha256(wiring_raw).hexdigest())
        ctx = dict(arm=arm, kind=kind, directories=directories)

        def submit_seed(pool, seed):
            return pool.submit(_bounded_seed, write_seed, seed, slots, ctx, SEED_WALL_SECONDS)

        with (root / "progress").open("x") as progress, ProcessPoolExecutor(
                max_workers=workers, mp_context=multiprocessing.get_context("spawn"),
                initializer=_watch_supervisor) as pool:
            seals = _collect(pool, submit_seed, range(seed0, seed0 + deals), workers, progress, gate)
        if len(seals) != deals:
            raise ValueError("incomplete worker seals")
        manifest = json.dumps({str(k): v for k, v in sorted(seals.items())}, sort_keys=True).encode()
        (root / "slot-seals.json").write_bytes(manifest)
        terminal = dict(identity, status="LANE DONE", manifest_sha256=hashlib.sha256(manifest).hexdigest(),
                        **gate.record())
    except BaseException as exc:
        _terminal(root, dict(identity, status="FAULT", error=type(exc).__name__, **gate.record()))
        raise
    _terminal(root, terminal)
    return terminal


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--arm", choices=sorted(s167_arms.ARMS), required=True)
    parser.add_argument("--kind", choices=s167_arms.KINDS, required=True)
    parser.add_argument("--package-dir", type=Path, action="append", required=True)
    parser.add_argument("--dispatch-sha256", required=True)
    parser.add_argument("--workers", type=int, required=True)
    parser.add_argument("--deals", type=int, help="rehearsal only: the reservation's first DEALS seeds")
    parser.add_argument("--rehearsal", action="store_true", help="the explicit rehearsal marker")
    parser.add_argument("--pause-above", type=float, default=PAUSE_ABOVE, help="5-minute load that pauses new deals")
    parser.add_argument("--resume-below", type=float, default=RESUME_BELOW, help="5-minute load that resumes them")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    gate = LoadGate(root / "load.log", pause_above=args.pause_above, resume_below=args.resume_below)
    run_reserved(root, args.arm, args.kind, args.package_dir, args.dispatch_sha256,
                 workers=args.workers, deals=args.deals, rehearsal=args.rehearsal, gate=gate)


if __name__ == "__main__":
    main()
