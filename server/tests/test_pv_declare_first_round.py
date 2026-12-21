"""The OPTIONAL first-round declaration rule of the pv-search bot, OFF BY
DEFAULT:

* ``value_declare_every_first`` (``SHENGJI_PV_VALUE_DECLARE_EVERY_FIRST``, token
  ``vdef``, requires ``value_declare``): in a round with no fixed banker the
  value-declare gate admits every chance with an option; with a fixed banker
  the gate is unchanged.  Only `PVSearchBot._declare_gate_name` changes; the
  record gains ``gate``.

Torch-free and package-free (stub evaluators, the real engine and heuristic).
Witnesses: (a) off: the release names are unchanged, the declare sequence of
12 seeded deals is the heuristic's with value declare off and the plain gate's
with it on, no new attribute is set; (b) names, digest, env parsing and the
refusals (vdef without vd); (c) vdef: every first-round chance
with an option is admitted (gate ``every_first`` exactly where the plain gate
would not have), the fixed-banker gate is unchanged, the served gate the
server reads agrees; (d) the screen wrapper carries the value-declare records.
"""
import copy
import random
import tomllib
from pathlib import Path

import pytest

from shengji.ai.heuristic import HeuristicBot
from shengji.engine.cards import RANKS
from shengji.engine.round import Round
from shengji.train import pv_search_policy as pv
from pv_lead_fixtures import RELEASE38_ENV, RELEASE38_NAME
from test_pv_admission_rules import (PRODUCTION_ENV, PRODUCTION_SHA, ZeroEvaluator, names,
                                     production_package)  # noqa: F401
from test_pv_value_declare import NTEvaluator, RaisingEvaluator, served
from release_fixtures import COMBO_KEYS

VD = "SHENGJI_PV_VALUE_DECLARE"
VDEF = "SHENGJI_PV_VALUE_DECLARE_EVERY_FIRST"
VDE = "SHENGJI_PV_VALUE_DECLARE_EVERY"
HEURISTIC = HeuristicBot()
#: release 43 (fly.toml at this head) with each flag, checkpoint id stubbed
RELEASE43_NAME = "pv-search-491ee4bf-w64-k8-div-rc-tb-la-dtr-r91979586-bury-hybrid-28570365d86b"
RELEASE43_VD = "pv-search-491ee4bf-w64-k8-div-rc-tb-la-dtr-vd-radd86676-bury-hybrid-6c1fb26b80e6"
RELEASE43_VDEF = "pv-search-491ee4bf-w64-k8-div-rc-tb-la-dtr-vd-vdef-rf4c6c3c2-bury-hybrid-2be7b44246f4"


def fresh(seed, first):
    """A seeded deal: a first round (no banker) or a fixed banker."""
    return Round(RANKS[seed % len(RANKS)], None if first else seed % 4, random.Random(seed))


def plain_gate(before, seat, final):
    """The gate as it was before this change (`PVSearchBot.declare_gate`, #952)."""
    options = before.declare_options(seat)
    return bool(options) and (final or HEURISTIC.decide_declare(before, seat, final=final) is not None)


def drive(rnd, bot, check=None):
    """The canonical declare loop (`ai.env.prepare_round`) with ``bot`` at every
    seat; ``check(rnd_before, seat, final, choice, record)`` sees every call."""
    def call(seat, final):
        before = copy.deepcopy(rnd)
        choice = bot.decide_declare(rnd, seat, final=final)
        if check is not None:
            check(before, seat, final, choice, getattr(bot, "last_declare_record", None))
        if choice:
            rnd.declare(seat, choice)

    while rnd.phase == "deal":
        seat, _, _ = rnd.deal_next()
        call(seat, False)
    for seat in range(4):
        call(seat, True)
    return rnd


def sequence(rnd, bot):
    out = []
    drive(rnd, bot, lambda before, seat, final, choice, record: out.append((seat, final, choice)))
    return out


def fly_env():
    """The RELEASE-43 env: production's fly.toml minus the value-declare and wide-bury lines.

    Production is release 45 (release 43 + SHENGJI_PV_VALUE_DECLARE + the wide value-only
    bury SHENGJI_PV_BURY_WIDE_VALUE/_K), so the flag-off identities below are derived from
    the documented release-43 rollback, exactly as test_bury_arms
    derive release 38."""
    env = _r49_env()
    assert env.get(VD) == "1"
    return {k: v for k, v in env.items()
            if k not in (VD, "SHENGJI_PV_BURY_WIDE_VALUE", "SHENGJI_PV_BURY_WIDE_K")
            and k not in COMBO_KEYS}   # release 46's combo lines


# ------------------------------------------------------------ (a) off: identity

def test_release_names_and_defaults_unchanged_when_off(production_package):
    assert names(RELEASE38_ENV) == [RELEASE38_NAME]
    assert names(fly_env()) == [RELEASE43_NAME]
    for raw in ("0", ""):
        assert names({**RELEASE38_ENV, VDEF: raw}) == [RELEASE38_NAME]
        assert names({**RELEASE38_ENV, VD: "1", VDEF: raw}) == names({**RELEASE38_ENV, VD: "1"})
    config = pv.PVSearchConfig(checkpoint_sha256=PRODUCTION_SHA, serving_budget_seconds=3.0)
    assert pv.recipe_digest(config) == "4a09aef5"
    payload = pv.recipe_payload(config)
    assert "value_declare_every_first" not in payload
    on = pv.recipe_payload(pv.PVSearchConfig(checkpoint_sha256=PRODUCTION_SHA, value_declare=True))
    assert "value_declare_every_first" not in on
    assert pv.PVSearchBot.value_declare_every_first is False


@pytest.mark.parametrize("first", [True, False])
@pytest.mark.parametrize("seed", range(12))
def test_off_declare_sequence_is_the_heuristic_with_value_declare_off(seed, first):
    bot = served(RaisingEvaluator())

    def check(before, seat, final, choice, record):
        assert choice == HEURISTIC.decide_declare(before, seat, final=final)
        assert record is None

    drive(fresh(seed, first), bot, check)
    assert bot.evaluator.calls == 0
    assert not {"last_declare_record", "value_declare", "value_declare_every_first"} & vars(bot).keys()


@pytest.mark.parametrize("first", [True, False])
@pytest.mark.parametrize("seed", range(12))
def test_off_declare_sequence_is_the_plain_gate_with_value_declare_on(seed, first):
    """With both new flags off, a value-declare bot admits exactly the chances
    the pre-change gate admitted and its records name only those gates; its
    declare sequence equals a bot pinned to the pre-change gate."""
    bot = served(NTEvaluator(), value_declare=True, value_declare_worlds=4)

    def check(before, seat, final, choice, record):
        assert (record is not None) == plain_gate(before, seat, final)
        if record is not None:
            assert record["gate"] == ("final" if final else "heuristic")
            assert record["schema"] == pv.VALUE_DECLARE_RECORD_SCHEMA

    got = []
    drive(fresh(seed, first), bot,
          lambda b, s, f, c, r: (check(b, s, f, c, r), got.append((s, f, c))))
    pinned = served(NTEvaluator(), value_declare=True, value_declare_worlds=4)
    pinned._declare_gate_name = (lambda rnd, seat, final, heuristic:
                                 (("final" if final else "heuristic")
                                  if plain_gate(rnd, seat, final) else None))
    assert got == sequence(fresh(seed, first), pinned)
    assert "value_declare_every_first" not in vars(bot)


# ------------------------------------------------------------ (b) names, env, refusals

def test_vdef_token_follows_vd(production_package):
    env = fly_env()
    assert names({**env, VD: "1"}) == [RELEASE43_VD]
    assert names({**env, VD: "1", VDEF: "1"}) == [RELEASE43_VDEF]
    vdef, = names({**RELEASE38_ENV, VD: "1", VDEF: "1"})
    assert vdef.startswith("pv-search-491ee4bf-w64-k8-div-rc-tb-la-vd-vdef-r")
    assert pv.RULE_TOKENS[-8:-3] == (("value_declare", "vd"), ("value_declare_every_first", "vdef"),
                                     ("value_declare_every", "vde"),
                                     ("value_declare_served_bury", "vdsb"),
                                     ("value_declare_pass_worlds", "vdpw"))   # then lpft, lgf, lgfx
    assert pv.RULE_FLAGS["VALUE_DECLARE_EVERY_FIRST"] == "value_declare_every_first"
    vd = pv.PVSearchConfig(checkpoint_sha256=PRODUCTION_SHA, value_declare=True)
    every = pv.PVSearchConfig(checkpoint_sha256=PRODUCTION_SHA, value_declare=True,
                              value_declare_every_first=True)
    base = pv.PVSearchConfig(checkpoint_sha256=PRODUCTION_SHA)
    assert len({pv.recipe_digest(c) for c in (base, vd, every)}) == 3
    assert pv.recipe_payload(every)["value_declare_every_first"] is True


@pytest.mark.parametrize("flag", [VDEF, VDE])
@pytest.mark.parametrize("bad", ["2", "true", "yes", " 1"])
def test_env_flags_refuse_anything_but_0_or_1(flag, bad):
    with pytest.raises(pv.PVSearchPolicyError, match="must be 0 or 1"):
        pv.pv_env_recipe({**PRODUCTION_ENV, VD: "1", flag: bad})


def test_env_parses_the_flags():
    recipe = pv.pv_env_recipe({**PRODUCTION_ENV, VD: "1", VDEF: "1"})
    assert recipe["value_declare"] is True and recipe["value_declare_every_first"] is True


def test_vdef_requires_value_declare(production_package):
    with pytest.raises(pv.PVSearchPolicyError, match="requires value_declare"):
        names({**RELEASE38_ENV, VDEF: "1"})
    with pytest.raises(pv.PVSearchPolicyError, match="requires value_declare"):
        names({**RELEASE38_ENV, VD: "0", VDEF: "1"})
    with pytest.raises(pv.PVSearchPolicyError, match="requires value_declare"):
        pv.recipe_payload(pv.PVSearchConfig(checkpoint_sha256="f" * 64,
                                            value_declare_every_first=True))
    with pytest.raises(pv.PVSearchPolicyError, match="requires value_declare"):
        served(value_declare_every_first=True)
    with pytest.raises(pv.PVSearchPolicyError, match="must be a bool"):
        served(value_declare=True, value_declare_every_first=1)


def test_every_gate_overlay_has_a_distinct_registered_identity(production_package):
    from shengji.eval import served_config

    env = {**RELEASE38_ENV, VD: "1", VDEF: "1"}
    baseline, = names(env)
    assert names({**env, VDE: "0"}) == [baseline]
    overlay = served_config.apply_overrides(env, ("vde",))
    widened, = names(overlay)
    assert pv.pv_env_recipe(overlay)["value_declare_every"] is True
    assert "-vd-vdef-vde-" in widened
    assert widened != baseline
    base_config = pv.PVSearchConfig(checkpoint_sha256=PRODUCTION_SHA, value_declare=True)
    widened_config = pv.PVSearchConfig(checkpoint_sha256=PRODUCTION_SHA, value_declare=True,
                                       value_declare_every=True)
    assert "value_declare_every" not in pv.recipe_payload(base_config)
    assert pv.recipe_payload(widened_config)["value_declare_every"] is True
    assert pv.recipe_digest(base_config) != pv.recipe_digest(widened_config)


def test_every_gate_requires_value_declare(production_package):
    with pytest.raises(pv.PVSearchPolicyError, match="value_declare_every requires value_declare"):
        names({**RELEASE38_ENV, VDE: "1"})
    with pytest.raises(pv.PVSearchPolicyError, match="value_declare_every requires value_declare"):
        served(value_declare_every=True)
    with pytest.raises(pv.PVSearchPolicyError, match="value_declare_every must be a bool"):
        served(value_declare=True, value_declare_every=1)


@pytest.mark.parametrize("first", [True, False])
def test_every_gate_evaluates_legal_chances_in_both_round_kinds(first):
    from shengji.train.search_screen import TimedPolicy

    bot = served(NTEvaluator(), value_declare=True, value_declare_every=True,
                 value_declare_worlds=2)
    baseline = served(NTEvaluator(), value_declare=True, value_declare_every_first=True,
                      value_declare_worlds=2)
    policy = TimedPolicy(bot)
    expected = []

    def check(before, seat, final, choice, record):
        options = before.declare_options(seat)
        assert bot.declare_gate(before, seat, final)[1] is bool(options)
        assert (record is not None) is bool(options)
        assert choice is None or choice in options
        if record is None:
            return
        gate = "every_first" if first else "every"
        if plain_gate(before, seat, final):
            gate = "final" if final else "heuristic"
        assert record["gate"] == gate
        if gate == "every":
            assert "value_declare_every" not in vars(baseline)
            assert baseline.declare_gate(before, seat, final) == (None, False)
            assert baseline.decide_declare(before, seat, final) is None
            assert baseline.last_declare_record is None
        assert record["evaluated"] and record["worlds_completed"] == 2
        expected.append(gate)

    drive(fresh(5, first), policy, check)
    assert ("every_first" if first else "every") in expected
    assert [row["gate"] for row in policy.declare_decisions] == expected


def test_fixed_banker_extra_chance_reaches_server_search():
    import asyncio

    from shengji.api import server as srv
    from shengji.engine.game import Game

    rnd = fresh(5, False)
    while rnd.phase == "deal":
        seat, _, _ = rnd.deal_next()
        if rnd.declare_options(seat) and HEURISTIC.decide_declare(rnd, seat) is None:
            break
    else:
        pytest.fail("seed must offer a fixed-banker chance the heuristic skips")

    game = Game(random.Random(0))
    game.round = rnd
    bot = served(ZeroEvaluator(), value_declare=True, value_declare_every_first=True,
                 value_declare_every=True, value_declare_worlds=2)
    room = srv.Room(code="VDE", game=game, bot=bot,
                    seats=[srv.Seat(str(s), is_bot=True) for s in range(4)])
    events = []
    room.log_event = lambda kind, **fields: events.append((kind, fields))
    assert asyncio.run(srv._bot_declares(room, [seat]))
    records = [fields["record"] for kind, fields in events if kind == "declare_decision"]
    record, = records
    assert record["gate"] == "every" and record["evaluated"]
    assert record["worlds_completed"] == 2
    assert room.bot is not bot
    assert rnd.declaration is None


# ------------------------------------------------------------ (c) vdef: the gate

@pytest.mark.parametrize("seed", range(12))
def test_vdef_admits_every_first_round_chance_with_an_option(seed):
    bot = served(NTEvaluator(), value_declare=True, value_declare_every_first=True,
                 value_declare_worlds=4)
    assert bot.value_declare_every_first is True
    gates = []

    def check(before, seat, final, choice, record):
        options = before.declare_options(seat)
        assert (record is not None) == bool(options)
        assert choice is None or choice in options
        if record is None:
            assert choice == HEURISTIC.decide_declare(before, seat, final=final)
            return
        assert record["schema"] == pv.VALUE_DECLARE_RECORD_SCHEMA
        assert record["gate"] in pv.VALUE_DECLARE_GATES
        assert (record["gate"] == "every_first") == (not plain_gate(before, seat, final))
        assert record["worlds"] == record["worlds_completed"] == 4
        assert record["evaluated"] and record["fallback_reason"] is None
        gates.append(record["gate"])
        # the served gate (what the server reads) agrees with the decision's
        assert bot.declare_gate(before, seat, final)[1] is True

    drive(fresh(seed, True), bot, check)
    # a grace-window chance exists only while some seat still has an option
    # (often none: with every chance admitted the strongest declaration is in early)
    assert "every_first" in gates


@pytest.mark.parametrize("seed", range(12))
def test_vdef_leaves_the_fixed_banker_gate_unchanged(seed):
    bot = served(NTEvaluator(), value_declare=True, value_declare_every_first=True,
                 value_declare_worlds=4)
    plain = served(NTEvaluator(), value_declare=True, value_declare_worlds=4)

    def check(before, seat, final, choice, record):
        assert before.banker is not None
        assert (record is not None) == plain_gate(before, seat, final)
        if record is not None:
            assert record["gate"] == ("final" if final else "heuristic")
        assert bot.declare_gate(before, seat, final) == plain.declare_gate(before, seat, final)

    got = []
    drive(fresh(seed, False), bot, lambda b, s, f, c, r: (check(b, s, f, c, r), got.append((s, f, c))))
    assert got == sequence(fresh(seed, False), plain)


def test_vdef_gate_names_direct():
    bot = served(ZeroEvaluator(), value_declare=True, value_declare_every_first=True)
    rnd = Round("2", None, random.Random(3))
    while rnd.phase == "deal":
        seat, _, _ = rnd.deal_next()
        heuristic = HEURISTIC.decide_declare(rnd, seat)
        gate = bot._declare_gate_name(rnd, seat, False, heuristic)
        if not rnd.declare_options(seat):
            assert gate is None
        elif heuristic is not None:
            assert gate == "heuristic"
        else:
            assert gate == "every_first"
        if heuristic:
            rnd.declare(seat, heuristic)
    for seat in range(4):
        heuristic = HEURISTIC.decide_declare(rnd, seat, final=True)
        gate = bot._declare_gate_name(rnd, seat, True, heuristic)
        assert gate == ("final" if rnd.declare_options(seat) else None)


# ------------------------------------------------------------ (d) the screen wrapper

def test_the_screen_wrapper_carries_the_value_declare_records():
    from shengji.train.search_screen import TimedPolicy
    every = TimedPolicy(served(NTEvaluator(), value_declare=True, value_declare_every_first=True,
                               value_declare_worlds=2))
    off = TimedPolicy(served(ZeroEvaluator()))
    for policy in (every, off):
        drive(fresh(5, True), policy)
    assert "declare_decisions" not in vars(off)
    rows = every.declare_decisions
    assert rows and "every_first" in {r["gate"] for r in rows}
    assert {r["gate"] for r in rows} <= set(pv.VALUE_DECLARE_GATES)
    assert all(r["schema"] == pv.VALUE_DECLARE_RECORD_SCHEMA for r in rows)


def _r49_env():
    """Release 49's ``fly.toml`` env: the repo's, with release 50 rolled back (the
    release-49 recipe the identities in this module are derived from)."""
    from release_fixtures import release_env
    return release_env(49)
