"""The direct comparison changes declaration only."""

from types import SimpleNamespace

import pytest
import rt5_udv_strength as strength
from shengji import releases


@pytest.mark.parametrize("smoke", [False, True])
@pytest.mark.parametrize("drift", ["belief", "prior", "value", "arm", "cap", "worlds", "missing"])
def test_direct_bury_rejects_drift_before_projection(smoke, drift):
    models = releases.expected_model_ids(releases.load(57))
    record = {
        "arm": "hybrid",
        "model_ids": models["bury"].copy(),
        "wide_value": {"k": 64, "worlds": 32},
        "model_worlds": 32,
        "world_counts": {"model": 32},
        "candidate_count": 40,
        "model_positions": 1280,
        "fallback_reason": None,
        "unified_value": {"package": models["bury"]["value"], "rows": 1280, "trunk_forwards": 1, "error": None},
    }
    bot = SimpleNamespace(last_bury_record=record)
    fields = {"seat": 1, "cards": ["SA"] * 8}
    valid = strength.RoundEvidence(smoke=smoke, play_models=models["lead"])
    valid.event("bury", fields, bot)
    receipt = valid.bury["receipt"]
    assert not strength.room.dev.readout._site_reasons(
        "direct", "bury", receipt, True, unified_model=models["bury"]["value"]
    )
    if drift == "arm":
        record["arm"] = "mc"
    elif drift == "cap":
        record["wide_value"]["k"] = 32
    elif drift == "worlds":
        record["wide_value"]["worlds"] = record["model_worlds"] = record["world_counts"]["model"] = 16
        record["model_positions"] = record["unified_value"]["rows"] = 640
    elif drift == "missing":
        del record["model_ids"]
    else:
        record["model_ids"][drift] = "00000000"
    evidence = strength.RoundEvidence(smoke=smoke, play_models=models["lead"])
    with pytest.raises(ValueError, match="direct room bury"):
        evidence.event("bury", fields, bot)
    assert evidence.bury is None
    legacy = strength.RoundEvidence()
    legacy.event("bury", fields, bot)
    assert legacy.bury is not None


def test_budget_bury_still_reaches_fallback_refusal():
    models = releases.expected_model_ids(releases.load(57))
    record = {"arm": "hybrid", "model_ids": models["bury"], "fallback_reason": "budget"}
    evidence = strength.RoundEvidence(play_models=models["lead"])
    evidence.event("bury", {"seat": 0, "cards": []}, SimpleNamespace(last_bury_record=record))
    receipt = evidence.bury["receipt"]
    assert receipt["fallback"] == "budget"
    assert strength.room.dev.readout._site_reasons("direct", "bury", receipt, True)
