"""BD16 uses the ordinary S170 producer and sealed reader with asymmetric declaration budgets."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path

import pytest

import arms
import duel
import readout
import sealed_reader
import site_evidence
import supervisor
import worker
from shengji.engine import fast
from test_s170 import _bury_record, _mirror, package_dirs  # noqa: F401


def test_bd16_confirmation_has_its_own_registered_window():
    repo = Path(__file__).resolve().parents[2]
    window = json.loads((repo / "server/runs/seed_windows.d/s170-bd16-confirm-2736000000.json").read_text())
    arm = arms.BD16_ARM
    seed, count = arms.reservation(arm, "confirmation")
    assert (seed, count) == (2736000000, 7840)
    assert (window["purpose"], window["seed0"], window["clusters"], window["span"]) == (
        "screen", seed, count, [seed, seed + count])
    for other_arm, kind in ((arm, "screen"), (arm, "capacity"), ("BD", "confirmation"),
                            (arms.REDUCED_STACK_ARM, "confirmation")):
        other_seed, other_count = arms.reservation(other_arm, kind)
        assert other_seed + other_count <= seed or seed + count <= other_seed
    with pytest.raises(arms.ArmError):
        arms.reservation(arm, "confirmation_pilot")


@pytest.mark.parametrize("kind", ["capacity", "confirmation"])
def test_bd16_worlds_and_sealed_readout(tmp_path, monkeypatch, package_dirs, kind):
    if not fast.is_active():
        pytest.skip("requires the compiled R55 engine")
    arm, deals = arms.BD16_ARM, 2
    seed0, _ = arms.reservation(arm, "capacity")
    rehearsal = kind == "capacity"
    if not rehearsal:
        monkeypatch.setattr(arms, "BD16_CONFIRM_SEED0", seed0)
        monkeypatch.setattr(arms, "CONFIRM_DEALS", deals)
    dispatch = "d" * 64
    budgets = {"def": 64, "ex": 16}
    roots = [tmp_path / "valid", tmp_path / "wrong-budget"]
    monkeypatch.setattr(supervisor, "ProcessPoolExecutor",
                        lambda **kwargs: ThreadPoolExecutor(max_workers=kwargs["max_workers"]))
    monkeypatch.setattr(supervisor, "_bounded_seed", lambda write, seed, slots, ctx, _: write(seed, slots, ctx))

    run = dict(arm=arm, kind=kind, directories=package_dirs, dispatch_sha256=dispatch,
               workers=1, deals=deals, rehearsal=rehearsal)
    terminal = supervisor.run_reserved(roots[0], **run)
    assert terminal["status"] == "LANE DONE" and terminal["first_seed"] == seed0
    captured = {}
    admitted = set()
    for seed in range(seed0, seed0 + deals):
        slot = json.loads((roots[0] / "slots" / str(seed) / "result.json").read_bytes())
        captured[seed] = slot
        for row in slot["mirrors"]:
            assert row["declare_worlds"] == budgets
            for declaration in row["declares"]:
                side = declaration["side"]
                assert declaration["evaluated"] is True
                assert declaration["worlds"] == declaration["completed"] == budgets[side]
                admitted.add(side)
            assert {play[2] for play in row["plays"]} == {64}
    assert admitted == budgets.keys()

    read = dict(arm=arm, kind=kind, dispatch_sha256=dispatch, deals=deals, rehearsal=rehearsal)

    def terminal_sha(root):
        return hashlib.sha256((root / "terminal.json").read_bytes()).hexdigest()

    valid = sealed_reader.read_once(roots[0], **read, terminal_sha256=terminal_sha(roots[0]))
    assert valid["validity"]["verdict"] == "VALID", valid
    if rehearsal:
        assert valid["verdict"] == "REHEARSAL_VALID" and "outcome" not in valid
    else:
        assert valid["verdict"] in {"PASS", "FAIL"}
        assert valid["bar"]["mean"] == 0.005 and valid["bar"]["lb95_two_sided"] == 0
    assert sealed_reader.read_once(roots[0], **read, terminal_sha256=terminal_sha(roots[0]), saved_only=True) == valid

    declaration = next(d for slot in captured.values() for row in slot["mirrors"]
                       for d in row["declares"] if d["side"] == "ex")
    declaration["completed"] = 15

    def write_faulted(seed, slots, _ctx):
        path = slots / str(seed)
        path.mkdir()
        return seed, worker.publish(path, json.dumps(captured[seed]))

    monkeypatch.setattr(supervisor, "write_seed", write_faulted)
    supervisor.run_reserved(roots[1], **run)
    invalid = sealed_reader.read_once(roots[1], **read, terminal_sha256=terminal_sha(roots[1]))
    assert invalid["verdict"] == "DEV_INVALID" and "outcome" not in invalid
    assert any("15 of 16 worlds completed" in reason for reason in invalid["validity"]["reasons"])

    declaration["completed"] = 16
    expected = {}
    for seed, mirror in ((seed0, 1), (seed0 + 1, 0)):
        for ply, play in enumerate(captured[seed]["mirrors"][mirror]["plays"]):
            if rehearsal or (play[0] == "ex" and not expected):
                play[3] = 1
                expected.setdefault(play[0], dict(seed=seed, mirror=mirror, play=ply))
    assert set(expected) == ({"ex", "def"} if rehearsal else {"ex"})
    fault_root = tmp_path / "belief-fallback"
    supervisor.run_reserved(fault_root, **run)
    fault_read = dict(**read, terminal_sha256=terminal_sha(fault_root))
    result = sealed_reader.read_once(fault_root, **fault_read)
    assert result["verdict"] == "DEV_INVALID" and "outcome" not in result
    assert result["validity"]["first_belief_fallback"] == expected
    counts = result["validity"]["counts"]
    if rehearsal:
        assert all(c["belief_fallback"] > 1 for c in counts.values())
    else:
        assert counts["ex"]["belief_fallback"] == 1 and counts["def"]["belief_fallback"] == 0
    assert sealed_reader.read_once(fault_root, **fault_read, saved_only=True) == result


def _slots(gains, kind):
    arm = arms.BD16_ARM
    seed0, deals = arms.reservation(arm, kind)
    names = arms.expected_names(arm)
    slots = {}
    for seed, gain in zip(range(seed0, seed0 + deals), gains, strict=True):
        round_kind, rank, fixed = duel.round_plan(seed - seed0)
        banker = 0 if fixed is None else fixed
        rows = []
        for mirror in (0, 1):
            attacks = mirror != banker % 2
            points = 80 if attacks and gain else 50
            winner = 1 - banker % 2 if points >= 80 else banker % 2
            change = 0 if points >= 80 else 1
            row = _mirror(mirror, "BD", attacker_points=points, kind=kind)
            row.update(names=names, round_kind=round_kind, trump_rank=rank, planned_banker=fixed, banker=banker,
                       ex_role="attacker" if attacks else "banker", winner_team=winner, level_change=change,
                       last_trick_winner=banker, ex_levels=change if winner == mirror else -change,
                       ex_attacker_points_signed=points if attacks else -points,
                       declare_worlds={"def": 64, "ex": 16})
            side = "def" if attacks else "ex"
            row["bury"].update(seat=banker, side=side, receipt=site_evidence.project("bury", _bury_record(side == "ex")))
            declaration = row["declares"][0]
            if declaration["side"] == "ex":
                declaration.update(worlds=16, completed=16)
                declaration["receipt"]["expected_rows"] = 32
                declaration["receipt"]["value"].update(rows=32, trunk_forwards=32)
            rows.append(row)
        slots[seed] = dict(status="complete", seed=seed, arm=arm, kind=kind, mirrors=rows,
                           names=dict(ex=names["ex"], defender=names["def"]))
    return slots


@pytest.mark.parametrize("gain,verdict", [(True, "PASS"), (False, "FAIL")])
def test_bd16_full_screen_uses_the_strength_bar(monkeypatch, gain, verdict):
    monkeypatch.setattr(arms, "SCREEN_DEALS", 2)
    arm, kind = arms.BD16_ARM, "screen"
    result = readout.analyze(_slots([gain, gain], kind), arm=arm, kind=kind, deals=2, names=arms.expected_names(arm),
                             rehearsal=False)
    assert result["verdict"] == verdict, result
    assert result["bar"]["mean"] == 0.005 and result["bar"]["lb80"] == 0
    expected = 0.5 if gain else 0
    assert result["outcome"]["levels"]["mean"] == result["outcome"]["levels"]["lb80"] == expected


@pytest.mark.parametrize("kind,deals_field,verdict", [("screen", "SCREEN_DEALS", "PASS"),
                                                      ("confirmation", "CONFIRM_DEALS", "FAIL")])
def test_bd16_confirmation_requires_a_positive_95_percent_lower_bound(monkeypatch, kind, deals_field, verdict):
    monkeypatch.setattr(arms, deals_field, 3)
    arm = arms.BD16_ARM
    result = readout.analyze(_slots([False, True, True], kind), arm=arm, kind=kind, deals=3,
                             names=arms.expected_names(arm), rehearsal=False)
    assert result["verdict"] == verdict, result
    levels = result["outcome"]["levels"]
    assert levels["mean"] >= 0.005 and levels["lb80"] > 0 and levels["ci95"][0] == 0


@pytest.mark.parametrize("field", ["configured", "admitted", "play"])
def test_bd16_rejects_wrong_world_counts_before_a_screen_score(monkeypatch, field):
    monkeypatch.setattr(arms, "SCREEN_DEALS", 2)
    arm, kind = arms.BD16_ARM, "screen"
    slots = _slots([True, True], kind)
    row = slots[min(slots)]["mirrors"][0]
    if field == "configured":
        row["declare_worlds"]["ex"] = 64
    elif field == "admitted":
        row["declares"][0].update(worlds=64, completed=64)
    else:
        row["plays"][0][2] = 16
    result = readout.analyze(slots, arm=arm, kind=kind, deals=2, names=arms.expected_names(arm),
                             rehearsal=False)
    assert result["verdict"] == "DEV_INVALID" and "outcome" not in result
