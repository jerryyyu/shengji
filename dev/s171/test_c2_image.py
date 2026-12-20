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
