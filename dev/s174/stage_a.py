"""Read a complete Stage A reservation or describe a disjoint engineering fixture."""
import math

from dev.s158b import readout as shared
from shengji import releases

FIRST_SEED = 2722000000
DEALS = 240
SCHEMA = "s174-fourth-seat-v1"


def analyze(slots, *, first_seed=FIRST_SEED, deals=DEALS, fixture=False, arm_name=None):
    if arm_name is not None and arm_name != releases.load(55)["bot_name"]:
        raise ValueError("expected R55")
    if not fixture and (first_seed, deals) != (FIRST_SEED, DEALS):
        raise ValueError("strength gate requires the full Stage A reservation")
    try:
        rows = shared._validate(slots, releases.load(55)["bot_name"], first_seed=first_seed, deals=deals,
                                schema=SCHEMA, max_censor_percent=0)
        if any(slot["fixture"] is not fixture for slot in slots.values()):
            raise ValueError("wrong fixture marker")
        if any(row["hand_cards"] != 9 or row["prior_plays"] != 3 for _, row in rows):
            raise ValueError("unexpected follow root")
    except (KeyError, TypeError, ValueError) as exc:
        return dict(verdict="INVALID", reason=str(exc))
    regret = {}
    for name, candidate, comparator in (("served", "arm", "served"), ("full", "arm", "full"),
                                        ("full_vs_served", "full", "served")):
        groups = {}
        for seed, row in rows:
            points = row["pi_attacker_points"]
            loss = points[row[comparator]] - points[row[candidate]]
            total = groups.setdefault(seed, [0, 0])
            total[0] += loss if row["attacker"] else -loss
            total[1] += 1
        regret[name] = shared._interval(groups)
    n = len(rows)
    abandoned = sum(row["abandoned"] is not None for _, row in rows)
    times = sorted(row["stage_seconds"] for _, row in rows)
    passed = (100 * abandoned <= 2 * n and regret["full"]["upper95"] <= .05
              and regret["served"]["upper95"] < 0)
    return dict(verdict="FIXTURE" if fixture else ("PASS" if passed else "FAIL"),
                deals=deals, eligible=n, eligible_deals=len(groups), changed=sum(r["arm"] != r["served"] for _, r in rows),
                abandoned=abandoned, stage_p99_seconds=times[math.ceil(.99 * n)-1], regret=regret)
