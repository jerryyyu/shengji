"""The S212 named reader: the three predeclared Mini verdicts from one sealed run root, read once.

Bars (pre-registered on board #1263, row S212, before any run):

* **T1 transitivity.** Release 56 against release 52, paired seat-swapped deals.  PASS iff the mean
  is at least half of the summed confirmed steps from R52 to R56 (`CONFIRMED_STEPS`) and the
  two-sided 95% lower bound is above 0.
* **T2 fixed anchors.** Releases 50, 52, 55 and 56 each against SmartBot and against `mc-strong`, on
  one shared cohort.  PASS iff, against each anchor, the point estimates rise with each release
  (R50 < R52 < R55 < R56) and the paired per-deal difference R56 − R55 has a one-sided 80% lower
  bound above 0.

A deal's score is the exploiter's signed levels per round averaged over its two mirrors.  Validity is
the same for every pairing and every side (equal fault ceilings): every reserved slot is sealed and
digest-matched to ``terminal.json``; at most `FAULTED_DEAL_SHARE` of a pairing's deals faulted
(exception or play cap; those deals are excluded, and paired differences use deals complete in both
pairings); for each served-release side, each fault type (play fallback, belief fallback, bury
fallback, declaration fallback or fault) at most `FAULT_SHARE` of that side's decisions of that stage.
An invalid pairing makes its test INVALID, never a FAIL or a PASS.

    python -m dev.s212.reader --root DIR --out VERDICT.json

refuses a rehearsal root, an unsealed root, and a root it has already read (``read.claimed``,
created exclusively before any score is computed).
"""
import argparse
from collections.abc import Iterable, Mapping
from hashlib import sha256
from itertools import pairwise
import json
import math
import os
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
for _path in (ROOT / "server", ROOT / "dev/s170", ROOT):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from dev.s175 import screen_duel  # noqa: E402
from dev.s212 import generality  # noqa: E402
import duel  # noqa: E402  (dev/s170, put on the path above)
import readout as s170_readout  # noqa: E402  (dev/s170: the declare-call census the S170 screens use)
from shengji.train.seed_clearance import key_for_seed  # noqa: E402

SCHEMA = "s212-verdict-v1"
#: ladder rows 22, 24, 25 of AI_POLICIES.md: the confirmed fresh-seed steps R52->R53, R54->R55, R55->R56
#: (R53->R54 changed only the bury budget and has no strength measurement)
CONFIRMED_STEPS = {"R53 (UT-alldata-confirm)": 0.0521, "R55 (S159)": 0.0612, "R56 (rt5c)": 0.04745}
STEP_SUM = round(sum(CONFIRMED_STEPS.values()), 5)
T1_SHARE = 0.5
Z95 = 1.959964
Z80 = 0.841621
FAULTED_DEAL_SHARE = 0.005
FAULT_SHARE = 0.0001
FAULT_TYPES = ("play_fallback", "belief_fallback", "bury_fallback", "declare_fallback")
STAGE_OF = {"play_fallback": "play", "belief_fallback": "play", "bury_fallback": "bury",
            "declare_fallback": "declare"}
SIDES = ("ex", "def")

Json = dict[str, Any]


class ReadError(ValueError):
    pass


def summary(values: list[float]) -> Json:
    n = len(values)
    if n < 2:
        raise ReadError("fewer than two deals")
    mean = sum(values) / n
    sd = math.sqrt(sum((v - mean) ** 2 for v in values) / (n - 1))
    se = sd / math.sqrt(n)
    return {"deals": n, "mean": round(mean, 5), "sd": round(sd, 4), "se": round(se, 5),
            "ci95": [round(mean - Z95 * se, 5), round(mean + Z95 * se, 5)], "lb80": round(mean - Z80 * se, 5)}


class FaultTally:
    """Per side: fault counts by type and decisions by stage, over the deals of one pairing."""

    def __init__(self) -> None:
        self.census: list[str] = []
        self.counts = {side: dict.fromkeys(FAULT_TYPES, 0) for side in SIDES}
        self.decisions = {side: {"play": 0, "bury": 0, "declare": 0} for side in SIDES}

    def add(self, mirrors: Iterable[Json], side: str) -> None:
        counts, decisions = self.counts[side], self.decisions[side]
        for mirror in mirrors:
            for play in mirror["plays"]:
                if play[0] == side:
                    decisions["play"] += 1
                    counts["play_fallback"] += play[1] == "fallback"
                    counts["belief_fallback"] += bool(play[3])
            bury = mirror["bury"]
            if bury["side"] == side:
                decisions["bury"] += 1
                counts["bury_fallback"] += bury.get("fallback_reason") is not None
            # the denominator is the gate's admitted population (the census), never the emitted rows
            decisions["declare"] += sum(1 for call in mirror["declare_calls"]
                                        if call[3] and _side_of(call[1], mirror["ex_team"]) == side)
            for declare in mirror["declares"]:
                if declare["side"] == side:
                    counts["declare_fallback"] += (declare.get("fallback_reason") is not None
                                                   or "fault" in (declare.get("receipt") or {}))

    def ceilings(self) -> Json:
        """The same ceiling for every side and fault type: at most FAULT_SHARE of that stage's decisions."""
        out = {}
        for side in SIDES:
            for fault in FAULT_TYPES:
                count, denominator = self.counts[side][fault], self.decisions[side][STAGE_OF[fault]]
                out[f"{side}.{fault}"] = {"count": count, "decisions": denominator,
                                          "ok": count <= FAULT_SHARE * denominator}
        return out


def _side_of(seat: int, ex_team: int) -> str:
    return "ex" if seat % 2 == ex_team else "def"


def declaration_census(mirror: Json, where: str, *, anchor_sides: Iterable[str]) -> list[str]:
    """Problems binding the emitted declarations to the independent declare-call census: S170's accounting (every
    dealt card's call then one final per seat; exactly one declaration per admitted call at its seat and finality,
    none other), each row's side the side its seat plays in this mirror, and no admission at an anchor's seat."""
    problems = list(s170_readout._declare_accounting(where, mirror))
    if problems:
        return problems
    ex_team = mirror["ex_team"]
    problems += [f"{where}: declaration at call {declare['call']} names side {declare.get('side')!r}"
                 for declare in mirror["declares"] if declare.get("side") != _side_of(declare["seat"], ex_team)]
    anchors = set(anchor_sides)
    problems += [f"{where}: call {call[0]} admitted at an anchor's seat {call[1]}" for call in mirror["declare_calls"]
                 if call[3] and _side_of(call[1], ex_team) in anchors]
    return problems


def _check_slot_identity(slot: Json, pairing: str, seed: int, *, seed0: int) -> None:
    if slot.get("schema") != generality.SLOT_SCHEMA or slot.get("pairing") != pairing \
            or slot.get("seed") != seed or slot.get("seed0") != seed0:
        raise ReadError(f"{pairing}/{seed}: slot identity mismatch")
    exploiter, defender, _ = generality.PAIRINGS[pairing]
    for side, member in (("ex", exploiter), ("def", defender)):
        got, want = slot["sides"][side], expected_identity(member)
        if got != want:
            raise ReadError(f"{pairing}/{seed}: {side} is {got}, not {want}")


def expected_identity(member: int | str) -> Json:
    """The side identity a slot must carry: an anchor by name; a release by its committed manifest's bot name and
    byte digest (so a side built from any other recipe is refused)."""
    if isinstance(member, str):
        return {"kind": "anchor", "name": member}
    manifest, digest = generality.manifest(member)
    return {"kind": "release", "release": member, "name": manifest["bot_name"], "manifest_sha256": digest}


def _check_outcome(mirror: Json, where: str, *, index: int, plan: tuple[str, str, int | None]) -> None:
    """The signed result must be the one the completed hand implies (`Game.finish_round`'s rule), the round the
    plan dealt, and the seats the mirror assigns; nothing is taken from the recorded score fields on trust."""
    kind, rank, fixed = plan
    banker, points, ex_team = mirror["banker"], mirror["attacker_points"], mirror["ex_team"]
    seen = (ex_team, mirror.get("round_kind"), mirror.get("trump_rank"), mirror.get("planned_banker"))
    if seen != (index, kind, rank, fixed) or fixed not in (None, banker):
        raise ReadError(f"{where}: seats or round differ from the plan {plan}")
    banker_team = banker % 2
    if points >= 80:
        winner, gain = 1 - banker_team, (points - 80) // 40
    else:
        winner, gain = banker_team, 3 if points == 0 else 2 if points < 40 else 1
    expected = {"winner_team": winner, "level_change": gain, "ex_levels": gain if winner == ex_team else -gain,
                "ex_role": "banker" if banker_team == ex_team else "attacker"}
    got = {key: mirror.get(key) for key in expected}
    if got != expected:
        raise ReadError(f"{where}: recorded result {got} is not the completed hand's {expected}")


def _check_mirrors(slot: Json, where: str) -> str:
    """Validate a complete deal's two mirrors against the seed's scheduled deal; return its deal key."""
    if slot["status"] != "complete" or len(slot["mirrors"]) != 2:
        raise ReadError(f"{where}: not a complete two-mirror deal")
    names = {side: slot["sides"][side]["name"] for side in SIDES}
    for index, mirror in enumerate(slot["mirrors"]):
        if mirror.get("mirror") != index:
            raise ReadError(f"{where}: mirror order")
        screen_duel._validate_score(mirror, f"{where}/m{index}")
        _check_outcome(mirror, f"{where}/m{index}", index=index,
                       plan=duel.round_plan(slot["seed"] - slot["seed0"]))
        if mirror.get("names") != names:
            raise ReadError(f"{where}/m{index}: bots {mirror.get('names')} are not the pairing's {names}")
        if mirror.get("play_cap") != generality.PLAY_CAP_SECONDS:
            raise ReadError(f"{where}/m{index}: play cap {mirror.get('play_cap')} is not "
                            f"{generality.PLAY_CAP_SECONDS}")
    key = key_for_seed(slot["seed"])
    if any(mirror.get("deal_key") != key for mirror in slot["mirrors"]):
        raise ReadError(f"{where}: a mirror dealt other cards than the seed's scheduled deal")
    return slot["mirrors"][0]["deal_key"]


def _load_slot(root: Path, pairing: str, seed: int, *, digests: Mapping[str, str]) -> Json:
    raw = generality.slot_path(root, pairing, seed).read_bytes()
    if sha256(raw).hexdigest() != digests.get(f"{pairing}/{seed}"):
        raise ReadError(f"{pairing}/{seed}: slot digest differs from terminal.json")
    return json.loads(raw)


def read_pairing(root: Path, entry: Json, digests: Mapping[str, str]) -> tuple[Json, dict[int, float], dict[int, str]]:
    pairing, seed0 = entry["pairing"], entry["seed0"]
    members = dict(zip(SIDES, generality.PAIRINGS[pairing][:2], strict=True))
    served = [side for side, member in members.items() if not isinstance(member, str)]
    scores: dict[int, float] = {}
    keys: dict[int, str] = {}
    faulted: list[Json] = []
    tally = FaultTally()
    for seed in range(seed0, seed0 + entry["deals"]):
        slot = _load_slot(root, pairing, seed, digests=digests)
        _check_slot_identity(slot, pairing, seed, seed0=seed0)
        if slot["status"] == "fault":
            faulted.append({"seed": seed, "error": slot.get("error")})
            continue
        keys[seed] = _check_mirrors(slot, f"{pairing}/{seed}")
        for index, mirror in enumerate(slot["mirrors"]):
            tally.census += declaration_census(mirror, f"{pairing}/{seed}/m{index}",
                                               anchor_sides=set(SIDES) - set(served))
        for side in served:
            tally.add(slot["mirrors"], side)
        scores[seed] = sum(m["ex_levels"] for m in slot["mirrors"]) / 2
    ceilings = tally.ceilings()
    valid = (len(faulted) <= FAULTED_DEAL_SHARE * entry["deals"] and all(c["ok"] for c in ceilings.values())
             and not tally.census)
    result = {"pairing": pairing, "valid": valid, "faulted": faulted, "fault_ceilings": ceilings,
              "declaration_census": {"problems": len(tally.census), "first": tally.census[:5]},
              "summary": summary(list(scores.values())) if len(scores) > 1 else None}
    return result, scores, keys


def t1_verdict(t1: Json) -> Json:
    bar = round(T1_SHARE * STEP_SUM, 6)
    s = t1["summary"]
    passed = s is not None and s["mean"] >= bar and s["ci95"][0] > 0
    verdict = "INVALID" if not t1["valid"] or s is None else "PASS" if passed else "FAIL"
    return {"verdict": verdict, "step_sum": STEP_SUM, "bar_mean": bar, "steps": CONFIRMED_STEPS,
            "share_of_sum": round(s["mean"] / STEP_SUM, 3) if s else None, "summary": s, "valid": t1["valid"]}


def anchor_verdict(anchor: str, results: Mapping[str, Json], *, scores: Mapping[str, dict[int, float]],
                   keys: Mapping[str, dict[int, str]]) -> Json:
    names = [f"A{release}-{anchor}" for release in generality.RELEASES]
    means = {name: results[name]["summary"]["mean"] if results[name]["summary"] else None for name in names}
    valid = all(results[name]["valid"] for name in names)
    newest, previous = names[-1], names[-2]
    shared = sorted(set(scores[newest]) & set(scores[previous]))
    if any(keys[newest][seed] != keys[previous][seed] for seed in shared):
        raise ReadError(f"{anchor}: the R56 and R55 tapes dealt different cards on a shared seed")
    diff = summary([scores[newest][seed] - scores[previous][seed] for seed in shared])
    ordered = [means[name] for name in names]
    monotone = None not in ordered and all(a < b for a, b in pairwise(ordered))
    verdict = "INVALID" if not valid else "PASS" if monotone and diff["lb80"] > 0 else "FAIL"
    return {"means": means, "monotone": monotone, "r56_minus_r55": diff, "valid": valid, "verdict": verdict}


def verdicts(results: Mapping[str, Json], scores: Mapping[str, dict[int, float]],
             keys: Mapping[str, dict[int, str]]) -> Json:
    out = {}
    if "T1" in results:
        out["T1"] = t1_verdict(results["T1"])
    anchors = {anchor: anchor_verdict(anchor, results, scores=scores, keys=keys) for anchor in generality.ANCHORS
               if all(f"A{release}-{anchor}" in results for release in generality.RELEASES)}
    if len(anchors) == len(generality.ANCHORS):
        states = {a["verdict"] for a in anchors.values()}
        verdict = "INVALID" if "INVALID" in states else "PASS" if states == {"PASS"} else "FAIL"
        out["T2"] = {"verdict": verdict, "anchors": anchors}
    return out


def _claim(root: Path, terminal_raw: bytes) -> None:
    try:
        fd = os.open(root / "read.claimed", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o444)
    except FileExistsError:
        raise ReadError("this root has already been read") from None
    with os.fdopen(fd, "w") as handle:
        handle.write(sha256(terminal_raw).hexdigest() + "\n")


def read(root: Path | str, registry: Path | None = None, *, terminal_sha256: str) -> Json:
    """``terminal_sha256`` is the digest the launcher recorded when the producer sealed; nothing is claimed or
    opened unless terminal.json still has it."""
    root = Path(root)
    terminal_raw = (root / "terminal.json").read_bytes()
    if sha256(terminal_raw).hexdigest() != terminal_sha256:
        raise ReadError("terminal.json is not the terminal the launcher sealed")
    terminal = json.loads(terminal_raw)
    if terminal.get("schema") != generality.TERMINAL_SCHEMA:
        raise ReadError("terminal.json schema")
    if terminal.get("rehearsal") is not False:
        raise ReadError("a rehearsal root carries no verdict")
    digests = terminal["digests"]
    if sha256(json.dumps(digests, sort_keys=True).encode()).hexdigest() != terminal["slots_sha256"]:
        raise ReadError("terminal.json slot manifest digest")
    expected_plan = [{"pairing": pairing, "seed0": seed0, "deals": deals}
                     for pairing in generality.ORDER
                     for seed0, deals in [generality.reservation(pairing, registry)]]
    if terminal["plan"] != expected_plan:
        raise ReadError("plan is not the nine pairings on their full registered reservations, in order")
    expected_slots = {f"{e['pairing']}/{seed}" for e in expected_plan for seed in range(e["seed0"], e["seed0"] + e["deals"])}
    if set(digests) != expected_slots or terminal.get("slots") != len(expected_slots):
        raise ReadError("terminal.json does not seal exactly the planned slots")
    _claim(root, terminal_raw)
    results, scores, keys = {}, {}, {}
    for entry in terminal["plan"]:
        name = entry["pairing"]
        results[name], scores[name], keys[name] = read_pairing(root, entry, digests)
    return {"schema": SCHEMA, "terminal_sha256": sha256(terminal_raw).hexdigest(), "pairings": results,
            "verdicts": verdicts(results, scores, keys)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--registry", type=Path)
    parser.add_argument("--terminal-sha256", required=True, help="the digest the launcher recorded at the seal")
    args = parser.parse_args(argv)
    if args.out.exists():
        parser.error(f"{args.out} exists")
    report = read(args.root, args.registry, terminal_sha256=args.terminal_sha256)
    raw = json.dumps(report, indent=1, sort_keys=True) + "\n"
    with open(args.out, "x") as handle:
        handle.write(raw)
    print(json.dumps({"out": str(args.out), "sha256": sha256(raw.encode()).hexdigest(),
                      "verdicts": {k: v["verdict"] for k, v in report["verdicts"].items()}}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
