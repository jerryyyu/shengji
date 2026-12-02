import copy
from hashlib import sha256
import io
import json

import pytest

from dev.s177 import off_identity

CONTROL_HEAD, OFF_HEAD = "a" * 40, "b" * 40


def _tape(seed):
    declares = [["declare", index % 4, index >= 100, None] for index in range(104)]
    plays = [dict(seat=seat, played="AS", fallback=False, forced=False, worlds=64, legal=2)
             for _ in range(25) for seat in range(4)]
    moves = declares + [["bury", 0, "3C 4C 5C 6C 7C 8C 9C TC"]]
    moves.extend(["play", row["seat"], row["played"]] for row in plays)
    return dict(schema="s171-census-deal-v1", winner_team=1, level_change=0,
                seed=seed, deal_key=f"deck:{seed:064x}", moves=moves, declares=[],
                bury={"seat": 0, "fallback_reason": None}, plays=plays,
                committed=[[row["seat"], row["played"]] for row in plays])


def _stream(head, arm, rows, *, seed=8, count=1, clock_mode="normal", **metadata):
    header = dict(schema=off_identity.SCHEMA, seed0=seed, deals=count, release=55, policy="R55",
                  head=head, arm=arm, **off_identity._clock_scope(clock_mode))
    header.update(metadata)
    return io.StringIO("\n".join(map(json.dumps, [header, *rows])) + "\n")


def _compare(control, off, *, count=1, clock_mode="normal"):
    return off_identity.compare(
        _stream(CONTROL_HEAD, "control", control, count=count, clock_mode=clock_mode),
        _stream(OFF_HEAD, "off", off, count=count, clock_mode=clock_mode),
        CONTROL_HEAD, OFF_HEAD, minimum=count, clock_mode=clock_mode,
    )


def test_identical_complete_tapes_with_one_matched_budget_fallback():
    row = _tape(8)
    row["plays"][0].update(fallback=True, reason="budget")
    report = _compare([row], [copy.deepcopy(row)], clock_mode="short")
    assert report["verdict"] == "IDENTICAL"
    assert report["deals"] == 1
    assert report["searched_plays"] == 99
    assert report["play_budget_fallbacks_per_arm"] == 1


def test_short_clock_requires_a_matching_budget_fallback():
    row = _tape(8)
    with pytest.raises(ValueError, match="at least one matched play budget fallback"):
        _compare([row], [row], clock_mode="short")


def test_normal_clock_refuses_even_matching_budget_fallbacks():
    row = _tape(8)
    row["plays"][0].update(fallback=True, reason="budget")
    with pytest.raises(ValueError, match="zero play budget fallbacks"):
        _compare([row], [row])


@pytest.mark.parametrize("mismatch", [{"clock_mode": "short"}, {"play_budget_seconds": 0.1},
                                      {"clock_step_seconds": 0}])
def test_wrong_clock_recipe_refuses(mismatch):
    row = _tape(8)
    with pytest.raises(ValueError, match="clock mode or budget"):
        off_identity.compare(_stream(CONTROL_HEAD, "control", [row]),
                             _stream(OFF_HEAD, "off", [row], **mismatch),
                             CONTROL_HEAD, OFF_HEAD, minimum=1, clock_mode="normal")


def test_witness_hashes_canonical_tapes_and_binds_both_headers():
    row = _tape(8)
    reformatted = dict(reversed(list(row.items())))
    report = _compare([row], [reformatted])
    def digest(value):
        return sha256(json.dumps(
            value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()

    expected = {"8": digest(row)}
    assert report["deal_sha256"] == expected
    control, off = [json.loads(_stream(head, arm, [row]).readline())
                    for head, arm in ((CONTROL_HEAD, "control"), (OFF_HEAD, "off"))]
    assert report["cohort_sha256"] == digest(dict(control=control, off=off, deal_sha256=expected))
    changed = {**row, "level_change": 2}
    varied = _compare([changed], [changed])
    assert varied["deal_sha256"] != expected
    assert varied["cohort_sha256"] != report["cohort_sha256"]


def test_refused_throw_uses_committed_cards_to_check_completeness():
    row = _tape(8)
    row["plays"][0]["played"] = "AS KS"
    row["moves"][105][2] = "AS KS"
    assert _compare([row], [row])["deals"] == 1


def test_incomplete_size_and_cohort_refuse():
    row = _tape(8)
    with pytest.raises(ValueError, match="at least 150"):
        off_identity.compare(_stream(CONTROL_HEAD, "control", [row]),
                             _stream(OFF_HEAD, "off", [row]), CONTROL_HEAD, OFF_HEAD, clock_mode="normal")
    with pytest.raises(ValueError, match="missing capture row"):
        _compare([row], [])
    with pytest.raises(ValueError, match="outside the declared cohort"):
        _compare([row, row], [row])


def test_truncated_round_and_all_forced_round_refuse():
    row = _tape(8)
    row["moves"].pop()
    row["plays"].pop()
    row["committed"].pop()
    with pytest.raises(ValueError, match="incomplete play tape"):
        _compare([row], [row])
    row = _tape(8)
    for play in row["plays"]:
        play.update(forced=True)
    with pytest.raises(ValueError, match="no completed competitive"):
        _compare([row], [row])


def test_matching_actions_and_outcomes_do_not_hide_receipt_drift():
    row = _tape(8)
    off = copy.deepcopy(row)
    off["plays"][0]["worlds"] = 63
    with pytest.raises(ValueError, match="identity failed in plays"):
        _compare([row], [off])


def test_same_deck_twice_cannot_count_toward_identity():
    rows = [_tape(8), _tape(9)]
    rows[1]["deal_key"] = rows[0]["deal_key"]
    with pytest.raises(ValueError, match="duplicate deal key"):
        _compare(rows, rows, count=2)


def test_relabelled_pre_change_tape_refuses():
    row = _tape(8)
    with pytest.raises(ValueError, match="pre-change and post-change heads"):
        off_identity.compare(_stream(CONTROL_HEAD, "control", [row]),
                             _stream(CONTROL_HEAD, "off", [row]),
                             CONTROL_HEAD, CONTROL_HEAD, minimum=1, clock_mode="normal")

@pytest.mark.parametrize("field", ["level_change", "winner_team", "deal_key"])
def test_matching_incomplete_results_refuse(field):
    row = _tape(8)
    del row[field]
    with pytest.raises(ValueError, match="round outcome"):
        _compare([row], [row])


def test_committed_card_must_come_from_the_requested_play():
    row = _tape(8)
    row["committed"][0][1] = "KS"
    with pytest.raises(ValueError, match="absent from requested"):
        _compare([row], [row])


def test_timing_is_rejected_even_when_both_tapes_include_the_same_value():
    row = _tape(8)
    row["plays"][0]["seconds"] = 0.1
    with pytest.raises(ValueError, match="timing remains"):
        _compare([row], [row])


@pytest.mark.parametrize("stage", ["declare", "bury"])
def test_declare_and_bury_must_not_fall_back(stage):
    row = _tape(8)
    fault = {"fallback_reason": "budget"}
    if stage == "declare":
        row["declares"].append(fault)
    else:
        row["bury"].update(fault)
    with pytest.raises(ValueError, match="declare or bury fallback"):
        _compare([row], [row])


def test_combined_reader_checks_reserved_window_and_deck_identity(tmp_path, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(off_identity, "_source", lambda source, head: None)
    monkeypatch.setattr(off_identity, "_load_side", lambda *args: (
        SimpleNamespace(RELEASE=55), SimpleNamespace(name="R55"), None))

    def capture(census, side, bot_type, seed, seed0, clock):
        tape = _tape(seed)
        if clock == "short" and seed == seed0:
            tape["plays"][0].update(fallback=True, reason="budget")
        return tape

    monkeypatch.setattr(off_identity, "_capture", capture)
    paths = {}
    for clock in off_identity.PLAY_BUDGET_SECONDS:
        paths[clock] = []
        for arm, head in [("control", CONTROL_HEAD), ("off", OFF_HEAD)]:
            path = tmp_path / f"{clock}-{arm}"
            off_identity.record(path, tmp_path, head, arm, 8, 150, (), clock)
            paths[clock].append(path)
    report = off_identity.compare_clocks(paths, CONTROL_HEAD, OFF_HEAD, 8, 150)
    assert report["verdict"] == "IDENTICAL"
    assert [report["clocks"][clock]["play_budget_fallbacks_per_arm"] for clock in paths] == [0, 1]
    with pytest.raises(ValueError, match="reserved seed interval"):
        off_identity.compare_clocks(paths, CONTROL_HEAD, OFF_HEAD, 9, 150)
    for path in paths["short"]:
        path.write_text(path.read_text().replace(f"deck:{8:064x}", f"deck:{999:064x}"))
    with pytest.raises(ValueError, match="ordered_decks"):
        off_identity.compare_clocks(paths, CONTROL_HEAD, OFF_HEAD, 8, 150)
