"""S167 analysis of one sealed reservation: validity first, then (duel only) the predeclared bar.

Validity, on every side and every row, before any outcome is computed (S170's checks, `dev/s170/readout.py`,
with the S167 names and play evidence):
  completion   every reserved seed is a complete slot of this arm and kind, mirrors 0 and 1, the
               terminal's side names (the defender release 55 as served, the exploiter `s167_arms.EXPLOITER_NAME`);
  site evidence  every bury and admitted declaration carries a receipt that `site_evidence.validate(receipt,
               stage, enabled=False)` passes on both sides (the served value package, no unified scoring);
  play evidence  every row is typed (side, status, counts, seat, cards); each mirror's decisions are one per seat per
               completed trick (the engine's count) and each seat's cards are its hand; a search decision's
               ``base_draws`` 0 is the producer's witness of a no-draw decision and must claim no drawn world and no
               belief error; on an
               applicable draw the exploiter records `s167_arms.FAITHFUL_PROPOSAL` with proposed worlds and its
               retained plus repeated worlds equal the 64 base worlds, with no ordinary fill and (on a proposal draw)
               at least as many proposed as retained worlds, while the defender records no proposal ID and
               no history-valid counts (the served draw, whose unchecked worlds are reported); every mirror has at
               least one witnessed draw on each side; a belief fallback or error in play or bury is a model fault
               on either side;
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
ROW_LEN = 15
FALLBACK_KEYS = ("play", "belief", "belief_error", "proposal", "unchecked", "bury", "bury_belief", "declare")
boot = r170.boot
latency = r170.latency


def _count(x):
    return type(x) is int and x >= 0


def _play_reasons(w, j, p, side, fallbacks, repeats, faults, exposure, *, faithful_exploiter=True):
    """Check play evidence against the expected sampler on this side and update the counters."""
    if not isinstance(p, list) or len(p) != ROW_LEN:
        return [f"{w} play {j}: not a {ROW_LEN}-field S167 play row"]
    status, worlds, belief, secs, proposal, proposed, error, unchecked, fill, resampled, valid, base, seat, cards = p[1:]
    if not r170._timing(secs):
        return [f"{w} play {j}: seconds {secs!r} is not a finite nonnegative number"]
    if not r170._seat(seat) or type(cards) is not int or cards < 1:
        return [f"{w} play {j}: seat {seat!r} or cards {cards!r} is not exact"]
    if status == "fallback":
        fallbacks["play"] += side == "ex" or not faithful_exploiter
        return []
    if status != "search":
        return [f"{w} play {j}: status {status!r}"]
    if not all(_count(x) for x in (unchecked, fill, base, proposed)) or type(belief) is not int or belief not in (0, 1):
        return [f"{w} play {j}: counts {(belief, unchecked, fill, base, proposed)!r} are not typed counts"]
    if error is not None and not isinstance(error, str):
        return [f"{w} play {j}: belief_error {error!r} is not a string"]
    treated = faithful_exploiter and side == "ex"
    if (resampled is None) != (valid is None) or (resampled is not None and not (_count(resampled) and _count(valid))):
        return [f"{w} play {j}: history-valid counts {resampled!r}/{valid!r} are not typed counts"]
    if treated != (valid is not None):
        return [f"{w} play {j}: the {side} side {'lacks' if treated else 'recorded'} history-valid counts"]
    if base == 0:
        # the producer's witness of a decision that drew no worlds: nothing drawn may be claimed, and a model error
        # is a fault whatever was drawn
        if error is not None:
            faults[side] += 1
            fallbacks["belief_error"] += treated
            return [f"{w} play {j}: a no-draw decision reports the belief error {error!r}"]
        if proposal is not None or proposed or unchecked or fill or (treated and (valid or resampled)) or belief:
            return [f"{w} play {j}: a no-draw decision reports drawn worlds"]
        return []
    if error is not None or belief == 1:
        faults[side] += 1
        if not faithful_exploiter:
            fallbacks["belief_error"] += error is not None
    if treated:
        fallbacks["belief"] += belief == 1
        fallbacks["belief_error"] += error is not None
        fallbacks["unchecked"] += unchecked > 0
        if valid + resampled != PLAY_WORLDS or valid < 1:
            return [f"{w} play {j}: {valid} retained + {resampled} repeated is not the {PLAY_WORLDS} base worlds"]
        # history-valid fill covers a shortfall by repeating retained worlds, never by ordinary fill
        if fill:
            return [f"{w} play {j}: the treatment reports {fill} ordinary fill worlds"]
        if belief == 0 and proposed < valid:
            return [f"{w} play {j}: {valid} retained worlds from {proposed} proposed"]
        if belief == 0:
            if proposal != s167_arms.FAITHFUL_PROPOSAL or proposed < 1:
                fallbacks["proposal"] += 1
            else:
                exposure["ex"] += 1
        repeats["ex"]["worlds"] += resampled
        repeats["ex"]["decisions"] += resampled > 0
        repeats["ex"]["fill_worlds"] += fill
    else:
        label = "the defender" if side == "def" else "the exploiter"
        if proposal is not None:
            return [f"{w} play {j}: {label} recorded the proposal ID {proposal!r}"]
        if belief == 0:
            if proposed < 1:
                return [f"{w} play {j}: {label}'s draw proposed no worlds"]
            # Fill is counted across all stages, so it only upper bounds the base draw's fill.
            if not faithful_exploiter and proposed + fill < PLAY_WORLDS:
                return [f"{w} play {j}: {label}'s {proposed} proposals and {fill} total fill worlds "
                        "cannot supply the base draw"]
            if faithful_exploiter or error is None:
                exposure[side] += 1
        repeats[side]["unchecked_worlds"] += unchecked
        repeats[side]["decisions_unchecked"] += unchecked > 0
        repeats[side]["fill_worlds"] += fill
    return []


def _round_reasons(w, m, plays):
    """The persisted decisions against the round: each seat decides once per completed trick, the side of every row
    is its seat's, and each seat's played cards are its hand."""
    tricks = m.get("tricks")
    if type(tricks) is not int or tricks < 1:
        return [f"{w}: tricks {tricks!r} is not a positive count"]
    if not isinstance(plays, list) or len(plays) != 4 * tricks \
            or not all(isinstance(p, list) and len(p) == ROW_LEN for p in plays):
        return [f"{w}: {len(plays) if isinstance(plays, list) else plays!r} decisions for {tricks} tricks"]
    for s in range(4):
        mine = [p for p in plays if p[13] == s and type(p[13]) is int]
        side = "ex" if s % 2 == m.get("ex_team") else "def"
        if len(mine) != tricks or any(p[0] != side for p in mine) \
                or sum(p[14] for p in mine if type(p[14]) is int) != va.HAND_SIZE:
            return [f"{w}: seat {s} ({side}) has {len(mine)} decisions for {tricks} tricks, or not its side or hand"]
    return []


def validate(slots, *, arm, kind, deals, names):
    """``(validity result, per-deal rows)``; rows are None unless VALID."""
    seed0, _ = s167_arms.reservation(arm, kind)
    play_cap = s167_arms.play_cap(kind)
    reasons, fallbacks = [], {k: 0 for k in FALLBACK_KEYS}
    faults = {s: 0 for s in SIDES}
    exposure = {s: 0 for s in SIDES}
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
                if bury["belief_fallbacks"] > 0 or bury["belief_error"] is not None:
                    faults[side] += 1
                    fallbacks["bury_belief"] += side == "ex"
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
            round_reasons = _round_reasons(w, m, m.get("plays"))
            if round_reasons:
                reasons += round_reasons
                continue
            before = dict(exposure)
            for j, p in enumerate(m.get("plays") or []):
                side = p[0] if isinstance(p, list) and p else None
                if side not in SIDES:
                    reasons.append(f"{w} play {j}: unknown side")
                    continue
                more = _play_reasons(w, j, p, side, fallbacks, repeats, faults, exposure)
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
            for side in SIDES:
                if exposure[side] == before[side]:
                    reasons.append(f"{w}: no witnessed {side} draw ({'faithful proposal' if side == 'ex' else 'served proposal'})")
    checks = [
        va.arm_fault_ceilings(counts, CEILINGS, arms=SIDES),
        va.worlds_delivered(world_records, {s: PLAY_WORLDS for s in SIDES}),
        va.completion_shape(declare_records, expected_worlds_by_arm={s: DECLARE_WORLDS for s in SIDES}),
        va.outcome_consistency(rows, require=ROW_FIELDS),
    ]
    combined = va.combine(checks)
    if any(fallbacks.values()):
        reasons.append(f"S167 fallbacks on the exploiter side: {fallbacks}")
    if any(faults.values()):
        reasons.append(f"belief model faults (play or bury, either side): {faults}")
    if not exposure["ex"]:
        reasons.append("no witnessed faithful draw on the exploiter side")
    shown = reasons[:30] + ([f"... and {len(reasons) - 30} more"] if len(reasons) > 30 else [])
    verdict = va.VALID if combined["verdict"] == va.VALID and not reasons else "DEV_INVALID"
    result = dict(verdict=verdict, reasons=shown + combined["reasons"], n_reasons=len(reasons),
                  guards=[dict(check=c["check"], verdict=c["verdict"], detail=c["detail"]) for c in checks],
                  counts=counts, fallbacks=fallbacks, model_faults=faults, witnessed_draws=exposure, repeats=repeats)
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

