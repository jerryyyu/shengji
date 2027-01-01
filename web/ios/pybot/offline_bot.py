"""The app's offline bot: the served bot at each Bots level, deciding for the offline game.

The iOS app bundles this module with the unmodified ``shengji`` package, the
``fly.toml`` the release was cut from and the weight files it names.  The offline
game itself runs in the web page (``web/src/offline/server``); for a bot seat's
turn the page sends a decision request through the native ``ShengjiBot``
plugin, and this module answers it with the served bot.

A request carries what the game server holds for the round, so the bot is
handed the same ``Round`` the server hands it:

* ``deck``: the 108 card codes in deal order (the TypeScript and Python
  engines share card codes and deal order: ``Round`` deals ``deck[i]`` to seat
  ``i % 4`` and the last eight are the kitty);
* ``trump_rank`` and ``banker`` (``None`` on a game's first round), the
  arguments ``Game.start_round`` gives ``Round``;
* ``log``: every committed action of the round, in order: ``["deal", n]``
  (deal until ``n`` cards are out), ``["declare", seat, cards]``,
  ``["pass", seat]``, ``["finalize"]``, ``["bury", seat, cards]`` and
  ``["play", seat, cards]`` with the cards as submitted (the engine records a
  failed throw's forced part itself);
* ``kind`` (``declare``, ``bury`` or ``play``), ``seat`` and, for a declare,
  ``final``;
* ``token``: the page's name for this decision, and ``settle``: the page's
  verdicts on earlier decisions, ``[token, committed]`` in the order it
  reached them, applied before this decision (``settle``);
* ``level``: the table's Bots, ``beginner``, ``standard`` (the default when
  absent) or ``advanced``, as a casual room's ``bot_level``.

The three levels are the server's three room bots.  Advanced is the served bot
built from fly.toml.  Standard is ``server.make_relaxed_bot`` of a served bot
seeded the same: ``relaxed_play.build_casual``, the served declare and bury
with the S136 search-free scorer's card play under the near-best softmax, its
package (``models/<relaxed_play.CASUAL_PACKAGE>``) checked against
``relaxed_play.CASUAL_SHA256``.  Beginner is ``server.make_beginner_bot``,
``relaxed_play.build_beginner`` from the same package at wider noise.  As on
the server, a package that is missing or fails its sha256 leaves Beginner and
Standard playing the served bot.

Each level's bot object lives for the whole session, as the server's room bot lives for
the room: its RNG and its public-notice ledger carry over between decisions and
rounds.  As on the server, every committed play is shown to it
(``observe_public``), and each decision is searched on a copy of the bot that
becomes the bot only once the decision is committed (a bury or play also on a
copy of the round, and a declare on one when the bot's own declare gate sends
it to a search).  The round is rebuilt
by replaying the log, and replay is incremental: a request whose log extends
the previous one applies only the new actions.

Calls from the native plugin (JSON strings in and out): ``call(name, args)``
with ``init(payload_dir, out_dir, seed)`` (which builds every level), ``decide(request_json)`` and
``settle(token, accepted)``.
"""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import sys
import time
import tomllib
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import belief_bundle

MODEL_PREFIX = "/data/models/"
NATIVE_MODULES = ("shengji.engine._fast", "shengji.ai._cwv_math",
                  "shengji.ai._endgame_fast", "shengji.train._pv_fast", "shengji.train._reply_fast")
LOG_KINDS = ("deal", "declare", "pass", "finalize", "bury", "play")
LEVELS = ("beginner", "standard", "advanced")
DEFAULT_LEVEL = "standard"

# One session per level; _STATE is the one the current request decides in.
_SESSIONS: dict[str, dict] = {}
_STATE: dict = {}


class RequestError(ValueError):
    """A request that does not describe a live decision for its seat."""


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def served_env(payload_dir: str, out_dir: str) -> tuple[dict, dict]:
    """``(fly, env)``: fly.toml's ``[env]`` as written, and the same with every
    ``/data/models/<file>`` mapped to the bundled copy and the write paths
    under ``out_dir``.  Nothing else differs from the served environment."""
    with open(os.path.join(payload_dir, "fly.toml"), "rb") as f:
        fly = {str(k): str(v) for k, v in tomllib.load(f)["env"].items()}
    models = os.path.join(payload_dir, "models")
    env = {k: (os.path.join(models, v[len(MODEL_PREFIX):]) if v.startswith(MODEL_PREFIX) else v)
           for k, v in fly.items()}
    env["SHENGJI_LOG_DIR"] = os.path.join(out_dir, "logs")
    env["SHENGJI_DATA_DIR"] = out_dir
    return fly, env


@contextmanager
def resolved_model_files(env: dict[str, str]) -> Iterator[dict[str, str]]:
    """Give the served loader the pinned belief archive for the duration of boot."""
    belief = env.get(belief_bundle.BELIEF_KEY)
    if belief is None or not (ref := belief_bundle.sidecar(Path(belief))).is_file():
        yield env
        return
    with TemporaryDirectory(prefix="pybot-belief-") as work:
        restored = Path(work) / Path(belief).name
        with restored.open("xb") as output:
            belief_bundle.restore(ref, Path(env[belief_bundle.SHARED_KEY]),
                                  env["SHENGJI_PV_BELIEF_SHA256"], output=output)
        yield {**env, belief_bundle.BELIEF_KEY: str(restored)}


def verify_weights(env: dict) -> dict:
    """Every bundled weight file must hash to the sha256 fly.toml pins for it."""
    pins = {}
    for key, value in env.items():
        if key.endswith("_CKPT") and value.endswith(".npz"):
            got = _sha256(value)
            pins[os.path.basename(value)] = got
            want = env.get(key[:-len("_CKPT")] + "_SHA256")
            if want and want != got:
                raise RuntimeError(f"{key}: {value} sha256 {got} != {want}")
    return pins


def init(payload_dir: str, out_dir: str, seed: int = 13) -> str:
    """Build the served bot from the bundled fly.toml; returns its identity."""
    t0 = time.perf_counter()
    os.makedirs(out_dir, exist_ok=True)
    fly, env = served_env(payload_dir, out_dir)
    os.makedirs(env["SHENGJI_LOG_DIR"], exist_ok=True)
    # Keep the release environment while the served builder scopes the reconstructed path.
    os.environ.update(env)
    with resolved_model_files(env) as resolved:
        pins = verify_weights(resolved)
        t_hash = time.perf_counter()
        import numpy
        from shengji.eval import served_config
        from shengji.engine import fast as engine_fast
        t_import = time.perf_counter()
        name, bot = served_config.build_served_bot(resolved, seed=int(seed), expected_name=fly["SHENGJI_BOT"])
    t_build = time.perf_counter()
    # a copy of the bot before its first decision is the served bot freshly
    # built with this seed, which the server wraps for a Standard room
    standard, standard_error = standard_bot(copy.deepcopy(bot), standard_package(payload_dir), int(seed))
    beginner, beginner_error = beginner_bot(copy.deepcopy(bot), standard_package(payload_dir), int(seed))
    t_standard = time.perf_counter()
    if "torch" in sys.modules:
        raise RuntimeError("torch was imported on the served bot path")
    start_sessions({"advanced": bot, "standard": standard, "beginner": beginner})
    inputs_file = os.path.join(payload_dir, "BUNDLE_INPUTS")
    bundle_inputs = open(inputs_file).read().strip() if os.path.exists(inputs_file) else None
    ident = {
        "bot": name,
        # the digest the build phase printed over the sources this bundle was built from
        "bundle_inputs": bundle_inputs,
        "matches_fly_toml": name == fly["SHENGJI_BOT"],
        "levels": {"advanced": name, "standard": getattr(standard, "policy_name", name),
                   "beginner": getattr(beginner, "policy_name", name)},
        "standard_error": standard_error,
        "beginner_error": beginner_error,
        "seed": int(seed),
        "worlds": int(env["SHENGJI_PV_WORLDS"]),
        "fast_engine": engine_fast.HAVE_FAST,
        "native_loaded": sorted(m for m in NATIVE_MODULES if m in sys.modules),
        "weights_sha256": pins,
        "python": sys.version.split()[0],
        "numpy": numpy.__version__,
        "seconds": {"hash_weights": round(t_hash - t0, 3),
                    "import": round(t_import - t_hash, 3),
                    "build_bot": round(t_build - t_import, 3),
                    "build_standard": round(t_standard - t_build, 3),
                    "total": round(t_standard - t0, 3)},
    }
    print(f"[pybot] init {json.dumps(ident)}", flush=True)
    return json.dumps(ident)


def standard_package(payload_dir: str) -> str:
    """The bundled scorer package of the Standard level."""
    from shengji.train import relaxed_play
    return os.path.join(payload_dir, "models", relaxed_play.CASUAL_PACKAGE)


def standard_bot(served, path: str, seed: int):
    """``(bot, error)``: ``served`` wrapped as the Standard level, as
    ``server.make_relaxed_bot`` wraps a Standard room's served bot, with the
    scorer package at ``path``; or ``served`` itself and the reason when that
    package cannot be used."""
    from shengji.train import relaxed_play
    try:
        return relaxed_play.build_casual(served, path, seed=seed, sha256=relaxed_play.CASUAL_SHA256), None
    except Exception as exc:  # noqa: BLE001 - as the server, the table still plays
        print(f"[pybot] standard bots unavailable ({type(exc).__name__}: {exc}); "
              "Standard plays the served bot", flush=True)
        return served, f"{type(exc).__name__}: {exc}"[:200]


def beginner_bot(served, path: str, seed: int):
    """``(bot, error)``: ``served`` wrapped as the Beginner level, as
    ``server.make_beginner_bot`` wraps a Beginner room's served bot, with the
    same scorer package as Standard; or ``served`` itself and the reason when
    that package cannot be used."""
    from shengji.train import relaxed_play
    try:
        return relaxed_play.build_beginner(served, path, seed=seed, sha256=relaxed_play.CASUAL_SHA256), None
    except Exception as exc:  # noqa: BLE001 - as the server, the table still plays
        print(f"[pybot] beginner bots unavailable ({type(exc).__name__}: {exc}); "
              "Beginner plays the served bot", flush=True)
        return served, f"{type(exc).__name__}: {exc}"[:200]


def _new_session(bot) -> dict:
    return {"bot": bot, "decisions": 0, "pending": {}}


def start_sessions(bots: dict) -> None:
    """A fresh session for each level in ``bots`` (``{level: bot}``)."""
    global _STATE
    unknown = set(bots) - set(LEVELS)
    if unknown:
        raise ValueError(f"unknown levels {sorted(unknown)}")
    _SESSIONS.clear()
    for level, bot in bots.items():
        _SESSIONS[level] = _new_session(bot)
    _STATE = _SESSIONS.get(DEFAULT_LEVEL) or next(iter(_SESSIONS.values()))


def start_session(bot, level: str = DEFAULT_LEVEL) -> None:
    """Make ``bot`` the only session's bot, at ``level`` (tests pass their own)."""
    start_sessions({level: bot})


def _use(level) -> None:
    """Make ``level``'s session the one this request decides in."""
    global _STATE
    if level not in LEVELS:
        raise RequestError(f"unknown level {level!r}; one of {LEVELS}")
    if level not in _SESSIONS:
        raise RequestError(f"no {level} bot in this session")
    _STATE = _SESSIONS[level]


def clock_flags(bot, kind: str) -> dict:
    """What the wall clock did to the bot's last ``kind`` decision: ``fallback``
    (the serving budget expired or the search failed, and the heuristic move
    was played), ``exact_lead`` (the exact-lead stage's status when it did not
    complete) and ``leaf_deadline`` (the greedy-finish deadline fired).  Empty
    for a decision the clock did not touch."""
    attr = {"bury": "last_bury_record", "play": "last_decision_record"}.get(kind)
    record = getattr(bot, attr, None) if attr else None
    if not isinstance(record, dict):
        return {}
    flags = {}
    if record.get("work_complete") is False or str(record.get("schema", "")).endswith("fallback-v1"):
        flags["fallback"] = record.get("reason") or "fallback"
    status = record.get("exact_lead_status")
    if status not in (None, "ineligible", "complete", "single"):
        flags["exact_lead"] = status
    if record.get("leaf_greedy_deadline_fired_any", record.get("leaf_greedy_deadline_fired")):
        flags["leaf_deadline"] = True
    return flags


# Replay

class _DeckOrder:
    """The ``rng`` argument of ``Round``: its one shuffle lays out ``deck``."""

    def __init__(self, deck: list[str]):
        self.deck = deck

    def shuffle(self, items: list) -> None:
        if sorted(items) != sorted(self.deck):
            raise RequestError("deck is not a permutation of the 108-card deck")
        items[:] = self.deck


def _cards(value) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(c, str) for c in value):
        raise RequestError(f"cards must be a list of card codes, got {value!r}")
    return list(value)


def _seat(value) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value < 4:
        raise RequestError(f"bad seat {value!r}")
    return value


def _apply(rnd, entry, bot) -> None:
    """One committed action, applied as the server applies it."""
    if not isinstance(entry, list) or not entry or entry[0] not in LOG_KINDS:
        raise RequestError(f"bad log entry {entry!r}")
    kind = entry[0]
    if kind == "deal":
        n = entry[1]
        if not isinstance(n, int) or n < rnd._deal_pos or n > 100:
            raise RequestError(f"bad deal position {n!r}")
        while rnd._deal_pos < n:
            rnd.deal_next()
    elif kind == "declare":
        rnd.declare(_seat(entry[1]), _cards(entry[2]))
    elif kind == "pass":
        seat = _seat(entry[1])
        if rnd.phase == "declare":
            rnd.passed.add(seat)
        else:
            raise RequestError("a pass outside the declare window")
    elif kind == "finalize":
        rnd.finalize_declare()
    elif kind == "bury":
        rnd.bury(_seat(entry[1]), _cards(entry[2]))
    else:
        rnd.play(_seat(entry[1]), _cards(entry[2]))
        # the server shows the committed bot every committed play's public notice
        observe = getattr(bot, "observe_public", None)
        if observe is not None:
            try:
                observe(rnd)
            except Exception as exc:  # noqa: BLE001 - isolate all optional bot observer failures
                # The play already committed. Rebuilding would hit the same notice again.
                logging.warning("offline observe_public failed: %s", type(exc).__name__)


def _round_for(req: dict, bot):
    """The live round the request describes, reusing the cached replay when the
    request's log extends it."""
    from shengji.engine.round import Round
    deck = _cards(req.get("deck"))
    if len(deck) != 108:
        raise RequestError("deck must hold 108 cards")
    trump_rank, banker = req.get("trump_rank"), req.get("banker")
    if banker is not None:
        banker = _seat(banker)
    log = req.get("log")
    if not isinstance(log, list):
        raise RequestError("log must be a list")
    key = (tuple(deck), trump_rank, banker)
    rnd, start = None, 0
    cached = _STATE.get("replay")
    if cached is not None and cached["key"] == key:
        done = cached["log"]
        k = len(done)
        if log[:k] == done:
            rnd, start = cached["round"], k
        elif (k and done[-1][0] == "deal" and log[:k - 1] == done[:-1] and len(log) >= k
              and isinstance(log[k - 1], list) and log[k - 1][:1] == ["deal"]):
            # the last deal entry grew: dealing on to its new position is the same replay
            rnd, start = cached["round"], k - 1
    if rnd is None:
        rnd = Round(trump_rank, banker, _DeckOrder(deck))
    try:
        for entry in log[start:]:
            _apply(rnd, entry, bot)
    except Exception:
        _STATE.pop("replay", None)
        raise
    _STATE["replay"] = {"key": key, "round": rnd, "log": copy.deepcopy(log)}
    return rnd


def _position(req: dict) -> str:
    """The committed position a request was decided at: its round and its log."""
    return json.dumps([req.get("deck"), req.get("trump_rank"), req.get("banker"), req.get("log")],
                      separators=(",", ":"))


def decide(request_json: str) -> str:
    """The bot's action for the request's seat: ``{"cards": [...] | null, "seconds": s, "kind": k, "level": l}``.

    The decision runs on a copy of the bot, held under the request's ``token``
    until the page settles it (``settle``): the copy becomes the session's bot
    only when the page committed the decision, as ``server.py`` keeps a turn's
    copied bot only when ``_commit_bot_turn`` (or a gated declare) commits it.
    A held copy whose position the log has moved past is dropped unsettled."""
    req = json.loads(request_json)
    if not _SESSIONS:
        raise RuntimeError("the bot is not built yet")
    _use(req.get("level", DEFAULT_LEVEL))
    token = req.get("token")
    if not isinstance(token, str) or not token:
        raise RequestError("a request needs a token")
    kind, seat = req.get("kind"), _seat(req.get("seat"))
    t0 = time.perf_counter()
    # the page's verdicts on earlier decisions come first, in the order it reached them
    verdicts = req.get("settle") or []
    if not isinstance(verdicts, list):
        raise RequestError("settle must be a list of [token, committed]")
    for verdict in verdicts:
        if not (isinstance(verdict, list) and len(verdict) == 2 and isinstance(verdict[0], str)
                and isinstance(verdict[1], bool)):
            raise RequestError(f"bad verdict {verdict!r}")
        settle(verdict[0], verdict[1])
    bot = _STATE["bot"]
    position = _position(req)
    pending = _STATE.setdefault("pending", {})
    for old in [t for t, p in pending.items() if p["position"] != position]:
        del pending[old]
    rnd = _round_for(req, bot)
    t_replay = time.perf_counter()
    bot_copy = copy.deepcopy(bot)
    if kind == "declare":
        if rnd.phase not in ("deal", "declare"):
            raise RequestError(f"declare asked during {rnd.phase}")
        final = bool(req.get("final", False))
        value_declare = getattr(bot, "value_declare", False)
        gate = getattr(bot, "declare_gate", None)
        gated = value_declare and (not callable(gate) or gate(rnd, seat, final)[1])
        # the server searches a gated declare on a copied round; an inline one sees the live round
        cards = bot_copy.decide_declare(copy.deepcopy(rnd) if gated else rnd, seat, final=final)
        cards = list(cards) if cards else None
    elif kind in ("bury", "play"):
        if rnd.phase != kind or rnd.turn != seat:
            raise RequestError(f"{kind} asked for seat {seat} during {rnd.phase}, turn {rnd.turn}")
        round_copy = copy.deepcopy(rnd)
        if kind == "bury":
            cards = list(bot_copy.decide_bury(round_copy, seat))
        else:
            cards = list(bot_copy.decide_play(round_copy, seat))
    else:
        raise RequestError(f"unknown decision kind {kind!r}")
    pending[token] = {"bot": bot_copy, "position": position}
    t_end = time.perf_counter()
    _STATE["decisions"] += 1
    out = {"cards": cards, "seconds": round(t_end - t0, 4),
           "kind": kind, "level": next(lv for lv, s in _SESSIONS.items() if s is _STATE),
           "replay_seconds": round(t_replay - t0, 4), "n": _STATE["decisions"]}
    out.update(clock_flags(bot_copy, kind))
    return json.dumps(out)


def settle(token: str, accepted: bool) -> str:
    """The page's verdict on a decision: committed (``accepted``) or dropped.

    A committed decision's bot copy becomes the session's bot and every other
    held copy is dropped, since each was copied from the bot it replaces.  A
    dropped decision's copy is discarded, so a late, refused or overtaken
    answer leaves no trace in the bot.  A token no longer held (already
    settled, or passed by the log) changes nothing.  Tokens name decisions
    across levels, so the token is settled in whichever level's session holds it."""
    session = next((s for s in _SESSIONS.values() if token in s.get("pending", {})), _STATE)
    pending = session.setdefault("pending", {})
    held = pending.pop(token, None)
    adopted = bool(accepted) and held is not None
    if adopted:
        session["bot"] = held["bot"]
        pending.clear()
    return json.dumps({"token": token, "adopted": adopted, "held": held is not None})


def call(name: str, args_json: str) -> str:
    """The native bridge's single entry: ``name(*json.loads(args_json))``."""
    if name not in ("init", "decide", "settle"):
        raise ValueError(f"unknown pybot call {name!r}")
    return globals()[name](*json.loads(args_json))
