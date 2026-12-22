"""Exercise detached cleanup with a local executable that has no Fly access."""

import json
import time
from hashlib import sha256

import pytest
from c2_cleanup import _watch, arm_cleanup
from c2_cli import FlyCLI, elapsed

APP = "shengji-c2-load-fixture1"
MACHINE = "1234567890ab"


@pytest.fixture
def cli(tmp_path):
    tool = tmp_path / "fixture"
    body = b"""#!/bin/sh
echo "$*" >> calls
case "$1 $2" in
"machine list") cat inventory ;;
"machine destroy") echo '[]' > inventory ;;
*) exit 8 ;;
esac
"""
    tool.write_bytes(body)
    tool.chmod(0o700)
    return FlyCLI.bind(tool, tmp_path / "isolated", APP, pin=sha256(body).hexdigest())


def test_independent_cleanup_survives_return_and_observes_absence(cli, tmp_path):
    (cli.directory / "inventory").write_text(json.dumps([{"id": MACHINE, "name": APP}]))
    arm_cleanup(cli, tmp_path, MACHINE, deadline=elapsed() + 1)
    end = tmp_path / "cleanup-ended.json"
    stop = time.monotonic() + 5
    while not end.exists() and time.monotonic() < stop:
        time.sleep(0.05)
    assert json.loads(end.read_bytes()) == {"absent_machine": MACHINE}
    listing = f"machine list -a {APP} --json"
    assert (cli.directory / "calls").read_text().splitlines() == [
        listing,
        f"machine destroy {MACHINE} --force -a {APP}",
        listing,
    ]


def test_no_second_destroy_after_cleanup(cli, tmp_path):
    (tmp_path / "teardown.json").write_text(json.dumps({"absent": APP}))
    _watch(cli, tmp_path, MACHINE, deadline=0)
    assert not (cli.directory / "calls").exists()


def test_no_destroy_on_replacement(cli, tmp_path):
    (tmp_path / "teardown.json").write_text("{")
    (cli.directory / "inventory").write_text(json.dumps([{"name": APP, "id": "abcdef012345"}]))
    _watch(cli, tmp_path, MACHINE, deadline=0)
    assert "destroy" not in (cli.directory / "calls").read_text()


def test_renamed_machine_neither_destroyed_nor_declared_absent(cli, tmp_path):
    (cli.directory / "inventory").write_text(json.dumps([{"name": "different", "id": MACHINE}]))
    with pytest.raises(ValueError, match="machine identity"):
        _watch(cli, tmp_path, MACHINE, deadline=0)
    assert "destroy" not in (cli.directory / "calls").read_text()
    assert not (tmp_path / "cleanup-ended.json").exists()
