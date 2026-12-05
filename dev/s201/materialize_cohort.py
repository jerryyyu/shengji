"""Prepare one S201 input from a prospectively cleared span of sealed paired trajectories."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from server.scripts.prepare_belief_cache import sealed_leg
from shengji.harvest.trajectory import MANIFEST_SCHEMA, SOURCE, shard_paths
from shengji.train.data import deal_key


def _copy_shard(path, shard, run_id, output, cohort_hash):
    shard_hash = sha256()
    size = 0
    count = 0
    plays_by_mirror = set()
    references = set()
    deck = None
    with path.open("rb") as source:
        for line in source:
            size += len(line)
            count += 1
            if size > shard["bytes"] or not line.endswith(b"\n") or not line.strip():
                raise ValueError(f"{path.name}: invalid sealed JSONL")
            try:
                row = json.loads(line)
                ref = row["source_ref"]
                run, cluster, mirror, seat, action = ref.rsplit(":", 4)
                kind = row["decision_kind"]
                ply = row["ply"] if kind == "play" else None
                expected_action = str(ply) if kind == "play" else "bury"
                if (row["source"] != SOURCE or run != run_id or cluster != str(shard["cluster"])
                        or type(row["round_seed"]) is not int or row["round_seed"] != shard["seed"]
                        or mirror not in ("0", "1") or (kind == "play" and (type(ply) is not int or ply < 0))
                        or seat != str(row["seat"]) or seat not in ("0", "1", "2", "3")
                        or kind not in ("play", "bury") or action != expected_action or ref in references):
                    raise ValueError("record does not belong to the reserved seed and mirror")
            except (KeyError, TypeError, AttributeError, ValueError) as exc:
                raise ValueError(f"{path.name}: invalid sealed trajectory membership") from exc
            if deck is None:
                deck = row["deck"]
            elif row["deck"] != deck:
                raise ValueError(f"{path.name}: mirrors do not share the sealed deal")
            references.add(ref)
            if kind == "play":
                plays_by_mirror.add(mirror)
            shard_hash.update(line)
            cohort_hash.update(line)
            output.write(line)
    if (size != shard["bytes"] or count != shard["records"]
            or shard_hash.hexdigest() != shard["sha256"]):
        raise ValueError(f"{path.name}: sealed trajectory differs")
    if plays_by_mirror != {"0", "1"}:
        raise ValueError(f"{path.name}: sealed trajectory lacks one seat mirror")
    return count, deal_key(deck)


def materialize(store, terminal, terminal_sha, start, clusters, out, *, deal_keys_sha=None):
    manifest, manifest_sha = sealed_leg(store, terminal, terminal_sha)
    return materialize_sealed(store, manifest, manifest_sha, terminal_sha, start, clusters, out,
                              deal_keys_sha=deal_keys_sha)


def materialize_sealed(store, manifest, manifest_sha, terminal_sha, start, clusters, out, *, deal_keys_sha):
    if start < 0 or clusters < 1:
        raise ValueError("expected a nonempty cluster span")
    if out.exists() or out.is_symlink():
        raise FileExistsError(out)
    shards = manifest["shards"]
    if (manifest["schema"] != MANIFEST_SCHEMA or manifest["clusters"] != len(shards)
            or manifest["rounds"] != 2 * len(shards) or start + clusters > len(shards)):
        raise ValueError("cluster span lies outside the sealed paired store")
    selected = shards[start:start + clusters]
    for index, shard in enumerate(selected, start):
        path, sidecar = shard_paths(store, index)
        if (shard["cluster"] != index or shard["seed"] != manifest["seed0"] + index
                or store / shard["path"] != path or store / shard["sidecar"] != sidecar):
            raise ValueError(f"cluster {index}: sealed shard identity differs")

    digest = sha256()
    records = 0
    keys = set()
    with TemporaryDirectory(prefix=".s201-cohort-", dir=out.parent) as temporary:
        path = Path(temporary) / "cohort.jsonl"
        with path.open("xb") as output:
            for shard in selected:
                count, key = _copy_shard(store / shard["path"], shard, manifest["run_id"], output, digest)
                records += count
                keys.add(key)
        keys_sha = sha256("\n".join(sorted(keys)).encode()).hexdigest()
        if len(keys) != clusters or (deal_keys_sha is not None and keys_sha != deal_keys_sha):
            raise ValueError("materialized deals differ from the cleared cohort")
        out.hardlink_to(path)
    seed0 = manifest["seed0"] + start
    return dict(records_sha256=digest.hexdigest(), records=records, rounds=2 * clusters,
                deal_keys_sha256=keys_sha,
                manifest_sha256=manifest_sha, terminal_sha256=terminal_sha,
                seed_span=[seed0, seed0 + clusters])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", required=True, type=Path)
    parser.add_argument("--terminal", required=True, type=Path)
    parser.add_argument("--terminal-sha256", required=True)
    parser.add_argument("--start-cluster", required=True, type=int)
    parser.add_argument("--clusters", required=True, type=int)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--deal-keys-sha256", help="bind the output deals to the prospectively cleared cohort")
    args = parser.parse_args(argv)
    result = materialize(args.store, args.terminal, args.terminal_sha256,
                         args.start_cluster, args.clusters, args.out,
                         deal_keys_sha=args.deal_keys_sha256)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
