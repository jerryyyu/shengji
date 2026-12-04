"""Collect and validate BD64 timing in an isolated Fly guest."""
import json
from hashlib import file_digest
import os
from pathlib import Path
import resource
import shutil
import sys
from time import perf_counter

root = Path(__file__).resolve().parent
sys.path[:0] = [str(root / "dev/s170"), "/app/server", str(root / "server"), str(root)]
import bd64_timing as timing
from shengji import releases, seeds
from shengji.ai import belief_numpy
from shengji.engine import fast
from shengji.eval import served_config

APP = "shengji-bd64-ewr-dec03"
WINDOWS = {"rehearsal": ("s170-bd64-fly-rehearsal-dec03", 2940900000, 4),
           "timing": ("s170-bd64-fly-timing-dec03", 2940900004, 160)}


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


def main(phase):
    if sys.platform != "linux" or os.environ.get("FLY_APP_NAME") != APP or not os.environ.get("FLY_MACHINE_ID"):
        raise ValueError("wrong guest identity")
    if not fast.is_active() or belief_numpy._native_erf is None:
        raise ValueError("compiled engine and native scorer are required")
    window, seed0, deals = WINDOWS[phase]
    entry = seeds.find(seeds.load(root / "server/runs/seed_windows.json"), window)
    if entry is None or (entry["purpose"], entry["seed0"], entry["clusters"]) != ("screen", seed0, deals):
        raise ValueError("exact reserved phase window required")
    releases.RELEASES_DIR = root / "server/releases"
    served_config.FLY_TOML = root / "fly.toml"

    start = perf_counter()
    free_before = shutil.disk_usage(root).free
    tape = root / "tape.jsonl"
    hold = root / "launcher.HOLD"
    status = "collect_failed"
    try:
        timing.main(["collect", "--seed0", str(seed0), "--deals", str(deals),
                     "--tape", str(tape), "--hold", str(hold), "--inputs", str(root / "models")])
        status = "validation_failed"
        tape_sha = digest(tape)
        if hold.exists() or hold.is_symlink():
            raise ValueError("HOLD before timing read")
        with tape.open() as stream:
            result = timing.summarize((json.loads(line) for line in stream), seed0, deals)
        status = "validated"
    finally:
        metrics = resource_metrics(phase, seed0, tape, start, free_before)
        with (root / "resources.json").open("x") as stream:
            json.dump(dict(metrics, status=status), stream, allow_nan=False, sort_keys=True)
            stream.write("\n")
    result.update(metrics, tape_sha256=tape_sha)
    with (root / "result.json").open("x") as stream:
        json.dump(result, stream, allow_nan=False, sort_keys=True)
        stream.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
