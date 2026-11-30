import pytest

from declare_capacity import site_evidence


def nested_record():
    return {
        "worlds": 16, "worlds_completed": 16, "k": 16, "model_worlds": 8,
        "bury_calls": 32, "bury_completed": 32, "bury_value_rows": 4080,
        "bury_expected_value_rows": 4080, "leaf_first_trick_fallbacks": 0,
        "bury_leaf_first_trick_fallbacks": 0,
    }


def test_nested_rows_include_rescoring_and_the_actual_bury_ballots():
    nested = nested_record()
    rows = 64 * 2 + 4 * 16 + 4080
    record = dict(evaluated=True, worlds=64, worlds_completed=64, outcome_means=[0, 0],
                  served_bury=nested, model_ids={"value": site_evidence.RT4}, fallback_reason=None,
                  unified_value=dict(package=site_evidence.RT4, rows=rows, trunk_forwards=40, error=None))
    projected = site_evidence.project("declare", record)
    assert projected["expected_rows"] == rows
    site_evidence.validate(projected, "declare", True)
    nested.update(worlds_completed=0, bury_calls=0, bury_completed=0, bury_value_rows=0,
                  bury_expected_value_rows=0)
    assert site_evidence.nested_declare_rows(nested, 1) == 0


@pytest.mark.parametrize(("key", "bad"), [
    ("worlds_completed", 15), ("bury_completed", 31), ("bury_value_rows", 4072),
    ("bury_expected_value_rows", 4097), ("bury_leaf_first_trick_fallbacks", 1),
])
def test_incomplete_nested_work_refuses_projection(key, bad):
    nested = nested_record()
    nested[key] = bad
    with pytest.raises(ValueError):
        site_evidence.nested_declare_rows(nested, 2)
