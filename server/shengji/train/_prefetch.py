"""Bounded background prefetch queue for CPU-prepared training items."""
from __future__ import annotations

from collections.abc import Iterable, Iterator
from contextlib import suppress
import queue
import threading
from typing import Any


class _Prefetch:
    """Run a generator on one background thread at most ``depth`` items ahead, preserving order.

    The thread acquires one of ``depth`` slots before advancing the generator and the consumer
    releases it on take, bounding live items to ``depth + 1``. Exceptions re-raise on the
    consuming thread; ``close`` stops the worker early.
    """

    _END = object()

    def __init__(self, items: Iterable[Any], depth: int) -> None:
        if depth < 1:
            raise ValueError("prefetch depth must be at least 1")
        self._queue: queue.SimpleQueue[tuple[bool, Any]] = queue.SimpleQueue()
        self._slots = threading.Semaphore(depth)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(iter(items),), daemon=True)
        self._thread.start()

    def _run(self, items: Iterator[Any]) -> None:
        while True:
            while not self._slots.acquire(timeout=0.1):
                if self._stop.is_set():
                    return
            if self._stop.is_set():
                return
            try:
                item = next(items)
            except StopIteration:
                self._queue.put((True, self._END))
                return
            except BaseException as exc:  # noqa: BLE001 - surfaced on the consuming thread
                self._queue.put((False, exc))
                return
            self._queue.put((True, item))
            item = None

    def __iter__(self) -> Iterator[Any]:
        while True:
            ok, item = self._queue.get()
            if not ok:
                self._thread.join()
                raise item
            if item is self._END:
                self._thread.join()
                return
            self._slots.release()
            yield item
            item = None

    def close(self) -> None:
        self._stop.set()
        while self._thread.is_alive():
            with suppress(queue.Empty):
                self._queue.get(timeout=0.1)
        self._thread.join()
