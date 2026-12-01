"""One-shot informational estimates for the invalid BD-16 confirmation."""
import argparse
import json
import os
from pathlib import Path
import subprocess

import arms
import readout
from sealed_reader import _digest, _verified, ReadoutHold

PACKET = Path("/Users/jeryyu/fleet/codex-bd16-confirm-v1")
IDENTITY = "9a4b7fc17ea6cd0b9bbac11ba8a648e7981b0eb36fd1d6fb100d5689a2bc95d8"
TERMINAL = "ccc0e8484f07da1561df5a7579e90ed12432153c8a83a46460dd8297701fab4b"
INVALID_RESULT = "b412a9757e67ac311f02e79c964192867241bbeec83cf83a7027eff09bd01ce8"
KIND = "confirmation"
LABEL = "informational, invalid run"


def summarize(slots, *, prior_validity, names):
    arm = arms.BD16_ARM
    _, count = arms.reservation(arm, KIND)
    check, rows = readout.validate(slots, arm=arm, kind=KIND, deals=count, names=names)
    locations = check.pop("first_belief_fallback", {})
    if (rows is not None or check != prior_validity or check["verdict"] != "DEV_INVALID"
            or set(locations) != {"ex"} or check["counts"]["ex"]["belief_fallback"] != 1
            or check["counts"]["def"]["belief_fallback"] != 0 or len(check["reasons"]) != 1
            or not check["reasons"][0].startswith("arm_fault_ceilings: arm 'ex' belief_fallback: 1 ")):
        raise ValueError("validity does not reproduce the single saved candidate belief fallback")
    fault = locations["ex"]
    levels = {s: sum(m["ex_levels"] for m in slots[s]["mirrors"]) / 2 for s in sorted(slots)}
    all_pairs = readout.boot(list(levels.values()))
    del levels[fault["seed"]]
    sensitivity = readout.boot(list(levels.values()))
    return dict(verdict="DEV_INVALID", label=LABEL, fault=fault,
                all_pairs=dict(pairs=count, levels=all_pairs),
                excluding_fault_pair=dict(pairs=count - 1, levels=sensitivity))


def read_once(reader_sha):
    root = PACKET / "output"
    if root != root.resolve() or not root.is_dir():
        raise ValueError("wrong run root")
    holds = [PACKET / p for p in ("HOLD", "launcher.HOLD", "confirmation.HOLD", "READOUT.HOLD", "readout.HOLD")]
    holds.extend(root / p for p in ("HOLD", "READOUT.HOLD"))

    def guard():
        if any(os.path.lexists(p) for p in holds):
            raise ReadoutHold("BD-16 readout HOLD")

    guard()
    _verified(Path(__file__).resolve(), reader_sha)
    # The original saved-only entry verifies its launcher, source, admission, named
    # reader, DONE, wiring and invalid receipt. It cannot open a slot.
    original = subprocess.run(["/bin/bash", str(PACKET / "launcher.sh"), "saved", KIND, IDENTITY, TERMINAL],
                              capture_output=True, text=True)
    prior = json.loads(_verified(root / "readout/result.json", INVALID_RESULT))
    if (original.returncode != 3 or not original.stdout.strip()
            or json.loads(original.stdout.strip().splitlines()[-1]) !=
            {k: prior[k] for k in ("verdict", "validity") if k in prior}
            or prior["verdict"] != "DEV_INVALID" or prior["terminal_sha256"] != TERMINAL):
        raise ValueError("original saved-only reader did not verify the named invalid result")
    terminal = json.loads(_verified(root / "terminal.json", TERMINAL))
    start, count = arms.reservation(arms.BD16_ARM, KIND)
    if (terminal["status"], terminal["root"], terminal["arm"], terminal["kind"], terminal["first_seed"],
        terminal["deals"], terminal["reserved_deals"], terminal["dispatch_sha256"], terminal["rehearsal"]) != (
            "LANE DONE", str(root), arms.BD16_ARM, KIND, start, count, count, IDENTITY, False):
        raise ValueError("terminal reservation differs")
    dest = root / "informational-readout"
    identity = dict(terminal_sha256=TERMINAL, invalid_result_sha256=INVALID_RESULT, reader_sha256=reader_sha)
    if os.path.lexists(dest):
        if dest.resolve() != dest or (dest / "receipt.json").resolve() != dest / "receipt.json":
            raise ValueError("noncanonical saved informational receipt")
        receipt = json.loads((dest / "receipt.json").read_bytes())
        if receipt["identity"] != identity:
            raise ValueError("informational read already claimed by another identity")
        return json.loads(_verified(dest / "result.json", receipt["result_sha256"]))
    manifest = json.loads(_verified(root / "slot-seals.json", terminal["manifest_sha256"]))
    seeds = range(start, start + count)
    expected = {str(s) for s in seeds}
    slot_root = root / "slots"
    if slot_root.resolve() != slot_root or set(manifest) != expected or {p.name for p in slot_root.iterdir()} != expected:
        raise ValueError("slot reservation mismatch")
    guard()
    dest.mkdir()
    slots = {}
    for seed in seeds:
        guard()
        slots[seed] = json.loads(_verified(slot_root / str(seed) / "result.json", manifest[str(seed)]))
    guard()
    result = summarize(slots, prior_validity=prior["validity"], names=prior["names"])
    body = json.dumps(dict(**identity, **result), allow_nan=False, sort_keys=True).encode()
    guard()
    (dest / "result.json").write_bytes(body)
    tmp = dest / "receipt.tmp"
    tmp.write_text(json.dumps(dict(identity=identity, result_sha256=_digest(body))))
    guard()
    tmp.rename(dest / "receipt.json")
    return json.loads(body)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reader-sha256", required=True)
    print(json.dumps(read_once(parser.parse_args().reader_sha256), sort_keys=True))
