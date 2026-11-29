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


def read_once(root, *, arm, kind, dispatch_sha256, terminal_sha256, deals=None):
    root = Path(root)
    if root != root.resolve() or not root.is_dir():
        raise ValueError("noncanonical run root")
    seed0, reserved = arms.reservation(arm, kind)
    deals = reserved if deals is None else deals
    if os.path.lexists(root / "HOLD") or os.path.lexists(root / "READOUT.HOLD"):
        raise ValueError("readout HOLD")
    terminal_raw = _verified(root / "terminal.json", terminal_sha256)
    terminal = json.loads(terminal_raw)
    expected = dict(schema="s170-terminal-v1", status="LANE DONE", root=str(root), arm=arm, kind=kind,
                    first_seed=seed0, deals=deals, reserved_deals=reserved, dispatch_sha256=dispatch_sha256)
    wrong = sorted(k for k, v in expected.items() if terminal.get(k) != v)
    if wrong or not re.fullmatch("[0-9a-f]{64}", dispatch_sha256):
        raise ValueError(f"terminal does not match the reservation and dispatch: {wrong}")
    wiring = json.loads(_verified(root / "wiring.json", terminal["wiring_sha256"]))
    names = {"ex": wiring["exploiter_name"], "def": wiring["defender_name"]}
    if (wiring["arm"] != arm or names["ex"] != terminal["exploiter_name"] or names["def"] != terminal["defender_name"]
            or wiring["unexplained_diff"] != {"defender": [], "exploiter": []}):
        raise ValueError("wiring does not match the terminal")
    output = root / "readout"
    if os.path.lexists(output):
        receipt_path = output / "receipt.json"
        if output.resolve() != output or not receipt_path.is_file():
            raise ValueError("readout already claimed; no completed receipt")
        receipt = json.loads(receipt_path.read_bytes())
        if receipt["terminal_sha256"] != terminal_sha256:
            raise ValueError("saved result belongs to another terminal")
        return json.loads(_verified(output / "result.json", receipt["result_sha256"]))
    manifest = json.loads(_verified(root / "slot-seals.json", terminal["manifest_sha256"]))
    names_set = {str(s) for s in range(seed0, seed0 + deals)}
    slots_dir = root / "slots"
    if (slots_dir.resolve() != slots_dir or not isinstance(manifest, dict) or set(manifest) != names_set
            or {p.name for p in slots_dir.iterdir()} != names_set):
        raise ValueError("slot reservation mismatch")
    output.mkdir()
    raw = {s: _verified(slots_dir / str(s) / "result.json", manifest[str(s)]) for s in range(seed0, seed0 + deals)}
    try:
        decoded = {s: json.loads(v) for s, v in raw.items()}
    except (UnicodeDecodeError, json.JSONDecodeError):
        result = dict(verdict="DEV_INVALID", reason="unparseable sealed slot")
    else:
        result = readout.analyze(decoded, arm=arm, kind=kind, deals=deals, names=names)
    result["rehearsal"] = deals != reserved
    result["terminal_sha256"] = terminal_sha256
    encoded = json.dumps(result, allow_nan=False, sort_keys=True).encode()
    (output / "result.json").write_bytes(encoded)
    tmp = output / "receipt.tmp"
    tmp.write_text(json.dumps(dict(schema=READ_SCHEMA, terminal_sha256=terminal_sha256,
                                   result_sha256=_digest(encoded),
                                   reader_sha256=_digest(Path(__file__).read_bytes()),
                                   analysis_sha256=_digest(Path(readout.__file__).read_bytes()))))
    tmp.rename(output / "receipt.json")
    return result


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("--arm", choices=sorted(arms.ARMS), required=True)
    p.add_argument("--kind", choices=("pilot", "duel"), required=True)
    p.add_argument("--dispatch-sha256", required=True)
    p.add_argument("--terminal-sha256", required=True)
    p.add_argument("--deals", type=int, help="rehearsal only")
    a = p.parse_args(argv)
    result = read_once(a.root, arm=a.arm, kind=a.kind, dispatch_sha256=a.dispatch_sha256,
                       terminal_sha256=a.terminal_sha256, deals=a.deals)
    print(json.dumps({k: result.get(k) for k in ("arm", "kind", "deals", "verdict", "rehearsal")}, sort_keys=True))
    print(json.dumps(dict(verdict=result.get("verdict"), reasons=result.get("validity", {}).get("reasons", [])[:5],
                          bar=result.get("bar"), levels=(result.get("outcome") or {}).get("levels")), sort_keys=True))
    return 0 if result.get("verdict") in ("PASS", "FAIL", "PILOT_VALID") else 3


if __name__ == "__main__":
    raise SystemExit(main())
