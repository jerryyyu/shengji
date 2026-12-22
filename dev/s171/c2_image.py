"""Construct an isolated guest build input from committed files, without model weights."""

import json
import re
import subprocess
import tarfile
from dataclasses import dataclass
from hashlib import file_digest, sha256
from pathlib import Path

RECIPE = "dev/s171/C2.Dockerfile"
MANIFEST = "server/releases/r57.json"
R57 = "6319518fa6e7d27ae45462a21952cafd066d593bac55c175ed0d12dd14bb6c51"
FILES = (
    RECIPE,
    MANIFEST,
    "server/pyproject.toml",
    "server/uv.lock",
    "server/setup.py",
    "dev/s171/c2_busy.py",
    "dev/s171/c2_pace.py",
    "dev/s171/c2_transfer.py",
)

INPUTS = (*FILES, "server/shengji")


@dataclass(frozen=True)
class Build:
    revision: str
    python: str
    uv: str

    def __post_init__(self) -> None:
        if not re.fullmatch("[a-f0-9]{40}", self.revision):
            raise ValueError("expected full revision")
        for image in (self.python, self.uv):
            if not re.fullmatch(r"[a-z0-9./_-]+@sha256:[a-f0-9]{64}", image):
                raise ValueError("unpinned base image")

    def command(self) -> list[str]:
        return [
            "docker",
            "buildx",
            "build",
            "--platform",
            "linux/amd64",
            "--file",
            RECIPE,
            "--build-arg",
            "PYTHON_IMAGE=" + self.python,
            "--build-arg",
            "UV_IMAGE=" + self.uv,
            "--build-arg",
            "REVISION=" + self.revision,
            "--output",
            "type=oci,dest=guest.tar",
            "-",
        ]


def context(repo: Path, output: Path, build: Build) -> dict[str, object]:
    """The packet feeds only this tar to buildx on stdin in a fresh working directory."""
    output.mkdir(mode=0o700)
    archive = output / "context.tar"
    with archive.open("xb") as stream:
        subprocess.run(
            ["git", "archive", "--format=tar", build.revision, "--", *INPUTS],
            cwd=repo,
            stdout=stream,
            check=True,
            timeout=60,
        )
    with tarfile.open(archive) as tree:
        names = set()
        for item in tree:
            if item.isdir():
                continue
            if not item.isfile() or item.name in names or not allowed(item.name):
                raise ValueError("unexpected image input")
            names.add(item.name)
        if not set(FILES) <= names or sum(name.endswith(".pyx") for name in names) != 5:
            raise ValueError("incomplete native build inputs")
        manifest = tree.extractfile(MANIFEST)
        if manifest is None or sha256(manifest.read()).hexdigest() != R57:
            raise ValueError("wrong R57 manifest")
    receipt = {
        "command": build.command(),
        "context": sha256(archive.read_bytes()).hexdigest(),
        "revision": build.revision,
        "files": len(names),
    }
    with (output / "build.json").open("x") as stream:
        json.dump(receipt, stream, sort_keys=True)
    return receipt


def allowed(name: str) -> bool:
    if name in FILES or name in ("server/shengji/api/invite_atlas.npz", "server/shengji/api/chat_filter_words.txt"):
        return True
    return name.startswith("server/shengji/") and name.endswith((".py", ".pyx", ".png"))


def _metadata(tree: tarfile.TarFile, files: dict[str, tarfile.TarInfo], digest: str) -> dict:
    if not re.fullmatch("sha256:[a-f0-9]{64}", digest):
        raise ValueError("invalid OCI digest")
    item = files.get("blobs/sha256/" + digest[7:])
    if item is None or item.size > 4 * 1024 * 1024:
        raise ValueError("missing or oversized OCI metadata")
    stream = tree.extractfile(item)
    if stream is None:
        raise ValueError("missing OCI blob")
    raw = stream.read()
    if sha256(raw).hexdigest() != digest[7:]:
        raise ValueError("OCI digest mismatch")
    return json.loads(raw)


def _descriptor(files: dict[str, tarfile.TarInfo], ref: dict) -> tarfile.TarInfo:
    digest = ref["digest"]
    if not re.fullmatch("sha256:[a-f0-9]{64}", digest):
        raise ValueError("invalid OCI descriptor digest")
    item = files.get("blobs/sha256/" + digest[7:])
    if item is None or type(ref["size"]) is not int or ref["size"] != item.size:
        raise ValueError("missing OCI blob or wrong descriptor size")
    return item


def _indexed(tree: tarfile.TarFile, files: dict[str, tarfile.TarInfo], digest: str) -> None:
    """BuildKit can wrap the platform manifest and provenance in an image index."""
    item = files.get("index.json")
    if item is None or item.size > 4 * 1024 * 1024:
        raise ValueError("missing or oversized OCI index")
    stream = tree.extractfile(item)
    if stream is None:
        raise ValueError("missing OCI index")
    index = json.load(stream)
    if index.get("schemaVersion") != 2:
        raise ValueError("wrong OCI index version")
    for entry in index["manifests"]:
        if entry["digest"] == digest:
            _descriptor(files, entry)
            return
        if entry.get("mediaType") != "application/vnd.oci.image.index.v1+json":
            continue
        _descriptor(files, entry)
        nested = _metadata(tree, files, entry["digest"])
        if nested.get("schemaVersion") != 2:
            raise ValueError("wrong nested OCI index version")
        for ref in nested["manifests"]:
            if ref["digest"] == digest:
                _descriptor(files, ref)
                return
    raise ValueError("OCI manifest absent from export index")


def check_guest_inputs(repo: Path, revision: str) -> None:
    """Allow controller-only changes while requiring the same guest build inputs."""
    diff = subprocess.run(["git", "diff", "--quiet", revision, "--", *INPUTS], cwd=repo, timeout=30, check=False)
    if diff.returncode or subprocess.check_output(
        ["git", "ls-files", "--others", "--exclude-standard", "--", *INPUTS], cwd=repo, timeout=30
    ):
        raise ValueError("guest inputs differ from controller checkout")


def verify_guest(archive: Path, image: str, revision: str) -> None:
    """Bind the registry's single-platform manifest to the local build before provisioning."""
    if not re.fullmatch("[a-f0-9]{40}", revision):
        raise ValueError("invalid OCI revision")
    with tarfile.open(archive, "r:") as tree:
        files = {}
        for item in tree:
            if item.isdir():
                continue
            if not item.isfile() or item.name in files:
                raise ValueError("ambiguous OCI archive")
            files[item.name] = item

        manifest = _metadata(tree, files, image.split("@")[1])
        if manifest.get("schemaVersion") != 2 or not manifest.get("layers") or "config" not in manifest:
            raise ValueError("expected a single OCI image manifest")
        _indexed(tree, files, image.split("@")[1])
        _descriptor(files, manifest["config"])
        config = _metadata(tree, files, manifest["config"]["digest"])
        if (config.get("os"), config.get("architecture")) != ("linux", "amd64"):
            raise ValueError("wrong OCI platform")
        if config["config"]["Labels"].get("org.opencontainers.image.revision") != revision:
            raise ValueError("wrong OCI revision")
        for layer in manifest["layers"]:
            stream = tree.extractfile(_descriptor(files, layer))
            if stream is None or file_digest(stream, "sha256").hexdigest() != layer["digest"][7:]:
                raise ValueError("OCI layer digest mismatch")
