"""Seal the CPU observation from the same Fly guest clock as its terminal."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

from bd64_fly_cohort import steal


def parse_samples(raw):
    rows = [line.split() for line in raw.splitlines() if line.strip()]
    if len(rows) % 2:
        raise ValueError("torn Fly CPU sample")
    samples = []
    for stamp, counters in zip(rows[::2], rows[1::2], strict=True):
        if len(stamp) != 1 or len(counters) < 9 or counters[0] != "cpu":
            raise ValueError("malformed Fly CPU sample")
        samples.append([int(stamp[0]), *map(int, counters[1:9])])
    return samples


def validate(witness, machine, terminal_sha256, receipt):
    if (witness.keys() != {"machine", "terminal_sha256", "samples"}
            or witness["machine"] != machine or witness["terminal_sha256"] != terminal_sha256):
        raise ValueError("Fly CPU witness belongs to a different shard terminal")
    if not {"started_epoch", "finished_epoch"} <= receipt.keys():
        raise ValueError("Fly CPU acceptance requires the guest capture epochs")
    return steal(witness["samples"], receipt["started_epoch"], receipt["finished_epoch"])


def seal(directory, machine, sample_path):
    terminal = (directory / "producer.done").read_bytes()
    raw_receipt = (directory / "receipt.json").read_bytes()
    if terminal.split()[-2:] != [sha256(raw_receipt).hexdigest().encode(), b"rc=0"]:
        raise ValueError("Fly CPU witness requires the successful guest terminal and its receipt")
    receipt = json.loads(raw_receipt)
    if receipt["machine"] != machine:
        raise ValueError("Fly CPU witness requires the producing guest receipt")
    terminal_sha256 = sha256(terminal).hexdigest()
    witness = dict(machine=machine, terminal_sha256=terminal_sha256, samples=parse_samples(sample_path.read_text()))
    validate(witness, machine, terminal_sha256, receipt)
    raw = (json.dumps(witness, sort_keys=True) + "\n").encode()
    with (directory / "cpu-observation.json").open("xb") as stream:
        stream.write(raw)
    return sha256(raw).hexdigest()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("machine")
    parser.add_argument("samples", type=Path)
    args = parser.parse_args()
    print(seal(args.directory, args.machine, args.samples))
