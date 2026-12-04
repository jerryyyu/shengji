from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys

import pytest

from dev.s176 import capacity_search, paired_evidence
from dev.s176.test_capacity_search import side


def _row(ply=5):
    original = dict(admitted=[["H3"], ["H4"]], played=["H3"], worlds=4,
                    belief_seed=123, belief_fallback=0, work_complete=True, seconds=0.05,
                    deadline_hit=False, deadline_reasons={}, history_fill_worlds_all_draws=1)
    control = dict(original, snapshot_match=True, seed=123, serving_budget_seconds=2,
                   leaf_greedy_deadline_ms=1000)
    capacity = dict(control, played=["H4"], history_fill_worlds_all_draws=0,
                    history_unchecked_worlds_all_draws=0, history_solver_worlds_all_draws=0,
                    history_resampled_worlds=0, history_proposal_worlds=4)
    return dict(room="sample", round=2, ply=ply, recorded=original, control=control, capacity=capacity,
                control_matches_recorded=True, comparable=True, changed=True, max_attempts=6,
                draws=[dict(requested=4, accepted=4, attempts=5, shortfall=0, seed=123,
                            rejections={"refusal_rejections": 1})])


def _short(ply, accepted):
    row = _row(ply)
    row.update(comparable=False, changed=None)
    row["draws"][0].update(accepted=accepted, attempts=6, shortfall=4 - accepted,
                           rejections={"history_rejections": 6 - accepted})
    row["capacity"].update(work_complete=False, error_stage="capacity_shortfall", reason="search-error",
                           history_proposal_worlds=0)
    return row


def test_distinguishes_completed_zero_short_and_unobserved_draws():
    deadline = _row(8)
    deadline.update(comparable=False, changed=None, control_matches_recorded=False, draws=[])
    deadline["control"] = dict(played=["H4"], work_complete=False, reason="budget", seconds=2.02,
                               deadline_hit=True, deadline_reasons={}, seed=None, snapshot_match=None,
                               serving_budget_seconds=2, leaf_greedy_deadline_ms=1000)
    deadline["capacity"].update(work_complete=False, error_stage="capacity_preparation", reason="search-error",
                                history_proposal_worlds=0)
    result = paired_evidence.summarize([_row(), _short(6, 0), _short(7, 2), deadline])
    assert result["attempted"] == 4
    assert dict(result["comparisons"]) == dict(control_matches=3, comparable=1, changed=1, ineligible=3, capacity_shortfall_roots=2)
    assert result["capacity_draws"] == dict(requested=12, accepted=6, rejected=11, attempts=17, shortfall=6,
                                           batches=3, zero_acceptance_batches=1, partial_batches=1,
                                           roots_without_draw_counts=1)
    assert result["capacity_rejections"] == dict(refusal_rejections=1, history_rejections=10)
    assert result["arms"]["recorded"]["legacy_filled_worlds"] == 4
    assert result["arms"]["control"]["legacy_filled_worlds"] == 3
    assert result["arms"]["control"]["deadline_hits"] == 1
    assert result["arms"]["capacity"]["search_faults"] == 1
    assert result["arms"]["capacity"]["incomplete"] == 3


def test_base_draw_timing_uses_only_complete_pairs_without_imputing_legacy_rows():
    first, second, legacy, short = _row(), _row(6), _row(7), _short(8, 1)
    first["control"]["belief_ms"], first["capacity"]["belief_ms"] = 10.0, 30.0
    second["control"]["belief_ms"], second["capacity"]["belief_ms"] = 20.0, 50.0
    legacy["control"]["belief_ms"] = 20_000
    short["control"]["belief_ms"], short["capacity"]["belief_ms"] = 30_000, 40_000
    first["recorded"]["belief_ms"] = 10_000
    timing = paired_evidence.summarize([first, second, legacy, short])["paired_belief_ms"]
    assert timing == dict(paired_roots=2, comparable_without_both_timings=1, noncomparable_roots=1,
                          control={"p50": 15.0, "p90": 19.0, "p99": 19.9},
                          capacity={"p50": 40.0, "p90": 48.0, "p99": 49.8})
    assert paired_evidence.summarize([legacy])["paired_belief_ms"]["control"] is None


@pytest.mark.parametrize(
    "path,value,match",
    [
        (("draws", 0, "accepted"), 3, "conserve"),
        (("draws", 0, "attempts"), 4, "conserve"),
        (("draws", 0, "rejections"), {"other": 1}, "rejection"),
        (("draws", 0, "seed"), 5, "first draw seed"),
        (("max_attempts",), 4, "attempt cap"),
        (("capacity", "worlds"), 5, "scored more"),
        (("capacity", "played"), ["H5"], "outside its admitted ballot"),
        (("capacity", "history_resampled_worlds"), 1, "padding"),
        (("capacity", "history_fill_worlds_all_draws"), 1, "padding"),
        (("capacity", "history_proposal_worlds"), 5, "exceeds accepted"),
        (("control", "leaf_greedy_deadline_ms"), 20, "different deadlines"),
        (("control", "seed"), 7, "different first proposal seeds"),
        (("control", "seed"), 1 << 63, "seed width"),
        (("control", "snapshot_match"), False, "verify its snapshot"),
        (("control", "seconds"), float("nan"), "elapsed seconds"),
        (("control", "belief_ms"), -1.0, "belief milliseconds"),
        (("capacity", "belief_ms"), True, "belief milliseconds"),
        (("control", "work_complete"), 1, "completion"),
        (("control", "leaf_greedy_deadline_fired"), True, "hid a deadline"),
        (("control", "deadline_reasons"), {"exact_follow_abandoned": "soft_budget"}, "hid a deadline"),
        (("control", "deadline_reasons"), {"doomed_throw_reselect_abandoned": "budget"}, "hid a deadline"),
        (("control", "exact_follow_completed_count"), 3, "hid a deadline"),
        (("control", "played"), ["H4"], "control-match flag"),
        (("capacity", "deadline_reasons"), {"exact_follow_abandoned": "insufficient_evidence"}, "attribution"),
        (("changed",), False, "attribution"),
    ],
)
def test_invalid_receipts_are_refused_before_attribution(path, value, match):
    row = _row()
    container = row
    for element in path[:-1]:
        container = container[element]
    container[path[-1]] = value
    with pytest.raises(ValueError, match=match):
        paired_evidence.summarize([row])


def test_requires_a_witness_for_an_off_ballot_forced_component():
    row = _row()
    for arm in ("recorded", "control", "capacity"):
        row[arm]["admitted"] = [["H3"], ["H4", "H5"]]
    row["capacity"].update(doomed_throw_reselect_fallback_forced=True,
                           doomed_throw_reselect_from="H5 H4", doomed_throw_reselect_to="H4")
    report = paired_evidence.summarize([row])
    assert report["arms"]["capacity"]["off_ballot_forced_plays"] == 1
    assert report["comparisons"]["changed"] == 1
    row["capacity"]["doomed_throw_reselect_from"] = "H3"
    with pytest.raises(ValueError, match="without a verified forced component"):
        paired_evidence.summarize([row])


def test_requires_draws_for_reported_shortfall_and_refuses_repeat_roots():
    row = _short(7, 1)
    row["draws"] = []
    with pytest.raises(ValueError, match="missing its draw counters"):
        paired_evidence.summarize([row])
    duplicate = deepcopy(_row())
    duplicate["changed"] = False
    with pytest.raises(ValueError, match="duplicate comparison root"):
        paired_evidence.summarize([_row(), duplicate])
    with pytest.raises(ValueError, match="no attempted comparison records"):
        paired_evidence.summarize([])


def test_real_producer_output_through_json_lines_reader(side, tmp_path, capsys, monkeypatch):
    saved = []
    for room, number, ply, cap in (("TQDW", 9, 57, 64), ("9ZY7", 40, 61, 7)):
        log = Path.home() / "Projects/shengji/logs" / f"{room}.jsonl"
        if not log.is_file():
            pytest.skip("requires a saved R55 position")
        packages = [str(Path.home() / "model-vault" / name) for name in ("prod-r52", "rt4-r55", "unified-winner")]
        monkeypatch.setattr(sys, "argv", ["capacity_search", "--log", str(log), "--round", str(number),
                                         "--ply", str(ply), "--max-attempts", str(cap), "--packages", *packages])
        capacity_search.main()
        saved.append(capsys.readouterr().out)
    receipt = tmp_path / "paired.jsonl"
    receipt.write_text("".join(saved))
    pin = sha256(receipt.read_bytes()).hexdigest()
    paired_evidence.main([str(receipt), "--rows-sha256", pin])
    summary = json.loads(capsys.readouterr().out)
    assert summary["rows_sha256"] == pin
    assert summary["attempted"] == 2
    assert summary["comparisons"] == dict(control_matches=2, comparable=1, changed=1, ineligible=1, capacity_shortfall_roots=1)
    assert summary["capacity_draws"]["accepted"] == 71
    assert summary["capacity_draws"]["shortfall"] == 57
    assert summary["arms"]["control"]["legacy_filled_worlds"] == 41
    observed, _ = map(json.loads, saved)
    timing = summary["paired_belief_ms"]
    assert timing["paired_roots"] == timing["noncomparable_roots"] == 1
    for arm in ("control", "capacity"):
        ms = observed[arm]["belief_ms"]
        assert ms > 0
        assert timing[arm] == dict(p50=ms, p90=ms, p99=ms)


def test_requires_receipt_pin_before_opening_input(tmp_path, capsys):
    receipt = tmp_path / "absent.jsonl"
    with pytest.raises(SystemExit) as exc:
        paired_evidence.main([str(receipt)])
    assert exc.value.code == 2
    assert "--rows-sha256" in capsys.readouterr().err


def test_checks_pinned_bytes_before_parsing_and_reports_pin(tmp_path, capsys):
    receipt = tmp_path / "paired.jsonl"
    original = json.dumps(_row()).encode() + b"\n"
    receipt.write_bytes(original)
    pin = sha256(original).hexdigest()
    args = [str(receipt), "--rows-sha256", pin]
    paired_evidence.main(args)
    assert json.loads(capsys.readouterr().out)["rows_sha256"] == pin

    for edited in (json.dumps(_row(ply=6)).encode() + b"\n", original.rstrip(b"\n") + b" \n"):
        assert paired_evidence.summarize([json.loads(edited)])["attempted"] == 1
        receipt.write_bytes(edited)
        with pytest.raises(ValueError, match="SHA-256 mismatch"):
            paired_evidence.main(args)
        assert not capsys.readouterr().out

    malformed = b"not JSON\n"
    receipt.write_bytes(malformed)
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        paired_evidence.main(args)
    assert not capsys.readouterr().out
    with pytest.raises(json.JSONDecodeError):
        paired_evidence.main([str(receipt), "--rows-sha256", sha256(malformed).hexdigest()])


def test_scheduled_denominator_includes_faults_without_attributing_moves():
    roots = [dict(room="sample", round=2, ply=n, max_attempts=6) for n in range(5, 10)]
    statuses = [("row", _row()), ("exit", -9), ("timeout", None),
                ("spawn_error", None), ("invalid_output", 0)]
    terminals = [dict(root, schedule_sha256="pin", status=status,
                      **{"row" if status == "row" else "returncode": value})
                 for root, (status, value) in zip(roots, statuses)]
    report = paired_evidence.summarize_schedule(roots, "pin", reversed(terminals))
    assert report["scheduled_roots"] == 5
    assert report["process_faults"] == len(report["fault_roots"]) == 4
    assert report["execution"] == dict.fromkeys(dict(statuses), 1)
    assert report["paired_evidence"]["comparisons"]["comparable"] == 1
    failed = paired_evidence.summarize_schedule(roots[1:], "pin", terminals[1:])
    assert failed["paired_evidence"] is None
    assert failed["process_faults"] == failed["scheduled_roots"]


@pytest.mark.parametrize("edit", ["missing", "duplicate", "unexpected", "cap", "bool_cap",
                                  "row_root", "row_cap", "digest", "exit_zero", "timeout_rc",
                                  "bool_rc", "extra", "unknown"])
def test_schedule_refuses_inconsistent_terminal_tapes(edit):
    root = dict(room="sample", round=2, ply=5, max_attempts=6)
    terminal = dict(root, schedule_sha256="pin", status="row", row=_row())
    tape = [terminal]
    if edit == "missing":
        tape.clear()
    elif edit == "duplicate":
        tape.append(terminal)
    elif edit in ("row_root", "row_cap"):
        terminal["row"]["ply" if edit == "row_root" else "max_attempts"] += 1
    elif edit in ("exit_zero", "timeout_rc", "bool_rc"):
        del terminal["row"]
        terminal.update(status="timeout" if edit == "timeout_rc" else "exit",
                        returncode=True if edit == "bool_rc" else 0)
    else:
        terminal.update({"unexpected": {"ply": 6}, "cap": {"max_attempts": 7},
                         "bool_cap": {"max_attempts": True}, "digest": {"schedule_sha256": "other"},
                         "extra": {"returncode": None}, "unknown": {"status": "stopped"}}[edit])
    with pytest.raises(ValueError):
        paired_evidence.summarize_schedule([root], "pin", tape)
