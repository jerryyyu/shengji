"""S170 analysis of one sealed reservation: validity first, then (duel only) the predeclared bar.

Validity, on every side and every row, before any outcome is computed:
  completion   every reserved seed is a complete slot of this arm and kind, mirrors 0 and 1, the
               terminal's side names (the exploiter's ends with the arm's suffix);
  site evidence  every bury and every admitted declaration carries a receipt, and
               `site_evidence.validate(receipt, stage, enabled)` passes with ``enabled`` from the arm
               and the seat's team; a projection fault, a fallback or an incomplete receipt fails;
  validity.py  `arm_fault_ceilings` (the same zero ceilings on both sides), `worlds_delivered`
               (64 play worlds), `completion_shape` (the arm's declaration budget), `outcome_consistency`.
The S170 fallback count (exploiter bury ``fallback_reason`` set, declaration ``evaluated`` False,
``unified_value.error`` set) is reported per arm; any one fails the arm.

Bar (duel): PASS iff paired mean >= +0.01 levels/round, one-sided LB80 > 0 (paired bootstrap over
deals, 10,000 reps), exploiter bury p99 <= 3 s and 0 fallbacks; otherwise FAIL.  A pilot gets
validity only.
"""
import math

import numpy as np

import arms
import site_evidence
from duel import round_plan
from scripts.expert_labels import validity as va

PLAY_WORLDS = 64
DECLARE_WORLDS = 64
REPS = 10_000
BAR_MEAN = 0.01
BAR_LB80 = 0.0
BAR_BURY_P99 = 3.0
#: the two-stage screen bar (kind ``screen``): mean >= +0.005 levels/round and one-sided LB80 > 0, every validity guard
SCREEN_BAR_MEAN = 0.005
SCREEN_BAR_LB80 = 0.0
#: the confirmation bar (kind ``confirmation``): mean >= +0.005 levels/round and the two-sided 95% bootstrap lower bound > 0
CONFIRM_BAR_MEAN = 0.005
CONFIRM_BAR_LB95 = 0.0
SIDES = ("ex", "def")
CEILINGS = dict(play_fallback=0, belief_fallback=0, bury_fallback=0, declare_abandon=0)
ROW_FIELDS = va.CORE_OUTCOME_FIELDS + ("kitty_points", "last_trick_winner", "ex_team", "ex_levels",
                                       "ex_attacker_points_signed", "ex_role")


def _bootstrap_means(a: np.ndarray, reps: int) -> np.ndarray:
    # Bound both the index and gathered-value matrices without restarting the draw stream.
    rng = np.random.default_rng(1)
    means = np.empty(reps, dtype=float)
    for start in range(0, reps, 128):
        block = means[start:start + 128]
        block[:] = a[rng.integers(0, len(a), size=(len(block), len(a)))].mean(axis=1)
    return means


def boot(values, reps=REPS, *, ci80=False, lb95_one_sided: bool = False):
    a = np.asarray(values, float)
    means = _bootstrap_means(a, reps)
    result = dict(n=len(a), mean=float(a.mean()), sd=float(a.std(ddof=1)) if len(a) > 1 else None,
                ci95=[float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))],
                lb80=float(np.percentile(means, 20.0)))
    if ci80:
        result["ci80"] = [float(np.percentile(means, q)) for q in (10, 90)]
    if lb95_one_sided:
        result["lb95_one_sided"] = float(np.percentile(means, 5.0))
    return result


def latency(values):
    if not values:
        return None
    a = np.asarray(values, float)
    return dict(n=len(a), median=float(np.median(a)), p90=float(np.percentile(a, 90)),
                p99=float(np.percentile(a, 99)), max=float(a.max()))


def _site_reasons(where, stage, receipt, enabled, *, unified_model=site_evidence.RT4):
    if not isinstance(receipt, dict):
        return [f"{where}: no {stage} receipt"]
    if "fault" in receipt:
        return [f"{where}: {stage} receipt fault {receipt['fault']!r}"]
    try:
        site_evidence.validate(receipt, stage, enabled, unified_model=unified_model)
    except (ValueError, KeyError, TypeError) as exc:
        return [f"{where}: {stage} receipt invalid ({exc})"]
    return []


def _seat(x):
    """An exact integer seat 0..3 (False and 0.0 are not seat 0)."""
    return type(x) is int and 0 <= x <= 3


def _timing(x):
    """A finite, nonnegative int or float number of seconds (a bool is not a number here)."""
    return type(x) in (int, float) and math.isfinite(x) and x >= 0


def _declare_accounting(w, m):
    """The declare-call log against the emitted declarations, before any declaration is scored: the log
    is every dealt card's call (HAND_SIZE per seat 0-3) then one final call per seat; each logged
    admission has exactly one declaration at its call index, seat and finality, and none other exists."""
    calls, declares = m.get("declare_calls"), m.get("declares")
    if not isinstance(calls, list) or not isinstance(declares, list):
        return [f"{w}: the declare-call log or the declarations are missing or not lists"]
    for i, c in enumerate(calls):
        if (not isinstance(c, list) or len(c) != 4 or type(c[0]) is not int or c[0] != i or not _seat(c[1])
                or type(c[2]) is not bool or type(c[3]) is not bool):
            return [f"{w}: declare call {i} is malformed: {c!r:.60}"]
    dealt = [c for c in calls if not c[2]]
    finals = [c for c in calls if c[2]]
    if (len(dealt) != 4 * va.HAND_SIZE or any(sum(c[1] == s for c in dealt) != va.HAND_SIZE for s in range(4))
            or sorted(c[1] for c in finals) != [0, 1, 2, 3] or calls[len(dealt):] != finals):
        return [f"{w}: the declare-call log is not {va.HAND_SIZE} dealt calls per seat then one final per seat"]
    admitted = {c[0]: c for c in calls if c[3]}
    seen = []
    for i, d in enumerate(declares):
        if not isinstance(d, dict) or type(d.get("call")) is not int:
            return [f"{w} declare {i}: malformed declaration entry"]
        if not _timing(d.get("seconds")):
            return [f"{w} declare {i}: seconds {d.get('seconds')!r} is not a finite nonnegative number"]
        c = admitted.get(d["call"])
        if c is None:
            return [f"{w} declare {i}: call {d['call']} was not admitted by the gate"]
        if not _seat(d.get("seat")) or d["seat"] != c[1] or d.get("final") is not c[2]:
            return [f"{w} declare {i}: seat or finality differs from call {d['call']}"]
        seen.append(d["call"])
    if seen != sorted(admitted):
        return [f"{w}: admitted calls {sorted(set(admitted) - set(seen))[:5]} have no declaration "
                f"(or a declaration repeats)"]
    return []


def validate(slots, *, arm, kind, deals, names):
    """``(validity result, per-deal rows)``; rows are None unless VALID."""
    seed0, _ = arms.reservation(arm, kind)
    expected = arms.expected_names(arm)
    if names != expected:
        result = dict(verdict="DEV_INVALID", n_reasons=1, guards=[], counts={}, sites=sorted(arms.enabled_sites(arm)),
                      fallbacks=dict(bury=0, declare=0, unified_error=0),
                      reasons=[f"names: {names!r:.200} are not release 55 as served and its {arm} exploiter"])
        return result, None
    suffix = None if arm == arms.BD16_ARM else arms.ARMS[arm][1]
    return validate_mirrors(slots, arm=arm, kind=kind, seed0=seed0, deals=deals, names=names,
                            sites=arms.enabled_sites(arm), suffix=suffix, play_cap=arms.play_cap(kind))


_UNCHECKED = object()


def validate_mirrors(slots, *, arm, kind, seed0, deals, names, sites, suffix, play_cap=_UNCHECKED,
                     cohort_counts=None, unified_model=site_evidence.RT4, cohort_allows_fallbacks=False,
                     unified_bury_sides=("ex",)):
    """Check the common paired-deal format before any experiment-specific outcome.  ``play_cap``: every
    mirror must carry exactly this cap (None: uncapped) and a play wall within it; left out, rows are not
    checked for a cap."""
    reasons, fallbacks = [], dict(bury=0, declare=0, unified_error=0)
    counts = {s: dict(decisions=0, play_fallback=0, search=0, belief_fallback=0, buries=0, bury_fallback=0,
                      declares=0, declare_abandon=0) for s in SIDES}
    world_records, declare_records, rows = [], [], []
    first_belief_fallback = {}
    declaration_budget = arms.declare_worlds(arm)
    if suffix is not None and names["ex"] != names["def"] + suffix:
        reasons.append(f"names: exploiter {names['ex'][-40:]!r} is not the defender + {suffix!r}")
    if set(slots) != set(range(seed0, seed0 + deals)):
        reasons.append(f"completion: slots {len(slots)} are not the {deals} reserved seeds from {seed0}")
    for seed in sorted(slots):
        rec = slots[seed]
        where = f"seed {seed}"
        if not isinstance(rec, dict) or rec.get("status") != "complete" or rec.get("seed") != seed \
                or rec.get("arm") != arm or rec.get("kind") != kind:
            reasons.append(f"{where}: not a complete {arm} {kind} slot")
            continue
        if rec.get("names") != dict(ex=names["ex"], defender=names["def"]):
            reasons.append(f"{where}: side names differ from the terminal's")
        mirrors = rec.get("mirrors")
        if not isinstance(mirrors, list) or [m.get("mirror") for m in mirrors] != [0, 1]:
            reasons.append(f"{where}: mirrors are not 0 and 1")
            continue
        for m in mirrors:
            w = f"{where} m{m['mirror']}"
            if arm == arms.BD16_ARM:
                expected_kind, rank, banker = round_plan(seed - seed0)
                if ((m.get("round_kind"), m.get("trump_rank"), m.get("planned_banker"))
                        != (expected_kind, rank, banker)
                        or (banker is not None and m.get("banker") != banker)):
                    reasons.append(f"{w}: round differs from the paired seed plan")
            if play_cap is not _UNCHECKED and (
                    "play_cap" not in m or m["play_cap"] != play_cap or type(m["play_cap"]) is not type(play_cap)
                    or not _timing(m.get("play_wall")) or (play_cap is not None and m["play_wall"] > play_cap)):
                reasons.append(f"{w}: play cap {m.get('play_cap')!r} / wall {m.get('play_wall')!r} "
                               f"is not this kind's ({play_cap!r})")
            if m.get("ex_team") != m["mirror"] or m.get("names") != dict(ex=names["ex"], **{"def": names["def"]}):
                reasons.append(f"{w}: seats or bot names differ from the plan")
            rows.append((w, m))
            configured = m.get("declare_worlds")
            for side, expected_worlds in declaration_budget.items():
                worlds = configured.get(side) if isinstance(configured, dict) else None
                if worlds != expected_worlds or (arm == arms.BD16_ARM and type(worlds) is not int):
                    reasons.append(f"{w}: {side} declares over {worlds!r} worlds, configured {expected_worlds}")
            bury = m.get("bury") or {}
            if "declaration" not in m or not isinstance(bury.get("buried"), list):
                reasons.append(f"{w}: the declaration or the buried cards are not recorded")
            side = bury.get("side")
            if not _seat(bury.get("seat")) or not _seat(m.get("banker")) or type(m.get("ex_team")) is not int \
                    or side not in SIDES or side != ("ex" if bury["seat"] % 2 == m["ex_team"] else "def") \
                    or bury["seat"] != m["banker"]:
                reasons.append(f"{w}: the bury record is not the banker's")
            elif not _timing(bury.get("seconds")):
                reasons.append(f"{w}: bury seconds {bury.get('seconds')!r} is not a finite nonnegative number")
            else:
                counts[side]["buries"] += 1
                if bury.get("fallback_reason") is not None:
                    counts[side]["bury_fallback"] += 1
                    fallbacks["bury"] += side == "ex"
                receipt = bury.get("receipt")
                if side in unified_bury_sides and isinstance(receipt, dict) and (receipt.get("value") or {}).get("error"):
                    fallbacks["unified_error"] += 1
                bury_model = unified_model[side] if isinstance(unified_model, dict) else unified_model
                reasons += _site_reasons(f"{w} bury", "bury", receipt, side in unified_bury_sides and "bury" in sites,
                                         unified_model=bury_model)
            decl_reasons = _declare_accounting(w, m)
            if decl_reasons:
                reasons += decl_reasons
                continue
            for i, d in enumerate(m["declares"]):
                side = d.get("side")
                if side not in SIDES or side != ("ex" if d.get("seat", -1) % 2 == m["ex_team"] else "def"):
                    reasons.append(f"{w} declare {i}: side does not match the seat")
                    continue
                counts[side]["declares"] += 1
                if arm == arms.BD16_ARM and ("fallback_reason" not in d or d["fallback_reason"] is not None):
                    reasons.append(f"{w} declare {i}: missing or failed declaration completion")
                if d.get("evaluated") is not True:
                    counts[side]["declare_abandon"] += 1
                    fallbacks["declare"] += side == "ex"
                receipt = d.get("receipt")
                if side == "ex" and isinstance(receipt, dict) and (receipt.get("value") or {}).get("error"):
                    fallbacks["unified_error"] += 1
                declare_records.append(dict(arm=side, where=f"{w} declare {i}", evaluated=d.get("evaluated"),
                                            worlds=d.get("worlds"), completed=d.get("completed")))
                recorded_abandon = (
                    cohort_allows_fallbacks and d.get("evaluated") is False
                    and isinstance(d.get("fallback_reason"), str) and bool(d["fallback_reason"])
                    and receipt == dict(stage="declare", fault="ValueError: incomplete declaration",
                                        fallback=d["fallback_reason"], evaluated=False)
                )
                if not recorded_abandon:
                    reasons += _site_reasons(f"{w} declare {i}", "declare", receipt, side == "ex" and "declare" in sites,
                                             unified_model=unified_model)
            for j, p in enumerate(m.get("plays") or []):
                side, status, worlds, belief = p[0], p[1], p[2], p[3]
                if side not in SIDES:
                    reasons.append(f"{w} play {j}: unknown side")
                    continue
                counts[side]["decisions"] += 1
                world_records.append((f"{w} play {j}", side, status, worlds))
                if status == "fallback":
                    counts[side]["play_fallback"] += 1
                else:
                    counts[side]["search"] += 1
                    if type(belief) is not int or belief not in (0, 1):
                        reasons.append(f"{w} play {j}: belief fallback {belief!r} is not 0 or 1")
                    else:
                        counts[side]["belief_fallback"] += belief
                        if belief and side not in first_belief_fallback:
                            first_belief_fallback[side] = dict(seed=seed, mirror=m["mirror"], play=j)
            if not m.get("plays"):
                reasons.append(f"{w}: no play decisions")
    checks = [
        va.worlds_delivered(world_records, {s: PLAY_WORLDS for s in SIDES}),
        va.completion_shape(declare_records, expected_worlds_by_arm=declaration_budget),
        va.outcome_consistency(rows, require=ROW_FIELDS),
    ]
    if cohort_counts is None:
        checks.insert(0, va.arm_fault_ceilings(counts, CEILINGS, arms=SIDES))
    else:
        # Some deals admit no declaration on one side. Pool denominators
        # across the reservation before applying the symmetric ceilings.
        for side in SIDES:
            cohort_counts[side].update(counts[side])
    combined = va.combine(checks)
    if fallbacks["unified_error"] or (not cohort_allows_fallbacks and any(fallbacks.values())):
        reasons.append(f"S170 fallbacks on the exploiter side: {fallbacks}")
    shown = reasons[:30] + ([f"... and {len(reasons) - 30} more"] if len(reasons) > 30 else [])
    verdict = va.VALID if combined["verdict"] == va.VALID and not reasons else "DEV_INVALID"
    result = dict(verdict=verdict, reasons=shown + combined["reasons"], n_reasons=len(reasons),
                  guards=[dict(check=c["check"], verdict=c["verdict"], detail=c["detail"]) for c in checks],
                  counts=counts, fallbacks=fallbacks, sites=sorted(sites))
    if verdict != va.VALID and first_belief_fallback:
        result["first_belief_fallback"] = first_belief_fallback
    return result, (rows if verdict == va.VALID else None)


def describe(slots):
    lat = {f"{s}_{stage}": [] for s in SIDES for stage in ("bury", "declare")}
    forwards = {"bury": [], "declare": []}
    same_bury, changed_bury, changed_decl = 0, 0, 0
    for rec in slots.values():
        m0, m1 = rec["mirrors"]
        for m in (m0, m1):
            lat[f"{m['bury']['side']}_bury"].append(m["bury"]["seconds"])
            if m["bury"]["side"] == "ex" and (m["bury"]["receipt"].get("value") or {}).get("trunk_forwards"):
                forwards["bury"].append(m["bury"]["receipt"]["value"]["trunk_forwards"])
            for d in m["declares"]:
                lat[f"{d['side']}_declare"].append(d["seconds"])
                if d["side"] == "ex" and (d["receipt"].get("value") or {}).get("trunk_forwards"):
                    forwards["declare"].append(d["receipt"]["value"]["trunk_forwards"])
        if m0["round_kind"] == "fixed_banker" and m0["banker"] == m1["banker"]:
            same_bury += 1
            changed_bury += m0["bury"]["buried"] != m1["bury"]["buried"]
        changed_decl += m0["declaration"] != m1["declaration"]
    return dict(latency={k: latency(v) for k, v in lat.items()},
                trunk_forwards={k: latency(v) for k, v in forwards.items()},
                bury_change=dict(deals=same_bury, changed=changed_bury,
                                 rate=changed_bury / same_bury if same_bury else None),
                declaration_change=dict(deals=len(slots), changed=changed_decl,
                                        rate=changed_decl / len(slots) if slots else None))


def analyze(slots, *, arm, kind, deals, names, rehearsal):
    """``rehearsal`` (or any count short of the full reservation) never gets a strength verdict."""
    check, rows = validate(slots, arm=arm, kind=kind, deals=deals, names=names)
    out = dict(schema="s170-read-v1", arm=arm, kind=kind, deals=deals, names=names, rehearsal=bool(rehearsal),
               validity=check)
    if rows is None:
        out["verdict"] = check["verdict"]
        return out
    out["descriptive"] = describe(slots)
    if arm == arms.BD16_ARM and kind == "capacity":
        out["verdict"] = "REHEARSAL_VALID"
        return out
    if not arms.full_verdict_kind(kind):
        out["verdict"] = "PILOT_VALID"
        return out
    reserved = arms.reservation(arm, kind)[1]
    if rehearsal or deals != reserved or len(slots) != reserved:
        out["verdict"] = "REHEARSAL_VALID"
        return out
    seeds = sorted(slots)
    levels = boot([(slots[s]["mirrors"][0]["ex_levels"] + slots[s]["mirrors"][1]["ex_levels"]) / 2 for s in seeds])
    pts = boot([(slots[s]["mirrors"][0]["ex_attacker_points_signed"]
                 + slots[s]["mirrors"][1]["ex_attacker_points_signed"]) / 2 for s in seeds])
    bury_p99 = out["descriptive"]["latency"]["ex_bury"]["p99"]
    n_fallbacks = sum(check["fallbacks"].values())
    if kind == "confirmation":
        passed = levels["mean"] >= CONFIRM_BAR_MEAN and levels["ci95"][0] > CONFIRM_BAR_LB95 and n_fallbacks == 0
        out.update(outcome=dict(levels=levels, points=pts),
                   bar=dict(mean=CONFIRM_BAR_MEAN, lb95_two_sided=CONFIRM_BAR_LB95, fallbacks=0,
                            n_fallbacks=n_fallbacks, play_cap_seconds=arms.play_cap(kind), ex_bury_p99=bury_p99),
                   verdict="PASS" if passed else "FAIL")
        return out
    if kind == "screen":
        passed = levels["mean"] >= SCREEN_BAR_MEAN and levels["lb80"] > SCREEN_BAR_LB80 and n_fallbacks == 0
        out.update(outcome=dict(levels=levels, points=pts),
                   bar=dict(mean=SCREEN_BAR_MEAN, lb80=SCREEN_BAR_LB80, fallbacks=0, n_fallbacks=n_fallbacks,
                            play_cap_seconds=arms.play_cap(kind), ex_bury_p99=bury_p99),
                   verdict="PASS" if passed else "FAIL")
        return out
    passed = (levels["mean"] >= BAR_MEAN and levels["lb80"] > BAR_LB80 and bury_p99 <= BAR_BURY_P99
              and n_fallbacks == 0)
    out.update(outcome=dict(levels=levels, points=pts), bar=dict(mean=BAR_MEAN, lb80=BAR_LB80,
               bury_p99_seconds=BAR_BURY_P99, fallbacks=0, ex_bury_p99=bury_p99, n_fallbacks=n_fallbacks),
               verdict="PASS" if passed else "FAIL")
    return out
