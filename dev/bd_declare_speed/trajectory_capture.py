"""Opt-in W64 supervision for served-policy trajectory generation."""

from copy import deepcopy
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from .declare_duel import _bd64_baseline
from .distill_teacher import teacher_row
from .scale_teacher import MODEL_SHA


@lru_cache(maxsize=2)
def load_teacher_side(pair, pair_sha, models):
    pair_path = Path(pair)
    if sha256(pair_path.read_bytes()).hexdigest() != pair_sha:
        raise ValueError("trajectory declare teacher pair digest differs")
    side = _bd64_baseline([Path(models)], pair_path)
    if side.make(0).unified_value_model.package_sha256 != MODEL_SHA:
        raise ValueError("trajectory declare teacher requires the pinned RT5 A model")
    return side


def teacher_config(pair, pair_sha, models):
    paths = dict(pair=str(Path(pair).resolve()), pair_sha=pair_sha, models=str(Path(models).resolve()))
    load_teacher_side(**paths)
    return dict(**paths, model_sha=MODEL_SHA)


def teacher_bots(config, seeds):
    paths = {key: config[key] for key in ("pair", "pair_sha", "models")}
    return [load_teacher_side(**paths).make(seed) for seed in seeds]


def capture_row(bot, rnd, seat, final, model_sha):
    if not bot.declare_gate(rnd, seat, final)[1]:
        return None
    return teacher_row(bot, deepcopy(rnd), seat, final, model_sha=model_sha)
