"""Bound parallel pair production while preserving completed slots on failure."""

from concurrent.futures import FIRST_COMPLETED, wait
import sys


def produce_pairs(pool, planned, workers, play_pair, save_pair):
    """Play and save pairs with at most one outstanding future per worker.

    A failed submission, worker result, or save stops new submissions. Drain
    results that could not be canceled so their successful slots are retained,
    then raise the first error and let the caller abort without sealing.
    """
    if workers < 1:
        raise ValueError("workers must be positive")
    remaining = iter(planned)
    pending = {}
    failure = None

    def report(pair, error):
        nonlocal failure
        arm, seed = pair
        print(f"PAIR ERROR arm={arm} seed={seed}: {type(error).__name__}: {error}",
              file=sys.stderr, flush=True)
        if failure is None:
            failure = error

    while True:
        if failure is None:
            while len(pending) < workers:
                pair = next(remaining, None)
                if pair is None:
                    break
                try:
                    pending[pool.submit(play_pair, *pair)] = pair
                except Exception as exc:
                    report(pair, exc)
                    break
        if failure is not None:
            for future in tuple(pending):
                if future.cancel():
                    del pending[future]
        if not pending:
            break
        completed, _ = wait(pending, return_when=FIRST_COMPLETED)
        for future in completed:
            pair = pending.pop(future)
            try:
                save_pair(*pair, future.result())
            except Exception as exc:
                report(pair, exc)

    if failure is not None:
        raise failure
