from pathlib import Path
import os

import pytest

from dev.s165.r55_ballot_witness import investigate


def test_visible_mixed_tractor_ruff_reaches_the_production_r55_ballot():
    package_dir = os.environ.get("SHENGJI_R55_WITNESS_PACKAGES")
    if not package_dir:
        pytest.skip("provide the hash-pinned release 55 packages")
    result = investigate([Path(package_dir)])
    served, alternate, ruff = (result[key] for key in ("served", "alternate", "ruff"))
    for arm in served, alternate:
        assert arm["legal_count"] == 77694 and not arm["legal_complete"]
        assert arm["enumerated"] == arm["scored"] == 4001
        assert len(arm["admitted"]) == 8 and arm["worlds"] == 64
        assert arm["work_complete"] and not arm["fallback"]
    assert not served["scored_ruff"] and ruff not in served["admitted"]
    assert served["winner"] == 0
    assert alternate["scored_ruff"] and alternate["admitted"][0] == alternate["anchor"] == ruff
    assert sorted(alternate["played"]) == ruff and alternate["winner"] == 3
