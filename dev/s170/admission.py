"""S170 admission on the Ultra: the intended data-loop handoff and the canonical fleet queue.

    admission.py chain STATUS SEALED_LEG HELD_LEG HOLD_PATH [MANIFEST]
        exit 0 only when the chain's latest attempt (after its last ``CHAIN START``) sealed SEALED_LEG
        (``<utc> SEALED_LEG post rc=0 archive_rc=0 extract_rc=0 pin=<64 hex>``), then refused HELD_LEG
        at admission on its HOLD (``REFUSED admit: HOLD/foreign lock: HOLD_PATH``) and stopped there
        (``<utc> STOP HELD_LEG: admission gate rc=<n>``, the file's last line); HOLD_PATH must still exist.
        Any other STOP (a failed leg, another leg, a failed post-process) refuses.  With MANIFEST (the chain's
        ``<sha256>  <spec path>`` list), HELD_LEG must be the line right after SEALED_LEG's, each named once by its
        spec's directory.
    admission.py queue SNAPSHOT SOURCE QUEUE_ID LAUNCHER IDENTITY
        exit 0 (printing the snapshot's sha256) only when the queue snapshot is intact (schema, SOURCE, source
        digest), at most 900 s old (and not more than 120 s in the future), no Ultra entry is running, and the
        first non-filler ``hosts.ultra`` entry is this lane's one explicit entry: id QUEUE_ID, state
        ``released``, kind ``screen``, sha IDENTITY, no ``blocked_on``, launcher empty or LAUNCHER; no other
        entry carries the id or the sha.  An empty queue refuses: admission needs the explicit release.
"""
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

SNAPSHOT_SCHEMA = "claude-fleet-queue-snapshot/1"
MAX_AGE = 900
MAX_FUTURE = 120
UTC = r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ"


class Refused(Exception):
    pass


def successor(manifest, sealed_leg, held_leg):
    try:
        legs = [Path(l.split("  ", 1)[1].strip()).parent.name for l in Path(manifest).read_text().splitlines() if l.strip()]
    except (OSError, IndexError) as exc:
        raise Refused(f"chain manifest unreadable: {exc}")
    if legs.count(sealed_leg) != 1 or legs.count(held_leg) != 1:
        raise Refused(f"{sealed_leg} or {held_leg} is not named exactly once in the chain manifest")
    if legs.index(held_leg) != legs.index(sealed_leg) + 1:
        raise Refused(f"{held_leg} is not the manifest leg after {sealed_leg}")
    return legs.index(held_leg) + 1


def chain(status, sealed_leg, held_leg, hold_path, manifest=None):
    line = successor(manifest, sealed_leg, held_leg) if manifest is not None else None
    try:
        lines = [l for l in Path(status).read_text().splitlines() if l.strip()]
    except OSError as exc:
        raise Refused(f"chain status unreadable: {exc}")
    starts = [i for i, l in enumerate(lines) if re.fullmatch(UTC + r" CHAIN START .*", l)]
    if not starts:
        raise Refused("no CHAIN START in the chain status")
    attempt = lines[starts[-1] + 1:]
    stop = re.fullmatch(UTC + r" STOP (\S+): admission gate rc=([1-9][0-9]*)", attempt[-1] if attempt else "")
    if not stop or stop.group(1) != held_leg:
        raise Refused(f"the chain has not stopped at {held_leg}'s admission (last: {lines[-1][:120]!r})")
    if len(attempt) < 2 or attempt[-2] != f"REFUSED admit: HOLD/foreign lock: {hold_path}":
        raise Refused(f"the stop is not {held_leg}'s HOLD refusal")
    if not os.path.isfile(hold_path):
        raise Refused(f"{hold_path} is gone: the chain may resume")
    sealed = [l for l in attempt if re.fullmatch(
        UTC + " " + re.escape(sealed_leg) + r" post rc=0 archive_rc=0 extract_rc=0 pin=[0-9a-f]{64}", l)]
    if not sealed:
        raise Refused(f"{sealed_leg} was not sealed in this chain attempt")
    later = attempt[attempt.index(sealed[-1]) + 1:]
    if any(re.fullmatch(UTC + r" (\S+) RELEASE written .*", l) for l in later):
        raise Refused(f"a leg was released after {sealed_leg} was sealed")
    return f"chain sealed {sealed_leg} and stopped on {held_leg}'s HOLD" + (f" (manifest line {line})" if line else "")


def queue(snapshot, source, queue_id, launcher, identity, now=None):
    """The snapshot's sha256 when it releases exactly this lane first (`check_queue.py` semantics); else Refused."""
    now = time.time() if now is None else now
    try:
        path = Path(snapshot)
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 1_000_000:
            raise Refused(f"queue snapshot missing or unreadable: {snapshot}")
        raw = path.read_bytes()
        d = json.loads(raw)
        text = d["queue_text"]
        if (d["schema"] != SNAPSHOT_SCHEMA or d["source"] != source
                or hashlib.sha256(text.encode()).hexdigest() != d["source_sha256"]):
            raise Refused("queue snapshot schema, source or source digest mismatch")
        age = now - d["taken_epoch"]
        if not -MAX_FUTURE <= age <= MAX_AGE:
            raise Refused(f"queue snapshot stale or future-dated: age {age:.0f} s")
        lanes = json.loads(text)["hosts"]["ultra"]
        if not isinstance(lanes, list) or any(not isinstance(l, dict) for l in lanes):
            raise Refused("queue hosts.ultra is not a list of entries")
        if any(l.get("state") == "running" for l in lanes):
            raise Refused(f"queue has a running Ultra entry: {[l.get('id') for l in lanes if l.get('state') == 'running']}")
        mine = [l for l in lanes if l.get("id") == queue_id or l.get("sha") == identity]
        if len(mine) != 1:
            raise Refused(f"queue names this lane's id or identity {len(mine)} times (exactly one explicit entry needed)")
        candidates = [l for l in lanes if not l.get("filler")]
        if not candidates or candidates[0] is not mine[0]:
            raise Refused(f"this lane is not the first non-filler Ultra entry: {[l.get('id') for l in candidates[:3]]}")
        entry = mine[0]
        if (tuple(entry.get(k) for k in ("id", "state", "kind", "sha")) != (queue_id, "released", "screen", identity)
                or entry.get("blocked_on") or entry.get("launcher") not in (None, "", launcher)):
            raise Refused(f"the queue entry does not release this exact packet: "
                          f"{ {k: entry.get(k) for k in ('id', 'state', 'kind', 'sha', 'blocked_on', 'launcher')} }")
    except Refused:
        raise
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise Refused(f"queue snapshot unreadable: {exc!r}")
    return hashlib.sha256(raw).hexdigest(), f"queue releases {queue_id} first (age {age:.0f} s)"


def main(argv):
    try:
        if argv[:1] == ["chain"] and len(argv) in (5, 6):
            print(chain(*argv[1:]))
        elif argv[:1] == ["queue"] and len(argv) == 6:
            if not re.fullmatch("[0-9a-f]{64}", argv[5]):
                raise Refused("identity is not 64 hex")
            digest, message = queue(*argv[1:])
            print(f"{message} snapshot_sha256={digest}")
        else:
            print("usage: admission.py chain STATUS SEALED HELD HOLD [MANIFEST] | queue SNAPSHOT SOURCE QUEUE_ID LAUNCHER IDENTITY", file=sys.stderr)
            return 2
    except Refused as exc:
        print(f"REFUSED: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
