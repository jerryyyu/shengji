"""Open one sealed S170 reservation once.

Refuses before any slot is read unless the terminal is ``LANE DONE`` for exactly the named arm,
kind, reservation, dispatch digest and side names, every slot's bytes hash to the sealed manifest
and the slot set is the reservation.  The claim (``<root>/readout``) is made with ``mkdir`` before
the first slot is opened; a second call returns the saved result through its receipt, never a
second analysis.  ``--deals`` below the reservation is a rehearsal of the first DEALS seeds and is
recorded as such.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat

import arms
import readout

READ_SCHEMA = "s170-receipt-v1"


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _verified(path, expected):
    if not isinstance(expected, str) or not re.fullmatch("[0-9a-f]{64}", expected):
        raise ValueError(f"missing seal for {path}")
    if path.resolve() != path or not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError(f"expected canonical regular file: {path}")
    raw = path.read_bytes()
    if _digest(raw) != expected:
        raise ValueError(f"seal mismatch: {path}")
    return raw


def _code_digests(arm=None):
    digests = dict(reader_sha256=_digest(Path(__file__).resolve().read_bytes()),
                analysis_sha256=_digest(Path(readout.__file__).resolve().read_bytes()))
    if arm in arms.STACK_ARMS:
        from dev.r55stack import stack_readout, stack_round
        for module in (stack_readout, stack_round):
            digests[module.__name__ + "_sha256"] = _digest(Path(module.__file__).read_bytes())
    if arm == arms.REDUCED_STACK_ARM:
        import s167_readout

        digests["s167_readout_sha256"] = _digest(Path(s167_readout.__file__).read_bytes())
    return digests


def _saved(output, terminal_sha256, *, arm, kind, deals, rehearsal):
    """The saved result, only through a receipt naming this terminal and this reader and analysis code,
    and only when the sealed result names this arm, kind, count and terminal."""
    receipt_path = output / "receipt.json"
    if output.resolve() != output or not receipt_path.is_file() or receipt_path.is_symlink():
        raise ValueError("readout already claimed; no completed receipt")
    receipt = json.loads(receipt_path.read_bytes())
    if receipt.get("schema") != READ_SCHEMA or receipt.get("terminal_sha256") != terminal_sha256:
        raise ValueError("saved result belongs to another terminal")
    for key, want in _code_digests(arm).items():
        if receipt.get(key) != want:
            raise ValueError(f"saved result was read by other code ({key})")
    result = json.loads(_verified(output / "result.json", receipt.get("result_sha256")))
    named = dict(arm=arm, kind=kind, deals=deals, rehearsal=rehearsal, terminal_sha256=terminal_sha256)
    wrong = sorted(k for k, v in named.items() if result.get(k) != v)
    if wrong:
        raise ValueError(f"saved result does not name this reservation: {wrong}")
    return result


class ReadoutHold(ValueError):
    """A HOLD stopped the read; a claim already made is kept for disposition."""


def read_once(root, *, arm, kind, dispatch_sha256, terminal_sha256, deals=None, saved_only=False, rehearsal=False,
              holds=()):
    """``saved_only``: return the verified saved result, or refuse; never claim or analyse.
    ``rehearsal``: the explicit marker of a rehearsal (it must match the terminal's); a count short of the
    reservation is only accepted with it, and a rehearsal never gets a strength verdict, whatever its size.
    ``holds``: HOLD paths besides ``<root>/HOLD`` and ``<root>/READOUT.HOLD``; any of them stops the read at
    entry, before the claim, before every raw slot, before the analysis and before publication."""
    root = Path(root)
    if root != root.resolve() or not root.is_dir():
        raise ValueError("noncanonical run root")
    seed0, reserved = arms.reservation(arm, kind)
    if arm in (*arms.STACK_ARMS, arms.BD16_ARM) and rehearsal != (kind == "capacity"):
        raise ValueError(f"{arm} rehearsals require the separate capacity fixture")
    deals = reserved if deals is None else deals
    if type(rehearsal) is not bool or (deals != reserved and not rehearsal):
        raise ValueError("a count short of the reservation is a rehearsal and must be marked as one")
    hold_paths = [root / "HOLD", root / "READOUT.HOLD", *(Path(h) for h in holds)]

    def hold_check(moment):
        for path in hold_paths:
            if os.path.lexists(path):
                raise ReadoutHold(f"readout HOLD {path} ({moment})")

    hold_check("entry")
    terminal_raw = _verified(root / "terminal.json", terminal_sha256)
    terminal = json.loads(terminal_raw)
    expected = dict(schema="s170-terminal-v1", status="LANE DONE", root=str(root), arm=arm, kind=kind,
                    first_seed=seed0, deals=deals, reserved_deals=reserved, dispatch_sha256=dispatch_sha256, rehearsal=rehearsal,
                    **({"play_cap_seconds": arms.play_cap(kind)} if arms.play_cap(kind) is not None else {}))
    wrong = sorted(k for k, v in expected.items() if terminal.get(k) != v)
    if wrong or not re.fullmatch("[0-9a-f]{64}", dispatch_sha256):
        raise ValueError(f"terminal does not match the reservation and dispatch: {wrong}")
    wiring = json.loads(_verified(root / "wiring.json", terminal["wiring_sha256"]))
    names = {"ex": wiring["exploiter_name"], "def": wiring["defender_name"]}
    if (wiring["arm"] != arm or names["ex"] != terminal["exploiter_name"] or names["def"] != terminal["defender_name"]
            or wiring["unexplained_diff"] != {"defender": [], "exploiter": []}):
        raise ValueError("wiring does not match the terminal")
    if arm == arms.BD16_ARM and wiring.get("declare_worlds") != arms.declare_worlds(arm):
        raise ValueError("sealed wiring has the wrong declaration budgets")
    if names != arms.expected_names(arm):
        raise ValueError(f"the sides are not release 55 as served and its {arm} exploiter: {names!r:.200}")
    output = root / "readout"
    if saved_only and not os.path.lexists(output):
        raise ValueError("no saved result")
    if os.path.lexists(output):
        receipt_path = output / "receipt.json"
        if output.resolve() != output or not receipt_path.is_file():
            raise ValueError("readout already claimed; no completed receipt")
        return _saved(output, terminal_sha256, arm=arm, kind=kind, deals=deals, rehearsal=rehearsal)
    manifest = json.loads(_verified(root / "slot-seals.json", terminal["manifest_sha256"]))
    names_set = {str(s) for s in range(seed0, seed0 + deals)}
    slots_dir = root / "slots"
    if (slots_dir.resolve() != slots_dir or not isinstance(manifest, dict) or set(manifest) != names_set
            or {p.name for p in slots_dir.iterdir()} != names_set):
        raise ValueError("slot reservation mismatch")
    hold_check("before the claim")
    output.mkdir()
    if arm in arms.STACK_ARMS:
        from dev.r55stack import stack_readout

        def records():
            for seed in range(seed0, seed0 + deals):
                hold_check(f"before slot {seed}")
                raw = _verified(slots_dir / str(seed) / "result.json", manifest[str(seed)])
                yield seed, json.loads(raw)
            hold_check("before the analysis")

        try:
            result = stack_readout.analyze(records(), first_seed=seed0, deals=deals, kind=kind,
                                           names=names, rehearsal=rehearsal, arm=arm)
        except (UnicodeDecodeError, json.JSONDecodeError):
            result = dict(verdict="DEV_INVALID", reason="unparseable sealed slot")
    else:
        raw = {}
        for s in range(seed0, seed0 + deals):
            hold_check(f"before slot {s}")
            raw[s] = _verified(slots_dir / str(s) / "result.json", manifest[str(s)])
        hold_check("before the analysis")
        try:
            decoded = {s: json.loads(v) for s, v in raw.items()}
        except (UnicodeDecodeError, json.JSONDecodeError):
            result = dict(verdict="DEV_INVALID", reason="unparseable sealed slot")
        else:
            result = readout.analyze(decoded, arm=arm, kind=kind, deals=deals, names=names, rehearsal=rehearsal)
    result["rehearsal"] = rehearsal
    result.update(arm=arm, kind=kind, deals=deals)
    result["terminal_sha256"] = terminal_sha256
    encoded = json.dumps(result, allow_nan=False, sort_keys=True).encode()
    hold_check("before publication")
    (output / "result.json").write_bytes(encoded)
    tmp = output / "receipt.tmp"
    tmp.write_text(json.dumps(dict(schema=READ_SCHEMA, terminal_sha256=terminal_sha256,
                                   result_sha256=_digest(encoded), **_code_digests(arm))))
    tmp.rename(output / "receipt.json")
    return result


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("--arm", choices=sorted(arms.RUN_ARMS), required=True)
    p.add_argument("--kind", choices=(*arms.KINDS, "capacity"), required=True)
    p.add_argument("--dispatch-sha256", required=True)
    p.add_argument("--terminal-sha256", required=True)
    p.add_argument("--deals", type=int, help="rehearsal only")
    p.add_argument("--saved-only", action="store_true", help="verify and print the saved result; never read")
    p.add_argument("--rehearsal", action="store_true", help="the explicit rehearsal marker (never a strength verdict)")
    p.add_argument("--hold", action="append", default=[], help="a further HOLD path; repeatable")
    a = p.parse_args(argv)
    result = read_once(a.root, arm=a.arm, kind=a.kind, dispatch_sha256=a.dispatch_sha256,
                       terminal_sha256=a.terminal_sha256, deals=a.deals, saved_only=a.saved_only,
                       rehearsal=a.rehearsal, holds=a.hold)
    print(json.dumps({k: result.get(k) for k in ("arm", "kind", "deals", "verdict", "rehearsal")}, sort_keys=True))
    print(json.dumps(dict(verdict=result.get("verdict"), reasons=result.get("validity", {}).get("reasons", [])[:5],
                          bar=result.get("bar"), levels=(result.get("outcome") or {}).get("levels")), sort_keys=True))
    return 0 if result.get("verdict") in ("PASS", "FAIL", "PILOT_VALID", "REHEARSAL_VALID") else 3


if __name__ == "__main__":
    raise SystemExit(main())
