"""Keep source-required review authority through ledger compaction."""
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


def test_merge_target_prefix_refuses_deletion_or_rewrite() -> None:
    base = b"OLD_REVIEW {}\nLIVE_REVIEW {}\n"
    assert_byte_prefix(base, base + b"LATER_REVIEW {}\n")
    with pytest.raises(AssertionError, match="shorter than base"):
        assert_byte_prefix(base, b"OLD_REVIEW {}\n")
    with pytest.raises(AssertionError, match="rewrites merge-target bytes"):
        assert_byte_prefix(base, b"OLD_REVIEW {}\nFAKE_REVIEW {}\n")
