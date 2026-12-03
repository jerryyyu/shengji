"""Publish a terminal for a finished paired screen tape under its reviewed reservation."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

if __package__:
    from . import screen_readout as contract
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import screen_readout as contract


def seal(root, *, arm, reader, reservation_sha256, max_slot_bytes):
    """Bind finished producer bytes without evaluating either arm's outcomes."""
    if max_slot_bytes < 1:
        raise ValueError("maximum slot size must be positive")
    root = contract._canonical(root, directory=True)
    terminal_path = root / "terminal.json"
    if os.path.lexists(terminal_path):
        raise FileExistsError(terminal_path)
    if os.path.lexists(root / "HOLD"):
        raise ValueError("producer HOLD")
    reservation, _ = contract._reserved(root, arm, reader, reservation_sha256)

    digest = hashlib.sha256()
    seed0, deals = reservation["seed0"], reservation["deals"]
    total_bytes = longest = 0
    path = contract._canonical(root / contract.SLOT_NAME)
    with path.open("rb") as stream:
        initial = os.fstat(stream.fileno())
        for seed in range(seed0, seed0 + deals):
            line = stream.readline(max_slot_bytes + 1)
            if not line or not line.endswith(b"\n") or len(line) > max_slot_bytes:
                raise ValueError(f"missing, truncated or oversized producer slot at seed {seed}")
            slot = contract._object(line, "producer slot")
            expected = dict(schema=contract.screen_duel.SCHEMA, arm=arm, kind=contract.screen_duel.KIND,
                            seed=seed, seed0=seed0)
            if (any(type(slot.get(key)) is not type(value) or slot[key] != value
                    for key, value in expected.items())
                    or slot.get("status") not in ("complete", "fault")):
                raise ValueError(f"unexpected producer slot at seed {seed}")
            digest.update(line)
            total_bytes += len(line)
            longest = max(longest, len(line))
        if stream.read(1):
            raise ValueError("producer tape exceeds the reserved seed range")
        final = path.lstat()
        if (not os.path.samestat(initial, final) or initial.st_size != total_bytes
                or final.st_size != total_bytes or final.st_mtime_ns != initial.st_mtime_ns):
            raise ValueError("producer tape changed while sealing")

    terminal = contract.terminal_identity(reservation, reservation_sha256)
    terminal.update(slots_sha256=digest.hexdigest(), slots_bytes=total_bytes, max_slot_bytes=longest)
    raw = (json.dumps(terminal, sort_keys=True) + "\n").encode()
    with tempfile.NamedTemporaryFile(dir=root, prefix=".terminal-") as pending:
        pending.write(raw)
        pending.flush()
        os.fsync(pending.fileno())
        if os.path.lexists(root / "HOLD"):
            raise ValueError("producer HOLD")
        os.link(pending.name, terminal_path)
    return contract._sha(raw)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--arm", required=True, choices=contract.screen_duel.SCREEN_ARMS)
    parser.add_argument("--reader", required=True)
    parser.add_argument("--reservation-sha256", required=True)
    parser.add_argument("--max-slot-bytes", required=True, type=int)
    args = parser.parse_args(argv)
    try:
        pin = seal(args.root, arm=args.arm, reader=args.reader,
                   reservation_sha256=args.reservation_sha256, max_slot_bytes=args.max_slot_bytes)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(f"S175 terminal refused: {exc}", file=sys.stderr)
        return 3
    print(pin)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
