import asyncio
import json
import shlex
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import c2_remote as remote
import pytest
from test_c2_fly import PLAN


class Wire:
    def __init__(self, machine):
        self.machine = machine
        self.uploads = {}
        self.starts = []
        self.public = False
        self.corrupt = False
        self.stale = ""

    def checksums(self, paths):
        repo = Path(__file__).resolve().parents[2]
        lines = []
        for path in paths:
            raw = (repo / path.removeprefix("/app/")).read_bytes()
            if path == self.stale:
                raw += b"# earlier build"
            lines.append(sha256(raw).hexdigest() + "  " + path)
        return "\n".join(lines)

    def __call__(self, *args, timeout):
        assert 0 < timeout <= 60
        if args[:2] == ("ips", "list"):
            return "[{}]" if self.public else "[]"
        assert args[-4:] == ("-a", "shengji-c2-load-fixture1", "--machine", self.machine)
        if args[:3] == ("ssh", "sftp", "put"):
            assert args[5:7] == ("--mode", "0600")
            assert args[4] not in self.uploads
            self.uploads[args[4]] = Path(args[3]).read_bytes()
        elif args[:3] == ("ssh", "sftp", "get"):
            Path(args[4]).write_bytes(b"room\n")
        else:
            assert args[:3] == ("ssh", "console", "-C")
            cmd = shlex.split(args[3])
            if cmd[0] == "printenv":
                return "shengji-c2-load-fixture1\n" + self.machine
            if cmd[:2] == ["sha256sum", "/app/server/releases/r57.json"]:
                return self.checksums(cmd[1:])
            if cmd[0] == "sha256sum":
                return "wrong" if self.corrupt else sha256(self.uploads[cmd[1]]).hexdigest() + "  " + cmd[1]
            if cmd[0] == "/bin/sh":
                assert cmd[4] == self.machine and cmd[-2:] == [remote.PYTHON, remote.GUEST]
                self.starts.append(cmd[-3])
        return ""


@pytest.fixture
def link(tmp_path, monkeypatch):
    wire = Wire("abcdef123456")
    session = remote.Session(PLAN, tmp_path, wire)
    session.machine = wire.machine
    path = tmp_path / "model.npz"
    path.write_bytes(b"fixture")
    monkeypatch.setattr(remote, "packages", lambda _: {path: sha256(path.read_bytes()).hexdigest()})
    proxies = []

    def launch(args, log):
        assert args[2] == f"{wire.machine}.vm.{session.app}.internal"
        assert args[3:5] == ["--bind-addr", "127.0.0.1"]
        return SimpleNamespace(poll=lambda: None, terminate=lambda: None, wait=lambda seconds: proxies.append(args))

    wire.proxy = launch
    monkeypatch.setattr(remote.Transfer, "clock", lambda self: [(0, 1)] * 3)
    return remote.PrivateLink(session, tmp_path, ("served", "pooled")), wire, proxies


def test_one_upload_and_fresh_guest_per_arm(link, monkeypatch, tmp_path):
    client, wire, proxies = link
    seen = []
    monkeypatch.setattr(remote, "check_health", lambda port, policy: seen.append(policy))
    names = ["baseline-fixture10000", "pooled-fixture10000"]
    for name in names:
        with client.connect(wire.machine, name, 50) as transfer:
            assert transfer.dest == remote.directory(name)
            transfer.pending = {"ABCD": sha256(b"room\n").hexdigest()}
            target = tmp_path / name / "ABCD.jsonl"
            target.parent.mkdir()
            assert transfer.fetch_log("ABCD", target) == sha256(target.read_bytes()).hexdigest()
    assert seen == ["served", "pooled"] and wire.starts == names
    assert len(proxies) == 2 and len(wire.uploads) == 1


@pytest.mark.parametrize("fault", ["machine", "public", "digest", "hold", "wrong_policy"])
def test_untrusted_guest_stops_before_collection(link, monkeypatch, fault):
    client, wire, proxies = link
    wire.public = fault == "public"
    wire.corrupt = fault == "digest"
    if fault == "hold":
        (client.session.root / "HOLD").touch()
    info = {"ok": True, "fast": True, "rooms": 0, "bot": "wrong", "ladder": {"enabled": False}}
    response = SimpleNamespace(status=200, read=lambda: json.dumps(info))
    http = SimpleNamespace(request=lambda *a: None, getresponse=lambda: response, close=lambda: None)
    monkeypatch.setattr(remote, "HTTPConnection", lambda *a, **kw: http)
    with (
        pytest.raises((ValueError, RuntimeError)),
        client.connect("other" if fault == "machine" else wire.machine, "baseline-fixture10000", 50),
    ):
        pytest.fail("unexpected admission")
    assert len(wire.starts) == len(proxies) == int(fault == "wrong_policy")


@pytest.mark.parametrize("key", ["printenv", "sha256sum"])
def test_no_weights_sent_until_destination_and_manifest_match(link, monkeypatch, key):
    client, wire, proxies = link
    original = client.command
    monkeypatch.setattr(client, "command", lambda *args: "wrong" if args[0] == key else original(*args))
    with pytest.raises(ValueError, match="wrong"), client.connect(wire.machine, "baseline-fixture10000", 50):
        pytest.fail("unexpected admission")
    assert not wire.uploads and not wire.starts and not proxies


@pytest.mark.parametrize(
    "source",
    [
        "dev/s171/c2_busy.py",
        "dev/s171/c2_pace.py",
        "dev/s171/c2_transfer.py",
        "server/shengji/api/server.py",
        "server/shengji/eval/served_config.py",
        "server/shengji/train/policy_value_search.py",
        "server/shengji/train/pv_exact_follow.py",
        "server/shengji/train/pv_search_policy.py",
        "server/shengji/train/optional_stage.py",
    ],
)
def test_same_manifest_stale_guest_refuses_before_upload(link, source, monkeypatch):
    monkeypatch.setattr(remote, "check_health", lambda *_: pytest.fail("unexpected health check"))
    client, wire, proxies = link
    wire.stale = "/app/" + source
    with pytest.raises(ValueError, match="guest source"), client.connect(wire.machine, "baseline-fixture10000", 50):
        pytest.fail("unexpected admission")
    assert not wire.uploads and not wire.starts and not proxies


def test_proxy_closed_after_reader_failure(link, monkeypatch):
    client, wire, proxies = link
    monkeypatch.setattr(remote, "check_health", lambda *args: None)
    with pytest.raises(TimeoutError), client.connect(wire.machine, "baseline-fixture10000", 50):
        raise TimeoutError
    assert len(proxies) == 1


def test_pair_collection_owns_both_proxy_lifetimes(link, monkeypatch, tmp_path):
    import c2_fly
    from test_c2_fly import Fake

    client, wire, proxies = link
    session = client.session
    life = Fake()
    life.machine["id"] = wire.machine
    session.root = tmp_path / "packet"

    def transport(*args, timeout):
        return (wire if args[0] == "ssh" else life)(*args, timeout=timeout)

    async def collect(self, root, policy):
        assert root == session.root and len(proxies) == len(wire.starts) - 1
        assert self.dest.name == wire.starts[-1]
        assert policy == ("served" if len(proxies) == 0 else "pooled")
        return sha256(self.dest.name.encode()).hexdigest()

    monkeypatch.setattr(c2_fly, "PAIRS", 1)
    monkeypatch.setattr(c2_fly, "guarded", lambda guest, root, policy, **kw: asyncio.run(guest.collect(root, policy)))
    transport.proxy = wire.proxy
    monkeypatch.setattr(session, "transport", transport)
    monkeypatch.setattr(remote, "check_health", lambda *args: None)
    monkeypatch.setattr(remote.Transfer, "collect", collect)
    pin = client.measure()
    assert pin == sha256((session.root / "terminal.json").read_bytes()).hexdigest()
    assert wire.starts == ["baseline-fixture10000", "pooled-fixture10000"]
    assert len(proxies) == 2
    assert life.calls[-2:] == [("apps", "destroy"), ("apps", "list")]
