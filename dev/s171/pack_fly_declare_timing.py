"""Freeze the reviewed timing script, dependency files and exact R55 packages."""
import argparse
import gzip
import hashlib
import io
import json
from pathlib import Path
import subprocess
import tarfile

SOURCE = "4114352167339e599b767b180f4787421668b382"
SUPPORT = (
    "dev/s170/arms.py", "dev/s170/duel.py", "dev/s170/readout.py", "dev/s170/site_evidence.py",
    "dev/s171/declare_duel.py", "dev/s171/ultra_declare_timing.py",
    "server/releases/r55.json", "server/scripts/expert_labels/validity.py",
    "server/runs/seed_windows.json", "server/runs/seed_windows.d",
)
RUNTIME = ("server/shengji", "server/pyproject.toml", "server/uv.lock")
SCRIPTS = (
    "dev/s171/fly_declare_timing.py", "dev/s171/fly_declare_admission.py",
    "dev/s171/run_fly_declare_timing.sh",
)


def git_archive(revision, *paths):
    data = subprocess.check_output(["git", "archive", revision, "--", *paths])
    return tarfile.open(fileobj=io.BytesIO(data), mode="r:")


def read_files(revision, *paths):
    with git_archive(revision, *paths) as archive:
        files = {}
        for entry in archive:
            if entry.isfile():
                files[entry.name] = (archive.extractfile(entry).read(), entry.mode)
            elif not entry.isdir():
                raise ValueError(f"unexpected archive entry for {entry.name}")
        return files


def sha(data):
    return hashlib.sha256(data).hexdigest()


def manifest(files):
    return "".join(f"{sha(data)}  {name}\n" for name, (data, _) in sorted(files.items())).encode()


def freeze(inputs, output, revision, *, candidate_worlds=64, bd_only=False):
    if candidate_worlds not in (16, 64):
        raise ValueError("unsupported candidate declaration world count")
    if bd_only and candidate_worlds != 16:
        raise ValueError("BD-only timing requires 16 candidate declaration worlds")
    ancestry = subprocess.run(["git", "merge-base", "--is-ancestor", SOURCE, revision], check=False)
    if ancestry.returncode:
        raise ValueError("timing packet revision must descend from pinned main")
    if candidate_worlds == 16:
        packer = "dev/s171/pack_fly_declare_timing.py"
        if read_files(revision, packer)[packer][0] != Path(__file__).read_bytes():
            raise ValueError("use the budget-aware packer from the reviewed packet revision")
    support = read_files(SOURCE, *SUPPORT)
    packages = json.loads(support["server/releases/r55.json"][0])["packages"]
    for package in packages.values():
        data = (inputs / package["basename"]).read_bytes()
        if sha(data) != package["sha256"]:
            raise ValueError(f"R55 package bytes differ for {package['basename']}")
        support[f"models/{package['basename']}"] = (data, 0o600)
    support.update(read_files(revision, *SCRIPTS))
    if candidate_worlds == 16:
        support.update(read_files(revision, "dev/s171/declare_budget.py",
                                  "dev/s171/ultra_declare_timing.py"))
    if bd_only:
        support["candidate-arms"] = (b"BD\n", 0o600)
    support["candidate-worlds"] = (f"{candidate_worlds}\n".encode("ascii"), 0o600)
    support["image-source.sha256"] = (manifest(read_files(SOURCE, *RUNTIME)), 0o600)
    support["SHA256SUMS"] = (manifest(support), 0o600)
    with (output.open("xb") as stream, gzip.GzipFile(filename="", fileobj=stream, mode="wb", mtime=0) as zipped,
          tarfile.open(fileobj=zipped, mode="w|") as bundle):
        for name, (data, mode) in sorted(support.items()):
            entry = tarfile.TarInfo(name)
            entry.mode, entry.size = mode, len(data)
            bundle.addfile(entry, io.BytesIO(data))
    with output.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("revision")
    parser.add_argument("--candidate-worlds", type=int, choices=(16, 64), default=64)
    parser.add_argument("--bd-only", action="store_true")
    args = parser.parse_args()
    print(freeze(args.inputs, args.output, args.revision,
                 candidate_worlds=args.candidate_worlds, bd_only=args.bd_only))
