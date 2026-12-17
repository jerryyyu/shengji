"""A bounded record of the views a house bot could not rebuild a round from.

``view_to_round`` must find a world for every view the table sends; one it
misses costs the game its rating. With ``SHENGJI_LADDER_DUMP_DIR`` set, each
miss writes one JSON file there: the seat's view, the game id, round number
and round seed, and the true round (every hand, the kitty, the burial and the
deck), so the miss can be replayed offline and the constraint that rejected
the true deal found. Bot ids and names are replaced by seat labels, so a
file names no registrant. A file holds a live game's hidden cards, so only
the server's own user may read it: a directory the dump creates is 0700 and
every file is created 0600, whatever the umask. At most ``MAX_DUMPS`` files
are kept; later misses are only counted in the log. Unset, nothing is
written.
"""
from __future__ import annotations

import json
import logging
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ..engine.round import Round

log = logging.getLogger(__name__)

DUMP_DIR_ENV = "SHENGJI_LADDER_DUMP_DIR"
MAX_DUMPS = 20
PREFIX = "unreconstructable-"


def _redacted(view: Mapping[str, Any]) -> dict[str, Any]:
    seats = [{**s, "bot_id": f"seat{s['seat']}", "name": f"seat{s['seat']}"} for s in view["seats"]]
    return {**view, "seats": seats}


def _truth(rnd: Round) -> dict[str, Any]:
    return {"phase": rnd.phase, "banker": rnd.banker, "hands": [list(h) for h in rnd.hands],
            "kitty": list(rnd.kitty), "buried": list(rnd.buried), "deck": list(rnd.deck)}


def dump_unreconstructable(view: Mapping[str, Any], rnd: Round, *, round_no: int, round_seed: int,
                           env: Mapping[str, str] | None = None) -> Path | None:
    """Write one miss when the dump directory is set and holds fewer than
    ``MAX_DUMPS`` files; the path written, else None. A write that fails is
    logged and dropped: the record never stops the table."""
    root = (os.environ if env is None else env).get(DUMP_DIR_ENV, "")
    if not root:
        return None
    try:
        folder = Path(root)
        if not folder.exists():
            folder.mkdir(parents=True)
            folder.chmod(0o700)
        if sum(1 for _ in folder.glob(f"{PREFIX}*.json")) >= MAX_DUMPS:
            log.warning("ladder dump full, not recorded game=%s rev=%s", view["game_id"], view["rev"])
            return None
        path = folder / f"{PREFIX}{view['game_id']}-r{round_no}-v{view['rev']}-s{view['you']}.json"
        record = {"game_id": view["game_id"], "round_no": round_no, "round_seed": str(round_seed),
                  "rev": view["rev"], "seat": view["you"], "view": _redacted(view), "truth": _truth(rnd)}
        part = path.with_suffix(".part")
        part.unlink(missing_ok=True)
        fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as out:
            json.dump(record, out, sort_keys=True)
        part.replace(path)
    except OSError:
        log.exception("ladder dump not written game=%s", view.get("game_id"))
        return None
    log.warning("ladder dump written path=%s", path)
    return path
