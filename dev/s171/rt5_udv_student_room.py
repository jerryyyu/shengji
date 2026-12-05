"""Use the distilled RT5 head in the synchronous paced declaration comparison."""

import asyncio
from dataclasses import dataclass
from functools import partial
from hashlib import sha256
import json
from pathlib import Path
import re
from time import perf_counter
from types import MethodType
from unittest.mock import patch

import rt5_udv_room as timing
import declare_admission_trace as trace
from rt5_udv_cohort import _sealed
from dev.bd_declare_speed import distill_student as scorer, distill_teacher as teacher, few_world
from dev.bd_declare_speed.rt5_pair import RT5_A_SHA256
from shengji import releases
from shengji.eval import served_config
from shengji.train.optional_stage import OptionalStage
from shengji.train.pv_search_policy import PVSearchBudgetExceeded

STUDENT_SCHEMA = "rt5-actor-declare-v1"
STUDENT_ARM = "distilled"
NOMINATED_STUDENT_SHA256 = "9b8c76967da5fb8e31cf9ca696b5cec57107cdc1a9174b107f0e62f581985e6e"
STUDENT_REPORT_BYTES = 16 << 20
DENOISED_WIDTH = 128
DENOISED_FEATURES = 849
DENOISED_REGRET = 0.0090
ORIGINAL_LABELS_SHA = "f2a5ad1e331f77dd56a6fe23d5204e8160a618a2d00660d7c1276e189d6a12e5"
HELD_OUT_LABELS_SHA = "a42c4451ac506eefa139c3784d33284b0dde2929f6212505080a2f8fe996cb51"
SCALE_TRAINING_WINDOW = "udv-teacher-scale-2942000000"
SCALE_PANEL_WINDOW = "udv-successor-panel-2941430000"
SCALE_PANEL_SHA = "cfc636eba907c2fa54eef632320a07f7cd0cf958160cd3ccad6ea2e3dfb57ed3"
FEW_WORLD_FEATURES = 1297
ARMS = ("incumbent", "full_w64", STUDENT_ARM)


@dataclass(frozen=True)
class FewWorldHead:
    head: scorer.DeclareHead
    worlds: int

    @property
    def model_sha(self):
        return self.head.model_sha

    def score_admitted(self, bot, rnd, seat, final, heuristic, *, check_budget):
        encode = partial(few_world.ballot_with_worlds, worlds=self.worlds, before_world=check_budget)
        return self.head.score_admitted(bot, rnd, seat, final, heuristic, feature_encoder=encode)


def _valid_scale_schedule(evidence):
    schedule = evidence.get("schedule")
    shards = evidence.get("train_shards")
    epochs = evidence.get("epochs")
    if (schedule not in ("pilot", "shard") or type(epochs) is not int
            or epochs != scorer.SCALE_SCHEDULE_EPOCHS[schedule]
            or type(shards) is not int or shards < 1):
        return False
    expected = epochs * (shards if schedule == "shard" else 1)
    steps = evidence.get("optimizer_steps")
    return (type(steps) is int and steps == expected
            and (evidence.get("shard_order_seed") == scorer.SCALE_SHARD_ORDER_SEED
                 if schedule == "shard" else "shard_order_seed" not in evidence))


def _scale_head(evidence):
    inputs = evidence.get("input_manifests")
    architecture = evidence.get("architecture")
    worlds = evidence.get("few_worlds", 0)
    if (evidence.get("training_window") != SCALE_TRAINING_WINDOW
            or evidence.get("panel_window") != SCALE_PANEL_WINDOW
            or evidence.get("model_sha") != RT5_A_SHA256["UNIFIED"]
            or evidence.get("invalid") != 0 or evidence.get("passed") is not True
            or evidence.get("variant") not in ("plain", "regret-aware")
            or not _valid_scale_schedule(evidence) or evidence.get("regret_ceiling") != DENOISED_REGRET
            or architecture not in ([128, 128], [256, 256])
            or not isinstance(inputs, dict) or set(inputs) != {"training", "panel"}
            or inputs["panel"] != SCALE_PANEL_SHA
            or not isinstance(inputs["training"], str) or not re.fullmatch(r"[a-f0-9]{64}", inputs["training"])
            or inputs["training"] == inputs["panel"]
            or evidence.get("reference_report_sha256") != NOMINATED_STUDENT_SHA256
            or type(worlds) is not int or worlds not in (0, *few_world.WORLD_COUNTS)
            or (worlds and evidence.get("world_feature_seed") != few_world.FEATURE_SEED)
            or (not worlds and "world_feature_seed" in evidence)):
        raise ValueError("scale report differs from the reviewed training, panel or feature recipe")
    head = scorer.DeclareHead.from_payload(evidence["head"])
    feature_count = FEW_WORLD_FEATURES if worlds else DENOISED_FEATURES
    width = architecture[0]
    if (head.model_sha != evidence["model_sha"] or head.center.size != feature_count
            or head.hidden_bias.size != width or head.second_bias is None or head.second_bias.size != width):
        raise ValueError("scale declaration weights differ from the reviewed architecture")
    return FewWorldHead(head, worlds) if worlds else head


def load_student(report, expected_sha):
    return parse_student_report(_sealed(report, STUDENT_REPORT_BYTES, expected_sha))


def incumbent_release(raw):
    return 56 if json.loads(raw).get("training_window") == SCALE_TRAINING_WINDOW else 55



def parse_student_report(raw):
    evidence = json.loads(raw)
    if not isinstance(evidence, dict):
        raise ValueError("invalid distilled report")
    denoised = any(key in evidence for key in ("architecture", "regret_ceiling", "input_manifests"))
    nominated = denoised and evidence.get("passed") is False and sha256(raw).hexdigest() == NOMINATED_STUDENT_SHA256
    regret_ceiling = DENOISED_REGRET if denoised else 0.005
    agreement_floor = 0 if denoised else 0.98
    agreement = evidence.get("agreement")
    regret = evidence.get("mean_positive_w64_regret")
    admitted = evidence.get("admitted")
    if ((evidence.get("passed") is not True and not nominated) or type(admitted) is not int or admitted < 256
            or type(agreement) not in (int, float) or not agreement_floor <= agreement <= 1
            or type(regret) not in (int, float) or not 0 <= regret < float("inf")
            or (not nominated and regret > regret_ceiling) or evidence.get("invalid", 0) != 0):
        raise ValueError("distilled pilot did not pass its held-out bar")
    if "training_window" in evidence:
        return _scale_head(evidence)
    if denoised:
        inputs = evidence.get("input_manifests")
        if (evidence.get("architecture") != [DENOISED_WIDTH, DENOISED_WIDTH]
                or evidence.get("regret_ceiling") != regret_ceiling
                or not isinstance(inputs, dict) or set(inputs) != {"original", "repeat", "panel"}
                or inputs["original"] != ORIGINAL_LABELS_SHA or inputs["panel"] != HELD_OUT_LABELS_SHA
                or not isinstance(inputs["repeat"], str) or not re.fullmatch("[0-9a-f]{64}", inputs["repeat"])
                or len(set(inputs.values())) != 3):
            raise ValueError("denoised report differs from the reviewed architecture or label manifests")
    head = scorer.DeclareHead.from_payload(evidence["head"])
    if head.model_sha != evidence.get("model_sha"):
        raise ValueError("distilled head and pilot trunk differ")
    if denoised:
        if (head.center.size != DENOISED_FEATURES or head.hidden_bias.size != DENOISED_WIDTH
                or head.second_bias is None
                or head.second_bias.size != DENOISED_WIDTH):
            raise ValueError("denoised weights differ from the reviewed architecture")
    elif head.second_bias is not None:
        raise ValueError("a second head layer requires the denoised report")
    return head


class StudentSide:
    """Use the full RT5 bot for every operation except gated declarations."""

    def __init__(self, full, head, head_sha, *, release=55):
        self.full = full
        self.head = head
        self.head_sha = head_sha
        self.incumbent_release = release
        self.declare_worlds = getattr(head, "worlds", 0)
        self.name = f"{full.name}-actor-declare-{head_sha[:12]}"

    def make(self, seed):
        bot = self.full.make(seed)
        if bot.unified_value_model.package_sha256 != self.head.model_sha:
            raise ValueError("student requires a different unified trunk")
        bot.value_declare_worlds = self.declare_worlds
        bot.distilled_declare_head = self.head
        bot.distilled_declare_sha = self.head_sha
        bot.decide_declare = MethodType(_decide_declare, bot)
        bot.policy_name = self.name
        return bot


def build_sides(directories, pair, report, report_sha):
    raw = _sealed(report, STUDENT_REPORT_BYTES, report_sha)
    head = parse_student_report(raw)
    release = incumbent_release(raw)
    if release == 55:
        baseline = timing.build_sides(directories, pair)
        incumbent, full = baseline["incumbent"], baseline["full_w64"]
    else:
        manifest = releases.load(release)
        pair = timing.validate_pair(pair)
        paths = {}
        for directory in directories:
            paths.update(releases.package_paths(manifest, directory))
        for name, package in manifest["packages"].items():
            for key in package["env_path"]:
                if key in pair:
                    path = Path(pair[key])
                    if not path.is_absolute() or path.is_symlink():
                        raise ValueError("expected a local pinned RT5 package")
                    paths[name] = path
        if paths.keys() != manifest["packages"].keys():
            raise ValueError("timing requires every served R56 package")
        incumbent_env = releases.local_env(manifest, paths)
        full_env = served_config.apply_overrides(incumbent_env, ("udv",))
        full_env["SHENGJI_BOT"] = served_config.registry_name(full_env)
        side = timing.timing.dev.duel.Side
        incumbent, full = side(incumbent_env), side(full_env)
    return {"incumbent": incumbent, "full_w64": full,
            STUDENT_ARM: StudentSide(full, head, report_sha, release=release)}


def _decide_declare(self, rnd, seat, final=False, *, check_budget=None):
    self.last_declare_record = None
    heuristic, admitted = self.declare_gate(rnd, seat, final)
    if not admitted:
        return heuristic

    started = perf_counter()

    def check():
        budget = self.serving_budget_seconds
        if budget is not None and perf_counter() - started >= budget:
            raise PVSearchBudgetExceeded("distilled declaration serving budget expired")
        if check_budget is not None:
            check_budget()

    head = self.distilled_declare_head
    stage = OptionalStage(self, (), hard_check=check, budget_errors=PVSearchBudgetExceeded,
                          abandon_on=Exception)
    choice, scored = heuristic, 0
    with stage:
        stage.guard()
        if isinstance(head, FewWorldHead):
            choice, scored = head.score_admitted(self, rnd, seat, final, heuristic, check_budget=stage.guard)
        else:
            choice, scored = head.score_admitted(self, rnd, seat, final, heuristic)
        stage.guard()
        stage.publish(changed=False)

    self.last_declare_record = dict(
        schema=STUDENT_SCHEMA, policy=self.policy_name, head_sha=self.distilled_declare_sha,
        trunk_sha=head.model_sha, scored_candidates=scored, evaluated=not stage.abandoned,
        fallback_reason=stage.reason, fallback_error=stage.error,
        gate=self._declare_gate_name(rnd, seat, final, heuristic),
        worlds=self.value_declare_worlds, worlds_completed=0 if stage.abandoned else self.value_declare_worlds,
    )
    return heuristic if stage.abandoned else choice


def receipt(stage, record):
    if not isinstance(record, dict) or record.get("schema") != STUDENT_SCHEMA:
        return timing._receipt(stage, record)
    value = dict(stage=stage, **{
        key: record.get(key) for key in
        ("schema", "head_sha", "trunk_sha", "scored_candidates", "evaluated", "fallback_reason")
    })
    if record.get("worlds"):
        value.update(worlds=record["worlds"], worlds_completed=record["worlds_completed"])
    return value


def valid_student_receipt(value, sides):
    student = sides[STUDENT_ARM]
    worlds = getattr(student.head, "worlds", 0)
    return (isinstance(value, dict) and value.get("stage") == "declare"
            and type(value.get("worlds", 0)) is int and value.get("worlds", 0) == worlds
            and type(value.get("worlds_completed", 0)) is int and value.get("worlds_completed", 0) == worlds
            and value.get("schema") == STUDENT_SCHEMA and value.get("head_sha") == student.head_sha
            and value.get("trunk_sha") == student.head.model_sha and value.get("evaluated") is True
            and value.get("fallback_reason") is None and type(value.get("scored_candidates")) is int
            and value["scored_candidates"] > 0)


async def collect(sides, seed0, count, scratch, hold, *, start=0):
    if set(sides) != set(ARMS) or count < 1 or start < 0:
        raise ValueError("expected the registered paired arms and a nonempty span")
    with patch.object(timing.timing.srv, "ASYNC_DEAL_DECLARES", False):
        for index in range(start, start + count):
            offset = index % len(ARMS)
            for arm in ARMS[offset:] + ARMS[:offset]:
                for mirror in (0, 1):
                    if hold.exists() or hold.is_symlink():
                        raise ValueError("HOLD before next timed room")
                    seed = seed0 + index
                    row = await asyncio.wait_for(timing.timing.timed_mirror(
                        seed, mirror, sides["incumbent"], sides[arm], scratch, seed0=seed0,
                        compare_choices=True, comparison_view=teacher.actor_view, receipt_for=receipt), timeout=45)
                    yield dict(seed=seed, arm=arm, row=row)


def summarize(records, sides, seed0, count, *, start=0, isolated_cpu_verified=False):
    release = sides[STUDENT_ARM].incumbent_release
    report = timing.summarize(
        records, sides, seed0, count, start=start, comparison_arm=STUDENT_ARM,
        incumbent_release=release,
        student_receipt=lambda value: valid_student_receipt(value, sides),
    )
    report["diagnostic_only"] = not isolated_cpu_verified
    if not isolated_cpu_verified:
        report.update(clears_150ms=False)
        report[f"keeps_r{release}_deal_pace"] = False
    return report
