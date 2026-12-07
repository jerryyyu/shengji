"""Stream a completed RT6 leg's declaration ballots from its sealed sidecars."""

from collections import OrderedDict
import copy
from dataclasses import dataclass
from hashlib import sha256
import json
import math
from pathlib import Path

from ..harvest.rebuild import deck_from_seed
from ..harvest.trajectory import MANIFEST_SCHEMA, SHARD_SCHEMA, round_mix_draw
from .data import deal_key

ACTOR_FIELDS = frozenset({
    "seat", "final", "trump_rank", "banker", "hand", "hand_sizes",
    "declaration", "declarations", "passed",
})
_SIDECAR_CACHE_LIMIT = 64
_SIDECAR_CACHE: OrderedDict[tuple[str, str, int, int, str, str], tuple] = OrderedDict()


def read_excluded_keys(path, digest):
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError("expected a regular declare holdout key file")
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError("declare holdout key digest differs")
    keys = raw.decode("ascii").splitlines()
    if (not keys or len(keys) != len(set(keys))
            or any(len(key) != 69 or not key.startswith("deck:")
                   or any(c not in "0123456789abcdef" for c in key[5:]) for key in keys)):
        raise ValueError("invalid declare holdout deal keys")
    return set(keys)


def _read_pinned_bytes(path: Path, digest: str) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"{path.name}: expected a regular label source file")
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError(f"{path.name}: label source digest differs")
    return raw


def _read_pinned(path, digest):
    return json.loads(_read_pinned_bytes(path, digest))


def _load_verified_sidecar(raw: bytes, key: tuple[str, str, int, int, str, str]) -> tuple:
    cached = _SIDECAR_CACHE.get(key)
    if cached is not None:
        _SIDECAR_CACHE.move_to_end(key)
        return cached
    _, run_id, index, seed, model_sha, draw_trump = key
    side = json.loads(raw)
    if (side["schema"], side["run_id"], side["cluster"], side["seed"]) != (
            SHARD_SCHEMA, run_id, index, seed):
        raise ValueError("RT6 declaration sidecar identity differs")
    capture = side.get("declare_teacher")
    if not isinstance(capture, dict) or capture.get("model_sha") != model_sha:
        raise ValueError("RT6 declaration sidecar teacher differs")
    mirrors = capture["rounds"]
    if ([(entry["mirror"], entry["seed"]) for entry in mirrors] != [(0, seed), (1, seed)]
            or any(not _valid_number(entry["seconds"]) or entry["seconds"] < 0 for entry in mirrors)):
        raise ValueError("RT6 declaration mirror coverage differs")
    parsed = [_checked_rows(entry["rows"], draw_trump) for entry in mirrors]
    cached = (tuple(parsed[0] + parsed[1]), (len(parsed[0]), len(parsed[1])),
              sum(entry["seconds"] for entry in mirrors))
    _SIDECAR_CACHE[key] = cached
    if len(_SIDECAR_CACHE) > _SIDECAR_CACHE_LIMIT:
        _SIDECAR_CACHE.popitem(last=False)
    return cached


def _valid_number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _checked_rows(rows, rank):
    if not isinstance(rows, list):
        raise ValueError("invalid declaration ballot tape")
    for row in rows:
        actor = row["actor"]
        if (set(actor) != ACTOR_FIELDS or actor["trump_rank"] != rank
                or type(actor["seat"]) is not int or not 0 <= actor["seat"] < 4
                or type(actor["final"]) is not bool):
            raise ValueError("invalid declaration actor view")
        candidates, values = row["candidates"], row["values"]
        if (not isinstance(candidates, list) or not candidates or not isinstance(values, list)
                or len(candidates) != len(values) or not all(map(_valid_number, values))
                or any(not isinstance(candidate, dict) or set(candidate) != {"banker", "trump", "cards"}
                       for candidate in candidates)
                or row["choice"] not in {candidate["cards"] for candidate in candidates}):
            raise ValueError("invalid candidate-aligned W64 targets")
    return rows


@dataclass(frozen=True)
class Leg:
    store: Path
    manifest: dict
    model_sha: str
    draws: tuple
    keys: tuple[str, ...]

    def read(self, index, *, before_read=lambda: None):
        shard = self.manifest["shards"][index]
        seed = self.manifest["seed0"] + index
        relative = f"shards/cluster-{index:06d}.json"
        if (shard["cluster"], shard["seed"], shard["sidecar"]) != (index, seed, relative):
            raise ValueError("RT6 declaration sidecar inventory differs")
        before_read()
        raw = _read_pinned_bytes(self.store / relative, shard["sidecar_sha256"])
        rows, counts, secs = _load_verified_sidecar(
            raw, (shard["sidecar_sha256"], self.manifest["run_id"], index, seed,
                  self.model_sha, self.draws[index][0]),
        )
        return dict(seed=seed, key=self.keys[index], rows=copy.deepcopy(list(rows)),
                    mirror_counts=list(counts), teacher_seconds=secs)


def open_leg(store, terminal, terminal_sha, *, model_sha, excluded_keys=(), before_read=lambda: None):
    """Verify leg identity and derive its ordered keys before opening any sidecar."""
    store, terminal = Path(store), Path(terminal)
    if store.is_symlink() or (store / "shards").is_symlink():
        raise ValueError("linked trajectory store")
    before_read()
    end = _read_pinned(terminal, terminal_sha)
    if (end.get("status"), end.get("returncode"), end.get("lock_retained")) != ("completed", 0, False):
        raise ValueError("RT6 leg is incomplete")
    seal = end["leg_seal"]
    before_read()
    manifest = _read_pinned(store / "manifest.json", seal["manifest_sha256"])
    config = manifest["config"]
    teacher = config.get("declare_teacher")
    seed0, count, shards = manifest["seed0"], manifest["clusters"], manifest["shards"]
    if (manifest["schema"] != MANIFEST_SCHEMA or type(count) is not int or count < 1
            or manifest["run_id"] != seal["run_id"] or config["run_id"] != seal["run_id"]
            or manifest["rounds"] != seal["rounds"] or manifest["rounds"] != count * 2
            or seed0 != seal["seed0"] or seed0 != config["seed0"] or len(shards) != count
            or not isinstance(teacher, dict) or teacher.get("model_sha") != model_sha):
        raise ValueError("RT6 label cohort or teacher identity differs")

    draws = tuple(round_mix_draw(config["round_mix"], seed0, index) for index in range(count))
    keys = tuple(deal_key(deck_from_seed(rank, banker, seed0 + index))
                 for index, (rank, banker) in enumerate(draws))
    if len(set(keys)) != count or set(keys).intersection(excluded_keys):
        raise ValueError("RT6 labels contain a duplicate or excluded deal")
    return Leg(store, manifest, model_sha, draws, keys)


def iter_deals(store, terminal, terminal_sha, *, model_sha, excluded_keys=(), before_read=lambda: None):
    """Yield both mirrors per deal for either the frozen or joint training path."""
    leg = open_leg(store, terminal, terminal_sha, model_sha=model_sha,
                   excluded_keys=excluded_keys, before_read=before_read)
    for index in range(len(leg.keys)):
        yield leg.read(index, before_read=before_read)
