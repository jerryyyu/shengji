"""Index a trajectory tape and replay only the requested round."""

import json
from os import fstat


def indexed_records(source, offsets, digest):
    """Stream selection records and index all play offsets for later replay."""
    position = 0
    for line in source:
        digest.update(line)
        if line.strip():
            row = json.loads(line)
            if row["decision_kind"] == "play":
                group = row["source_ref"].rsplit(":", 2)[0]
                offsets[group].append(position)
            yield row
        position += len(line)


def read_round(source, offsets):
    rows = []
    for position in offsets:
        source.seek(position)
        rows.append(json.loads(source.readline()))
    return rows


def file_version(source):
    version = fstat(source.fileno())
    return version.st_size, version.st_mtime_ns, version.st_ctime_ns
