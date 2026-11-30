import os
from pathlib import Path

import pytest

import declare_budget as budget
import declare_duel as dev
import sized_declare_timing as sized
import ultra_declare_timing as ultra


@pytest.fixture(scope="module")
def registered_sides():
    paths = os.environ.get("S171_PACKAGE_DIRS")
    if not paths:
        if os.environ.get("SHENGJI_REQUIRE_PV_PACKAGE") == "1":
            pytest.fail("S171_PACKAGE_DIRS is required for the R55 declaration budget fixture")
        pytest.skip("set S171_PACKAGE_DIRS to the verified release 55 packages")
    directories = [Path(path) for path in paths.split(os.pathsep)]
    expected_control, maps = dev.control_env(directories)
    defender, candidates = budget.side_envs(directories)
    assert defender == expected_control
    assert budget.BUDGET_KEY not in defender
    assert len({env["SHENGJI_BOT"] for env in (defender, *candidates.values())}) == 3
    for arm, candidate in candidates.items():
        reference = dev.candidate_env(arm, defender, maps)
        assert dev.served_config.env_diff(candidate, reference) == [
            "SHENGJI_BOT", budget.BUDGET_KEY,
        ]
        assert candidate[budget.BUDGET_KEY] == str(budget.CANDIDATE_WORLDS)
    return defender, candidates


def test_registered_budget_reaches_the_declaration_receipt(registered_sides, monkeypatch):
    defender, candidates = registered_sides
    monkeypatch.setattr(ultra, "DEALS", 2)
    slots = ultra.collect(defender, candidates)
    names = {arm: dev.names(defender, candidate) for arm, candidate in candidates.items()}
    result = sized.summarize(slots, names)
    assert result["declare_worlds"] == {"def": 64, "ex": 16}
    assert result["round_counts"] == dict.fromkeys(dev.DEV_ARMS, {"first": 2, "fixed_banker": 2})
    for arm, deals in slots.items():
        declarations = [record for rows in deals.values() for row in rows for record in row["declares"]]
        assert {record["side"] for record in declarations} == {"def", "ex"}
        assert any(record["gate"] == "every" for record in declarations) is (arm == "A")
        for record in declarations:
            worlds = budget.EXPECTED_WORLDS[record["side"]]
            assert record["worlds"] == record["completed"] == worlds
            receipt = record["receipt"]
            assert receipt["expected_rows"] % worlds == 0
            if record["side"] == "ex":
                assert receipt["value"]["rows"] == receipt["expected_rows"]
