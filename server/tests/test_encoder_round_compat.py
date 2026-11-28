"""The differential proof behind the round.py encoder allowance (#634).

WHY THIS FILE EXISTS.  `cwv_encoder_compat.ROUND_EQUIVALENT_SOURCES` lets a
checkpoint built before #621 load on a tree that has it.  That is a hole in a
safety guard whose whole job is to stop a net scoring an encoding it was not
trained on, so the hole has to be EARNED: not by reading the diff and judging
the notice harmless, but by encoding the same states under BOTH revisions of
`engine/round.py` and showing the bytes are identical.

The release-30 revision is kept verbatim at tests/data/round_release30.py.txt,
so this test compares against the actual historical source rather than against
a description of it.
"""
from __future__ import annotations

import hashlib
import os
import pathlib

import numpy as np
import pytest

from shengji.ai import cwv_encoder_compat as compat
from shengji.ai.cwv_policy import local_encoder_identity

LEGACY = pathlib.Path(__file__).parent / "data" / "round_release30.py.txt"
CURRENT = pathlib.Path(compat.__file__).parent.parent / "engine" / "round.py"


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


# -- the pair is the pair we think it is ------------------------------------

def test_the_blessed_pair_names_the_real_sources():
    """A stale entry would silently stop applying; catch that, loudly."""
    current, legacy = _sha(CURRENT), _sha(LEGACY)
    assert current in compat.ROUND_EQUIVALENT_SOURCES, (
        "engine/round.py changed again; the allowance no longer covers this tree. "
        "Re-run the differential test and add the new pair deliberately.")
    predecessor = compat.ROUND_EQUIVALENT_SOURCES[current]
    assert predecessor == compat.ROUND_WITH_NOTICE
    assert compat.ROUND_EQUIVALENT_SOURCES[predecessor] == legacy


def test_the_allowance_rebuilds_release_30s_identity():
    """The exact hash release 30's package declares, rebuilt from this tree."""
    assert compat.round_notice_identity(local_encoder_identity(2)) == (
        "a56679bbd1709a5def52dcb7ee0a2879b760661f8d34556609849dfd09e17fa4")


# -- the differential proof: BOTH revisions actually execute ---------------
#
# The first version of this file compared the current Round against a shallow
# copy of itself with `notice` deleted.  That never ran release 30's code at
# all, so it could not have detected a changed transition, and it missed the
# other state the notice adds (`_notice_plays_left`).  Worse, it collected
# mutable round references and encoded them later, so its "40 states" were one
# object in its final position (Codex, #635).
#
# This replays the SAME seeded deals under BOTH revisions -- the legacy module
# is patched into engine.game, so release 30's Round runs deal, declare, bury
# and play -- forces the second replay through the FIRST one's exact action
# script so the two traverse identical states by construction, and encodes at
# each decision BEFORE the round mutates.

LEGACY_MODULE = "shengji.engine._round_release30"


def _load_legacy_round():
    """Import release 30's round.py as a package submodule.

    It uses relative imports (`from .cards import ...`), so it has to be loaded
    under the `shengji.engine` package or those fail; a top-level module name
    would raise ImportError rather than exercise anything.
    """
    return _load_round(LEGACY, LEGACY_MODULE)


def _load_round(path, module_name):
    import importlib.machinery
    import importlib.util
    import sys

    if module_name in sys.modules:
        return sys.modules[module_name]
    loader = importlib.machinery.SourceFileLoader(module_name, str(path))
    spec = importlib.util.spec_from_loader(module_name, loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    loader.exec_module(module)
    return module


# EXPLICIT VERSION MATRIX, FAIL CLOSED (Codex, #635).  The first version of this
# discovered encodable versions with a bare try/except and SILENTLY DROPPED v6 --
# the same silent-narrowing failure that nearly let #633's gates report six empty
# passes.  Coverage is declared here, and a version that stops behaving as
# declared fails the suite rather than quietly leaving the matrix.
PROVEN_VERSIONS = (1, 2, 4, 5)

#: v6 is NOT reachable through this harness for a documented ENGINE reason, not
#: an incidental error, and that reason is asserted below.  Because it is
#: unproven here, the allowance REFUSES it outright rather than inheriting a
#: guarantee nothing established.  If v6 becomes widenable this test fails and
#: the matrix has to be extended deliberately.
UNREACHABLE_VERSIONS = {6: "cannot be widened from a v1 tensor"}


def _sample_round(seed=99260924):
    import random

    from shengji.ai.env import prepare_round
    from shengji.ai.heuristic import HeuristicBot
    from shengji.engine.game import Game

    return prepare_round(Game(random.Random(seed)), [HeuristicBot() for _ in range(4)])


def test_every_proven_version_really_encodes():
    """No silent drops: every declared version must work, or the suite fails."""
    from shengji.train.policy_prior import flat_input, root_tensors

    rnd = _sample_round()
    for v in PROVEN_VERSIONS:
        assert flat_input(root_tensors(rnd, rnd.turn, v), v).size, f"v{v} empty"


@pytest.mark.parametrize("version,reason", sorted(UNREACHABLE_VERSIONS.items()))
def test_unreachable_versions_fail_for_the_stated_reason(version, reason):
    """A declared exclusion, not a swallowed exception."""
    from shengji.train.policy_prior import flat_input, root_tensors

    rnd = _sample_round()
    with pytest.raises(Exception) as excinfo:                     # noqa: PT011
        flat_input(root_tensors(rnd, rnd.turn, version), version)
    assert reason in str(excinfo.value), (
        f"v{version} now fails for a different reason: {excinfo.value}")


def test_the_allowance_refuses_a_version_it_cannot_prove():
    """Fail closed: an unproven version must not inherit the allowance."""
    current = dict(local_encoder_identity(2))
    for version in UNREACHABLE_VERSIONS:
        assert compat.round_notice_identity(dict(current, enc_version=version)) is None


def _trace(seed, versions, *, legacy=False, script=None, limit=60):
    """Play one deal and snapshot the encoder's input at every decision.

    Snapshots are taken BEFORE `rnd.play`, and `flat_input` returns a fresh
    array, so nothing here aliases a mutating round.
    """
    import random

    from shengji.ai.env import prepare_round
    from shengji.ai.heuristic import HeuristicBot
    from shengji.engine import game as game_module
    from shengji.train.policy_prior import flat_input, root_tensors

    original = game_module.Round
    if legacy:
        game_module.Round = _load_legacy_round().Round
    try:
        game = game_module.Game(random.Random(seed))
        bots = [HeuristicBot() for _ in range(4)]
        rnd = prepare_round(game, bots)
        expected = LEGACY_MODULE if legacy else "shengji.engine.round"
        assert type(rnd).__module__ == expected, (
            f"replay ran {type(rnd).__module__}, not {expected}")
        states, played = [], []
        while rnd.phase == "play" and len(states) < limit:
            seat = rnd.turn
            states.append((seat, {v: flat_input(root_tensors(rnd, seat, v), v)
                                  for v in versions}))
            action = list(script[len(played)]) if script else bots[seat].decide_play(rnd, seat)
            rnd.play(seat, action)
            played.append(list(action))
        return states, played
    finally:
        game_module.Round = original


@pytest.mark.parametrize("seed", [98260924, 98260925, 98260926])
def test_both_revisions_encode_identical_tensors(seed):
    """The load-bearing proof: release 30's Round and this one, same deals."""
    versions = PROVEN_VERSIONS

    live, script = _trace(seed, versions)
    old, replayed = _trace(seed, versions, legacy=True, script=script)

    assert len(live) >= 20, f"only {len(live)} decisions reached"
    assert len(live) == len(old), "the two revisions diverged in length"
    assert script[:len(replayed)] == replayed, "the legacy replay did not follow the script"

    for index, ((seat_a, a), (seat_b, b)) in enumerate(zip(live, old)):
        assert seat_a == seat_b, f"seat diverged at decision {index}"
        for v in versions:
            assert a[v].tobytes() == b[v].tobytes(), (
                f"encoder v{v} differs at decision {index}, seat {seat_a}")


def test_overcalled_declarations_preserve_all_encoder_tensors(tmp_path, monkeypatch):
    import random

    from shengji.ai.heuristic import HeuristicBot
    from shengji.engine.round import Round
    from shengji.rl import value_afterstate
    from shengji.rl.encode_versions import OBS_DIM_BY_VERSION, encode_obs
    from shengji.rl.value_afterstate_v2 import tensors_from_round
    from shengji.train.policy_prior import root_tensors

    # Reconstruct the exact predecessor from the two additions. The digest
    # verifies the executable test source against the archived revision.
    old_source = CURRENT.read_bytes()
    for addition in (
        b"        self.declarations: list[dict] = []\n",
        b"        # A stronger declaration supersedes trump, but the cards already shown stay public.\n"
        b"        previous = getattr(self, \"declarations\", None)\n"
        b"        if previous is None:\n"
        b"            previous = [self.declaration] if self.declaration else []\n",
        b"        self.declarations = [*previous, self.declaration]\n",
    ):
        assert old_source.count(addition) == 1
        old_source = old_source.replace(addition, b"")
    assert hashlib.sha256(old_source).hexdigest() == compat.ROUND_WITH_NOTICE
    path = tmp_path / "round_before_declaration_history.py"
    path.write_bytes(old_source)
    old_round = _load_round(path, "shengji.engine._round_before_declaration_history").Round

    live, old = [cls("2", 0, random.Random(206)) for cls in (Round, old_round)]
    declarations = [(1, ["D2"]), (1, ["D2", "D2"]), (3, ["LJ", "LJ"])]
    for rnd in (live, old):
        while rnd.phase == "deal":
            rnd.deal_next()
        for seat, cards in declarations:
            rnd.declare(seat, cards)
        rnd.finalize_declare()
        rnd.bury(0, rnd.kitty)
    assert [(decl["seat"], decl["cards"]) for decl in live.declarations] == declarations
    assert not hasattr(old, "declarations")

    versions = compat.DECLARATION_PROVEN_VERSIONS
    assert set(versions) == OBS_DIM_BY_VERSION.keys()

    def encode(rnd, seat, version, opening):
        if version == 6:
            # v6 encodes the corrected observation directly. Its shared
            # history, world and perspective are compared at v1.
            array = np.asarray(encode_obs(rnd, seat, version=6), dtype=np.float32)
            return (array.tobytes(),)
        with monkeypatch.context() as patch:
            # Use the exact engine class being tested so the reference
            # encoder runs its normal validator on both revisions.
            patch.setattr(value_afterstate, "Round", type(rnd))
            if opening:
                tensors = root_tensors(rnd, seat, version)
            else:
                tensors = tensors_from_round(rnd, seat, version=version)
        return tuple(getattr(tensors, field).tobytes()
                     for field in ("public", "history", "world", "perspective"))

    bot = HeuristicBot()
    for play_index in range(16):
        assert old.turn == live.turn
        for seat in range(4):
            for version in versions:
                a, b = [encode(rnd, seat, version, opening=play_index == 0)
                        for rnd in (live, old)]
                assert a == b, f"v{version} diverged at decision {play_index}, seat {seat}"
        seat = live.turn
        action = bot.decide_play(live, seat)
        live.play(seat, action)
        old.play(seat, action)


def test_distinct_states_were_actually_compared():
    """Guard against the defect this test had: one object counted many times."""
    versions = PROVEN_VERSIONS
    live, _ = _trace(98260924, versions)
    distinct = {a[versions[0]].tobytes() for _, a in live}
    assert len(distinct) >= 20, (
        f"{len(live)} decisions produced only {len(distinct)} distinct encodings; "
        "the snapshots are aliasing a mutating round again")


def test_the_notice_state_itself_does_not_move_the_tensors():
    """Set the notice explicitly, since a failed throw is rare in random play.

    `_set_notice` writes `notice` AND `_notice_plays_left`; release 30 has
    neither. If the encoder read either, this would differ.
    """
    import random

    from shengji.ai.env import prepare_round
    from shengji.ai.heuristic import HeuristicBot
    from shengji.engine.game import Game
    from shengji.train.policy_prior import flat_input, root_tensors

    versions = PROVEN_VERSIONS
    game = Game(random.Random(98260927))
    bots = [HeuristicBot() for _ in range(4)]
    rnd = prepare_round(game, bots)
    seat = rnd.turn
    before = {v: flat_input(root_tensors(rnd, seat, v), v) for v in versions}

    rnd._set_notice(seat, ["S2", "S3"], ["S2"])
    assert rnd.notice is not None and rnd._notice_plays_left == rnd.NOTICE_PLAYS
    after = {v: flat_input(root_tensors(rnd, seat, v), v) for v in versions}
    for v in versions:
        assert before[v].tobytes() == after[v].tobytes(), f"v{v} moved when the notice was set"

    # and while it ages
    for _ in range(3):
        rnd._age_notice()
    aged = {v: flat_input(root_tensors(rnd, seat, v), v) for v in versions}
    for v in versions:
        assert before[v].tobytes() == aged[v].tobytes(), f"v{v} moved while the notice aged"


def test_a_REAL_failed_throw_encodes_the_same_under_both_revisions():
    """A forced throw, exercised for real, in BOTH revisions (Codex, #635).

    Heuristic bots never attempt a losing throw -- I searched 130 deals and
    found none -- so setting `notice` by hand was the only coverage this file
    had, and that never exercises the ENGINE path that produces it. This builds
    the situation deterministically: the leader holds two cards of a plain suit
    and an opponent holds the ace, so the throw fails and the engine forces the
    lowest card.

    The current revision records a notice; release 30 has no such concept. The
    forced play and the encoder's view of the resulting state must match anyway.
    """
    import random

    from shengji.ai.env import prepare_round
    from shengji.ai.heuristic import HeuristicBot
    from shengji.engine import game as game_module
    from shengji.train.policy_prior import flat_input, root_tensors

    def run(legacy):
        original = game_module.Round
        if legacy:
            game_module.Round = _load_legacy_round().Round
        try:
            rnd = prepare_round(game_module.Game(random.Random(98260924)),
                                [HeuristicBot() for _ in range(4)])
            seat = rnd.turn
            suit = next(c for c in "SHDC" if c != rnd.ordering.trump_suit)
            throw = [f"{suit}5", f"{suit}6"]
            rnd.hands[seat] = list(throw) + rnd.hands[seat][:6]
            rnd.hands[(seat + 1) % 4] = [f"{suit}A"] + rnd.hands[(seat + 1) % 4][:7]
            rnd.play(seat, throw)
            played = [list(p.cards) for p in rnd.trick.plays]
            after = {v: flat_input(root_tensors(rnd, rnd.turn, v), v)
                     for v in PROVEN_VERSIONS}
            return played, after, getattr(rnd, "notice", None)
        finally:
            game_module.Round = original

    live_played, live_after, notice = run(False)
    old_played, old_after, old_notice = run(True)

    assert notice is not None and notice["kind"] == "failed_throw", (
        "the throw did not actually fail; this test would prove nothing")
    assert notice["attempted"] == [f"{s}" for s in notice["attempted"]]
    assert old_notice is None, "release 30 should have no notice concept"
    assert live_played == old_played, "the forced play itself diverged"
    for v in PROVEN_VERSIONS:
        assert live_after[v].tobytes() == old_after[v].tobytes(), (
            f"v{v} differs after a real failed throw")


def test_a_REJECTED_play_reconstructs_identically_in_both_revisions():
    """The reconstruction path, which is where #621's own bug lived.

    Codex, #635: the forced-throw test covers the direct transition only. The
    harder case is a play the engine REFUSES. #621 originally aged the notice
    BEFORE validation, so eight rejected follows erased it; the fix moved the
    ageing past `_remove` and routed the set through `pending_notice`. That
    makes rejection the one path where the notice bookkeeping touches state
    reconstruction, and therefore the one most able to diverge from release 30.

    So: set a live notice with a REAL failed throw, then have the next seat
    attempt an illegal play, and require that both revisions reconstruct the
    same state -- same hands, same trick, same tensors -- and that the current
    revision's notice survives the rejection untouched.
    """
    import random

    from shengji.ai.env import prepare_round
    from shengji.ai.heuristic import HeuristicBot
    from shengji.engine import game as game_module
    from shengji.train.policy_prior import flat_input, root_tensors

    def run(legacy):
        original = game_module.Round
        if legacy:
            game_module.Round = _load_legacy_round().Round
        try:
            rnd = prepare_round(game_module.Game(random.Random(98260924)),
                                [HeuristicBot() for _ in range(4)])
            seat = rnd.turn
            suit = next(c for c in "SHDC" if c != rnd.ordering.trump_suit)
            throw = [f"{suit}5", f"{suit}6"]
            rnd.hands[seat] = list(throw) + rnd.hands[seat][:6]
            rnd.hands[(seat + 1) % 4] = [f"{suit}A"] + rnd.hands[(seat + 1) % 4][:7]
            rnd.play(seat, throw)                      # fails, forces the lowest

            follower = rnd.turn
            hands_before = [list(h) for h in rnd.hands]
            trick_before = [(p.seat, list(p.cards)) for p in rnd.trick.plays]
            before = {v: flat_input(root_tensors(rnd, follower, v), v)
                      for v in PROVEN_VERSIONS}
            notice_before = dict(rnd.notice) if getattr(rnd, "notice", None) else None
            left_before = getattr(rnd, "_notice_plays_left", None)

            rejected = 0
            for attempt in (["ZZ"], [f"{suit}2", f"{suit}3"], []):
                try:
                    rnd.play(follower, list(attempt))
                except Exception:                      # noqa: BLE001 - rejection is the point
                    rejected += 1

            after = {v: flat_input(root_tensors(rnd, follower, v), v)
                     for v in PROVEN_VERSIONS}
            return {
                "rejected": rejected,
                "hands_same": [list(h) for h in rnd.hands] == hands_before,
                "trick_same": [(p.seat, list(p.cards)) for p in rnd.trick.plays] == trick_before,
                "before": before, "after": after,
                "notice_before": notice_before, "notice_after":
                    dict(rnd.notice) if getattr(rnd, "notice", None) else None,
                "left_before": left_before,
                "left_after": getattr(rnd, "_notice_plays_left", None),
            }
        finally:
            game_module.Round = original

    live, old = run(False), run(True)

    assert live["rejected"] >= 2, "the illegal attempts were not actually refused"
    assert live["rejected"] == old["rejected"], "the revisions refused different attempts"

    for side, label in ((live, "current"), (old, "release 30")):
        assert side["hands_same"], f"{label} mutated a hand on a REJECTED play"
        assert side["trick_same"], f"{label} mutated the trick on a REJECTED play"
        for v in PROVEN_VERSIONS:
            assert side["before"][v].tobytes() == side["after"][v].tobytes(), (
                f"{label} v{v} moved across a rejected play")

    # the notice must survive rejection untouched -- the exact #621 defect
    assert live["notice_before"] is not None
    assert live["notice_after"] == live["notice_before"], "a rejected play changed the notice"
    assert live["left_after"] == live["left_before"], "a rejected play aged the notice"
    assert old["notice_before"] is None and old["notice_after"] is None

    # and the two revisions agree on the reconstructed state
    for v in PROVEN_VERSIONS:
        assert live["after"][v].tobytes() == old["after"][v].tobytes(), (
            f"v{v} differs after a rejected play")


# -- it must still refuse everything else ------------------------------------

def test_a_second_drifted_source_still_refuses():
    """The narrowing is structural: rebuild uses the CURRENT digests."""
    current = dict(local_encoder_identity(2))
    sources = dict(current["source_sha256s"])
    sources["memory"] = "0" * 64                 # pretend another file moved
    current["source_sha256s"] = sources
    rebuilt = compat.round_notice_identity(current)
    assert rebuilt != "a56679bbd1709a5def52dcb7ee0a2879b760661f8d34556609849dfd09e17fa4"


@pytest.mark.parametrize("drifted_source", ["round", "cards"])
def test_pre_declaration_history_identity_requires_exact_sources(drifted_source):
    from shengji.ai.cwv_policy import CWVCheckpointMismatch, verify_checkpoint_identity
    from tests.test_encoder_bytes_golden import BEFORE_DECLARATIONS_CWV

    current = local_encoder_identity(2)
    current["source_sha256s"][drifted_source] = "f" * 64
    metadata = {"encoder": {"implementation_sha256": BEFORE_DECLARATIONS_CWV[2],
                            "enc_version": 2}}
    with pytest.raises(CWVCheckpointMismatch):
        verify_checkpoint_identity(metadata, identity=current)


def test_an_unknown_round_revision_refuses():
    current = dict(local_encoder_identity(2))
    current["source_sha256s"] = {**current["source_sha256s"], "round": "f" * 64}
    assert compat.round_notice_identity(current) is None


@pytest.mark.parametrize("bad", [{}, {"source_sha256s": None},
                                 {"source_sha256s": {"round": None}}])
def test_malformed_input_refuses_rather_than_raises(bad):
    assert compat.round_notice_identity(bad) is None


def test_version_is_part_of_the_payload():
    """A v1 identity must never rebuild to a v2 one."""
    current = dict(local_encoder_identity(2))
    v1 = dict(current, enc_version=1)
    assert compat.round_notice_identity(v1) != compat.round_notice_identity(current)


# -- the check that would have caught #634 on the day it shipped -------------

RELEASE_30_IDENTITY = "a56679bbd1709a5def52dcb7ee0a2879b760661f8d34556609849dfd09e17fa4"


def test_the_release_30_identity_is_still_accepted():
    """IDENTITY ONLY -- this does NOT prove the package loads (Codex, #635).

    Renamed from "can still serve the production package", which overstated it:
    it constructs no evaluator and no bot, so it cannot catch a schema, weights,
    backend or constructor incompatibility. What it does catch is the specific
    regression #634 was -- the guard refusing the identity production declares --
    and it catches it with no artifact, which is why it can run on every push.

    The real load coverage is the test below.
    """
    from shengji.ai.cwv_policy import verify_checkpoint_identity

    metadata = {"encoder": {"implementation_sha256": RELEASE_30_IDENTITY,
                            "enc_version": 2}}
    assert verify_checkpoint_identity(metadata) == RELEASE_30_IDENTITY


REQUIRE_PACKAGE = os.environ.get("SHENGJI_REQUIRE_PV_PACKAGE") == "1"
PACKAGE = os.environ.get("SHENGJI_PV_PACKAGE_PATH")
PACKAGE_SHA = "491ee4bf81abe783d14f1e004d31ceda1ff2679bd2e14b60a5a9fa96b57c2670"


@pytest.fixture(scope="module")
def pinned_production_package():
    """THE REAL LOAD SMOKE: hash-pinned artifact, actual bot construction.

    Under SHENGJI_REQUIRE_PV_PACKAGE=1 a missing or unreadable artifact FAILS
    rather than skips, because a required gate that skips itself is how the
    exploitability gates on #633 nearly reported six silent passes. Without
    that flag it skips and says so, so the suite still runs where the 2.3 MB
    package is not provisioned.

    WIRED INTO CI since #654 (closes #636): the server job fetches the pinned
    package from the repo's ``serving-packages`` GitHub release, verifies its
    sha256, and runs this file with SHENGJI_REQUIRE_PV_PACKAGE=1, so a missing
    or wrong package FAILS the job. Nothing binary lives in git (Jerry's call).
    A new production package means a new release asset named by its hash and
    a new pin in both .github/workflows/pr-checks.yml and PACKAGE_SHA above.
    """
    if not PACKAGE:
        if REQUIRE_PACKAGE:
            pytest.fail("SHENGJI_REQUIRE_PV_PACKAGE=1 but SHENGJI_PV_PACKAGE_PATH is unset")
        pytest.skip("set SHENGJI_PV_PACKAGE_PATH (and SHENGJI_REQUIRE_PV_PACKAGE=1 in CI)")
    path = pathlib.Path(PACKAGE)
    if not path.exists():
        pytest.fail(f"pinned package is missing: {path}")
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    assert actual == PACKAGE_SHA, f"package is {actual[:12]}, not the pinned {PACKAGE_SHA[:12]}"
    return path


def test_the_production_package_constructs_a_served_bot(pinned_production_package):
    path = pinned_production_package

    from shengji.train.pv_search_policy import PVSearchBuryBot, make_pv_search_bot

    bot = make_pv_search_bot(str(path), sha256=PACKAGE_SHA, worlds=8, candidates=4,
                             cap=256, batch_size=64, bury_arm="hybrid")
    assert isinstance(bot, PVSearchBuryBot)
    assert bot.checkpoint_sha256 == PACKAGE_SHA


@pytest.mark.parametrize("budget", [3.0, 1e-12])
def test_production_package_value_declare_server_smoke(pinned_production_package, budget):
    """Actual NumPy inference -> off-loop server -> engine -> logged decision.

    This is a fixed-state functional gate, not a strength or host-capacity
    measurement. The tiny-budget arm must commit the real heuristic fallback.
    No environment recipe or deployed flag is changed.
    """
    import asyncio
    import random

    from shengji.ai.heuristic import HeuristicBot
    from shengji.api import server as srv
    from shengji.engine.game import Game
    from shengji.train.pv_search_policy import make_pv_search_bot

    room = srv.Room(code="PKGD")
    room.game = Game(random.Random(91))
    rnd = room.game.start_round()
    while rnd.phase == "deal":
        rnd.deal_next()
    room.seats = [srv.Seat(name=f"Bot {s}", is_bot=True) for s in range(4)]
    events = []
    room.log_event = lambda kind, **data: events.append((kind, data))
    room.bot = make_pv_search_bot(
        str(pinned_production_package), sha256=PACKAGE_SHA,
        worlds=64, candidates=8, cap=4000, batch_size=128,
        serving_budget_seconds=budget, value_declare=True,
        value_declare_worlds=64, bury_arm="hybrid")
    original = room.bot
    seat = next(s for s in range(4) if rnd.declare_options(s))
    legal = rnd.declare_options(seat)
    heuristic = HeuristicBot().decide_declare(rnd, seat, final=True)
    assert asyncio.run(srv._bot_declares(room, [seat], final=True))
    assert room.bot is not original
    record = next(data["record"] for kind, data in events if kind == "declare_decision")
    assert record["worlds"] == 64
    assert record["fallback_reason"] == ("hard_budget" if budget < 1 else None)
    assert record["evaluated"] == (budget >= 1)
    if budget >= 1:
        assert record["worlds_completed"] == 64
        assert all(np.isfinite(record["outcome_means"]))
    else:
        assert record["played"] == ("PASS" if heuristic is None else " ".join(heuristic))
    played = None if record["played"] == "PASS" else record["played"].split()
    assert played is None or played in legal
    assert rnd.declaration == (None if played is None else {
        "seat": seat, "cards": played, "strength": rnd._declaration_strength(played)})
    stages = [data["event"] for kind, data in events if kind == "model_search"]
    assert stages == ["queued", "running", "completed"]


def test_value_declare_full_deal_admits_only_gated_decisions(
        pinned_production_package, monkeypatch):
    """No-op dealt cards must not queue behind another room's model work."""
    import asyncio
    import random

    from shengji.api import server as srv
    from shengji.engine.game import Game
    from shengji.train.pv_search_policy import make_pv_search_bot

    room = srv.Room(code="GATE")
    room.game = Game(random.Random(91))
    rnd = room.game.start_round()
    room.seats = [srv.Seat(name=f"Bot {s}", is_bot=True) for s in range(4)]
    room.bot = make_pv_search_bot(
        str(pinned_production_package), sha256=PACKAGE_SHA, worlds=64,
        candidates=8, value_declare=True, serving_budget_seconds=3.0)
    events = []
    room.log_event = lambda kind, **data: events.append((kind, data))
    admitted = []
    real_admission = srv.run_model_search

    async def admission(compute, emit):
        admitted.append(1)
        # Model a contended permit without a seconds-long timing assertion.
        await asyncio.sleep(0.005)
        return await real_admission(compute, emit)

    async def broadcast(_):
        pass

    monkeypatch.setattr(srv, "run_model_search", admission)
    monkeypatch.setattr(srv, "broadcast", broadcast)
    monkeypatch.setattr(srv, "kick_bots", lambda _: None)
    monkeypatch.setattr(srv, "DEAL_DELAY", 0)
    asyncio.run(srv.run_deal(room))
    decisions = [d for kind, d in events if kind == "declare_decision"]
    queued = [d for kind, d in events
              if kind == "model_search" and d["event"] == "queued"]
    assert rnd.phase == "bury"
    assert 0 < len(admitted) == len(queued) == len(decisions) < 104
    assert all(d["record"]["evaluated"] for d in decisions)


def test_a_foreign_identity_is_still_refused():
    """The guard must not have been widened into a rubber stamp."""
    from shengji.ai.cwv_policy import CWVCheckpointMismatch, verify_checkpoint_identity

    with pytest.raises(CWVCheckpointMismatch):
        verify_checkpoint_identity({"encoder": {"implementation_sha256": "9" * 64,
                                                "enc_version": 2}})


# -- the TRAINER's loader must apply the same allowance (2026-09-29) ------------

def _trainer_checkpoint(tmp_path, identity):
    """A checkpoint shaped the way the trainer writes one: schema, arch, model
    config, hidden-hands declaration and an encoder identity block."""
    torch = pytest.importorskip("torch")   # the package-gate step runs this file torch-free
    from shengji.rl.value_checkpoint import save_checkpoint
    from shengji.rl.value_model import ValueModelConfig, ValueNetwork
    from shengji.train.train_cwv import CHECKPOINT_METADATA_SCHEMA, arch_of

    torch.manual_seed(0)
    cfg = ValueModelConfig(architecture="mlp", width=8, feedforward_width=16,
                           attention_heads=1, enc_version=2, public_dim=561)
    path = tmp_path / f"{identity[:8]}.pt"
    save_checkpoint(path, ValueNetwork(cfg), metadata={
        "schema": CHECKPOINT_METADATA_SCHEMA, "arch": arch_of(cfg),
        "model_config": cfg.payload(), "sees_hidden_hands": True,
        "encoder": {"implementation_sha256": identity, "enc_version": 2}})
    return path


def test_the_trainer_loader_accepts_the_release_30_identity(tmp_path):
    """The serving loader accepted release 30's identity since #634; the TRAINER's
    loader did not, so a warm start from the production head refused on every tree
    at main -- discovered 2026-09-29 three hours into a run, after the cache rebuild.
    Same allowance, same one named pair, through the real trainer entry point."""
    pytest.importorskip("torch")           # the trainer's loader is a torch path
    from shengji.train.train_cwv import TrainError, load_cwv_checkpoint
    from tests.test_encoder_bytes_golden import BEFORE_DECLARATIONS_CWV

    model, metadata, aux = load_cwv_checkpoint(_trainer_checkpoint(tmp_path, RELEASE_30_IDENTITY))
    assert metadata["encoder"]["implementation_sha256"] == RELEASE_30_IDENTITY
    assert aux is None and model.config.enc_version == 2
    # the current identity loads too, and a foreign one still refuses
    load_cwv_checkpoint(_trainer_checkpoint(tmp_path, local_encoder_identity(2)["implementation_sha256"]))
    load_cwv_checkpoint(_trainer_checkpoint(tmp_path, BEFORE_DECLARATIONS_CWV[2]))
    with pytest.raises(TrainError, match="differs from this build"):
        load_cwv_checkpoint(_trainer_checkpoint(tmp_path, "9" * 64))


PRODUCTION_CHECKPOINT = os.environ.get("SHENGJI_PRODUCTION_CWV_CHECKPOINT")


@pytest.mark.skipif(not PRODUCTION_CHECKPOINT or not pathlib.Path(PRODUCTION_CHECKPOINT or "").is_file(),
                    reason="set SHENGJI_PRODUCTION_CWV_CHECKPOINT to the release-30 8ecd4fea .pt to run the real load")
def test_the_real_production_checkpoint_warm_starts_through_the_trainer_loader():
    pytest.importorskip("torch")
    from shengji.train.train_cwv import load_cwv_checkpoint

    assert _sha(pathlib.Path(PRODUCTION_CHECKPOINT)).startswith("8ecd4fea")
    model, metadata, _aux = load_cwv_checkpoint(PRODUCTION_CHECKPOINT)
    assert metadata["encoder"]["implementation_sha256"] == RELEASE_30_IDENTITY
    assert model.config.search_head is True and model.config.policy_head is True
