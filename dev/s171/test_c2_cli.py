import subprocess
from hashlib import sha256

import pytest
from c2_cli import UPLOAD_SECONDS, FlyCLI, elapsed

APP = "shengji-c2-load-fixture1"


@pytest.fixture
def cli(tmp_path):
    binary = tmp_path / "fixture"
    body = b"""#!/bin/sh
echo diagnostic >&2
test -z "$FLY_APP" || exit 9
case "$1" in
ssh) if test "$2 $3" = "sftp put"; then exec /bin/cat "$4"; fi; echo "$PWD" ;;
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
    import c2_remote
    from c2_fly import Session
    from c2_watch import guarded
    from test_c2_fly import PLAN, Fake
    from test_c2_watch import Guest

    root = tmp_path / "work"
    root.mkdir()
    session = Session(PLAN, root, Fake())
    published = []
    session.publisher = lambda: published.append(session.app)
    session.provision()
    assert published == [APP]
    session.transport = cli
    monkeypatch.setattr(c2_remote, "arm_inputs", lambda _: ({}, ("served", "pooled")))
    link = c2_remote.PrivateLink(session, tmp_path, ("served", "pooled"))
    link.end = elapsed() + 10
    arm = Guest("baseline-fixture10000", link.command, link.get, url="http://127.0.0.1:8888")
    guarded(arm, root, "command", deadline=link.end)
    assert (root / arm.dest.name / "cwd").read_text().strip() == str(cli.directory)


def test_relative_models_survive_isolated_cli_directory(cli, tmp_path, monkeypatch):
    import json
    from pathlib import Path

    import c2_remote
    from c2_fly import Session
    from test_c2_fly import PLAN

    monkeypatch.chdir(tmp_path)
    models = Path("models")
    models.mkdir()
    shadow = cli.directory / models
    shadow.mkdir()
    manifest = json.loads((Path(c2_remote.__file__).resolve().parents[2] / "server/releases/r57.json").read_bytes())
    for package in manifest["packages"].values():
        (models / package["basename"]).write_bytes(b"verified")
        (shadow / package["basename"]).write_bytes(b"unrelated")

    def local_env(m, paths):
        assert paths and all(Path(path).read_bytes() == b"verified" for path in paths.values())
        return dict(m["env"])

    monkeypatch.setattr(c2_remote.releases, "local_env", local_env)
    monkeypatch.setattr("shengji.eval.served_config.registry_name", lambda env: "candidate")
    session = Session(PLAN, tmp_path / "work", cli)
    session.machine = "abcdef123456"
    link = c2_remote.PrivateLink(session, models)
    link.end = session.deadline
    for path in link.pins:
        assert link.run("sftp", "put", str(path), "/models/" + path.name, "--mode", "0600") == "verified"


def test_only_machine_bound_put_accepts_upload_timeout(cli, tmp_path):
    package = tmp_path / "package"
    package.write_text("fixture")
    put = ("ssh", "sftp", "put", str(package), "/models/package", "--mode", "0600", "-a", APP, "--machine")
    assert cli(*put, "abcdef123456", timeout=UPLOAD_SECONDS) == "fixture"
    for args in (
        (*put, "abcdef123456"),
        (*put, "wrong"),
        (*put[:2], "get", *put[3:], "abcdef123456"),
        ("apps", "destroy", APP, "--yes"),
    ):
        with pytest.raises(ValueError, match="bounded"):
            cli(*args, timeout=UPLOAD_SECONDS + int(args == (*put, "abcdef123456")))


def test_read_waits_only_between_attempts(monkeypatch):
    import c2_cli

    waits = []
    monkeypatch.setattr(c2_cli.time, "sleep", waits.append)

    def fail():
        raise subprocess.TimeoutExpired("read", 1)

    with pytest.raises(subprocess.TimeoutExpired):
        c2_cli.retry_read("inventory", fail)
    assert waits == [3, 3]


@pytest.mark.parametrize("fault", ["none", "digest", "target", "local", "hold", "auth", "timeout"])
def test_publication_before_provision_and_inside_cleanup(cli, tmp_path, monkeypatch, fault):
    import json
    from pathlib import Path

    import c2_dispatch as dispatch
    from c2_fly import Plan, Session
    from test_c2_fly import Fake

    digest = "sha256:" + "a" * 64
    repo = "registry.fly.io/" + ("other" if fault == "target" else APP)
    image = repo + "@" + digest
    fake = Fake()
    session = Session(Plan("fixture1", image), tmp_path / "run", fake)
    events = []

    def inspect(tag, expected, pin):
        assert tag == repo + ":guest-" + "a" * 64 and expected == digest
        assert ("apps", "create") in fake.calls and ("machine", "run") not in fake.calls
        if fault == "local":
            raise ValueError("local drift")

    def auth(args, **kwargs):
        assert args == [str(cli.binary), "auth", "docker"]
        conf = Path(kwargs["env"]["DOCKER_CONFIG"])
        assert conf.parent == cli.directory
        events.append(conf)
        if fault == "hold":
            (session.root / "HOLD").touch()
        if fault == "auth":
            raise RuntimeError("login refused")

    def push(args, **kwargs):
        assert args[1:] == ["image", "push", "--platform", "linux/amd64", repo + ":guest-" + "a" * 64]
        assert Path(kwargs["env"]["DOCKER_CONFIG"]) == events[0]
        if fault == "timeout":
            raise subprocess.TimeoutExpired(args, 240)
        return "digest: " + ("sha256:" + "b" * 64 if fault == "digest" else digest)

    monkeypatch.setattr(dispatch, "local_image", inspect)
    monkeypatch.setattr(subprocess, "run", auth)
    monkeypatch.setattr(subprocess, "check_output", push)
    session.publisher = lambda: dispatch.publish(cli, image, "pin", root=session.root)
    if fault == "none":
        session.run(fake.collect)
        assert json.loads((session.root / "published.json").read_text()) == {"image": image}
        assert len(fake.arms) == 108
    else:
        with pytest.raises((ValueError, RuntimeError, subprocess.TimeoutExpired)):
            session.run(fake.collect)
        assert ("machine", "run") not in fake.calls
        assert not (session.root / "terminal.json").exists()
    assert fake.calls[-2:] == [("apps", "destroy"), ("apps", "list")]
    assert all(not conf.exists() for conf in events)


@pytest.mark.parametrize("fault", ["none", "busy", "queue", "release", "hold", "occupied", "host", "duplicate", "retired"])
def test_timing_admission(tmp_path, monkeypatch, fault):
    import json

    import c2_dispatch as dispatch

    token = "a" * 64
    row = {"id": dispatch.NAME, "state": "released", "sha": token, "kind": "benchmark", "launcher": str(dispatch.SCRIPT)}
    hosts = {"fly": [row], "ultra": [{"state": "running"}]}
    if fault == "busy":
        hosts["fly"].append({"state": "running"})
    if fault == "queue":
        row["sha"] = "b" * 64
    if fault == "retired":
        hosts["cloud"] = hosts.pop("fly")
    if fault == "duplicate":
        hosts["fly"].append(row)
    if fault == "hold":
        (tmp_path / "READOUT.HOLD").touch()
    if fault == "occupied":
        (tmp_path / "run").mkdir()
    queue = tmp_path / "queue"
    queue.write_text(json.dumps({"hosts": hosts}))
    (tmp_path / "launcher.RELEASE").write_text("bad" if fault == "release" else token)
    monkeypatch.setattr(dispatch, "BASE", tmp_path)
    monkeypatch.setattr(dispatch.socket, "gethostname", lambda: "wrong" if fault == "host" else "Jerrys-Mac-mini.local")
    if fault == "none":
        dispatch.admission(tmp_path, queue, token)
    else:
        with pytest.raises(ValueError):
            dispatch.admission(tmp_path, queue, token)


@pytest.mark.parametrize("foreign", ["scripts", "shengji", "benchmark"])
def test_foreign_import_rejected_before_claim(tmp_path, monkeypatch, foreign):
    import c2_dispatch as dispatch
    import scripts
    import shengji
    from scripts import ladder_capacity_bench

    server = dispatch.SCRIPT.parents[2] / "server"
    monkeypatch.setattr(dispatch, "BASE", tmp_path)
    monkeypatch.setattr(scripts, "__path__", [str(server / "scripts")])
    dispatch.check_imports()
    if foreign == "benchmark":
        monkeypatch.setattr(ladder_capacity_bench, "__file__", str(tmp_path / "ladder_capacity_bench.py"))
    else:
        monkeypatch.setattr(scripts if foreign == "scripts" else shengji, "__path__", [str(tmp_path)])
    with pytest.raises(ValueError, match="foreign timing"):
        dispatch.main("execute")
    assert not list(tmp_path.iterdir())
