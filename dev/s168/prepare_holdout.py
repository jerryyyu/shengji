"""Select the S168 leg09–10 cohort using only sealed trajectory metadata."""

import argparse
import hashlib
import json
from pathlib import Path

from shengji import releases
from shengji.harvest.rebuild import deck_from_seed
from shengji.harvest.trajectory import MANIFEST_SCHEMA, SHARD_SCHEMA, round_mix_draw
from shengji.train.data import deal_key

from holdout_spec import SCHEMA, verified_bytes


CLUSTERS_PER_LEG = 5000
HOLDOUT_LEGS = (9, 10)
DEALS_PER_LEG = 64
STRATA = 8
SEED0 = 2675000000
DRAW_RECIPE = "seed0 + cluster; Game(random.Random(seed))"
SALT = "shengji-s168-heldout-v1"


def rank(*parts):
    return hashlib.sha256(":".join((SALT, *map(str, parts))).encode()).digest()


def selected_plies(seed, mirror, n):
    """Choose one ply in each equal-width chronological stratum, without resampling."""
    if type(n) is not int or n < STRATA:
        raise ValueError("mirror is too short to cover the planned strata")
    return [min(range(i * n // STRATA, (i + 1) * n // STRATA),
                key=lambda ply: rank("ply", seed, mirror, ply))
            for i in range(STRATA)]


def check_holds(*directories):
    for directory in directories:
        for name in ("HOLD", "READOUT.HOLD", "launcher.HOLD"):
            path = directory / name
            if path.exists() or path.is_symlink():
                raise ValueError(f"holdout metadata HOLD at {path}")


def load_leg(directory, seed0, count, policy):
    store = directory / "store"
    check_holds(directory, store)
    raw = (store / "manifest.json").read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    manifest = json.loads(raw)
    facts = dict(schema=MANIFEST_SCHEMA, source="trajectory", clusters=count, rounds=2 * count, seed0=seed0)
    if (any(manifest.get(k) != v for k, v in facts.items()) or manifest["config"]["policy"] != policy
            or manifest["config"]["round_mix"] != "sampled" or manifest["seeds"]["deal"] != DRAW_RECIPE
            or len(manifest["shards"]) != count):
        raise ValueError(f"unexpected trajectory identity in {store}")

    seal = dict(manifest_sha256=sha, run_id=manifest["run_id"], seed0=seed0, rounds=2 * count)
    for path in sorted(directory.glob("store.terminal.*.json")):
        raw = path.read_bytes()
        terminal = json.loads(raw)
        if (terminal["status"] == "completed" and terminal["returncode"] == 0
                and all((terminal.get("leg_seal") or {}).get(k) == v for k, v in seal.items())):
            receipt = {"manifest": str(store / "manifest.json"), "manifest_sha256": sha,
                       "terminal": str(path), "terminal_sha256": hashlib.sha256(raw).hexdigest(),
                       "run_id": manifest["run_id"], "seed0": seed0, "clusters": count}
            break
    else:
        raise ValueError(f"no successful terminal binds the manifest in {store}")
    for cluster, row in enumerate(manifest["shards"]):
        stem = f"shards/cluster-{cluster:06d}"
        if (row["cluster"], row["seed"], row["path"], row["sidecar"]) != (
                cluster, seed0 + cluster, f"{stem}.jsonl", f"{stem}.json"):
            raise ValueError(f"trajectory manifest does not have its contiguous shard reservation in {store}")
    return manifest, receipt


def deck_identity(manifest, shard):
    rank, banker = round_mix_draw(manifest["config"]["round_mix"], manifest["seed0"], shard["cluster"])
    return deal_key(deck_from_seed(rank, banker, shard["seed"]))


def project_cluster(store, manifest, shard):
    side_path = store / shard["sidecar"]
    sidecar = json.loads(verified_bytes(side_path, shard["sidecar_sha256"]))
    keys = ("cluster", "seed", "path", "sha256", "records", "bytes")
    cluster, seed = shard["cluster"], shard["seed"]
    rank, banker = round_mix_draw(manifest["config"]["round_mix"], manifest["seed0"], cluster)
    if (sidecar["schema"] != SHARD_SCHEMA or sidecar["run_id"] != manifest["run_id"]
            or sidecar["round_mix"] != manifest["config"]["round_mix"] or sidecar["trump_rank"] != rank
            or banker is not None and sidecar["banker"] != banker
            or any(sidecar[k] != shard[k] for k in keys)):
        raise ValueError(f"sidecar {side_path} does not match the shard reservation")
    mirrors = sidecar["rounds"]
    if len(mirrors) != 2 or [(m["mirror"], m["seed"]) for m in mirrors] != [(0, seed), (1, seed)]:
        raise ValueError(f"incomplete mirror identities in {side_path}")
    lengths = [m["decisions"] for m in mirrors]
    if sum(lengths) != sidecar["counts"]["plays"]:
        raise ValueError(f"incomplete play counts in {side_path}")
    return {"path": str(store / shard["path"]), "sha256": shard["sha256"],
            "sidecar": str(side_path), "sidecar_sha256": shard["sidecar_sha256"],
            "cluster": f"{manifest['run_id']}:{cluster}", "seed": seed,
            "deal_key": deck_identity(manifest, shard), "mirror_rows": lengths,
            "selected_plies": [selected_plies(seed, mirror, n) for mirror, n in enumerate(lengths)]}


def prepare(root, policy):
    check_holds(root)
    provenance, fit_keys, selected = {}, set(), []
    for leg in range(1, 11):
        path = root / f"codex-r55-tranche1-leg{leg:02d}-v1"
        first = SEED0 + (leg - 1) * CLUSTERS_PER_LEG
        manifest, binding = load_leg(path, first, CLUSTERS_PER_LEG, policy)
        provenance[str(leg)] = binding
        if leg in HOLDOUT_LEGS:
            chosen = sorted(manifest["shards"], key=lambda row: rank("cluster", row["seed"]))[:DEALS_PER_LEG]
            selected.extend(project_cluster(path / "store", manifest, shard)
                            for shard in sorted(chosen, key=lambda row: row["cluster"]))
        else:
            fit_keys.update(deck_identity(manifest, shard) for shard in manifest["shards"])
    keys = {row["deal_key"] for row in selected}
    if len(keys) != len(selected) or keys & fit_keys:
        raise ValueError("holdout deal-key duplicate or overlap with the fit legs")
    return {"schema": SCHEMA, "clusters": selected,
            "selection": {"deals_per_leg": DEALS_PER_LEG, "strata_per_mirror": STRATA,
                          "salt": SALT, "recipe": DRAW_RECIPE, "holdout_legs": list(HOLDOUT_LEGS),
                          "policy": policy},
            "source_legs": provenance,
            "fit_disjointness": {"fit_legs": list(range(1, 9)), "fit_deals": 8 * CLUSTERS_PER_LEG,
                                 "fit_unique_keys": len(fit_keys), "selected_keys": len(keys), "overlap": 0}}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fleet", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    result = prepare(args.fleet.resolve(), releases.load(55)["bot_name"])
    raw = (json.dumps(result, indent=2, sort_keys=True) + "\n").encode()
    with args.out.open("xb") as out:
        out.write(raw)
    print(json.dumps({"cohort_sha256": hashlib.sha256(raw).hexdigest(),
                      "deals": len(result["clusters"]),
                      "selected_positions": len(result["clusters"]) * 2 * STRATA,
                      "fit_disjointness": result["fit_disjointness"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
