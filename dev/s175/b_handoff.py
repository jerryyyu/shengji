"""Verify the Ultra B selection proof before Mini consumes a relocated checkpoint."""
import hashlib
import json
from pathlib import Path
import re

from . import heldout_loss

LANE = "rt5-full-b-after-polish-a-dec03-r2"
IDENTITY = "a6df6c1dc2d914b9f48a36c48dfe82223faf26edd2d3450938b1937d40e05889"
QUEUE_SHA = "3ddfb99fe6d4f5ac842a49845b5b8be2a3588047aaaa8cb61058e990ba110f56"
PRICE_SHA = "d84e54004e232d8398d93bbe12a903bd2ea3269c2093264093c25ed6970cf7b2"
PLAN_SHA = "d678b6270fcdfec443aa26afcf3e8efde4c2f29ae04e87b3b6f032bcfa1afb4b"
FIT_SHA = "d60d33f2cf7731be82cb3ee622dd2c2ad352bdac5c89909a4c266052024d41dd"
SOURCE_HEAD = "880e33469b81de4d70ee7d62dabd87d055b48c4e"
SOURCE_ROOT = Path("/Users/jeryyu/fleet/codex-rt5-fit-smoke-dec01")
FIT_SETTINGS_SHA = "2cc492a38a3d34825c7987a7d6ca816159e8bc6ef2cae9d4e70e86d20e9f2a8e"
INIT_SHA = "105b4868772b13b3f3f4c79552d4f0a1715a29eccf2276ee764994d3688b3f01"

def terminal_selection(status, proof_bytes, report_bytes):
    prefix = rf"LANE DONE {LANE} \d{{4}}-\d{{2}}-\d{{2}}T\d{{2}}:\d{{2}}:\d{{2}}Z"
    states = [line for line in status.splitlines()
              if re.match(rf"LANE (DONE|ABORT|PAUSED) {LANE} ", line)]
    if len(states) != 1:
        raise ValueError("expected one terminal for the exact Ultra B lane")
    done = re.fullmatch(prefix + r" (\{.*\}) rc=0", states[0])
    if not done:
        raise ValueError("Ultra B has no successful terminal")
    proof, report = json.loads(proof_bytes), json.loads(report_bytes)
    selected_sha = proof.get("selected_sha256")
    wanted = dict(schema="rt5-full-b-proof-v1", lane=LANE, identity=IDENTITY, source_head=SOURCE_HEAD,
                  fit_sha256=FIT_SHA, report_sha256=hashlib.sha256(report_bytes).hexdigest(),
                  queue_content_sha256=QUEUE_SHA, resource_price_sha256=PRICE_SHA, fit_plan_sha256=PLAN_SHA)
    report_wanted = dict(schema="rt5-full-b-post-fit-proof-v1", arm="B", launcher_sha256=IDENTITY,
                         queue_content_sha256=QUEUE_SHA, source_head=SOURCE_HEAD,
                         fit_plan_sha256=PLAN_SHA, fit_sha256=FIT_SHA, selected_sha256=selected_sha,
                         selected=str(SOURCE_ROOT / "B/polish/selected.pt"), polish_epochs=8)
    if (json.loads(done[1]) != {"proof": proof, "rc": 0}
            or any(proof.get(key) != value for key, value in wanted.items())
            or any(report.get(key) != value for key, value in report_wanted.items())
            or not isinstance(selected_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", selected_sha)
            or type(report.get("best_epoch")) is not int or not 0 <= report["best_epoch"] <= 8):
        raise ValueError("Ultra B terminal, proof and selected checkpoint disagree")
    return selected_sha, report["best_epoch"]


def verify_selection(root, records):
    status = (records / "full.status").read_text()
    selected_sha, selected_epoch = terminal_selection(status, (records / "full.proof.json").read_bytes(),
                                      (records / "full.json").read_bytes())
    selected = root / "B/polish/selected.pt"
    _, _, digest, epoch = heldout_loss.load_matched_candidate(selected, FIT_SETTINGS_SHA, INIT_SHA,
                                                             source_fit=SOURCE_ROOT / "B")
    if (digest, epoch) != (selected_sha, selected_epoch):
        raise ValueError("relocated checkpoint differs from the Ultra B terminal")
    return heldout_loss.selection_identity(selected, digest, epoch, FIT_SETTINGS_SHA, INIT_SHA)
