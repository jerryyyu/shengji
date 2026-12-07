"""S212 generality check: paired seat-swapped duels between served releases and fixed anchors.

Test 1 (transitivity) plays release 56 against release 52 directly; test 2 (fixed anchors) plays each
of releases 50, 52, 55 and 56 against SmartBot (`smart`) and against `mc-strong` on one shared cohort
of deals, so release differences against an anchor are paired by deal.  Every deal is the S170
rank-mixed round plan, both mirrors, under the 300 s per-mirror play cap (`duel.play_deal`).

A release side is built from its committed manifest (`server/releases/r<N>.json`) with the packages
mapped to verified local copies, as S198 builds its historical sides.  Because the duel plays the
whole round inside one side's process environment, every decision of every bot here runs under its
OWN side's environment (`ScopedBot`): two releases (or a release and an anchor) never share
build-time or decision-time switches.  Anchors carry no environment and no serving records.

    python -m dev.s212.generality run --root DIR --pairing T1 [--pairing ...] --package-dir D ...
        --workers N [--rehearsal]

writes one sealed slot per (pairing, seed) under ``DIR/slots/<pairing>/<seed>.json`` (skipping slots
already sealed, so a stopped run resumes), then ``DIR/terminal.json`` with the slot digests once every
reserved slot of every requested pairing exists.
"""
import argparse
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import ExitStack, contextmanager
from hashlib import sha256
import json
import multiprocessing
import os
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
for _path in (ROOT / "server", ROOT / "dev/s170", ROOT):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from shengji import releases, seeds  # noqa: E402
from shengji.eval import served_config  # noqa: E402
from shengji.ai import registry as bot_registry  # noqa: E402
from shengji.engine import fast, rules_profile  # noqa: E402

import duel  # noqa: E402  (dev/s170, put on the path above)

SLOT_SCHEMA = "s212-deal-v1"
TERMINAL_SCHEMA = "s212-terminal-v1"
PLAY_CAP_SECONDS = 300
ANCHORS = ("smart", "mc-strong")
RELEASES = (50, 52, 55, 56)
T1_WINDOW = "s212-transitivity-3120000000"
T2_WINDOW = "s212-anchors-3120010000"
REHEARSAL_WINDOW = "s212-rehearsal-3120020000"
#: pairing -> (exploiter, defender, window); the exploiter's levels per round are the score
PAIRINGS = {
    "T1": (56, 52, T1_WINDOW),
    **{f"A{release}-{anchor}": (release, anchor, T2_WINDOW) for anchor in ANCHORS for release in RELEASES},
}
#: the run order: the transitivity duel, then the anchors (SmartBot first: cheapest)
ORDER = tuple(PAIRINGS)
REHEARSAL_DEALS = 2


class S212Error(ValueError):
    pass


def reservation(pairing: str, registry: Path | None = None, *, rehearsal: bool = False) -> tuple[int, int]:
    """``(seed0, deals)`` of a pairing's registered screen window (the rehearsal window's first deals)."""
    if pairing not in PAIRINGS:
        raise S212Error(f"unknown pairing {pairing!r}")
    name = REHEARSAL_WINDOW if rehearsal else PAIRINGS[pairing][2]
    registry = seeds.load(registry or seeds.DEFAULT_REGISTRY)
    entry = seeds.find(registry, name)
    if entry is None or entry["purpose"] != "screen" or type(entry["seed0"]) is not int \
            or type(entry["clusters"]) is not int:
        raise S212Error(f"{name} is not a registered screen window")
    if seeds.overlaps(registry, entry["seed0"], entry["clusters"], purposes=("trajectory",)):
        raise S212Error(f"{name} overlaps a registered training trajectory")
    return entry["seed0"], (REHEARSAL_DEALS if rehearsal else entry["clusters"])


def manifest(release: int) -> tuple[dict[str, Any], str]:
    path = releases.manifest_path(release)
    raw = path.read_bytes()
    loaded = json.loads(raw)
    releases.validate(loaded)
    if loaded["release"] != release:
        raise S212Error(f"{path} is not release {release}")
    return loaded, sha256(raw).hexdigest()


def _no_declare_gate(*_args: object, **_kwargs: object) -> tuple[None, bool]:
    """An anchor's declare gate: it never admits a serving declaration (the anchor declares by its own rule)."""
    return None, False


class ScopedBot:
    """A bot whose decisions run under its own side's process environment.

    Every attribute is the wrapped bot's; the decision entry points are wrapped so each call sees
    exactly ``env``.  Anchors also gain the serving surface the duel reads (no declare gate, no
    records), so their declarations, burials and plays are the anchor's own."""

    _SCOPED = ("decide_declare", "decide_bury", "decide_play", "declare_gate", "observe_public")

    def __init__(self, bot: Any, env: Mapping[str, str], *, anchor: bool) -> None:  # noqa: ANN401
        object.__setattr__(self, "_bot", bot)
        object.__setattr__(self, "_env", dict(env))
        object.__setattr__(self, "_anchor", anchor)

    def __getattr__(self, name: str) -> Any:  # noqa: ANN401
        bot = object.__getattribute__(self, "_bot")
        anchor = object.__getattribute__(self, "_anchor")
        if anchor and name == "declare_gate":
            return _no_declare_gate
        if anchor and name in ("last_declare_record", "last_decision_record", "last_bury_record") \
                and not hasattr(bot, name):
            return None
        value = getattr(bot, name)
        if name in self._SCOPED and callable(value):
            env = object.__getattribute__(self, "_env")

            def scoped(*args: Any, **kwargs: Any) -> Any:  # noqa: ANN401
                with served_config.process_env(env):
                    return value(*args, **kwargs)
            return scoped
        return value

    def __setattr__(self, name: str, value: object) -> None:
        # `unittest.mock.patch.object` installs the duel's declare observer on the wrapper itself
        object.__setattr__(self, name, value)

    def __delattr__(self, name: str) -> None:
        object.__delattr__(self, name)


class ReleaseSide:
    """One served release built from its manifest, every package mapped to a verified local copy."""

    def __init__(self, release: int, directories: Iterable[Path | str]) -> None:
        loaded, digest = manifest(release)
        paths = {}
        for directory in directories:
            paths.update(releases.package_paths(loaded, Path(directory).resolve()))
        if missing := sorted(set(loaded["packages"]) - set(paths)):
            raise S212Error(f"R{release} is missing local packages: {missing}")
        self.release, self.manifest_sha256, self.anchor = release, digest, False
        self.env = releases.local_env(loaded, paths)
        self.name = self.env["SHENGJI_BOT"]
        if self.name != loaded["bot_name"]:
            raise S212Error(f"R{release} env names {self.name!r}, not the manifest bot")
        with served_config.process_env(self.env):
            built, _ = served_config.build_served_bot(self.env, seed=0, expected_name=self.name)
        if built != self.name or served_config.registry_name(self.env) != self.name:
            raise S212Error(f"R{release} does not register its served name")

    def identity(self) -> dict[str, Any]:
        return {"kind": "release", "release": self.release, "name": self.name, "manifest_sha256": self.manifest_sha256}

    def make(self, seed: int) -> ScopedBot:
        with served_config.process_env(self.env):
            bot = bot_registry.make_bot(self.name, seed=seed)
        if bot.policy_name != self.name:
            raise S212Error(f"bot is {bot.policy_name!r}, not {self.name!r}")
        return ScopedBot(bot, self.env, anchor=False)


class AnchorSide:
    """A fixed registry baseline: no packages and no serving switches (``SHENGJI_PV_*`` cleared)."""

    def __init__(self, name: str) -> None:
        if name not in ANCHORS:
            raise S212Error(f"unknown anchor {name!r}")
        self.name, self.anchor = name, True
        self.env = {"SHENGJI_FAST": os.environ.get("SHENGJI_FAST", "")}

    def identity(self) -> dict[str, Any]:
        return {"kind": "anchor", "name": self.name}

    def make(self, seed: int) -> ScopedBot:
        with served_config.process_env(self.env):
            bot = bot_registry.make_bot(self.name, seed=seed)
        return ScopedBot(bot, self.env, anchor=True)


Side = ReleaseSide | AnchorSide


def build_side(member: int | str, directories: Iterable[Path | str]) -> Side:
    return AnchorSide(member) if isinstance(member, str) else ReleaseSide(member, directories)


_SIDES: dict[tuple[str, tuple[str, ...]], tuple[Side, Side]] = {}


def sides(pairing: str, directories: Iterable[Path | str]) -> tuple[Side, Side]:
    """``(defender, exploiter)`` of a pairing, built once per worker process."""
    directories = tuple(str(d) for d in directories)
    key = (pairing, directories)
    if key not in _SIDES:
        exploiter, defender, _ = PAIRINGS[pairing]
        _SIDES[key] = (build_side(defender, directories), build_side(exploiter, directories))
    return _SIDES[key]


def slot_path(root: Path | str, pairing: str, seed: int) -> Path:
    return Path(root) / "slots" / pairing / f"{seed}.json"


def publish(path: Path, record: Mapping[str, Any]) -> str:
    raw = (json.dumps(record, allow_nan=False, sort_keys=True) + "\n").encode()
    temporary = path.with_suffix(".tmp")
    temporary.write_bytes(raw)
    os.replace(temporary, path)
    return sha256(raw).hexdigest()


Task = tuple[str, str, int, int, tuple[str, ...]]


def play_slot(task: Task) -> tuple[str, int, str]:
    """Play both mirrors of one reserved deal and seal its slot; a fault is sealed too, never raised."""
    root, pairing, seed, seed0, directories = task
    path = slot_path(root, pairing, seed)
    if path.exists():
        return pairing, seed, "kept"
    defender, exploiter = sides(pairing, directories)
    identity = {"schema": SLOT_SCHEMA, "pairing": pairing, "seed": seed, "seed0": seed0,
                    "sides": {"ex": exploiter.identity(), "def": defender.identity()}}
    try:
        mirrors = duel.play_deal(seed, seed0, defender, exploiter, PLAY_CAP_SECONDS, record_tricks=True,
                                 record_deal=True)
        record = dict(identity, status="complete", mirrors=mirrors)
    except Exception as exc:  # noqa: BLE001  (any fault is evidence for the reader, sealed with its seed)
        record = dict(identity, status="fault", error=type(exc).__name__, detail=str(exc)[:500])
    publish(path, record)
    return pairing, seed, record["status"]


@contextmanager
def _pool(workers: int) -> Iterator[Any]:
    context = multiprocessing.get_context("spawn")
    with context.Pool(workers, maxtasksperchild=200) as pool:
        yield pool


def run(root: Path | str, pairings: Iterable[str], directories: Iterable[Path | str], *, workers: int,  # noqa: PLR0913
        rehearsal: bool = False, registry: Path | None = None,
        progress: Callable[..., object] = print) -> dict[str, Any]:
    root = Path(root)
    directories = tuple(str(d) for d in directories)
    tasks: list[Task] = []
    plan: list[dict[str, Any]] = []
    for pairing in pairings:
        seed0, deals = reservation(pairing, registry, rehearsal=rehearsal)
        (root / "slots" / pairing).mkdir(parents=True, exist_ok=True)
        plan.append({"pairing": pairing, "seed0": seed0, "deals": deals})
        tasks += [(str(root), pairing, seed, seed0, directories)
                  for seed in range(seed0, seed0 + deals)]
    progress(json.dumps({"event": "plan", "rehearsal": rehearsal, "workers": workers, "plan": plan}), flush=True)
    done = 0
    with ExitStack() as stack:
        # one worker plays in this process (tests, probes); more use a spawned pool
        results = map(play_slot, tasks) if workers == 1 else \
            stack.enter_context(_pool(workers)).imap_unordered(play_slot, tasks, chunksize=1)
        for pairing, seed, status in results:
            done += 1
            if status == "fault" or done % 25 == 0 or done == len(tasks):
                progress(json.dumps({"event": "slot", "pairing": pairing, "seed": seed, "status": status,
                                         "done": done, "total": len(tasks)}), flush=True)
    return seal(root, plan, rehearsal=rehearsal)


def seal(root: Path, plan: list[dict[str, Any]], *, rehearsal: bool) -> dict[str, Any]:
    """Write ``terminal.json`` once every planned slot exists: their digests, no outcome."""
    digests: dict[str, str] = {}
    for entry in plan:
        for seed in range(entry["seed0"], entry["seed0"] + entry["deals"]):
            path = slot_path(root, entry["pairing"], seed)
            if not path.is_file():
                raise S212Error(f"slot {entry['pairing']}/{seed} is missing; not sealed")
            digests[f"{entry['pairing']}/{seed}"] = sha256(path.read_bytes()).hexdigest()
    manifest_raw = json.dumps(digests, sort_keys=True).encode()
    terminal = {"schema": TERMINAL_SCHEMA, "rehearsal": rehearsal, "plan": plan, "slots": len(digests),
                    "slots_sha256": sha256(manifest_raw).hexdigest(), "digests": digests}
    path = Path(root) / "terminal.json"
    if path.exists():
        raise S212Error(f"{path} already exists")
    publish(path, terminal)
    return terminal


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    go = sub.add_parser("run")
    go.add_argument("--root", type=Path, required=True)
    go.add_argument("--pairing", action="append", choices=ORDER, required=True)
    go.add_argument("--package-dir", type=Path, action="append", required=True)
    go.add_argument("--workers", type=int, required=True)
    go.add_argument("--rehearsal", action="store_true")
    go.add_argument("--registry", type=Path)
    args = parser.parse_args(argv)
    if not fast.is_active():
        parser.error("S212 requires the compiled engine (SHENGJI_FAST=1)")
    if rules_profile.active() != rules_profile.DEFAULT or rules_profile.requested() != rules_profile.DEFAULT:
        parser.error("S212 requires the default rules")
    if args.workers < 1:
        parser.error("--workers must be positive")
    if len(set(args.pairing)) != len(args.pairing):
        parser.error("a pairing is listed twice")
    terminal = run(args.root, args.pairing, args.package_dir, workers=args.workers, rehearsal=args.rehearsal,
                   registry=args.registry)
    print(json.dumps({"event": "sealed", "slots": terminal["slots"], "slots_sha256": terminal["slots_sha256"]}),
          flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
