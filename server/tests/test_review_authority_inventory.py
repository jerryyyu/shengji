"""Keep source-required review authority through ledger compaction."""
import hashlib
import json
import os
from pathlib import Path

import pytest

from review_ledger_guard import (
    assert_byte_prefix,
    enforce_pr_head_extends_base,
)


REQUIRED_MARKERS = (
    "H0_HUMAN_COUNTERFACTUAL_CONTROLLER_V2_REVIEW",
    "H0_HUMAN_COUNTERFACTUAL_CONTROLLER_V3_REVIEW",
    "H0_HUMAN_COUNTERFACTUAL_DESIGN_V3_REVIEW",
    "S3A_DUEL_SCREEN_PACKET_V1_REVIEW",
    "S3C_EXACT_ROOT_CURRICULUM_V1_REVIEW",
    "S3C_ONE_CARD_CAPACITY_CONTROLLER_V2_REVIEW",
    "S4_POINT_BANKING_DUEL_PACKET_V2_REVIEW",
    "TEACHER_STAGE_C_CONTROLLER_REBIND_V1_REVIEW",
    "TEACHER_STAGE_C_V3_REVIEW",
)

ROTATION_PREFIX = "HANDOFF_REVIEW_ROTATION_V1 "


def _strict_object(pairs: list[tuple[str, object]]) -> dict:
    value = {}
    for key, child in pairs:
        assert key not in value, key
        value[key] = child
    return value


def _raw_markers(raw: bytes) -> dict[str, set[bytes]]:
    markers: dict[str, set[bytes]] = {}
    for line in raw.splitlines():
        head, separator, tail = line.partition(b" ")
        if (separator and tail.startswith(b"{") and head
                and all(byte == 95 or 48 <= byte <= 57 or 65 <= byte <= 90
                        for byte in head)):
            markers.setdefault(head.decode(), set()).add(line)
    return markers


def _assert_required_markers_survive(
        source_markers: dict[str, set[bytes]],
        active_markers: dict[str, set[bytes]]) -> None:
    """Each source-required record stays the one active line of its name, byte for byte.

    Later reviews may append lines under any other name, including names the archive holds.
    """
    for name in REQUIRED_MARKERS:
        archived = source_markers.get(name, set())
        assert len(archived) == 1, name
        assert active_markers.get(name) == archived, name


def test_pr_head_review_ledger_extends_exact_merge_target() -> None:
    """CI binds the literal PR head, not GitHub's synthetic merge checkout."""
    base_sha = os.environ.get("HANDOFF_REVIEW_BASE_SHA", "")
    head_sha = os.environ.get("HANDOFF_REVIEW_HEAD_SHA", "")
    if not base_sha and not head_sha:
        pytest.skip("exact PR base/head SHAs are provided by pull-request CI")
    assert base_sha and head_sha
    repo = Path(__file__).parents[2]
    enforce_pr_head_extends_base(
        repo, base_sha=base_sha, head_sha=head_sha, fetch_missing=False)


def test_source_required_review_markers_survive_ledger_rotation() -> None:
    repo = Path(__file__).parents[2]
    lines = (repo / "HANDOFF_REVIEW.md").read_text().splitlines()
    for marker in REQUIRED_MARKERS:
        matches = [line for line in lines if line.startswith(marker + " ")]
        assert len(matches) == 1, (marker, len(matches))


def test_rotation_archive_is_exact_and_preserves_the_required_markers() -> None:
    """The archive's bytes match the digest the rotation recorded for its source ledger.

    The record sits in the append-only active ledger, so the digest binds the archive to the
    source commit's ledger without reading history.
    """
    repo = Path(__file__).parents[2]
    active = (repo / "HANDOFF_REVIEW.md").read_bytes()
    rotation_lines = [
        line for line in active.splitlines()
        if line.startswith(ROTATION_PREFIX.encode())
    ]
    assert len(rotation_lines) == 1
    record = json.loads(
        rotation_lines[0][len(ROTATION_PREFIX):],
        object_pairs_hook=_strict_object)
    assert set(record) == {
        "archive_path", "archive_sha256", "authority_changed", "schema",
        "source_commit", "source_ledger_bytes", "source_ledger_lines",
        "source_ledger_sha256",
    }
    assert record["schema"] == "handoff-review-rotation-v1"
    assert record["authority_changed"] is False
    archive_path = record["archive_path"]
    assert archive_path.startswith("docs_archive/handoff-review-")
    assert archive_path.endswith(".md")
    assert ".." not in archive_path.split("/")
    archive = (repo / archive_path).read_bytes()
    assert len(archive) == record["source_ledger_bytes"]
    assert archive.count(b"\n") == record["source_ledger_lines"]
    assert hashlib.sha256(archive).hexdigest() \
        == record["source_ledger_sha256"] == record["archive_sha256"]

    source_markers = _raw_markers(archive)
    active_markers = _raw_markers(active)
    assert all(len(lines) == 1 for lines in source_markers.values())
    active_markers.pop(ROTATION_PREFIX.rstrip(), None)
    _assert_required_markers_survive(source_markers, active_markers)


def test_required_marker_relation_refuses_missing_or_changed_records() -> None:
    name = REQUIRED_MARKERS[0]
    kept = {name: {f'{name} {{"verdict":"PASS"}}'.encode()}}
    others = {other: {f"{other} {{}}".encode()} for other in REQUIRED_MARKERS[1:]}
    source = {**kept, **others}
    _assert_required_markers_survive(source, {
        **source, "LATER_REVIEW": {b"LATER_REVIEW {}"}})
    with pytest.raises(AssertionError, match=name):
        _assert_required_markers_survive(source, others)
    with pytest.raises(AssertionError, match=name):
        _assert_required_markers_survive(source, {
            **others, name: {f'{name} {{"verdict":"HOLD"}}'.encode()}})
    with pytest.raises(AssertionError, match=name):
        _assert_required_markers_survive(source, {
            **source, name: kept[name] | {f"{name} {{}}".encode()}})


def test_merge_target_prefix_refuses_deletion_or_rewrite() -> None:
    base = b"OLD_REVIEW {}\nLIVE_REVIEW {}\n"
    assert_byte_prefix(base, base + b"LATER_REVIEW {}\n")
    with pytest.raises(AssertionError, match="shorter than base"):
        assert_byte_prefix(base, b"OLD_REVIEW {}\n")
    with pytest.raises(AssertionError, match="rewrites merge-target bytes"):
        assert_byte_prefix(base, b"OLD_REVIEW {}\nFAKE_REVIEW {}\n")
