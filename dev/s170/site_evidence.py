"""Compact R55 duel evidence. Call on each admitted declaration and each bury."""
G3 = "f4f4127e"
RT4 = "e2951d35"


def project(stage, record):
    """Keep the observed model and an independent expected leaf count."""
    if stage not in ("bury", "declare") or not isinstance(record, dict):
        raise ValueError("missing site decision record")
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
        expected = record["worlds_completed"] * len(record["outcome_means"])
    return dict(stage=stage, model=record["model_ids"]["value"], expected_rows=expected,
                fallback=record["fallback_reason"],
                value=None if value is None else {k: value[k] for k in
                                                  ("package", "rows", "trunk_forwards", "error")})


def validate(receipt, stage, enabled):
    """Validate one persisted receipt against the side and site named by the arm."""
    if stage not in ("bury", "declare") or receipt["stage"] != stage or receipt["fallback"] is not None:
        raise ValueError("wrong stage or fallback")
    rows = receipt["expected_rows"]
    if type(rows) is not int or rows <= 0:
        raise ValueError("no complete leaf ballot")
    if receipt["model"] != (RT4 if enabled else G3):
        raise ValueError("wrong stage model")
    value = receipt["value"]
    if not enabled:
        if value is not None:
            raise ValueError("unexpected unified scoring")
        return
    if (not isinstance(value, dict) or value["package"] != RT4 or value["error"] is not None
            or type(value["rows"]) is not int or value["rows"] != rows
            or type(value["trunk_forwards"]) is not int or not 0 < value["trunk_forwards"] <= rows):
        raise ValueError("incomplete unified scoring")
