"""Refusal and guard-deletion coverage for the mirror/receipt validator in refinement_duel."""
from __future__ import annotations

from collections.abc import Callable
import copy
import hashlib
import json
from pathlib import Path
import time
from types import SimpleNamespace
from typing import Any

import pytest

from dev.adaptive_refinement import fault_watch, refinement_duel
from dev.adaptive_refinement.test_adaptive_refinement import _make_served_bot, _midgame_lead_state, _tiny_belief_model
from shengji.ai.heuristic import HeuristicBot

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "r57_mirror_pair.json"


def _load_served_row() -> tuple[dict[str, Any], dict[str, Any]]:
    row = json.loads(FIXTURE.read_text())
    policy = refinement_duel.load_policy()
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


SIDES = ("ex", "def")
SHARE = refinement_duel.screen_duel.REVISED_FAULT_SHARE


def _acting_seat(mirror: dict[str, Any], ply: int) -> int:
    trick, offset = divmod(ply, 4)
    leader = mirror["committed_tricks"][trick - 1][1] if trick else mirror["banker"]
    return (leader + offset) % 4


def _timeout(row: dict[str, Any], policy: dict[str, Any], side: str) -> dict[str, Any]:
    """Turn the side's first play into the recorded timeout a stalled host leaves, in ``row`` itself."""
    mirror = row["mirrors"][1]
    ply = next(i for i, play in enumerate(mirror["plays"]) if play[0] == side)
    seat = _acting_seat(mirror, ply)
    mirror["plays"][ply][1:] = ["fallback", None, None, 3.3]
    fault = {
        "schema": "pv-search-fallback-v1", "seed": row["seed"], "mirror": 1, "ply": ply, "side": side, "seat": seat,
        "fallback": True, "belief_fallback": False, "reason": "budget", "error_class": "PVSearchBudgetExceeded",
        "elapsed_seconds": 3.3, "cpu_seconds": 0.01, "at": 1.0, "load1": 1.0, "belief_error_latched": None,
        "model_ids": policy["play_models"], "budget_seconds": 3.0,
    }
    row["faults"].append(fault)
    row["candidate"]["fallbacks"] += side == "ex"
    return fault


def _validate(row: dict[str, Any], policy: dict[str, Any]) -> list[dict[str, Any]]:
    return refinement_duel._validate(row, row["arm"], row["seed"], seed0=row["seed0"], policy=policy)


@pytest.mark.parametrize("side", SIDES)
def test_a_recorded_timeout_is_kept_and_counted_on_its_own_side(side: str) -> None:
    row, policy = _load_served_row()
    clean = refinement_duel.fault_counts(_validate(row, policy))
    _timeout(row, policy, side)
    counts = refinement_duel.fault_counts(_validate(row, policy))
    other = SIDES[side == "ex"]
    assert counts[side]["play_fallback"] == 1 and counts[side]["search"] == clean[side]["search"] - 1
    assert counts[side]["decisions"] == clean[side]["decisions"]
    assert counts[other] == clean[other]


@pytest.mark.parametrize("side", SIDES)
@pytest.mark.parametrize("change", [
    pytest.param({"reason": "search-error", "error_class": "ValueError"}, id="search_error"),
    pytest.param({"reason": "search-error"}, id="reason_only"),
    pytest.param({"error_class": "ValueError"}, id="class_only"),
    pytest.param({"error_stage": "refinement_matrix"}, id="error_stage"),
    pytest.param({"belief_fallback": True}, id="belief"),
    pytest.param({"belief_error_latched": "RuntimeError"}, id="belief_latched"),
    pytest.param({"schema": "other"}, id="schema"),
    pytest.param({"model_ids": {"value": "deadbeef", "prior": None, "belief": None}}, id="models"),
    pytest.param({"model_ids": None}, id="models_missing"),
    pytest.param({"budget_seconds": 1.0}, id="budget"),
    pytest.param({"cpu_seconds": None}, id="cpu"),
])
def test_any_other_fault_refuses_the_row(side: str, change: dict[str, Any]) -> None:
    row, policy = _load_served_row()
    _timeout(row, policy, side).update(change)
    with pytest.raises(ValueError, match=f"on side {side}.*not a recorded timeout"):
        _validate(row, policy)


@pytest.mark.parametrize("side", SIDES)
def test_a_timeout_and_its_record_must_agree(side: str) -> None:
    row, policy = _load_served_row()
    _timeout(row, policy, side)
    unrecorded = dict(copy.deepcopy(row), faults=[])
    with pytest.raises(ValueError, match=f"on side {side}: status='fallback'"):
        _validate(unrecorded, policy)
    missing = copy.deepcopy(row)
    del missing["faults"]
    with pytest.raises(ValueError, match="missing or malformed fault records"):
        _validate(missing, policy)
    wrong = copy.deepcopy(row)
    wrong["faults"][0]["elapsed_seconds"] = 3.4
    with pytest.raises(ValueError, match=f"on side {side}: status='fallback'"):
        _validate(wrong, policy)
    unlatched = copy.deepcopy(row)
    del unlatched["faults"][0]["belief_error_latched"]
    with pytest.raises(ValueError, match=r"not a recorded timeout \(belief fallback\)"):
        _validate(unlatched, policy)
    doubled = copy.deepcopy(row)
    doubled["faults"] *= 2
    with pytest.raises(ValueError, match="two fault records for one play"):
        _validate(doubled, policy)
    miscounted = copy.deepcopy(row)
    miscounted["candidate"]["fallbacks"] += 1
    with pytest.raises(ValueError, match="invalid adaptive-refinement telemetry"):
        _validate(miscounted, policy)


@pytest.mark.parametrize("side", SIDES)
def test_a_fault_names_the_acting_seat_and_its_team(side: str) -> None:
    row, policy = _load_served_row()
    fault = _timeout(row, policy, side)
    seat, ply = fault["seat"], fault["ply"]
    _validate(row, policy)
    for change in (
        {"seat": 99}, {"seat": (seat + 2) % 4}, {"seat": (seat + 1) % 4}, {"seat": None}, {"seat": float(seat)},
        {"seat": bool(seat)}, {"ply": bool(ply)}, {"ply": float(ply)}, {"ply": ply + 4 * 25}, {"ply": -1}, {"ply": None},
    ):
        wrong = copy.deepcopy(row)
        wrong["faults"][0].update(change)
        with pytest.raises(ValueError, match="not a play and its acting seat"):
            _validate(wrong, policy)
    fault["side"] = SIDES[side == "ex"]
    with pytest.raises(ValueError, match="differs from its seat's team"):
        _validate(row, policy)


@pytest.mark.parametrize("ply", [0, 1])
def test_a_bool_ply_is_refused_where_it_equals_the_play(ply: int) -> None:
    row, policy = _load_served_row()
    fault = _timeout(row, policy, row["mirrors"][1]["plays"][ply][0])
    assert fault["ply"] == ply
    fault["ply"] = bool(ply)
    with pytest.raises(ValueError, match="not a play and its acting seat"):
        _validate(row, policy)


class _Clock:
    """The process clock plus a jump, so a budget expires at a chosen point."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.jump = 0.0
        real = time.perf_counter
        monkeypatch.setattr(time, "perf_counter", lambda: real() + self.jump)


def _seated_bot(side: str, policy: dict[str, Any]) -> tuple[Any, refinement_duel.PlayFaultLog]:
    """A real budgeted bot of the arm at seat 0, with a real belief draw and no package files."""
    bot = _make_served_bot(lambda _w, _a, _world: 0.0, worlds=8, belief_model=_tiny_belief_model())
    if side == "ex":
        bot = refinement_duel.wrap_with_adaptive_refinement(bot, refinement_duel.arm_config("contender_w256_lcc32"))
    policy["play_models"] = bot.model_ids("play")
    log = refinement_duel.PlayFaultLog(5, policy)
    seated = refinement_duel.SeatedSide(SimpleNamespace(env=None, name="bot", make=lambda _seed: bot), side, log)
    seats = [seated.make(0)] + [log.seat(_make_served_bot(lambda *_: 0.0), "other") for _ in range(3)]
    return seats[0], log


def _play(bot: Any, log: refinement_duel.PlayFaultLog, side: str) -> dict[str, Any]:
    """One decision as the duel makes it: hook, decide, then the observer on a fallback."""
    rnd = _midgame_lead_state()
    log.before_play(0)
    started = time.perf_counter()
    bot.decide_play(rnd, rnd.turn)
    seconds = round(time.perf_counter() - started, 4)
    record = bot.last_decision_record
    if record["schema"] == refinement_duel.FALLBACK_SCHEMA:
        log.report({
            "seed": 5, "mirror": 0, "ply": 0, "side": side, "fallback": True,
            "belief_fallback": bool(record.get("belief_fallback")), "elapsed_seconds": seconds,
            **refinement_duel.screen_duel.duel._play_fault_fields(record),
        })
    return record


@pytest.mark.parametrize("side", SIDES)
@pytest.mark.parametrize("expiry", ["during_recovery", "after_recovery", "never"])
def test_a_belief_error_is_refused_whenever_the_budget_expires(
    side: str, expiry: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    _, policy = _load_served_row()
    bot, log = _seated_bot(side, policy)
    clock = _Clock(monkeypatch)
    propose, score = bot._make_belief_proposal, bot._score_leaves

    def failing_proposal(*_args: object, **_kwargs: object) -> None:
        if expiry == "during_recovery":
            clock.jump = 3.1
        raise RuntimeError("proposal")

    def late_score(*args: Any, **kwargs: Any) -> Any:
        if expiry == "after_recovery":
            assert bot._last_sampling["belief_fallback"] == 1
            clock.jump = 3.1
        return score(*args, **kwargs)

    bot._make_belief_proposal, bot._score_leaves = failing_proposal, late_score
    with pytest.raises(ValueError, match=f"play fault on side {side} is not a recorded timeout .belief error RuntimeError"):
        _play(bot, log, side)
    record = bot.last_decision_record
    if expiry == "never":
        assert record["belief_fallback"] == 1
    else:
        # the bot's own record shows a plain timeout: only the latch still knows
        assert (record["reason"], record["error_class"]) == ("budget", "PVSearchBudgetExceeded")
        assert "belief_fallback" not in record and "belief_error" not in record
    assert log.faults == [] and '"belief_error_latched": "RuntimeError"' in capsys.readouterr().err

    # the next decision starts clean
    clock.jump = 0.0
    bot._make_belief_proposal, bot._score_leaves = propose, score
    assert _play(bot, log, side)["work_complete"] is True and log.faults == []


@pytest.mark.parametrize("side", SIDES)
@pytest.mark.parametrize("mirror", [0, 1])
def test_the_producer_latches_both_arms_in_both_mirrors(
    side: str, mirror: int, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    row, policy = _load_served_row()

    class _RecoveringBot:
        last_decision_record = None

        def _history_throws_kw(self) -> dict[str, Any]:
            return {}

        def decide_play(self, _rnd: object, _seat: int) -> None:
            try:
                raise RuntimeError("proposal")
            except RuntimeError:
                self._history_throws_kw()

    acting = mirror if side == "ex" else 1 - mirror

    def play_deal(_seed: int, _seed0: int, defender: Any, exploiter: Any, *_args: object, **_kwargs: object) -> None:
        for team in range(mirror + 1):
            bots = [(exploiter if seat % 2 == team else defender).make(seat) for seat in range(4)]
        bots[acting].decide_play(None, acting)
        raise AssertionError("the belief error was not refused")

    monkeypatch.setattr(refinement_duel.screen_duel.duel, "play_deal", play_deal)
    monkeypatch.setattr(refinement_duel, "wrap_with_adaptive_refinement", lambda bot, _config: bot)
    baseline = SimpleNamespace(env=None, name="bot", make=lambda _seed: _RecoveringBot())
    with pytest.raises(ValueError, match=f"mirror {mirror}: play fault on side {side} .* at seat {acting}"):
        refinement_duel._row(row["arm"], row["seed"], row["seed0"], baseline=baseline, policy=policy)
    assert f'"side": "{side}"' in capsys.readouterr().err


@pytest.mark.parametrize("side", SIDES)
@pytest.mark.parametrize("where", ["in_the_proposal", "in_the_search"])
def test_a_clean_timeout_stays_tolerated(side: str, where: str, monkeypatch: pytest.MonkeyPatch) -> None:
    _, policy = _load_served_row()
    bot, log = _seated_bot(side, policy)
    clock = _Clock(monkeypatch)
    name = {"in_the_proposal": "_make_belief_proposal", "in_the_search": "_score_leaves"}[where]
    real = getattr(bot, name)

    def late(*args: Any, **kwargs: Any) -> Any:
        clock.jump = 3.1
        return real(*args, **kwargs)

    setattr(bot, name, late)
    assert _play(bot, log, side)["reason"] == "budget"
    assert [(f["side"], f["seat"], f["reason"], f["belief_error_latched"]) for f in log.faults] == [(side, 0, "budget", None)]


@pytest.mark.parametrize("kind", ["play_fallback", "belief_fallback"])
def test_ceilings_are_the_same_on_both_sides(kind: str) -> None:
    allowed = {"play_fallback": 2, "belief_fallback": 0}[kind]
    verdicts = {}
    for side in SIDES:
        for faults in (allowed, allowed + 1):
            counts = {s: {"decisions": 20_000, "search": 20_000, "play_fallback": 0, "belief_fallback": 0} for s in SIDES}
            counts[side][kind] = faults
            verdicts[side, faults - allowed] = refinement_duel.fault_validity(counts)["verdict"]
    assert verdicts == {("ex", 0): "VALID", ("def", 0): "VALID", ("ex", 1): "DEV_INVALID", ("def", 1): "DEV_INVALID"}
    assert refinement_duel.FAULT_CEILINGS == {"play_fallback": SHARE, "belief_fallback": 0}


@pytest.mark.parametrize("side", SIDES)
def test_a_side_over_its_ceiling_is_invalid_without_an_outcome(
    side: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    row, policy = _load_served_row()
    _timeout(row, policy, side)

    def no_outcome(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("an outcome was computed before the ceilings were checked")

    monkeypatch.setattr(refinement_duel.screen_duel.readout, "boot", no_outcome)
    monkeypatch.setattr(refinement_duel.matched, "reservation", lambda _w, _r: (row["seed"], refinement_duel.DEALS))
    monkeypatch.setattr(refinement_duel.screen_duel.duel, "round_plan", lambda _i: (
        row["mirrors"][0]["round_kind"], row["mirrors"][0]["trump_rank"], row["mirrors"][0]["planned_banker"]))
    row["seed0"] = row["seed"]
    tape = tmp_path / "tape.jsonl"
    tape.write_text(json.dumps(row) + "\n")
    code = refinement_duel.main([
        "read", "--arm", row["arm"], "--window", "w", "--tape", str(tape),
        "--tape-sha256", hashlib.sha256(tape.read_bytes()).hexdigest(),
    ])
    result = json.loads(capsys.readouterr().out)
    assert code == refinement_duel.INVALID_EXIT
    assert set(result) == {"arm", "deals", "verdict", "validity"} and result["verdict"] == "INVALID"
    assert result["validity"]["detail"]["counts"][f"{side}/play_fallback"][0] == 1
    assert result["validity"]["detail"]["counts"][f"{SIDES[side == 'ex']}/play_fallback"][0] == 0
    assert "levels" not in json.dumps(result)


@pytest.mark.parametrize("side", SIDES)
def test_capture_keeps_a_timeout_and_stops_at_once_on_any_other_fault(
    side: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    clean, policy = _load_served_row()
    seen: dict[str, Any] = {"after": False}

    def play_deal(*args: Any, play_fault_observer: Any, before_play: Any, **_kwargs: object) -> Any:
        row = copy.deepcopy(clean)
        fault = _timeout(row, policy, side)
        # mirror 1: seats 1 and 3 are the candidate's; mirror 0 comes first
        for team in (0, 1):
            for seat in range(4):
                args[2 + (seat % 2 == team)].make(seat)
        before_play(fault["seat"])
        play_fault_observer({key: fault[key] for key in (
            "schema", "seed", "mirror", "ply", "side", "fallback", "belief_fallback", "elapsed_seconds",
        )} | {"reason": seen["reason"], "error_class": seen["error_class"]})
        seen["after"] = True
        return row["mirrors"]

    class _Bot:
        def __init__(self) -> None:
            self.last_decision_record = {"model_ids": policy["play_models"], "budget_seconds": 3.0}
            self._ref_totals = dict(clean["candidate"], fallbacks=int(side == "ex"))

        def _history_throws_kw(self) -> dict[str, Any]:
            return {}

        def decide_play(self, _rnd: object, _seat: int) -> None:
            raise AssertionError("the stand-in deal plays no card")

    class _Side:
        env = None
        name = policy["bot_name"]

        def make(self, _seed: int) -> _Bot:
            return _Bot()

    monkeypatch.setattr(refinement_duel.screen_duel.duel, "play_deal", play_deal)
    monkeypatch.setattr(refinement_duel, "wrap_with_adaptive_refinement", lambda bot, _config: bot)
    # two candidate bots share the clean row's totals
    monkeypatch.setattr(refinement_duel.Candidate, "take_telemetry", lambda self: self.bots[0]._ref_totals)
    where = (clean["seed0"], clean["seed"], 1)

    seen.update(reason="budget", error_class="PVSearchBudgetExceeded")
    kept = tmp_path / "kept.jsonl"
    refinement_duel.capture(clean["arm"], where, baseline=_Side(), policy=policy, out=kept)
    row = json.loads(kept.read_text())
    assert [(f["side"], f["reason"], f["elapsed_seconds"]) for f in row["faults"]] == [(side, "budget", 3.3)]
    assert row["faults"][0]["seat"] % 2 == (side == "ex")
    assert 0 <= row["faults"][0]["cpu_seconds"] < 1.0
    assert json.loads(kept.with_suffix(".counts").read_text())[side]["play_fallback"] == 1
    assert '"tolerated": true' in capsys.readouterr().err

    seen.update(reason="search-error", error_class="ValueError", after=False)
    refused = tmp_path / "refused.jsonl"
    with pytest.raises(ValueError, match=f"play fault on side {side} is not a recorded timeout"):
        refinement_duel.capture(clean["arm"], where, baseline=_Side(), policy=policy, out=refused)
    assert not seen["after"] and refused.read_bytes() == b""
    assert '"tolerated": false' in capsys.readouterr().err


@pytest.mark.parametrize("side", SIDES)
def test_fault_watch_stops_only_when_no_completed_run_can_pass(side: str, tmp_path: Path) -> None:
    # 1,000 deals can hold at most 100,000 plays per side, so ten timeouts can still pass and eleven cannot
    path = tmp_path / "w.counts"
    counts = {s: {"decisions": 100, "search": 100, "play_fallback": 0, "belief_fallback": 0} for s in SIDES}
    counts[side].update(search=90, play_fallback=10)
    line = json.dumps(counts) + "\n"
    args = ["--total-deals", "1000", str(path), str(tmp_path / "absent.counts")]
    path.write_text(line)
    assert fault_watch.main(args) == 0
    counts[side].update(search=99, play_fallback=1)
    path.write_text(line + json.dumps(counts))
    assert fault_watch.main(args) == 0  # the unfinished line is not read yet
    path.write_text(line + json.dumps(counts) + "\n")
    assert fault_watch.main(args) == fault_watch.EXCEEDED_EXIT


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
