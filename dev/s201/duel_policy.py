"""Construct comparable served policies from the S201 fit and its initial package."""
from pathlib import Path

from shengji.ai.unified_readout_numpy import load_unified_readout_numpy
from shengji.eval import served_config

from dev.s201.fit_exposure import read_fit_deals
from dev.s201.policy_recall import _check_frozen_pair

_UNIFIED_PATH = "SHENGJI_PV_UNIFIED_CKPT"
_UNIFIED_SHA = "SHENGJI_PV_UNIFIED_SHA256"


def paired_environments(baseline_env, candidate_path, candidate_sha):
    """Swap the unified package for the trial while retaining the same belief and recipe."""
    if not baseline_env.get(_UNIFIED_SHA) or not candidate_sha:
        raise ValueError("both unified packages must be pinned")
    baseline = load_unified_readout_numpy(baseline_env[_UNIFIED_PATH], baseline_env[_UNIFIED_SHA])
    candidate_path = Path(candidate_path).resolve()
    candidate = load_unified_readout_numpy(candidate_path, candidate_sha)
    recipe = candidate.metadata.get("s201_fit_recipe")
    if not isinstance(recipe, dict) or recipe.get("baseline_sha256") != baseline.package_sha256:
        raise ValueError("candidate was not fitted from the paired baseline")
    read_fit_deals(candidate.metadata)
    _check_frozen_pair(baseline, candidate)
    control = dict(baseline_env)
    control[_UNIFIED_PATH] = str(Path(control[_UNIFIED_PATH]).resolve())
    trial = dict(control)
    trial.update({_UNIFIED_PATH: str(candidate_path), _UNIFIED_SHA: candidate.package_sha256})
    for env in (control, trial):
        env["SHENGJI_BOT"] = served_config.registry_name(env)
    if trial["SHENGJI_BOT"] == control["SHENGJI_BOT"]:
        raise ValueError("paired packages must register distinct policy names")
    return control, trial
