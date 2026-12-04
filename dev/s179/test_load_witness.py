import copy
from hashlib import sha256

import pytest

from dev.s179 import load_witness


def load_scope(arm):
    return dict(schema=load_witness.SCHEMA, host="mini", boot="same-boot", cpus=10, uid=501,
                worker_pids=[] if arm == "idle" else [100, 101, 102, 103],
                worker_token=None if arm == "idle" else "s179-workers")


def load_window(arm, start):
    scope = load_scope(arm)
    command = f"{load_witness.WORKER_COMMAND} {scope['worker_token']}"
    command_digest = sha256(command.encode()).hexdigest()

    def sample(offset):
        return {
            "monotonic_ns": start + offset,
            "load1": 0.5 if arm == "idle" else 3.0,
            "load5": 0.5 if arm == "idle" else 2.0,
            "workers": [dict(pid=pid, started="Tue Dec 1 12:00 2026", command_sha256=command_digest,
                             cpu_cs=start + offset, runnable=True) for pid in scope["worker_pids"]],
        }

    return {"before": sample(0), "after": sample(9)}


def test_read_real_ps_field_shapes_and_worker_token():
    scope = load_scope("loaded")
    output = (
        "100 501 R Wed Dec  2 09:00:00 2026 0:04.02 /usr/bin/yes s179-workers\n"
        "101 501 Ss Wed Dec  2 09:00:00 2026 01:04:02 /usr/bin/yes s179-workers\n"
        "102 501 R+ Wed Dec  2 09:00:00 2026 1-01:04:02.5 /usr/bin/yes s179-workers"
    )
    rows = load_witness._worker_rows(output, scope)
    assert [row["cpu_cs"] for row in rows] == [402, 384200, 9024250]
    assert [row["runnable"] for row in rows] == [True, False, True]
    assert all(row["started"] == "Wed Dec 2 09:00:00 2026" for row in rows)
    with pytest.raises(ValueError, match="outside the admitted load crew"):
        load_witness._worker_rows(output.replace("s179-workers", "unrelated", 1), scope)


def test_host_window_requires_cpu_progress_runnable_workers_and_continuity():
    scope = load_scope("loaded")
    window = load_window("loaded", 100)
    previous = load_witness.check_window(window, scope, "loaded")
    assert load_witness.check_window(load_window("loaded", 120), scope, "loaded", previous)["monotonic_ns"] == 129
    with pytest.raises(ValueError, match="ordered and nonoverlapping"):
        load_witness.check_window(load_window("loaded", 105), scope, "loaded", previous)
    changes = [
        ("not all runnable", "runnable", False),
        ("command differs", "command_sha256", "a" * 64),
        ("changed identity", "started", "Wed Dec 2 09:00 2026"),
        ("did not advance CPU time", "cpu_cs", 100),
    ]
    for message, key, value in changes:
        bad = copy.deepcopy(window)
        bad["after"]["workers"][0][key] = value
        with pytest.raises(ValueError, match=message):
            load_witness.check_window(bad, scope, "loaded")
    window["before"]["workers"].pop()
    with pytest.raises(ValueError, match="named worker is absent"):
        load_witness.check_window(window, scope, "loaded")


def test_idle_scope_proves_headroom_and_no_named_workers():
    scope = load_scope("idle")
    load_witness.check_scope(scope, "mini", "idle")
    with pytest.raises(ValueError, match="wrong host"):
        load_witness.check_scope(scope, "ultra", "idle")
    with pytest.raises(ValueError, match="cannot name load workers"):
        load_witness.check_scope(load_scope("loaded"), "mini", "idle")
    bad = load_window("idle", 100)
    bad["before"]["load1"] = 10
    with pytest.raises(ValueError, match="no measured CPU headroom"):
        load_witness.check_window(bad, scope, "idle")



def test_requires_exactly_the_named_four_worker_protocol():
    scope = load_scope("loaded")
    load_witness.check_scope(scope, "mini", "loaded")
    with pytest.raises(ValueError, match="exactly 4"):
        load_witness.check_scope(dict(scope, worker_pids=[100, 101, 102]), "mini", "loaded")
    bad = load_window("loaded", 100)
    del bad["before"]["load5"]
    with pytest.raises(ValueError, match="five-minute"):
        load_witness.check_window(bad, scope, "loaded")
    with pytest.raises(ValueError, match="outside the admitted load crew"):
        load_witness._worker_rows("100 501 R Wed Dec  2 09:00:00 2026 0:04.02 /tmp/yes s179-workers", scope)


def test_legacy_witness_keeps_its_saturation_rule():
    scope = dict(load_scope("loaded"), schema=load_witness.LEGACY_SCHEMA, cpus=2)
    load_witness.check_scope(scope, "mini", "loaded")
    window = load_window("loaded", 100)
    for sample in window.values():
        del sample["load5"]
    load_witness.check_window(window, scope, "loaded")
    window["before"]["load1"] = 1
    with pytest.raises(ValueError, match="oversubscription"):
        load_witness.check_window(window, scope, "loaded")
