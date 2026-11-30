"""The trump ladder's fixture: the trump order for every trump suit (and no
trump) and every level, read from the engine's ``Ordering``.

The /guides/how-to-play ladder (``gicLadder`` in web/src/guides/interactive.ts,
shared by the build and the page's script) must draw exactly these groups:
every trump card once, highest first, cards of equal strength together.

Usage (from server/): python scripts/seo_stats/ladder_cases.py [OUT.json]
The default output is web/src/guides/__fixtures__/ladders.json.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

SERVER = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SERVER))

from shengji.engine.cards import RANKS, Ordering  # noqa: E402

FIXTURE = SERVER.parent / "web" / "src" / "guides" / "__fixtures__" / "ladders.json"
TRUMPS = ("S", "H", "D", "C", "NT")
SUITS = ("S", "H", "D", "C")


def ladder(trump: str, rank: str) -> list[list[str]]:
    """Every trump card once, grouped by level, highest first; a group's
    cards in suit order S H D C."""
    o = Ordering(None if trump == "NT" else trump, rank)
    cards = ["BJ", "LJ"] + [s + r for s in SUITS for r in RANKS]
    trumps = [c for c in cards if o.is_trump(c)]
    levels = sorted({o.level(c) for c in trumps}, reverse=True)
    return [[c for c in trumps if o.level(c) == lv] for lv in levels]


def build() -> dict[str, list[list[str]]]:
    return {f"{t} {r}": ladder(t, r) for t in TRUMPS for r in RANKS}


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else FIXTURE
    rows = [f" {json.dumps(k)}: {json.dumps(v)}" for k, v in build().items()]
    out.write_text("{\n" + ",\n".join(rows) + "\n}\n", encoding="utf-8")
    print(f"{out}: {len(build())} ladders")


if __name__ == "__main__":
    main()
