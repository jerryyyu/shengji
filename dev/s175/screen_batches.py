"""Run the reserved screen in bounded chunks, then publish its existing terminal."""
import argparse
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import os
from pathlib import Path
import subprocess
import sys
import tempfile

if __package__:
    from . import screen_readout as contract, screen_seal
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import screen_readout as contract
    import screen_seal


def _producer_args(plan, reservation):
    prefix = plan["producer_prefix"]
    if (not isinstance(prefix, list) or not prefix or prefix[0] != "dev/s175/screen_duel.py"
            or not all(isinstance(arg, str) for arg in prefix)):
        raise ValueError("expected the pinned S175 producer")
    flags = [word for word in prefix[1:] if word.startswith("--")]
    if any("=" in flag or flag in ("--start-seed", "--deals", "--confirmation") for flag in flags):
        raise ValueError("the reservation owns each producer chunk's start and count")
    def required(flag):
        if prefix.count(flag) != 1 or prefix.index(flag) == len(prefix) - 1:
            raise ValueError(f"producer plan needs exactly one {flag} value")
        return prefix[prefix.index(flag) + 1]

    for flag, value in (("--arm", reservation["arm"]), ("--seed0", str(reservation["seed0"]))):
        if required(flag) != value:
            raise ValueError(f"{flag} differs from the reservation")
    directories = [prefix[i + 1] for i, word in enumerate(prefix[:-1]) if word == "--package-dir"]
    if directories != reservation["package_dirs"]:
        raise ValueError("control package paths differ from the reservation")
    options = {}
    if "--rt6-screen-waiver" in flags:
        waiver = required("--rt6-screen-waiver")
        duel = contract.screen_duel
        identity = duel.waiver_identity(confirmation=reservation.get("stage") == "confirmation")
        scope = (waiver, reservation.get("window"), reservation["arm"], reservation.get("rehearsal"))
        if (scope != (identity["window"], identity["window"], duel.RT6_ARM, False)
                or reservation.get("heldout_waiver") != identity):
            raise ValueError("the RT6 waiver differs from the reserved stage and window")
        options.update(rt6_screen_waiver=waiver, confirmation=identity["window"] == duel.RT6_CONFIRM_WINDOW)
    elif "heldout_waiver" in reservation:
        raise ValueError("the producer plan omits the reserved RT6 waiver")
    for flag in ("--source-root", "--heldout-source-root", "--initializer-path", "--r56-initializer-package"):
        if flag in flags:
            options[flag[2:].replace("-", "_")] = Path(required(flag))
    for arm_flag in ("arm-a-only", "arm-b-only"):
        if f"--{arm_flag}" in flags:
            options[arm_flag.replace("-", "_")] = True
    if reservation["arm"] == "B" and reservation.get("fault_policy") and flags.count("--arm-b-only") != 1:
        raise ValueError("the B screen requires its B-only held-out gate")
    fit_flags = ("--r55-inputs-sha256", "--fit-settings-sha256", "--init-sha256", "--baseline-sha256")
    pins = [required(flag) for flag in fit_flags if reservation["arm"] != contract.screen_duel.COMBO_ARM or flag in flags]
    packages = contract.screen_duel.eligible_screen_env(
        Path(required("--out-root")), reservation["arm"], *pins, **options,
    )
    if packages != reservation["package_env"]:
        raise ValueError("eligible candidate package pair differs from the reservation")
    argv = [sys.executable, "-IB", str(contract.screen_duel.ROOT / prefix[0]), *prefix[1:]]
    if reservation.get("stage") == "confirmation":
        argv.append("--confirmation")
    return argv


def _guard(root):
    if os.path.lexists(root / "HOLD"):
        raise ValueError("producer HOLD")


def _chunk(root, argv, start, count, max_slot_bytes):
    _guard(root)
    chunks = root / "chunks"
    # Keep a failed or interrupted attempt. Only a successful return publishes the chunk.
    partial = chunks / f"{start}.partial"
    complete = chunks / f"{start}.jsonl"
    with partial.open("xb") as out, (chunks / f"{start}.stderr").open("xb") as errors:
        rc = subprocess.run([*argv, "--start-seed", str(start), "--deals", str(count)],
                            stdout=out, stderr=errors, stdin=subprocess.DEVNULL, check=False).returncode
        out.flush()
        os.fsync(out.fileno())
    if rc:
        raise ValueError(f"screen chunk at {start} exited {rc}")
    for _ in _chunk_lines(partial, start, count, max_slot_bytes):
        pass
    _guard(root)
    os.link(partial, complete)
    partial.unlink()
    return complete


def _ordered_chunks(root, argv, schedule, workers, max_slot_bytes):
    todo = iter(schedule)
    pending, complete = {}, {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        while True:
            while len(pending) < workers and (part := next(todo, None)) is not None:
                _guard(root)
                seed, count = part
                pending[pool.submit(_chunk, root, argv, seed, count, max_slot_bytes)] = seed
            if not pending:
                break
            done, _ = wait(pending, return_when=FIRST_COMPLETED)
            # Observe every completed failure before scheduling any successors.
            for future in done:
                seed = pending.pop(future)
                complete[seed] = future.result()
                print(f"CHUNK {seed} complete", flush=True)
    return [complete[seed] for seed, _ in schedule]


def _chunk_lines(path, start, count, max_slot_bytes):
    with contract._canonical(path).open("rb") as stream:
        for seed in range(start, start + count):
            line = stream.readline(max_slot_bytes + 1)
            if len(line) > max_slot_bytes or not line.endswith(b"\n"):
                raise ValueError(f"missing, torn or oversized chunk row at {seed}")
            yield line
        if stream.read(1):
            raise ValueError(f"chunk at {start} exceeds its assigned count")


def _assemble(root, paths, schedule, max_slot_bytes):
    """The publisher validates slot identities; assembly preserves their exact bytes."""
    with tempfile.NamedTemporaryFile(dir=root, prefix=".slots-") as out:
        for path, (start, count) in zip(paths, schedule, strict=True):
            _guard(root)
            for line in _chunk_lines(path, start, count, max_slot_bytes):
                out.write(line)
        out.flush()
        os.fsync(out.fileno())
        _guard(root)
        os.link(out.name, root / contract.SLOT_NAME)


def run(root, *, arm, reader, reservation_sha, plan_path, plan_sha, workers, batch, max_slot_bytes):
    if (not 1 <= workers <= 8 or not 1 <= batch <= 100
            or not 1 <= max_slot_bytes <= 1 << 20):
        raise ValueError("invalid producer worker, batch or slot cap")
    root = contract._canonical(root, directory=True)
    _guard(root)
    reservation, _ = contract._reserved(root, arm, reader, reservation_sha)
    plan = contract._sealed_meta(plan_path, plan_sha)
    argv = _producer_args(plan, reservation)
    first = reservation["seed0"]
    stop = first + reservation["deals"]
    schedule = [(start, min(batch, stop - start)) for start in range(first, stop, batch)]
    if any(os.path.lexists(root / name) for name in ("terminal.json", contract.SLOT_NAME)):
        raise FileExistsError("a completed screen publication already exists")
    # The root is single-use. A reviewed continuation would need a separate admission.
    (root / "chunks").mkdir()
    paths = _ordered_chunks(root, argv, schedule, workers, max_slot_bytes)
    _assemble(root, paths, schedule, max_slot_bytes)
    return screen_seal.seal(root, arm=arm, reader=reader, reservation_sha256=reservation_sha,
                            max_slot_bytes=max_slot_bytes)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("root", type=Path)
    parser.add_argument("--arm", choices=contract.screen_duel.SCREEN_ARMS, required=True)
    parser.add_argument("--reader", required=True)
    parser.add_argument("--reservation-sha256", required=True)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--plan-sha256", required=True)
    parser.add_argument("--workers", type=int, required=True)
    parser.add_argument("--batch", type=int, required=True)
    parser.add_argument("--max-slot-bytes", type=int, required=True)
    args = parser.parse_args(argv)
    terminal_sha = run(args.root, arm=args.arm, reader=args.reader, reservation_sha=args.reservation_sha256,
                       plan_path=args.plan, plan_sha=args.plan_sha256, workers=args.workers,
                       batch=args.batch, max_slot_bytes=args.max_slot_bytes)
    print(f"terminal sha256={terminal_sha}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
