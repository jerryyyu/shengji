"""Guest publication cadence, independent of the declaration timing verdict."""

import math
import time
from collections.abc import Callable
from itertools import pairwise
from typing import TYPE_CHECKING, Any

import numpy as np

if TYPE_CHECKING:
    from shengji.api.server import Room


class Pace:
    def __init__(self) -> None:
        self.frames: dict[str, tuple[object, list[float]]] = {}

    def observe(self, broadcast: Callable) -> Callable:
        async def publish(room: "Room") -> None:
            await broadcast(room)
            rnd = room.round
            if rnd is None or rnd.phase not in ("deal", "declare"):
                return
            if room.code not in self.frames or self.frames[room.code][0] is not rnd:
                self.frames[room.code] = (rnd, [])
            frames = self.frames[room.code][1]
            # Declarations can cause another broadcast with the same card count.
            count = sum(map(len, rnd.hands))
            if count == len(frames) + 1:
                frames.append(time.monotonic())

        return publish

    def attach(self, log: Callable) -> Callable:
        def emit(room: "Room", kind: str, **fields: object) -> object:
            if kind == "bot_timing" and fields.get("phase") == "bury" and fields.get("acted") and not room.closing:
                # Commit installs the deciding copy under the room lock before timing is logged.
                record = getattr(room.bot, "last_bury_record", None)
                if isinstance(record, dict):
                    fields["bury_model_ids"] = record.get("model_ids")
                    wide = record.get("wide_value")
                    if isinstance(wide, dict):
                        fields["bury_wide_k"] = wide.get("k")
                        fields["bury_worlds"] = wide.get("worlds")
            if kind == "trump" and room.code in self.frames:
                rnd, frames = self.frames.pop(room.code)
                if rnd is room.round and len(frames) == 100 and "deal_seconds" in fields:
                    # Includes final replies and the normal grace window up to trump selection.
                    fields["last_card_to_trump_s"] = time.monotonic() - frames[-1]
                    fields["publication_gaps"] = [b - a for a, b in pairwise(frames)]
            return log(room, kind, **fields)

        return emit


def collect(room: dict[str, Any], row: dict[str, Any]) -> None:
    gaps = row.get("publication_gaps")
    if (
        isinstance(gaps, list)
        and len(gaps) == 99
        and all(type(g) in (int, float) and math.isfinite(g) and g >= 0 for g in gaps)
    ):
        room["publication_gaps"].append(gaps)
        wait = row.get("last_card_to_trump_s")
        if type(wait) in (int, float) and math.isfinite(wait) and wait >= 0:
            room["last_card_to_trump_s"].append(wait)
    else:
        room["missing_deals"] += 1


def summary(reports: list[dict[str, Any]]) -> dict[str, Any]:
    rooms = [room for report in reports for room in report["per_room"]]
    deals = [deal for room in rooms for deal in room.get("publication_gaps", [])]
    gaps = [gap for deal in deals for gap in deal]
    waits = [wait for room in rooms for wait in room.get("last_card_to_trump_s", [])]
    return {
        "deals": len(deals),
        "missing_deals": sum(room.get("missing_deals", 0) for room in rooms),
        "card_gaps": len(gaps),
        "last_card_to_trump_n": len(waits),
        "last_card_to_trump_p99_s": float(np.percentile(waits, 99)) if waits else None,
        "last_card_to_trump_max_s": max(waits, default=None),
        "card_gap_p99_s": float(np.percentile(gaps, 99)) if gaps else None,
        "longest_card_gap_p99_s": float(np.percentile([max(deal) for deal in deals], 99)) if deals else None,
        "first_to_last_card_p99_s": float(np.percentile([sum(deal) for deal in deals], 99)) if deals else None,
    }
