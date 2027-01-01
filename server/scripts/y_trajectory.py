#!/usr/bin/env python3
"""Capture the deployed policy with its serving budgets."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tomllib

#: the served budgets this runner captures under (the served release's; trajectory.py's
#: SERVED_PLAY_BUDGET_SECONDS / SERVED_BURY_BUDGET_SECONDS, held equal by a test)
PLAY_SECONDS = 3
BURY_SECONDS = 3


def _fly_settings(fly: Path) -> dict[str, str]:
    """``fly``'s ``[env]`` with its release written out as settings, from the checkout ``fly`` is in, as
    `served_config.fly_env` gives them; importing shengji here would pick the engine too early."""
    env = tomllib.loads(fly.read_text())["env"]
    release = env.pop("SHENGJI_RELEASE", None)
    if release is None:
        return env
    manifest = json.loads((fly.parent / "server" / "releases" / f"r{release}.json").read_text())
    if str(manifest["release"]) != str(release):
        raise ValueError(f"r{release}.json holds release {manifest['release']}")
    if left := sorted(key for key in env if key.startswith(("SHENGJI_BOT", "SHENGJI_PV_", "SHENGJI_CWV_"))):
        raise ValueError(f"SHENGJI_RELEASE defines the whole bot; remove {', '.join(left)}")
    return {**manifest["env"], **env}


def recipe_environment(fly: Path, models: Path) -> dict[str, str]:
    env = _fly_settings(fly)
    selected = {k: str(v) for k, v in env.items()
                if k.startswith("SHENGJI_PV_")
                or k in ("SHENGJI_FAST", "SHENGJI_REQUIRE_VOIDS", "SHENGJI_BOT")}
    for key, value in list(selected.items()):
        if key.endswith("_CKPT"):
            if not value.startswith("/data/models/") or Path(value).name != value.removeprefix("/data/models/"):
                raise ValueError(f"unexpected model path for {key}")
            selected[key] = str(models.resolve() / Path(value).name)
    if selected.get("SHENGJI_PV_SERVING_BUDGET_SECONDS") != str(PLAY_SECONDS):
        raise ValueError(f"play budget must be {PLAY_SECONDS} seconds")
    if selected.get("SHENGJI_PV_BURY_SERVING_BUDGET_SECONDS") != str(BURY_SECONDS):
        raise ValueError(f"bury budget must be {BURY_SECONDS} seconds")
    if selected.get("SHENGJI_PV_WORLDS") != "64" or selected.get("SHENGJI_PV_CANDIDATES") != "8":
        raise ValueError("served capture requires W64/K8")
    if (selected.get("SHENGJI_PV_SINGLETON_CHALLENGER") != "1"
            or selected.get("SHENGJI_PV_LEAD_CONFIRM") != "0"):
        raise ValueError("served capture requires sc8 on and the lead confirmation off")
    return selected


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--fly", type=Path, required=True)
    parser.add_argument("--models", type=Path, required=True)
    parser.add_argument("--seed-registry", type=Path, required=True)
    parser.add_argument("--inspect", action="store_true")
    parser.add_argument("--declare-teacher-pair", nargs=3, metavar=("PAIR", "SHA256", "MODELS"))
    parser.add_argument("--cap", type=int, choices=[256], default=256)
    args, rest = parser.parse_known_args(argv)
    if any(a.split("=", 1)[0] in {
        "--policy", "--explore-rate", "--explore-k", "--round-mix",
        "--knob", "--widen", "--allow-seed-overlap", "--select-worlds",
        "--report-worlds", "--capture-full-legal-scores", "--capture-served-budget",
    } for a in rest):
        parser.error("policy, capture mode, sampling and exploration are fixed by this runner")
    selected = recipe_environment(args.fly, args.models)
    for key in list(os.environ):
        if key.startswith("SHENGJI_"):
            del os.environ[key]
    os.environ.update(selected)
    if not args.seed_registry.is_file():
        raise ValueError("an existing seed registry is required")
    os.environ["SHENGJI_SEED_WINDOWS"] = str(args.seed_registry.resolve())
    os.environ["SHENGJI_Y_CAPTURE_FLY_SHA256"] = hashlib.sha256(args.fly.read_bytes()).hexdigest()
    os.environ["SHENGJI_Y_CAPTURE_RUNNER_SHA256"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    for key in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS",
                "VECLIB_MAXIMUM_THREADS", "NUMEXPR_NUM_THREADS"):
        os.environ[key] = "1"
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from shengji.ai import registry
    expected = selected["SHENGJI_BOT"]
    if expected not in registry.REGISTRY:
        raise ValueError(f"fly served name drift: {expected}")
    name = expected
    bot = registry.make_bot(name, seed=0)
    if (bot.serving_budget_seconds != PLAY_SECONDS or bot.bury_serving_budget_seconds != BURY_SECONDS
            or bot.lead_confirm):
        raise ValueError("served bot lost serving budgets or runs the lead confirmation")
    receipt = {"baseline": expected, "candidate": name,
               "fly_sha256": os.environ["SHENGJI_Y_CAPTURE_FLY_SHA256"],
               "play_seconds": PLAY_SECONDS, "bury_seconds": BURY_SECONDS,
               "environment": {k: v for k, v in os.environ.items() if k.startswith("SHENGJI_")}}
    teacher = hooks = None
    if args.declare_teacher_pair:
        sys.path.insert(1, str(Path(__file__).resolve().parents[2]))
        from dev.bd_declare_speed import trajectory_capture

        teacher = trajectory_capture.teacher_config(*args.declare_teacher_pair)
        hooks = (trajectory_capture.teacher_bots, trajectory_capture.capture_row)
        if args.inspect:
            receipt["declare_teacher"] = teacher
    print(json.dumps(receipt, sort_keys=True), flush=True)
    if args.inspect:
        return 0
    from shengji.harvest.trajectory import main as generate
    return generate(rest + ["--cap", str(args.cap), "--policy", name, "--explore-rate", "0", "--explore-k", "0",
                            "--round-mix", "sampled", "--capture-served-budget"],
                    declare_teacher=teacher, teacher_hooks=hooks)


if __name__ == "__main__":
    raise SystemExit(main())
