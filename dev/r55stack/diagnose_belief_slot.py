"""Project the belief validity counters for one sealed invalid stack mirror."""
from collections import Counter
import json
import os
from pathlib import Path

import arms
import readout
import s167_readout
from sealed_reader import ReadoutHold, _verified

ROOT = Path("/Users/jeryyu/fleet/codex-r55-stack-screen-v1/output")
SOURCE = "dbaae4a2ae43a8f82fe62476146e3ce6e75948df"
DISPATCH = "a5538de921963a0af1e10afe5ae3b77cb764f3a9b4bddea0279708ece6ea50aa"
ADMISSION_SHA256 = "63b907d6d7f5c372713944ca4b6db0758ee87ec38c5bcb8ee0d2a21ea9d069a0"
TERMINAL_SHA256 = "cfe975ed4a10a7b5e2fd326d5efdffcc6cea1e0e1f37f25f0a85de9cd66fe085"
INVALID_SHA256 = "826a94b20a0fe0e8480b8a4cd9043310b74076ed3b09e2ea55c032bca98e6f9f"
SEED = 2731001268
MIRROR = 0
INVALID_REASON = f"seed {SEED} m{MIRROR}: belief draw faults or missing exposure on a side"


def _check_holds():
    paths = [ROOT / name for name in ("HOLD", "READOUT.HOLD", "readout.HOLD")]
    paths.extend(ROOT.parent / name for name in (
        "HOLD", "launcher.HOLD", "screen.HOLD", "READOUT.HOLD", "readout.HOLD"
    ))
    for path in paths:
        if os.path.lexists(path):
            raise ReadoutHold(f"readout HOLD {path}")


def _require_fields(record, expected, label):
    if any(type(record.get(key)) is not type(value) or record[key] != value
           for key, value in expected.items()):
        raise ValueError(f"{label} does not match the sealed run")


def _project(row):
    plays, audits, stages = (row[k] for k in ("plays", "exact_by_play", "play_stages"))
    if len(plays) != len(audits) or len(plays) != len(stages) or not plays:
        raise ValueError("incomplete play evidence")
    guard_fallbacks = {side: dict.fromkeys(s167_readout.FALLBACK_KEYS, 0) for side in readout.SIDES}
    play_fallbacks = {side: dict(play=0, belief=0) for side in readout.SIDES}
    repeats = {side: Counter() for side in readout.SIDES}
    faults = dict.fromkeys(readout.SIDES, 0)
    exposure = dict.fromkeys(readout.SIDES, 0)
    for index, (play, audit, stage) in enumerate(zip(plays, audits, stages, strict=True)):
        seat, _, _, _, cards, *_ = audit
        if not readout._seat(seat):
            raise ValueError("invalid play seat")
        side = "ex" if seat % 2 == MIRROR else "def"
        if len(play) != 5 or play[0] != side:
            raise ValueError("invalid play side or shape")
        fields = [*play, *stage["belief"], seat, cards]
        if s167_readout._play_reasons("target mirror", index, fields, side, guard_fallbacks[side],
                                     repeats, faults, exposure):
            raise ValueError(f"invalid belief evidence at play {index}")
        play_fallbacks[side]["play"] += play[1] == "fallback"
        play_fallbacks[side]["belief"] += play[3] == 1
    if not (any(faults.values()) or any(any(c.values()) for c in guard_fallbacks.values())
            or not all(exposure.values())):
        raise ValueError("the projected counters do not reproduce the validity failure")
    return dict(seed=SEED, mirror=MIRROR, model_faults=faults, guard_fallbacks=guard_fallbacks,
                play_fallbacks=play_fallbacks, witnessed_draws=exposure)


def diagnose():
    """Verify admission and the full seal chain before opening the single target slot."""
    _check_holds()
    admission = _verified(ROOT.parent / "screen.admission", ADMISSION_SHA256)
    if {f"source={SOURCE}".encode(), f"identity={DISPATCH}".encode(), b"reader=Codex"} - set(admission.splitlines()):
        raise ValueError("admission does not name the source, dispatch and reader")
    first_seed, deals = arms.reservation("STACK", "screen")
    names = arms.expected_names("STACK")
    terminal = json.loads(_verified(ROOT / "terminal.json", TERMINAL_SHA256))
    _require_fields(terminal, dict(schema="s170-terminal-v1", root=str(ROOT), status="LANE DONE",
                                   arm="STACK", kind="screen", rehearsal=False, workers=8,
                                   first_seed=first_seed, deals=deals, reserved_deals=deals,
                                   play_cap_seconds=300, dispatch_sha256=DISPATCH,
                                   exploiter_name=names["ex"], defender_name=names["def"]), "terminal")
    saved = json.loads(_verified(ROOT / "readout/result.json", INVALID_SHA256))
    _require_fields(saved, dict(terminal_sha256=TERMINAL_SHA256, arm="STACK", kind="screen",
                                verdict="DEV_INVALID", reason=INVALID_REASON, seed=SEED,
                                rehearsal=False, deals=deals), "saved result")
    manifest = json.loads(_verified(ROOT / "slot-seals.json", terminal["manifest_sha256"]))
    if not isinstance(manifest, dict) or manifest.keys() != {str(seed) for seed in range(first_seed, first_seed + deals)}:
        raise ValueError("slot reservation mismatch")
    _check_holds()
    slot = json.loads(_verified(ROOT / "slots" / str(SEED) / "result.json", manifest[str(SEED)]))
    _require_fields(slot, dict(schema="s170-seed-v1", seed=SEED, arm="STACK", kind="screen",
                               status="complete", names=dict(ex=names["ex"], defender=names["def"])), "slot")
    mirrors = slot["mirrors"]
    if not isinstance(mirrors, list) or len(mirrors) != 2:
        raise ValueError("invalid mirror count")
    row = mirrors[MIRROR]
    _require_fields(row, dict(mirror=MIRROR, ex_team=MIRROR, names=names), "mirror")
    report = _project(row)
    _check_holds()
    return report


if __name__ == "__main__":
    print(json.dumps(diagnose(), sort_keys=True))
