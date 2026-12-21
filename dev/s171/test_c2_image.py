import io
import subprocess
import tarfile
from pathlib import Path

import c2_image as image
import pytest

BUILD = image.Build("a" * 40, "python@sha256:" + "b" * 64, "ghcr.io/astral-sh/uv@sha256:" + "c" * 64)


def test_no_floating_inputs():
    for revision, python, uv in [
        ("main", BUILD.python, BUILD.uv),
        (BUILD.revision, "python:3.12-slim", BUILD.uv),
        (BUILD.revision, BUILD.python, "uv:latest"),
    ]:
        with pytest.raises(ValueError):
            image.Build(revision, python, uv)


@pytest.mark.parametrize("fault", ["none", "missing", "foreign", "link", "manifest"])
def test_context_refuses_incomplete_or_contaminated_inputs(tmp_path, monkeypatch, fault):
    repo = Path(__file__).resolve().parents[2]

    def archive(args, *, stdout, **kwargs):
        assert args[:4] == ["git", "archive", "--format=tar", BUILD.revision]
        assert kwargs["check"] and kwargs["cwd"] == repo
        files = list(image.FILES) + [f"server/shengji/{i}.pyx" for i in range(5)]
        if fault == "missing":
            files.remove("dev/s171/c2_transfer.py")
        if fault == "foreign":
            files.append("server/shengji/model.npz")
        with tarfile.open(fileobj=stdout, mode="w") as tree:
            for name in files:
                member = tarfile.TarInfo(name)
                raw = (repo / name).read_bytes() if name == image.MANIFEST and fault != "manifest" else b""
                if name == image.RECIPE and fault == "link":
                    member.type = tarfile.SYMTYPE
                member.size = len(raw)
                tree.addfile(member, io.BytesIO(raw))

    monkeypatch.setattr(subprocess, "run", archive)
    out = tmp_path / "input"
    if fault != "none":
        with pytest.raises(ValueError):
            image.context(repo, out, BUILD)
        assert not (out / "build.json").exists()
        return
    receipt = image.context(repo, out, BUILD)
    assert receipt["revision"] == BUILD.revision
    assert "linux/amd64" in receipt["command"]
    assert receipt["command"][-1] == "-"
    with pytest.raises(FileExistsError):
        image.context(repo, out, BUILD)


def damage_layer(blobs, layer, fault):
    name = "blobs/sha256/" + layer["digest"][7:]
    if fault == "missing":
        blobs.pop(name)
    if fault == "corrupt":
        blobs[name] = b"x" * layer["size"]
    if fault == "size":
        layer["size"] += 1


def controller_checkout(tmp_path):
    repo = tmp_path / "controller"
    source = repo / "dev/s171/c2_pace.py"
    source.parent.mkdir(parents=True)
    source.write_text("original")

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()

    git("init", "-q")
    git("add", "dev/s171/c2_pace.py")
    git("-c", "user.name=Fixture", "-c", "user.email=test@example.org", "commit", "-qm", "fixture")
    return source, git("rev-parse", "HEAD")


def test_guest_identity_before_any_fly_call(tmp_path, monkeypatch):
    import json
    from hashlib import sha256

    import c2_fly as fly

    blobs = {}

    def blob(data):
        raw = json.dumps(data).encode()
        digest = sha256(raw).hexdigest()
        blobs["blobs/sha256/" + digest] = raw
        return {"digest": "sha256:" + digest, "size": len(raw)}

    source, revision = controller_checkout(tmp_path)
    monkeypatch.setattr(fly, "__file__", str(source.with_name("c2_fly.py")))

    def export(arch="amd64", os_name="linux", corrupt=False, fault=None):
        blobs.clear()
        config = blob(
            {
                "architecture": arch,
                "os": os_name,
                "config": {"Labels": {"org.opencontainers.image.revision": revision}},
            }
        )
        layer = blob("layer")
        damage_layer(blobs, layer, fault)
        manifest = blob({"schemaVersion": 2, "config": config, "layers": [blob("base"), layer]})
        index = {"schemaVersion": 2, "manifests": [blob({"other": True})]}
        if fault != "unreferenced":
            index["manifests"].append(manifest)
        if fault == "nested":
            wrapper = blob(index)
            wrapper["mediaType"] = "application/vnd.oci.image.index.v1+json"
            index = {"schemaVersion": 2, "manifests": [wrapper]}
        blobs["index.json"] = json.dumps(index).encode()
        if corrupt:
            blobs["blobs/sha256/" + config["digest"][7:]] = b"x" * config["size"]
        with tarfile.open(archive, "w") as tree:
            for name, raw in blobs.items():
                member = tarfile.TarInfo(name)
                member.size = len(raw)
                tree.addfile(member, io.BytesIO(raw))
        return fly.Plan("fixture1", "registry.fly.io/fixture@" + manifest["digest"])

    archive = tmp_path / "guest.tar"
    root = tmp_path / "run"
    cli = fly.FlyCLI(tmp_path / "unused", tmp_path, "shengji-c2-load-fixture1", (0, 0, 0, 0))
    calls = []

    def inventory(self, *args, **kwargs):
        calls.append(args)
        raise RuntimeError("inventory reached")

    monkeypatch.setattr(fly.FlyCLI, "__call__", inventory)
    plan = export()
    with pytest.raises(ValueError, match="OCI"):
        fly.Session(plan, root, cli).run(None)
    assert not root.exists() and not calls

    def run(candidate, pin=None):
        fly.Session(candidate, root, cli, guest=(archive, pin or revision)).run(None)

    with pytest.raises(ValueError, match="revision"):
        run(plan, "d" * 40)
    with pytest.raises(ValueError, match="missing"):
        run(fly.Plan("fixture1", "registry.fly.io/fixture@sha256:" + "f" * 64))
    with pytest.raises(ValueError, match="platform"):
        run(export("arm64"))
    with pytest.raises(ValueError, match="platform"):
        run(export(os_name="darwin"))
    with pytest.raises(ValueError, match="digest mismatch"):
        run(export(corrupt=True))
    for fault in ("missing", "corrupt", "size", "unreferenced"):
        with pytest.raises(ValueError, match="OCI"):
            run(export(fault=fault))
    assert not root.exists() and not calls
    source.write_text("changed")
    with pytest.raises(ValueError, match="guest inputs"):
        run(export())
    assert not root.exists() and not calls
    source.write_text("original")
    new_module = source.parents[2] / "server/shengji/added.py"
    new_module.parent.mkdir(parents=True)
    new_module.write_text("new runtime input")
    with pytest.raises(ValueError, match="guest inputs"):
        run(export())
    assert not root.exists() and not calls
    new_module.rename(source.with_name("c2_remote.py"))
    with pytest.raises(RuntimeError, match="inventory reached"):
        run(export())
    with pytest.raises(RuntimeError, match="inventory reached"):
        fly.Session(export(fault="nested"), tmp_path / "nested", cli, guest=(archive, revision)).run(None)
    assert calls == [("platform", "regions", "--json")] * 2
