"""S171 step 1: how often release 55's last pre-unified call sites decide, on fresh deals, as served.

All four seats are release 55 as served (`served_config.served_env` over the tree's ``fly.toml``,
packages mapped to hash-verified local copies).  The deal protocol is S170's (`round_plan`,
`seat_seed`): a rank-2 first round at deal index % 10 in (0, 3, 5, 8), else a fixed-banker round at
``RANKS[index % 13]`` with banker ``index % 4``.

The instrumentation is read-only.  It never wraps or patches a bot method; it reads what each
decision already publishes (``last_declare_record``, ``last_bury_record``, ``last_decision_record``
and the ``unified`` counters inside it) after the decision returns, and the regret probe solves a
deep copy of the true round.  `play_deal(..., instrument=False)` plays the same deal with no reads
at all; ``test_census.py`` proves the two give identical moves.

Sites (row S171 on the board):

* ``declare``: each declaration chance with an option.  ``unexamined``: the value declaration's gate
  did not admit it, so the heuristic's pass stood without a value call; ``kept``: admitted and the
  heuristic's choice stood; ``overridden``: the value head changed it.
* ``anchor``: each searched play decision with more than one legal move.  Slot 0 of the ballot is the
  heuristic's play (``source`` heuristic) or the ``lead_anchor`` rule's replacement (pair / policy).
  ``picked`` = the final move is slot 0; ``outside_raw_topk`` = picked and slot 0's rank in the RAW
  unified policy scores is beyond K.  That is a proxy, not a causal count: the production admission
  (structural diversity, near-duplicate skips, back-fill) is not replayed, and the record lists only
  the first 256 scores, so on an incomplete listing the rank is a lower bound (counted).
* ``fallback``: a play decision whose search aborted and returned the heuristic anchor.
* ``replies``: greedy-finish reply clones ranked by the unified reply readout vs left to the served
  prior (FT1, 1fa201b2), from the decision record's ``unified`` counters.

Regret kinds (each row says which):

* ``search``: the decision's own value means (unified value head over the sampled worlds), the gap
  between the move played and the counterfactual; selection-biased in the played move's favour.
* ``dd``: perfect-information double dummy on the TRUE remaining hands (compact level solver),
  only where every hand holds <= `DD_MAX_CARDS` cards; signed-level category units for the acting
  team.  It is an optimistic oracle, not imperfect-information regret.

    python dev/s171/census.py run --out DIR --seed0 S --deals N [--workers 3] [--inputs DIR ...] [--plain]
    python dev/s171/census.py summary --out DIR
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import random
import sys
import time
from pathlib import Path

SERVER = Path(__file__).resolve().parents[2] / "server"
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))

RELEASE = 55
SCHEMA = "s171-census-deal-v1"
SEAT_SEED_STRIDE = 16
FIRST_INDICES = (0, 3, 5, 8)
FALLBACK_SCHEMAS = ("pv-search-fallback-v1", "cwv-bury-fallback-v1")
DD_MAX_CARDS = 8
DD_MAX_NODES = 20_000_000
DEFAULT_INPUTS = (str(Path.home() / "fleet/claude-s167d-v1/inputs"), str(Path.home() / "model-vault"))
#: the census block (runs/seed_windows.d/s171-census-2723000000.json): pilot first, then the full census
SEED0 = 2723000000
PILOT_DEALS = 60
#: rule fields of the play record counted per decision when present and truthy
RULE_FIELDS = ("lead_anchor_applied", "tiebreak_applied", "exact_follow_applied",
               "exact_lead_changed", "singleton_challenger_applied", "small_joker_guard_anchor_replaced")


def round_plan(index):
    if index % 10 in FIRST_INDICES:
        return ("first", "2", None)
    from shengji.train.leaf_screen import RANKS
    return ("fixed_banker", RANKS[index % 13], index % 4)


def seat_seed(deal_seed, seat):
    return deal_seed * SEAT_SEED_STRIDE + seat + 7


def served_env(inputs=DEFAULT_INPUTS, overrides=()):
    """Release 55's served environment with its packages mapped to verified local copies."""
    from shengji import releases
    from shengji.eval import served_config
    manifest = releases.load(RELEASE)
    if releases.fly_env() != manifest["env"]:
        raise ValueError(f"fly.toml is not release {RELEASE}'s env")
    paths = {}
    for directory in inputs:
        if Path(directory).is_dir():
            try:
                found = releases.package_paths(manifest, Path(directory))
            except Exception:
                continue
            for key, value in found.items():
                paths.setdefault(key, value)
    if set(paths) != set(manifest["packages"]):
        raise ValueError(f"missing release {RELEASE} packages: {sorted(set(manifest['packages']) - set(paths))}")
    mapped = releases.local_env(manifest, paths)
    maps = {v: mapped[k] for k, v in served_config.fly_env().items() if k in mapped and v != mapped[k]}
    env = served_config.served_env(mappings=maps, overrides=tuple(overrides))
    bad = served_config.unexplained_diff(env, mappings=maps, overrides=tuple(overrides))
    if bad:
        raise ValueError(f"unexplained environment differences: {bad}")
    if not overrides and env["SHENGJI_BOT"] != manifest["bot_name"]:
        raise ValueError("not release 55 as served")
    return env


class Side:
    def __init__(self, env):
        from shengji.eval import served_config
        self.env = dict(env)
        self.name = self.env["SHENGJI_BOT"]
        from shengji.engine import fast
        if fast.is_active() != (self.env.get("SHENGJI_FAST") == "1"):
            raise ValueError("the engine mode is not the served one: export SHENGJI_FAST to match fly.toml "
                             "before shengji is imported")
        with served_config.process_env(self.env):
            built, _ = served_config.build_served_bot(self.env, seed=0, expected_name=self.name)
        if built != self.name:
            raise ValueError(f"built {built!r}, not {self.name!r}")

    def make(self, seed):
        from shengji.ai import registry
        from shengji.eval import served_config
        with served_config.process_env(self.env):
            return registry.make_bot(self.name, seed=seed)


def _cards(action):
    return " ".join(sorted(action))


def _finite(x):
    return x is not None and x == x and abs(x) != float("inf")


def declare_row(rnd, seat, final, options, chosen, record):
    row = dict(seat=seat, final=bool(final), options=len(options),
               dealt=sum(len(h) for h in rnd.hands), declared=bool(chosen))
    if record is None:
        row.update(site="unexamined")
        return row
    row.update(site="overridden" if record.get("changed") else "kept", gate=record.get("gate"),
               evaluated=record.get("evaluated"), heuristic=record.get("heuristic"),
               value_choice=record.get("value_choice"), played=record.get("played"),
               fallback_reason=record.get("fallback_reason"))
    h, b = record.get("heuristic_mean"), record.get("best_mean")
    if _finite(h) and _finite(b):
        # the value head's own estimate (levels) of the best outcome over the heuristic's
        row.update(search_gap=float(b) - float(h))
    return row


def declare_probe(bot, rnd, seat, final):
    """The value declaration the gate skipped, run on deep copies of the bot and the round: the value
    head's best outcome minus PASS (the heuristic's choice), in levels.  The stage draws its worlds
    from a per-decision RNG, so the real bot's streams never move."""
    probe, root = copy.deepcopy(bot), copy.deepcopy(rnd)
    try:
        options = root.declare_options(seat)
        probe._value_declare_decision(root, seat, final, None, options, time.perf_counter(), None, gate="probe")
        rec = probe.last_declare_record or {}
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"[:200]}
    h, b = rec.get("heuristic_mean"), rec.get("best_mean")
    # the stage can abandon without raising: ``evaluated`` False and no finite means
    return dict(value_choice=rec.get("value_choice"), seconds=rec.get("seconds"),
                evaluated=rec.get("evaluated"), fallback_reason=rec.get("fallback_reason"),
                gap=float(b) - float(h) if _finite(h) and _finite(b) else None)


def probe_valid(probe):
    """A completed probe with a finite gap; anything else is a failed probe, never a PASS preference."""
    return (isinstance(probe, dict) and "error" not in probe and probe.get("evaluated") is not False
            and _finite(probe.get("gap")))


def play_row(rnd, seat, record, cards, dd=True):
    """The census row of one play decision, from its published record (read-only)."""
    hand = len(rnd.hands[seat])
    row = dict(seat=seat, hand=hand, leading=not (rnd.trick is not None and rnd.trick.plays),
               max_hand=max(len(h) for h in rnd.hands), played=_cards(cards))
    rec = record or {}
    if rec.get("schema") in FALLBACK_SCHEMAS or not rec.get("work_complete", True):
        row.update(fallback=True, reason=rec.get("reason"))
        if "heuristic_anchor" in rec or "policy_top" in rec:
            anchor, policy = rec.get("heuristic_anchor"), rec.get("policy_top")
            actions = [anchor] if policy is None else [anchor, policy]
            if ("policy_top" not in rec or any(
                    not isinstance(action, list) or not action
                    or not all(isinstance(card, str) and card for card in action)
                    for action in actions)):
                raise ValueError("incomplete fallback witness")
            source = "heuristic" if policy is None else "policy"
            picked = anchor if policy is None else policy
            if (rec.get("fallback_source") != source
                    or _cards(picked) != row["played"]):
                raise ValueError("fallback witness disagrees with the played move")
            row.update(heuristic_anchor=_cards(anchor), policy_top=_cards(policy) if policy else None,
                       fallback_source=source)
        return row
    row["fallback"] = False
    unified = rec.get("unified") or {}
    row.update(reply_rows=unified.get("reply_rows"), reply_left=unified.get("reply_left"),
               value_left=unified.get("value_left"), legal=rec.get("legal_count"), worlds=rec.get("worlds"),
               seconds=rec.get("seconds"))
    row["rules"] = sorted(k for k in RULE_FIELDS if rec.get(k))
    if rec.get("doomed_throw_reselect_from") != rec.get("doomed_throw_reselect_to"):
        row["rules"].append("doomed_throw_reselected")
    admitted = [list(a) for a in rec.get("admitted") or []]
    if not admitted or (rec.get("legal_count") or 0) < 2:
        row["forced"] = True
        return row
    row["forced"] = False
    listing = rec.get("policy_log_odds_listing") or []
    lo_adm = rec.get("policy_log_odds_admitted") or []
    indices = rec.get("admitted_indices") or []
    n_actions = rec.get("actions") or len(listing)
    complete = len(listing) >= n_actions
    k = int(rec.get("k_used") or 8)
    slot0 = lo_adm[0]
    rank0 = 1 + sum(1 for i, v in enumerate(listing) if v > slot0 or (v == slot0 and i < indices[0]))
    # the unified policy's top-1 over the scored set (the listing, plus the admitted when it is cut)
    best_listing = max(range(len(listing)), key=lambda i: (listing[i], -i)) if listing else None
    if best_listing is not None and (complete or listing[best_listing] >= max(lo_adm)):
        top1_cards = None if best_listing not in indices else _cards(admitted[indices.index(best_listing)])
        top1_index = best_listing
    else:
        j = max(range(len(lo_adm)), key=lambda i: lo_adm[i])
        top1_index, top1_cards = indices[j], _cards(admitted[j])
    winner = indices.index(rec["selected_index"]) if rec.get("selected_index") in indices else None
    source = rec.get("lead_anchor_source", "heuristic")
    if rec.get("small_joker_guard_anchor_replaced"):
        source = "small_joker"
    means = rec.get("value_means") or []
    row.update(k=len(admitted), k_used=k, slot0_source=source, slot0_rank=rank0, listing_complete=complete,
               picked=winner == 0, winner=winner, policy_top1_admitted=top1_index in indices,
               played_is_policy_top1=rec.get("selected_index") == top1_index,
               slot0_is_policy_top1=indices[0] == top1_index,
               outside_raw_topk=winner == 0 and rank0 > k)
    alt = None
    if len(means) == len(admitted) and all(_finite(m) for m in means) and len(admitted) > 1:
        alt = 1 + max(range(len(admitted) - 1), key=lambda i: (means[i + 1], -i))
        row.update(v_played=means[winner] if winner is not None else None,
                   v_slot0=means[0], v_alt=means[alt])
        if top1_index in indices:
            row["v_top1"] = means[indices.index(top1_index)]
    if dd and row["max_hand"] <= DD_MAX_CARDS:
        moves = {"played": list(cards)}
        if alt is not None:
            moves["alt"] = admitted[alt]
        if top1_cards is not None:
            moves["top1"] = top1_cards.split(" ")
        moves["slot0"] = admitted[0]
        if len({_cards(m) for m in moves.values()}) > 1:
            row["dd"] = dd_scores(rnd, seat, moves)
    return row


def dd_scores(rnd, seat, moves):
    """``{name: signed level}``: each move solved exactly on the TRUE hands of a deep copy."""
    from shengji.train.pv_exact_follow import _world_scores
    root = copy.deepcopy(rnd)
    names = list(moves)
    try:
        scores, nodes = _world_scores(root, seat, [moves[n] for n in names], (root.hands, root.buried),
                                      DD_MAX_CARDS, DD_MAX_NODES, None, "compact-level",
                                      bool(root.is_attacker(seat)))
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"[:200]}
    return dict(zip(names, scores), nodes=nodes)


def play_deal(deal_seed, seed0, side, *, instrument=True, dd=True):
    """One round of ``side`` in all four seats; ``instrument=False`` makes no reads at all."""
    from shengji.ai.env import observe_committed_play
    from shengji.engine.game import Game
    from shengji.eval import served_config
    from shengji.train.leaf_screen import _game_factory_for
    index = deal_seed - seed0
    kind, rank, fixed = round_plan(index)
    bots = [side.make(seat_seed(deal_seed, s)) for s in range(4)]
    game = Game(random.Random(deal_seed)) if kind == "first" else _game_factory_for(rank, fixed)(random.Random(deal_seed))
    moves, declares, plays = [], [], []
    bury = None
    with served_config.process_env(side.env):
        rnd = game.start_round()
        if rnd.trump_rank != rank or bool(rnd.first_round) != (kind == "first") \
                or (fixed is not None and rnd.banker != fixed):
            raise ValueError(f"round plan {kind, rank, fixed} not realized")

        def declare(seat, final):
            options = rnd.declare_options(seat) if instrument else None
            probe = declare_probe(bots[seat], rnd, seat, final) if instrument and dd and options else None
            cards = bots[seat].decide_declare(rnd, seat, final=final)
            if instrument and options:
                row = declare_row(rnd, seat, final, options, cards,
                                  getattr(bots[seat], "last_declare_record", None))
                if probe is not None and row["site"] == "unexamined":
                    row["probe"] = probe
                declares.append(row)
            moves.append(["declare", seat, bool(final), _cards(cards) if cards else None])
            if cards:
                rnd.declare(seat, cards)

        while rnd.phase == "deal":
            seat, _, _ = rnd.deal_next()
            declare(seat, False)
        for seat in range(4):
            declare(seat, True)
        rnd.finalize_declare()
        banker = rnd.banker
        replies0 = getattr(bots[banker], "unified_reply_served", None) if instrument else None
        buried = bots[banker].decide_bury(rnd, banker)
        moves.append(["bury", banker, _cards(buried)])
        if instrument:
            rec = bots[banker].last_bury_record or {}
            bury = dict(seat=banker, fallback_reason=rec.get("fallback_reason", "missing record"),
                        picked_index=rec.get("picked_index"), candidates=rec.get("candidate_count"),
                        replies_left=(None if replies0 is None else bots[banker].unified_reply_served - replies0))
        rnd.bury(banker, buried)
        trick = 0
        while rnd.phase == "play":
            seat = rnd.turn
            if rnd.trick is None or not rnd.trick.plays:
                trick += 1
            cards = bots[seat].decide_play(rnd, seat)
            if instrument:
                row = play_row(rnd, seat, bots[seat].last_decision_record, cards, dd=dd)
                row["trick"] = trick
                plays.append(row)
            moves.append(["play", seat, _cards(cards)])
            rnd.play(seat, list(cards))
            observe_committed_play(rnd, bots)
        result = game.finish_round()
    out = dict(schema=SCHEMA, seed=deal_seed, round_kind=kind, trump_rank=rank, banker=banker,
               level_change=result.level_change, winner_team=result.winner_team, moves=moves)
    if instrument:
        out.update(declares=declares, bury=bury, plays=plays)
    return out


_SIDE = {}


def _worker(args):
    seed, seed0, out, inputs, instrument = args
    if "side" not in _SIDE:
        _SIDE["side"] = Side(served_env(inputs))
    path = Path(out) / f"{seed}.json"
    if path.exists():
        return seed, "exists"
    started = time.perf_counter()
    try:
        record = play_deal(seed, seed0, _SIDE["side"], instrument=instrument)
        record["seconds"] = round(time.perf_counter() - started, 2)
    except Exception as exc:
        record = dict(schema=SCHEMA, seed=seed, status="fault", error=f"{type(exc).__name__}: {exc}"[:500])
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(record, allow_nan=False, default=str) + "\n")
    tmp.rename(path)
    return seed, record.get("status", "complete")


def run(out, seed0, deals, workers, inputs, block_seed0=SEED0, instrument=True):
    from multiprocessing import get_context
    Path(out).mkdir(parents=True, exist_ok=True)
    jobs = [(s, block_seed0, str(out), tuple(inputs), instrument) for s in range(seed0, seed0 + deals)]
    with get_context("spawn").Pool(workers) as pool:
        for seed, status in pool.imap_unordered(_worker, jobs):
            print(f"{time.strftime('%H:%M:%S')} seed {seed} {status}", flush=True)


# -- summary ------------------------------------------------------------------------------------

def load(out):
    deals = [json.loads(p.read_text()) for p in sorted(Path(out).glob("*.json"))]
    faults = [d for d in deals if d.get("status") == "fault"]
    return [d for d in deals if d.get("status") != "fault"], faults


def cluster_ci(per_deal, *, reps=2000, seed=171):
    """Ratio of sums over deals (``per_deal`` = [(numerator, denominator)]) with a deal-clustered
    percentile bootstrap 95% interval."""
    pairs = [(float(a), float(b)) for a, b in per_deal]
    den = sum(b for _, b in pairs)
    if not pairs or den == 0:
        return None, None, None
    point = sum(a for a, _ in pairs) / den
    rng = random.Random(seed)
    stats = []
    for _ in range(reps):
        draw = [pairs[rng.randrange(len(pairs))] for _ in pairs]
        d = sum(b for _, b in draw)
        if d:
            stats.append(sum(a for a, _ in draw) / d)
    stats.sort()
    return point, stats[int(0.025 * len(stats))], stats[int(0.975 * len(stats)) - 1]


def _ci(pairs):
    point, lo, hi = cluster_ci(pairs)
    return dict(point=point, lo=lo, hi=hi, n=int(sum(b for _, b in pairs)))


def _rate(deals, rows_of, num, den=lambda r: True):
    return _ci([(sum(1 for r in rows_of(d) if den(r) and num(r)), sum(1 for r in rows_of(d) if den(r)))
                for d in deals])


def _mean(deals, rows_of, value, den):
    return _ci([(sum(value(r) for r in rows_of(d) if den(r)), sum(1 for r in rows_of(d) if den(r)))
                for d in deals])


def summarize(deals):
    """Per-site frequencies (share of the site's decisions, deal-clustered 95% CI, ``n`` = decisions)
    and regrets (``search``: the decision's own value means; ``dd``: perfect-information double dummy
    on the true hands, <= 8 cards each), all in signed levels for the acting team."""
    n = len(deals)
    decl = lambda d: d["declares"]
    mid = lambda d: [r for r in d["declares"] if not r["final"]]
    fixed = lambda d: [r for r in d["declares"] if d["round_kind"] == "fixed_banker"]
    first = lambda d: [r for r in d["declares"] if d["round_kind"] == "first"]
    play = lambda d: [r for r in d["plays"] if not r.get("fallback")]
    allp = lambda d: d["plays"]
    searched = lambda r: not r.get("forced")
    heur = lambda r: searched(r) and r["slot0_source"] == "heuristic"
    proxy = lambda r: r["picked"] and r["slot0_rank"] > r["k_used"]
    unexamined = lambda r: r["site"] == "unexamined"
    out = dict(deals=n, first_rounds=sum(d["round_kind"] == "first" for d in deals),
               decisions=dict(declare_chances=sum(len(d["declares"]) for d in deals),
                              plays=sum(len(d["plays"]) for d in deals),
                              searched_multi=sum(1 for d in deals for r in play(d) if searched(r))))
    s = {}
    s["declare"] = {
        "chances_with_an_option_per_round": sum(len(d["declares"]) for d in deals) / n,
        "unexamined": _rate(deals, decl, unexamined),
        "unexamined_first_round": _rate(deals, first, unexamined),
        "unexamined_fixed_banker": _rate(deals, fixed, unexamined),
        "unexamined_mid_deal": _rate(deals, mid, unexamined),
        "kept": _rate(deals, decl, lambda r: r["site"] == "kept"),
        "overridden": _rate(deals, decl, lambda r: r["site"] == "overridden"),
        "unexamined_per_round": sum(1 for d in deals for r in d["declares"] if unexamined(r)) / n,
        "rounds_with_an_override": sum(1 for d in deals if any(r["site"] == "overridden" for r in d["declares"])) / n,
        "declare_fallbacks": sum(1 for d in deals for r in d["declares"] if r.get("fallback_reason")),
        # search: the value head's best outcome over the heuristic's where the heuristic's was kept
        "search_gap_kept": _mean(deals, decl, lambda r: r.get("search_gap", 0.0),
                                 lambda r: r["site"] == "kept" and "search_gap" in r),
        # search: the skipped value declaration (`declare_probe`), best outcome minus PASS, levels
        "probe_attempted": sum(1 for d in deals for r in d["declares"] if unexamined(r) and "probe" in r),
        "probe_valid": sum(1 for d in deals for r in d["declares"] if unexamined(r) and probe_valid(r.get("probe"))),
        "probe_failed": sum(1 for d in deals for r in d["declares"]
                            if unexamined(r) and "probe" in r and not probe_valid(r["probe"])),
        # only completed probes with finite means enter either estimate
        "probe_value_prefers_declaring": _rate(deals, decl, lambda r: r["probe"]["gap"] > 0,
                                               lambda r: unexamined(r) and probe_valid(r.get("probe"))),
        "probe_gap_unexamined": _mean(deals, decl, lambda r: r["probe"]["gap"],
                                      lambda r: unexamined(r) and probe_valid(r.get("probe"))),
        "probe_gap_where_positive": _mean(deals, decl, lambda r: r["probe"]["gap"],
                                          lambda r: unexamined(r) and probe_valid(r.get("probe"))
                                          and r["probe"]["gap"] > 0),
        "search_gain_overridden": _mean(deals, decl, lambda r: r.get("search_gap", 0.0),
                                        lambda r: r["site"] == "overridden" and "search_gap" in r),
    }
    s["anchor"] = {
        "slot0_heuristic": _rate(deals, play, lambda r: r["slot0_source"] == "heuristic", searched),
        "picked": _rate(deals, play, lambda r: r["picked"], searched),
        "picked_heuristic": _rate(deals, play, lambda r: r["picked"] and r["slot0_source"] == "heuristic", searched),
        "heuristic_slot0_in_raw_policy_topK": _rate(deals, play, lambda r: r["slot0_rank"] <= r["k_used"], heur),
        "heuristic_slot0_is_policy_top1": _rate(deals, play, lambda r: r["slot0_is_policy_top1"], heur),
        "picked_not_policy_top1": _rate(deals, play, lambda r: r["picked"] and not r["slot0_is_policy_top1"], searched),
        # raw-policy-rank proxy (module docstring): picked slot 0 ranked beyond K in the raw scores
        "picked_outside_raw_topk": _rate(deals, play, proxy, searched),
        "picked_outside_raw_topk_heuristic": _rate(deals, play, lambda r: proxy(r) and r["slot0_source"] == "heuristic",
                                                   searched),
        "picked_outside_raw_topk_per_round": sum(1 for d in deals for r in play(d) if searched(r) and proxy(r)) / n,
        "listing_incomplete": _rate(deals, play, lambda r: not r["listing_complete"], searched),
        "listing_incomplete_in_proxy": sum(1 for d in deals for r in play(d)
                                           if searched(r) and proxy(r) and not r["listing_complete"]),
        "played_is_policy_top1": _rate(deals, play, lambda r: r["played_is_policy_top1"], searched),
        # search: slot 0's value mean minus the best OTHER move already on the ballot, on proxy hits
        "search_slot0_minus_ballot_alt_proxy": _mean(deals, play, lambda r: r["v_slot0"] - r["v_alt"],
                                                     lambda r: searched(r) and proxy(r) and "v_alt" in r),
        # dd: the same gap (vs a move already on the ballot) solved exactly on the true hands
        "dd_slot0_minus_ballot_alt_proxy": _mean(deals, play, lambda r: r["dd"]["slot0"] - r["dd"]["alt"],
                                                 lambda r: searched(r) and proxy(r) and "alt" in r.get("dd", {})),
        "dd_slot0_minus_ballot_alt_picked": _mean(deals, play, lambda r: r["dd"]["slot0"] - r["dd"]["alt"],
                                lambda r: searched(r) and r["picked"] and "alt" in r.get("dd", {})),
        # dd: the move played minus the unified policy's top-1 (the search over the raw policy)
        "dd_played_minus_policy_top1": _mean(deals, play, lambda r: r["dd"]["played"] - r["dd"]["top1"],
                                             lambda r: searched(r) and "top1" in r.get("dd", {})),
        "dd_errors": sum(1 for d in deals for r in d["plays"] if "error" in r.get("dd", {})),
    }
    s["fallback"] = {"play": _rate(deals, allp, lambda r: r.get("fallback")),
                     "bury": sum(1 for d in deals if (d.get("bury") or {}).get("fallback_reason"))}
    rows = sum(r.get("reply_rows") or 0 for d in deals for r in play(d))
    left = sum(r.get("reply_left") or 0 for d in deals for r in play(d))
    s["replies"] = {"play_reply_rows_unified": rows, "play_reply_clones_ft1": left,
                    "decisions_with_ft1_replies": _rate(deals, play, lambda r: (r.get("reply_left") or 0) > 0),
                    "play_value_positions_left_to_g3": sum(r.get("value_left") or 0 for d in deals for r in play(d)),
                    "bury_ft1_clones": sum((d.get("bury") or {}).get("replies_left") or 0 for d in deals)}
    rules = {}
    for d in deals:
        for r in play(d):
            for k in r.get("rules", []):
                rules[k] = rules.get(k, 0) + 1
    s["rules_applied"] = {k: dict(count=v, per_round=v / n) for k, v in sorted(rules.items())}
    s["latency"] = {"play_seconds_max": max(((r.get("seconds") or 0) for d in deals for r in play(d)), default=None)}
    out["sites"] = s
    return out


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--out", required=True)
    r.add_argument("--seed0", type=int, default=SEED0)
    r.add_argument("--deals", type=int, default=PILOT_DEALS)
    r.add_argument("--workers", type=int, default=3)
    r.add_argument("--inputs", action="append", default=None)
    r.add_argument("--plain", action="store_true", help="no census reads: the moves only (identity check)")
    m = sub.add_parser("summary")
    m.add_argument("--out", required=True)
    a = p.parse_args(argv)
    if a.cmd == "run":
        # the served engine (fly.toml SHENGJI_FAST); read at import, so set before the workers start
        os.environ.setdefault("SHENGJI_FAST", "1")
        if not (SEED0 <= a.seed0 and a.seed0 + a.deals <= SEED0 + 1000):
            raise SystemExit("seeds outside the s171-census block")
        run(a.out, a.seed0, a.deals, a.workers, a.inputs or DEFAULT_INPUTS, instrument=not a.plain)
    else:
        deals, faults = load(a.out)
        print(json.dumps(dict(summarize(deals), faults=len(faults)), indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
