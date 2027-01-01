"""The unified model's slots as a served registry entry, OFF unless the environment names the package.

``SHENGJI_PV_UNIFIED_CKPT`` + ``SHENGJI_PV_UNIFIED_SHA256`` (both, or neither) name one unified
readout package (``ai.unified_readout_numpy``, NumPy only).  With them set, the registry gains one
more name beside the pv-search names it registers anyway:

    <served name>-ushare<sha8>-uvalue<sha8>-ureply<sha8>

whose factory builds the served bot through the unchanged registry entry and then fills four of its
learned slots from the package (`unified_slots`): the belief proposal and the root prior from one
trunk forward per decision (``ushare``), the value of the decision's own-trick leaves (``uvalue``)
and the greedy finish's reply prior (``ureply``) from the per-world readout on that same forward's
card states.  The search, its rules, budgets, bury and declaration are the served name's.  The
served value package scores the bury and declaration value leaves, and the served prior package
stays bound for the replies the readout does not cover; a terminal leaf takes its exact value.

Two switches, each OFF unless ``1``, move a decision's value leaves to the readout too
(`SITE_KEYS`): ``SHENGJI_PV_UNIFIED_BURY_VALUE`` (the bury's candidates, ``-ubv``) and
``SHENGJI_PV_UNIFIED_DECLARE_VALUE`` (the value declaration's outcomes, ``-udv``).  Those leaves
are the position after the banker's first trick in a sampled world; the readout scores each from
the banker's first-lead frame in that world (`unified_slots.site_values`: one trunk forward per
distinct banker view).  The bury, its candidates, worlds and budget, and the declaration's
candidates, worlds, margin and budget are unchanged.  A readout error fails the decision over to
its heuristic incumbent through the stage's own fallback, and the record's ``unified_value``
entry says so.  Each switch needs the stage it changes (a value-scored bury arm, the value
declaration) and refuses otherwise.

``SHENGJI_PV_UNIFIED_LEAD_BRANCH_REUSE=1`` adds ``-lgfr`` to the fast unified recipe. At
an eight-card open lead with the 64-world, eight-request ballot, equivalent
committed leads in a world share construction of greedy reply children. The model
receives the original reply and value batches, and the ordinary deadlines govern
the decision.

``SHENGJI_PV_UNIFIED_NATIVE_GELU=1`` adds ``-ugelu`` and selects the guarded float32 GELU
for the unified belief trunk and heads in the compiled engine.

The belief package (``SHENGJI_PV_BELIEF_CKPT`` / ``_SHA256``, the served words) must carry the
unified package's trunk: registration loads both, hash-checked, and refuses a pair whose trunk
arrays differ, so a wrong pair fails where the server imports the registry and not at a room's
first decision.

Unset, this module is never imported: the registry holds the names it held, and every bot is built
by the code that built it.  Set, the base names stay registered beside the new one; ``SHENGJI_BOT``
chooses.

Two functions of the served search are wrapped once per process when the first such bot is built
(`activate`): ``pv_tree_search.greedy_reply_ply`` and ``pv_encode_prefix.score_leaves``.  Each
wrapper runs the served function with its own arguments for every bot that does not carry the
readout, so a served bot in the same process decides as it did.

Each play decision's record gains a ``unified`` entry (`RECORD_FIELDS`): the package and how many
root priors, value rows and reply rows of that decision the package filled and how many it left to
the served parts, so a room log shows the slots ran.

The card states a belief proposal keeps for its decision's root prior live on its bot's belief
wrapper. Each server turn snapshot starts with a separate empty cache while sharing immutable
model weights. States are matched to the decision by round object, seat and play count; a
decision that finds none runs the trunk itself with the same result.
"""
from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from . import pv_search_policy as pv
from . import unified_slots as slots
from .pv_search_policy import ENV_PREFIX, PVSearchPolicyError, unified_declare_pool

CKPT_KEY = ENV_PREFIX + "UNIFIED_CKPT"
SHA256_KEY = ENV_PREFIX + "UNIFIED_SHA256"
#: ``1`` serves the readout through its fast path (`unified_slots.leaf_features_fast`, the fused stem,
#: the per-decision row memo): the same model and search, float32 rounding apart, so it enters the name
FAST_KEY = ENV_PREFIX + "UNIFIED_FAST"
FAST_TOKEN = "ufast"
DECLARE_POOL_TOKEN = "declare-pool"
LEAD_BRANCH_REUSE_KEY = ENV_PREFIX + "UNIFIED_LEAD_BRANCH_REUSE"
LEAD_BRANCH_REUSE_TOKEN = "lgfr"
NATIVE_GELU_KEY = ENV_PREFIX + "UNIFIED_NATIVE_GELU"
NATIVE_GELU_TOKEN = "ugelu"
#: ``1`` each: the readout also scores that decision's value leaves (the position after the banker's
#: first trick, `unified_slots.site_values`) instead of the served value package; each enters the
#: name with its `unified_slots.SITE_TOKENS` token, after `FAST_TOKEN`
SITE_KEYS = {"bury": ENV_PREFIX + "UNIFIED_BURY_VALUE", "declare": ENV_PREFIX + "UNIFIED_DECLARE_VALUE"}
SINGLETON_KEY = ENV_PREFIX + "SINGLETON_CHALLENGER"
_WRAPPED = "unified_serving_wraps"
#: the decision record's account of the slots, per play decision: root priors read from the
#: belief proposal's forward and ones that ran the trunk themselves, the readout's own trunk
#: forwards, value rows it scored and non-terminal value positions of the decision it left to the
#: served evaluator, reply rows it ranked and reply clones it left to the served prior
RECORD_KEY = "unified"
RECORD_FIELDS = {"shared": "unified_shared_hits", "missed": "unified_shared_misses",
                 "trunk": "unified_trunk_forwards", "value_rows": "unified_value_rows",
                 "value_left": "unified_value_other", "reply_rows": "unified_reply_rows",
                 "reply_left": "unified_reply_served"}
#: with `FAST_KEY`: value and reply rows read from the decision's memo instead of a forward
FAST_RECORD_FIELDS = {"value_memo": "unified_value_memo", "reply_memo": "unified_reply_memo"}
_MODELS: dict = {}


def unified_env(environ=None) -> tuple[str, str] | None:
    """``(package path, sha256)`` from the environment, or None when neither key is set."""
    env = os.environ if environ is None else environ
    path, sha = env.get(CKPT_KEY), env.get(SHA256_KEY)
    if not path and not sha:
        return None
    if not path or not sha:
        raise PVSearchPolicyError(f"{CKPT_KEY} and {SHA256_KEY} go together")
    if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
        raise PVSearchPolicyError(f"{SHA256_KEY} must be the package's full sha256")
    if not str(path).lower().endswith(".npz"):
        raise PVSearchPolicyError("the unified package must be a NumPy package (.npz)")
    return str(path), sha


def load_unified(path: str, sha256: str):
    """The unified readout package, sha-verified, loaded once per process and shared (read-only)
    by every bot that binds it."""
    from ..ai.unified_numpy import UnifiedNumpyError
    from ..ai.unified_readout_numpy import load_unified_readout_numpy
    key = (str(path), sha256)
    if key not in _MODELS:
        try:
            _MODELS[key] = load_unified_readout_numpy(path, sha256)
        except (OSError, KeyError, UnifiedNumpyError) as exc:
            raise PVSearchPolicyError(f"unified package {path}: {exc}") from exc
    return _MODELS[key]


def unified_fast(environ=None) -> bool:
    """`FAST_KEY` as a bool; anything but ``0``/``1``/unset refuses."""
    env = os.environ if environ is None else environ
    raw = env.get(FAST_KEY)
    if raw not in (None, "", "0", "1"):
        raise PVSearchPolicyError(f"{FAST_KEY} must be 0 or 1, not {raw!r}")
    return raw == "1"


def unified_sites(environ=None) -> tuple[str, ...]:
    """The `SITE_KEYS` set to ``1``, in `unified_slots.SITE_TOKENS` order; anything but
    ``0``/``1``/unset refuses."""
    env = os.environ if environ is None else environ
    out = []
    for name in slots.SITE_TOKENS:
        raw = env.get(SITE_KEYS[name])
        if raw not in (None, "", "0", "1"):
            raise PVSearchPolicyError(f"{SITE_KEYS[name]} must be 0 or 1, not {raw!r}")
        if raw == "1":
            out.append(name)
    return tuple(out)


def unified_name(served_name: str, sha256: str, fast: bool = False, sites: tuple[str, ...] = (),
                 *, lead_branch_reuse: bool = False, native_gelu: bool = False, declare_pool: bool = False) -> str:
    sha8 = sha256[:8]
    return (f"{served_name}-{slots.SHARED_TOKEN}{sha8}-{slots.VALUE_TOKEN}{sha8}"
            f"-{slots.REPLY_TOKEN}{sha8}" + (f"-{FAST_TOKEN}" if fast else "")
            + "".join(f"-{slots.SITE_TOKENS[name]}" for name in slots.SITE_TOKENS if name in sites)
            + (f"-{LEAD_BRANCH_REUSE_TOKEN}" if lead_branch_reuse else "")
            + (f"-{NATIVE_GELU_TOKEN}" if native_gelu else "")
            + (f"-{DECLARE_POOL_TOKEN}" if declare_pool else ""))


def activate() -> None:
    """Put the readout's two dispatchers in front of the served functions, once per process."""
    from . import pv_encode_prefix, pv_tree_search
    for module, attr, wrap in ((pv_tree_search, "greedy_reply_ply", slots.readout_reply_ply),
                               (pv_encode_prefix, "score_leaves", slots.readout_score_leaves)):
        served = getattr(module, attr)
        if getattr(served, _WRAPPED, None) is None:
            wrapped = wrap(served)
            setattr(wrapped, _WRAPPED, served)
            setattr(module, attr, wrapped)


def active() -> bool:
    from . import pv_encode_prefix, pv_tree_search
    return (getattr(pv_tree_search.greedy_reply_ply, _WRAPPED, None) is not None
            and getattr(pv_encode_prefix.score_leaves, _WRAPPED, None) is not None)


def _decide_play(self, rnd, seat):
    """The bot's own ``decide_play``; its decision record gains `RECORD_KEY` (`RECORD_FIELDS`)."""
    fields = {**RECORD_FIELDS, **FAST_RECORD_FIELDS} if self.unified_fast else RECORD_FIELDS
    before = [getattr(self, attr) for attr in fields.values()]
    cards = type(self).decide_play(self, rnd, seat)
    record = getattr(self, "last_decision_record", None)
    if isinstance(record, dict):
        record[RECORD_KEY] = {"package": self.unified_sha256[:8],
                              **{name: getattr(self, attr) - was
                                 for (name, attr), was in zip(fields.items(), before)}}
    return cards


def install(bot, model, fast: bool = False, sites=()):
    """Fill ``bot``'s belief, root-prior, value and reply slots from ``model`` (``fast``: through the
    readout's fast path, `FAST_KEY`; ``sites``: the bury and declaration value leaves too,
    `SITE_KEYS`); returns ``bot``."""
    import types
    activate()
    try:
        slots.install_shared_forward(bot, model)
        slots.install_value_readout(bot, model)
        slots.install_reply_readout(bot, model)
    except slots.UnifiedSlotError as exc:
        raise PVSearchPolicyError(f"unified slots: {exc}") from exc
    bot.unified_sha256 = model.package_sha256
    bot.unified_fast = bool(fast)
    if fast:
        bot.policy_name = f"{bot.policy_name}-{FAST_TOKEN}"
    bot.decide_play = types.MethodType(_decide_play, bot)
    if sites:
        try:
            slots.install_site_values(bot, sites)
        except slots.UnifiedSlotError as exc:
            raise PVSearchPolicyError(f"unified slots: {exc}") from exc
    # A replacement deadline worker builds these assets and binds these methods
    # to its own instance. RNG, search counters and receipts cross the checkpoint.
    bot._screen_factory_fields = frozenset((
        "belief_model", "unified_prior_model", "unified_value_model", "unified_reply_model",
        "_belief_worlds", "scores", "_search", "decide_play",
    ) + tuple(f"decide_{name}" for name in sites))
    return bot


@dataclass(frozen=True)
class UnifiedChoice:
    """A unified package and where a bot uses it."""

    path: str
    sha256: str
    fast: bool
    sites: tuple[str, ...]
    lead_branch_reuse: bool
    native_gelu: bool
    declare_pool: bool

    def name(self, served: str) -> str:
        """The name of the bot ``served`` with this choice installed."""
        return unified_name(served, self.sha256, self.fast, self.sites, lead_branch_reuse=self.lead_branch_reuse,
                            native_gelu=self.native_gelu, declare_pool=self.declare_pool)


def switch(env: Mapping[str, str], key: str) -> bool:
    """A 0/1 setting; unset and empty are 0, and anything else refuses."""
    raw = env.get(key)
    if raw not in (None, "", "0", "1"):
        raise PVSearchPolicyError(f"{key} must be 0 or 1")
    return raw == "1"


def unified_choice(env: Mapping[str, str]) -> UnifiedChoice | None:
    """The environment's unified package and switches, or None when it names none."""
    pinned = unified_env(env)
    pool = unified_declare_pool(env)
    reuse = switch(env, LEAD_BRANCH_REUSE_KEY)
    fast = unified_fast(env) if pinned or reuse else False
    if reuse and (pinned is None or not fast):
        raise PVSearchPolicyError(f"{LEAD_BRANCH_REUSE_KEY} needs a unified package and {FAST_KEY}=1")
    gelu = switch(env, NATIVE_GELU_KEY)
    if pinned is None:
        if gelu:
            raise PVSearchPolicyError(f"{NATIVE_GELU_KEY} needs a unified package")
        return None
    return UnifiedChoice(*pinned, fast=fast, sites=unified_sites(env), lead_branch_reuse=reuse,
                         native_gelu=gelu, declare_pool=pool)


def unified_registry_entries(*, environ: Mapping[str, str] | None = None, **recipe) -> dict:
    """``{name: factory}`` for the environment's unified package over ``recipe`` (the keyword
    arguments `pv_env_recipe` returns), or ``{}`` when the environment names none.  The base entry
    is the one the registry serves for the same environment: the singleton challenger's when
    ``SHENGJI_PV_SINGLETON_CHALLENGER=1``, else the plain pv-search entry."""
    env = os.environ if environ is None else environ
    choice = unified_choice(env)
    if choice is None:
        return {}
    check_unified(choice, belief=recipe.get("belief_worlds") and recipe.get("belief_checkpoint"),
                  greedy_leaf=recipe.get("leaf_greedy_finish"), read_passes=recipe.get("value_declare_pass_worlds"))
    base = (pv.singleton_registry_entries if switch(env, SINGLETON_KEY) else pv.pv_registry_entries)(**recipe)
    return dict(unified_entry(served, make, choice, belief=(recipe["belief_checkpoint"], recipe["belief_sha256"]))
                for served, make in base.items())


def check_unified(choice: UnifiedChoice, *, belief: object, greedy_leaf: object, read_passes: object) -> None:
    """Refuse a bot the unified package cannot serve."""
    if choice.declare_pool and read_passes:
        raise PVSearchPolicyError("UNIFIED_DECLARE_POOL conflicts with pass-conditioned worlds")
    if not belief:
        raise PVSearchPolicyError(f"{CKPT_KEY} needs the belief proposal on a belief package carrying "
                                  f"its trunk ({ENV_PREFIX}BELIEF_WORLDS=1, {ENV_PREFIX}BELIEF_CKPT)")
    if not greedy_leaf:
        raise PVSearchPolicyError(f"{CKPT_KEY} needs the greedy-finished leaf "
                                  f"({ENV_PREFIX}LEAF_GREEDY_FINISH=1): the reply slot is its shortlist")


def unified_entry(served: str, make: Callable, choice: UnifiedChoice, *,
                  belief: tuple[str, str]) -> tuple[str, Callable]:
    """The registry entry ``served`` with ``choice`` installed in every bot it builds; ``belief``
    is the belief package's path and sha256, whose trunk the unified package must share."""
    model = load_unified(choice.path, choice.sha256)
    try:
        slots.shared_trunk_belief(pv._load_belief(*belief), model)
    except slots.UnifiedSlotError as exc:
        raise PVSearchPolicyError(f"unified slots: {exc}") from exc
    name = choice.name(served)

    def build(**kw):
        bot = make(**kw)
        if getattr(bot, "policy_name", None) != served:
            raise PVSearchPolicyError(f"the registry built {getattr(bot, 'policy_name', None)!r}, "
                                      f"expected {served!r}")
        install(bot, model.with_native_gelu() if choice.native_gelu else model, choice.fast, choice.sites)
        if choice.lead_branch_reuse:
            bot.leaf_greedy_branch_reuse = True
            bot.policy_name = f"{bot.policy_name}-{LEAD_BRANCH_REUSE_TOKEN}"
        if choice.native_gelu:
            bot.policy_name = f"{bot.policy_name}-{NATIVE_GELU_TOKEN}"
        if choice.declare_pool:
            bot.unified_declare_reuse_world_pool = True
            bot.policy_name = f"{bot.policy_name}-{DECLARE_POOL_TOKEN}"
        if bot.policy_name != name:
            raise PVSearchPolicyError(f"built {bot.policy_name!r}, expected {name!r}")
        return bot
    return name, build
