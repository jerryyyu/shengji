"""Compact R55 duel evidence. Call on each admitted declaration and each bury."""
G3 = "f4f4127e"
RT4 = "e2951d35"


def project(stage, record):
    """Keep the observed model and an independent expected leaf count."""
    if stage not in ("bury", "declare") or not isinstance(record, dict):
        raise ValueError("missing site decision record")
    fallback = record["fallback_reason"]
    if stage == "bury" and fallback is not None:
        if not isinstance(fallback, str) or not fallback:
            raise ValueError("malformed bury fallback")
        # A fallback can return a legal bury before a complete ballot exists.
        return dict(stage=stage, model=record["model_ids"]["value"], expected_rows=None,
                    fallback=fallback, value=None)
    value = record.get("unified_value")
    if value is not None and not isinstance(value, dict):
        raise ValueError("malformed unified value record")
    if stage == "bury":
        expected = record["candidate_count"] * record["model_worlds"]
        if expected != record["model_positions"]:
            raise ValueError("bury position count disagrees with ballot")
    else:
        if record["evaluated"] is not True or record["worlds_completed"] != record["worlds"]:
            raise ValueError("incomplete declaration")
        outcomes = len(record["outcome_means"])
        expected = record["worlds_completed"] * outcomes
        if "served_bury" in record:
            expected += nested_declare_rows(record["served_bury"], outcomes)
    return dict(stage=stage, model=record["model_ids"]["value"], expected_rows=expected,
                fallback=fallback,
                value=None if value is None else {k: value[k] for k in
                                                  ("package", "rows", "trunk_forwards", "error")})


def nested_declare_rows(nested, outcomes):
    """Reconcile the paired outer rescoring and each nested candidate-by-world ballot."""
    from shengji.train import declare_served_bury as dsb

    if not isinstance(nested, dict) or outcomes < 1:
        raise ValueError("missing served-bury stage")
    world_count = dsb.WORLDS_DEFAULT if outcomes > 1 else 0
    calls = dsb.OUTCOMES * world_count
    expected = {
        "worlds": dsb.WORLDS_DEFAULT, "worlds_completed": world_count,
        "k": dsb.K_DEFAULT, "model_worlds": dsb.MODEL_WORLDS_DEFAULT,
        "bury_calls": calls, "bury_completed": calls,
        "leaf_first_trick_fallbacks": 0, "bury_leaf_first_trick_fallbacks": 0,
    }
    for key, count in expected.items():
        if type(nested.get(key)) is not int or nested[key] != count:
            raise ValueError(f"served-bury stage has invalid {key}")
    rows = nested.get("bury_expected_value_rows")
    worlds = dsb.MODEL_WORLDS_DEFAULT
    if (type(rows) is not int or not calls * worlds <= rows <= calls * worlds * dsb.K_DEFAULT
            or rows % worlds or type(nested.get("bury_value_rows")) is not int
            or nested["bury_value_rows"] != rows):
        raise ValueError("nested value rows disagree with completed bury ballots")
    return 2 * calls + rows


def validate(receipt, stage, enabled, *, unified_model=RT4):
    """Validate one persisted receipt against the side and site named by the arm."""
    if stage not in ("bury", "declare") or receipt["stage"] != stage or receipt["fallback"] is not None:
        raise ValueError("wrong stage or fallback")
    rows = receipt["expected_rows"]
    if type(rows) is not int or rows <= 0:
        raise ValueError("no complete leaf ballot")
    if receipt["model"] != (unified_model if enabled else G3):
        raise ValueError("wrong stage model")
    value = receipt["value"]
    if not enabled:
        if value is not None:
            raise ValueError("unexpected unified scoring")
        return
    if (not isinstance(value, dict) or value["package"] != unified_model or value["error"] is not None
            or type(value["rows"]) is not int or value["rows"] != rows
            or type(value["trunk_forwards"]) is not int or not 0 < value["trunk_forwards"] <= rows):
        raise ValueError("incomplete unified scoring")
