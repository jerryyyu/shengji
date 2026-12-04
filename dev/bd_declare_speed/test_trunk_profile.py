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



def test_fly_control_report_uses_serial_tail_and_preserves_full_world_disagreement(monkeypatch):
    monkeypatch.setattr(profile, "MIN_ADMITTED", 1)

    def arm(cards, lat, stage2_calls):
        return dict(choices=[(1, False, True, cards), (0, True, True, ("S2",))], banker=1,
                    admitted_ms=[lat, lat], total_ms=lat * 2, stage2_calls=stage2_calls,
                    faults=dict(incomplete=0, fallback=0, abandon=0, scorer=0))

    row = dict(optimized_one=arm(("H2",), 151, 1), optimized=arm(("H2",), 100, 1),
               full_w64=arm((), 200, 0))
    report = profile.summarize([row], profile.FLY_CONTROL_ARMS)
    assert report["valid"] and report["sufficient_sample"]
    assert not report["clears_150ms"]
    assert report["agreement_vs_full_w64"] == {
        "matched_deals": 0, "matched_bankers": 1,
        "matched_admitted_calls_through_first_difference": 1,
        "agreed_admitted_calls_through_first_difference": 0,
    }
    row["full_w64"]["faults"]["incomplete"] = 1
    assert not profile.summarize([row], profile.FLY_CONTROL_ARMS)["valid"]
