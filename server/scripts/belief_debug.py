"""Debug one logged belief-proposal decision.

Reads a decision recorded under ``SHENGJI_PV_BELIEF_LOG`` (`train.pv_search_policy`)
from a room log (``logs/<ROOM>.jsonl``: the ``decision`` of a bot ``play`` event)
or from a trajectory shard (``action_values.belief`` of a pv-search row), rebuilds
the decision state, and prints

* the logged summary and, per hidden card, the model's receiver marginals
  (dequantised from ``belief_snapshot``) beside the receiver that truly held each
  unknown copy (the deal is in the log), with the copy-mean probability and
  cross-entropy the model gave the truth;
* with ``--belief-package``, the regenerated proposal: the marginals recomputed
  (their largest difference from the snapshot, in 1/255 steps), and the worlds
  redrawn from ``belief_seed`` through the served history-legal loop, checked
  against the logged counts (``belief_proposed``, ``history_rejections``,
  ``history_fallback_worlds``).  Worlds filled by production's draw after the
  attempt cap come from the sampler stream, which is not logged: the tool says
  how many there were. Verified base draws report copy-weighted true-holder
  mass before projection, after projection, and after history filtering.

Usage (from ``server/``):
  uv run python scripts/belief_debug.py --log ../logs/ABCD.jsonl --list
  uv run python scripts/belief_debug.py --log ../logs/ABCD.jsonl --round 3 --ply 41 \
      --belief-package ~/Projects/shengji-wt/pkg/s17long-e2-763b5e05.npz
  uv run python scripts/belief_debug.py --shard cluster-000000.jsonl --line 17
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from shengji.ai import belief_numpy as bn  # noqa: E402
from shengji.ai.refusal import Refusal  # noqa: E402

RECEIVERS = ("next", "partner", "prev", "kitty")
#: the probability floor for a quantised zero in the cross-entropy (half a step)
FLOOR = 0.5 / bn.SNAPSHOT_SCALE


class BeliefDebugError(ValueError):
    pass


class PinConflict(BeliefDebugError):
    """A pinned receiver holds fewer copies than the decision requires."""


def refusals_of(fields) -> list[Refusal]:
    return [Refusal(int(s), tuple(a), tuple(f), int(t))
            for s, a, f, t in fields.get("belief_refusals") or []]


# --------------------------------------------------------------- sources

def room_log_decisions(path):
    """Yield ``(round_no, ply, rnd_before, seat, decision)`` for every bot play
    event of the log whose decision carries a belief log, ``rnd_before`` the
    state the bot decided in (a fresh copy per decision)."""
    import copy
    from shengji.rl.replay_log import group_rounds, rebuild_round
    for round_no, events in sorted(group_rounds(str(path)).items()):
        rnd = rebuild_round(events)
        if rnd is None:
            continue
        ply = 0
        for e in events:
            if e["e"] != "play" or rnd.phase != "play":
                continue
            decision = e.get("decision") or {}
            if e.get("bot") and "belief_seed" in decision:
                yield round_no, ply, copy.deepcopy(rnd), int(e["seat"]), decision
            # a failed throw replays as attempted, so the engine posts its notice
            rnd.play(int(e["seat"]), list(e.get("attempted_cards") or e["cards"]))
            ply += 1


def room_log_decision(path, round_no: int, ply: int):
    for r, p, rnd, seat, decision in room_log_decisions(path):
        if r == round_no and p == ply:
            return rnd, seat, decision
    raise BeliefDebugError(f"no logged belief decision at round {round_no} ply {ply}")


def shard_decision(path, line: int):
    from shengji.harvest.rebuild import state_for_record
    with open(path) as fh:
        for i, raw in enumerate(fh):
            if i == line:
                record = json.loads(raw)
                break
        else:
            raise BeliefDebugError(f"{path} has no line {line}")
    fields = shard_fields(record)
    return state_for_record(record), int(record["seat"]), fields


def shard_fields(record):
    av = record.get("action_values") or {}
    belief = dict(av.get("belief") or {})
    if not belief:
        serving = (record.get("allocation") or {}).get("serving_decision") or {}
        if "belief_seed" in serving:
            return serving
    if "belief_seed" not in belief:
        raise BeliefDebugError("the row carries no belief log")
    if "belief_proposal" not in belief and "policy" in record:
        belief["policy"] = record["policy"]
    if "worlds" not in belief:
        # the belief draw width: the widest selection pass, else the priced worlds
        allocation = record.get("allocation") or {}
        width = max(allocation.get("selection_worlds") or [], default=0)
        if not width:
            width = av.get("worlds")
        belief["worlds"] = width
    return belief


# --------------------------------------------------------------- analysis

def _inputs_for_fields(rnd, seat: int, fields) -> dict:
    refusals = refusals_of(fields)
    mem = bn.belief_memory(rnd, seat, refusals, declarations=fields.get("belief_declarations") == 1)
    return bn.decision_inputs(rnd, seat, refusals, mem=mem)


def truth_counts(rnd, seat: int, inp) -> np.ndarray:
    """(54, 4): per card, the UNKNOWN copies each receiver truly holds (the
    pinned copies ``K`` removed), from the deal the log carries."""
    return _unknown_counts(rnd.hands, rnd.buried, seat, inp)


def _unknown_counts(hands, buried, seat, inp):
    from shengji.rl.encode import CARD_INDEX
    T = np.zeros((bn.N_CARDS, bn.N_RECV), np.int64)
    for rel in (1, 2, 3):
        for code in hands[(seat + rel) % 4]:
            T[CARD_INDEX[code], rel - 1] += 1
    if bool(np.asarray(inp["M"])[:, 3].any()) or int(inp["sizes"][3]) > 0:
        for code in buried or ():
            T[CARD_INDEX[code], 3] += 1
    U = T - np.asarray(inp["K"], np.int64)
    if not np.array_equal(U.sum(-1), np.asarray(inp["n_c"])):
        raise BeliefDebugError("the deal does not match the decision's hidden copies")
    if (U < 0).any():
        missing = int(-U[U < 0].sum())
        label = "pinned copy" if missing == 1 else "pinned copies"
        raise PinConflict(f"the deal contradicts {missing} {label}")
    return U


def truth_report(P: np.ndarray, U: np.ndarray) -> dict:
    """The copy-mean probability the marginals gave the true receiver, the
    cross-entropy in bits, and the copies the model found least likely."""
    copies = int(U.sum())
    if copies == 0:
        return {"copies": 0}
    mass = float((U * P).sum() / copies)
    xent = float(-(U * np.log2(np.maximum(P, FLOOR))).sum() / copies)
    worst = sorted(((float(P[c, r]), c, r) for c, r in zip(*np.nonzero(U))))[:8]
    return {"copies": copies, "true_mass": round(mass, 4), "cross_entropy_bits": round(xent, 4),
            "worst": worst}


def regenerate(model, rnd, seat: int, fields, worlds: int, *, proposal_type=None, recover=None):
    """The proposal rebuilt from the logged seed and its worlds redrawn through
    the history loop; returns ``(proposal, worlds, stats, fill)``.

    A versioned draw requires the caller's matching research proposal type.
    """
    from shengji.ai.history_legality import draw_constraints, sample_worlds_history_legal
    from shengji.ai.mcbot import MCBot
    from shengji.ai.memory import Memory
    constraints_field = "belief_draw_constraints"
    version = getattr(proposal_type, "DRAW_CONSTRAINTS_VERSION", None)
    constraints = fields.get(constraints_field)
    if constraints_field in fields or version is not None:
        if (version is None or not isinstance(constraints, dict)
                or constraints.get("version") != version):
            raise BeliefDebugError("unsupported belief draw constraints")
        if "belief_receiver_exclusions" not in fields:
            raise BeliefDebugError("versioned belief receipt is missing receiver exclusions")
    if "belief_proposal" in fields:
        proposal = fields["belief_proposal"]
        if proposal not in (bn.PROPOSAL, bn.PROPOSAL_CAPACITY, bn.PROPOSAL_FAITHFUL):
            raise BeliefDebugError(f"unknown belief proposal {proposal!r}")
        capacity = proposal == bn.PROPOSAL_CAPACITY
        faithful = proposal == bn.PROPOSAL_FAITHFUL
    else:
        # Legacy records can identify capacity draws through their policy name.
        policy = fields.get("policy")
        served = isinstance(policy, str) and policy.startswith("pv-search-")
        capacity = served and "-bw-bwc-" in policy
        faithful = served and "-bw-bwf-" in policy
    refusals = refusals_of(fields)
    declarations = fields.get("belief_declarations") == 1
    throws = "history_throw_events" in fields
    valid_fill = "history_valid_worlds" in fields
    exclusion_field = "belief_receiver_exclusions"
    options = {}
    if exclusion_field in fields:
        if (version is None and not (faithful and valid_fill)) or fields[exclusion_field] is None:
            raise BeliefDebugError("unexpected belief receiver exclusions")
        options["replay_receiver_exclusions"] = fields[exclusion_field]
    try:
        factory = bn.BeliefProposal if proposal_type is None else proposal_type
        propose = factory(model, rnd, seat, refusals, seed=int(fields["belief_seed"]),
                          batch=worlds, forbidden=draw_constraints(rnd, seat),
                          capacity=capacity, declarations=declarations,
                          prep_telemetry="belief_prep_slow" in fields,
                          faithful=faithful, **options)
    except bn.BeliefNumpyError as exc:
        raise BeliefDebugError(str(exc)) from exc
    if version is not None and json.dumps(constraints, sort_keys=True) != json.dumps(
            propose.draw_constraints_receipt(), sort_keys=True):
        raise BeliefDebugError("belief draw constraints do not match public history")
    if options:
        if not propose.M[truth_counts(rnd, seat, propose.inp) > 0].all():
            raise BeliefDebugError("belief draw mask excludes the true deal")
    elif faithful and valid_fill and (refusals or throws):
        # Several revisions use the same proposal ID and log pre-mask
        # marginals. Matching rejection counters cannot identify the draw.
        conditioned = propose.M.copy()
        bn.apply_draw_conditioning(propose.inp, conditioned, rnd, seat, refusals,
                                   singles=True, throws=throws)
        if not np.array_equal(conditioned, propose.M):
            raise BeliefDebugError("legacy belief receipt is missing receiver exclusions")
    sampler = MCBot(seed=0)
    mem = Memory(rnd, seat, own_kitty=getattr(sampler, "BANKER_KITTY", True))
    if declarations:
        from shengji.ai.declaration_pins import pin_prior_declarations
        pin_prior_declarations(mem, rnd, seat)
    drawn, _attempts, stats = sample_worlds_history_legal(
        sampler, rnd, seat, worlds, refusals, mem=mem, propose=propose, constrain=True,
        throws=throws, proposal_caps="history_cap_rejected" in fields, valid_fill=valid_fill,
        **({"recover": recover} if recover is not None else {}))
    return propose, drawn, stats, int(stats["history_fill_worlds"])


def accepted_from_proposal(propose, stats) -> int:
    """The worlds the proposal supplied: every proposal draw is either rejected
    (refusal or history test) or accepted; the rest were filled by production's
    draw from the sampler stream."""
    return (int(propose.drawn) - int(stats.get("history_rejections", 0))
            - int(stats.get("refusal_rejections", 0))
            - int(stats.get("history_throw_rejections", 0))
            - int(stats.get("history_cap_rejected", 0)))


#: the logged counters a replay must reproduce; a counter the source did not
#: log is reported as None (never compared with a default)
REPLAY_CHECKS = ("belief_proposed", "history_rejections", "history_fallback_worlds",
                 "history_throw_events", "history_throw_rejections", "history_cap_rejected",
                 "history_unchecked_worlds", "history_fill_worlds", "refusal_rejections",
                 "history_valid_worlds", "history_resampled_worlds")


def replay_checks(fields, propose, stats) -> dict:
    """Per logged counter: does the replay reproduce it (None: not logged)."""
    got = {**stats, "belief_proposed": int(propose.drawn)}
    return {k: (None if k not in fields else got.get(k, 0) == fields[k]) for k in REPLAY_CHECKS}


def world_truth_agreement(drawn, rnd, seat: int) -> list[float]:
    """Per world, the fraction of the other seats' cards placed with their true holder."""
    from collections import Counter
    total = sum(len(rnd.hands[s]) for s in range(4) if s != seat)
    out = []
    for hands, _buried in drawn:
        hit = sum(sum((Counter(hands[s]) & Counter(rnd.hands[s])).values())
                  for s in range(4) if s != seat)
        out.append(hit / total if total else 1.0)
    return out


# --------------------------------------------------------------- printing

def delivered_last_card_fidelity(proposal, delivered_counts, worlds: int, seed: int):
    """Score the plain draw's last card type using the worlds delivered to search.

    Reconstruct the shared plain allocation order from the proposal seed even
    when the candidate pools batches with different orders. A card type can
    have two unknown copies, so report multiplicity and receiver support.
    """
    copies = np.asarray(proposal.inp["n_c"], dtype=np.int64)
    card_types = np.repeat(np.arange(len(copies)), copies)
    if not len(card_types):
        return None
    order = np.random.default_rng(seed).permutation(len(card_types))
    first, card = card_types[order[0]], card_types[order[-1]]
    count = int(copies[card])
    holders = np.asarray(delivered_counts[card])
    if worlds < 1 or holders.sum() != worlds * count or (holders < 0).any():
        raise BeliefDebugError("delivered worlds disagree on the last card's copy count")
    tv = float(0.5 * np.abs(proposal.Q[card] - holders / (worlds * count)).sum())
    return {"card": _code(card), "unknown_copies": count,
            "feasible_holders": int(np.asarray(proposal.M[card]).sum()),
            "first_unknown_copies": int(copies[first]),
            "first_feasible_holders": int(np.asarray(proposal.M[first]).sum()), "tv": tv}


def draw_fidelity(proposal, drawn, seat, truth, *, seed=None):
    """Compare projected and delivered true-holder mass over residual copies."""
    copies = truth.sum(axis=1)
    total = int(copies.sum())
    if not total:
        return None
    delivered_counts = np.zeros_like(truth, dtype=np.int64)
    for hands, buried in drawn:
        delivered_counts += _unknown_counts(hands, buried, seat, proposal.inp)
    counts = delivered_counts / len(drawn)
    delivered = np.divide(counts, copies[:, None], out=np.zeros_like(counts),
                          where=copies[:, None] > 0)
    projected_mass = float((truth * proposal.Q).sum() / total)
    delivered_mass = float((truth * delivered).sum() / total)
    fidelity = {"hidden_copies": total, "worlds": len(drawn),
                "model_true_mass": float((truth * proposal.P).sum() / total),
                "projected_true_mass": projected_mass, "delivered_true_mass": delivered_mass,
                "projected_minus_delivered": projected_mass - delivered_mass,
                "copy_weighted_tv": float(np.abs(copies[:, None] * proposal.Q - counts).sum() / (2 * total))}
    if seed is not None:
        fidelity["delivered_last_card"] = delivered_last_card_fidelity(
            proposal, delivered_counts, len(drawn), seed)
    return fidelity


def replay_metadata_matches(drawn, fields, snapshot_diff, checks):
    return bool(drawn and fields.get("worlds") == len(drawn)
                and not snapshot_diff and checks["belief_proposed"] and checks["history_fill_worlds"]
                and False not in checks.values())


def base_draw_matches(drawn, stats, fields, snapshot_diff, checks):
    return not stats["history_fill_worlds"] and replay_metadata_matches(
        drawn, fields, snapshot_diff, checks)


def _code(i: int) -> str:
    return bn._codes()[i]


def report(rnd, seat: int, fields, *, model=None, out=None) -> dict:
    out = sys.stdout if out is None else out
    inp = _inputs_for_fields(rnd, seat, fields)
    P = bn.decode_snapshot(fields["belief_snapshot"])
    U = truth_counts(rnd, seat, inp)
    truth = truth_report(P, U)
    print(f"seat {seat}  trick {len(rnd.history)}  seed {fields['belief_seed']}", file=out)
    print("logged: " + ", ".join(f"{k}={fields.get(k)}" for k in (
        "belief_fallback", "belief_proposed", "belief_ms", "belief_entropy_bits",
        "belief_top_mass", "belief_hidden_copies", "history_rejections",
        "history_fallback_worlds")), file=out)
    print(f"truth: {truth.get('copies')} unknown copies, mean p(true receiver) "
          f"{truth.get('true_mass')}, cross-entropy {truth.get('cross_entropy_bits')} bits",
          file=out)
    print(f"{'card':>5} {'n':>2} " + " ".join(f"{r:>7}" for r in RECEIVERS) + "  truth", file=out)
    for c in np.flatnonzero(P.sum(-1) > 0):
        held = ",".join(f"{RECEIVERS[r]}x{U[c, r]}" for r in range(4) if U[c, r])
        print(f"{_code(c):>5} {int(inp['n_c'][c]):>2} "
              + " ".join(f"{P[c, r]:7.3f}" for r in range(4)) + f"  {held}", file=out)
    if truth.get("worst"):
        print("least likely truths: " + ", ".join(
            f"{_code(c)}@{RECEIVERS[r]} p={p:.3f}" for p, c, r in truth["worst"]), file=out)
    result = {"truth": truth}
    if model is not None:
        worlds = int(fields.get("worlds") or 64)
        propose, drawn, stats, fill = regenerate(model, rnd, seat, fields, worlds)
        diff = int(np.abs(np.rint(np.asarray(propose.P) * bn.SNAPSHOT_SCALE)
                          - np.rint(P * bn.SNAPSHOT_SCALE)).max())
        checks = replay_checks(fields, propose, stats)
        agree = world_truth_agreement(drawn, rnd, seat)
        print(f"regenerated: snapshot max diff {diff}/255; {len(drawn)} worlds, "
              f"{fill} filled from the unlogged sampler stream; counts match (None = not logged): "
              f"{checks}", file=out)
        print(f"worlds vs truth: placed-correctly fraction mean {np.mean(agree):.3f} "
              f"min {min(agree):.3f} max {max(agree):.3f}", file=out)
        fidelity = (draw_fidelity(propose, drawn, seat, U, seed=int(fields["belief_seed"]))
                    if base_draw_matches(drawn, stats, fields, diff, checks) else None)
        result["draw_fidelity"] = fidelity
        print("draw fidelity: " + json.dumps(fidelity, allow_nan=False), file=out)
        result.update(snapshot_diff=diff, fill=fill, checks=checks, worlds=drawn,
                      agreement=agree)
    return result


def _list_log(path: str) -> int:
    status = 0
    for round_no, ply, rnd, seat, d in room_log_decisions(path):
        truth = {}
        if "belief_snapshot" in d:
            inp = _inputs_for_fields(rnd, seat, d)
            snapshot = bn.decode_snapshot(d["belief_snapshot"])
            try:
                counts = truth_counts(rnd, seat, inp)
            except PinConflict as exc:
                print(f"round {round_no} ply {ply} seat {seat} unscorable ({exc})")
                status = 1
                continue
            truth = truth_report(snapshot, counts)
        print(f"round {round_no} ply {ply} seat {seat} entropy {d.get('belief_entropy_bits')} "
              f"p(truth) {truth.get('true_mass')} xent {truth.get('cross_entropy_bits')}")
    return status


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--log", help="a room log (logs/<ROOM>.jsonl)")
    src.add_argument("--shard", help="a trajectory shard (JSONL)")
    ap.add_argument("--round", type=int, help="room log: the round number")
    ap.add_argument("--ply", type=int, help="room log: the play's index within the round (0-based)")
    ap.add_argument("--line", type=int, help="shard: the row's line (0-based)")
    ap.add_argument("--list", action="store_true", help="list room decisions and exit 1 if any pins contradict the deal")
    ap.add_argument("--belief-package", help="the belief package, to regenerate the worlds")
    ap.add_argument("--belief-sha256", help="its sha256 (checked when given)")
    args = ap.parse_args(argv)
    if args.list:
        if not args.log:
            ap.error("--list reads a room log")
        return _list_log(args.log)
    if args.log:
        if args.round is None or args.ply is None:
            ap.error("--log needs --round and --ply (or --list)")
        rnd, seat, fields = room_log_decision(args.log, args.round, args.ply)
    else:
        if args.line is None:
            ap.error("--shard needs --line")
        rnd, seat, fields = shard_decision(args.shard, args.line)
    if "belief_snapshot" not in fields:
        raise BeliefDebugError("the decision fell back: no snapshot (seed "
                               f"{fields.get('belief_seed')}, error {fields.get('belief_error')})")
    model = None
    if args.belief_package:
        model = bn.load_belief_numpy(args.belief_package, args.belief_sha256)
    report(rnd, seat, fields, model=model)
    return 0


if __name__ == "__main__":
    sys.exit(main())
