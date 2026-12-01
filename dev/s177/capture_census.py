"""Validate a completed S177 room-log census and summarize saved prices.

The roster JSON gives the pinned policy, budget_seconds, and deals. Each
deal has its canonical deal_key, log path (relative to the roster file), and
round number. Supply the full immutable roster from capture admission.
Each saved price JSONL line is a fallback_draw report or a refusal carrying
deal_key, ply, seat and a nonempty refusal message. Each eligible position
must have exactly one of those. Analysis uses these saved reports.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
from math import isfinite
from pathlib import Path

from dev.s171.census import RELEASE
from dev.s177 import fallback_protocol
from dev.s177.fallback_replay import _cards, _commit, _fallback_pair, _setup_root, _submitted
from shengji import releases
from shengji.harvest.rebuild import engine_level_change
from shengji.rl.replay_log import group_rounds
from shengji.train.data import deal_key
from shengji.train.pv_search_policy import FALLBACK_SCHEMA, RECORD_SCHEMA

_COUNTS = ("completed", "timeout_pre_policy", "timeout_post_policy",
           "fault_pre_policy", "fault_post_policy")


def _index_prices(prices):
    indexed = {}
    for price in prices:
        key, ply, seat = (price[name] for name in ("deal_key", "ply", "seat"))
        fallback_protocol.proposal_seed(key, ply, seat)
        if (key, ply, seat) in indexed:
            raise ValueError("duplicate saved price coordinate")
        indexed[key, ply, seat] = price
    return indexed


def _terminal_matches(root, event):
    points = root.attacker_points
    winner = (1 - root.banker % 2) if points >= 80 else root.banker % 2
    expected = {"attacker_points": points, "kitty_points": root.kitty_bonus,
                "winner_team": winner, "level_change": engine_level_change(points)}
    return (root.phase == "round_end"
            and all(type(event.get(k)) is int and event[k] == v for k, v in expected.items())
            and sorted(_cards(event, "kitty")) == sorted(root.buried))


def _round_census(events, key, policy, budget):
    plays = [event for event in events if event["e"] == "play"]
    ends = [event for event in events if event["e"] == "round_end"]
    if not plays or len(ends) != 1 or events.index(ends[0]) <= events.index(plays[-1]):
        raise ValueError("expected one terminal event after all logged plays")
    root = _setup_root(events, plays[0])
    start = next(event for event in events if event["e"] == "round_start")
    if deal_key(root.deck) != key or start.get("bot_policy") != policy:
        raise ValueError("captured deal or recipe differs from the reserved roster")
    counts = {kind: dict.fromkeys(_COUNTS, 0) for kind in ("lead", "follow")}
    eligible = []
    for ply, play in enumerate(plays):
        if root.phase != "play":
            raise ValueError("logged play arrived after the round completed")
        if type(play.get("seat")) is not int or play["seat"] != root.turn:
            raise ValueError("logged play is off turn")
        kind = "follow" if root.trick.plays else "lead"
        record = play.get("decision")
        if play.get("bot") is not True or not isinstance(record, dict) or record.get("policy") != policy:
            raise ValueError("missing play decision for the pinned recipe")
        if record.get("schema") == RECORD_SCHEMA and record.get("work_complete") is True:
            if sorted(_cards(record, "played")) != sorted(_submitted(play)):
                raise ValueError("completed receipt disagrees with the submitted play")
            category = "completed"
        elif record.get("schema") == FALLBACK_SCHEMA:
            anchor, preferred, reason = _fallback_pair(root, play, policy)
            observed = record.get("budget_seconds")
            if type(observed) not in (float, int) or observed != budget:
                raise ValueError("fallback budget differs from the pinned capture budget")
            after_policy = preferred is not None
            why = "timeout" if reason == "budget" else "fault"
            category = f"{why}_{'post' if after_policy else 'pre'}_policy"
            if category == "timeout_post_policy":
                eligible.append((ply, play["seat"], anchor, preferred, kind))
        else:
            raise ValueError("unrecognized or incomplete play receipt")
        counts[kind][category] += 1
        _commit(root, play)
    if not _terminal_matches(root, ends[0]):
        raise ValueError("logged terminal does not match the complete round replay")
    return len(plays), counts, eligible


def read_census(roster, *, base_dir, prices):
    """Return full call counts and the frozen paired analysis on saved prices."""
    policy, budget = roster["policy"], roster["budget_seconds"]
    if not isinstance(policy, str) or "pfb" not in policy.split("-"):
        raise ValueError("expected the pinned opt-in capture recipe")
    if type(budget) not in (int, float) or not isfinite(budget) or budget <= 0:
        raise ValueError("expected the positive pinned capture budget")
    keys = set()
    logs = defaultdict(dict)
    for deal in roster["deals"]:
        key, round_no = deal["deal_key"], deal["round"]
        fallback_protocol.proposal_seed(key, 0, 0)
        log = (base_dir / deal["log"]).resolve()
        if key in keys or type(round_no) is not int or round_no <= 0 or round_no in logs[log]:
            raise ValueError("duplicate or invalid reserved deal or log round")
        keys.add(key)
        logs[log][round_no] = key

    rows = []
    counts = {kind: dict.fromkeys(_COUNTS, 0) for kind in ("lead", "follow")}
    saved = _index_prices(prices)
    refusals = []
    reference = releases.load(RELEASE)
    packages = reference["packages"]
    for log, rounds in logs.items():
        by_round = group_rounds(str(log))
        captured = {n for n, events in by_round.items() if any(
            e["e"] in ("round_start", "play", "round_end") for e in events)}
        if captured != rounds.keys():
            raise ValueError("completed capture log rounds differ from the reserved roster")
        for round_no, key in rounds.items():
            plays, split, eligible = _round_census(by_round[round_no], key, policy, budget)
            for kind in counts:
                for category in _COUNTS:
                    counts[kind][category] += split[kind][category]
            timeouts = []
            for ply, seat, anchor, preferred, kind in eligible:
                price = saved.pop((key, ply, seat), None)
                if price is None:
                    raise ValueError("eligible timeout is missing its saved price or refusal")
                refusal = price.get("refusal")
                if "refusal" in price:
                    if (not isinstance(refusal, str) or not refusal.strip()
                            or "policy_minus_heuristic" in price):
                        raise ValueError("invalid saved refusal")
                    refusals.append({"deal_key": key, "ply": ply, "seat": seat, "refusal": refusal})
                    timeouts.append({"ply": ply, "seat": seat, "price": None, "refusal": refusal})
                else:
                    if (price.get("round") != round_no
                            or tuple(sorted(_cards(price, "heuristic_anchor"))) != anchor
                            or tuple(sorted(_cards(price, "policy_top"))) != preferred):
                        raise ValueError("saved price actions differ from the logged pair")
                    stage = reference["stages"][kind]
                    belief = stage["worlds"].split(":", 1)[1]
                    if (price.get("release") != RELEASE
                            or price.get("belief_sha256") != packages[belief]["sha256"]
                            or price.get("value_package") != packages[stage["value"]]["sha256"][:8]):
                        raise ValueError("saved price does not identify the R55 reference packages")
                    timeouts.append({"ply": ply, "seat": seat, "price": price})
            rows.append({"deal_key": key, "plays": plays, "post_policy_timeouts": timeouts})
    if saved:
        raise ValueError("saved prices or refusals include a noneligible position")
    return {"calls": counts, "refusals": refusals, **fallback_protocol.summarize(rows)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--roster", type=Path, required=True)
    parser.add_argument("--prices", type=Path, required=True)
    args = parser.parse_args(argv)
    roster = json.loads(args.roster.read_text())
    with args.prices.open() as lines:
        report = read_census(roster, base_dir=args.roster.parent,
                             prices=(json.loads(line) for line in lines))
    print(json.dumps(report, allow_nan=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
