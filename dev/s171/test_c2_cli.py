import subprocess
from hashlib import sha256

import pytest
from c2_cli import FlyCLI

APP = "shengji-c2-load-fixture1"


@pytest.fixture
def cli(tmp_path):
    binary = tmp_path / "fixture"
    body = b"""#!/bin/sh
echo diagnostic >&2
test -z "$FLY_APP" || exit 9
case "$1" in
machine) exec /bin/sleep 30 ;;
ips) exit 7 ;;
*) echo "$PWD" ;;
esac
"""
    binary.write_bytes(body)
    binary.chmod(0o700)
    return FlyCLI.bind(binary, tmp_path / "isolated", APP, pin=sha256(body).hexdigest())


def test_bounded_command_and_proxy_share_isolation(cli, tmp_path, monkeypatch):
    monkeypatch.setenv("FLY_APP", "unrelated")
    assert cli("apps", "list", "--org", "personal", "--json", timeout=2).strip() == str(cli.directory)
    assert cli("platform", "regions", "--json", timeout=2).strip() == str(cli.directory)
    with pytest.raises(ValueError, match="target"):
        cli("platform", "regions", "--json", "--debug", timeout=2)
    with (tmp_path / "log").open("xb") as log:
        proxy = cli.proxy(["proxy", "8011:8080", "guest", "--bind-addr", "127.0.0.1", "-a", APP], log)
        assert proxy.wait(3) == 0
    assert (tmp_path / "log").read_text().splitlines() == ["diagnostic", str(cli.directory)]


def test_refuses_timeout_nonzero_and_wrong_target(cli):
    with pytest.raises(subprocess.TimeoutExpired):
        cli("machine", "list", "-a", APP, timeout=0.1)
    with pytest.raises(subprocess.CalledProcessError):
        cli("ips", "list", "-a", APP, timeout=2)
    with pytest.raises(ValueError, match="target"):
        cli("ips", "list", "-a", "other", timeout=2)
    with pytest.raises(ValueError, match="operation"):
        cli("apps", "destroy", "other", "--yes", timeout=2)


def test_binding_and_drift(cli, tmp_path):
    with pytest.raises(ValueError, match="identity"):
        FlyCLI.bind(cli.binary, tmp_path / "other", APP, pin="0" * 64)
    cli.binary.write_bytes(b"changed")
    with pytest.raises(RuntimeError, match="changed"):
        cli("machine", "list", "-a", APP, timeout=2)


def test_no_ambient_config(cli):
    (cli.directory / "fly.toml").touch()
    with pytest.raises(RuntimeError, match="config"):
        cli("ips", "list", "-a", APP, timeout=2)


def test_spawned_client_uses_pinned_cli_and_arm_deadline(cli, tmp_path, monkeypatch):
    import time

    import c2_remote
    from c2_fly import Session
    from c2_watch import guarded
    from test_c2_fly import PLAN
    from test_c2_watch import Guest

    root = tmp_path / "work"
    root.mkdir()
    session = Session(PLAN, root, cli)
    session.machine = "abcdef123456"
    monkeypatch.setattr(c2_remote, "arm_inputs", lambda _: ({}, ("served", "pooled")))
    link = c2_remote.PrivateLink(session, tmp_path, ("served", "pooled"))
    link.end = time.monotonic() + 10
    arm = Guest("baseline-fixture10000", link.command, link.get, url="http://127.0.0.1:8888")
    guarded(arm, root, "command", deadline=link.end)
    assert (root / arm.dest.name / "cwd").read_text().strip() == str(cli.directory)
