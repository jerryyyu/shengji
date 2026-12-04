import hashlib
import json

import pytest

from dev.s175 import b_handoff as b


def sealed_terminal():
    report = dict(schema="rt5-full-b-post-fit-proof-v1", arm="B", launcher_sha256=b.IDENTITY,
                  queue_content_sha256=b.QUEUE_SHA, source_head=b.SOURCE_HEAD, fit_plan_sha256=b.PLAN_SHA,
                  fit_sha256=b.FIT_SHA, selected_sha256="a"*64, polish_epochs=8, best_epoch=3,
                  selected=str(b.SOURCE_ROOT / "B/polish/selected.pt"))
    raw = json.dumps(report).encode()
    proof = dict(schema="rt5-full-b-proof-v1", lane=b.LANE, identity=b.IDENTITY, source_head=b.SOURCE_HEAD,
                 fit_sha256=b.FIT_SHA, queue_content_sha256=b.QUEUE_SHA, resource_price_sha256=b.PRICE_SHA,
                 fit_plan_sha256=b.PLAN_SHA, report_sha256=hashlib.sha256(raw).hexdigest(),
                 selected_sha256=report["selected_sha256"])
    details = json.dumps(dict(proof=proof, rc=0), sort_keys=True)
    line = f"LANE DONE {b.LANE} 2026-12-04T04:10:00Z {details} rc=0"
    return line, json.dumps(proof).encode(), raw


def test_only_successful_exact_terminal_admits_selection():
    status, proof, report = sealed_terminal()
    assert b.terminal_selection(status + "\nLANE UNLOCKED", proof, report) == ("a"*64, 3)
    for corrupt in (status[:-5], status.replace(" DONE ", " PAUSED "), status.replace(b.IDENTITY, "0"*64),
                    status + "\n" + status):
        with pytest.raises(ValueError):
            b.terminal_selection(corrupt, proof, report)
    with pytest.raises(ValueError, match="disagree"):
        b.terminal_selection(status, proof, report + b" ")
