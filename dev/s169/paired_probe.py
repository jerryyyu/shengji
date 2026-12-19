"""Seat-swapped R55 partial-information probe, using the common paired-deal protocol.

The duel and validity modules come from the sibling `dev/s170` directory.
Build both sides from one hash-verified release, then bind the chosen
information treatment to play decisions of the designated partnership.

Both sides use the same play, belief, burial and declaration fallback ceilings.
The sampling summary keeps history fills and unchecked worlds visible by side.
The history sampler's unconditioned fills are subject to the same fill-play
ceiling for both sides. Every other treatment world must deliver its pins.
"""

from collections import Counter

from shengji import releases

import duel as mirrored
import readout as mirror_reader
from targeted_oracle import ARMS, OracleProbeError, oracle_play

ARM_DEALS = 600
MAX_FILL_PLAYS_PERCENT = 2
SCHEMA = "s169-deal-v1"
SAMPLING_FIELDS = {
    "fill": "history_fill_worlds_all_draws",
    "unchecked": "history_unchecked_worlds_all_draws",
    "belief_fallbacks": "belief_fallback_all_draws",
}


def release_side(directories):
    manifest = releases.load(55)
    packages = {}
    for directory in directories:
        packages.update(releases.package_paths(manifest, directory))
    if set(packages) != set(manifest["packages"]):
        raise OracleProbeError("missing hash-pinned R55 packages")
    return mirrored.Side(releases.local_env(manifest, packages))


class RecordedSide:
    """A mirror-local play observer around the ordinary paired-harness side."""

    def __init__(self, base, arm, plays):
        self.base = base
        self.env = base.env
        self.arm = arm
        self.plays = plays
        self.history = None

    def make(self, seed):
        bot = self.base.make(seed)
        decide = bot.decide_play

        def observed(rnd, seat):
            self.history = rnd.history
            receipts = []
            if self.arm is None:
                cards = decide(rnd, seat)
            else:
                with oracle_play(bot, self.arm, receipts):
                    cards = decide(rnd, seat)
            record = bot.last_decision_record or {}
            draws = record.get("world_draws_by_stage")
            sampling = {field: record.get(key) for field, key in SAMPLING_FIELDS.items()}
            sampling["draws"] = sum(draws.values()) if isinstance(draws, dict) else None
            audit = dict(seat=seat, trick=len(rnd.history), position=len(rnd.trick.plays),
                         draws=receipts, sampling=sampling)
            try:
                _check_sampling(audit, treated=self.arm is not None)
            except OracleProbeError as exc:
                raise OracleProbeError(
                    f"{exc} seat={seat} trick={audit['trick']} position={audit['position']} "
                    f"logged={sampling['draws']} receipts={len(receipts)}"
                ) from exc
            self.plays.append(audit)
            return cards

        bot.decide_play = observed
        return bot


def play_pair(side, arm, seed, seed0):
    """Play both mirrors of one deal and retain the conditional draws by seat."""
    if arm not in ARMS or type(seed0) is not int or type(seed) is not int or seed < seed0:
        raise OracleProbeError("unknown arm or invalid deal identity")
    mirrors = []
    for mirror in (0, 1):
        observed = []
        ordinary = RecordedSide(side, None, observed)
        treated = RecordedSide(side, arm, observed)
        try:
            row = mirrored.play_mirror(seed, seed0, mirror, ordinary, treated)
        except OracleProbeError as exc:
            exc.add_note(f"S169 pair arm={arm} seed={seed} mirror={mirror}")
            raise
        if ordinary.history is None or ordinary.history is not treated.history:
            raise OracleProbeError("both sides must observe the same round history")
        row["completed_tricks"] = len(ordinary.history)
        row["draws_by_play"] = observed
        mirrors.append(row)
    return dict(schema=SCHEMA, arm=arm, kind="duel", seed=seed, status="complete", mirrors=mirrors,
                names=dict(ex=side.name, defender=side.name))


def _nonnegative_int(value):
    return type(value) is int and value >= 0


def _valid_draw(draw, seat, arm, banker):
    if not isinstance(draw, dict) or draw.get("arm") != arm or type(draw.get("seat")) is not int \
            or draw["seat"] != seat or type(draw.get("worlds")) is not int \
            or draw["worlds"] != mirror_reader.PLAY_WORLDS:
        return False
    counts = draw.get("pins_by_receiver")
    unchecked = draw.get("unchecked_worlds")
    fill = draw.get("fill_worlds")
    if (not isinstance(counts, list) or len(counts) != 4
            or not all(_nonnegative_int(c) for c in counts)
            or any(c > 25 for c in counts[:3]) or counts[3] > 8
            or not _nonnegative_int(draw.get("pins")) or sum(counts) != draw["pins"]
            or not _nonnegative_int(unchecked) or not _nonnegative_int(fill)
            or unchecked + fill > draw["worlds"]):
        return False
    if seat == banker and counts[3]:
        return False
    if arm == "partner":
        return sum(counts) == counts[1]
    if arm == "opponents":
        return counts[1] == counts[3] == 0
    if arm == "kitty":
        return sum(counts) == counts[3] == (0 if seat == banker else 8)
    return True


def _check_sampling(audit: dict, *, treated: bool) -> dict[str, int]:
    """Reject unusable decisions before a worker can persist the pair and again on read."""
    counts = audit.get("sampling")
    if not isinstance(counts, dict) or set(counts) != {"draws", *SAMPLING_FIELDS} \
            or not all(_nonnegative_int(value) for value in counts.values()):
        raise OracleProbeError("missing or malformed all-stage sampling totals")
    n = counts["draws"]
    if (n < 1 or counts["fill"] + counts["unchecked"] > n * mirror_reader.PLAY_WORLDS
            or counts["belief_fallbacks"] > n):
        raise OracleProbeError("sampling totals exceed delivered worlds")
    side = "treated" if treated else "control"
    if counts["belief_fallbacks"]:
        raise OracleProbeError(f"{side} had a whole-belief fallback")
    draws = audit["draws"]
    if treated and (n != len(draws)
                    or counts["unchecked"] != sum(draw["unchecked_worlds"] for draw in draws)
                    or counts["fill"] != sum(draw["fill_worlds"] for draw in draws)):
        raise OracleProbeError("conditional draws disagree with the sampling log")
    return counts


def _sampling(audit, treated, totals):
    counts = _check_sampling(audit, treated=treated)
    side = "treated" if treated else "control"
    totals.update({f"{side}_{field}": value for field, value in counts.items()})
    totals[f"{side}_fill_plays"] += counts["fill"] > 0


def _mirror_evidence(row, arm, round_plan):
    if (row["round_kind"], row["trump_rank"], row["planned_banker"]) != round_plan:
        raise OracleProbeError("round does not match the scheduled rank and role")
    if round_plan[2] is not None and row["banker"] != round_plan[2]:
        raise OracleProbeError("fixed banker drifted")
    plays, observed = row["plays"], row.get("draws_by_play")
    tricks = row.get("completed_tricks")
    if (type(tricks) is not int or not 1 <= tricks <= 25 or not isinstance(observed, list)
            or len(plays) != 4 * tricks or len(observed) != len(plays)):
        raise OracleProbeError("play and oracle draw coverage disagree")
    totals = Counter(treated=0, control=0, pinned_world_copies=0, treated_with_pins=0)
    for i, (details, audit) in enumerate(zip(plays, observed, strict=True)):
        if not isinstance(audit, dict):
            raise OracleProbeError("play audit must be a mapping")
        seat, trick, position = (audit.get(field) for field in ("seat", "trick", "position"))
        if (not all(_nonnegative_int(value) for value in (seat, trick, position))
                or seat >= 4 or (trick, position) != divmod(i, 4)
                or (position and seat != (observed[i - 1]["seat"] + 1) % 4)):
            raise OracleProbeError("invalid oracle play identity")
        treated = seat % 2 == row["ex_team"]
        draws = audit.get("draws")
        if details[0] != ("ex" if treated else "def") or not isinstance(draws, list) or bool(draws) != treated:
            raise OracleProbeError("play side and treatment coverage disagree")
        totals["treated" if treated else "control"] += 1
        for draw in draws:
            if not _valid_draw(draw, seat, arm, row["banker"]):
                raise OracleProbeError("invalid conditional draw receipt")
            totals["pinned_world_copies"] += draw["pins"] * (draw["worlds"] - draw["fill_worlds"])
        _sampling(audit, treated, totals)
        totals["treated_with_pins"] += any(draw["pins"] and draw["fill_worlds"] < draw["worlds"] for draw in draws)
    return totals


def validate_probe(slots, arm, seed0, deals, kind):
    """Return the game and draw checks without estimating a contrast."""
    if arm not in ARMS or type(seed0) is not int or not isinstance(slots, dict):
        raise OracleProbeError("invalid paired probe reservation")
    name = releases.load(55)["bot_name"]
    try:
        if not all(type(seed) is int and isinstance(r, dict) and r.get("schema") == SCHEMA
                   and type(r.get("seed")) is int for seed, r in slots.items()):
            raise OracleProbeError("invalid deal record identity")
        check, rows = mirror_reader.validate_mirrors(
            slots, arm=arm, kind=kind, seed0=seed0, deals=deals, names=dict(ex=name, **{"def": name}),
            sites=(), suffix="")
        if rows is None:
            return dict(verdict="DEV_INVALID", validity=check)
        totals = Counter()
        for seed, slot in slots.items():
            round_plan = mirrored.round_plan(seed - seed0)
            for row in slot["mirrors"]:
                try:
                    totals.update(_mirror_evidence(row, arm, round_plan))
                except OracleProbeError as exc:
                    raise OracleProbeError(f"seed {seed} mirror {row['mirror']}: {exc}") from exc
        if not totals["treated_with_pins"]:
            raise OracleProbeError("no treatment play received any new pins")
    except (OracleProbeError, KeyError, TypeError, IndexError, AttributeError, ValueError) as exc:
        return dict(verdict="DEV_INVALID", reason=str(exc))
    fill_plays = {side: dict(plays=totals[side], filled=totals[f"{side}_fill_plays"],
                             share=totals[f"{side}_fill_plays"] / totals[side])
                  for side in ("control", "treated")}
    pins_per_play = totals["pinned_world_copies"] / (mirror_reader.PLAY_WORLDS * totals["treated"])
    return dict(verdict="VALID", draws=dict(totals), validity=check, fill_plays=fill_plays,
                max_fill_plays_percent=MAX_FILL_PLAYS_PERCENT, pins_per_treated_play=pins_per_play)


def fill_limit_failed(result):
    """Apply the same decision denominator and ceiling to both sides."""
    fill_plays = result["fill_plays"]
    return any(100 * fill_plays[side]["filled"] > MAX_FILL_PLAYS_PERCENT * fill_plays[side]["plays"]
               for side in ("control", "treated"))


def analyze(slots, arm, seed0):
    """Apply symmetric game and draw guards, then estimate the 600-deal contrast."""
    result = validate_probe(slots, arm, seed0, ARM_DEALS, "duel")
    if result["verdict"] != "VALID":
        return result
    return estimate(slots, result)


def estimate(slots, result):
    """Score the accepted reservation after the symmetric history-fill check."""
    if fill_limit_failed(result):
        return {**result, "verdict": "DEV_INVALID",
                "reason": f"history fill-play share exceeds {MAX_FILL_PLAYS_PERCENT}%"}
    contrasts = [sum(m["ex_levels"] for m in slots[seed]["mirrors"]) / 2 for seed in sorted(slots)]
    estimate = mirror_reader.boot(contrasts)
    mean = estimate["mean"]
    direction = "PRIORITIZE" if mean >= 0.10 else "PARK" if mean < 0.04 else "INCONCLUSIVE"
    return {**result, "verdict": direction, "levels_per_round": estimate}
