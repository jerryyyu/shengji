"""S167 analysis of one sealed reservation: validity first, then (duel only) the predeclared bar.

Validity, on every side and every row, before any outcome is computed (S170's checks, `dev/s170/readout.py`,
with the S167 names and play evidence):
  completion   every reserved seed is a complete slot of this arm and kind, mirrors 0 and 1, the
               terminal's side names (the defender release 55 as served, the exploiter `s167_arms.EXPLOITER_NAME`);
  site evidence  every bury and admitted declaration carries a receipt that `site_evidence.validate(receipt,
               stage, enabled=False)` passes on both sides (the served value package, no unified scoring);
  play evidence  every search decision carries a 0/1 ``belief_fallback_any`` and integer history counts; on the
               exploiter side the drawn proposal is `s167_arms.FAITHFUL_PROPOSAL`, ``history_resampled_worlds``
               and ``history_valid_worlds`` are recorded; on the defender side no proposal ID and no
               history-valid fields are recorded (the served draw);
  validity.py  `arm_fault_ceilings` (the same zero ceilings on both sides), `worlds_delivered`
               (64 play worlds), `completion_shape` (64 declaration worlds), `outcome_consistency`.
The S167 fallback count, exploiter side only, any one of which fails the arm: a play fallback (the heuristic anchor
``pv-search-fallback-v1``, an incomplete search, a serving-budget fallback), ``belief_fallback_any`` 1, a
``belief_error``, a search decision whose proposal is not the faithful ID, ``history_unchecked_worlds_all_draws``
> 0, a bury ``fallback_reason``, a bury belief fallback or error, a declaration not evaluated.
Repeated worlds (``history_resampled_worlds``) are reported per side, not gated.

Bar (duel): PASS iff paired mean >= +0.015 levels/round, one-sided LB80 > 0 (paired bootstrap over deals, 10,000
reps) and 0 fallbacks; otherwise FAIL.  A pilot gets validity only.
"""
import readout as r170
import s167_arms
from shengji import releases
from scripts.expert_labels import validity as va

PLAY_WORLDS = r170.PLAY_WORLDS
DECLARE_WORLDS = r170.DECLARE_WORLDS
BAR_MEAN = 0.015
BAR_LB80 = 0.0
SLOW_DECISION_SECONDS = 2.5
SIDES = r170.SIDES
CEILINGS = r170.CEILINGS
ROW_FIELDS = r170.ROW_FIELDS
FALLBACK_KEYS = ("play", "belief", "belief_error", "proposal", "unchecked", "bury", "bury_belief", "declare")
boot = r170.boot
latency = r170.latency


def _count(x):
    return type(x) is int and x >= 0


def _play_reasons(w, j, p, side, fallbacks, repeats):
    """S167's play evidence for one row; updates the exploiter fallbacks and the per-side repeat tally."""
    if not isinstance(p, list) or len(p) != 12:
        return [f"{w} play {j}: not a 12-field S167 play row"]
    status, belief, secs, proposal, proposed, error, unchecked, fill, resampled, valid = (
        p[1], p[3], p[4], p[5], p[6], p[7], p[8], p[9], p[10], p[11])
    if not r170._timing(secs):
        return [f"{w} play {j}: seconds {secs!r} is not a finite nonnegative number"]
    if status == "fallback":
        fallbacks["play"] += side == "ex"
        return []
    if status != "search":
        return [f"{w} play {j}: status {status!r}"]
    if not (_count(unchecked) and _count(fill)):
        return [f"{w} play {j}: history counts {unchecked!r}/{fill!r} are not counts"]
    if error is not None and not isinstance(error, str):
        return [f"{w} play {j}: belief_error {error!r} is not a string"]
    if side == "ex":
        fallbacks["belief"] += belief == 1
        fallbacks["belief_error"] += error is not None
        fallbacks["unchecked"] += unchecked > 0
        if belief == 0 and _count(proposed) and proposed > 0 and proposal != s167_arms.FAITHFUL_PROPOSAL:
            fallbacks["proposal"] += 1
        if not (_count(resampled) and _count(valid)):
            return [f"{w} play {j}: exploiter history-valid counts {resampled!r}/{valid!r} are not counts"]
        repeats["ex"]["worlds"] += resampled
        repeats["ex"]["decisions"] += resampled > 0
        repeats["ex"]["fill_worlds"] += fill
    else:
        if proposal is not None or resampled is not None or valid is not None:
            return [f"{w} play {j}: the defender recorded a proposal ID or history-valid counts "
                    f"({proposal!r}, {resampled!r}, {valid!r})"]
        repeats["def"]["unchecked_worlds"] += unchecked
        repeats["def"]["decisions_unchecked"] += unchecked > 0
        repeats["def"]["fill_worlds"] += fill
    return []


def validate(slots, *, arm, kind, deals, names):
    """``(validity result, per-deal rows)``; rows are None unless VALID."""
    seed0, _ = s167_arms.reservation(arm, kind)
    play_cap = s167_arms.play_cap(kind)
    reasons, fallbacks = [], {k: 0 for k in FALLBACK_KEYS}
    repeats = dict(ex=dict(worlds=0, decisions=0, fill_worlds=0),
                   **{"def": dict(unchecked_worlds=0, decisions_unchecked=0, fill_worlds=0)})
    counts = {s: dict(decisions=0, play_fallback=0, search=0, belief_fallback=0, buries=0, bury_fallback=0,
                      declares=0, declare_abandon=0) for s in SIDES}
    world_records, declare_records, rows = [], [], []
    if names["ex"] != s167_arms.EXPLOITER_NAME or names["def"] != releases.load(s167_arms.RELEASE)["bot_name"]:
        reasons.append(f"names: exploiter {names['ex'][-60:]!r} is not the pinned treatment of {names['def'][-60:]!r}")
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
            if "play_cap" not in m or m["play_cap"] != play_cap or not r170._timing(m.get("play_wall")):
                reasons.append(f"{w}: play cap {m.get('play_cap')!r} / wall {m.get('play_wall')!r} is not this kind's")
            if m.get("ex_team") != m["mirror"] or m.get("names") != dict(ex=names["ex"], **{"def": names["def"]}):
                reasons.append(f"{w}: seats or bot names differ from the plan")
            rows.append((w, m))
            for side in SIDES:
                if m.get("declare_worlds", {}).get(side) != DECLARE_WORLDS:
                    reasons.append(f"{w}: {side} declares over {m.get('declare_worlds', {}).get(side)!r} worlds")
            bury = m.get("bury") or {}
            if "declaration" not in m or not isinstance(bury.get("buried"), list):
                reasons.append(f"{w}: the declaration or the buried cards are not recorded")
            side = bury.get("side")
            if not r170._seat(bury.get("seat")) or not r170._seat(m.get("banker")) or type(m.get("ex_team")) is not int \
                    or side not in SIDES or side != ("ex" if bury["seat"] % 2 == m["ex_team"] else "def") \
                    or bury["seat"] != m["banker"]:
                reasons.append(f"{w}: the bury record is not the banker's")
            elif not r170._timing(bury.get("seconds")):
                reasons.append(f"{w}: bury seconds {bury.get('seconds')!r} is not a finite nonnegative number")
            elif not _count(bury.get("belief_fallbacks")) or not (bury.get("belief_error") is None
                                                                   or isinstance(bury.get("belief_error"), str)):
                reasons.append(f"{w}: bury belief fields {bury.get('belief_fallbacks')!r}/{bury.get('belief_error')!r}")
            else:
                counts[side]["buries"] += 1
                if bury.get("fallback_reason") is not None:
                    counts[side]["bury_fallback"] += 1
                    fallbacks["bury"] += side == "ex"
                if side == "ex" and (bury["belief_fallbacks"] > 0 or bury["belief_error"] is not None):
                    fallbacks["bury_belief"] += 1
                reasons += r170._site_reasons(f"{w} bury", "bury", bury.get("receipt"), False)
            decl_reasons = r170._declare_accounting(w, m)
            if decl_reasons:
                reasons += decl_reasons
                continue
            for i, d in enumerate(m["declares"]):
                side = d.get("side")
                if side not in SIDES or side != ("ex" if d.get("seat", -1) % 2 == m["ex_team"] else "def"):
                    reasons.append(f"{w} declare {i}: side does not match the seat")
                    continue
                counts[side]["declares"] += 1
                if d.get("evaluated") is not True:
                    counts[side]["declare_abandon"] += 1
                    fallbacks["declare"] += side == "ex"
                declare_records.append(dict(arm=side, where=f"{w} declare {i}", evaluated=d.get("evaluated"),
                                            worlds=d.get("worlds"), completed=d.get("completed")))
                reasons += r170._site_reasons(f"{w} declare {i}", "declare", d.get("receipt"), False)
            for j, p in enumerate(m.get("plays") or []):
                side = p[0] if isinstance(p, list) and p else None
                if side not in SIDES:
                    reasons.append(f"{w} play {j}: unknown side")
                    continue
                more = _play_reasons(w, j, p, side, fallbacks, repeats)
                if more:
                    reasons += more
                    continue
                status, worlds, belief = p[1], p[2], p[3]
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
            if not m.get("plays"):
                reasons.append(f"{w}: no play decisions")
    checks = [
        va.arm_fault_ceilings(counts, CEILINGS, arms=SIDES),
        va.worlds_delivered(world_records, {s: PLAY_WORLDS for s in SIDES}),
        va.completion_shape(declare_records, expected_worlds_by_arm={s: DECLARE_WORLDS for s in SIDES}),
        va.outcome_consistency(rows, require=ROW_FIELDS),
    ]
    combined = va.combine(checks)
    if any(fallbacks.values()):
        reasons.append(f"S167 fallbacks on the exploiter side: {fallbacks}")
    shown = reasons[:30] + ([f"... and {len(reasons) - 30} more"] if len(reasons) > 30 else [])
    verdict = va.VALID if combined["verdict"] == va.VALID and not reasons else "DEV_INVALID"
    result = dict(verdict=verdict, reasons=shown + combined["reasons"], n_reasons=len(reasons),
                  guards=[dict(check=c["check"], verdict=c["verdict"], detail=c["detail"]) for c in checks],
                  counts=counts, fallbacks=fallbacks, repeats=repeats)
    return result, (rows if verdict == va.VALID else None)


def describe(slots):
    lat = {f"{s}_{stage}": [] for s in SIDES for stage in ("bury", "declare", "play")}
    slow = {s: 0 for s in SIDES}
    same_bury, changed_bury, changed_decl = 0, 0, 0
    for rec in slots.values():
        m0, m1 = rec["mirrors"]
        for m in (m0, m1):
            lat[f"{m['bury']['side']}_bury"].append(m["bury"]["seconds"])
            for d in m["declares"]:
                lat[f"{d['side']}_declare"].append(d["seconds"])
            for p in m["plays"]:
                lat[f"{p[0]}_play"].append(p[4])
                slow[p[0]] += p[4] > SLOW_DECISION_SECONDS
        if m0["round_kind"] == "fixed_banker" and m0["banker"] == m1["banker"]:
            same_bury += 1
            changed_bury += m0["bury"]["buried"] != m1["bury"]["buried"]
        changed_decl += m0["declaration"] != m1["declaration"]
    plays = {s: len(lat[f"{s}_play"]) for s in SIDES}
    return dict(latency={k: latency(v) for k, v in lat.items()},
                slow_decisions={s: dict(over_seconds=SLOW_DECISION_SECONDS, n=slow[s], of=plays[s],
                                        rate=slow[s] / plays[s] if plays[s] else None) for s in SIDES},
                bury_change=dict(deals=same_bury, changed=changed_bury,
                                 rate=changed_bury / same_bury if same_bury else None),
                declaration_change=dict(deals=len(slots), changed=changed_decl,
                                        rate=changed_decl / len(slots) if slots else None))


def analyze(slots, *, arm, kind, deals, names, rehearsal):
    """``rehearsal`` (or any count short of the full reservation) never gets a strength verdict."""
    check, rows = validate(slots, arm=arm, kind=kind, deals=deals, names=names)
    out = dict(schema="s167-read-v1", arm=arm, kind=kind, deals=deals, names=names, rehearsal=bool(rehearsal),
               validity=check)
    if rows is None:
        out["verdict"] = check["verdict"]
        return out
    out["descriptive"] = describe(slots)
    if not s167_arms.full_verdict_kind(kind):
        out["verdict"] = "PILOT_VALID"
        return out
    reserved = s167_arms.reservation(arm, kind)[1]
    if rehearsal or deals != reserved or len(slots) != reserved:
        out["verdict"] = "REHEARSAL_VALID"
        return out
    seeds = sorted(slots)
    levels = boot([(slots[s]["mirrors"][0]["ex_levels"] + slots[s]["mirrors"][1]["ex_levels"]) / 2 for s in seeds])
    pts = boot([(slots[s]["mirrors"][0]["ex_attacker_points_signed"]
                 + slots[s]["mirrors"][1]["ex_attacker_points_signed"]) / 2 for s in seeds])
    n_fallbacks = sum(check["fallbacks"].values())
    passed = levels["mean"] >= BAR_MEAN and levels["lb80"] > BAR_LB80 and n_fallbacks == 0
    out.update(outcome=dict(levels=levels, points=pts),
               bar=dict(mean=BAR_MEAN, lb80=BAR_LB80, fallbacks=0, n_fallbacks=n_fallbacks),
               verdict="PASS" if passed else "FAIL")
    return out

