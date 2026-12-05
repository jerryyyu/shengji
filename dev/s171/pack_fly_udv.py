"""Package the paced UDV guest from one reviewed source revision."""

import argparse
import gzip
from hashlib import file_digest
import io
import json
from pathlib import Path
import re
import tarfile

from pack_fly_declare_timing import manifest, read_files, sha

SUPPORT = (
    "dev/s171/rt5_udv_guest.py", "dev/s171/rt5_udv_room.py",
    "dev/s171/run_fly_udv.sh", "server/scripts/lanes/lane_lib.sh",
    "dev/s171/fly_declare_timing.py", "dev/s171/fly_declare_admission.py",
    "dev/s171/declare_admission_trace.py", "dev/s171/declare_duel.py",
    "dev/s171/ultra_declare_timing.py", "dev/s171/declare_budget.py",
    "dev/s170/arms.py", "dev/s170/duel.py", "dev/s170/readout.py",
    "dev/s170/site_evidence.py", "dev/s170/bd64_timing.py",
    "dev/bd_declare_speed/__init__.py", "dev/bd_declare_speed/bot.py",
    "dev/bd_declare_speed/screen.py", "dev/bd_declare_speed/rt5_pair.py",
    "server/releases/r55.json", "server/scripts/expert_labels/validity.py",
    "server/runs/seed_windows.json", "server/runs/seed_windows.d", "fly.toml",
)
STUDENT_SUPPORT = (
    "dev/s171/rt5_udv_student_room.py", "dev/s171/rt5_udv_cohort.py", "dev/s171/rt5_udv_cpu.py",
    "dev/s170/bd64_fly_cohort.py", "dev/s170/bd64_fly_admit.py",
    "dev/bd_declare_speed/distill_student.py", "dev/bd_declare_speed/distill_teacher.py",
)

RUNTIME = ("server/shengji", "server/pyproject.toml", "server/uv.lock")
GUEST_ROOT = Path("/tmp/shengji-udv")


def freeze(inputs, pair_path, output, revision, *, student=None, joint_artifacts=None):
    from dev.bd_declare_speed.rt5_pair import RT5_A_SHA256, validate_pair

    if not re.fullmatch(r"[a-f0-9]{40}", revision):
        raise ValueError("expected an exact reviewed source commit")
    if joint_artifacts and not student:
        raise ValueError("joint artifacts require the qualified student report")
    packer = "dev/s171/pack_fly_udv.py"
    extra = STUDENT_SUPPORT if student else ()
    joint_module = "dev/bd_declare_speed/joint_candidate.py"
    if joint_artifacts:
        extra += (joint_module,)
    support = read_files(revision, packer, *SUPPORT, *extra)
    if support.pop(packer)[0] != Path(__file__).read_bytes():
        raise ValueError("use the packer from the reviewed source commit")
    pair_module = Path(__file__).resolve().parents[1] / "bd_declare_speed/rt5_pair.py"
    if support["dev/bd_declare_speed/rt5_pair.py"][0] != pair_module.read_bytes():
        raise ValueError("use the RT5 package pins from the reviewed source commit")

    packages = json.loads(support["server/releases/r55.json"][0])["packages"]
    for package in packages.values():
        name = package["basename"]
        data = (inputs / name).read_bytes()
        if sha(data) != package["sha256"]:
            raise ValueError(f"R55 package bytes differ for {name}")
        support[f"models/{name}"] = (data, 0o600)
    pair = validate_pair(json.loads(pair_path.read_bytes()))
    for model, digest in RT5_A_SHA256.items():
        key = f"SHENGJI_PV_{model}_CKPT"
        data = Path(pair[key]).read_bytes()
        if sha(data) != digest:
            raise ValueError(f"RT5 A {model.lower()} package bytes differ")
        path = f"models/rt5-a-{model.lower()}.npz"
        support[path] = (data, 0o600)
        pair[key] = str(GUEST_ROOT / path)
    support["rt5-pair.json"] = (json.dumps(pair, sort_keys=True).encode(), 0o600)
    if student:
        from rt5_udv_cohort import _sealed
        from rt5_udv_student_room import STUDENT_REPORT_BYTES, parse_student_report

        path, digest = student
        raw = _sealed(Path(path).absolute(), STUDENT_REPORT_BYTES, digest)

        if joint_artifacts:
            from dev.bd_declare_speed import joint_candidate as joint

            if support[joint_module][0] != Path(joint.__file__).read_bytes():
                raise ValueError("use the joint loader from the reviewed source commit")
            evidence = json.loads(raw)
            package, head = map(Path, joint_artifacts)
            joint.load_qualified(evidence, package, head)
            for path, name, field in ((package, joint.PACKAGE_MEMBER, "model_sha"),
                                      (head, joint.HEAD_MEMBER, "head_sha256")):
                data = path.read_bytes()
                if sha(data) != evidence[field]:
                    raise ValueError(f"joint artifacts changed while packaging: {name}")
                support[name] = (data, 0o600)
        else:
            parse_student_report(raw)
        support["student-report.json"] = (raw, 0o600)
    support["source-head"] = (f"{revision}\n".encode(), 0o600)
    support["image-source.sha256"] = (manifest(read_files(revision, *RUNTIME)), 0o600)
    support["SHA256SUMS"] = (manifest(support), 0o600)

    with (output.open("xb") as stream, gzip.GzipFile(filename="", fileobj=stream, mode="wb", mtime=0) as compressed,
          tarfile.open(fileobj=compressed, mode="w|") as bundle):
        for name, (data, mode) in sorted(support.items()):
            entry = tarfile.TarInfo(name)
            entry.mode, entry.size = mode, len(data)
            bundle.addfile(entry, io.BytesIO(data))
    with output.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


if __name__ == "__main__":
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path)
    parser.add_argument("rt5_pair", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("revision")
    parser.add_argument("--student-report", nargs=2, metavar=("PATH", "SHA256"))
    parser.add_argument("--joint-artifacts", nargs=2, metavar=("PACKAGE", "HEAD"))
    args = parser.parse_args()
    print(freeze(args.inputs, args.rt5_pair, args.output, args.revision, student=args.student_report,
                 joint_artifacts=args.joint_artifacts))
