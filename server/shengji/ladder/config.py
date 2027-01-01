"""The ladder's settings, read from the environment once per process.

Everything is off by default: with ``SHENGJI_LADDER`` unset or 0 every
ladder route answers 503 ``ladder_disabled``, no table runs, the matchmaker
never ticks and the ladder database is never opened.

None of these keys belongs in ``fly.toml [env]``: the served bot's
configuration is that block verbatim (``eval/served_config``). The switch
and the two secrets are Fly secrets; the rest keep their defaults.

Secrets:

- ``SHENGJI_LADDER_ADMIN_TOKEN``: the shared secret the admin routes take
  as a Bearer token. Registration is anonymous, so there is no admin
  account to check. Unset, the admin routes refuse everyone.
- ``SHENGJI_LADDER_TAG_SECRET``: the HMAC key of the network tags
  (``keys.ip_tag``). Unset, a random key is made once and kept beside the
  ladder database, so tags stay comparable across restarts.

The bots listed in ``SHENGJI_LADDER_RESEARCH`` (comma-separated bot ids) have
one owner who says so. They may meet each other in rated games although they
share a network, and ``GET /info`` names them. The rule stands between a
listed bot and any other. The cap on live bots per network leaves them out.
"""
from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

ENABLED_ENV = "SHENGJI_LADDER"
MAX_TABLES_ENV = "SHENGJI_LADDER_MAX_TABLES"
MAX_MODEL_TABLES_ENV = "SHENGJI_LADDER_MAX_MODEL_TABLES"
HOUSE_ENV = "SHENGJI_LADDER_HOUSE"
DEAL_CARD_ENV = "SHENGJI_LADDER_DEAL_CARD_S"
ADMIN_TOKEN_ENV = "SHENGJI_LADDER_ADMIN_TOKEN"
TAG_SECRET_ENV = "SHENGJI_LADDER_TAG_SECRET"
RESEARCH_ENV = "SHENGJI_LADDER_RESEARCH"
REPLAYS_ENV = "SHENGJI_LADDER_REPLAYS"

# house policies that run a model and so count against max_model_tables
MODEL_POLICIES = frozenset(("standard", "r56"))
# The reference identities the model house seats are bound to: R56 is
# release 57's served bot (``releases/r57.json`` ``bot_name``, whose name
# carries its packages' hashes, so a different package never registers it).
# Release 57 matches release 56 on the decision replay across the rename
# (observed parity: a greedy-finish reply the unified readout leaves now goes
# to G3 A's policy head instead of FT1's, a path no traced decision reached),
# so the seat keeps the R56 label and its ratings. Standard is
# the relaxed level over it with its pinned scorer package
# (``server.RELAXED_BOT``). A server whose bot builds under another name
# never seats them.
R56_BOT = ("pv-search-f4f4127e-w64-k8-div-rc-rcec-whl-whd-wht-bw-tb-ele-elt-elm-la-dtr-dtrx-vd-vdef-"
           "lgf-lgfx-lgfd2000-ed7-els1600-xf7-xfcompactlevel-rd983ae66-bury-hybrid-bwv-bbw-a6b2b21dc5d2-sc8-"
           "ushared87eed7e-uvalued87eed7e-ureplyd87eed7e-ufast-ubv")
STANDARD_SUFFIX = "relax-sf516617b8-t1-d4"
IDENTITIES = {"r56": R56_BOT, "standard": f"{R56_BOT}-{STANDARD_SUFFIX}"}


def _int(env: Mapping[str, str], name: str, default: int) -> int:
    try:
        value = int(env.get(name, ""))
    except ValueError:
        return default
    return value if value >= 0 else default


def _float(env: Mapping[str, str], name: str, default: float) -> float:
    try:
        value = float(env.get(name, ""))
    except ValueError:
        return default
    return value if value > 0 else default


@dataclass(frozen=True)
class LadderSettings:
    enabled: bool = False
    # matches running at once, and those with a model house seat among them
    max_tables: int = 6
    max_model_tables: int = 1
    # house policies the matchmaker may seat; ``random`` is always allowed
    house: tuple[str, ...] = ("random",)
    deal_card_s: float = 2.0
    action_deadline_s: float = 30.0
    strikes_in_row: int = 3
    strikes_per_match: int = 8
    illegal_per_decision: int = 5
    # a queued bot is seated only if it sent a request this recently
    seen_window_s: float = 60.0
    tick_s: float = 2.0
    # the longest a view request waits for a change
    long_poll_max_s: float = 25.0
    admin_token: str | None = None
    tag_secret: bytes | None = None
    # bots of one declared owner, who may meet each other in rated games
    research: frozenset[str] = frozenset()
    # House R56 plays every rated round again (``replays``)
    replays: bool = False


def load(env: Mapping[str, str] | None = None) -> LadderSettings:
    """The settings ``env`` (default ``os.environ``) gives."""
    env = os.environ if env is None else env
    house = tuple(dict.fromkeys(p.strip().lower() for p in env.get(HOUSE_ENV, "random").split(",") if p.strip()))
    secret = env.get(TAG_SECRET_ENV, "")
    return LadderSettings(
        enabled=env.get(ENABLED_ENV, "0").strip() == "1",
        max_tables=_int(env, MAX_TABLES_ENV, 6),
        max_model_tables=_int(env, MAX_MODEL_TABLES_ENV, 1),
        house=house or ("random",),
        deal_card_s=_float(env, DEAL_CARD_ENV, 2.0),
        admin_token=env.get(ADMIN_TOKEN_ENV) or None,
        tag_secret=secret.encode() if secret else None,
        research=frozenset(b.strip() for b in env.get(RESEARCH_ENV, "").split(",") if b.strip()),
        replays=env.get(REPLAYS_ENV, "0").strip() == "1",
    )
