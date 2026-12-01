"""Audit accepted-throw draw exclusions against the true trajectory hands."""

import argparse
import json
from pathlib import Path

from shengji.ai.history_legality import accepted_throw_forbidden
from shengji.engine.cards import make_deck
from shengji.engine.legal import IllegalPlay
from shengji.harvest.common import sha256_bytes
from shengji.harvest.trajectory import MANIFEST_SCHEMA, SCHEMA, SOURCE, shard_paths
from shengji.train.belief_labels import game_order, iter_decisions


CARD_CODES = frozenset(make_deck())


def _verified(path, digest, *, size=None):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"{path}: expected a regular input file")
    raw = path.read_bytes()
    if (size is not None and len(raw) != size) or sha256_bytes(raw) != digest:
        raise ValueError(f"{path}: manifest or shard bytes differ from the pin")
    return raw


def _check_plays(records, run_id, cluster, seed, policy):
    plays = game_order(records)
    if not plays:
        raise ValueError(f"cluster {cluster}: missing all recorded plays")
    deck = plays[0]["deck"]
    mirrors = ([], [])
    for record in plays:
        ref = record["source_ref"]
        _, _, mirror, _, _ = ref.split(":")
        if mirror not in ("0", "1"):
            raise ValueError(f"{ref}: invalid mirror")
        mirror_plays = mirrors[int(mirror)]
        ply = len(mirror_plays)
        expected_ref = f"{run_id}:{cluster}:{mirror}:{record['seat']}:{ply}"
        if (ref != expected_ref or record["schema"] != SCHEMA or record["source"] != SOURCE
                or record["round_seed"] != seed or record["policy"] != policy
                or record["ply"] != ply or len(record["plays_prefix"]) != ply
                or record["deck"] != deck
                or (mirror_plays and record["setup"] != mirror_plays[0]["setup"])):
            raise ValueError(f"{ref}: play identity, sequence, or setup drift")
        mirror_plays.append(record)
    if not all(mirrors):
        raise ValueError(f"cluster {cluster}: missing a mirror")
    return mirrors


def audit_store(store, manifest_sha256):
    """Read one pinned trajectory leg and replay every play in both mirrors."""
    manifest = json.loads(_verified(store / "manifest.json", manifest_sha256))
    if (manifest["schema"] != MANIFEST_SCHEMA or manifest["record_schema"] != SCHEMA
            or manifest["source"] != SOURCE or not manifest["shards"]
            or manifest["clusters"] != len(manifest["shards"])
            or manifest["rounds"] != 2 * manifest["clusters"]):
        raise ValueError("expected a complete mirrored trajectory manifest")
    if (store / "shards").is_symlink():
        raise ValueError("expected a regular shard directory")
    policy = manifest["config"]["policy"]
    report = dict(scope="accepted_throw_forbidden", manifest_sha256=manifest_sha256,
                  run_id=manifest["run_id"], policy=policy, rounds=0, play_decisions=0,
                  play_decisions_with_exclusions=0, truth_violating_decisions=0,
                  truth_forbidden_assignments=0, first_violation=None)
    for cluster, shard in enumerate(manifest["shards"]):
        path, _ = shard_paths(store, cluster)
        seed = manifest["seed0"] + cluster
        if (shard["cluster"] != cluster or shard["seed"] != seed
                or shard["path"] != path.relative_to(store).as_posix()):
            raise ValueError(f"cluster {cluster}: manifest schedule drift")
        raw = _verified(path, shard["sha256"], size=shard["bytes"])
        records = [json.loads(line) for line in raw.splitlines()]
        if len(records) != shard["records"]:
            raise ValueError(f"cluster {cluster}: missing records")
        for plays in _check_plays(records, manifest["run_id"], cluster, seed, policy):
            for decision in iter_decisions(plays, ordered=True):
                rnd = decision.rnd
                exclusions = accepted_throw_forbidden(rnd, decision.seat, CARD_CODES)
                violations = sum(len(codes.intersection(rnd.hands[seat]))
                                 for seat, codes in exclusions.items())
                report["play_decisions"] += 1
                report["play_decisions_with_exclusions"] += any(exclusions.values())
                if violations:
                    report["truth_violating_decisions"] += 1
                    report["truth_forbidden_assignments"] += violations
                    if report["first_violation"] is None:
                        report["first_violation"] = decision.record["source_ref"]
            if rnd.phase != "round_end":
                raise ValueError(f"{plays[-1]['source_ref']}: truncated mirror")
            report["rounds"] += 1
    if (report["rounds"] != manifest["rounds"]
            or report["play_decisions"] != manifest["counts"]["decisions"]):
        raise ValueError("replay totals disagree with the trajectory manifest")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("store", type=Path)
    parser.add_argument("--manifest-sha256", required=True,
                        help="manifest digest from the accepted trajectory leg seal")
    args = parser.parse_args(argv)
    try:
        report = audit_store(args.store, args.manifest_sha256)
    except (IllegalPlay, KeyError, OSError, TypeError, ValueError) as exc:
        parser.exit(2, f"REFUSED: {exc}\n")
    print(json.dumps(report, sort_keys=True))
    return int(report["truth_violating_decisions"] != 0)


if __name__ == "__main__":
    raise SystemExit(main())
