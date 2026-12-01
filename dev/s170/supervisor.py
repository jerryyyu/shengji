"""Bounded execution of one S170 reservation (an arm's pilot or duel) into a fresh root.

= dev/s158b/supervisor.py with the arm and kind as arguments: spawn workers that exit when the
supervisor dies, a kernel alarm per seed, one sealed slot per seed, and one terminal record
(``LANE DONE`` with the slot-seal manifest digest, or ``FAULT``).  The caller (the lane launcher)
owns the host lock, HOLD and RELEASE guards.
"""
import argparse
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import re
import signal
from threading import Thread

import arms
from worker import write_seed

TERMINAL_SCHEMA = "s170-terminal-v1"
SEED_WALL_SECONDS = 1200


def _bounded_seed(write, seed, slots, ctx, seconds):
    # A native call can hold the GIL. The kernel must be able to end the worker directly.
    signal.signal(signal.SIGALRM, signal.SIG_DFL)
    signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGALRM})
    signal.alarm(seconds)
    try:
        return write(seed, slots, ctx)
    finally:
        signal.alarm(0)


def _watch_supervisor():
    parent = multiprocessing.parent_process()
    if not parent.is_alive():
        os._exit(1)

    def exit_on_parent_death():
        parent.join()
        os._exit(1)

    Thread(target=exit_on_parent_death, daemon=True).start()


def _collect(pool, submit_seed, seeds, workers, progress):
    todo = iter(seeds)
    pending = {}
    seals = {}

    def fill():
        while len(pending) < workers:
            seed = next(todo, None)
            if seed is None:
                break
            pending[submit_seed(pool, seed)] = seed

    try:
        fill()
        while pending:
            done, _ = wait(pending, return_when=FIRST_COMPLETED)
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


def run_reserved(root, arm, kind, directories, dispatch_sha256, *, workers, deals=None, rehearsal=False):
    """Claim a fresh root and play the reservation (its first ``deals`` seeds when given, which needs
    the explicit ``rehearsal`` marker; the terminal records the count and the marker)."""
    if type(workers) is not int or not 1 <= workers <= 24:
        raise ValueError("S170 needs one to twenty-four workers")
    if not re.fullmatch("[0-9a-f]{64}", dispatch_sha256):
        raise ValueError("missing dispatch digest")
    seed0, reserved = arms.reservation(arm, kind)
    if arm in (*arms.STACK_ARMS, arms.BD16_ARM) and rehearsal != (kind == "capacity"):
        raise ValueError(f"{arm} rehearsals require the separate capacity fixture")
    deals = reserved if deals is None else deals
    if type(deals) is not int or not 1 <= deals <= reserved:
        raise ValueError(f"deals must be 1..{reserved}")
    if type(rehearsal) is not bool or (deals != reserved and not rehearsal):
        raise ValueError("a count short of the reservation is a rehearsal and must be marked as one")
    root = Path(root).resolve()
    root.mkdir()
    slots = root / "slots"
    identity = dict(schema=TERMINAL_SCHEMA, root=str(root), dispatch_sha256=dispatch_sha256, arm=arm,
                    kind=kind, first_seed=seed0, deals=deals, reserved_deals=reserved, workers=workers,
                    play_cap_seconds=arms.play_cap(kind), rehearsal=rehearsal)
    try:
        slots.mkdir()
        directories = [str(Path(d).resolve()) for d in directories]
        _, _, wiring = arms.side_envs(arm, directories)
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
            seals = _collect(pool, submit_seed, range(seed0, seed0 + deals), workers, progress)
        if len(seals) != deals:
            raise ValueError("incomplete worker seals")
        manifest = json.dumps({str(k): v for k, v in sorted(seals.items())}, sort_keys=True).encode()
        (root / "slot-seals.json").write_bytes(manifest)
        terminal = dict(identity, status="LANE DONE", manifest_sha256=hashlib.sha256(manifest).hexdigest())
    except BaseException as exc:
        _terminal(root, dict(identity, status="FAULT", error=type(exc).__name__))
        raise
    _terminal(root, terminal)
    return terminal


def _terminal(root, record):
    tmp = root / "terminal.tmp"
    tmp.write_text(json.dumps(record, sort_keys=True) + "\n")
    tmp.rename(root / "terminal.json")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--arm", choices=sorted(arms.RUN_ARMS), required=True)
    parser.add_argument("--kind", choices=(*arms.KINDS, "capacity"), required=True)
    parser.add_argument("--package-dir", type=Path, action="append", required=True)
    parser.add_argument("--dispatch-sha256", required=True)
    parser.add_argument("--workers", type=int, required=True)
    parser.add_argument("--deals", type=int, help="rehearsal only: the reservation's first DEALS seeds")
    parser.add_argument("--rehearsal", action="store_true", help="the explicit rehearsal marker")
    args = parser.parse_args(argv)
    run_reserved(args.root, args.arm, args.kind, args.package_dir, args.dispatch_sha256,
                 workers=args.workers, deals=args.deals, rehearsal=args.rehearsal)


if __name__ == "__main__":
    main()
