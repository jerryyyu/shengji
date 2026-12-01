"""Predeclared S177 seed and deal-clustered DEV analysis.

Supply one row per completed deal in the full capture, including zero-timeout
deals. Each row has its canonical deal_key, plays (count of all play calls),
and post_policy_timeouts (one record per eligible call, with ply, seat, and its
fallback_draw report as price). Keep a refused decision in the list with
price=None and the original refusal. The affected play fraction includes
agreements and refusals among these eligible calls. The capture caller
verifies the sealed deal roster and complete call census.
"""

from __future__ import annotations

from hashlib import sha256
from math import isfinite
import re

import numpy as np

_DEAL_KEY = re.compile(r"deck:[0-9a-f]{64}")
_REPLICATES = 10_000
_BOOTSTRAP_SEED = 177
_R55_WORLDS = 64


def proposal_seed(key: str, ply: int, seat: int) -> int:
    if not isinstance(key, str) or _DEAL_KEY.fullmatch(key) is None:
        raise ValueError("expected the canonical lowercase deck key")
    if type(ply) is not int or ply < 0 or type(seat) is not int or not 0 <= seat < 4:
        raise ValueError("expected a zero-based play index and seat")
    payload = f"s177-draw-v1/{key}/{ply}/{seat}".encode("ascii")
    return int.from_bytes(sha256(payload).digest()[:8], "big") & (2**63 - 1)


def _price_delta(price, key, ply, seat, seed):
    if (not isinstance(price, dict)
            or (price.get("deal_key"), price.get("ply"), price.get("seat"), price.get("draw_seed"))
            != (key, ply, seat, seed)
            or price.get("reason") != "budget" or price.get("worlds") != _R55_WORLDS):
        raise ValueError("price does not bind the timeout position and its frozen draw")
    h, p, delta = (price.get(field) for field in
                   ("heuristic_value", "policy_value", "policy_minus_heuristic"))
    if any(type(value) not in (int, float) or not isfinite(value) for value in (h, p, delta)) or p - h != delta:
        raise ValueError("invalid paired RT4 prices")
    return delta


def _lower_bound(sums, counts):
    rng = np.random.Generator(np.random.PCG64(_BOOTSTRAP_SEED))
    pooled = np.empty(_REPLICATES)
    # A bounded batch still visits the same PCG64 indices in replicate order.
    for start in range(0, _REPLICATES, 32):
        block = pooled[start:start + 32]
        draws = rng.integers(len(counts), size=(len(block), len(counts)))
        denominator = counts[draws].sum(axis=1)
        if not np.all(denominator):
            return None
        block[:] = sums[draws].sum(axis=1) / denominator
    return float(np.percentile(pooled, 5, method="linear"))


def summarize(deals):
    """Pool paired prices per timeout and resample whole deals by sorted key."""
    if not deals:
        raise ValueError("expected the nonempty completed-deal census")
    sums, counts = [], []
    seen = set()
    plays = unpriced = 0
    for row in sorted(deals, key=lambda row: row["deal_key"]):
        key, total, timeouts = row["deal_key"], row["plays"], row["post_policy_timeouts"]
        proposal_seed(key, 0, 0)
        if key in seen or type(total) is not int or total <= 0 or len(timeouts) > total:
            raise ValueError("expected one complete play census per distinct deal")
        seen.add(key)
        subtotal = 0.0
        plies = set()
        for timeout in timeouts:
            ply, seat = timeout["ply"], timeout["seat"]
            seed = proposal_seed(key, ply, seat)
            if ply in plies or ply >= total:
                raise ValueError("timeout coordinate is duplicated or outside its deal")
            plies.add(ply)
            price = timeout.get("price")
            if price is None:
                unpriced += 1
            else:
                subtotal += _price_delta(price, key, ply, seat, seed)
        plays += total
        sums.append(subtotal)
        counts.append(len(timeouts))

    eligible = sum(counts)
    contributing = sum(count > 0 for count in counts)
    report = {
        "verdict": "WITHHELD",
        "deals": len(deals),
        "plays": plays,
        "post_policy_timeouts": eligible,
        "contributing_deals": contributing,
        "affected_play_fraction": eligible / plays,
        "unpriced_timeouts": unpriced,
        "mean_delta": None,
        "lower_bound": None,
    }
    if unpriced:
        return dict(report, withheld_reason="unpriced_timeout")
    if not eligible:
        return dict(report, withheld_reason="zero_observed_denominator")
    report["mean_delta"] = sum(sums) / eligible
    if contributing < 2:
        return dict(report, withheld_reason="fewer_than_two_contributing_deals")
    lower = _lower_bound(np.asarray(sums), np.asarray(counts))
    if lower is None:
        return dict(report, withheld_reason="zero_bootstrap_denominator")
    return dict(report, lower_bound=lower, verdict="DEV_PASS" if lower > 0 else "DEV_FAIL")
