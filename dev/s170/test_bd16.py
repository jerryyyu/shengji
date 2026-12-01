"""BD16 uses the ordinary S170 producer and sealed reader with asymmetric declaration budgets."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json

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


def test_bd16_capacity_worlds_and_sealed_readout(tmp_path, monkeypatch, package_dirs):
    if not fast.is_active():
        pytest.skip("requires the compiled R55 engine")
    arm, kind, deals = arms.BD16_ARM, "capacity", 2
    seed0, _ = arms.reservation(arm, kind)
    dispatch = "d" * 64
    budgets = {"def": 64, "ex": 16}
    roots = [tmp_path / "valid", tmp_path / "wrong-budget"]
    monkeypatch.setattr(supervisor, "ProcessPoolExecutor",
                        lambda **kwargs: ThreadPoolExecutor(max_workers=kwargs["max_workers"]))
    monkeypatch.setattr(supervisor, "_bounded_seed", lambda write, seed, slots, ctx, _: write(seed, slots, ctx))

    run = dict(arm=arm, kind=kind, directories=package_dirs, dispatch_sha256=dispatch,
               workers=1, deals=deals, rehearsal=True)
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

    read = dict(arm=arm, kind=kind, dispatch_sha256=dispatch, deals=deals, rehearsal=True)

    def terminal_sha(root):
        return hashlib.sha256((root / "terminal.json").read_bytes()).hexdigest()

    valid = sealed_reader.read_once(roots[0], **read, terminal_sha256=terminal_sha(roots[0]))
    assert valid["verdict"] == "REHEARSAL_VALID" and valid["validity"]["verdict"] == "VALID", valid
    assert "outcome" not in valid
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


def _screen_slots(gain):
    arm, kind = arms.BD16_ARM, "screen"
    seed0, deals = arms.reservation(arm, kind)
    names = arms.expected_names(arm)
    slots = {}
    for seed in range(seed0, seed0 + deals):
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
    result = readout.analyze(_screen_slots(gain), arm=arm, kind=kind, deals=2, names=arms.expected_names(arm),
                             rehearsal=False)
    assert result["verdict"] == verdict, result
    assert result["bar"]["mean"] == 0.005 and result["bar"]["lb80"] == 0
    expected = 0.5 if gain else 0
    assert result["outcome"]["levels"]["mean"] == result["outcome"]["levels"]["lb80"] == expected


@pytest.mark.parametrize("field", ["configured", "admitted", "play"])
def test_bd16_rejects_wrong_world_counts_before_a_screen_score(monkeypatch, field):
    monkeypatch.setattr(arms, "SCREEN_DEALS", 2)
    arm, kind = arms.BD16_ARM, "screen"
    slots = _screen_slots(True)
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
