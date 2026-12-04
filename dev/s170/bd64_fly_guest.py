"""Collect and validate BD64 timing in an isolated Fly guest."""
import argparse
import json
from hashlib import file_digest
import os
from pathlib import Path
import resource
import shutil
import sys
from time import perf_counter, time

root = Path(__file__).resolve().parent
sys.path[:0] = [str(root / "dev/s170"), "/app/server", str(root / "server"), str(root)]
import bd64_fly_cohort as cohort
import bd64_timing as timing
from shengji import releases, seeds
from shengji.ai import belief_numpy
from shengji.engine import fast
from shengji.eval import served_config

APP = "shengji-bd64-ewr-dec03"
WINDOWS = {"rehearsal": ("s170-bd64-fly-rehearsal-dec03", 2940900000, 4),
           "timing": ("s170-bd64-fly-timing-dec03", 2940900004, 160),
           "rt5-rehearsal": ("s175-rt5-ubv-fly-paced-canary", 2941150000, 4),
           cohort.PHASE: (cohort.WINDOW, cohort.SEED0, cohort.DEALS)}


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def resource_metrics(phase, seed0, tape, start, free_before):
    usage = resource.getrusage(resource.RUSAGE_SELF)
    metrics = dict(phase=phase, seed0=seed0, tape_bytes=tape.stat().st_size if tape.is_file() else None,
                   wall_seconds=perf_counter() - start, cpu_seconds=usage.ru_utime + usage.ru_stime,
                   max_rss_kib=usage.ru_maxrss, free_before_bytes=free_before,
                   free_after_bytes=shutil.disk_usage(root).free)
    cgroup = Path("/sys/fs/cgroup")
    for key, name in (("cgroup_cpu", "cpu.max"), ("cgroup_memory_max", "memory.max"),
                      ("cgroup_memory_peak", "memory.peak")):
        path = cgroup / name
        if path.is_file():
            metrics[key] = path.read_text().strip()
    return metrics


def main(phase, *, human_turn_seconds=0, start_index=0, count=None, map_sha256=None):
    if sys.platform != "linux" or os.environ.get("FLY_APP_NAME") != APP or not os.environ.get("FLY_MACHINE_ID"):
        raise ValueError("wrong guest identity")
    if not fast.is_active() or belief_numpy._native_erf is None:
        raise ValueError("compiled engine and native scorer are required")
    timing._validate_cadence(human_turn_seconds)
    machine = os.environ["FLY_MACHINE_ID"]
    if phase == cohort.PHASE:
        plan = cohort.load_map(root / "cohort-map.json", map_sha256)
        if (human_turn_seconds != cohort.PACE or plan["bundle_sha256"] != digest(root / "bundle.tgz")
                or dict(machine=machine, start=start_index, count=count) not in plan["spans"]):
            raise ValueError("this guest does not own the requested cohort span")
    elif start_index or count is not None or map_sha256 is not None:
        raise ValueError("shard arguments require the cohort phase")
    window, seed0, deals = WINDOWS[phase]
    entry = seeds.find(seeds.load(root / "server/runs/seed_windows.json"), window)
    if entry is None or (entry["purpose"], entry["seed0"], entry["clusters"]) != ("screen", seed0, deals):
        raise ValueError("exact reserved phase window required")
    releases.RELEASES_DIR = root / "server/releases"
    served_config.FLY_TOML = root / "fly.toml"

    started_epoch = int(time())
    start = perf_counter()
    free_before = shutil.disk_usage(root).free
    tape = root / "tape.jsonl"
    hold = root / "launcher.HOLD"
    rt5_pair = root / "rt5-bury-pair.json" if phase in ("rt5-rehearsal", cohort.PHASE) else None
    rt5 = None
    status = "collect_failed"
    try:
        if rt5_pair:
            if human_turn_seconds <= 0:
                raise ValueError("RT5 canary requires a positive human pace")
            pair_bytes = (cohort.pinned_bytes(rt5_pair, plan["pair_sha256"], 8192)
                          if phase == cohort.PHASE else rt5_pair.read_bytes())
            rt5 = timing.rt5_envs([root / "models"], json.loads(pair_bytes))
            baseline, candidate = map(timing.duel.Side, rt5)
            with tape.open("x") as stream:
                for row in timing.collect(seed0, deals, baseline, candidate, hold,
                                          human_turn_seconds=human_turn_seconds, rt5=True,
                                          start=start_index, count=count):
                    print(json.dumps(row, allow_nan=False), file=stream, flush=True)
        else:
            timing.main(["collect", "--seed0", str(seed0), "--deals", str(deals),
                         "--tape", str(tape), "--hold", str(hold), "--inputs", str(root / "models"),
                         "--human-turn-seconds", str(human_turn_seconds)])
        status = "validation_failed"
        tape_sha = digest(tape)
        if hold.exists() or hold.is_symlink():
            raise ValueError("HOLD before timing read")
        with tape.open() as stream:
            result = timing.summarize((json.loads(line) for line in stream), seed0, deals,
                                      human_turn_seconds=human_turn_seconds, rt5_env=rt5,
                                      start=start_index, count=count)
        status = "validated"
    finally:
        metrics = resource_metrics(phase, seed0, tape, start, free_before)
        metrics["human_turn_seconds"] = human_turn_seconds
        with (root / "resources.json").open("x") as stream:
            json.dump(dict(metrics, status=status), stream, allow_nan=False, sort_keys=True)
            stream.write("\n")
    result.update(metrics, tape_sha256=tape_sha)
    if phase == cohort.PHASE:
        result.update(machine=machine, map_sha256=map_sha256, start_index=start_index,
                      started_epoch=started_epoch, finished_epoch=int(time()))
    with (root / "result.json").open("x") as stream:
        json.dump(result, stream, allow_nan=False, sort_keys=True)
        stream.write("\n")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=WINDOWS)
    parser.add_argument("--human-turn-seconds", type=float, default=0)
    parser.add_argument("--start-index", type=int, default=0)
    parser.add_argument("--count", type=int)
    parser.add_argument("--map-sha256")
    args = parser.parse_args()
    raise SystemExit(main(**vars(args)))
