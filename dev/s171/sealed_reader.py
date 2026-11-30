"""Read the sealed S171 paired declaration duel once."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import declare_duel as duel

sys.path.insert(0, str(duel.ROOT))
from dev.s170.sealed_reader import ReadoutHold, _digest, _verified
from dev.s171.supervisor import DISPATCH_SCHEMA, MAX_WORKERS, TERMINAL_SCHEMA, WIRING_SCHEMA
from shengji import releases

RECEIPT_SCHEMA = "s171-read-receipt-v1"


def _expect(record, expected, label):
    if not isinstance(record, dict):
        raise ValueError(f"{label} is not a JSON object")
    bad = [key for key, value in expected.items()
           if key not in record or type(record[key]) is not type(value) or record[key] != value]
    if bad:
        raise ValueError(f"{label} differs on {', '.join(bad)}")


def _check_source(source_head, reader_sha256):
    path = Path(__file__).resolve(strict=True)
    if not re.fullmatch(r"[0-9a-f]{40}", source_head):
        raise ValueError("expected a full source head")
    git = ["git", "-C", str(duel.ROOT)]
    if subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip() != source_head:
        raise ValueError("reader checkout is not the pinned source head")
    if subprocess.run([*git, "diff", "--quiet", "--no-ext-diff", "HEAD", "--"]).returncode:
        raise ValueError("reader checkout has tracked changes")
    relative = path.relative_to(duel.ROOT)
    if subprocess.run([*git, "cat-file", "-e", f"HEAD:{relative}"], capture_output=True).returncode:
        raise ValueError("reader is absent from the pinned source head")
    _verified(path, reader_sha256)
    return {"owner": "codex", "path": str(path), "sha256": reader_sha256}


def _hold_check(paths):
    for path in paths:
        if os.path.lexists(path):
            raise ReadoutHold(f"readout HOLD: {path}")


def _names(root, terminal):
    wiring = json.loads(_verified(root / "wiring.json", terminal.get("wiring_sha256")))
    _expect(wiring, {"schema": WIRING_SCHEMA,
                     "overrides": {arm: list(duel.ARMS[arm]) for arm in duel.DEV_ARMS}}, "wiring")
    names = wiring.get("names")
    if not isinstance(names, dict) or set(names) != set(duel.DEV_ARMS):
        raise ValueError("wiring does not name both arms")
    r55 = releases.load(55)["bot_name"]
    for arm, pair in names.items():
        _expect(pair, {"def": r55}, f"{arm} control")
        candidate = pair.get("ex")
        if set(pair) != {"def", "ex"} or not isinstance(candidate, str):
            raise ValueError(f"{arm} has malformed side names")
        if not candidate.endswith("-ubv-udv") or ("vde" in candidate.split("-")) != (arm == "A"):
            raise ValueError(f"{arm} has the wrong candidate name")
        if arm == "BD" and candidate != r55 + "-ubv-udv":
            raise ValueError("BD is not the R55 unified bury/declare arm")
    return names


def _published_names(directory):
    names = set()
    for path in directory.iterdir():
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"expected a regular slot file: {path}")
        if re.fullmatch(r"\.slot-[A-Za-z0-9_-]+\.tmp", path.name):
            continue
        names.add(path.name)
    return names


def _slot_manifest(root, terminal, deals):
    manifest = json.loads(_verified(root / "slot-seals.json", terminal.get("manifest_sha256")))
    if not isinstance(manifest, dict) or set(manifest) != set(duel.DEV_ARMS):
        raise ValueError("manifest does not name both arms")
    starts = range(duel.SEED0, duel.SEED0 + deals)
    filenames = {f"{seed}.json" for seed in starts}
    seeds = {str(seed) for seed in starts}
    slots = root / "slots"
    if slots.resolve() != slots or {entry.name for entry in slots.iterdir()} != set(duel.DEV_ARMS):
        raise ValueError("raw slots do not match the paired arm set")
    for arm, seals in manifest.items():
        directory = slots / arm
        if (not isinstance(seals, dict) or set(seals) != seeds
                or any(not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha)
                       for sha in seals.values())
                or directory.resolve() != directory or _published_names(directory) != filenames):
            raise ValueError(f"{arm} slot seals do not match the paired reservation")
    return manifest


def _saved(output, identity):
    receipt = output / "receipt.json"
    if output.resolve() != output or receipt.is_symlink() or not receipt.is_file():
        raise ValueError("readout already claimed without a completed receipt")
    saved = json.loads(receipt.read_bytes())
    _expect(saved, {"schema": RECEIPT_SCHEMA, **identity}, "saved receipt")
    result = json.loads(_verified(output / "result.json", saved.get("result_sha256")))
    _expect(result, identity, "saved result")
    return result


def _rehearse(slots, names, deals):
    """Short rehearsals exercise the actual mirror validator and report no outcomes."""
    for arm in duel.DEV_ARMS:
        check, rows = duel.readout.validate_mirrors(slots[arm], arm=arm, kind="duel", seed0=duel.SEED0,
                                                     deals=deals, names=names[arm], sites=duel.SITES,
                                                     suffix=None, play_cap=None)
        if rows is None:
            return {"verdict": "DEV_INVALID", "arm": arm, "validity": check}
        issues = list(duel._timing_reasons(arm, rows))
        for seed, entry in slots[arm].items():
            kind, rank, banker = duel.duel.round_plan(seed - duel.SEED0)
            for mirror in entry["mirrors"]:
                if ((mirror.get("round_kind"), mirror.get("trump_rank"), mirror.get("planned_banker"))
                        != (kind, rank, banker) or (banker is not None and mirror["banker"] != banker)):
                    issues.append(f"seed {seed}: round does not match the paired deal plan")
        if issues:
            return {"verdict": "DEV_INVALID", "arm": arm, "timing_reasons": issues[:30]}
    return {"verdict": "REHEARSAL_VALID"}


def read_once(root, *, source_head, reader_sha256, dispatch_sha256, terminal_sha256,
              deals=None, rehearsal=False, saved_only=False, holds=()):
    """Verify the reviewed reservation, claim it atomically, then read each raw slot once."""
    root = Path(root)
    if root != root.resolve() or not root.is_dir():
        raise ValueError("noncanonical run root")
    deals = duel.DEALS if deals is None else deals
    if (type(rehearsal) is not bool or type(deals) is not int
            or not 1 <= deals <= duel.DEALS or (deals != duel.DEALS and not rehearsal)):
        raise ValueError("only an explicitly marked rehearsal may use a short reservation")

    hold_paths = [root / "HOLD", root / "READOUT.HOLD", *map(Path, holds)]
    _hold_check(hold_paths)
    reader = _check_source(source_head, reader_sha256)
    duel.check_seed_window(duel.SEED0)
    common = dict(root=str(root), source_head=source_head, arms=list(duel.DEV_ARMS), kind="duel",
                  first_seed=duel.SEED0, deals=deals, reserved_deals=duel.DEALS, rehearsal=rehearsal)
    dispatch = json.loads(_verified(root / "dispatch.json", dispatch_sha256))
    _expect(dispatch, {"schema": DISPATCH_SCHEMA, **common, "reader": reader}, "dispatch")
    host = dispatch.get("host")
    workers = dispatch.get("workers")
    pinned_holds = dispatch.get("hold_paths")
    if (not isinstance(host, str) or not host.strip() or type(workers) is not int or not 1 <= workers <= MAX_WORKERS
            or not isinstance(pinned_holds, list) or any(
                not isinstance(path, str) or not Path(path).is_absolute() or ".." in Path(path).parts
                for path in pinned_holds)):
        raise ValueError("dispatch host, workers or HOLD paths are malformed")
    hold_paths.extend(map(Path, pinned_holds))
    _hold_check(hold_paths)
    terminal = json.loads(_verified(root / "terminal.json", terminal_sha256))
    _expect(terminal, {"schema": TERMINAL_SCHEMA, "status": "LANE DONE", **common,
                       "dispatch_sha256": dispatch_sha256, "workers": workers}, "terminal")
    names = _names(root, terminal)
    _expect(dispatch, {"names": names}, "dispatch")
    identity = dict(**common, host=host, workers=workers, names=names, reader=reader,
                    dispatch_sha256=dispatch_sha256, terminal_sha256=terminal_sha256)

    output = root / "readout"
    if os.path.lexists(output):
        return _saved(output, identity)
    if saved_only:
        raise ValueError("no saved result")
    manifest = _slot_manifest(root, terminal, deals)
    _hold_check(hold_paths)
    output.mkdir()

    slots = {}
    for arm in duel.DEV_ARMS:
        slots[arm] = {}
        pair = names[arm]
        for seed, digest in manifest[arm].items():
            _hold_check(hold_paths)
            path = root / "slots" / arm / f"{seed}.json"
            entry = json.loads(_verified(path, digest))
            _expect(entry, {"schema": duel.SLOT_SCHEMA, "status": "complete", "seed": int(seed),
                            "arm": arm, "kind": "duel",
                            "names": {"defender": pair["def"], "ex": pair["ex"]}}, "sealed slot")
            slots[arm][int(seed)] = entry
    _hold_check(hold_paths)
    if rehearsal:
        result = _rehearse(slots, names, deals)
    else:
        result = duel.analyze(slots, names, duel.SEED0)
    result.update(identity)
    encoded = json.dumps(result, allow_nan=False, sort_keys=True).encode()
    _hold_check(hold_paths)
    (output / "result.json").write_bytes(encoded)
    temporary = output / "receipt.tmp"
    temporary.write_text(json.dumps({"schema": RECEIPT_SCHEMA, **identity, "result_sha256": _digest(encoded)}))
    _hold_check(hold_paths)
    temporary.rename(output / "receipt.json")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--source-head", required=True)
    parser.add_argument("--reader-sha256", required=True)
    parser.add_argument("--dispatch-sha256", required=True)
    parser.add_argument("--terminal-sha256", required=True)
    parser.add_argument("--deals", type=int, help="short rehearsal count")
    parser.add_argument("--rehearsal", action="store_true")
    parser.add_argument("--saved-only", action="store_true")
    parser.add_argument("--hold", action="append", default=[])
    args = parser.parse_args(argv)
    result = read_once(args.root, source_head=args.source_head, reader_sha256=args.reader_sha256,
                       dispatch_sha256=args.dispatch_sha256, terminal_sha256=args.terminal_sha256,
                       deals=args.deals, rehearsal=args.rehearsal, saved_only=args.saved_only, holds=args.hold)
    print(json.dumps(result, allow_nan=False, sort_keys=True))
    return 0 if result["verdict"] in ("VALID", "REHEARSAL_VALID") else 3


if __name__ == "__main__":
    raise SystemExit(main())
