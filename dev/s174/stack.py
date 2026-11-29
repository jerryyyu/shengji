"""Rehearse the exact-follow stack through the mirrored duel on a disjoint fixture."""
import argparse
import json
from pathlib import Path

from dev.s158screen import pairs
from shengji.eval.served_config import env_diff, registry_name


NINE_FLAG = "SHENGJI_PV_EXACT_FOLLOW_FOURTH_NINE"
FIXTURE = 625091995


def stack_sides(directories):
    control, eight = pairs.sides(tuple(directories))
    env = dict(eight.env, **{NINE_FLAG: "1"})
    env["SHENGJI_BOT"] = registry_name(env)
    if ("-xf8any-xf9fourth-" not in env["SHENGJI_BOT"]
            or env_diff(env, control.env) != sorted([pairs.FLAG, NINE_FLAG, "SHENGJI_BOT"])):
        raise ValueError("unexpected exact-follow stack")
    return control, pairs.mirrored.Side(env)


def rehearse(directories):
    control, arm = stack_sides(directories)
    mirrors = pairs.play_pair(FIXTURE, FIXTURE, control, arm, fourth_nine=True)
    slot = dict(schema="s174-stack-fixture-v1", arm="xf8any-xf9fourth", kind="screen",
                seed=FIXTURE, status="complete", names={"defender": control.name, "ex": arm.name},
                mirrors=mirrors)
    validity, rows = pairs.mirror_reader.validate_mirrors(
        {FIXTURE: slot}, arm=slot["arm"], kind=slot["kind"], seed0=FIXTURE, deals=1,
        names={"def": control.name, "ex": arm.name}, sites=(), suffix=None)
    if rows is None:
        raise ValueError(f"invalid stack mirror: {validity}")
    attempts = {8: 0, 9: 0}
    for mirror in mirrors:
        pairs._validate_treatment(mirror, FIXTURE, FIXTURE, fourth_nine=True)
        for entry in mirror["exact_by_play"]:
            if entry[-1] is not None:
                attempts[entry[3]] += 1
    if not all(attempts.values()):
        raise ValueError("fixture missed an exact-follow stage")
    return dict(mirrors=len(mirrors), plays=sum(len(m["plays"]) for m in mirrors), attempts=attempts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package-dir", type=Path, action="append", required=True)
    print(json.dumps(rehearse(parser.parse_args().package_dir)))
