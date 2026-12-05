"""Prepare one S201 input from a prospectively cleared span of sealed paired trajectories."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from server.scripts.prepare_belief_cache import sealed_leg
from shengji.harvest.trajectory import MANIFEST_SCHEMA, shard_paths


def _copy_shard(path, shard, output, cohort_hash):
    shard_hash = sha256()
    size = 0
    count = 0
    with path.open("rb") as source:
        for line in source:
            size += len(line)
            count += 1
            if size > shard["bytes"] or not line.endswith(b"\n") or not line.strip():
                raise ValueError(f"{path.name}: invalid sealed JSONL")
            shard_hash.update(line)
            cohort_hash.update(line)
            output.write(line)
    if (size != shard["bytes"] or count != shard["records"]
            or shard_hash.hexdigest() != shard["sha256"]):
        raise ValueError(f"{path.name}: sealed trajectory differs")
    return count


def materialize(store, terminal, terminal_sha, start, clusters, out):
    if start < 0 or clusters < 1:
        raise ValueError("expected a nonempty cluster span")
    if out.exists() or out.is_symlink():
        raise FileExistsError(out)
    manifest, manifest_sha = sealed_leg(store, terminal, terminal_sha)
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
    with TemporaryDirectory(prefix=".s201-cohort-", dir=out.parent) as temporary:
        path = Path(temporary) / "cohort.jsonl"
        with path.open("xb") as output:
            for shard in selected:
                records += _copy_shard(store / shard["path"], shard, output, digest)
        out.hardlink_to(path)
    seed0 = manifest["seed0"] + start
    return dict(records_sha256=digest.hexdigest(), records=records, rounds=2 * clusters,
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
    args = parser.parse_args(argv)
    result = materialize(args.store, args.terminal, args.terminal_sha256,
                         args.start_cluster, args.clusters, args.out)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
