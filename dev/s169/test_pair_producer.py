from concurrent.futures import FIRST_COMPLETED, Future

import pytest

from dev.s169 import pair_producer


class FakePool:
    def __init__(self, futures):
        self.futures = futures
        self.submitted = []

    def submit(self, play_pair, arm, seed):
        self.submitted.append(seed)
        future = self.futures[seed]
        if isinstance(future, Exception):
            raise future
        return future


def ready(payload=None, error=None):
    future = Future()
    if error is None:
        future.set_result(payload)
    else:
        future.set_exception(error)
    return future


def test_success_refills_only_after_persisting_the_completed_batch(monkeypatch):
    pool = FakePool({seed: ready(bytes([seed])) for seed in range(5)})
    saved = {}
    observed_batches = []

    def wait(pending, *, return_when):
        assert return_when == FIRST_COMPLETED
        assert set(saved).isdisjoint(seed for _, seed in pending.values())
        observed_batches.append(len(pending))
        return set(pending), set()

    monkeypatch.setattr(pair_producer, "wait", wait)
    pair_producer.produce_pairs(pool, [("kitty", seed) for seed in range(5)], 2,
                                None, lambda arm, seed, payload: saved.update({seed: payload}))
    assert observed_batches == [2, 2, 1]
    assert pool.submitted == list(range(5))
    assert saved == {seed: bytes([seed]) for seed in range(5)}


def test_worker_error_logs_before_drain_and_preserves_live_success(monkeypatch, capsys):
    running, queued = Future(), Future()
    assert running.set_running_or_notify_cancel()
    failed = ready(error=ValueError("fixture pair failed"))
    pool = FakePool({3: failed, 4: running, 5: queued})
    saved = []

    def wait(pending, *, return_when):
        if failed in pending:
            assert len(pending) == 3
            return {failed}, {running, queued}
        assert capsys.readouterr().err == "PAIR ERROR arm=kitty seed=3: ValueError: fixture pair failed\n"
        assert queued.cancelled()
        assert list(pending) == [running]
        running.set_result(b"valid")
        return {running}, set()

    monkeypatch.setattr(pair_producer, "wait", wait)
    with pytest.raises(ValueError, match="fixture pair failed"):
        pair_producer.produce_pairs(pool, [("kitty", seed) for seed in range(3, 9)], 3,
                                    None, lambda *pair: saved.append(pair))
    assert pool.submitted == [3, 4, 5]
    assert saved == [("kitty", 4, b"valid")]


def test_submit_failure_drains_completed_pair(capsys):
    pool = FakePool({1: ready(b"one"), 2: RuntimeError("submit failed")})
    saved = []
    with pytest.raises(RuntimeError, match="submit failed"):
        pair_producer.produce_pairs(pool, [("kitty", seed) for seed in (1, 2, 3)], 2,
                                    None, lambda *pair: saved.append(pair))
    assert pool.submitted == [1, 2]
    assert saved == [("kitty", 1, b"one")]
    assert "arm=kitty seed=2: RuntimeError: submit failed" in capsys.readouterr().err


def test_save_failure_prevents_refill_and_does_not_hide_other_successes(capsys):
    pool = FakePool({1: ready(b"one"), 2: ready(b"two")})
    saved = []

    def save(arm, seed, payload):
        if seed == 1:
            raise OSError("fixture write failed")
        saved.append((arm, seed, payload))

    with pytest.raises(OSError, match="fixture write failed"):
        pair_producer.produce_pairs(pool, [("kitty", seed) for seed in (1, 2, 3)], 2, None, save)
    assert pool.submitted == [1, 2]
    assert saved == [("kitty", 2, b"two")]
    assert "arm=kitty seed=1: OSError: fixture write failed" in capsys.readouterr().err
