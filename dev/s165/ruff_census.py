"""Count mixed-tractor ruff opportunities in a saved Fly game snapshot."""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re

from shengji import releases
from shengji.ai.heuristic import HeuristicBot
from shengji.engine.cards import Ordering, TRUMP
from shengji.engine.combos import decompose
from shengji.engine.legal import IllegalPlay, beats, suit_cards
from shengji.engine.round import actual_play_after
from shengji.rl.replay_log import rebuild_round

from dev.s165.r55_ballot_witness import ruff_anchor


def files_for(manifest):
    """One immutable match per JSONL basename in this cumulative snapshot."""
    rows = {}
    for line in manifest.read_text().splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  ([A-Za-z0-9_-]+[.]jsonl)", line)
        if not match:
            raise ValueError("invalid Fly snapshot entry")
        digest, name = match.groups()
        if name in rows:
            raise ValueError("duplicate room in Fly snapshot")
        rows[name] = digest
    return rows


def policy_labels():
    return {manifest["bot_name"]: f"R{manifest['release']}"
            for path in sorted(releases.RELEASES_DIR.glob("r*.json"))
            for manifest in [releases.load(path)]}


def policy(play, timings, start, labels):
    if play.get("bot") is False:
        return "human"
    decision = play.get("decision") or {}
    name = decision.get("policy") or timings.get(play["seat"]) or start.get("bot_policy")
    return labels.get(name, name) if name else "unknown"


def replay_opportunities(events, plays, targets, player_stats, counts):
    heuristic = HeuristicBot()
    evidence = defaultdict(Counter)
    try:
        rnd = rebuild_round(events)
        if rnd is None:
            counts["candidate_rounds_missing_setup"] += 1
            return
        for index, (row, label) in enumerate(plays[:max(targets) + 1]):
            seat, actual = row["seat"], row["cards"]
            if rnd.turn != seat:
                raise ValueError("logged play was off-turn")
            if index in targets:
                result = evidence[label]
                result["nontrump_multi_component_follows_replayed"] += 1
                incumbent, suit, top = heuristic._current_winner(rnd)
                hand = rnd.hands[seat]
                lead = rnd.trick.plays[0].cards
                if incumbent % 2 != seat % 2 and suit != TRUMP and not suit_cards(hand, suit, rnd.ordering):
                    result["void_against_nontrump_opponent"] += 1
                    baseline = heuristic.decide_play(rnd, seat)
                    alternative = ruff_anchor(heuristic, rnd, seat, baseline)
                    if alternative != baseline:
                        result["exact_anchor_replacements"] += 1
                        result["replacements_on_logged_nonwinning_play"] += int(
                            not beats(actual, lead, suit, top, rnd.ordering)[0])
                        decision = row.get("decision") or {}
                        admitted = decision.get("admitted")
                        if admitted is not None:
                            result["replacements_with_recorded_ballot"] += 1
                            if not any(beats(action, lead, suit, top, rnd.ordering)[0] for action in admitted):
                                result["replacements_with_no_winner_in_ballot"] += 1
                                result["missing_winners_on_capped_enumeration"] += int(
                                    decision.get("legal_complete") is False)
            previous = rnd.last_trick
            rnd.play(seat, actual)
            if Counter(actual_play_after(rnd, seat, previous)) != Counter(actual):
                raise ValueError("engine substituted the logged play")
    except (IllegalPlay, ValueError, KeyError, IndexError):
        counts["candidate_rounds_replay_rejected"] += 1
    else:
        for label, stats in evidence.items():
            player_stats[label].update(stats)


def count_round(events, labels, counts, player_stats):
    start = next((e for e in events if e["e"] == "round_start"), None)
    trump = next((e for e in events if e["e"] == "trump"), None)
    plays = [e for e in events if e["e"] == "play"]
    if not plays:
        return
    if not start or not trump:
        counts["play_rounds_missing_setup"] += 1
        return
    tricks = [e for e in events if e["e"] == "trick"]
    if (len(tricks) != len(plays) // 4
            or any([(p["seat"], p["cards"]) for p in completed["plays"]] !=
                   [(p["seat"], p["cards"]) for p in plays[4*i:4*i+4]]
                   for i, completed in enumerate(tricks))):
        counts["play_rounds_trick_mismatch"] += 1
        return
    timings = {e["seat"]: e["policy"] for e in events if e["e"] == "bot_timing" and e.get("policy")}
    ordering = Ordering(None if trump["suit"] in ("", "NT") else trump["suit"], trump["rank"])
    labelled = [(play, policy(play, timings, start, labels)) for play in plays]
    targets = set()
    counts["rounds_with_aligned_plays"] += 1
    counts["completed_rounds"] += any(e["e"] == "round_end" for e in events)
    counts["completed_tricks"] += len(tricks)
    for index, (play, label) in enumerate(labelled):
        stats = player_stats[label]
        if index % 4 == 0:
            stats["leads"] += 1
            cards = play["cards"]
            nontrump = ordering.eff_suit(cards[0]) != TRUMP
            components = decompose(cards, ordering).components if len(cards) > 1 else ()
            mixed = len(components) > 1
            runs = {component.pair_len for component in components if component.pair_len >= 2}
            mixed_tractor = sum(component.pair_len >= 2 for component in components) >= 2
            stats["multi_component_leads"] += int(mixed)
            stats["mixed_tractor_leads"] += int(mixed_tractor)
            stats["unequal_tractor_leads"] += int(len(runs) >= 2)
        else:
            stats["follows"] += 1
            stats["multi_component_follows"] += int(mixed)
            stats["mixed_tractor_follows"] += int(mixed_tractor)
            if mixed and nontrump:
                targets.add(index)
    if targets:
        counts["candidate_rounds"] += 1
        replay_opportunities(events, labelled, targets, player_stats, counts)


def count_snapshot(manifest, directory):
    labels = policy_labels()
    counts = Counter()
    stats = defaultdict(Counter)
    entries = files_for(manifest)
    for name, digest in entries.items():
        path = directory / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"not a regular snapshot input: {name}")
        raw = path.read_bytes()
        if sha256(raw).hexdigest() != digest:
            raise ValueError(f"Fly snapshot checksum differs for {name}")
        rounds = defaultdict(list)
        for line in raw.splitlines():
            if line:
                row = json.loads(line)
                rounds[row["round"]].append(row)
        counts["files"] += 1
        for events in rounds.values():
            count_round(events, labels, counts, stats)
    total = Counter()
    for player in stats.values():
        total.update(player)
    return {"counts": counts, "all": total, "by_policy": dict(stats)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--logs-dir", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(count_snapshot(args.manifest, args.logs_dir), sort_keys=True))
