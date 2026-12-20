import json
import sys

import pytest

import c2_smoke as lane


@pytest.mark.parametrize("hold", ["HOLD", "READOUT.HOLD", "launcher.HOLD"])
def test_hold_before_any_child(tmp_path, hold):
    (tmp_path / hold).touch()
    with pytest.raises(RuntimeError, match="held"):
        lane.supervise(tmp_path, ["never"], 1)
    assert not list(tmp_path.glob("child*"))


def test_forced_child_fault_and_watchdog(tmp_path):
    for case, code, error, seconds in (
        ("fault", "raise SystemExit(7)", RuntimeError, 10),
        ("hung", "import time;time.sleep(30)", TimeoutError, 0),
    ):
        root = tmp_path / case
        root.mkdir()
        with pytest.raises(error):
            lane.supervise(root, [sys.executable, "-c", code], seconds)
        assert not (root / "terminal.json").exists()
        assert len(list(root.glob("child-*.log"))) == 16


def test_one_wave_with_ordered_seals(tmp_path):
    script = """import sys,time,pathlib
root=pathlib.Path(sys.argv[1])
if sys.argv[2]=='--capture':
    (root/('ready-'+sys.argv[-1])).touch()
    while len(list(root.glob('ready-*')))<16:
        time.sleep(0.02)
    print(sys.argv[-1])
else:
    assert sys.argv[2]=='--seal-shards' and sys.argv[3:]==list(map(str,range(16)))
    (root/'terminal.json').touch()
"""
    cmd = [sys.executable, "-c", script, str(tmp_path)]
    lane.supervise(tmp_path, cmd, 20)
    assert (tmp_path / "terminal.json").exists()
    with pytest.raises(FileExistsError):
        lane.supervise(tmp_path, cmd, 20)


def test_queue_tied_to_exact_first_entry(tmp_path):
    path = tmp_path / "queue.json"
    entry = {
        "id": lane.ROOT.name,
        "sha": "exact",
        "state": "released",
        "launcher": str(lane.TREE / "dev/s171/c2_smoke.sh"),
    }
    path.write_text(json.dumps({"hosts": {"ultra": [entry]}}))
    lane.queue(path, "exact")
    with pytest.raises(ValueError):
        lane.queue(path, "wrong")
    path.write_text(json.dumps({"hosts": {"ultra": [entry, {"state": "running"}]}}))
    with pytest.raises(ValueError):
        lane.queue(path, "exact")
