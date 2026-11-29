"""Play and validate the frozen eight-card treatment against served R55."""
from functools import lru_cache
import json
import math
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

import numpy as np

import duel as mirrored
import readout as mirror_reader
from shengji import releases
from shengji.engine.round import HAND_SIZE, actual_play_after
from shengji.eval.served_config import env_diff, registry_name
from worker import publish


FIRST_SEED = 2719000000
DEALS = 3920
PLAY_CAP_SECONDS = 300
FLAG = "SHENGJI_PV_EXACT_FOLLOW_ANYTIME_EIGHT"
ARM = "xf8any"
KIND = "screen"
SCHEMA = "s158screen-seed-v1"


def arm_names():
    """Derive the expected names from the pinned release, before reading any slots."""
    name = releases.load(55)["bot_name"]
    # The Stage B override also changes the recipe digests in both policy names.
    treated = name.replace("-xf7-", "-xf7-xf8any-").replace("-reac0a771-", "-rfaeb124f-")
    treated = treated.replace("-e191a6461fa8-", "-c4e337ff2c0a-")
    if treated == name or "-xf8any-" not in treated:
        raise ValueError("unexpected served exact-follow rule")
    return {"def": name, "ex": treated}


@lru_cache
def sides(directories):
    manifest = releases.load(55)
    paths = {}
    for directory in directories:
        paths.update(releases.package_paths(manifest, Path(directory)))
    if set(paths) != set(manifest["packages"]):
        raise ValueError("missing release 55 packages")
    control = releases.local_env(manifest, paths)
    treated = dict(control, **{FLAG: "1"})
    treated["SHENGJI_BOT"] = registry_name(treated)
    names = arm_names()
    if ("SHENGJI_BOT" not in control or control["SHENGJI_BOT"] != names["def"]
            or treated["SHENGJI_BOT"] != names["ex"] or treated[FLAG] != "1"
            or env_diff(treated, control) != sorted([FLAG, "SHENGJI_BOT"])):
        raise ValueError("arm must differ only by the Stage B override")
    return mirrored.Side(control), mirrored.Side(treated)


class PlayCap:
    """Check the wall clock for the entire mirrored play phase."""

    def __init__(self, evidence):
        self.evidence = evidence
        self.previous_trick = None
        self.start = None
        self.elapsed = None

    def begin(self, rnd):
        self.previous_trick = rnd.last_trick
        if self.start is None:
            if rnd.history or rnd.trick.plays:
                raise ValueError("missed start of play")
            self.start = perf_counter()

    def committed(self, rnd, bots):
        mirrored_observe(rnd, bots)
        entry = self.evidence[-1]
        entry[4] = len(actual_play_after(rnd, entry[0], self.previous_trick))
        self.elapsed = perf_counter() - self.start
        if self.elapsed > PLAY_CAP_SECONDS:
            raise TimeoutError("mirror exceeded the 300-second play cap")


mirrored_observe = mirrored.observe_committed_play


class RecordedSide:
    def __init__(self, side, treated, evidence, clock, *, fourth_nine=False):
        self.side = side
        self.env = side.env
        self.treated = treated
        self.evidence = evidence
        self.clock = clock
        self.fourth_nine = fourth_nine

    def make(self, seed):
        bot = self.side.make(seed)
        if (bot.exact_follow_anytime_eight is not self.treated
                or bot.exact_follow_fourth_nine is not self.fourth_nine or bot.serving_budget_seconds != 3
                or not bot.exact_follow or bot.exact_follow_max_cards != 7
                or bot.exact_follow_solver != "compact-level"):
            raise ValueError("bot lacks the expected exact-follow configuration")
        decide = bot.decide_play

        def observed(rnd, seat):
            self.clock.begin(rnd)
            hand = max(map(len, rnd.hands))
            trick, position = len(rnd.history), len(rnd.trick.plays)
            cards = decide(rnd, seat)
            record = bot.last_decision_record or {}
            fields = record.get("admitted")
            attempt = record.get("exact_follow_attempted", False)
            expected_nine = self.fourth_nine and hand == 9 and position == 3 and len(fields or ()) > 1
            if bool(record.get("exact_follow_fourth_nine")) != expected_nine:
                raise ValueError("wrong fourth-seat nine-card treatment delivery")
            eight = None
            if "exact_follow_baseline_index" in record:
                selected = record["admitted_indices"].index(record["selected_index"])
                if sorted(cards) != sorted(fields[selected]) or sorted(cards) != sorted(record["played"]):
                    raise ValueError("eight-card selection differs from the committed move")
                eight = [record["exact_follow_baseline_index"], selected, record["exact_follow_applied"],
                         record["exact_follow_abandoned"], record.get("exact_follow_completed_count"),
                         record.get("exact_follow_skipped_count"), record["exact_follow_seconds"]]
            self.evidence.append([seat, trick, position, hand, None, len(fields or ()), attempt, eight])
            return cards

        bot.decide_play = observed
        return bot


def play_pair(seed, first_seed, control, treated, *, fourth_nine=False):
    mirrors = []
    for index in (0, 1):
        evidence = []
        cap = PlayCap(evidence)
        ordinary = RecordedSide(control, False, evidence, cap)
        exact = RecordedSide(treated, True, evidence, cap, fourth_nine=fourth_nine)
        with patch.object(mirrored, "observe_committed_play", cap.committed):
            row = mirrored.play_mirror(seed, first_seed, index, ordinary, exact)
        row.update(play_cap=PLAY_CAP_SECONDS, play_wall=cap.elapsed, exact_by_play=evidence)
        mirrors.append(row)
    return mirrors


def write_seed(seed, slots, directories, first_seed=FIRST_SEED):
    identity = dict(schema=SCHEMA, seed=seed, arm=ARM, kind=KIND)
    slot = Path(slots) / str(seed)
    slot.mkdir()
    try:
        control, treated = sides(directories)
        row = dict(identity, status="complete", names={"defender": control.name, "ex": treated.name},
                   mirrors=play_pair(seed, first_seed, control, treated))
        payload = json.dumps(row, allow_nan=False)
    except Exception as exc:
        publish(slot, json.dumps(dict(identity, status="fault", error=type(exc).__name__,
                                      detail=str(exc)[:500])))
        raise
    return seed, publish(slot, payload)


def _int(value, lo, hi):
    return type(value) is int and lo <= value <= hi


def _seconds(value, limit=math.inf):
    return type(value) in (int, float) and math.isfinite(value) and 0 <= value <= limit


def _validate_treatment(row, seed, first_seed, *, fourth_nine=False):
    if not _int(row["mirror"], 0, 1) or row["mirror"] != row["ex_team"]:
        raise ValueError("wrong mirrored partnership")
    expected = mirrored.round_plan(seed - first_seed)
    if (row["round_kind"], row["trump_rank"], row["planned_banker"]) != expected:
        raise ValueError("wrong round plan")
    if expected[2] is not None and row["banker"] != expected[2]:
        raise ValueError("fixed banker drifted")
    if (not _int(row["play_cap"], PLAY_CAP_SECONDS, PLAY_CAP_SECONDS)
            or not _seconds(row["play_wall"], PLAY_CAP_SECONDS)):
        raise ValueError("wrong play cap or over-budget mirror")
    audit, plays = row["exact_by_play"], row["plays"]
    if len(audit) != len(plays) or not audit or len(audit) % 4:
        raise ValueError("play and eight-card treatment coverage differ")
    attempts = []
    remaining = [HAND_SIZE] * 4
    for index, (entry, play) in enumerate(zip(audit, plays, strict=True)):
        seat, trick, position, hand, width, ballot, attempted, stage = entry
        if (not _int(seat, 0, 3) or not _int(trick, 0, HAND_SIZE - 1) or not _int(position, 0, 3)
                or (trick, position) != divmod(index, 4)
                or not _int(hand, 1, HAND_SIZE) or hand != max(remaining)
                or not _int(width, 1, remaining[seat]) or type(ballot) is not int or ballot < 1
                or type(attempted) is not bool or (position and seat != (audit[index - 1][0] + 1) % 4)):
            raise ValueError("malformed exact stage play identity")
        remaining[seat] -= width
        treated = seat % 2 == row["ex_team"]
        eligible = treated and ballot > 1 and (
            (hand == 8 and position > 0) or (fourth_nine and hand == 9 and position == 3))
        if play[0] != ("ex" if treated else "def") or (stage is not None) != eligible:
            raise ValueError("missing or misplaced eight-card treatment")
        if stage is None:
            if attempted and hand > 7:
                raise ValueError("legacy exact follow ran above its seven-card limit")
            continue
        baseline, selected, applied, reason, completed, skipped, seconds = stage
        if (attempted is not True or not _int(baseline, 0, ballot - 1)
                or not _int(selected, 0, ballot - 1) or applied is not (selected != baseline)
                or reason not in (None, "soft_budget", "hard_budget")
                or (reason is not None and applied) or not _seconds(seconds)):
            raise ValueError("malformed or faulted eight-card result")
        if reason == "hard_budget":
            if completed is not None or skipped is not None:
                raise ValueError("hard abandon published incomplete world counts")
        elif (not _int(completed, 0, 64) or not _int(skipped, 0, 64 - completed)
              or (reason is None) != (completed >= 12)):
            raise ValueError("eight-card result violates the completed-world minimum")
        attempts.append(stage)
    if any(remaining):
        raise ValueError("play evidence does not account for every card")
    return attempts


def summarize(slots, first_seed=FIRST_SEED, deals=DEALS, *, rehearsal=False):
    try:
        if any(type(seed) is not int or rec["schema"] != SCHEMA or type(rec["seed"]) is not int
               for seed, rec in slots.items()):
            raise ValueError("invalid slot schema or identity")
        validity, rows = mirror_reader.validate_mirrors(
            slots, arm=ARM, kind=KIND, seed0=first_seed, deals=deals,
            names=arm_names(), sites=(), suffix=None)
        if rows is None:
            return dict(verdict="INVALID", validity=validity)
        stages = []
        for seed, slot in slots.items():
            for row in slot["mirrors"]:
                stages.extend(_validate_treatment(row, seed, first_seed))
        if not stages:
            raise ValueError("no eight-card treatment delivered")
    except (KeyError, TypeError, ValueError, IndexError, AttributeError) as exc:
        return dict(verdict="INVALID", reason=str(exc))
    timings = sorted(stage[-1] for stage in stages)
    result = dict(validity=validity, verdict="REHEARSAL_VALID", exact=dict(
        attempts=len(stages), changed=sum(s[2] for s in stages),
        abandoned=sum(s[3] is not None for s in stages),
        stage_p99_seconds=timings[math.ceil(.99 * len(timings)) - 1]),
        max_play_seconds=max(row["play_wall"] for _, row in rows))
    if rehearsal or (first_seed, deals) != (FIRST_SEED, DEALS):
        return result
    values = np.array([sum(row["ex_levels"] for row in slots[seed]["mirrors"]) / 2
                       for seed in range(first_seed, first_seed + deals)])
    result.update(score(values))
    return result


def score(values):
    if values.shape != (DEALS,):
        raise ValueError("strength inference requires the full paired reservation")
    rng = np.random.default_rng(1)
    means = np.concatenate([values[rng.integers(DEALS, size=(100, DEALS))].mean(axis=1) for _ in range(100)])
    mean = float(values.mean())
    lb80 = float(np.percentile(means, 20.0))
    return dict(verdict="PASS" if mean >= .005 and lb80 > 0 else "FAIL",
                levels=dict(mean=mean, lb80=lb80, ci95=np.percentile(means, [2.5, 97.5]).tolist()))
