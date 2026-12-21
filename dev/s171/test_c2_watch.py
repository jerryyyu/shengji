import json
import multiprocessing
import time

import pytest
from c2_transfer import Transfer, arm_seal
from c2_watch import guarded


class Guest(Transfer):
    def clock(self):
        return [(0, 1)] * 3

    async def drive(self, output, policy):
        (output / "report.json").write_text(json.dumps({"bot": policy}))
        if policy == "command":
            (output / "cwd").write_text(self.command("pwd"))
        if policy == "fail":
            return 1
        if policy == "hold":
            (output.parent.parent / "HOLD").touch()
        if policy in ("hold", "block"):
            # Deliberately block the event loop so an asyncio timeout cannot fire.
            time.sleep(60)
        (output / "clock.json").write_text("{}")
        return 0


def guest():
    return Guest("baseline-fixture10000", None, None, url="http://127.0.0.1:8888")


def test_child_hands_back_real_transfer_seal(tmp_path):
    transfer = guest()
    pin = guarded(transfer, tmp_path, "served", deadline=time.monotonic() + 10)
    assert pin == arm_seal(tmp_path / transfer.dest.name)


@pytest.mark.parametrize("case", ["block", "hold", "fail"])
def test_interrupt_preserves_partial_and_reaps_owned_child(tmp_path, case):
    prior = set(multiprocessing.active_children())
    root = tmp_path / "packet"
    root.mkdir()
    start = time.monotonic()
    deadline = start + (2 if case == "block" else 15)
    match = {"block": "deadline", "hold": "HOLD", "fail": "without success"}[case]
    with pytest.raises((RuntimeError, TimeoutError), match=match):
        guarded(guest(), root, case, deadline=deadline)
    assert time.monotonic() - start < 10
    assert set(multiprocessing.active_children()) <= prior
    output = root / guest().dest.name
    assert (output / "report.json").exists() and not (output / "clock.json").exists()


@pytest.mark.parametrize("marker", ["HOLD", "launcher.HOLD"])
def test_preexisting_hold_refuses_before_client_start(tmp_path, marker):
    (tmp_path / marker).touch()
    with pytest.raises(RuntimeError, match="HOLD"):
        guarded(guest(), tmp_path, "served", deadline=time.monotonic() + 10)
    assert not (tmp_path / guest().dest.name).exists()
