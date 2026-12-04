import copy

from dev.bd_declare_speed import trunk_profile as profile


def test_paired_report_requires_enough_fault_free_matching_calls(monkeypatch):
    monkeypatch.setattr(profile, "MIN_ADMITTED", 3)
    arm = dict(choices=[(1, False, True, ("H2",))], banker=1,
               admitted_ms=[120, 130], total_ms=251, stage2_calls=1,
               faults=dict(incomplete=0, fallback=0, abandon=0, scorer=0))
    row = dict(adaptive=arm, optimized=copy.deepcopy(arm))
    report = profile.summarize([row])
    assert report["valid"] and not report["clears_150ms"]
    assert report["arms"]["adaptive"]["per_round_total_ms"] == [251, 251, 251]
    assert profile.summarize([row, row])["clears_150ms"]

    changed = copy.deepcopy(row)
    changed["optimized"]["choices"] = [(1, False, True, ())]
    assert not profile.summarize([row, changed])["valid"]

    for fault in arm["faults"]:
        faulty = copy.deepcopy(row)
        faulty["adaptive"]["faults"][fault] += 1
        report = profile.summarize([faulty, row])
        assert not report["valid"]
        assert report["arms"]["adaptive"]["faults"][fault] == 1
