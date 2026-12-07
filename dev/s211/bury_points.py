"""S211 DEV reader: how often a bury throws away points when a point-free bury voids the same suits.

For each bury record in the pinned inputs, the banker's 33-card hand is rebuilt from the stored deck
and setup (``harvest.rebuild.state_for_record``). A bury ``B`` *voids* side suit ``s`` when the hand
holds at least one non-trump ``s`` card and ``B`` holds all of them; its void value is the number of
side suits it voids. ``B`` is *avoidable* when it carries >= 10 points and some 8-card bury ``B'`` of
the same hand carries no points and has equal void value. A ``B'`` voiding the suit set ``W`` exists
iff the suits in ``W`` hold no points and the remaining slots fill with point-free cards (trump
included) without voiding another side suit (``point_free_bury``).

The predeclared bar (#1263 row S211): PASS iff the avoidable rate is >= 15% of bury decisions and its
one-sided 80% deal-bootstrap lower bound is > 0. Mirror records of one deal share a cluster. Kitty
loss and descriptive variants (the same voided suits; at least equal void value; non-trump filler
only; a qualifying ``B'`` among the bot's own scored candidates) are reported and decide nothing.

Inputs are raw trajectory archives (``.tar.zst`` of ``shards/*.jsonl``, read through ``zstd``) or raw store directories,
each pinned by sha256 (the archive file, or the store's ``manifest.json``) and by its manifest
``seed0``. The report is written once to ``--out`` and never overwritten.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
from collections import Counter
from itertools import combinations
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np

from shengji.engine.cards import SUITS, Ordering, points
from shengji.harvest.rebuild import state_for_record

SCHEMA = "shengji-s211-bury-points-v1"
BURY_SIZE = 8
POINT_FLOOR = 10
REQUIRED_RATE = 0.15
BOOTSTRAP_DRAWS = 4096
BOOTSTRAP_SEED = 211


def voided_suits(hand: Counter[str], bury: Counter[str], order: Ordering) -> frozenset[str]:
    """Side suits the hand holds that ``bury`` empties."""
    return frozenset(s for s in SUITS
                     if (side := _side(hand, s, order)) and all(bury[c] >= n for c, n in side.items()))


def _side(cards: Counter[str], suit: str, order: Ordering) -> Counter[str]:
    return Counter({c: n for c, n in cards.items() if order.eff_suit(c) == suit})


def point_free_bury(hand: Counter[str], voids: frozenset[str], order: Ordering, *,
                    trump_filler: bool = True) -> bool:
    """Whether a point-free 8-card bury of ``hand`` voids exactly the side suits ``voids``."""
    forced = sum(sum(_side(hand, s, order).values()) for s in voids)
    if forced > BURY_SIZE or any(points(c) for s in voids for c in _side(hand, s, order)):
        return False
    room = 0
    for suit in SUITS:
        side = _side(hand, suit, order)
        if suit in voids or not side:
            continue
        free = sum(n for c, n in side.items() if not points(c))
        # taking every card of a point-free side suit would void it as well
        room += free - 1 if free == sum(side.values()) else free
    if trump_filler:
        room += sum(n for c, n in hand.items() if order.is_trump(c) and not points(c))
    return room >= BURY_SIZE - forced


def avoidable_count(hand: Counter[str], count: int, order: Ordering, *, trump_filler: bool = True,
                    at_least: bool = False) -> bool:
    """Whether a point-free bury of ``hand`` voids ``count`` side suits (or more, ``at_least``)."""
    held = [s for s in SUITS if _side(hand, s, order)]
    sizes = range(count, len(held) + 1) if at_least else (count,)
    return any(point_free_bury(hand, frozenset(w), order, trump_filler=trump_filler)
               for k in sizes for w in combinations(held, k))


def score_record(record: Mapping[str, Any]) -> dict[str, Any]:
    """The bury's points, voids, avoidability and kitty outcome."""
    rnd = state_for_record(record)
    order = rnd.ordering
    if order is None or rnd.banker is None:
        raise ValueError(f"{record.get('source_ref')}: bury state has no trump order or banker")
    hand, bury = Counter(rnd.hands[rnd.banker]), Counter(record["action"])
    if sum(hand.values()) != 33 or sum(bury.values()) != BURY_SIZE or bury - hand:
        raise ValueError(f"{record.get('source_ref')}: bury is not 8 cards of the banker's 33")
    voids = voided_suits(hand, bury, order)
    total = sum(points(c) * n for c, n in bury.items())
    heavy = total >= POINT_FLOOR
    pool = record.get("action_values", {}).get("bury_search", {}).get("candidate_pool") or []
    return {
        "deal": int(record["round_seed"]),
        "mirror": int(str(record["source_ref"]).split(":")[-3]),
        "points": total,
        "avoidable": heavy and avoidable_count(hand, len(voids), order),
        "same_set": heavy and point_free_bury(hand, voids, order),
        "at_least": heavy and avoidable_count(hand, len(voids), order, at_least=True),
        "side_filler": heavy and avoidable_count(hand, len(voids), order, trump_filler=False),
        "offered": heavy and any(not any(points(c) for c in cand)
                                 and len(voided_suits(hand, Counter(cand), order)) == len(voids)
                                 for cand in pool),
        "kitty_bonus": int(record["outcome"]["kitty_bonus"]),
    }


def _records(path: Path) -> Iterator[tuple[str, bytes]]:
    """``(member name, bytes)`` for the manifest and every shard JSONL of an archive or store dir."""
    if path.is_dir():
        yield "manifest.json", (path / "manifest.json").read_bytes()
        for shard in sorted((path / "shards").glob("cluster-*.jsonl")):
            yield f"shards/{shard.name}", shard.read_bytes()
        return
    # The zstd tool, not tarfile's codec: Python 3.12 (CI) reads no .tar.zst.
    zstd = shutil.which("zstd") or "/opt/homebrew/bin/zstd"
    with (subprocess.Popen([zstd, "-dcq", str(path)], stdout=subprocess.PIPE) as proc,
          tarfile.open(fileobj=proc.stdout, mode="r|") as archive):
        for member in archive:
            wanted = member.isfile() and (member.name == "manifest.json" or member.name.endswith(".jsonl"))
            stream = archive.extractfile(member) if wanted else None
            if stream is not None:
                yield member.name, stream.read()
    if proc.returncode:
        raise ValueError(f"{path}: zstd exited {proc.returncode}")


def _pin_digest(path: Path) -> str:
    target = path / "manifest.json" if path.is_dir() else path
    with target.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _shard_rows(path: Path, name: str, data: bytes, *, shards: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The bury rows of one shard, after its bytes and record count match the manifest entry."""
    shard = shards.get(name)
    if (shard is None or hashlib.sha256(data).hexdigest() != shard["sha256"]
            or len(data.splitlines()) != shard["records"]):
        raise ValueError(f"{path}: shard {name} is not the manifest's")
    # a cheap byte test skips the play records; the parsed kind decides
    return [score_record(r) for line in data.splitlines() if b'"bury"' in line
            if (r := json.loads(line))["decision_kind"] == "bury"]


def _check_cohort(path: Path, rows: Sequence[Mapping[str, Any]], manifest: Mapping[str, Any]) -> None:
    """One bury per deal and mirror, every round accounted for, every deal inside the seed window."""
    seed0, clusters = manifest["seed0"], manifest["clusters"]
    keys = {(row["deal"], row["mirror"]) for row in rows}
    expected = {manifest["rounds"], 2 * clusters, manifest["counts"]["bury_records"]}
    if len(keys) != len(rows) or expected != {len(rows)}:
        raise ValueError(f"{path}: expected one bury per deal and mirror, {manifest['rounds']} in all")
    if any(not seed0 <= deal < seed0 + clusters or mirror not in (0, 1) for deal, mirror in keys):
        raise ValueError(f"{path}: bury deals fall outside the pinned seed window")


def read_input(path: Path, sha256: str, seed0: int) -> list[dict[str, Any]]:
    """Every bury row of one pinned input, after the pin, inventory, seed and cohort checks."""
    if _pin_digest(path) != sha256:
        raise ValueError(f"{path}: sha256 differs from the pin")
    members = _records(path)
    name, data = next(members, ("", b""))
    if name != "manifest.json":
        raise ValueError(f"{path}: the manifest must come first")
    manifest = json.loads(data)
    if manifest.get("seed0") != seed0:
        raise ValueError(f"{path}: manifest seed0 differs from {seed0}")
    shards = {shard["path"]: shard for shard in manifest["shards"]}
    if len(shards) != manifest["clusters"]:
        raise ValueError(f"{path}: the manifest lists {len(shards)} shards for {manifest['clusters']} clusters")
    seen: set[str] = set()
    rows: list[dict[str, Any]] = []
    for name, data in members:
        if name in seen:
            raise ValueError(f"{path}: shard {name} appears twice")
        seen.add(name)
        rows.extend(_shard_rows(path, name, data, shards=shards))
    if seen != set(shards):
        raise ValueError(f"{path}: {len(set(shards) - seen)} manifest shard(s) missing")
    _check_cohort(path, rows, manifest)
    return rows


def _deal_sums(rows: Sequence[Mapping[str, Any]], key: str) -> tuple[np.ndarray, np.ndarray]:
    deals = sorted({row["deal"] for row in rows})
    index = {deal: i for i, deal in enumerate(deals)}
    hits, totals = np.zeros(len(deals)), np.zeros(len(deals))
    for row in rows:
        hits[index[row["deal"]]] += bool(row[key])
        totals[index[row["deal"]]] += 1
    return hits, totals


def bootstrap_lower(hits: np.ndarray, totals: np.ndarray) -> float:
    """One-sided 80% lower bound of the deal-resampled rate."""
    rng = np.random.default_rng(BOOTSTRAP_SEED)
    draws = rng.integers(len(totals), size=(BOOTSTRAP_DRAWS, len(totals)))
    return float(np.quantile(hits[draws].sum(axis=1) / totals[draws].sum(axis=1), 0.20))


def summarize(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    hits, totals = _deal_sums(rows, "avoidable")
    rate = float(hits.sum() / totals.sum())
    lower = bootstrap_lower(hits, totals)
    lost = [row for row in rows if row["kitty_bonus"] > 0]
    return {
        "bury_decisions": len(rows),
        "deals": len(totals),
        "point_buries": sum(row["points"] >= POINT_FLOOR for row in rows),
        "avoidable": int(hits.sum()),
        "avoidable_rate": rate,
        "avoidable_rate_lower80": lower,
        "pass_bar_met": rate >= REQUIRED_RATE and lower > 0.0,
        "descriptive": {
            **{f"{key}_rate": sum(row[key] for row in rows) / len(rows)
               for key in ("same_set", "at_least", "side_filler", "offered")},
            "kitty_lost_rate": len(lost) / len(rows),
            "kitty_bonus_mean": sum(row["kitty_bonus"] for row in rows) / len(rows),
            "kitty_lost_rate_when_avoidable": (
                sum(row["kitty_bonus"] > 0 for row in rows if row["avoidable"]) / max(1, int(hits.sum()))),
            "kitty_bonus_mean_when_avoidable": (
                sum(row["kitty_bonus"] for row in rows if row["avoidable"]) / max(1, int(hits.sum()))),
        },
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--input", nargs=3, action="append", required=True,
                        metavar=("PATH", "SHA256", "SEED0"),
                        help="raw archive or store dir, its pinned sha256, and its manifest seed0")
    parser.add_argument("--out", required=True, type=Path, help="report path, written once")
    args = parser.parse_args(argv)
    # claim the report before opening any input, so a second invocation refuses before it reads
    claim = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o444)
    if len({Path(path).resolve() for path, _, _ in args.input}) != len(args.input):
        raise ValueError("an input is named twice")
    rows = [row for path, sha, seed in args.input for row in read_input(Path(path), sha, int(seed))]
    if len({(row["deal"], row["mirror"]) for row in rows}) != len(rows):
        raise ValueError("two inputs share a deal")
    report = {"schema": SCHEMA, "status": "DIAGNOSTIC", "inputs": [list(i) for i in args.input],
              "bar": {"point_floor": POINT_FLOOR, "required_rate": REQUIRED_RATE, "lower80_above": 0.0,
                      "bootstrap_draws": BOOTSTRAP_DRAWS, "bootstrap_seed": BOOTSTRAP_SEED},
              **summarize(rows)}
    text = json.dumps(report, indent=2, allow_nan=False) + "\n"
    with os.fdopen(claim, "w") as stream:
        stream.write(text)
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
