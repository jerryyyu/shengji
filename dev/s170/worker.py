"""One reserved S170 seed: both mirrors of a deal, published as one sealed slot."""
import hashlib
import json
from pathlib import Path

import arms

SLOT_SCHEMA = "s170-seed-v1"
_SIDES = {}


def sides(arm, directories):
    """The arm's two `duel.Side` objects, built once per worker process."""
    key = (arm, tuple(str(d) for d in directories))
    if key not in _SIDES:
        from duel import Side
        defender, exploiter, _ = arms.side_envs(arm, directories)
        _SIDES[key] = (Side(defender), Side(exploiter))
    return _SIDES[key]


def write_seed(seed, slots, ctx):
    arm, kind = ctx["arm"], ctx["kind"]
    seed0, deals = arms.reservation(arm, kind)
    if type(seed) is not int or not seed0 <= seed < seed0 + deals:
        raise ValueError(f"seed {seed!r} outside the {arm} {kind} reservation")
    directory = Path(slots) / str(seed)
    directory.mkdir()
    identity = dict(schema=SLOT_SCHEMA, seed=seed, arm=arm, kind=kind)
    try:
        defender, exploiter = sides(arm, ctx["directories"])
        if arm in arms.STACK_ARMS:
            from dev.r55stack.stack_round import play_pair
            mirrors = play_pair(seed, seed0, defender, exploiter)
        else:
            from duel import play_deal
            mirrors = play_deal(seed, seed0, defender, exploiter, arms.play_cap(kind))
        record = dict(identity, status="complete", names=dict(ex=exploiter.name, defender=defender.name),
                      mirrors=mirrors)
        payload = json.dumps(record, allow_nan=False)
    except Exception as exc:
        publish(directory, json.dumps(dict(identity, status="fault", error=type(exc).__name__,
                                           detail=str(exc)[:500])))
        raise
    return seed, publish(directory, payload)


def publish(directory, payload):
    temporary = Path(directory) / "result.tmp"
    raw = (payload + "\n").encode("utf-8")
    temporary.write_bytes(raw)
    temporary.rename(Path(directory) / "result.json")
    return hashlib.sha256(raw).hexdigest()
