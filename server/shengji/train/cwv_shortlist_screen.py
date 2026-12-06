"""Resumable mirrored screen for the exhaustive complete-world shortlist."""
from __future__ import annotations

import argparse
import copy
from contextlib import contextmanager
from dataclasses import asdict
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import random
import threading
import time
from collections.abc import Callable

from ..ai.cwv_policy import shared_evaluator
from ..ai.registry import REGISTRY, make_bot, register_pv_search_policies
from ..engine.cards import RANKS
from ..engine.game import Game
from ..engine.round import Round
from ..oracle import screen as duel
from .cwv_shortlist import CWVShortlistBot, CWVShortlistConfig
from .cwv_double_shortlist import CWVDoubleShortlistBot
from .cwv_throw_aware import CWVThrowComponentsBot, CWVThrowComponentsBuryBot
from .cwv_bury_policy import CWVBuryBot
from .cwv_corrected_rollout import CWVCorrectedRolloutBot, CWVCorrectedRolloutBuryBot
from .cwv_wide_tail import CWVWideTailBot, CWVWideTailConfig
from .cwv_prior_admission import CWVPriorAdmissionBot, CWVPriorAdmissionConfig
from .search_screen import (
    TimedPolicy, _publish, _run_pending, bind_output_config,
    execution_source_identity, exact_follow_points_summary, exact_follow_summary,
    exact_lead_summary,
)
from .screen_deadline import DeadlineSession, RECIPE as DEADLINE_RECIPE, latency_summary, validate_deadline

BASELINE_SELECT_WORLDS = 30
BASELINE_REPORT_WORLDS = 300
RANK = "2"
ARMS = ("learned", "uniform", "production", "identity", "policy")
#: "first": the first round of a game (banker unknown; the first declarer
#: becomes banker and takes the kitty) -- every screen before the option.
#: "fixed_banker": a later round, as Game.start_round deals it once a banker
#: exists; declaring only names the trump suit.  Only the non-default value is
#: ever written to a config, so a "first" config and recipe are byte-identical
#: to those written before the option.
ROUND_KINDS = ("first", "fixed_banker")


def parse_trump_ranks(text: str) -> tuple[str, ...]:
    """Comma-separated ranks, each one of RANKS, distinct, non-empty."""
    ranks = tuple(part.strip() for part in str(text).split(","))
    if not ranks or any(not r for r in ranks):
        raise ValueError("trump ranks must be a non-empty comma-separated list")
    bad = [r for r in ranks if r not in RANKS]
    if bad:
        raise ValueError(f"unknown trump rank(s) {bad}; ranks are {list(RANKS)}")
    if len(set(ranks)) != len(ranks):
        raise ValueError("trump ranks must be distinct")
    return ranks


def _game_factory_for(rank: str, banker: int | None = None) -> Callable[[random.Random], Game]:
    """``banker=None``: a first round, whose first declarer becomes banker.  ``banker`` a seat: a
    later round of a game in progress, as ``Game.start_round`` builds it -- the banker is fixed,
    ``rank`` is the banker team's level, and declaring only names the trump suit."""
    if banker is not None and (type(banker) is not int or not 0 <= banker < 4):
        raise ValueError(f"fixed banker must be a seat 0..3, got {banker!r}")

    def game_factory(rng: random.Random) -> Game:
        game = Game(rng)
        game.level_idx = [RANKS.index(rank), RANKS.index(rank)]

        # Game.start_round uses rank 2 while the banker is unknown; the first-round declaration rule
        # stays and the trump rank cycles by cluster.  With a fixed banker this is exactly
        # Game.start_round: Round(level of the banker's team, banker, rng).
        def start() -> Round:
            game.round = Round(rank, banker, game.rng)
            game.round_no += 1
            return game.round
        game.start_round = start
        return game
    return game_factory


class CWVWideTailBuryBot(CWVBuryBot, CWVWideTailBot):
    """Full-completion hybrid bury layered onto the wide-tail play hook."""


@contextmanager
def screen_output_lock(output: Path):
    """One writer per output; the persistent inode also survives stale PID files.

    Do not unlink this file on exit: another process could already be waiting
    on its inode. Spawned workers return rows to the parent, which is the only
    publisher. An interrupted parent releases its OS lock without deleting pairs.
    """
    output.mkdir(parents=True, exist_ok=True)
    with (output / ".screen.lock").open("a+") as handle:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError(f"screen output is already in use: {output}") from exc
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def effective_baseline_budget(policy: str) -> tuple[int | None, int | None]:
    """The (select, report) worlds the baseline ACTUALLY plays at.

    Read from the registry class, because that is what make_bot builds. The
    metadata recorded in the summary must come from the same place as the bot
    -- recording BASELINE_SELECT_WORLDS while a weak opponent plays its own
    smaller budget is the summary lying about the run (Codex, second P2 on
    #645, with a runtime witness showing mc-lite at N=5/R=0 while work.effective
    said N=30/R=300).

    For the default opponent these are 30/300, identical to the constants, so
    the historical path is unchanged.
    """
    cls = duel.base_policy_class(policy, require_mc=False)
    n, r, _rule = duel._mc_budget(cls)
    # A non-MC opponent (SmartBot, the heuristic, a served search) has no world
    # budget, and the ABSENCE must be passed on as None: build_config treats a
    # given select_worlds as an override and refuses one below 1, so coercing
    # None to 0 made every non-MC opponent unrunnable through run_cluster and
    # summary_for (Codex P1 on #647; the smoke never took this path).
    return (n, r)


def base_policy_of(config: dict) -> str:
    """The opponent this config names.

    A config written before --baseline-policy has no key, and the baseline it
    played WAS the default -- so defaulting here reproduces what those runs
    actually did rather than guessing at it. Every config written from now on
    carries the key, so a missing one can only mean "older than the flag".
    """
    return config.get("base_policy") or duel.DEFAULT_BASE_POLICY


def rank_for(config: dict, cluster: int) -> str:
    """Return the configured rank for a cluster, preserving legacy rank 2."""
    ranks = config.get("trump_ranks") or (RANK,)
    return ranks[cluster % len(ranks)]


def round_kind_of(config: dict) -> str:
    """The config's round kind; an absent key is a first round."""
    if "round_kind" not in config:
        return "first"
    kind = config["round_kind"]
    # "first" is spelled by ABSENCE only: one behaviour, one identity.
    if kind != "fixed_banker":
        raise ValueError(f"unsupported config round_kind {kind!r}")
    return kind


def banker_for(config: dict, cluster: int) -> int | None:
    """The fixed banker seat of ``cluster`` (None: first-round rule).

    Both mirrors of a cluster keep the same deal and the same banker SEAT,
    and the mirror swaps which team the arm sits on (mirror 0: seats 0/2,
    mirror 1: seats 1/3), so the arm is the banker team in exactly one of the
    cluster's two rounds.  ``cluster % 4`` rotates the banker over all seats,
    hence over each side's two seat-bots, in every four clusters.
    """
    if round_kind_of(config) == "first":
        return None
    return cluster % 4


def _cost_order(directory: Path, clusters, seed0: int, trump_ranks=None) -> dict:
    """Read prior completed shard timings for execution-only scheduling."""
    costs = {}
    directory = directory.resolve()
    for cluster in clusters:
        path = directory / f"cluster-{cluster:05}.json"
        if not path.is_file():
            raise ValueError(f"cost-order artifact missing cluster {cluster}: {path}")
        try:
            shard = json.loads(path.read_text())
        except (OSError, ValueError) as exc:
            raise ValueError(f"invalid cost-order artifact for cluster {cluster}") from exc
        expected_seed = seed0 + cluster
        rank = rank_for({"trump_ranks": trump_ranks}, cluster)
        if (shard.get("schema") != "cwv-shortlist-shard-v1"
                or type(shard.get("cluster")) is not int
                or shard.get("cluster") != cluster
                or type(shard.get("seed")) is not int
                or shard.get("seed") != expected_seed
                or shard.get("rank") != rank):
            raise ValueError(f"cost-order artifact drift for cluster {cluster}")
        timings = shard.get("timings")
        if type(timings) is not list or len(timings) != 2:
            raise ValueError(f"cost-order artifact requires two mirrors for cluster {cluster}")
        walls = []
        mirrors = []
        for timing in timings:
            if type(timing) is not dict:
                raise ValueError(f"invalid cost-order timing for cluster {cluster}")
            mirror = timing.get("mirror")
            wall = timing.get("wall_secs")
            if (type(mirror) is not int or mirror not in (0, 1)
                    or mirror in mirrors
                    or type(timing.get("cluster")) is not int
                    or timing.get("cluster") != cluster
                    or type(timing.get("seed")) is not int
                    or timing.get("seed") != expected_seed
                    or type(wall) not in (int, float) or isinstance(wall, bool)
                    or not math.isfinite(wall) or wall < 0):
                raise ValueError(f"invalid cost-order timing for cluster {cluster}")
            mirrors.append(mirror)
            walls.append(wall)
        costs[cluster] = sum(walls)
        if not math.isfinite(costs[cluster]):
            raise ValueError(f"nonfinite cost-order total for cluster {cluster}")
    ordered = sorted(clusters, key=lambda cluster: (-costs[cluster], cluster))
    return {
        "source": str(directory),
        "criterion": "sum prior shard timings wall_secs",
        "clusters": ordered,
        "cluster_wall_secs": {str(cluster): costs[cluster] for cluster in ordered},
    }


class CwvTimedPolicy(TimedPolicy):
    """Attach the shortlist receipt, including forced singleton decisions."""

    def decide_play(self, rnd, seat):
        before = len(self.decisions)
        try:
            return super().decide_play(rnd, seat)
        finally:
            detail = copy.deepcopy(getattr(self.bot, "last_shortlist", None))
            if detail is not None:
                if len(self.decisions) > before:
                    self.decisions[-1]["cwv_shortlist"] = detail
                else:
                    # TimedPolicy records only decisions with the inherited MC
                    # record. A forced singleton still needs a durable trace.
                    self.decisions.append({
                        "seat": seat,
                        "trick": len(rnd.history),
                        "forced": True,
                        "cwv_shortlist": detail,
                    })
            inner = getattr(self.bot, "last_double_shortlist", None)
            if inner is not None and len(self.decisions) > before:
                self.decisions[-1]["cwv_double_shortlist"] = copy.deepcopy(inner)


def _shortlist_config(config: dict) -> CWVShortlistConfig:
    return CWVShortlistConfig(**config["shortlist"])


def _encoding(config: dict) -> str:
    """Reopen legacy configs as reference-encoded screens."""
    return config.get("encoding", "reference")


def _validate_corrected_config(config, correction):
    if (config["arm"] != "learned" or config.get("baseline") not in
            ("flat-shortlist", "levels-shortlist")):
        raise ValueError("corrected rollout requires learned with a shortlist baseline")
    if (config.get("baseline") == "levels-shortlist" and
            correction.get("mode") != "corrected"):
        raise ValueError("levels-shortlist requires corrected rollout mode")
    if any(key in config for key in ("double_shortlist", "value_head",
                                     "report_tie_keeps_incumbent", "throw_components",
                                     "wide_tail")):
        raise ValueError("corrected rollout cannot be combined with inner/value-head/tie options")
    if (correction.get("mode") not in ("corrected", "levels")
            or type(correction.get("correction_worlds")) is not int
            or type(correction.get("residual_worlds")) is not int
            or not 1 <= correction["residual_worlds"] <= correction["correction_worlds"]):
        raise ValueError("require 1 <= residual worlds <= correction worlds")


def _validate_wide_config(config):
    if "wide_tail" not in config:
        return
    arm = config["arm"]
    if (config.get("hybrid_bury")
            and (arm != "learned" or config.get("baseline") != "flat-shortlist"
                 or "double_shortlist" in config)):
        raise ValueError(
            "hybrid-bury requires learned with flat-shortlist baseline and no inner mode")
    if (arm != "learned" or "double_shortlist" in config
            or config.get("report_tie_keeps_incumbent")
            or config.get("value_head") is not None
            or config.get("throw_components")):
        raise ValueError("wide-tail screen requires isolated learned ranking")
    if config.get("hybrid_bury"):
        if config["wide_tail"] != asdict(CWVWideTailConfig()):
            raise ValueError("hybrid-bury requires the default wide-tail recipe")


def _policy_identity(bot) -> dict:
    """What a registry-built bot pins: its name, class and package hashes (and bury recipe)."""
    identity = {"policy_name": getattr(bot, "policy_name", None), "bot_class": type(bot).__name__}
    for key in ("checkpoint_sha256", "cwv_checkpoint_sha256", "cwv_prior_sha256", "version",
                "bury_arm", "bury_recipe_identity"):
        value = getattr(bot, key, None)
        if value is not None:
            identity[key] = value
    config = getattr(bot, "config", None)
    if config is not None and hasattr(config, "__dataclass_fields__"):
        identity["config"] = asdict(config)
    return identity


#: the pv-search DIAGNOSTIC this harness alone can switch on (#707 S16): with
#: ``SHENGJI_PV_ORACLE_WORLDS=1`` in the environment that registered the
#: ``-orc`` arm, the arm bot is built with `oracle_true_deal` as its hook
ORACLE_WORLDS_FLAG = "SHENGJI_PV_ORACLE_WORLDS"


def oracle_true_deal(rnd, seat):
    """The screen harness's perfect-information hook (`PVSearchBot.bind_oracle_deal`):
    the TRUE deal of the round this harness owns -- the four hands as they
    stand and the kitty -- for the pv-search oracle diagnostic.  The harness
    drives the round (`ai.env.play_prepared_round`) and hands the bot the
    very `Round` it owns, so the deal is read here, on the harness's side of
    the boundary, and never by the bot.  Refuses anything but a play-phase
    round whose turn is the asking seat."""
    if getattr(rnd, "phase", None) != "play" or rnd.turn != seat:
        raise ValueError("the oracle hook answers only the seat on turn of a play-phase round")
    return [list(hand) for hand in rnd.hands], list(rnd.buried)


def oracle_worlds_requested(environ=None) -> bool:
    """Whether the environment asked for the oracle arm (``0``/empty/unset: no)."""
    env = os.environ if environ is None else environ
    raw = env.get(ORACLE_WORLDS_FLAG)
    if raw in (None, "", "0"):
        return False
    if raw != "1":
        raise ValueError(f"{ORACLE_WORLDS_FLAG} must be 0 or 1, not {raw!r}")
    return True


#: its soft variants (#707 S17 step 3; `train.pv_soft_oracle`): k of the W
#: worlds true (``-orcm<k>``), or a fraction q of the hidden copies pinned to
#: their true holders in every world (``-orcq<100 q>``); the same hook
ORACLE_SOFT_FLAGS = {"SHENGJI_PV_ORACLE_MIX_K": "oracle_mix_k",
                     "SHENGJI_PV_ORACLE_PIN_Q": "oracle_pin_q"}


def oracle_soft_requested(environ=None) -> dict:
    """The soft-oracle parameters the environment asked for, as config
    entries (``{}``: none); parsed and refused exactly as the registry does
    (`pv_search_policy.pv_env_recipe`)."""
    from .pv_search_policy import ORACLE_SOFT_PARAMS, PVSearchPolicyError, pv_env_recipe
    env = os.environ if environ is None else environ
    probe = {"SHENGJI_PV_CKPT": "-", "SHENGJI_PV_SHA256": "0" * 64,
             **{flag: env[flag] for flag in ORACLE_SOFT_FLAGS if flag in env}}
    try:
        recipe = pv_env_recipe(probe)
    except PVSearchPolicyError as exc:
        raise ValueError(str(exc)) from None
    return {key: recipe[key] for key in ORACLE_SOFT_PARAMS.values() if key in recipe}


def _arm_policy_kwargs(config: dict) -> dict:
    """The registry build arguments beyond ``seed`` for ``--arm policy``: the
    oracle hook when the config recorded the diagnostic (or a soft variant),
    nothing otherwise."""
    on = (config.get("oracle_worlds") or config.get("oracle_mix_k")
          or config.get("oracle_pin_q"))
    return {"oracle_deal": oracle_true_deal} if on else {}


#: the schema of a lane's frozen expected-window identity: what ``--shadow-env``
#: reads the shadow primary's identity and environment from
SHADOW_IDENTITY_SCHEMA = "claude-expected-window-identity-v1"
#: the registration side `run_cluster` asks the deadline child for a shadow primary
SHADOW_PRIMARY_SIDE = "shadow-primary"


def _validate_shadow_config(config: dict) -> None:
    """A shadow is an execution strategy for a flag-only candidate, never a policy
    change: the window's arm stays ``--arm policy`` on the same package as the
    primary, with no oracle on either side, and the primary is another name."""
    shadow = config["shadow_arm"]
    if config.get("arm") != "policy":
        raise ValueError("a shadow arm needs --arm policy")
    if any(config.get(key) for key in ("oracle_worlds", "oracle_mix_k", "oracle_pin_q")):
        raise ValueError("a shadow arm cannot carry an oracle diagnostic")
    if (set(shadow) != {"arm_policy", "arm_policy_identity", "environment"}
            or not isinstance(shadow["arm_policy"], str)
            or not isinstance(shadow["arm_policy_identity"], dict)
            or not isinstance(shadow["environment"], dict)
            or not all(isinstance(k, str) and isinstance(v, str) for k, v in shadow["environment"].items())):
        raise ValueError("malformed shadow_arm block")
    if shadow["arm_policy"] == config["arm_policy"]:
        raise ValueError("the shadow primary must be a different registry name from the arm")
    identity, arm = shadow["arm_policy_identity"], config["arm_policy_identity"]
    if identity.get("checkpoint_sha256") != arm.get("checkpoint_sha256"):
        raise ValueError("a shadow arm needs the arm's own package: the primary serves another")
    inner = identity.get("config") or {}
    if inner.get("oracle_worlds") or inner.get("oracle_mix_k") or inner.get("oracle_pin_q"):
        raise ValueError("the shadow primary cannot be an oracle arm")


def make_shadow_primary(config: dict, seed: int):
    """The primary bot of a shadowed window (`ShadowPolicy`): the comparator,
    registered from the frozen environment the config carries (a worker that
    imported the candidate's environment registers the candidate, not this
    name) and built with the seed the candidate takes; refused unless the bot
    the registry builds is identical to the frozen object."""
    shadow = config["shadow_arm"]
    name = shadow["arm_policy"]
    if name not in REGISTRY:
        from .pv_search_policy import PVSearchPolicyError, pv_env_recipe
        try:
            recipe = pv_env_recipe(shadow["environment"])
        except PVSearchPolicyError as exc:
            raise ValueError(f"shadow environment: {exc}") from None
        names = register_pv_search_policies(recipe.pop("checkpoint"), **recipe)
        if name not in names:
            raise ValueError(f"the shadow environment registers {names}, not {name!r}")
    bot = make_bot(name, seed=seed)
    if _policy_identity(bot) != shadow["arm_policy_identity"]:
        raise ValueError("shadow primary identity changed between configuration and worker")
    return bot


def shadow_arm_config(name: str, identity_path) -> dict:
    """The ``shadow_arm`` config block for the primary ``name``: the lane's frozen
    expected-window identity file names it and carries its environment; the
    block is accepted only once the registry, fed that environment, builds a
    bot identical to the frozen object (`make_shadow_primary`)."""
    frozen = json.loads(Path(identity_path).read_text())
    if not isinstance(frozen, dict) or frozen.get("schema") != SHADOW_IDENTITY_SCHEMA:
        raise ValueError(f"{identity_path} is not a {SHADOW_IDENTITY_SCHEMA} file")
    if frozen.get("arm_policy") != name:
        raise ValueError(f"{identity_path} freezes {frozen.get('arm_policy')!r}, not the shadow arm {name!r}")
    environment = frozen.get("environment")
    if (not isinstance(environment, dict) or not isinstance(frozen.get("arm_policy_identity"), dict)
            or not all(isinstance(k, str) and isinstance(v, str) for k, v in environment.items())):
        raise ValueError(f"{identity_path} lacks a policy identity or an environment of strings")
    block = {"arm_policy": name, "arm_policy_identity": copy.deepcopy(frozen["arm_policy_identity"]),
             "environment": dict(sorted(environment.items()))}
    make_shadow_primary({"shadow_arm": block}, seed=0)
    return block


def _round_fingerprint(rnd) -> tuple:
    """Everything a decision may read of a round and must leave unchanged."""
    trick = rnd.trick
    return (rnd.phase, rnd.turn, rnd.banker, rnd.trump_rank, rnd.trump_suit, rnd.trump_is_nt,
            rnd._deal_pos, tuple(rnd.deck), tuple(tuple(hand) for hand in rnd.hands),
            tuple(rnd.kitty), tuple(rnd.buried), repr(rnd.declaration), tuple(sorted(rnd.passed)),
            len(rnd.history),
            None if trick is None else (trick.leader, tuple((p.seat, tuple(p.cards)) for p in trick.plays)),
            rnd.attacker_points, rnd.kitty_bonus, rnd.last_trick_winner)


def _as_action(value):
    """A decision as the two bots' answers are compared: a card sequence exactly
    (a different order is a divergence, which costs a replay, never correctness)."""
    return list(value) if isinstance(value, (list, tuple)) else value


class ShadowPolicy:
    """A candidate shadowing the comparator's game (``--shadow-arm``).

    The table plays the PRIMARY (the comparator).  Before each of its decisions
    the CANDIDATE is asked the same question on the same round, which it must
    not change, and the mirror stays ``identical`` while every candidate action
    equals the primary's.  By induction over the decisions, a mirror that stays
    identical is the round the candidate's own game would have played: the same
    deal, the control bots with the same seeds reaching the same states, and the
    candidate asked the same questions in the same order on the same states, so
    its records, counters and RNG are those of its own game and the primary's
    committed round is its round.  After the first divergence the candidate is
    not asked again and `run_cluster` replays the mirror with the full
    candidate; a candidate decision that hit the outer deadline is a divergence
    too (a fallback is not the candidate's search).  Attribute reads (counters,
    traces, timing) are the candidate's: the window is the candidate's.
    """

    def __init__(self, primary, candidate, mirror: dict):
        self.primary, self.candidate, self.mirror = primary, candidate, mirror
        self.shadow_wall_seconds = 0.0
        self.candidate_decisions = 0

    def __getattr__(self, name):
        return getattr(self.candidate, name)

    def observe_public(self, rnd):
        for bot in (self.primary, self.candidate):
            observe = getattr(bot, "observe_public", None)
            if observe is not None:
                observe(rnd)

    def _both(self, method, rnd, seat, *args, **kwargs):
        asked = self.mirror["identical"]
        mine = timed_out = None
        if asked:
            before = _round_fingerprint(rnd)
            records = len(self.candidate.decisions)
            started = time.perf_counter()
            mine = _as_action(getattr(self.candidate, method)(rnd, seat, *args, **kwargs))
            self.shadow_wall_seconds += time.perf_counter() - started
            self.candidate_decisions += 1
            if _round_fingerprint(rnd) != before:
                raise ValueError("the shadowed candidate changed the round it was asked about")
            timed_out = (method == "decide_play" and len(self.candidate.decisions) > records
                         and bool((self.candidate.decisions[-1].get("deadline") or {}).get("timed_out")))
        theirs = getattr(self.primary, method)(rnd, seat, *args, **kwargs)
        if asked and (mine != _as_action(theirs) or timed_out):
            self.mirror["identical"] = False
            self.mirror["first_divergence"] = {
                "method": method, "seat": seat, "phase": rnd.phase, "trick": len(rnd.history),
                "candidate": mine, "primary": _as_action(theirs), "candidate_timed_out": timed_out}
        return theirs

    def decide_declare(self, rnd, seat, final=False):
        return self._both("decide_declare", rnd, seat, final=final)

    def decide_bury(self, rnd, seat):
        return self._both("decide_bury", rnd, seat)

    def decide_play(self, rnd, seat):
        return self._both("decide_play", rnd, seat)


def make_side(config: dict, side: str, seed: int):
    if (config.get("hybrid_bury")
            and (config["arm"] != "learned" or config.get("baseline") not in
                 ("flat-shortlist", "levels-shortlist")
                 or "double_shortlist" in config)):
        raise ValueError("hybrid-bury requires learned with a shortlist baseline and no inner mode")
    _validate_wide_config(config)
    if config.get("baseline") == "levels-shortlist" and not config.get("corrected_rollout"):
        raise ValueError("levels-shortlist requires corrected rollout configuration")
    if config.get("corrected_rollout") is not None:
        _validate_corrected_config(config, config["corrected_rollout"])
    correction = (config.get("corrected_rollout") if side == "arm"
                  or (side == "baseline" and config.get("baseline") == "levels-shortlist")
                  else None)
    arm = config["arm"]
    if side == "arm" and arm == "policy":
        # A served bot, by its registry name (release 29: the policy/value search with
        # its bury arm, `pv-search-...-bury-hybrid-...`; or release 28's shortlist name).
        # Workers register the name from the SHENGJI_* environment at import, exactly
        # as the game server does; the identity recorded at configuration time must
        # match what the worker builds.
        bot = make_bot(config["arm_policy"], seed=seed, **_arm_policy_kwargs(config))
        identity = _policy_identity(bot)
        if identity != config["arm_policy_identity"]:
            raise ValueError("registry policy identity changed between configuration and worker")
        return bot
    flat_baseline = side == "baseline" and config.get("baseline") == "flat-shortlist"
    shortlist_baseline = (side == "baseline" and
                          config.get("baseline") in ("flat-shortlist", "levels-shortlist"))
    if (side == "baseline" and not shortlist_baseline) or arm in ("identity", "production"):
        # Build from the identity the config RECORDS, not from a second literal
        # that happens to match it. The summary reports base_policy_of(config);
        # a duplicated constant here meant the reported baseline and the bot
        # actually played could diverge silently the moment either moved.
        bot = make_bot(base_policy_of(config), seed=seed)
        if base_policy_of(config) != duel.DEFAULT_BASE_POLICY:
            # A NON-DEFAULT opponent keeps its registry recipe. Forcing
            # N=30/R=300 here would erase exactly the property a weak control
            # exists to provide: mc-lite is N=5 and mc is N=10, and stamping
            # the production budget over them would have produced a screen
            # that REPORTED a weak opponent while playing a strong one
            # (Codex, P2 on #645, with a runtime witness).
            #
            # The cost is that the two sides are no longer work-matched. That
            # is acceptable here and nowhere else: these are DEV screens that
            # already record equal_work_strength_claim false, and a positive
            # control is a question about STRENGTH, not about equal work.
            return bot
        if side == "arm" and arm == "production":
            multiplier = int(config["production_multiplier"])
            bot.N_DETERMINIZATIONS = BASELINE_SELECT_WORLDS * multiplier
            bot.REPORT_FOLD_WORLDS = BASELINE_REPORT_WORLDS * multiplier
        else:
            bot.N_DETERMINIZATIONS = BASELINE_SELECT_WORLDS
            bot.REPORT_FOLD_WORLDS = BASELINE_REPORT_WORLDS
        return bot

    evaluator = None
    if arm == "learned":
        # #373: the value head rides in config.json and binds the ARM's evaluator
        # only; a flat-shortlist baseline built from the same config keeps the
        # checkpoint's own head (its evaluator is a separate cache entry).
        head = config.get("value_head") if side == "arm" else None
        evaluator = shared_evaluator(config["checkpoint"], threads=1,
                                     max_batch=config.get(
                                         "batch_size",
                                         config["shortlist"]["batch_size"]),
                                     encoding=_encoding(config),
                                     **({"value_head": head} if head else {}))
        if evaluator.checkpoint_sha256 != config["checkpoint_sha256"]:
            raise ValueError("checkpoint changed between configuration and worker")
    inner = config.get("double_shortlist") if side == "arm" else None
    kwargs = dict(seed=seed, config=_shortlist_config(config),
                  reuse_successors=config.get("reuse_successors", False))
    if side == "arm" and "prior" in config and (
            arm != "learned" or inner is not None or correction is not None
            or any(config.get(k) for k in ("throw_components", "hybrid_bury", "wide_tail"))):
        raise ValueError("prior admission requires the plain learned shortlist arm")
    if side == "arm" and "wide_tail" in config and config.get("hybrid_bury"):
        bot = CWVWideTailBuryBot(evaluator, **kwargs, arm="hybrid")
    elif side == "arm" and "wide_tail" in config:
        bot = CWVWideTailBot(evaluator, **kwargs,
                             wide_tail=CWVWideTailConfig(**config["wide_tail"]))
    elif side == "arm" and "prior" in config:
        # #425 step 4: the learned prior prunes wide decisions on the ARM only;
        # it composes with nothing else in this first test (refused above).
        bot = CWVPriorAdmissionBot(evaluator, **kwargs,
                                   prior=CWVPriorAdmissionConfig(**config["prior"]))
    elif inner is not None:
        if inner.get("guidance") != "selection-fraction-ceil-v2":
            raise ValueError("double-shortlist guidance recipe is not selection-fraction-ceil-v2")
        bot = CWVDoubleShortlistBot(evaluator, **kwargs,
                                   inner_mode=inner["mode"],
                                   inner_worlds=inner["worlds"],
                                   inner_alternatives=4,
                                   inner_batch_size=inner["batch_size"],
                                   inner_reuse_successors=inner.get(
                                       "reuse_successors", False))
    else:
        if correction is None:
            cls = (CWVThrowComponentsBot if side == "arm" and
                   config.get("throw_components") else CWVShortlistBot)
            if config.get("hybrid_bury"):
                cls = (CWVThrowComponentsBuryBot if cls is CWVThrowComponentsBot
                       else CWVBuryBot)
                kwargs["arm"] = "hybrid"
            bot = cls(evaluator, **kwargs)
        else:
            cls = (CWVCorrectedRolloutBuryBot if config.get("hybrid_bury")
                   else CWVCorrectedRolloutBot)
            if config.get("hybrid_bury"):
                kwargs["arm"] = "hybrid"
            bot = cls(evaluator, **kwargs,
                      correction_mode=("levels" if side == "baseline" else correction["mode"]),
                      correction_worlds=correction["correction_worlds"],
                      residual_worlds=correction["residual_worlds"])
    bot.REPORT_FOLD_WORLDS = int(config["report_worlds"])
    # #339 layer 1: bound per window in config.json, applied to the ARM bot only.
    # A flat-shortlist baseline also reaches this point; it must stay at the
    # production default (a class attribute on MCBot, never modified).
    if side == "arm" and config.get("report_tie_keeps_incumbent"):
        bot.REPORT_TIE_KEEPS_INCUMBENT = True
    return bot


def work_counters(bots):
    out = duel.work_counters(bots)
    for bot in bots:
        for key, value in getattr(bot, "shortlist_counts", {}).items():
            name = "cwv_" + key
            out[name] = out.get(name, 0) + int(value)
        for key, value in getattr(bot, "double_shortlist_counts", {}).items():
            name = "double_" + key
            out[name] = out.get(name, 0) + int(value)
        for key, value in getattr(bot, "corrected_rollout_counts", {}).items():
            name = "correction_" + key
            out[name] = out.get(name, 0) + int(value)
        # the pv-search soft oracle's cumulative construction work (#707 S17;
        # `PVSearchBot.soft_oracle_counts`, absent while off), aborted
        # decisions included; production sampler counters are untouched
        for key, value in (getattr(bot, "soft_oracle_counts", None) or {}).items():
            name = "soft_oracle_" + key
            out[name] = out.get(name, 0) + int(value)
    for key in ("decision_cpu_seconds", "decision_wall_seconds",
                "shortlist_wall_seconds"):
        out[key] = float(sum(getattr(bot, key, 0.0) for bot in bots))
    # Cheap complete-world evaluations are intentionally separate from the
    # inherited full heuristic continuations; they never inflate rollouts.
    out["cheap_evaluations"] = int(
        out.get("cwv_cheap_evaluations", 0) + out.get("correction_model_evaluations", 0))
    correction_sampled = out.get("correction_sampled_worlds", 0)
    correction_residual = out.get("correction_residual_worlds", 0)
    out["full_rollout_accepted_worlds"] = int(
        out["accepted_worlds"] - out.get("cwv_cheap_worlds", 0)
        - correction_sampled + correction_residual)
    out["continuation_rollouts"] = int(out["rollouts"])
    out["total_rollouts"] = int(out["rollouts"])
    if any(hasattr(bot, "timeout_count") for bot in bots):
        out["decision_timeouts"] = sum(bot.timeout_count for bot in bots)
    if any(hasattr(bot, "double_shortlist_counts") for bot in bots):
        out["inner_continuation_rollouts"] = int(out.get("double_inner_full_rollouts", 0))
        out["outer_continuation_rollouts"] = (
            out["total_rollouts"] - out["inner_continuation_rollouts"])
    return out


def _recipe(config):
    ranks = config.get("trump_ranks")
    recipe = {
        "schema": config["schema"], "arm": config["arm"],
        "checkpoint_sha256": config["checkpoint_sha256"],
        "shortlist": config["shortlist"],
        "report_worlds": config["report_worlds"],
        "production_multiplier": config["production_multiplier"],
        "target_wall_multiplier": config["target_wall_multiplier"],
        "rank": RANK if not ranks else ranks[0] if len(ranks) == 1 else None,
    }
    # New receipts bind the requested mode.  A pre-mode config has no such
    # field and must continue to reopen its legacy shards as reference.
    if "encoding" in config:
        recipe["encoding"] = _encoding(config)
    if "reuse_successors" in config:
        recipe["reuse_successors"] = config["reuse_successors"]
    if "trump_ranks" in config:
        recipe["trump_ranks"] = config["trump_ranks"]
    for key in ("double_shortlist", "baseline", "decision_deadline", "throw_components",
                "hybrid_bury", "corrected_rollout", "wide_tail", "prior",
                "arm_policy", "arm_policy_identity", "round_kind", "oracle_worlds",
                "oracle_mix_k", "oracle_pin_q", "shadow_arm"):
        if key in config:
            recipe[key] = config[key]
    return recipe


def _side_bot(config, side, seed):
    """A seat's bot by side: the shadow primary is the one side `make_side` does not build."""
    if side == SHADOW_PRIMARY_SIDE:
        return make_shadow_primary(config, seed)
    return make_side(config, side, seed)


def _deadline_side(config, side, seed):
    """Top-level spawn factory; the child shares cached evaluators across seats."""
    return CwvTimedPolicy(_side_bot(config, side, seed))


#: ``config["deadline_child"]``: absent means one child per cluster, spawned at
#: its first registration and killed at its end.  ``PER_WORKER_CHILD`` keeps one
#: child per pool worker across clusters, reset before each one.  The key is an
#: execution setting, not part of the recipe, so shards from either mode reopen
#: against the other.
PER_WORKER_CHILD = "per-worker"

# Each pool worker runs its clusters on one thread, so thread-local storage is
# per worker under the process pool and per thread under a thread executor.
_worker_state = threading.local()


def _worker_session(deadline):
    """This worker's persistent session, reset for the cluster about to run."""
    held = getattr(_worker_state, "session", None)
    if held is not None and (held.factory is not _deadline_side
                             or held.seconds != deadline["seconds"]):
        held.close()
        held = None
    if held is None:
        held = _worker_state.session = DeadlineSession(_deadline_side, deadline["seconds"])
    # Bots, RNGs and receipts are per cluster; only the interpreter persists.
    held.reset()
    return held


def run_cluster(config, cluster):
    created = []
    deadline = config.get("decision_deadline")
    if deadline is not None and deadline != DEADLINE_RECIPE:
        raise ValueError("unsupported screen decision deadline recipe")
    child = config.get("deadline_child")
    if child is None:
        session = DeadlineSession(_deadline_side, deadline["seconds"]) if deadline else None
    elif child == PER_WORKER_CHILD and deadline:
        session = _worker_session(deadline)
    else:
        raise ValueError(f"unsupported deadline child mode {child!r}")
    shadow = config.get("shadow_arm")
    if shadow is not None:
        _validate_shadow_config(config)
    mirror_state = {}

    def build(side, seed):
        return (session.register(config, side, seed) if session
                else CwvTimedPolicy(_side_bot(config, side, seed)))

    def factory(_config, side, seed):
        if shadow is not None and side == "arm":
            wrapped = ShadowPolicy(build(SHADOW_PRIMARY_SIDE, seed), build("arm", seed), mirror_state)
        else:
            wrapped = build(side, seed)
        created.append((side, wrapped))
        return wrapped

    def full_factory(_config, side, seed):
        wrapped = build(side, seed)
        created.append((side, wrapped))
        return wrapped

    rank = rank_for(config, cluster)
    banker = banker_for(config, cluster)
    policy = base_policy_of(config)
    select_worlds, report_worlds = effective_baseline_budget(policy)
    base = duel.build_config(arm="none", base_policy=policy,
                             select_worlds=select_worlds,
                             report_worlds=report_worlds)
    seed = config["seed0"] + cluster
    games = []

    def game_factory(rng):
        game = (_game_factory_for(rank) if banker is None
                else _game_factory_for(rank, banker))(rng)
        games.append(game)
        return game

    rows, shadows = [], []
    try:
        for mirror in (0, 1):
            first = len(created)
            mirror_state.clear()
            mirror_state.update(identical=True, first_divergence=None)
            row = duel.play_screen_round(
                base, cluster, seed, mirror, bot_factory=factory,
                counter_fn=work_counters, game_factory=game_factory)
            if shadow is not None:
                arms = [wrapped for side, wrapped in created[first:] if side == "arm"]
                report = {
                    "mirror": mirror, "identical": mirror_state["identical"],
                    "first_divergence": mirror_state["first_divergence"],
                    "candidate_decisions": sum(arm.candidate_decisions for arm in arms),
                    "shadow_wall_seconds": round(sum(arm.shadow_wall_seconds for arm in arms), 4),
                    "primary_wall_secs": row[1]["wall_secs"],
                    "primary_history_sha256": row[0]["history_sha256"],
                }
                if not mirror_state["identical"]:
                    # Nothing of the shadowed game is the candidate's once it
                    # diverged: the mirror is replayed with the full candidate.
                    del created[first:]
                    games.pop()
                    row = duel.play_screen_round(
                        base, cluster, seed, mirror, bot_factory=full_factory,
                        counter_fn=work_counters, game_factory=game_factory)
                    report["replayed_wall_secs"] = row[1]["wall_secs"]
                shadows.append(report)
            rows.append(row)
        if len(rows) != len(games):
            raise ValueError("ranked screen game factory did not produce one game per mirror")
        for (record, _), game in zip(rows, games, strict=True):
            if record["trump_rank"] != rank:
                raise ValueError(f"cluster {cluster} dealt trump rank {record['trump_rank']!r}, expected {rank!r}")
            if banker is not None and record["banker"] != banker:
                raise ValueError(f"cluster {cluster} banker {record['banker']!r}, expected fixed {banker!r}")
            record["arm"] = config["arm"]
            if "trump_ranks" in config:
                round_state = getattr(game, "round", None)
                actual_suit = getattr(round_state, "trump_suit", None)
                if actual_suit is None:
                    if not getattr(round_state, "trump_is_nt", False):
                        raise ValueError(f"cluster {cluster} has no declared trump suit/NT witness")
                    actual_suit = "NT"
                if actual_suit not in ("S", "H", "D", "C", "NT"):
                    raise ValueError(f"cluster {cluster} has invalid actual trump suit {actual_suit!r}")
                record["trump_suit"] = actual_suit
        # a shadowed arm's traces are the candidate's own (ShadowPolicy)
        traced = [(side, policy.candidate if isinstance(policy, ShadowPolicy) else policy)
                  for side, policy in created]
        return {
            "schema": "cwv-shortlist-shard-v1", "cluster": cluster,
            "seed": seed, "rank": rank, "recipe": _recipe(config),
            "records": [record for record, _ in rows],
            "timings": [timing for _, timing in rows],
            "decision_traces": [{"mirror": i // 4, "side": side,
                                 "decisions": policy.decisions,
                                 "bury_decisions": getattr(policy, "bury_decisions", []),
                                 # only a policy that published declare records
                                 # (pv-search ``value_declare``) carries the key
                                 **({"declare_decisions": policy.__dict__["declare_decisions"]}
                                    if policy.__dict__.get("declare_decisions") else {})}
                                for i, (side, policy) in enumerate(traced)],
            # only a shadowed window carries the key, so every other shard is unchanged
            **({"shadow": shadows} if shadow is not None else {}),
        }
    except BaseException:
        # A child that saw a failed cluster, in play or in the round
        # validation and shard assembly after it, is never reused: no shard
        # is published and the next cluster starts from a fresh interpreter.
        if session:
            session.close()
        raise
    finally:
        if session and child is None:
            session.close()


def reopen_shard(path, config, cluster):
    shard = json.loads(path.read_text())
    rows = shard.get("records", [])
    seed = config["seed0"] + cluster
    rank = rank_for(config, cluster)
    if (shard.get("schema") != "cwv-shortlist-shard-v1"
            or shard.get("cluster") != cluster or shard.get("seed") != seed
            or shard.get("rank") != rank or shard.get("recipe") != _recipe(config)
            or len(rows) != 2 or [r.get("mirror") for r in rows] != [0, 1]
            or any(r.get("cluster") != cluster or r.get("seed") != seed
                   or r.get("trump_rank") != rank
                   or r.get("arm") != config["arm"]
                   or ("trump_ranks" in config
                       and r.get("trump_suit") not in ("S", "H", "D", "C", "NT"))
                   or ("round_kind" in config
                       and r.get("banker") != banker_for(config, cluster))
                   for r in rows)
            or ("shadow_arm" in config) != ("shadow" in shard)
            or ("shadow" in shard and (
                [s.get("mirror") for s in shard["shadow"]] != [0, 1]
                or any(type(s.get("identical")) is not bool for s in shard["shadow"])))):
        raise ValueError("completed shard does not match its mirrored pair and recipe")
    return shard


def _arm_description(config):
    """Describe the configured arm, including production's actual dose."""
    arm = config["arm"]
    if arm == "learned":
        return "flat exhaustive learned root shortlist"
    if arm == "uniform":
        return "flat exhaustive uniform root shortlist"
    if arm == "production":
        multiplier = int(config["production_multiplier"])
        return (f"production at N={BASELINE_SELECT_WORLDS * multiplier} "
                f"selection worlds, R={BASELINE_REPORT_WORLDS * multiplier} "
                "report worlds")
    if arm == "identity":
        return "production identity control"
    if arm == "policy":
        identity = config["arm_policy_identity"]
        if config.get("oracle_worlds"):
            return (f"DIAGNOSTIC registry policy {config['arm_policy']} ({identity['bot_class']}; "
                    "oracle worlds: the true deal, never served)")
        if config.get("oracle_mix_k"):
            return (f"DIAGNOSTIC registry policy {config['arm_policy']} ({identity['bot_class']}; "
                    f"soft oracle: {config['oracle_mix_k']} of the worlds the true deal, "
                    "never served)")
        if config.get("oracle_pin_q"):
            return (f"DIAGNOSTIC registry policy {config['arm_policy']} ({identity['bot_class']}; "
                    f"soft oracle: {config['oracle_pin_q']:g} of the hidden copies pinned to "
                    "their true holders per world, never served)")
        return f"served registry policy {config['arm_policy']} ({identity['bot_class']})"
    raise ValueError(f"unsupported CWV shortlist arm: {arm!r}")


def summary_for(shards, config):
    policy = base_policy_of(config)
    select_worlds, report_worlds = effective_baseline_budget(policy)
    base = duel.build_config(arm="none", base_policy=policy,
                             select_worlds=select_worlds,
                             report_worlds=report_worlds)
    result = duel.summarize(
        [record for shard in shards for record in shard["records"]], base,
        seed0=config["seed0"], replicates=1000)
    totals = result.get("work_totals", {})

    def ratio(key):
        denominator = totals.get("baseline", {}).get(key, 0)
        return (totals.get("arm", {}).get(key, 0) / denominator
                if denominator else None)

    wall_ratio = ratio("decision_wall_seconds")
    target = int(config["target_wall_multiplier"])
    result.update({
        "schema": "cwv-shortlist-summary-v1", "config": config,
        "arm": config["arm"],
        "arm_description": _arm_description(config),
        "rank": (RANK if "trump_ranks" not in config
                 else config["trump_ranks"][0] if len(config["trump_ranks"]) == 1 else None),
        "claim": "exploratory DEV paired screen; no equal-work or strength claim",
        "completed_clusters": len(shards),
        "requested_clusters": config["clusters"],
        "complete": len(shards) == config["clusters"],
        "arm_over_baseline_decision_cpu": ratio("decision_cpu_seconds"),
        "arm_over_baseline_decision_wall": wall_ratio,
        "target_wall_multiplier": target,
        "decision_wall_target_status": (
            "over_target" if wall_ratio is not None and wall_ratio > target
            else "within_target" if wall_ratio is not None else "unknown"),
        "equal_work_strength_claim": False,
        "exact_lead": exact_lead_summary(shards),
        "exact_follow": exact_follow_summary(shards),
        "exact_follow_points": exact_follow_points_summary(shards),
        "work_caveat": "Decision wall/CPU and cheap evaluations are measured separately; "
                        "a target overrun does not censor or invalidate outcomes.",
    })
    if "double_shortlist" in config or "baseline" in config:
        result["claim"] = "exploratory paired DEV strength estimate; not confirmation or deployment"
        result["arm_description"] = (
            "exhaustive learned root shortlist; bounded per-world perfect-information "
            "inner shortlist continuation, then terminal heuristic values and root MC-LCB"
            if "double_shortlist" in config else "flat exhaustive learned root shortlist")
        result["baseline_description"] = config.get("baseline", "production")
        result["work_caveat"] += (
            " Inner finalist continuations count separately and are included exactly once "
            "in total rollouts. Inner choices see sampled complete worlds, not true hidden hands.")
    if "corrected_rollout" in config:
        mode = config["corrected_rollout"]["mode"]
        result["arm_description"] = (
            "model-corrected shared-world rollout shortlist"
            if mode == "corrected" else "levels-only shared-world rollout shortlist")
        result["baseline_description"] = config.get("baseline", "production")
    if "wide_tail" in config:
        result["arm_description"] = (
            "wide-tail two-stage admission: coarse full legal set, production-anchor "
            "union, disjoint-world refinement; unchanged MC selection/report")
        result["wide_tail"] = config["wide_tail"]
        result["work_caveat"] += (
            " Wide-tail ranking is a policy change, not decision-preserving acceleration. "
            "Only the refinement pool receives remaining-world scores.")
    if config.get("hybrid_bury"):
        result["arm_description"] += "; full-completion hybrid bury on both sides"
        result["hybrid_bury"] = {
            "arm": "hybrid", "scope": "both sides",
            "serving_budget_seconds": None, "completion": "full",
        }
        result["work_caveat"] += (
            " Both sides use the full-completion CWV hybrid bury policy; this is "
            "not Fly 2s serving-budget parity.")
    if "trump_ranks" in config:
        records = [record for shard in shards for record in shard["records"]]
        by_rank = {rank: 0 for rank in config["trump_ranks"]}
        by_suit = {suit: 0 for suit in ("S", "H", "D", "C", "NT")}
        for record in records:
            rank = record.get("trump_rank")
            suit = record.get("trump_suit")
            if rank not in by_rank:
                raise ValueError(f"record trump rank {rank!r} is outside configured cycle")
            if suit not in by_suit:
                raise ValueError(f"record lacks a valid actual trump suit/NT: {suit!r}")
            by_rank[rank] += 1
            by_suit[suit] += 1
        result["trump_ranks"] = list(config["trump_ranks"])
        result["coverage"] = {"by_rank": by_rank, "by_trump_suit": by_suit}
    if "round_kind" in config:
        records = [record for shard in shards for record in shard["records"]]
        by_role = {"banker": 0, "attacker": 0}
        for record in records:
            by_role[record["arm_role"]] += 1
        result["round_kind"] = round_kind_of(config)
        result["arm_role_coverage"] = by_role
        result["claim"] += "; fixed-banker (later-round) deals, banker seat = cluster % 4"
    if config.get("decision_deadline"):
        result["decision_latency"] = latency_summary(shards)
        complete_accounting = all(row["work_accounting_complete"]
                                  for row in result["decision_latency"].values())
        result["work_accounting_complete"] = complete_accounting
        result["work_caveat"] += (
            " Both policies have a 300s total play deadline with SmartBot fallback."
            " Interrupted search counters/CPU are uncommitted lower bounds, not zero work.")
        if not complete_accounting:
            result["arm_over_baseline_decision_cpu"] = None
    if config.get("shadow_arm"):
        result["shadow_arm"] = shadow_summary(shards, config)
    return result


def shadow_summary(shards, config) -> dict:
    """How a shadowed window was produced: the mirrors the candidate shadowed
    identically (kept as the primary's round) and the ones it replayed, with
    the wall seconds of each path.  Execution accounting; it enters no outcome."""
    reports = [report for shard in shards for report in shard["shadow"]]
    identical = [r for r in reports if r["identical"]]
    replayed = [r for r in reports if not r["identical"]]
    return {
        "arm_policy": config["shadow_arm"]["arm_policy"],
        "mirrors": len(reports), "identical": len(identical), "replayed": len(replayed),
        "identical_fraction": len(identical) / len(reports) if reports else None,
        "candidate_decisions": sum(r["candidate_decisions"] for r in reports),
        "shadow_wall_seconds": round(sum(r["shadow_wall_seconds"] for r in reports), 4),
        "primary_wall_seconds": round(sum(r["primary_wall_secs"] for r in reports), 4),
        "replayed_wall_seconds": round(sum(r["replayed_wall_secs"] for r in replayed), 4),
        "first_divergence_methods": {
            method: sum(1 for r in replayed if (r["first_divergence"] or {}).get("method") == method)
            for method in ("decide_declare", "decide_bury", "decide_play")},
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arm", choices=ARMS, required=True)
    parser.add_argument("--arm-policy",
                        help="with --arm policy: the registry name of the served bot to screen "
                             "(registered from the SHENGJI_* environment, as the server does)")
    parser.add_argument("--shadow-arm",
                        help="with --arm policy: the registry name of the comparator whose game "
                             "each mirror plays, the arm shadowing it on the same states; a mirror "
                             "on which every arm action equals the comparator's is kept as the "
                             "arm's round, any other is replayed with the arm itself (ShadowPolicy)")
    parser.add_argument("--shadow-env", type=Path,
                        help="with --shadow-arm: the lane's frozen expected-window identity file "
                             "of the comparator (its registry environment and policy identity)")
    parser.add_argument("--checkpoint")
    parser.add_argument("--decision-deadline", type=float, default=300,
                        help="300s total play deadline (default); 0 explicitly selects legacy uncapped policy")
    parser.add_argument("--persistent-deadline-child", action="store_true",
                        help="keep one deadline child per pool worker across clusters, reset "
                             "before each cluster, instead of spawning one per cluster; "
                             "an execution setting outside the shard recipe")
    parser.add_argument("--worlds", type=int, default=1)
    parser.add_argument("--selection-worlds", type=int, default=30)
    parser.add_argument("--alternatives", type=int, default=4)
    parser.add_argument("--report-worlds", type=int, default=300)
    parser.add_argument("--production-multiplier", type=int, choices=(1, 3), default=1)
    parser.add_argument("--target-wall-multiplier", type=int, choices=(1, 3), default=1)
    parser.add_argument("--batch-size", type=int, default=128)
    parser.add_argument("--encoding", choices=("reference", "mlp-static"),
                        default="reference")
    parser.add_argument("--reuse-successors", action="store_true",
                        help="reuse equivalent leaves/inputs without changing action rows or model batches")
    parser.add_argument("--wide-tail", action="store_true",
                        help="DEV: >10000 legal actions use 2-world coarse top256 plus anchors, then 30 disjoint worlds")
    parser.add_argument("--value-head", choices=("outcome", "search-mean"), default=None,
                        help="#373 two-head checkpoints, ARM side only: which head the "
                             "arm's evaluator reads (default: the checkpoint's own value_head)")
    parser.add_argument("--prior-checkpoint", type=Path,
                        help="#425: policy-prior checkpoint (policy_prior.py); ARM side only, "
                             "prunes decisions above --prior-threshold to the union of per-world top lists")
    parser.add_argument("--prior-threshold", type=int, default=10_000)
    parser.add_argument("--prior-top", type=int, default=256)
    parser.add_argument("--report-tie-keeps-incumbent", action="store_true",
                        help="#339 layer 1 on the ARM side only: an exact report-fold tie keeps "
                             "the incumbent (MCBot.REPORT_TIE_KEEPS_INCUMBENT); the baseline "
                             "keeps the production default")
    parser.add_argument("--throw-components", action="store_true",
                        help="ARM only: admit direct components of model-shortlisted lead throws")
    parser.add_argument("--corrected-rollout", choices=("corrected", "levels"),
                        help="ARM only: shared-world model-corrected rollout selection")
    parser.add_argument("--correction-worlds", type=int, default=64)
    parser.add_argument("--residual-worlds", type=int, default=16)
    parser.add_argument("--hybrid-bury", action="store_true",
                        help="same default hybrid bury on both learned/flat-shortlist sides")
    parser.add_argument("--inner-mode", choices=("learned", "uniform", "heuristic"),
                        help="DEV: one extra trick of per-world shortlist continuation; learned root only")
    parser.add_argument("--inner-worlds", type=int, default=4,
                        help="guided fraction numerator over --selection-worlds; scaled to each accepted world set")
    parser.add_argument("--inner-batch-size", type=int, default=128)
    parser.add_argument("--inner-reuse-successors", action="store_true",
                        help="reuse exact inner successor leaves and evaluator inputs")
    parser.add_argument("--baseline", choices=("production", "flat-shortlist", "levels-shortlist"),
                        default="production")
    parser.add_argument("--baseline-policy", default=duel.DEFAULT_BASE_POLICY,
                        help="registry name of the opponent the arm plays against. Must be a "
                             "registered MCBot subclass -- the oracle arms subclass the baseline "
                             "class itself, so SmartBot and the heuristic are NOT usable here. "
                             "Default reproduces the historical baseline exactly.")
    parser.add_argument("--clusters", type=int, default=4)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--seed0", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--trump-ranks",
                        help="comma-separated distinct trump ranks for the cluster cycle")
    parser.add_argument("--round-kind", choices=ROUND_KINDS, default="first",
                        help="first (default): banker unknown, first declarer takes it; "
                             "fixed_banker: a later round, banker seat = cluster %% 4 and the "
                             "cluster's rank is the banker team's level")
    parser.add_argument("--cost-order-from", type=Path,
                        help="order pending clusters by prior shard wall time")
    args = parser.parse_args(argv)
    if args.decision_deadline != 0:
        validate_deadline(args.decision_deadline)
        if args.decision_deadline != 300:
            parser.error("screen recipe supports --decision-deadline 300 or legacy 0 only")
    if args.persistent_deadline_child and args.decision_deadline == 0:
        parser.error("--persistent-deadline-child requires the deadline child (--decision-deadline 300)")
    if (min(args.worlds, args.selection_worlds, args.alternatives,
            args.batch_size, args.clusters, args.workers) < 1
            or args.report_worlds < 30 or args.correction_worlds < 1
            or args.residual_worlds < 1):
        parser.error("positive worlds/alternatives/clusters/workers and >=30 report worlds required")
    if os.environ.get("SHENGJI_REQUIRE_VOIDS") != "1":
        parser.error("SHENGJI_REQUIRE_VOIDS=1 is required")
    if args.arm == "learned" and not args.checkpoint:
        parser.error("learned requires --checkpoint")
    if (args.arm == "policy") != bool(args.arm_policy):
        parser.error("--arm policy requires --arm-policy, and --arm-policy requires --arm policy")
    if bool(args.shadow_arm) != (args.shadow_env is not None):
        parser.error("--shadow-arm and --shadow-env go together")
    if args.shadow_arm and (args.arm != "policy" or args.shadow_arm == args.arm_policy):
        parser.error("--shadow-arm needs --arm policy and a comparator name other than --arm-policy")
    if args.arm == "policy" and (args.prior_checkpoint is not None or args.hybrid_bury
                                 or args.inner_mode is not None or args.value_head is not None
                                 or args.wide_tail or args.throw_components
                                 or args.corrected_rollout is not None
                                 or args.baseline != "production"):
        parser.error("--arm policy screens the served bot as registered; no shortlist options apply")
    if args.arm != "learned" and args.checkpoint:
        parser.error("--checkpoint is only valid for learned")
    if args.reuse_successors and args.arm != "learned":
        parser.error("--reuse-successors is only valid for learned")
    if args.report_tie_keeps_incumbent and args.arm != "learned":
        parser.error("--report-tie-keeps-incumbent is only valid for learned")
    if args.value_head is not None and args.arm != "learned":
        parser.error("--value-head is only valid for learned")
    if args.wide_tail and (args.arm != "learned" or args.worlds != 32
                           or args.alternatives != 4 or args.inner_mode is not None
                           or args.value_head is not None
                           or args.report_tie_keeps_incumbent):
        parser.error("--wide-tail requires isolated learned W32 ranking with four alternatives")
    if args.throw_components and (args.arm != "learned" or args.inner_mode is not None):
        parser.error("--throw-components requires learned without --inner-mode")
    if args.wide_tail and args.throw_components:
        parser.error("--wide-tail cannot be combined with --throw-components")
    if args.corrected_rollout is not None:
        if args.arm != "learned" or args.baseline not in ("flat-shortlist", "levels-shortlist"):
            parser.error("--corrected-rollout requires learned with a shortlist baseline")
        if args.baseline == "levels-shortlist" and args.corrected_rollout != "corrected":
            parser.error("levels-shortlist requires --corrected-rollout corrected")
        if (args.inner_mode is not None or args.value_head is not None
                or args.report_tie_keeps_incumbent or args.throw_components
                or args.wide_tail):
            parser.error("--corrected-rollout cannot be combined with inner/value-head/tie options")
        if args.residual_worlds > args.correction_worlds:
            parser.error("residual worlds must be <= correction worlds")
    if args.baseline == "levels-shortlist" and args.corrected_rollout != "corrected":
        parser.error("levels-shortlist requires --corrected-rollout corrected")
    if args.hybrid_bury and (args.arm != "learned" or args.baseline not in
                             ("flat-shortlist", "levels-shortlist")
                             or args.inner_mode is not None):
        parser.error("--hybrid-bury requires learned/shortlist without --inner-mode")
    if args.inner_mode is not None:
        if args.arm != "learned" or args.alternatives != 4:
            parser.error("--inner-mode requires a learned root with four alternatives plus incumbent")
        if min(args.inner_worlds, args.inner_batch_size) < 1:
            parser.error("inner worlds and batch size must be positive")
    if args.inner_reuse_successors and args.inner_mode is None:
        parser.error("--inner-reuse-successors requires --inner-mode")
    if args.baseline in ("flat-shortlist", "levels-shortlist") and args.arm != "learned":
        parser.error("shortlist baseline requires the learned checkpoint/root recipe")
    if args.prior_checkpoint is not None:
        if args.arm != "learned" or args.wide_tail or args.throw_components or args.hybrid_bury \
                or args.inner_mode is not None or args.corrected_rollout is not None:
            parser.error("--prior-checkpoint requires the plain learned arm")
        if min(args.prior_threshold, args.prior_top) < 1 or args.prior_top < args.alternatives + 1:
            parser.error("positive prior threshold and prior top > alternatives required")
    trump_ranks = None
    if args.trump_ranks is not None:
        try:
            trump_ranks = parse_trump_ranks(args.trump_ranks)
        except Exception as exc:
            parser.error(str(exc))
    with screen_output_lock(args.out):
        return _run_screen(args, trump_ranks)


def _run_screen(args, trump_ranks):
    checkpoint = str(Path(args.checkpoint).resolve()) if args.checkpoint else None
    checkpoint_sha = None
    checkpoint_recipe = None
    if args.arm == "learned":
        evaluator = shared_evaluator(
            checkpoint, threads=1, max_batch=args.batch_size,
            encoding=args.encoding,
            **({"value_head": args.value_head} if args.value_head else {}))
        checkpoint_sha = evaluator.checkpoint_sha256
        checkpoint_recipe = evaluator.identity()
    shortlist = CWVShortlistConfig(
        worlds=args.worlds, selection_worlds=args.selection_worlds,
        alternatives=args.alternatives, batch_size=args.batch_size,
        uniform=args.arm == "uniform")
    # Fail CLOSED on an unusable opponent, at configuration time rather than
    # inside a worker twenty minutes in. base_policy_class raises for anything
    # that is not a registered MCBot subclass.
    duel.base_policy_class(args.baseline_policy, require_mc=False)
    config = {
        "schema": "cwv-shortlist-config-v1", "arm": args.arm,
        "base_policy": args.baseline_policy,
        "checkpoint": checkpoint, "checkpoint_sha256": checkpoint_sha,
        "checkpoint_recipe": checkpoint_recipe,
        "encoding": args.encoding,
        "shortlist": asdict(shortlist), "batch_size": args.batch_size,
        "report_worlds": args.report_worlds,
        "production_multiplier": args.production_multiplier,
        "target_wall_multiplier": args.target_wall_multiplier,
        "seed0": args.seed0, "clusters": args.clusters,
        "source_sha256": execution_source_identity(Path(__file__).resolve().parents[1]),
        "runtime": {"python": platform.python_version(), "platform": platform.platform(),
                    "environment": {k: v for k, v in sorted(os.environ.items())
                                    if k.startswith("SHENGJI_") or k in (
                                        "OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS",
                                        "VECLIB_MAXIMUM_THREADS", "MKL_NUM_THREADS")}},
    }
    if args.decision_deadline:
        config["decision_deadline"] = dict(DEADLINE_RECIPE)
    if args.persistent_deadline_child:
        config["deadline_child"] = PER_WORKER_CHILD
    # Leave old/default recipes unchanged; enabled receipts explicitly bind it.
    if args.reuse_successors:
        config["reuse_successors"] = True
    if args.wide_tail:
        config["wide_tail"] = asdict(CWVWideTailConfig())
    if args.prior_checkpoint is not None:
        with Path(args.prior_checkpoint).open("rb") as handle:
            prior_sha = hashlib.file_digest(handle, "sha256").hexdigest()
        config["prior"] = asdict(CWVPriorAdmissionConfig(
            checkpoint=str(Path(args.prior_checkpoint).resolve()), checkpoint_sha256=prior_sha,
            threshold=args.prior_threshold, top=args.prior_top))
    if args.report_tie_keeps_incumbent:
        config["report_tie_keeps_incumbent"] = True
    if args.value_head is not None:
        config["value_head"] = args.value_head
    if args.throw_components:
        config["throw_components"] = True
    if args.corrected_rollout is not None:
        config["corrected_rollout"] = {
            "mode": args.corrected_rollout,
            "correction_worlds": args.correction_worlds,
            "residual_worlds": args.residual_worlds,
        }
    if args.hybrid_bury:
        config["hybrid_bury"] = True
    if trump_ranks is not None:
        config["trump_ranks"] = list(trump_ranks)
    if args.round_kind != "first":
        config["round_kind"] = args.round_kind
    if args.inner_mode is not None:
        config["double_shortlist"] = {
            "guidance": "selection-fraction-ceil-v2",
            "mode": args.inner_mode, "worlds": args.inner_worlds,
            "batch_size": args.inner_batch_size,
            "extra_tricks": 1, "alternatives": 4,
            "information": "per-sampled-world perfect information; simulation only",
        }
        if args.inner_reuse_successors:
            config["double_shortlist"]["reuse_successors"] = True
    if args.baseline != "production":
        config["baseline"] = args.baseline
    if args.arm == "policy":
        if oracle_worlds_requested():
            # the diagnostic (#707 S16): recorded in the receipt, and every
            # worker builds the arm with the harness hook (`make_side`)
            config["oracle_worlds"] = True
        # its soft variants (#707 S17 step 3), recorded the same way
        config.update(oracle_soft_requested())
        probe = make_bot(args.arm_policy, seed=0, **_arm_policy_kwargs(config))
        config["arm_policy"] = args.arm_policy
        config["arm_policy_identity"] = _policy_identity(probe)
        if args.shadow_arm:
            config["shadow_arm"] = shadow_arm_config(args.shadow_arm, args.shadow_env)
            _validate_shadow_config(config)
    cost_order = (_cost_order(args.cost_order_from, range(args.clusters), args.seed0,
                              trump_ranks=trump_ranks)
                  if args.cost_order_from is not None else None)
    if cost_order is not None:
        config["execution_order"] = cost_order
    bind_output_config(args.out, config)
    shards, pending = [], []
    for cluster in range(args.clusters):
        path = args.out / f"cluster-{cluster:05}.json"
        if path.exists():
            shards.append(reopen_shard(path, config, cluster))
        else:
            pending.append(cluster)
    if cost_order is not None:
        costs = cost_order["cluster_wall_secs"]
        pending.sort(key=lambda cluster: (-costs[str(cluster)], cluster))
    try:
        _run_pending(config, pending, shards, output=args.out, workers=args.workers,
                     task_fn=run_cluster)
    except Exception as exc:
        if not (args.out / "failure.json").exists():
            _publish(args.out / "failure.json", {
                "type": type(exc).__name__, "message": str(exc),
                "failed_clusters": [],
                "completed_clusters": sorted(s["cluster"] for s in shards),
                "recovery": "rerun the identical command; completed mirrored pairs are retained",
            })
        raise
    finally:
        if shards:
            _publish(args.out / "summary.json",
                     summary_for(sorted(shards, key=lambda s: s["cluster"]), config))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
