"""Refusal and guard-deletion coverage for the mirror/receipt validator in refinement_duel."""
from __future__ import annotations

from collections.abc import Callable
import copy
import json
from pathlib import Path
from typing import Any

import pytest

from dev.adaptive_refinement import refinement_duel
from shengji.ai.heuristic import HeuristicBot

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "r57_mirror_pair.json"


def _load_served_row() -> tuple[dict[str, Any], dict[str, Any]]:
    row = json.loads(FIXTURE.read_text())
    policy = refinement_duel.matched.load_policy(refinement_duel.BASELINE_RELEASE)
    return row, policy


def test_real_served_mirror_pair_passes_unpatched_validator() -> None:
    row, policy = _load_served_row()
    mirrors = refinement_duel._validate_mirrors(
        row["seed"], row["seed0"], row["mirrors"], policy=policy,
    )
    assert len(mirrors) == 2
    refinement_duel._validate(row, row["arm"], row["seed"], seed0=row["seed0"], policy=policy)


def _mut_declare_fault(r: dict[str, Any]) -> None:
    r["mirrors"][0]["declares"][0]["receipt"]["fault"] = "bad"


def _mut_declare_unexpected_value(r: dict[str, Any]) -> None:
    r["mirrors"][0]["declares"][0]["receipt"]["value"] = {"package": "deadbeef"}


def _mut_bury_ubv_rows(r: dict[str, Any]) -> None:
    r["mirrors"][0]["bury"]["receipt"]["value"]["rows"] = 1024


def _mut_bury_ubv_trunk(r: dict[str, Any]) -> None:
    r["mirrors"][0]["bury"]["receipt"]["value"]["trunk_forwards"] = 0


def _mut_bury_ubv_pkg(r: dict[str, Any]) -> None:
    r["mirrors"][0]["bury"]["receipt"]["value"]["package"] = "00000000"


def _mut_declare_accounting(r: dict[str, Any]) -> None:
    r["mirrors"][0]["declare_calls"] = 0


def _mut_declare_worlds_manifest(r: dict[str, Any]) -> None:
    r["mirrors"][0]["declare_worlds"] = {"ex": 16, "def": 16}


def _mut_declare_side(r: dict[str, Any]) -> None:
    cur = r["mirrors"][0]["declares"][0]["side"]
    r["mirrors"][0]["declares"][0]["side"] = "ex" if cur == "def" else "def"


def _mut_declare_evaluated(r: dict[str, Any]) -> None:
    r["mirrors"][0]["declares"][0]["evaluated"] = False


def _mut_declare_partial_world_rows(r: dict[str, Any]) -> None:
    r["mirrors"][0]["declares"][0]["receipt"]["expected_rows"] = 65


def _mut_play_wall_over_cap(r: dict[str, Any]) -> None:
    r["mirrors"][0]["play_wall"] = r["mirrors"][0]["play_cap"] + 1.0


def _mut_play_status(r: dict[str, Any]) -> None:
    r["mirrors"][0]["plays"][0][1] = "heuristic"


def _mut_play_belief_fallback(r: dict[str, Any]) -> None:
    r["mirrors"][0]["plays"][0][3] = 1


def _mut_play_timing(r: dict[str, Any]) -> None:
    r["mirrors"][0]["plays"][0][4] = -1.0


def _mut_short_play_worlds(r: dict[str, Any]) -> None:
    r["mirrors"][0]["plays"][0][2] = 32


def _mut_short_declare_completion_shape(r: dict[str, Any]) -> None:
    r["mirrors"][0]["declares"][0]["completed"] = 32


def _mut_wrong_round_plan(r: dict[str, Any]) -> None:
    r["mirrors"][0]["round_kind"] = "banker"


def _mut_wrong_banker_bury_seat(r: dict[str, Any]) -> None:
    r["mirrors"][0]["bury"]["seat"] = (r["mirrors"][0]["banker"] + 1) % 4


def _mut_missing_declaration(r: dict[str, Any]) -> None:
    del r["mirrors"][0]["declaration"]


def _mut_single_mirror(r: dict[str, Any]) -> None:
    r["mirrors"] = r["mirrors"][:1]


def _mut_outcome_inconsistency(r: dict[str, Any]) -> None:
    # Flip ex_role while keeping _validate_score fields internally consistent so outcome_consistency catches it.
    cur = r["mirrors"][0]["ex_role"]
    r["mirrors"][0]["ex_role"] = "attacker" if cur == "defender" else "defender"


@pytest.mark.parametrize(
    ("mutate", "match"),
    [
        pytest.param(_mut_declare_fault, "missing or invalid declare completion receipt", id="receipt_basic"),
        pytest.param(_mut_declare_unexpected_value, "unexpected declare value receipt", id="receipt_declare_value"),
        pytest.param(_mut_bury_ubv_rows, "missing or invalid unified bury value receipt", id="receipt_ubv_rows"),
        pytest.param(_mut_bury_ubv_trunk, "missing or invalid unified bury value receipt", id="receipt_ubv_trunk"),
        pytest.param(_mut_bury_ubv_pkg, "missing or invalid unified bury value receipt", id="receipt_ubv_pkg"),
        pytest.param(_mut_declare_accounting, "declare", id="exec_declare_accounting"),
        pytest.param(_mut_declare_worlds_manifest, "configured declare worlds differ", id="exec_declare_worlds"),
        pytest.param(_mut_declare_side, "declaration side or completion differs", id="exec_declare_side"),
        pytest.param(_mut_declare_evaluated, "declaration side or completion differs", id="exec_declare_eval"),
        pytest.param(_mut_declare_partial_world_rows, "does not cover complete worlds", id="exec_whole_worlds"),
        pytest.param(_mut_play_wall_over_cap, "malformed play wall or cap", id="exec_play_wall_cap"),
        pytest.param(_mut_play_status, "status='heuristic'", id="exec_play_status"),
        pytest.param(_mut_play_belief_fallback, "belief_fallback=1", id="exec_belief_fallback"),
        pytest.param(_mut_play_timing, "seconds=-1.0", id="exec_play_timing"),
        pytest.param(_mut_short_play_worlds, "worlds", id="exec_worlds_delivered"),
        pytest.param(_mut_short_declare_completion_shape, "completion|worlds", id="exec_completion_shape"),
        pytest.param(_mut_wrong_round_plan, "differ from the reserved round plan", id="header_round_plan"),
        pytest.param(_mut_wrong_banker_bury_seat, "bury role differs from the banker", id="header_bury_role"),
        pytest.param(_mut_missing_declaration, "missing committed declaration", id="header_declaration"),
        pytest.param(_mut_single_mirror, "expected two ordered mirrors", id="mirrors_two"),
        pytest.param(_mut_outcome_inconsistency, "inconsistent role or score", id="mirrors_outcome_consistency"),
    ],
)
def test_validate_mirrors_refuses_each_corrupted_field(
    mutate: Callable[[dict[str, Any]], None],
    match: str,
) -> None:
    row, policy = _load_served_row()
    mutated = copy.deepcopy(row)
    mutate(mutated)
    with pytest.raises(ValueError, match=match):
        refinement_duel._validate_mirrors(
            mutated["seed"], mutated["seed0"], mutated["mirrors"], policy=policy,
        )


def test_capture_names_the_cause_of_a_fallback_before_refusing_the_row(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    """A budget fallback must leave its reason, wall and CPU seconds in the capture log, and no tape row."""
    row, policy = _load_served_row()
    side = row["mirrors"][1]["plays"][0][0]

    def stalled_deal(
        *_args: object,
        play_fault_observer: Callable[[dict[str, Any]], None] | None = None,
        before_play: Callable[[int], None] | None = None,
        **_kwargs: object,
    ) -> list[dict[str, Any]]:
        mirrors = copy.deepcopy(row["mirrors"])
        mirrors[1]["plays"][0][1:] = ["fallback", None, None, 3.3]
        if before_play is not None:
            before_play(0)
        if play_fault_observer is not None:
            play_fault_observer({
                "seed": row["seed"], "mirror": 1, "ply": 0, "side": side, "fallback": True, "belief_fallback": False,
                "elapsed_seconds": 3.3, "reason": "budget", "error_class": "PVSearchBudgetExceeded",
            })
        return mirrors

    monkeypatch.setattr(refinement_duel.screen_duel.duel, "play_deal", stalled_deal)
    monkeypatch.setattr(refinement_duel, "wrap_with_adaptive_refinement", lambda bot, _config: bot)

    class _Side:
        env = None
        name = policy["bot_name"]

    tape = tmp_path / "tape.jsonl"
    with pytest.raises(ValueError, match=f"seed {row['seed']} mirror 1: .* on side {side}: status='fallback'"):
        refinement_duel.capture(
            row["arm"], (row["seed0"], row["seed"], 1), baseline=_Side(), policy=policy, out=tape,
        )
    assert tape.read_bytes() == b""
    lines = [line for line in capsys.readouterr().err.splitlines() if line.startswith("S213_PLAY_FAULT ")]
    assert len(lines) == 1
    fault = json.loads(lines[0].removeprefix("S213_PLAY_FAULT "))
    assert (fault["seed"], fault["mirror"], fault["side"]) == (row["seed"], 1, side)
    assert (fault["reason"], fault["error_class"]) == ("budget", "PVSearchBudgetExceeded")
    assert fault["elapsed_seconds"] == 3.3
    assert 0 <= fault["cpu_seconds"] < 1.0


def test_telemetry_refuses_confirm_order_and_decisions_mismatch() -> None:
    row, policy = _load_served_row()
    observed = sum(play[0] == "ex" for m in row["mirrors"] for play in m["plays"])
    assert row["candidate"]["decisions"] == observed

    # confirm_ok: completed > attempted and applied > completed must both fail.
    for bad_confirm in (
        {"lead_confirm_attempted": 1, "lead_confirm_completed": 2, "lead_confirm_applied": 0},
        {"lead_confirm_attempted": 2, "lead_confirm_completed": 1, "lead_confirm_applied": 2},
    ):
        mutated = copy.deepcopy(row)
        mutated["arm"] = "contender_w256_lcc32"
        mutated["candidate"].update(bad_confirm)
        with pytest.raises(ValueError, match="invalid adaptive-refinement telemetry or fault evidence"):
            refinement_duel._validate(
                mutated, "contender_w256_lcc32", mutated["seed"], seed0=mutated["seed0"], policy=policy,
            )

    # decisions != observed (while applied <= decisions <= observed still holds).
    mutated = copy.deepcopy(row)
    mutated["candidate"]["decisions"] = observed - 1
    mutated["candidate"]["applied"] = min(mutated["candidate"]["applied"], observed - 1)
    mutated["candidate"]["triggered"] = min(mutated["candidate"]["triggered"], mutated["candidate"]["applied"])
    mutated["candidate"]["winner_changed"] = min(
        mutated["candidate"]["winner_changed"], mutated["candidate"]["triggered"],
    )
    with pytest.raises(ValueError, match="invalid adaptive-refinement telemetry or fault evidence"):
        refinement_duel._validate(
            mutated, mutated["arm"], mutated["seed"], seed0=mutated["seed0"], policy=policy,
        )


def test_baseline_side_refuses_non_pvsearch_probe(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    class _FakeSide:
        def __init__(self, _env: dict[str, str]) -> None:
            pass

        def make(self, _seed: int) -> HeuristicBot:
            return HeuristicBot()

    manifest, _ = refinement_duel.matched.load_manifest(refinement_duel.BASELINE_RELEASE)
    fake_paths = {name: tmp_path / name for name in manifest["packages"]}
    monkeypatch.setattr(refinement_duel.releases, "package_paths", lambda _m, _d: fake_paths)
    monkeypatch.setattr(refinement_duel.releases, "local_env", lambda _m, _p: {})
    monkeypatch.setattr(refinement_duel.screen_duel.duel, "Side", _FakeSide)

    with pytest.raises(TypeError, match="expected PVSearchBot"):
        refinement_duel.baseline_side([tmp_path], release=refinement_duel.BASELINE_RELEASE)
