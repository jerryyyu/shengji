"""S167 admission on the Mini: the canonical fleet queue, read directly (it lives on this host), and the load.

    s167_admission.py queue QUEUE_JSON HOST QUEUE_ID LAUNCHER IDENTITY
        exit 0 (printing the file's sha256) only when the queue file is a regular file (not a symlink, at most
        1 MB), ``hosts.HOST`` is a list of entries, none of them ``running``, and the first non-filler entry is
        this lane's one explicit entry: id QUEUE_ID, state ``released``, kind ``screen``, sha IDENTITY, no
        ``blocked_on``, launcher empty or LAUNCHER; no other entry carries the id or the sha.  An empty queue
        refuses: admission needs the explicit release.  These are `dev/s170/admission.py queue`'s rules with
        the live file in place of the Ultra's copied snapshot, so there is no snapshot age to check.
    s167_admission.py load MAX
        exit 0 only when the 5-minute load average is at most MAX (prints the three averages).
"""
import hashlib
import json
import os
import re
import sys
from pathlib import Path

MAX_BYTES = 1_000_000


class Refused(Exception):
    pass


def queue(path, host, queue_id, launcher, identity):
    """The queue file's sha256 when it releases exactly this lane first on ``host``; else Refused."""
    try:
        p = Path(path)
        if p.is_symlink() or not p.is_file() or p.stat().st_size > MAX_BYTES:
            raise Refused(f"queue file missing or unreadable: {path}")
        raw = p.read_bytes()
        lanes = json.loads(raw)["hosts"][host]
        if not isinstance(lanes, list) or any(not isinstance(l, dict) for l in lanes):
            raise Refused(f"queue hosts.{host} is not a list of entries")
        if any(l.get("state") == "running" for l in lanes):
            raise Refused(f"queue has a running {host} entry: {[l.get('id') for l in lanes if l.get('state') == 'running']}")
        mine = [l for l in lanes if l.get("id") == queue_id or l.get("sha") == identity]
        if len(mine) != 1:
            raise Refused(f"queue names this lane's id or identity {len(mine)} times (exactly one explicit entry needed)")
        candidates = [l for l in lanes if not l.get("filler")]
        if not candidates or candidates[0] is not mine[0]:
            raise Refused(f"this lane is not the first non-filler {host} entry: {[l.get('id') for l in candidates[:3]]}")
        entry = mine[0]
        if (tuple(entry.get(k) for k in ("id", "state", "kind", "sha")) != (queue_id, "released", "screen", identity)
                or entry.get("blocked_on") or entry.get("launcher") not in (None, "", launcher)):
            raise Refused(f"the queue entry does not release this exact packet: "
                          f"{ {k: entry.get(k) for k in ('id', 'state', 'kind', 'sha', 'blocked_on', 'launcher')} }")
    except Refused:
        raise
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise Refused(f"queue file unreadable: {exc!r}")
    return hashlib.sha256(raw).hexdigest(), f"queue releases {queue_id} first on {host}"


def load(maximum, getloadavg=os.getloadavg):
    loads = tuple(getloadavg())
    text = f"load1={loads[0]:.2f} load5={loads[1]:.2f} load15={loads[2]:.2f}"
    if not loads[1] <= maximum:
        raise Refused(f"5-minute load {loads[1]:.2f} is above {maximum} ({text})")
    return text


def main(argv):
    try:
        if argv[:1] == ["queue"] and len(argv) == 6:
            if not re.fullmatch("[0-9a-f]{64}", argv[5]):
                raise Refused("identity is not 64 hex")
            digest, message = queue(*argv[1:])
            print(f"{message} queue_sha256={digest}")
        elif argv[:1] == ["load"] and len(argv) == 2:
            print(load(float(argv[1])))
        else:
            print("usage: s167_admission.py queue QUEUE_JSON HOST QUEUE_ID LAUNCHER IDENTITY | load MAX", file=sys.stderr)
            return 2
    except Refused as exc:
        print(f"REFUSED: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
