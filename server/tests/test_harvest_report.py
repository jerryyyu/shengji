"""Manifest writer and CLI plumbing."""
import json
import os

import pytest

from shengji.harvest import cli, manifest


def test_cli_end_to_end_small(tmp_path):
    out = tmp_path / "out"
    assert cli.main(["room-log", "--out", str(out), "--limit", "3"]) == 0
    assert cli.main(["manifest", str(out)]) == 0
    m = json.loads((out / "manifest.json").read_text())
    assert set(m["sources"]) == {"room-log"}
    assert m["sources"]["room-log"]["counts"]["rounds"] == 3
    for name, info in m["outputs"].items():
        assert len(info["sha256"]) == 64
        assert (out / name).is_file()
    assert m["sources"]["room-log"]["inputs"] and all(
        len(row["sha256"]) == 64 for row in m["sources"]["room-log"]["inputs"])
    assert m["encoder"] is None
    lines = (out / "room-log.jsonl").read_text().splitlines()
    assert len(lines) == m["sources"]["room-log"]["counts"]["decisions"] + 3
    assert not (out / "room-log.private.jsonl").exists()


def test_write_source_private_mode(tmp_path):
    from shengji.harvest.common import ExtractResult
    from shengji.harvest.schema import finalize_record
    rec = finalize_record({
        "source": "pt1", "source_ref": "g", "policy": "p", "round_seed": 1,
        "setup": {"trump_rank": "2", "banker": 0, "declarations": [],
                  "declaration": None, "trump_suit": "S", "trump_is_nt": False,
                  "buried": None},
        "plays_prefix": [], "seat": 0, "ply": 0, "trick": 0, "role": "banker-team",
        "legal_actions": [["S2"]], "legal_actions_complete": True,
        "legal_actions_count": 1, "action": ["S2"],
        "hidden_hands": {"hands_by_seat": [[], [], [], []], "buried": []},
    })
    result = ExtractResult("pt1", public=[rec], private=[rec], counts={"decisions": 1})
    manifest.write_source(tmp_path, result, cap=1)
    mode = os.stat(tmp_path / "pt1.private.jsonl").st_mode & 0o777
    assert mode == 0o600
    m = manifest.build_manifest(tmp_path)
    assert m["outputs"]["pt1.private.jsonl"]["private"] is True
    assert m["outputs"]["pt1.private.jsonl"]["records"] == 1


def _written_source(tmp_path):
    """One source with a public and a private output, sidecar declared."""
    from shengji.harvest.common import ExtractResult
    from shengji.harvest.schema import finalize_record
    rec = finalize_record({
        "source": "pt1", "source_ref": "g", "policy": "p", "round_seed": 1,
        "setup": {"trump_rank": "2", "banker": 0, "declarations": [],
                  "declaration": None, "trump_suit": "S", "trump_is_nt": False,
                  "buried": None},
        "plays_prefix": [], "seat": 0, "ply": 0, "trick": 0, "role": "banker-team",
        "legal_actions": [["S2"]], "legal_actions_complete": True,
        "legal_actions_count": 1, "action": ["S2"],
        "hidden_hands": {"hands_by_seat": [[], [], [], []], "buried": []},
    })
    result = ExtractResult("pt1", public=[rec], private=[rec], counts={"decisions": 1})
    manifest.write_source(tmp_path, result, cap=1)
    assert manifest.build_manifest(tmp_path)["outputs"].keys() == {
        "pt1.jsonl", "pt1.private.jsonl"}
    return tmp_path


def test_build_manifest_refuses_missing_declared_private_output(tmp_path):
    out = _written_source(tmp_path)
    (out / "pt1.private.jsonl").unlink()
    with pytest.raises(RuntimeError, match="declared by pt1 but missing"):
        manifest.build_manifest(out)


def test_build_manifest_refuses_undeclared_output(tmp_path):
    out = _written_source(tmp_path)
    (out / "stray.jsonl").write_text("{}\n")
    with pytest.raises(RuntimeError, match="undeclared output files"):
        manifest.build_manifest(out)


def test_build_manifest_refuses_private_mode_drift(tmp_path):
    out = _written_source(tmp_path)
    os.chmod(out / "pt1.private.jsonl", 0o644)
    with pytest.raises(RuntimeError, match="is not 0600"):
        manifest.build_manifest(out)


def test_build_manifest_refuses_record_count_drift(tmp_path):
    out = _written_source(tmp_path)
    sidecar_path = out / "pt1.manifest.json"
    sidecar = json.loads(sidecar_path.read_text())
    sidecar["outputs"]["pt1.jsonl"]["records"] += 1
    sidecar_path.write_text(json.dumps(sidecar))
    with pytest.raises(RuntimeError, match="record count"):
        manifest.build_manifest(out)


def test_build_manifest_refuses_content_drift(tmp_path):
    out = _written_source(tmp_path)
    with (out / "pt1.jsonl").open("a") as fh:
        fh.write("{}\n")
    with pytest.raises(RuntimeError, match="sha256 differs"):
        manifest.build_manifest(out)


def _declare(out, name, target):
    """Declare ``name`` in the pt1 sidecar with ``target``'s true digest and
    record count (a corrupt sidecar that is internally consistent)."""
    from shengji.harvest.common import sha256_file
    sidecar_path = out / "pt1.manifest.json"
    sidecar = json.loads(sidecar_path.read_text())
    records = sum(1 for _ in open(target, "rb"))
    sidecar["outputs"][name] = {"records": records, "sha256": sha256_file(target),
                                "private": False}
    sidecar_path.write_text(json.dumps(sidecar))


def test_build_manifest_refuses_output_names_outside_the_root(tmp_path):
    out = _written_source(tmp_path / "out")
    outside = tmp_path / "outside.jsonl"
    outside.write_text('{"x": 1}\n')
    _declare(out, "../outside.jsonl", outside)
    with pytest.raises(RuntimeError, match="plain file name"):
        manifest.build_manifest(out)
    assert not (out / "manifest.json").exists() or \
        "../outside.jsonl" not in json.loads((out / "manifest.json").read_text())["outputs"]


def test_build_manifest_refuses_symlinked_outputs(tmp_path):
    out = _written_source(tmp_path / "out")
    outside = tmp_path / "outside.jsonl"
    outside.write_text('{"x": 1}\n')
    (out / "probe.jsonl").symlink_to(outside)
    _declare(out, "probe.jsonl", outside)
    with pytest.raises(RuntimeError, match="symlink"):
        manifest.build_manifest(out)
