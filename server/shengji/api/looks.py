"""The companion looks: which exist, which are sold, what unlocks the rest,
and the free one an account or a guest is given. ``accounts`` stores and
serves them; ``web/src/companion/look.ts`` mirrors them by hand."""
from __future__ import annotations

# Companions a player may equip, each with its colours in the order the
# Collection lists them. A look travels as ``"<companion>/<colour>"``; an
# account that chose nothing is given a free one (``first_look``), a
# guest shows one drawn from its device key (``guest_look``), and the app's own
# new account keeps that guest's (``kept_look``). The
# client's ``web/src/companion/palette.ts`` (the Tractor) and
# ``storePalette.ts`` (every other companion) draw each colour.
LOOKS: dict[str, tuple[str, ...]] = {
    "tractor": ("red", "green", "blue", "yellow", "orange", "jade", "porcelain", "ink"),
    "bun": ("plain", "custard", "taro", "peach"),
    "chick": ("yellow", "cream", "cocoa", "ink"),
    "sparrow": ("tree", "java", "snow", "oriole"),
    "lamb": ("newyear", "jade", "ink", "lacquer"),
    "panda": ("classic", "russet", "ink", "gilded"),
    "cat": ("white", "black", "gold", "calico"),
    "lion": ("red", "yellow", "black", "green"),
    "rabbit": ("moon", "osmanthus", "jade", "lotus"),
    "fox": ("orange", "snow", "silver", "black"),
    "dragon": ("red", "jade", "indigo", "lacquer"),
}
# The app's bundle id; every App Store product id starts with it.
STORE_BUNDLE_ID = "com.jerryyu.shengji"
# Companions sold in the app: one non-consumable product each, every colour
# included. A companion listed here is unlocked only by a verified, unrevoked
# entitlement to its product (``Store.owned_products``), never by a count.
COMPANION_PRODUCTS: dict[str, str] = {
    "lamb": f"{STORE_BUNDLE_ID}.companion.lamb",
    "panda": f"{STORE_BUNDLE_ID}.companion.panda",
    "cat": f"{STORE_BUNDLE_ID}.companion.cat",
    "lion": f"{STORE_BUNDLE_ID}.companion.lion",
    "rabbit": f"{STORE_BUNDLE_ID}.companion.rabbit",
    "fox": f"{STORE_BUNDLE_ID}.companion.fox",
    "dragon": f"{STORE_BUNDLE_ID}.companion.dragon",
}
DEFAULT_COMPANION = "tractor"
DEFAULT_COLOUR = "red"
DEFAULT_LOOK = f"{DEFAULT_COMPANION}/{DEFAULT_COLOUR}"
# What unlocks a look: (count, at least) over ``look_progress``'s counts.
# A look not listed is free from the start. The Tractor's colours past the
# three free ones are won by winning ranked rounds (not games), each asking for more than the one
# before it in Collection order.
LOOK_UNLOCKS: dict[str, tuple[str, int]] = {
    "tractor/yellow": ("ranked_wins", 10),
    "tractor/orange": ("ranked_wins", 25),
    "tractor/jade": ("ranked_wins", 50),
    "tractor/porcelain": ("ranked_wins", 100),
    "tractor/ink": ("ranked_wins", 1000),
}


def _look_hash(text: str) -> int:
    """A 32-bit hash of ``text`` (FNV-1a over its UTF-8 bytes, then the
    murmur3 finaliser so every bit mixes). The client's ``guestLook``
    computes the same one, so a guest's own screen draws the look the
    server shows the table."""
    h = 0x811C9DC5
    for byte in text.encode("utf-8"):
        h = ((h ^ byte) * 0x01000193) & 0xFFFFFFFF
    h ^= h >> 16
    h = (h * 0x85EBCA6B) & 0xFFFFFFFF
    h ^= h >> 13
    h = (h * 0xC2B2AE35) & 0xFFFFFFFF
    return h ^ (h >> 16)


def free_look(seed: str) -> str:
    """A free companion picked by ``seed``, uniformly among the unsold ones,
    in its default colour (its first in ``LOOKS``)."""
    kinds = [c for c in LOOKS if c not in COMPANION_PRODUCTS]
    companion = kinds[_look_hash(seed) % len(kinds)]
    return f"{companion}/{LOOKS[companion][0]}"


def first_look(user_id: int) -> str:
    """The look an account that chose none is given (``Store.ensure_look``)."""
    return free_look(f"account:{user_id}")


def kept_look(wanted: object) -> str | None:
    """``wanted`` (the look the app showed before its account existed) when it
    is one every account has from the start: known, not sold and not won."""
    if not isinstance(wanted, str) or wanted in LOOK_UNLOCKS:
        return None
    companion, _, colour = wanted.partition("/")
    return wanted if companion not in COMPANION_PRODUCTS and colour in LOOKS.get(companion, ()) else None


def guest_look(device: str) -> str:
    """The look a guest's seat shows: a free one drawn from its device key,
    which the device keeps, so it stays the same visit to visit."""
    return free_look(f"guest:{device}")
