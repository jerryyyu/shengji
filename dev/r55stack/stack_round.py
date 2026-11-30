"""The stacked R55 treatment and paired round evidence for the strength screen."""

from functools import lru_cache
import re
from time import perf_counter
from unittest.mock import patch

import arms
import duel
import readout
import s167_duel
import s167_readout
from dev.s158screen import pairs
from dev.s171 import declare_duel
from shengji import releases
from shengji.eval import served_config
from shengji.train import pv_exact_follow

PLAY_CAP_SECONDS = arms.PLAY_CAP_SECONDS
REDUCED_OVERRIDES = ("ubv", "udv", "vde")
OVERRIDES = (*REDUCED_OVERRIDES, "bwf", "hvf")
EXTRA_FLAGS = {
    "SHENGJI_PV_EXACT_FOLLOW_ANYTIME_EIGHT": "1",
    "SHENGJI_PV_PUBLIC_FORCED_SINGLETON": "1",
}
STACK_NAME = (
    "pv-search-f4f4127e-prior-1fa201b2-w64-k8-div-rc-rcec-whl-whd-wht-bw-bwf-hvf-tb-ele-elt-elm"
    "-pfs-la-dtr-dtrx-vd-vdef-vde-lgf-lgfx-lgfd2000-ed7-els1600-xf7-xf8any-xfcompactlevel"
    "-rd7740190-bury-hybrid-bwv-bbw-86a6ab243029-sc8-usharee2951d35-uvaluee2951d35-ureplye2951d35"
    "-ufast-ubv-udv"
)
REDUCED_STACK_NAME = (
    "pv-search-f4f4127e-prior-1fa201b2-w64-k8-div-rc-rcec-whl-whd-wht-bw-tb-ele-elt-elm"
    "-pfs-la-dtr-dtrx-vd-vdef-vde-lgf-lgfx-lgfd2000-ed7-els1600-xf7-xf8any-xfcompactlevel"
    "-r06de6e67-bury-hybrid-bwv-bbw-a6a75a42a2ee-sc8-usharee2951d35-uvaluee2951d35-ureplye2951d35"
    "-ufast-ubv-udv"
)
_BUDGET_ABANDONS = ("soft_budget", "hard_budget")
_TIMING_KEYS = ("follow", "exact_lead", "exact_follow_solve", "exact_eight", "declare", "bury", "declare_total")


def arm_names(arm=arms.STACK_ARM):
    names = {arms.STACK_ARM: STACK_NAME, arms.REDUCED_STACK_ARM: REDUCED_STACK_NAME}
    return {"def": releases.load(55)["bot_name"], "ex": names[arm]}


def side_envs(directories, *, arm=arms.STACK_ARM):
    """Resolve all release packages and verify exactly the planned flag change."""
    manifest = releases.load(55)
    if releases.fly_env() != manifest["env"]:
        raise ValueError("fly.toml is not the pinned R55 environment")
    mappings = arms.mappings(directories)
    control = served_config.served_env(mappings=mappings)
    names = arm_names(arm)
    overrides = REDUCED_OVERRIDES if arm == arms.REDUCED_STACK_ARM else OVERRIDES
    treated = served_config.apply_overrides(control, overrides) | EXTRA_FLAGS
    treated["SHENGJI_BOT"] = served_config.registry_name(treated)
    expected = served_config.override_keys(overrides) | set(EXTRA_FLAGS)
    diff = served_config.env_diff(treated, control)
    if (diff != sorted(expected | {"SHENGJI_BOT"})
            or any(treated[key] != "1" for key in expected)
            or "SHENGJI_PV_PROPOSAL_CAPS" in treated):
        raise ValueError("unexpected stack environment difference")
    if (control["SHENGJI_BOT"] != names["def"] or treated["SHENGJI_BOT"] != names["ex"]
            or served_config.registry_name(control) != names["def"]):
        raise ValueError("the registry did not build the pinned stack and served R55")
    unexplained = served_config.unexplained_diff(control, mappings=mappings)
    if unexplained:
        raise ValueError(f"R55 environment drift: {unexplained}")
    return control, treated, dict(
        arm=arm, defender_name=names["def"], exploiter_name=names["ex"],
        overrides=[*overrides, "xf8any", "pfs"], env_diff=diff,
        unexplained_diff={"defender": [], "exploiter": []}, mappings=dict(sorted(mappings.items())),
    )


@lru_cache
def sides(directories):
    control, treated, _ = side_envs(directories)
    return duel.Side(control), duel.Side(treated)


class ObservedSide(pairs.RecordedSide):
    """Add exact-stage and belief evidence without a second draw or decision."""

    def __init__(self, side, treated, evidence, clock, stages, burial, legacy_solver):
        super().__init__(side, treated, evidence, clock)
        self.stages = stages
        self.burial = burial
        self.legacy_solver = legacy_solver

    def make(self, seed):
        bot = super().make(seed)
        play, bury = bot.decide_play, bot.decide_bury
        side = "ex" if self.treated else "def"

        def observed_play(rnd, seat):
            self.legacy_solver.seconds = None
            started = perf_counter()
            cards = play(rnd, seat)
            seconds = perf_counter() - started
            record = bot.last_decision_record or {}
            stage = dict(belief=s167_duel.play_row(side, record, seconds, seat, None)[5:13],
                         lead=[record.get("exact_lead_status"), record.get("exact_lead_seconds"),
                               record.get("exact_lead_worlds_completed"),
                               record.get("exact_lead_abandon_reason")])
            if record.get("exact_follow_attempted") and "exact_follow_baseline_index" not in record:
                stage["legacy_follow"] = [
                    self.legacy_solver.seconds, record.get("exact_follow_worlds"),
                    record.get("exact_follow_abandoned"), record.get("exact_follow_aborted_worlds_completed"),
                    record.get("exact_follow_aborted_worlds_requested"),
                ]
            self.stages.append(stage)
            return cards

        def observed_bury(rnd, seat):
            cards = bury(rnd, seat)
            record = bot.last_bury_record or {}
            self.burial.update(model_worlds=record.get("model_worlds"),
                               belief_fallbacks=record.get("bury_belief_fallbacks"),
                               belief_error=record.get("bury_belief_error"))
            return cards

        bot.decide_play = observed_play
        bot.decide_bury = observed_bury
        return bot


class LegacyFollowClock:
    """Time the legacy solver, whose caller does not emit stage wall time."""

    def __init__(self):
        self.seconds = None
        self.solve = pv_exact_follow.rerank_follow

    def __call__(self, *args, **kwargs):
        started = perf_counter()
        try:
            return self.solve(*args, **kwargs)
        finally:
            self.seconds = perf_counter() - started


def play_pair(seed, first_seed, control, treated):
    """Play the rank-mixed deal once in each seat orientation at the 300 s cap."""
    mirrors = []
    legacy_solver = LegacyFollowClock()
    for mirror in (0, 1):
        exact, stages, burial = [], [], {}
        cap = pairs.PlayCap(exact)
        defender = ObservedSide(control, False, exact, cap, stages, burial, legacy_solver)
        exploiter = ObservedSide(treated, True, exact, cap, stages, burial, legacy_solver)
        with (patch.object(duel, "observe_committed_play", cap.committed),
              patch.object(pv_exact_follow, "rerank_follow", legacy_solver)):
            row = duel.play_mirror(seed, first_seed, mirror, defender, exploiter, play_cap=PLAY_CAP_SECONDS,
                                   declare_details=True)
        row["bury"].update(burial)
        row.update(exact_by_play=exact, play_stages=stages)
        mirrors.append(row)
    return mirrors


def _timing_stats():
    return dict(seconds={key: [] for key in _TIMING_KEYS},
                abandoned=dict(exact_lead=0, exact_follow=0, exact_eight=0, declare=0),
                fallbacks=dict(play=0, belief=0, bury=0, bury_belief=0, declare=0))


def _exact_stages(stats, entry, audit):
    _, _, position, hand, _, ballot, attempted, eight = audit
    lead = entry.get("lead")
    if not isinstance(lead, list) or len(lead) != 4:
        raise ValueError("missing exact lead evidence")
    status, seconds, completed, reason = lead
    eligible_lead = position == 0 and hand <= 7
    if not eligible_lead or ballot == 1:
        expected = "single_candidate" if eligible_lead else "ineligible"
        if status != expected or seconds is not None or not pairs._int(completed, 0, 0) or reason is not None:
            raise ValueError("exact lead gate disagrees with the root")
    elif status == "skipped_budget":
        if seconds is not None or not pairs._int(completed, 0, 0) or reason is not None:
            raise ValueError("skipped exact lead reports work")
        stats["abandoned"]["exact_lead"] += 1
    elif status in ("abandoned", "complete") and pairs._seconds(seconds):
        if status == "complete" and (not pairs._int(completed, 64, 64) or reason is not None):
            raise ValueError("incomplete exact lead")
        if status == "abandoned" and (completed is not None or reason not in _BUDGET_ABANDONS):
            raise ValueError(f"invalid exact lead abandonment: {reason!r}")
        stats["seconds"]["exact_lead"].append(seconds)
        stats["abandoned"]["exact_lead"] += status == "abandoned"
    else:
        raise ValueError("missing eligible exact lead")

    legacy = entry.get("legacy_follow")
    legacy_eligible = position > 0 and hand <= 7 and ballot > 1
    if type(attempted) is not bool or attempted != (legacy_eligible or eight is not None):
        raise ValueError("exact follow attempt disagrees with the root")
    if legacy_eligible:
        if not isinstance(legacy, list) or len(legacy) != 5:
            raise ValueError("missing legacy exact follow evidence")
        seconds, completed, reason, partial, requested = legacy
        if reason is None:
            if not pairs._int(completed, 64, 64) or not pairs._seconds(seconds) or partial is not None or requested is not None:
                raise ValueError("incomplete legacy exact follow")
        elif (reason not in _BUDGET_ABANDONS or completed is not None
              or not pairs._int(partial, 0, 64) or not pairs._int(requested, 64, 64)
              or (seconds is None and partial != 0) or (seconds is not None and not pairs._seconds(seconds))):
            raise ValueError(f"invalid legacy exact follow abandonment: {reason!r}")
        if seconds is not None:
            stats["seconds"]["exact_follow_solve"].append(seconds)
        stats["abandoned"]["exact_follow"] += reason is not None
    elif legacy is not None:
        raise ValueError("unexpected legacy exact follow evidence")
    if eight is not None:
        stats["seconds"]["exact_eight"].append(eight[-1])
        stats["abandoned"]["exact_eight"] += eight[3] is not None


def validate_diagnostics(row, seed, first_seed, *, faithful_exploiter=True):
    """Validate timings and treatment evidence after the common paired guards."""
    pairs._validate_treatment(row, seed, first_seed)
    where = f"seed {seed} m{row['mirror']}"
    violations = list(declare_duel._timing_reasons("A", [(where, row)]))
    if violations:
        raise ValueError(violations[0])

    stats = {side: _timing_stats() for side in readout.SIDES}
    burial = row["bury"]
    bury_stats = stats[burial["side"]]
    if (not pairs._int(burial.get("model_worlds"), 32, 32)
            or not pairs._int(burial.get("belief_fallbacks"), 0, 0)
            or burial.get("belief_error") is not None or "belief_error" not in burial):
        raise ValueError(f"{where}: bury belief worlds or fallback differ from the pinned plan")
    bury_stats["seconds"]["bury"].append(burial["seconds"])
    bury_stats["fallbacks"]["bury"] += burial["fallback_reason"] is not None

    totals = dict.fromkeys(readout.SIDES, 0.0)
    for detail in row["declare_details"]:
        side, seconds = detail["side"], detail["seconds"]
        totals[side] += seconds
        if detail["expected_gate"] is not None:
            stats[side]["seconds"]["declare"].append(seconds)
    for side, total in totals.items():
        stats[side]["seconds"]["declare_total"].append(total)
    for decision in row["declares"]:
        summary = stats[decision["side"]]
        summary["abandoned"]["declare"] += decision["evaluated"] is not True
        summary["fallbacks"]["declare"] += decision["fallback_reason"] is not None

    stages = row.get("play_stages")
    if not isinstance(stages, list) or len(stages) != len(row["plays"]):
        raise ValueError(f"{where}: missing play stage evidence")
    fallbacks = {side: dict.fromkeys(s167_readout.FALLBACK_KEYS, 0) for side in readout.SIDES}
    repeats = {side: dict(unchecked_worlds=0, decisions_unchecked=0, fill_worlds=0) for side in readout.SIDES}
    if faithful_exploiter:
        repeats["ex"] = dict(worlds=0, decisions=0, fill_worlds=0)
    faults = dict.fromkeys(readout.SIDES, 0)
    exposure = dict.fromkeys(readout.SIDES, 0)
    first_affected = {}
    first_error = {}
    for index, (play, audit, entry) in enumerate(zip(row["plays"], row["exact_by_play"], stages, strict=True)):
        seat, _, position, _, cards, *_ = audit
        if (not isinstance(play, list) or len(play) != 5 or not readout._timing(play[4])
                or not isinstance(entry, dict) or not isinstance(entry.get("belief"), list)):
            raise ValueError(f"{where} play {index}: missing or malformed timing or belief evidence")
        side, status, _, belief, seconds = play
        summary = stats[side]
        if position > 0:
            summary["seconds"]["follow"].append(seconds)
        summary["fallbacks"]["play"] += status == "fallback"
        summary["fallbacks"]["belief"] += belief == 1
        reasons = s167_readout._play_reasons(where, index, [*play, *entry["belief"], seat, cards], side,
                                           fallbacks[side], repeats, faults, exposure,
                                           faithful_exploiter=faithful_exploiter)
        if reasons:
            raise ValueError(reasons[0])
        if faults[side] or any(fallbacks[side].values()):
            first_affected.setdefault(side, index)
            _, _, belief_error, *_ = entry["belief"]
            if belief_error is not None and side not in first_error:
                error_class = (belief_error if isinstance(belief_error, str)
                               and re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]{0,63}", belief_error) else "redacted")
                first_error[side] = index, error_class
        _exact_stages(summary, entry, audit)
    if any(faults.values()) or any(any(counts.values()) for counts in fallbacks.values()) or not all(exposure.values()):
        failures = []
        for side in readout.SIDES:
            if side not in first_affected and exposure[side]:
                continue
            counts = dict(model_faults=faults[side], witnessed_draws=exposure[side])
            side_fallbacks = fallbacks[side] | {key: stats[side]["fallbacks"][key] for key in ("play", "belief")}
            counts.update({f"fallback_{key}": count for key, count in side_fallbacks.items() if count})
            if side in first_affected:
                counts["first_affected_play"] = first_affected[side]
            if side in first_error:
                counts["first_error_play"], counts["error_class"] = first_error[side]
            failures.append(f"{side} " + ", ".join(f"{key}={value}" for key, value in counts.items()))
        raise ValueError(f"{where}: belief draw faults or missing exposure on a side ({' | '.join(failures)})")
    if not faithful_exploiter:
        for side in readout.SIDES:
            stats[side]["belief_sampling"] = dict(model_faults=faults[side], witnessed_draws=exposure[side],
                                                  **repeats[side])
    return stats
