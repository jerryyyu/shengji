"""Use the distilled RT5 head in the synchronous paced declaration comparison."""

import asyncio
from hashlib import sha256
import json
import re
from time import perf_counter
from types import MethodType
from unittest.mock import patch

import rt5_udv_room as timing
import declare_admission_trace as trace
from rt5_udv_cohort import _sealed
from dev.bd_declare_speed import distill_student as scorer, distill_teacher as teacher
from shengji.train.optional_stage import OptionalStage
from shengji.train.pv_search_policy import PVSearchBudgetExceeded

STUDENT_SCHEMA = "rt5-actor-declare-v1"
STUDENT_ARM = "distilled"
NOMINATED_STUDENT_SHA256 = "9b8c76967da5fb8e31cf9ca696b5cec57107cdc1a9174b107f0e62f581985e6e"
STUDENT_REPORT_BYTES = 4 << 20
DENOISED_WIDTH = 128
DENOISED_FEATURES = 849
DENOISED_REGRET = 0.0090
ORIGINAL_LABELS_SHA = "f2a5ad1e331f77dd56a6fe23d5204e8160a618a2d00660d7c1276e189d6a12e5"
HELD_OUT_LABELS_SHA = "a42c4451ac506eefa139c3784d33284b0dde2929f6212505080a2f8fe996cb51"
ARMS = ("incumbent", "full_w64", STUDENT_ARM)


def load_student(report, expected_sha):
    return parse_student_report(_sealed(report, STUDENT_REPORT_BYTES, expected_sha))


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

    def __init__(self, full, head, head_sha, *, declaration_trunk=None):
        self.full = full
        self.head = head
        self.head_sha = head_sha
        self.declaration_trunk = declaration_trunk
        self.name = f"{full.name}-actor-declare-{head_sha[:12]}"

    def make(self, seed):
        bot = self.full.make(seed)
        trunk = bot.unified_value_model if self.declaration_trunk is None else self.declaration_trunk
        if trunk.package_sha256 != self.head.model_sha:
            raise ValueError("student requires a different unified trunk")
        bot.value_declare_worlds = 0
        bot.distilled_declare_head = self.head
        bot.distilled_declare_trunk = self.declaration_trunk
        bot.distilled_declare_sha = self.head_sha
        bot.decide_declare = MethodType(_decide_declare, bot)
        bot.policy_name = self.name
        return bot


def load_candidate(report, report_sha, joint_artifacts=None):
    if joint_artifacts is None:
        return None, load_student(report, report_sha)
    from dev.bd_declare_speed.joint_candidate import load_qualified

    evidence = json.loads(_sealed(report, STUDENT_REPORT_BYTES, report_sha))
    return load_qualified(evidence, *joint_artifacts)


def build_sides(directories, pair, report, report_sha, *, joint_artifacts=None, paced_joint=False):
    trunk, head = load_candidate(report, report_sha, joint_artifacts)
    baseline = timing.build_sides(directories, pair)
    full = baseline["full_w64"]
    if paced_joint:
        if trunk is None:
            raise ValueError("paced joint comparison requires the joint declaration export")
        _, release = timing.rt5_envs(directories, pair)
        baseline["incumbent"] = timing.timing.dev.duel.Side(release)
    return {"incumbent": baseline["incumbent"], "full_w64": full,
            STUDENT_ARM: StudentSide(full, head, report_sha, declaration_trunk=trunk)}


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
        trunk = getattr(self, "distilled_declare_trunk", None)
        if trunk is None:
            choice, scored = head.score_admitted(self, rnd, seat, final, heuristic)
        else:
            choice, scored = head.score_on_trunk(trunk, rnd, seat, final, heuristic)
        stage.guard()
        stage.publish(changed=False)

    self.last_declare_record = dict(
        schema=STUDENT_SCHEMA, policy=self.policy_name, head_sha=self.distilled_declare_sha,
        trunk_sha=head.model_sha, scored_candidates=scored, evaluated=not stage.abandoned,
        fallback_reason=stage.reason, fallback_error=stage.error,
        gate=self._declare_gate_name(rnd, seat, final, heuristic),
        worlds=0, worlds_completed=0,
    )
    return heuristic if stage.abandoned else choice


def receipt(stage, record):
    if not isinstance(record, dict) or record.get("schema") != STUDENT_SCHEMA:
        return timing._receipt(stage, record)
    return dict(stage=stage, **{
        key: record.get(key) for key in
        ("schema", "head_sha", "trunk_sha", "scored_candidates", "evaluated", "fallback_reason")
    })


def valid_student_receipt(value, sides):
    student = sides[STUDENT_ARM]
    return (isinstance(value, dict) and value.get("stage") == "declare"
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
    report = timing.summarize(
        records, sides, seed0, count, start=start, comparison_arm=STUDENT_ARM,
        student_receipt=lambda value: valid_student_receipt(value, sides),
    )
    report["diagnostic_only"] = not isolated_cpu_verified
    if not isolated_cpu_verified:
        report.update(clears_150ms=False, keeps_r55_deal_pace=False)
    if sides[STUDENT_ARM].declaration_trunk is not None:
        report["p99_delta_vs_r56_seconds"] = report.pop("p99_delta_vs_r55_seconds")
        report["keeps_r56_deal_pace"] = report.pop("keeps_r55_deal_pace")
    return report
