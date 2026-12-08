"""Price and publish late-trick teacher labels for one existing sampled training cache shard."""
import argparse
import hashlib
import json
import time
from collections import Counter
from pathlib import Path

import numpy as np

from shengji.ai.endgame import ExactEndgameBudgetExceeded
from shengji.ai.endgame_compact import CompactWorldSession
from shengji.train import belief_labels, belief_seq, unified_readout, unified_seq, unified_slots
from shengji.train.sparse_leaf_teacher import cache_identity, write_targets


def _cluster_records(index, entry, store_id, cluster_id):
    local = index.resolve(entry["stores"][store_id], entry["dir"])
    store = index._store(local)
    shard = store["by_name"][store["names"][cluster_id]]
    raw = (Path(local) / shard["path"]).read_bytes()
    if hashlib.sha256(raw).hexdigest() != shard["sha256"]:
        raise ValueError("trajectory cluster differs from the extract source")
    return [json.loads(line) for line in raw.splitlines() if line.strip()]


def _price(leaf, frames, cached, max_cards, max_nodes, labels, stats):
    if max(map(len, leaf.hands)) > max_cards:
        return
    if len(frames) != 4:
        raise ValueError("completed trick does not have four source decisions")
    for frame, ordinal in frames:
        planes, scalars = unified_slots.leaf_features(frame, leaf)
        if (not np.array_equal(planes, cached["leaf_planes"][ordinal])
                or not np.array_equal(scalars, cached["leaf_scalars"][ordinal])):
            raise ValueError("replayed end-of-trick features differ from cache")
    stats["eligible_positions"] += 1
    session = CompactWorldSession(leaf, backend="compiled", max_hand_cards=max_cards,
                                  max_nodes=max_nodes, level=True, alpha_beta=True)
    try:
        points = session.solve_level(leaf)
    except ExactEndgameBudgetExceeded:
        stats["node_refusals"] += 1
        return
    if session.backend != "compiled":
        raise ValueError("pricing requires the compiled exact solver")
    stats["solved_positions"] += 1
    for frame, ordinal in frames:
        labels[ordinal] = unified_seq.outcome_category(points, leaf.is_attacker(frame.seat))


def price_group(entries, shard, sidecars, index, *, max_cards, max_nodes):
    if not 1 <= max_cards <= 7 or max_nodes < 1:
        raise ValueError("expected a hand cap in 1..7 and a positive node budget")
    started = time.monotonic()
    original = cache_identity(shard)
    with np.load(shard, allow_pickle=False) as z:
        cached = {k: z[k] for k in ("leaf_planes", "leaf_scalars", "leaf_row", "leaf_target")}
    ends = np.flatnonzero(cached["leaf_scalars"][:, 2] == 1)
    rows = cached["leaf_row"][ends]
    if not np.array_equal(np.sort(rows), np.arange(len(rows))):
        raise ValueError("cache must have one completed trick leaf per decision")
    ordinal_by_row = ends[np.argsort(rows)]
    offset = 0
    labels = {}
    stats = Counter()
    verified = belief_seq._Verified()
    for entry in entries:
        part = unified_seq.load_unified_part(entry, verified, index)
        size = len(part["X"])
        ordinals = ordinal_by_row[offset:offset + size]
        if not np.array_equal(cached["leaf_target"][ordinals], part["q_target"]):
            raise ValueError("cached baseline targets differ from extract")
        offset += size
        identifiers = np.stack((part["store"], part["cluster"]), axis=1)
        for store, cluster in np.unique(identifiers, axis=0):
            ix = np.flatnonzero((identifiers == (store, cluster)).all(axis=1))
            ix = ix[np.argsort(part["decision"][ix])]
            records = _cluster_records(index, entry, int(store), int(cluster))
            frames = []
            for row, decision in zip(ix, belief_labels.iter_decisions(records), strict=True):
                rnd = decision.rnd
                source = (decision.decision_index, decision.round_index, decision.seat,
                          len(decision.record["plays_prefix"]), decision.record["round_seed"])
                if source != tuple(part[k][row] for k in ("decision", "round_index", "row_seat", "row_ply", "seed")):
                    raise ValueError("trajectory decision differs from extract provenance")
                if not rnd.trick.plays:
                    if frames and frames[0][0].rnd is rnd:
                        _price(rnd, frames, cached, max_cards, max_nodes, labels, stats)
                    frames = []
                frames.append((unified_slots.LeafFrame(None, rnd, decision.seat), int(ordinals[row])))
    if offset != len(rows):
        raise ValueError("cache and source have different decision counts")
    indices = np.asarray(sorted(labels), dtype=np.int64)
    classes = np.asarray([labels[int(i)] for i in indices], dtype=np.int64)
    write_targets(sidecars, shard, indices, classes, expected_cache_identity=original)
    return dict(stats, rows=offset, labels=len(labels), seconds=time.monotonic() - started)


def _extract_locations(mappings: list[str], recipe: argparse.Namespace) -> dict[str, str]:
    locations = {}
    known = set(recipe.data) | set(recipe.calib_data or [])
    for mapping in mappings:
        original, separator, recovered = mapping.partition("=")
        if not separator or original not in known or original in locations:
            raise ValueError("expected one --extract-map per original extract")
        path = Path(recovered)
        if not path.is_absolute() or path != path.resolve() or not path.is_dir():
            raise ValueError("expected a canonical recovered extract directory")
        locations[original] = recovered
    return locations


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--group", required=True, type=int)
    parser.add_argument("--sidecars", required=True, type=Path)
    parser.add_argument("--max-cards", required=True, type=int)
    parser.add_argument("--max-nodes", required=True, type=int)
    parser.add_argument("--extract-map", action="append", default=[], metavar="ORIGINAL=RECOVERED",
                        help="read an original feature extract from its verified replacement path")
    parser.add_argument("cache_args", nargs=argparse.REMAINDER, help="original cache command beginning with cache")
    args = parser.parse_args(argv)
    if args.cache_args[:1] != ["cache"]:
        parser.error("supply the original cache command after the teacher options")
    recipe = unified_readout.build_parser().parse_args(args.cache_args)
    entries, _, binding, calibration = unified_readout.cache_input_binding(
        recipe, extract_locations=_extract_locations(args.extract_map, recipe))
    cache = Path(recipe.out)
    marker = json.loads((cache / unified_readout.CACHE_ENCODE).read_text())
    if not binding or binding != marker.get("sample") or calibration != marker.get("calibration"):
        raise ValueError("sampled extract selection differs from this cache")
    start = args.group * recipe.group_chunks
    if args.group < 0 or start >= len(entries) or (recipe.max_groups and args.group >= recipe.max_groups):
        raise ValueError("group outside selected cache")
    shard = unified_readout.cache_shard_path(cache, marker.get("placement"), f"train-{args.group:04d}.npz")
    index = unified_seq.OutcomeIndex(unified_seq.parse_store_map(recipe.store_map))
    result = price_group(entries[start:start + recipe.group_chunks], shard, args.sidecars, index,
                         max_cards=args.max_cards, max_nodes=args.max_nodes)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
