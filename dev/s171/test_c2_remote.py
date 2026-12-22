import asyncio
import json
import shlex
import subprocess
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import c2_busy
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
        self.fail_get = 0
        self.fetches = 0
        self.reads = 0
        self.stops = 0
        self.fail_stop = False
        self.package_limits = []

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
        assert 0 < timeout <= (240 if args[:3] == ("ssh", "sftp", "put") else 60)
        if args[:2] == ("ips", "list"):
            return "[{}]" if self.public else "[]"
        assert args[-4:] == ("-a", "shengji-c2-load-fixture1", "--machine", self.machine)
        if args[:2] == ("ssh", "sftp"):
            self.transfer(args, timeout)
            return ""
        assert args[:3] == ("ssh", "console", "-C")
        return self.console(shlex.split(args[3]), timeout)

    def transfer(self, args, timeout):
        if args[:3] == ("ssh", "sftp", "put"):
            self.package_limits.append(timeout)
            assert args[5:7] == ("--mode", "0600")
            assert args[4] not in self.uploads
            self.uploads[args[4]] = Path(args[3]).read_bytes()
        elif args[:3] == ("ssh", "sftp", "get"):
            path = Path(args[4])
            assert not path.exists()
            self.fetches += 1
            if self.fetches <= self.fail_get:
                path.write_bytes(b"part")
                raise subprocess.TimeoutExpired("get", timeout)
            path.write_bytes(b"room\n")
        else:
            pytest.fail("unexpected transfer")

    def console(self, cmd, timeout):
        if cmd[0] == "printenv":
            return "shengji-c2-load-fixture1\n" + self.machine
        if cmd[:2] == ["sha256sum", "/app/server/releases/r57.json"]:
            return self.checksums(cmd[1:])
        if cmd[0] == "sha256sum":
            return "wrong" if self.corrupt else sha256(self.uploads[cmd[1]]).hexdigest() + "  " + cmd[1]
        if cmd[0] == "touch":
            self.stops += 1
            if self.fail_stop:
                raise subprocess.TimeoutExpired("STOP", timeout)
        if cmd[0] == "/bin/sh" and cmd[-1].endswith("/end.json"):
            self.reads += 1
            if self.reads == 1:
                raise subprocess.CalledProcessError(1, "read end.json")
            name = Path(cmd[-1]).parent.name
            pin = sha256(b"room\n").hexdigest()
            return json.dumps({"run_id": name, "logs": dict.fromkeys(("ABCD", "DEFG", "HIJK"), pin)})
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
    pins = {path: sha256(path.read_bytes()).hexdigest()}
    monkeypatch.setattr(remote, "arm_inputs", lambda _: (pins, ("served", "pooled")))
    proxies = []

    def launch(args, log):
        assert args[2] == f"{wire.machine}.vm.{session.app}.internal"
        assert args[3:5] == ["--bind-addr", "127.0.0.1"]
        return SimpleNamespace(poll=lambda: None, terminate=lambda: None, wait=lambda seconds: proxies.append(args))

    wire.proxy = launch
    monkeypatch.setattr(remote.Transfer, "clock", lambda self: [(0, 1)] * 3)
    return remote.PrivateLink(session, tmp_path), wire, proxies


def test_one_upload_and_fresh_guest_per_arm(link, monkeypatch, tmp_path):
    client, wire, proxies = link
    seen = []
    monkeypatch.setattr(remote, "check_health", lambda port, policy: seen.append(policy))
    names = ["baseline-fixture10000", "pooled-fixture10000"]
    client.upload()
    for name in names:
        with client.connect(wire.machine, name, 50) as transfer:
            assert transfer.dest == remote.directory(name)
            transfer.pending = {"ABCD": sha256(b"room\n").hexdigest()}
            target = tmp_path / name / "ABCD.jsonl"
            target.parent.mkdir()
            assert transfer.fetch_log("ABCD", target) == sha256(target.read_bytes()).hexdigest()
    assert seen == ["served", "pooled"] and wire.starts == names
    assert len(proxies) == 2 and len(wire.uploads) == 1
    assert 60 < wire.package_limits[0] <= 240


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
    with pytest.raises((ValueError, RuntimeError)):
        if fault != "machine":
            client.upload()
        with client.connect("other" if fault == "machine" else wire.machine, "baseline-fixture10000", 50):
            pytest.fail("unexpected admission")
    assert len(wire.starts) == len(proxies) == int(fault == "wrong_policy")


@pytest.mark.parametrize("key", ["printenv", "sha256sum"])
def test_no_weights_sent_until_destination_and_manifest_match(link, monkeypatch, key):
    client, wire, proxies = link
    original = client.command
    monkeypatch.setattr(client, "command", lambda *args: "wrong" if args[0] == key else original(*args))
    with pytest.raises(ValueError, match="wrong"):
        client.upload()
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
    with pytest.raises(ValueError, match="guest source"):
        client.upload()
    assert not wire.uploads and not wire.starts and not proxies


def test_proxy_closed_after_reader_failure(link, monkeypatch):
    client, wire, proxies = link
    monkeypatch.setattr(remote, "check_health", lambda *args: None)
    client.upload()
    with pytest.raises(TimeoutError), client.connect(wire.machine, "baseline-fixture10000", 50):
        raise TimeoutError
    assert len(proxies) == 1


@pytest.mark.parametrize("fail_get", [2, 3])
def test_guest_read_retries_preserve_failed_fetch_and_verify_seal(link, monkeypatch, tmp_path, capsys, fail_get):
    from c2_busy import verify_log

    client, wire, _ = link
    wire.fail_get = fail_get
    monkeypatch.setattr(remote, "check_health", lambda *_: None)
    client.upload()
    target = tmp_path / "ABCD.jsonl"
    with client.connect(wire.machine, "baseline-fixture10000", 50) as arm:
        assert arm.drain_guest() == 0.5e-9
        assert wire.stops == 1 and wire.reads == 2
        if fail_get == 2:
            pin = arm.fetch_log("ABCD", target)
            verify_log(target, pin)
            with pytest.raises(ValueError, match="seal"):
                verify_log(target, "0" * 64)
        else:
            with pytest.raises(subprocess.TimeoutExpired):
                arm.fetch_log("ABCD", target)
            assert not target.exists()
    parts = sorted(tmp_path.glob(".ABCD.jsonl.partial-*"))
    assert wire.fetches == 3 and [path.read_bytes() for path in parts] == [b"part"] * fail_get
    logs = capsys.readouterr().err
    assert "end.json attempt 1/3: CalledProcessError" in logs and "end.json attempt 2/3: success" in logs
    assert logs.count("guest log fetch attempt") == 3


def test_lost_stop_reply_never_retries_or_reads_terminal(link, monkeypatch):
    client, wire, _ = link
    wire.fail_stop = True
    monkeypatch.setattr(remote, "check_health", lambda *_: None)
    client.upload()
    with client.connect(wire.machine, "baseline-fixture10000", 50) as arm, pytest.raises(subprocess.TimeoutExpired):
        arm.drain_guest()
    assert wire.stops == 1 and wire.reads == 0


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


def test_swapped_policy_reservation_refused_before_provisioning(link, tmp_path):
    client, wire, proxies = link
    with pytest.raises(ValueError, match="policy"):
        remote.PrivateLink(client.session, tmp_path, ("pooled", "served"))
    assert not wire.uploads and not wire.starts and not proxies


def test_registry_name_from_pinned_recipe(tmp_path, monkeypatch):
    raw = (Path(__file__).resolve().parents[2] / "server/releases/r57.json").read_bytes()
    manifest = json.loads(raw)
    with pytest.raises(ValueError, match="incomplete"):
        remote.arm_inputs(tmp_path)
    for package in manifest["packages"].values():
        (tmp_path / package["basename"]).write_bytes(b"fixture")
    with pytest.raises(remote.releases.ManifestError):
        remote.arm_inputs(tmp_path)
    monkeypatch.setattr(remote.releases, "local_env", lambda m, paths: dict(m["env"]))

    def registry(env):
        assert env["SHENGJI_ASYNC_DEAL_DECLARES"] == "1"
        assert all(env[k] == v for k, v in c2_busy.served_config.NAMED_OVERRIDES["udv"].items())
        return "candidate"

    monkeypatch.setattr(c2_busy.served_config, "registry_name", registry)
    pins, policies = remote.arm_inputs(tmp_path)
    assert policies == (manifest["env"]["SHENGJI_BOT"], "candidate")
    assert len(pins) == 3
    overrides = c2_busy.served_config.NAMED_OVERRIDES
    for key in ("SHENGJI_PV_SERVING_BUDGET_SECONDS", "SHENGJI_PV_BURY_SERVING_BUDGET_SECONDS"):
        with monkeypatch.context() as patch:
            patch.setitem(overrides, "udv", {**overrides["udv"], key: "30"})
            with pytest.raises(ValueError, match="timing policy override"):
                remote.arm_inputs(tmp_path)


@pytest.mark.parametrize("lost", [False, True])
def test_reserved_names_and_declaration_evidence_match_native_guests(tmp_path, lost):
    import os
    import subprocess
    import sys

    from shengji.engine import fast

    models = os.environ.get("S217_PACKAGES")
    if not fast.is_active() or not models:
        pytest.skip("requires compiled guest and R57 packages")
    repo = Path(__file__).resolve().parents[2]
    _, policies = remote.arm_inputs(Path(models))
    probe = """
import asyncio, random, sys
from pathlib import Path
from unittest.mock import patch
import c2_busy

pooled = sys.argv[1] == "pooled"
def inspect_guest(app, **kwargs):
    from shengji.api import server
    health = asyncio.run(server.healthz())
    assert health["bot"] == sys.argv[2] and health["fast"] and not health["ladder"]["enabled"]
    bot = server.make_bot(health["bot"], seed=13)
    assert bot.unified_declare_reuse_world_pool is pooled
    assert bot.serving_budget_seconds == bot.bury_serving_budget_seconds == 3
    if sys.argv[4] == "lost":
        room = server.Room(log_dir=Path.cwd(), code="ABCD")
        with patch.object(server, "open", create=True, side_effect=OSError("full")):
            assert room.log_event("model_search", phase="declare", event="completed") is None
        assert room.log_event("bot_timing", phase="play", acted=True, compute_seconds=0.1) == 0
        return

    from shengji.engine.game import Game
    from test_pv_value_declare import NT_CASE, state_at

    async def decide(code):
        game = Game(random.Random(NT_CASE[0]))
        game.round, seat = state_at(*NT_CASE)
        room = server.Room(log_dir=Path.cwd(), code=code, game=game,
                           seats=[server.Seat(str(i), is_bot=True) for i in range(4)])
        room.bot = bot
        if server.ASYNC_DEAL_DECLARES:
            pending = {}
            await server._schedule_async_mid_deal_declare(room, game.round, seat, pending, set(), [False])
            await pending[seat]
        else:
            await server._bot_declares(room, [seat])
        from shengji.train.cwv_bury_diagnostic import capture_state, reopen_state
        game.round = rnd = reopen_state(capture_state(65))
        room.ids = [dict(enumerate(hand)) for hand in rnd.hands]
        room._kitty_given = True
        prepared = await server._paced_bot_step(room, rnd.banker, minimum_turn_seconds=0)
        assert server._commit_bot_turn(room, prepared)
        server._log_bot_timing(room, prepared, acted=True)

        from test_pv_search_serving import _play_state
        game.round = rnd = _play_state()
        room.ids = [dict(enumerate(hand)) for hand in rnd.hands]
        room._kitty_given = True
        prepared = await server._paced_bot_step(room, rnd.turn, minimum_turn_seconds=0)
        assert server._commit_bot_turn(room, prepared)
        server._log_bot_timing(room, prepared, acted=True)

    for code in ("ABCD", "EFGH", "IJKL"):
        asyncio.run(decide(code))

with patch.object(c2_busy.uvicorn, "run", side_effect=inspect_guest) as run:
    c2_busy.serve(Path(sys.argv[3]), pooled=pooled)
    run.assert_called_once()
"""
    for arm, policy in zip(("baseline", "pooled"), policies, strict=True):
        home = tmp_path / arm
        home.mkdir()
        env = {
            "HOME": str(home),
            "PATH": "/usr/bin:/bin",
            "PYTHONPATH": os.pathsep.join(map(str, (repo / "dev/s171", repo / "server", repo, repo / "server/tests"))),
            "SHENGJI_DATA_DIR": str(home / "data"),
            "SHENGJI_LOG_DIR": str(home / "logs"),
            "SHENGJI_FAST": "1",
            "C2_RUN_ID": arm + "-fixture10000",
            "FLY_APP_NAME": "shengji-c2-load-fixture1",
            "OPENBLAS_NUM_THREADS": "1",
            "OMP_NUM_THREADS": "1",
            "VECLIB_MAXIMUM_THREADS": "1",
        }
        result = subprocess.run(
            [sys.executable, "-B", "-c", probe, arm, policy, str(Path(models).resolve()), "lost" if lost else "ok"],
            cwd=home,
            check=False,
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        if lost:
            assert json.loads((home / "ABCD.jsonl").read_text())["phase"] == "play"
            assert result.returncode != 0 and "room log write failed" in result.stderr
        else:
            assert result.returncode == 0, result.stderr
            import c2_busy
            from scripts import ladder_capacity_bench as bench

            report = {"elapsed_s": 60, "per_room": []}
            since = json.loads((home / "ABCD.jsonl").read_text().splitlines()[0])["t"] - 1
            for code in ("ABCD", "EFGH", "IJKL"):
                measurements = bench.room_timings(home, code, since, elapsed=60)
                report["per_room"].append({"room": code, **measurements})
            c2_busy.check_work(home, report, pooled=arm == "pooled", since=since)
            assert report["bury_counts"]["complete"] == 3
            assert report["play_counts"]["complete"] == 3
            assert report["declare_counts"] == {"budget": 0, "short": 0, "complete": 3, "search-error": 0}
            with pytest.raises(ValueError, match="wrong declaration work binding"):
                c2_busy.check_work(home, report, pooled=arm != "pooled", since=since)
