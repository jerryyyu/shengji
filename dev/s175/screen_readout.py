"""Read one named S175 screen from authenticated producer NDJSON.

The reviewed handoff supplies the reservation and terminal digests, reader
name and arm. The reservation names the root, reader path/hash, source, exact
seed range, mode and the already verified challenger package pair. The DONE
terminal binds the reservation to the byte count, longest row size and
SHA-256 of slots.jsonl.
An existing readout is verified and reused through its receipt.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
import tempfile

if __package__:
    from . import screen_duel
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import screen_duel

from shengji import seeds
from shengji.luna import benchmark_readout_receipt

RESERVATION_SCHEMA = "s175-screen-reservation-v1"
TERMINAL_SCHEMA = "s175-screen-terminal-v1"
SLOT_NAME = "slots.jsonl"
META_BYTES = 64 * 1024
SPOOL_BYTES = 8 * 1024 * 1024
HEX = re.compile(r"[0-9a-f]{64}")
HEAD = re.compile(r"[0-9a-f]{40}")


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _canonical(path, *, directory=False):
    path = Path(path)
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    _require(path.is_absolute() and path.resolve() == path and kind(path.lstat().st_mode),
             f"expected canonical {'directory' if directory else 'regular file'}: {path}")
    return path


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _object(raw, label):
    def fields(pairs):
        result = dict(pairs)
        _require(len(result) == len(pairs), f"duplicate JSON field in {label}")
        return result

    def constant(_):
        raise ValueError(f"nonfinite JSON constant in {label}")

    def finite_float(text):
        value = float(text)
        _require(math.isfinite(value), f"nonfinite JSON number in {label}")
        return value

    try:
        result = json.loads(raw, object_pairs_hook=fields, parse_constant=constant, parse_float=finite_float)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError(f"malformed {label}") from exc
    _require(isinstance(result, dict), f"expected JSON object in {label}")
    return result


def _regular_bytes(path, size):
    with _canonical(path).open("rb") as stream:
        raw = stream.read(size + 1)
    _require(len(raw) <= size, f"oversized readout metadata: {path.name}")
    return raw


def _sealed_meta(path, digest):
    raw = _regular_bytes(path, META_BYTES)
    _require(HEX.fullmatch(digest) and _sha(raw) == digest, f"{path.name} seal differs")
    return _object(raw, path.name)


def source_digests(arm=None):
    """Code to bind in the reviewed reservation before the screen starts."""
    modules = [screen_duel, screen_duel.duel, screen_duel.readout, screen_duel.readout.arms,
               screen_duel.readout.va, screen_duel.readout.site_evidence, screen_duel.releases,
               screen_duel.served_config, screen_duel.rules_profile, benchmark_readout_receipt]
    paths = [Path(module.__file__).resolve() for module in modules]
    paths.extend(screen_duel.ROOT / name for name in ("server/shengji/engine/cards.py",
                                                     "server/shengji/engine/round.py"))
    paths.append(Path(__file__).with_name("screen_seal.py").resolve())
    paths.append(screen_duel.releases.manifest_path(56 if arm in screen_duel.R56_ARMS else 55).resolve())
    if arm == screen_duel.RT6_ARM:
        paths.extend(screen_duel.ROOT / name for name in (
            "dev/s175/screen_batches.py", "dev/s175/screen_export.py", "dev/s175/heldout_loss.py",
            "dev/s175/post_fit.py", "dev/s175/r55_fit_inputs.py",
            "server/scripts/sz2_duel_exports.py", "server/scripts/sz2_export_arm.py",
            "server/shengji/ai/unified_readout_numpy.py",
        ))
    if arm == screen_duel.CAPACITY_ARM:
        paths.extend((screen_duel.ROOT / "dev" / "s176" / name).resolve()
                     for name in ("capacity_search.py", "independent_worlds.py", "capacity_mass.py",
                                  "case_mass.py", "legal_fallback.py", "refusal_cases.py"))
        paths.extend(screen_duel.ROOT / name for name in (
            "server/shengji/ai/belief_constraints.py", "server/shengji/ai/history_legality.py",
            "server/shengji/ai/belief_numpy.py", "server/shengji/ai/refusal.py",
            "server/shengji/train/belief_seq.py", "server/shengji/train/pv_search_policy.py",
        ))
    return {str(path.relative_to(screen_duel.ROOT)): _sha(path.read_bytes()) for path in paths}


def _reserved(root, arm, reader, reservation_sha256, *, producer_reader=None):
    reservation = _sealed_meta(root / "reservation.json", reservation_sha256)
    required = {"schema", "root", "arm", "seed0", "deals", "rehearsal", "reader", "source_head",
                "source_sha256", "package_dirs", "package_env"}
    confirmation = "stage" in reservation
    if confirmation:
        _require(reservation["stage"] == "confirmation", "unknown S175 reservation stage")
        _require(arm in screen_duel.CONFIRM_ARMS and reservation.get("fault_policy") == screen_duel.REVISED_FAULT_POLICY,
                 "confirmation requires a supported arm and its reserved fault policy")
        required.update(("stage", "window", "fault_policy"))
    elif "fault_policy" in reservation:
        _require(arm in ("B", *screen_duel.PAIRED_ARMS) and reservation["fault_policy"] == screen_duel.REVISED_FAULT_POLICY
                 and reservation.get("rehearsal") is False, "wrong fault policy for this screen")
        required.add("fault_policy")
    windowed = arm in (*screen_duel.WINDOWED_DEV_ARMS, screen_duel.RT6_ARM)
    reserved_window = windowed and reservation.get("rehearsal") is False
    if reserved_window:
        required.add("window")
    if "heldout_waiver" in reservation:
        identity = screen_duel.waiver_identity(confirmation=confirmation)
        _require(arm == screen_duel.RT6_ARM and reserved_window
                 and reservation.get("window") == identity["window"]
                 and reservation["heldout_waiver"] == identity, "wrong RT6 waiver for this stage and window")
        required.add("heldout_waiver")
    _require(reservation.keys() == required and reservation["schema"] == RESERVATION_SCHEMA
             and reservation["root"] == str(root) and reservation["arm"] == arm,
             "reservation does not name this root and arm")
    source_head = reservation["source_head"]
    _require(isinstance(source_head, str) and HEAD.fullmatch(source_head), "missing reserved producer head")
    reader_path = Path(__file__).absolute() if producer_reader is None else _canonical(producer_reader)
    reader_ref = dict(name=reader, path=str(reader_path), sha256=_sha(_regular_bytes(reader_path, META_BYTES)))
    _require(reader and reservation["reader"] == reader_ref, "named reader path or digest differs")
    local = source_digests(arm) if arm in (screen_duel.CAPACITY_ARM, *screen_duel.R56_ARMS) else source_digests()
    if producer_reader is not None:
        _require(reader_path.parts[-3:] == ("dev", "s175", "screen_readout.py"),
                 "original reader is outside its producer tree")
        _require(reservation["source_sha256"].keys() == local.keys(), "original dependency set differs")
        original = reader_path.parents[2]
        _require(all(_sha(_canonical(original / key).read_bytes()) == digest
                     for key, digest in reservation["source_sha256"].items()), "reserved screen source differs")
        # The original A predates the unified-bury site and seal support.
        changed = {"dev/s175/screen_duel.py", "dev/s170/readout.py"}
        if arm == "A":
            changed |= {"dev/s170/site_evidence.py", "dev/s175/screen_seal.py"}
        _require(all(local[key] == digest for key, digest in reservation["source_sha256"].items()
                     if key not in changed), "unreviewed reader dependency differs")
    else:
        _require(reservation["source_sha256"] == local, "reserved screen source differs")
    seed0, deals, rehearsal = (reservation[key] for key in ("seed0", "deals", "rehearsal"))
    screen_duel._reservation(arm, seed0, deals, rehearsal, confirmation=confirmation)
    if arm in screen_duel.PAIRED_ARMS and not rehearsal:
        _require(reservation.get("fault_policy") == screen_duel.REVISED_FAULT_POLICY,
                 "paired comparison requires the reserved symmetric fault policy")
    s208 = arm == screen_duel.UNIFIED_DECLARE_ARM and not rehearsal
    s181 = arm == screen_duel.CAPACITY_ARM and not rehearsal
    if confirmation or s208 or s181 or reserved_window:
        name = screen_duel.S208_WINDOW if s208 else screen_duel.S181_WINDOW if s181 else reservation["window"]
        _require(isinstance(name, str) and name, "comparison requires a named registered window")
        _require(arm != screen_duel.COMBO_ARM or name in (screen_duel.COMBO_WINDOW, screen_duel.COMBO_R2_WINDOW),
                 "the combo requires its own reserved window")
        _require(arm != screen_duel.RT6_ARM or (name == screen_duel.RT6_WINDOW) != confirmation,
                 "RT6 confirmation requires a fresh window" if confirmation
                 else "RT6 requires its registered screen window")
        registry = seeds.load(seeds.DEFAULT_REGISTRY)
        entry = seeds.find(registry, name)
        _require(entry is not None and (entry["purpose"], entry["seed0"], entry["clusters"])
                 == ("screen", seed0, deals), "comparison does not match its registered window")
        try:
            seeds.require_disjoint(registry, seed0, deals, exclude_name=name, what=name)
        except seeds.SeedWindowError as exc:
            raise ValueError(str(exc)) from exc
    _require(screen_duel.rules_profile.active() == screen_duel.rules_profile.DEFAULT
             and screen_duel.rules_profile.requested() == screen_duel.rules_profile.DEFAULT,
             "readout requires default R55 rules")

    package_dirs, package_env = reservation["package_dirs"], reservation["package_env"]
    _require(isinstance(package_dirs, list) and package_dirs and all(isinstance(item, str) for item in package_dirs)
             and len(set(package_dirs)) == len(package_dirs), "invalid reserved control package directories")
    _require(isinstance(package_env, dict) and package_env.keys() == screen_duel.package_keys(arm)
             and all(isinstance(value, str) and value for value in package_env.values())
             and all(HEX.fullmatch(value) for key, value in package_env.items() if key.endswith("_SHA256"))
             and all(Path(path).is_absolute() for key, path in package_env.items() if key.endswith("_CKPT"))
             and all(Path(path).is_absolute() for path in package_dirs),
             "invalid reserved package pins")

    _require(arm != screen_duel.COMBO_ARM or package_env["SHENGJI_PV_UNIFIED_SHA256"] == screen_duel.COMBO_SHA256,
             "reserved S190 combo package differs")

    return reservation, reader_ref


def terminal_identity(reservation, reservation_sha256):
    keys = ("root", "arm", "source_head", "seed0", "deals", "rehearsal")
    if "stage" in reservation:
        keys += ("stage", "window", "fault_policy")
    elif "fault_policy" in reservation:
        keys += ("fault_policy",)
        if reservation["arm"] in (*screen_duel.WINDOWED_DEV_ARMS, screen_duel.RT6_ARM):
            keys += ("window",)
    if "heldout_waiver" in reservation:
        keys += ("heldout_waiver",)
    return dict(schema=TERMINAL_SCHEMA, status="LANE DONE", reservation_sha256=reservation_sha256,
                **{key: reservation[key] for key in keys})


def _binding(root, arm, reader, reservation_sha256, terminal_sha256, *, producer_reader=None):
    reservation, reader_ref = _reserved(root, arm, reader, reservation_sha256, producer_reader=producer_reader)
    terminal = _sealed_meta(root / "terminal.json", terminal_sha256)
    wanted = terminal_identity(reservation, reservation_sha256)
    _require(terminal.keys() == (wanted.keys() | {"slots_sha256", "slots_bytes", "max_slot_bytes"})
             and all(terminal[key] == value and type(terminal[key]) is type(value) for key, value in wanted.items()),
             "terminal does not bind the completed reservation")
    _require(isinstance(terminal["slots_sha256"], str) and HEX.fullmatch(terminal["slots_sha256"])
             and type(terminal["slots_bytes"]) is int and type(terminal["max_slot_bytes"]) is int
             and 0 < terminal["max_slot_bytes"] <= terminal["slots_bytes"] <= reservation["deals"] * terminal["max_slot_bytes"],
             "terminal has no bounded slot seal")

    return reservation, terminal, reader_ref


def _sealed_snapshot(path, terminal, snapshot, hold_check):
    size = terminal["slots_bytes"]
    digest = hashlib.sha256()
    with _canonical(path).open("rb") as stream:
        _require(os.fstat(stream.fileno()).st_size == size, "slot byte count differs from terminal")
        remaining = size
        while remaining:
            hold_check()
            block = stream.read(min(remaining, 1 << 20))
            _require(block, "slot file ended before its sealed length")
            snapshot.write(block)
            digest.update(block)
            remaining -= len(block)
        _require(not stream.read(1), "slot file exceeds its sealed length")
    _require(digest.hexdigest() == terminal["slots_sha256"], "slot content seal differs")
    snapshot.seek(0)


def _slots(stream, max_slot_bytes, hold_check):
    while (line := stream.readline(max_slot_bytes + 1)):
        hold_check()
        _require(len(line) <= max_slot_bytes and line.endswith(b"\n"), "oversized or truncated producer slot")
        slot = _object(line, "producer slot")
        yield slot.get("seed"), slot
    hold_check()


def _saved(output, identity):
    receipt = _object(_regular_bytes(output / "receipt.json", META_BYTES), "readout receipt")
    _require(receipt.get("status") == "complete" and receipt.get("identity") == identity,
             "saved readout belongs to another invocation")
    raw = _regular_bytes(output / "result.json", META_BYTES)
    _require(_sha(raw) == receipt.get("result_sha256"), "saved result seal differs")
    result = _object(raw, "saved result")
    _require(result.get("schema") == "s175-screen-result-v1"
             and all(result.get(key) == identity[key] for key in ("arm", "seed0", "deals", "rehearsal",
                                                                 "reservation_sha256", "terminal_sha256",
                                                                 "slots_sha256"))
             and all(result.get(key) == identity.get(key) for key in ("stage", "window", "fault_policy", "heldout_waiver")),
             "saved result does not name this reservation")
    return result


def read_once(root, *, arm, reader, reservation_sha256, terminal_sha256, saved_only=False, holds=(), producer_reader=None, reviewed_reader_sha256=None):
    """Authenticate the reservation before a one-use claim or saved-only result."""
    root = _canonical(root, directory=True)
    hold_paths = (root / "HOLD", root / "READOUT.HOLD", *(Path(path) for path in holds))

    def hold_check():
        for path in hold_paths:
            _require(not os.path.lexists(path), f"readout HOLD {path}")

    hold_check()
    revised = producer_reader is not None
    _require(revised == (reviewed_reader_sha256 is not None), "revised reader requires both pins")
    if revised:
        _require(arm in ("A", screen_duel.UNIFIED_BURY_ARM) and reader == "codex",
                 "revised policy is reserved for the named Mini A readers")
        path = Path(__file__).absolute()
        _require(_sha(_regular_bytes(path, META_BYTES)) == reviewed_reader_sha256, "revised reader seal differs")
    reservation, terminal, reader_ref = _binding(root, arm, reader, reservation_sha256, terminal_sha256,
                                                   producer_reader=producer_reader)
    identity = dict(arm=arm, root=str(root), reader=reader_ref, reservation_sha256=reservation_sha256,
                    terminal_sha256=terminal_sha256, slots_sha256=terminal["slots_sha256"],
                    source_head=terminal["source_head"],
                    seed0=terminal["seed0"], deals=terminal["deals"], rehearsal=terminal["rehearsal"])
    confirmation = terminal.get("stage") == "confirmation"
    if confirmation:
        _require(not revised, "the revised allowance only applies to the two original screens")
        identity.update(stage=terminal["stage"], window=terminal["window"], fault_policy=terminal["fault_policy"])
    elif "fault_policy" in terminal:
        identity["fault_policy"] = terminal["fault_policy"]
        if arm in (*screen_duel.WINDOWED_DEV_ARMS, screen_duel.RT6_ARM):
            identity["window"] = terminal["window"]
    if "heldout_waiver" in terminal:
        identity["heldout_waiver"] = terminal["heldout_waiver"]
    output = root / "readout"
    if revised:
        _require(not reservation["rehearsal"], "revised policy requires the full sealed screen")
        if arm == "A":
            original = _saved(_canonical(output, directory=True), identity)
            _require(original["verdict"] == "DEV_INVALID" and "outcome" not in original,
                     "original A read must have suppressed the outcome")
        else:
            _require(not os.path.lexists(output), "original A+ubv read already claimed")
        identity = dict(identity, original_reader=reader_ref,
                        reader=dict(name=reader, path=str(path), sha256=reviewed_reader_sha256),
                        fault_policy=screen_duel.REVISED_FAULT_POLICY)
        output = root / "readout-fault-allowance"
    elif os.path.lexists(root / "readout-fault-allowance") and not os.path.lexists(output):
        raise ValueError("the revised read already owns this tape")
    if os.path.lexists(output):
        result = _saved(_canonical(output, directory=True), identity)
        hold_check()
        return result
    _require(not saved_only, "no completed saved readout")

    names = screen_duel._names(reservation["package_dirs"], reservation["package_env"], arm)
    hold_check()

    def read():
        with tempfile.SpooledTemporaryFile(max_size=SPOOL_BYTES, dir=output) as snapshot:
            hold_check()
            _sealed_snapshot(root / SLOT_NAME, terminal, snapshot, hold_check)
            result = screen_duel.analyze_records(_slots(snapshot, terminal["max_slot_bytes"], hold_check),
                                                 arm=arm, names=names,
                                                 seed0=identity["seed0"], deals=identity["deals"],
                                                 rehearsal=identity["rehearsal"],
                                                 unified_model=screen_duel.bury_model(arm, reservation["package_env"]),
                                                 fault_policy=identity.get("fault_policy"),
                                                 confirmation=confirmation)
        hold_check()
        if "window" in identity:
            result["window"] = identity["window"]
        if "heldout_waiver" in identity:
            result["heldout_waiver"] = identity["heldout_waiver"]
        return dict(result, reservation_sha256=reservation_sha256, terminal_sha256=terminal_sha256,
                    slots_sha256=terminal["slots_sha256"])

    return benchmark_readout_receipt.run_once(output, identity, read)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--arm", required=True, choices=screen_duel.SCREEN_ARMS)
    parser.add_argument("--reader", required=True)
    parser.add_argument("--reservation-sha256", required=True)
    parser.add_argument("--terminal-sha256", required=True)
    parser.add_argument("--saved-only", action="store_true")
    parser.add_argument("--hold", action="append", type=Path, default=[])
    parser.add_argument("--producer-reader", type=Path)
    parser.add_argument("--reviewed-reader-sha256")
    args = parser.parse_args(argv)
    try:
        result = read_once(args.root, arm=args.arm, reader=args.reader,
                           reservation_sha256=args.reservation_sha256, terminal_sha256=args.terminal_sha256,
                           saved_only=args.saved_only, holds=args.hold, producer_reader=args.producer_reader,
                           reviewed_reader_sha256=args.reviewed_reader_sha256)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(f"S175 readout refused: {exc}", file=sys.stderr)
        return 3
    print(json.dumps({key: result[key] for key in ("arm", "deals", "rehearsal", "verdict")}, sort_keys=True))
    return 0 if result["verdict"] in ("PASS", "FAIL", "REHEARSAL_VALID") else 3


if __name__ == "__main__":
    raise SystemExit(main())
