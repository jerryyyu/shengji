"""Natural-trajectory self-play generator: ``source: "trajectory"`` records.

Ledger basis: 29871a60 (data at scale from engine self-play) and 7a799e1c
(VALUE target = the round's final outcome; PRIOR target = the search's own
evidence over the exhaustive legal set; root exploration so off-ballot
moves can earn mass).  Tier i, engine only: nothing here spends LLM tokens.

What one run does
-----------------
``rounds / 2`` seeded deal clusters (deal seed ``seed0 + cluster``), each
played in both mirrors exactly as ``shengji.evaluation.run_arm`` seats an
arm: the four bots take seeds ``seed``, ``seed + 500_000``,
``seed + 1_000_000`` and ``seed + 1_500_000``; mirror 0 seats them
``[a1, b1, a2, b2]`` and mirror 1 ``[b1, a1, b2, a2]``.  All four seats play
the SAME registry policy (default ``mc-s0-report-lcb``), built through
``registry.make_bot`` (so the seed is forwarded and ``policy_name`` bound)
and then re-classed onto ``TrajectoryMixin`` -- a ``_candidates`` override,
the way ``OraclePriorMixin`` hands ``MCBot`` a modified ballot.  Every
``decide_play`` is followed by a read of ``MCBot.last_decision_record``
(``mc-decision-v2``: ``candidates``, ``n_by_candidate``, ``means``,
``paired_se``, ``eligible_indices``, ``played_index``,
``report_candidate_index``, ``report_fold``, ``work``).

Record mapping (``shengji-decision-record-v1``, ``source: "trajectory"``)
-------------------------------------------------------------------------
* ``round_seed`` and ``deck`` are both public: the deal is the
  reproducibility handle (as for room-log/highn); ``hidden_hands`` is null
  and there is no private split.
* ``ballot`` is the candidate list the search actually ran: the data
  policy's own ``_candidates`` list, then the ``--widen`` additions, then
  the exploration draw.  ``production_ballot`` holds PRODUCTION's list --
  the registry class's ``_candidates`` with NO ``--knob`` override applied
  (computed on a separate, unmodified instance of the base class when
  overrides are active) -- and is present whenever the ballot may differ
  from it: on every decision that reached a ballot in a ``--knob`` or
  ``--widen`` run, on every decision of a policy whose own ballot is not
  production's (``PRODUCTION_BALLOT_POLICY`` -- the CWV shortlist, which
  searches a shortlist over the exhaustive legal set; the named production
  policy is then the probe), and on the decisions exploration widened
  otherwise.  This is load-bearing: the ballot-gap and prior analyses read
  ``production_ballot`` as "what production would have considered", so it
  is never the overridden class's list.
* ``legal_actions`` is the BOUNDED listing of ``harvest.legal`` (cap 256 by
  default; the ballot and the taken action are always included, and
  ``legal_actions_complete`` / ``legal_actions_count`` say exactly what was
  withheld).  The exhaustive set is re-derivable from the stored state
  (``deck`` + ``setup`` + ``plays_prefix`` -> ``harvest.rebuild`` ->
  ``harvest.legal.enumerate_legal(cap=None)``), so a prior over the FULL
  legal set is trained by re-enumeration, never from the listing.
* ``action`` is the submitted play; ``engine_play`` is stamped when the
  engine recorded different cards (a failed throw) and ``plays_prefix``
  carries the engine's cards.
* ``outcome`` is the FINAL round outcome, filled after the round ends,
  signed for the acting seat's partnership (``harvest.rebuild.outcome_for``:
  attacker points, winner team, level change, signed level utility, kitty
  bonus).
* ``source_ref`` = ``<run_id>:<cluster>:<mirror>:<seat>:<ply>`` (``bury``
  in place of the ply for a bury record); ``policy`` is the registry name;
  ``authority`` is null; ``exploration`` and ``preference`` are documented
  in ``schema.py`` and below.

``allocation`` (kind ``search-work``) is NOT a preference
-----------------------------------------------------------
``allocation.weights`` is the FIXED-DESIGN work split of the search over
the ballot, normalized to sum 1 and aligned with ``ballot``: per candidate
``i``, ``n_by_candidate[i]`` (the selection worlds on which candidate ``i``
was scored) plus the report-fold worlds actually used, credited to BOTH
finalists (candidate 0 and ``report_candidate_index``) whenever the report
fold ran.  ``mc-s0-report-lcb`` gives every candidate the same ``N``
selection worlds and both finalists the same ``R`` report worlds, so these
weights are experiment-design counts: a decisive challenger win and a
decisive challenger loss produce the SAME allocation.  It is recorded so the
work the search spent per candidate is auditable; it is not a visit-count
preference and must not be used as a policy target by itself.  Dummy
residual rollouts (an equal-work control's ``dummy_rollouts``) are excluded.
Decisions the search never saw (a tractor-locked lead, a single-candidate
ballot) and a zero-world fallback carry a point mass on the played action.

``preference``: the preregistered target
-----------------------------------------
A recomputable transform of the search's own evidence into two
distributions over the ballot (each sums to 1, zero outside the ballot):

``softmax``
    ``p_i = exp((m_i - max_j m_j) / tau) / sum_k exp((m_k - max_j m_j) / tau)``
    over the ballot, where ``m`` are per-candidate means and
    ``tau = max(median(finite paired SEs of candidates 1..K-1), 1e-6)``.
``final``
    one-hot on the played action (the search's decision distribution).

Inputs read from ``mc-decision-v2``: ``means`` (selection-stage per-candidate
means, acting-team perspective), ``paired_se`` (SE of the paired difference
``candidate_i - candidate_0`` over the selection worlds; 0 for candidate 0,
which is why candidate 0 is excluded from the median), ``n_by_candidate``,
``played_index``, ``report_candidate_index`` and ``report_fold.{gap, se,
worlds}``.  The report fold does not produce absolute means; it produces the
paired gap ``challenger - candidate_0`` on ``R`` fresh shared worlds.  When
it ran (``worlds > 0``) the challenger ``c`` is REFINED by pooling the two
paired estimates over all shared worlds:

    d_sel   = means[c] - means[0]            (n_sel = n_by_candidate[c] worlds)
    gap     = (n_sel * d_sel + R * report.gap) / (n_sel + R)
    m'[c]   = means[0] + gap                 (candidate 0 anchors the scale)
    se'[c]  = sqrt((n_sel * paired_se[c])^2 + (R * report.se)^2) / (n_sel + R)

and ``refined_indices = [c]``; every other mean/SE is used as recorded.
``d_sel`` is the exact paired mean for the uniform allocation of the default
policy (every candidate scored on the same worlds); for adaptive allocations
it mixes world subsets, which the record documents by carrying the inputs.
Non-finite SEs are excluded from the median; when no finite SE exists
(fewer than two selection worlds and no usable report fold, or a bury
record, which has means but no SEs) ``tau`` is null, meaning infinite
temperature: the softmax is uniform over the ballot.  A decision with no
evidence at all (zero worlds, a tractor-locked lead, a single-candidate
ballot) has ``softmax == final``.  The record stores ``tau`` and the means
and SEs the transform used, so ``softmax`` is recomputable from the record.

Root exploration
----------------
With probability ``explore_rate`` per play decision that reaches a ballot,
up to ``explore_k`` legal actions NOT already on the ballot are appended,
drawn UNIFORMLY over the full exhaustive legal set by reservoir sampling
(Algorithm R) over the enumerator's own iteration
(``harvest.legal.iter_lead_actions`` / ``iter_follow_actions``, the
generators ``enumerate_legal`` consumes) without materializing it, so an
action far beyond the bounded listing has the same chance as the first
one.  ``exploration.pool_count`` is the exact number of non-ballot legal
actions the sample was drawn from; when that set is uncountable or above
``harvest.legal.COUNT_CEILING`` the draw is skipped (``added == []``,
``pool_count == null``) rather than biased.  The draws come from a
dedicated stream, ``random.Random(_child_seed((round_seed, mirror, seat),
"trajectory-explore"))``; the search's own ``self.rng`` is never touched,
so ``--explore-rate 0`` reproduces production decisions exactly (tested).
Added candidates receive selection worlds like any other candidate.  A
tractor-locked lead returns before a ballot exists (as in the oracle prior
arm) and is never widened.

Class-knob overrides (``--knob NAME=VALUE``)
--------------------------------------------
The DATA policy may differ from production by CANDIDATE-GENERATOR knobs
alone.  ``--knob`` accepts exactly ``KNOB_WHITELIST`` -- ``TRACTOR_LOCK``,
``RETAIN_ALL_LEAD_PAIRS``, ``V3_LEAD_SINGLES``, ``RISKY_THROWS``,
``TRUMP_BALLOT``, ``WIDE_LEAD_BALLOT``, ``LEAD_MAX_CANDIDATES``,
``FOLLOW_MAX_CANDIDATES``, ``MAX_CANDIDATES``, ``BURY_MAX_CANDIDATES`` --
and refuses every other name before any round: the work knobs
``N_DETERMINIZATIONS`` / ``REPORT_FOLD_WORLDS`` go through
``--select-worlds`` / ``--report-worlds`` (stamped as effective work), and
sampling, report/statistical, allocation, exact-endgame and bury-search
controls are not data-policy knobs at all (Codex's review of the probe
screen's knobs arm, #212).  Values are coerced to the attribute's own type
(bool accepts 0/1/true/false; int) and bounded: a candidate cap must be an
int >= 1 (``LEAD_MAX_CANDIDATES=0`` would crash at ``candidates[0]`` on the
first decision), and ``RETAIN_ALL_LEAD_PAIRS`` needs ``LEAD_MAX_CANDIDATES
>= 13`` (candidate zero plus the 12 pair codes a 25-card hand can hold --
MCBot's own guarantee, which it otherwise enforces mid-round); duplicates
and names the registry factory sets per instance refuse too.  Because no
accepted knob touches the search, the effective work vector (N, R, report
rule) of a ``--knob`` run is production's plus any ``--select-worlds`` /
``--report-worlds`` (tested for every whitelisted knob).  The data policy
is then ``type("Knobs_<Base>", (base_cls,), overrides)`` with
``TrajectoryMixin`` layered on top exactly as without overrides, so every
seat searches the overridden class's ballot, while ``production_ballot``
is computed from the UNMODIFIED base class: a second, plain registry
instance at the same seat seed is the probe, and its ``_candidates`` list
is what the record stores.  ``policy`` stays the registry name
(``make_bot(policy)`` still builds production).  The sorted override set
is part of ``run_id`` and is stamped in ``run.json`` / ``manifest.json``
as ``config.knobs``, so a store generated with overrides can never be
resumed or mixed with one generated without them (``--resume`` with a
different set refuses).  ``policy_flags`` describe the data policy
(``tractor_lock`` is the flag an accepted knob can change);
``work.registered`` is production's.  Without ``--knob`` the records,
sidecars and ``run_id`` are byte-identical to a run before this option
existed.

Ballot widening (``--widen VARIANT``)
--------------------------------------
On top of any overrides and before the exploration draw, the search ballot
becomes the data policy's list followed by the candidates of the selected
``harvest.ballot_capture`` variants (``wide``, ``all-trump``,
``top-2-suit``, ``top-3-suit``, ``points``; ``union`` = wide + all-trump +
top-3-suit + points) that are not already on it -- every one engine-legal
(``harvest.legal.is_legal``), in sorted ``action_key`` order.  Each play
record of such a run carries ``widening = {"variants": [the run's sorted
variant names], "added": [the appended candidates]}`` (``null`` for a
tractor-locked lead, which never reaches a ballot; ``--knob
TRACTOR_LOCK=0`` searches every lead).  Widened candidates receive
selection worlds like any other candidate, so the search work scales with
the widened ballot (``allocation.selection_worlds`` has one entry per
ballot candidate).  The sorted variant list is part of ``run_id`` and is
stamped as ``config.widen``; runs without ``--widen`` omit the ``widening``
key entirely and are byte-identical to a run of the same configuration
before widening existed.

Round mix (``--round-mix {first,sampled}``)
--------------------------------------------
Every cluster of a ``first`` run (the default) is a fresh game's FIRST
round: ``Game.start_round`` on a fresh ``Game`` (``banker=None``,
``level_idx=[0, 0]``) deals at trump rank 2 with no banker until the first
declaration (seat 0 when nobody declares).  A store of first rounds never
shows a head 12 of the 13 trump ranks or a banker seat known before the
deal -- both inputs of the production observation encoder (a 13-way
trump-rank one-hot and a seat-relative banker one-hot).  ``sampled`` draws
the round each cluster plays (``round_mix_draw``): from
``random.Random(_child_seed((seed0, cluster), "round-mix-v1"))`` -- its own
stream, never the deal rng -- the trump rank uniform over the 13 ranks,
then the banker None (a first round, as above) with probability
``FIRST_ROUND_SHARE`` (0.25) and otherwise a uniform seat 0..3.  The round
is constructed explicitly (``start_round_at``, the way PR #222's
``search_screen.run_cluster`` does it: the banker team's level set to the
rank, ``Round(rank, banker, game.rng)``, ``round_no`` bumped) because
``Game.start_round`` plays rank 2 whenever no banker is known yet.  Both
mirrors of a cluster share the draw and the deck, and the deck is the
seed's shuffle as before: ``Round.__init__`` shuffles BEFORE it reads the
rank, so at one seed every rank and banker deal the SAME 108 cards -- which
is why the draw is per cluster over the clusters' distinct seeds and there
is no "rank cycle at a fixed seed" mode (it would replay one deal 13
times).  The records need no new field: ``setup.trump_rank`` /
``setup.banker`` / ``deck`` already rebuild any round
(``rebuild.state_for_record``), and the ``deck_from_seed`` reproducibility
assertion is kept.  ``round_mix`` is stamped in ``config`` (run.json,
manifest.json) and enters ``run_id`` when it is not ``first``, so
``--resume`` with a different mix refuses like a knob change; a
``sampled`` sidecar carries ``round_mix`` and the cluster's drawn
``trump_rank`` / ``banker`` (plus the resolved banker per round), and
``verify_shard`` re-derives the draw from (config, cluster) and checks it
against the sidecar and against EVERY record's stored rank and banker, so
a shard played at another round never verifies.  A ``first`` run's
records, shards, sidecars and ``run_id`` are byte-identical to a run
before this option existed.

Bury decisions
--------------
``MCBot.decide_bury`` exposes ``last_bury_record`` only when ``MC_BURY`` is
on.  The default policy (``mc-s0-report-lcb``, ``MC_BURY = False``) buries
with SmartBot's rule and exposes no record, so NO bury records are emitted
for it; the omission is visible as ``counts.bury_records == 0``.  A policy
whose bury path does expose a record (the registered ``*-structured-bury``
factories) gets one ``decision_kind: "bury"`` record per round, mapped like
a play record (ballot = the bury candidates, allocation from
``n_by_candidate``, means from ``mean_banker_value``, no SEs).

The opt-in DEV CWV bury producer also retains MC means. Its training ballot
contains only the MC-evaluated candidates; unsearched proposals are NOT given
zero values or model predictions as targets. ``action_values.bury_search``
keeps the full candidate pool, the ballot-to-pool indices, model-only rankings
and the bury configuration separately. The heuristic control has one action,
zero search worlds and a null mean. Earlier CWV screen records without retained
MC means remain gameplay evidence and are refused as trajectory value labels.
Opt-in registration uses ``register_cwv_bury_policies`` or ``SHENGJI_CWV_BURY_ARM``
alongside the existing ``SHENGJI_CWV_SHORTLIST_*`` settings. The named recipe
binds checkpoint, play recipe and bury configuration; ``config.bury_policy``
retains the full identity and enters the run ID. ``policy_flags.mc_bury`` means
MC actually ran in the bury helper, not that the wrapper's inherited MC_BURY
switch is enabled. Helper work is separate in ``work.bury_mc_rollouts`` /
``bury_model_positions`` / ``bury_*worlds``; ordinary play counters are not
advanced by bury. The known wrapper also supports optional full-legal play
score sidecars. Existing policies and absent-option data bytes are unchanged.

Served-budget capture
---------------------
The explicit capture_served_budget mode keeps the served play and bury budgets
(``SERVED_PLAY_BUDGET_SECONDS``, ``SERVED_BURY_BUDGET_SECONDS``: 3 s each). Timed
search hooks are unchanged; capture occurs after deciding. Timeout actions are retained for outcome training without fabricated search
means. Runtime recipe and capture-source pins enter the run identity. Completed
shards are reused on resume, but newly played shards depend on wall-clock load
and are not promised byte-identical across hosts, worker counts or reruns.

Shards, resume, determinism
---------------------------
The unit of work is one deal cluster (both mirrors).  As each cluster
finishes -- in any process, in any order -- its records are published as
an IMMUTABLE shard ``shards/cluster-<index:06d>.jsonl`` (records in
``(mirror, seat, ply)`` order, a bury record first within its seat) plus a
sidecar ``shards/cluster-<index:06d>.json`` (run_id, cluster, seed, sha256,
byte size, record count, counts, realized work): both are written to a
temporary name and ``os.replace``d into place, then made read-only.  The
parent submits at most ``INFLIGHT_PER_WORKER x workers`` clusters ahead and
drops each result the moment its shard is published, so its memory stays
bounded however many clusters a run has (#208: submitting every cluster at
once and keeping the Future mapping until the pool closed retained every
published cluster's records); ``runtime.json`` stamps each cluster's OWN
task duration and wall-clock start/finish.  Progress lines carry counts
only.

``run.json`` pins the run identity (``run_id`` = a digest of policy, seed0,
exploration knobs, effective work, cap and, when present, the class-knob
overrides and widening variants -- never the wall clock) alongside the
package-source and native-backend identity and the sampling environment
(``SHENGJI_WEIGHTED_SPLITS``, ``SHENGJI_UNIFORM_DEAL``,
``SHENGJI_PHYSICAL_FILLS`` -- import-time switches of ``ai/mcbot.py`` that
change world sampling -- plus ``SHENGJI_FAST`` and
``SHENGJI_REQUIRE_VOIDS``, each recorded as given, null when unset, and as
the value the code resolved).  ``--resume`` reopens an out dir with the
SAME run_id: clusters whose shard and sidecar verify (identity, sha256,
byte size, record count) are kept, missing or invalid ones are
regenerated, and a different run_id, generator/engine code identity or
sampling environment refuses.
Without ``--resume`` an out dir that already holds a run refuses.  A worker
failure never discards published shards: the remaining clusters are still
drained and published, then the run fails loudly, naming the failed
clusters, and ``--resume`` completes it.  Shard bytes depend only on the
configuration and the cluster, so they are identical across worker counts
and across an interruption + resume.

At the end ``manifest.json`` (deterministic: no timing) lists the shards
in cluster order with their hashes, the aggregated counts and realized
work, the configuration, the registered-vs-effective work and the code
identity; ``runtime.json`` carries the wall clock, worker count, peak RSS
and the reused/generated/failed clusters of this invocation.  A merged
``trajectory.jsonl`` (shards concatenated in cluster order, streamed) is
written ONLY with ``--merge``.

Optional full-legal model labels (``--capture-full-legal-scores``)
---------------------------------------------------------------
For a registered learned CWV shortlist policy, this flag retains the model
means ALREADY computed before admission. It does not change the policy, draw
extra worlds, or repeat inference. Every play record has a linked row in
``shards/cluster-NNNNNN.full-legal.jsonl.gz``; the cluster sidecar and run
manifest bind its path, hash, byte count and row count. The ordinary records
and their schema remain unchanged (apart from their capture-specific run ID).
``--merge`` merges ordinary records only; model labels remain sharded.

Rows bind ``source_ref`` and ``record_sha256`` and carry canonical submitted
actions, aligned float means, checkpoint SHA256, encoder version/adapter,
world seed/count and shortlist configuration. The labels are acting-team
model predictions after an engine root action and heuristic trick completion,
averaged over sampled worlds: NOT actual hidden-world outcomes, MC return
estimates or MCTS visits. Forced actions have null means and zero evaluated
worlds; a bypassed candidate stage has null scores. Never fabricate targets
from either case. No action/world matrix or sampled hidden hands are stored.

The capture flag enters the run ID: use a fresh output namespace; resume
refuses a capture-setting change and checks missing/corrupt label sidecars.
Capture stays off by default and is not a Fly/production setting. Read labels
with ``harvest.shortlist_scores.read_scores`` after verifying the shard.
Future public-only proposers must reconstruct actor-visible inputs, exclude
deal seeds/hidden hands, and split by independent deal, not decision row.
"""

from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import math
import multiprocessing
import os
import platform
import random
import resource
import statistics
import subprocess
import sys
import time
import weakref

import numpy as np
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from pathlib import Path
from typing import Callable, Iterator

from .. import seeds
from ..native_check import require_all_native
from ..ai.env import observe_committed_play
from ..ai.mcbot import MCBot, _child_seed
from ..ai.registry import make_bot
from ..engine.cards import RANKS
from ..engine.game import Game
from ..engine.round import Round, actual_play_after
from ..evaluation import counters as production_counters
from . import ballot_capture
from .common import action_key, sha256_file, write_jsonl
from .legal import (COUNT_CEILING, DEFAULT_CAP, LegalSet, bury_action_count,
                    count_follow_actions, count_lead_actions, enumerate_legal,
                    is_legal, iter_follow_actions, iter_lead_actions)
from .rebuild import (actor_role, deck_from_seed, outcome_for,
                      round_from_setup, setup_from_round)
from .schema import SCHEMA, canonical_json, finalize_record

SOURCE = "trajectory"
#: The served play and bury budgets (fly.toml's SHENGJI_PV_SERVING_BUDGET_SECONDS and
#: SHENGJI_PV_BURY_SERVING_BUDGET_SECONDS). A served-budget capture refuses any other
#: budget, so its data is timed as production is; a test holds these to fly.toml.
SERVED_PLAY_BUDGET_SECONDS = 3
SERVED_BURY_BUDGET_SECONDS = 3
DEFAULT_POLICY = "mc-s0-report-lcb"
DEFAULT_EXPLORE_RATE = 0.1
DEFAULT_EXPLORE_K = 2
ALLOCATION_KIND = "search-work"
PREFERENCE_KIND = "trajectory-preference-v1"
ACTION_VALUES_KIND = "trajectory-action-values-v1"
#: a pv-search record field with this prefix belongs to the belief proposal
BELIEF_RECORD_PREFIX = "belief_"
#: the draw's counters a belief replay checks itself against
#: (``scripts/belief_debug.py``), carried beside the belief fields when present
BELIEF_REPLAY_COUNTERS = ("history_follow_events", "history_rejections",
                          "history_fallback_worlds", "refusal_rejections",
                          "refusal_fallback_worlds", "history_throw_events",
                          "history_throw_rejections", "history_cap_rejected",
                          "history_unchecked_worlds", "history_fill_worlds",
                          "history_valid_worlds", "history_resampled_worlds",
                          "history_solver_worlds", "history_proposal_worlds")
MANIFEST_SCHEMA = "shengji-trajectory-manifest-v1"
SHARD_SCHEMA = "shengji-trajectory-shard-v1"
RUN_SCHEMA = "shengji-trajectory-run-v1"
RUNTIME_SCHEMA = "shengji-trajectory-runtime-v1"
ALLOCATION_COUNTER = ("fixed-design work split: selection worlds per candidate "
                      "(n_by_candidate) plus the report-fold worlds used, credited "
                      "to both finalists (candidate 0 and report_candidate_index); "
                      "dummy residual rollouts excluded; NOT a preference")
BURY_ALLOCATION_COUNTER = "bury worlds per candidate (n_by_candidate); NOT a preference"
TAU_FLOOR = 1e-6
EXPLORE_STREAM = "trajectory-explore"
#: ``--round-mix``: the round each cluster plays (module docstring).
#: ``first`` = a fresh game's first round, today's bytes
ROUND_MIXES = ("first", "sampled")
DEFAULT_ROUND_MIX = "first"
#: the per-cluster (rank, banker) draw of ``sampled`` has its own stream,
#: never the deal rng: the deck stays the one the seed has always dealt
ROUND_MIX_STREAM = "round-mix-v1"
#: the share of sampled clusters played as a FIRST round (no banker until
#: the first declaration; seat 0 when nobody declares)
FIRST_ROUND_SHARE = 0.25
#: the ``seeds`` stamp of the manifest, per mix
ROUND_MIX_SEEDS = {
    "first": "Game.start_round() on a fresh Game: trump rank 2, banker None "
             "until the first declaration (seat 0 when nobody declares)",
    "sampled": f"random.Random(_child_seed((seed0, cluster), {ROUND_MIX_STREAM!r})): "
               f"trump rank uniform over the {len(RANKS)} ranks, then banker None "
               f"with probability {FIRST_ROUND_SHARE} else a uniform seat 0..3; "
               "both mirrors share the draw and the deck (start_round_at)",
}
#: seat seeds relative to the deal seed, as ``evaluation.run_arm`` assigns
#: them to ``a1, a2, b1, b2``
SEAT_SEED_OFFSETS = (0, 500_000, 1_000_000, 1_500_000)
#: test-only fault injection: comma-separated cluster indices whose task
#: raises before doing any work (inherited by spawned workers)
FAIL_CLUSTERS_ENV = "SHENGJI_TRAJECTORY_FAIL_CLUSTERS"
#: clusters submitted ahead per worker: bounds what the parent can hold
INFLIGHT_PER_WORKER = 2
#: search work has its own two-sided flags (``--select-worlds`` /
#: ``--report-worlds``) and is stamped as ``work.effective``; a class-knob
#: override of it would bypass that stamp, so it is refused
KNOB_WORK_NAMES = ("N_DETERMINIZATIONS", "REPORT_FOLD_WORLDS")
#: the candidate-generator surface ``--knob`` accepts; every other class
#: attribute (work, sampling, report/statistical, allocation, exact-endgame
#: and bury-search controls) refuses by name (Codex review, #212)
KNOB_WHITELIST = ("TRACTOR_LOCK", "RETAIN_ALL_LEAD_PAIRS", "V3_LEAD_SINGLES",
                  "RISKY_THROWS", "TRUMP_BALLOT", "WIDE_LEAD_BALLOT",
                  "LEAD_MAX_CANDIDATES", "FOLLOW_MAX_CANDIDATES", "MAX_CANDIDATES",
                  "BURY_MAX_CANDIDATES")
#: caps are ints >= 1: ``LEAD_MAX_CANDIDATES=0`` would crash at
#: ``candidates[0]`` on the first decision instead of refusing up front
KNOB_CAP_NAMES = ("LEAD_MAX_CANDIDATES", "FOLLOW_MAX_CANDIDATES", "MAX_CANDIDATES",
                  "BURY_MAX_CANDIDATES")
#: ``RETAIN_ALL_LEAD_PAIRS`` keeps candidate zero plus every pair code a
#: 25-card hand can hold (12) under the lead cap; MCBot raises mid-round
#: when the cap is narrower, so the combination refuses before any round
RETAIN_ALL_LEAD_PAIRS_MIN_CAP = 13
#: ``--widen`` names: the candidate-set variants of ``ballot_capture``
#: (``production`` is their baseline, not a widening)
WIDEN_VARIANTS = tuple(v for v in ballot_capture.VARIANTS if v != "production")
COUNT_KEYS = ("rounds", "decisions", "bury_records", "searched", "tractor_locked",
              "single_candidate", "doomed_throw_fallback",
              "explore_opportunities", "explore_fired",
              "explore_added", "explore_played", "explore_pool_skipped",
              "widen_decisions", "widen_added", "widen_played",
              "short_searches", "zero_world", "incomplete_work", "failed_throws",
              "plays", "records")
SERVER = Path(__file__).resolve().parents[2]


class TrajectoryError(RuntimeError):
    """The requested generation cannot be carried out as specified."""


# ------------------------------------------------------------ exploration

def legal_iteration(rnd, seat: int) -> tuple[Iterator[tuple[str, ...]], int | None]:
    """The enumerator's FULL iteration and exact count for the acting seat:
    the same generators ``enumerate_legal`` consumes, with no cap."""
    assert rnd.trick is not None and rnd.ordering is not None
    o = rnd.ordering
    hand = list(rnd.hands[seat])
    if not rnd.trick.plays:
        return iter_lead_actions(hand, o), count_lead_actions(hand, o)
    lead = rnd.trick.plays[0].cards
    return iter_follow_actions(hand, lead, o), count_follow_actions(hand, lead, o)


def sample_off_ballot(rnd, seat: int, k: int, rng: random.Random,
                      exclude) -> tuple[list[list[str]], int | None]:
    """Uniform sample without replacement of up to ``k`` legal actions not
    in ``exclude``: reservoir sampling (Algorithm R) over the full
    enumeration, which is never materialized.

    Returns ``(sample in enumeration order, pool_count)``; ``pool_count`` is
    the exact number of non-excluded legal actions iterated.  When the
    enumeration is uncountable or larger than ``COUNT_CEILING`` nothing is
    drawn (``([], None)``): exploration is skipped there, never biased.
    """
    iteration, count = legal_iteration(rnd, seat)
    if count is None or count > COUNT_CEILING:
        return [], None
    excluded = {action_key(c) for c in exclude}
    reservoir: list[tuple[int, tuple[str, ...]]] = []
    n = 0
    for key in iteration:
        if key in excluded:
            continue
        n += 1
        if k <= 0:
            continue
        if len(reservoir) < k:
            reservoir.append((n, key))
        else:
            j = rng.randrange(n)
            if j < k:
                reservoir[j] = (n, key)
    reservoir.sort()
    return [list(key) for _, key in reservoir], n


# ----------------------------------------------------- class-knob overrides

def _coerce_knob(name: str, current, raw):
    """Coerce ``raw`` (a command-line string or a native value) to the type
    of the attribute's current value; refuse anything that does not
    round-trip."""
    if isinstance(current, bool):
        if isinstance(raw, bool):
            return raw
        text = str(raw).strip().lower()
        if text in ("1", "true"):
            return True
        if text in ("0", "false"):
            return False
        raise TrajectoryError(
            f"knob {name}: {raw!r} is not a bool (use 0/1/true/false)")
    if isinstance(current, int):
        if isinstance(raw, bool):
            raise TrajectoryError(f"knob {name}: expects an int, got {raw!r}")
        if isinstance(raw, int):
            return raw
        try:
            return int(str(raw).strip())
        except ValueError:
            raise TrajectoryError(f"knob {name}: {raw!r} is not an int") from None
    if isinstance(current, float):
        if isinstance(raw, bool):
            raise TrajectoryError(f"knob {name}: expects a float, got {raw!r}")
        try:
            value = float(str(raw).strip()) if isinstance(raw, str) else float(raw)
        except (TypeError, ValueError):
            raise TrajectoryError(f"knob {name}: {raw!r} is not a float") from None
        if not math.isfinite(value):
            raise TrajectoryError(f"knob {name}: {raw!r} is not finite")
        return value
    if isinstance(current, str):
        if not isinstance(raw, str):
            raise TrajectoryError(f"knob {name}: expects a str, got {raw!r}")
        return raw
    raise TrajectoryError(
        f"knob {name}: its value {current!r} ({type(current).__name__}) is not "
        "a bool/int/float/str class knob and cannot be overridden")


def parse_knob_overrides(base_cls: type, specs) -> dict:
    """``NAME=VALUE`` strings (or a ``{NAME: value}`` mapping) -> a dict of
    class-attribute overrides, sorted by name and coerced to each
    attribute's type.  Only the candidate-generator knobs of
    ``KNOB_WHITELIST`` are accepted (every other name refuses), caps must be
    >= 1, and retaining every lead pair needs ``LEAD_MAX_CANDIDATES >=
    RETAIN_ALL_LEAD_PAIRS_MIN_CAP`` (module docstring)."""
    if isinstance(specs, dict):
        items = list(specs.items())
    else:
        items = []
        for spec in specs or ():
            if not isinstance(spec, str) or "=" not in spec:
                raise TrajectoryError(f"knob {spec!r}: expected NAME=VALUE")
            name, _, value = spec.partition("=")
            items.append((name.strip(), value))
    out: dict = {}
    for name, raw in items:
        if not name.isidentifier() or name.startswith("_"):
            raise TrajectoryError(f"knob {name!r}: not a public attribute name")
        if name in out:
            raise TrajectoryError(f"knob {name}: given more than once")
        if name in KNOB_WORK_NAMES:
            raise TrajectoryError(
                f"knob {name}: search work is not a policy knob; "
                "--select-worlds/--report-worlds set it (stamped as effective work)")
        if name not in KNOB_WHITELIST:
            raise TrajectoryError(
                f"knob {name}: not on the candidate-generator whitelist; --knob "
                f"accepts only {', '.join(KNOB_WHITELIST)}")
        try:
            current = inspect.getattr_static(base_cls, name)
        except AttributeError:
            raise TrajectoryError(
                f"unknown knob {name}: not a class attribute of "
                f"{base_cls.__name__}") from None
        if callable(current) or hasattr(current, "__get__"):
            raise TrajectoryError(
                f"knob {name}: {base_cls.__name__}.{name} is a method or "
                "descriptor, not a class knob")
        value = _coerce_knob(name, current, raw)
        if name in KNOB_CAP_NAMES and value < 1:
            raise TrajectoryError(
                f"knob {name}: a candidate cap must be >= 1, got {value}")
        out[name] = value
    if out:
        def effective(name: str):
            return out[name] if name in out else inspect.getattr_static(base_cls, name)

        if (effective("RETAIN_ALL_LEAD_PAIRS")
                and effective("LEAD_MAX_CANDIDATES") < RETAIN_ALL_LEAD_PAIRS_MIN_CAP):
            raise TrajectoryError(
                "knob RETAIN_ALL_LEAD_PAIRS needs LEAD_MAX_CANDIDATES >= "
                f"{RETAIN_ALL_LEAD_PAIRS_MIN_CAP} (candidate zero plus every pair "
                f"code a hand can hold), got {effective('LEAD_MAX_CANDIDATES')}")
    return dict(sorted(out.items()))


_KNOBS_CLASSES: dict[tuple, type] = {}


def knobs_class(base_cls: type, overrides: dict) -> type:
    """The registry class with class attributes overridden; one class per
    (base, override set), so every seat of a run shares its identity."""
    key = (base_cls, tuple(sorted(overrides.items())))
    cls = _KNOBS_CLASSES.get(key)
    if cls is None:
        cls = type(f"Knobs_{base_cls.__name__}", (base_cls,),
                   dict(sorted(overrides.items())))
        _KNOBS_CLASSES[key] = cls
    return cls


# ---------------------------------------------------------- ballot widening

def parse_widen(specs) -> list[str]:
    """``--widen`` names -> the sorted, de-duplicated variant list; an
    unknown name refuses."""
    names: list[str] = []
    for spec in specs or ():
        name = spec.strip() if isinstance(spec, str) else spec
        if name not in WIDEN_VARIANTS:
            raise TrajectoryError(
                f"unknown widen variant {spec!r}: expected one of "
                + ", ".join(WIDEN_VARIANTS))
        if name not in names:
            names.append(name)
    return sorted(names)


def widen_extensions(variants) -> tuple[str, ...]:
    """The ``ballot_capture`` extension functions a widen set expands to
    (``union`` = its ``UNION_OF``), in the module's variant order."""
    names: set[str] = set()
    for name in variants:
        names.update(ballot_capture.UNION_OF if name == "union" else (name,))
    return tuple(n for n in ballot_capture.VARIANTS if n in names)


def widen_candidates(rnd, seat: int, extensions, exclude) -> list[list[str]]:
    """The candidates the widening appends at this state: the union of the
    extensions' sets minus ``exclude``, engine-legal only, in sorted
    ``action_key`` order (deterministic, so shard bytes stay reproducible)."""
    excluded = {action_key(c) for c in exclude}
    keys: set[tuple[str, ...]] = set()
    for name in extensions:
        keys.update(action_key(k) for k in ballot_capture.EXTENSIONS[name](rnd, seat))
    return [list(k) for k in sorted(keys - excluded) if is_legal(rnd, seat, list(k))]


# ------------------------------------------------------------------ the bot

class TrajectoryMixin:
    """Root exploration, ballot widening and ballot capture layered on a
    production MCBot (or on its ``Knobs_`` subclass).

    ``_candidates`` is the injection point: ``MCBot.decide_play`` calls it
    exactly once per decision that reaches a ballot and runs the search on
    the list it returns.  The override records production's list (from the
    unmodified probe when class knobs are active), appends the ``--widen``
    candidates, draws the exploration sample from the dedicated stream over
    the full legal enumeration, and enumerates the bounded listing for the
    record with the whole ballot force-included.  The search stream
    ``self.rng`` is never read here.
    """

    EXPLORE_RATE = 0.0
    EXPLORE_K = 0
    LEGAL_CAP: int | None = DEFAULT_CAP
    #: the run's sorted ``--widen`` variant names (``()`` = no widening)
    WIDEN: tuple[str, ...] = ()

    def _trajectory_init(self, explore_rng: random.Random,
                         production_probe=None) -> None:
        self.explore_rng = explore_rng
        #: an UNMODIFIED registry instance when class knobs are active: its
        #: ``_candidates`` is what ``production_ballot`` records
        self.production_probe = production_probe
        self.explore_opportunities = 0
        self.explore_fired = 0
        self.explore_added = 0
        self.explore_pool_skipped = 0
        self.widen_added = 0
        self._trajectory_reset()

    def _trajectory_reset(self) -> None:
        self.last_ballot: list[list[str]] | None = None
        self.last_production_ballot: list[list[str]] | None = None
        self.last_widening: dict | None = None
        self.last_exploration: dict | None = None
        self.last_legal: LegalSet | None = None

    def decide_play(self, rnd, seat):
        self._trajectory_reset()
        return super().decide_play(rnd, seat)

    def _candidates(self, rnd, seat):
        if self.last_ballot is not None:
            raise TrajectoryError(
                "MCBot._candidates was consulted twice in one decision; the "
                "exploration draw would be repeated")
        # the data policy's own list: the registry class's, or the Knobs_
        # subclass's when overrides are active
        base = [list(c) for c in super()._candidates(rnd, seat)]
        if self.production_probe is None:
            production = [list(c) for c in base]
        else:
            production = [list(c) for c in self.production_probe._candidates(rnd, seat)]
        ballot = [list(c) for c in base]
        widening = None
        if self.WIDEN:
            added = widen_candidates(rnd, seat, widen_extensions(self.WIDEN),
                                     exclude=ballot)
            ballot.extend(list(a) for a in added)
            widening = {"variants": list(self.WIDEN),
                        "added": [list(a) for a in added]}
            self.widen_added += len(added)
        exploration = None
        if self.EXPLORE_RATE > 0 and self.EXPLORE_K > 0:
            self.explore_opportunities += 1
            if self.explore_rng.random() < self.EXPLORE_RATE:
                added, pool_count = sample_off_ballot(
                    rnd, seat, self.EXPLORE_K, self.explore_rng, exclude=ballot)
                ballot.extend(list(a) for a in added)
                exploration = {"rate": float(self.EXPLORE_RATE),
                               "added": [list(a) for a in added],
                               "pool_count": pool_count}
                self.explore_fired += 1
                self.explore_added += len(added)
                if pool_count is None:
                    self.explore_pool_skipped += 1
        legal = enumerate_legal(rnd, seat, cap=self.LEGAL_CAP, must_include=ballot)
        self.last_production_ballot = production
        self.last_ballot = ballot
        self.last_widening = widening
        self.last_exploration = exploration
        self.last_legal = legal
        return [list(c) for c in ballot]


_TRAJECTORY_CLASSES: dict[type, type] = {}


def trajectory_class(base_cls: type) -> type:
    cls = _TRAJECTORY_CLASSES.get(base_cls)
    if cls is None:
        cls = type(f"Trajectory_{base_cls.__name__}",
                   (TrajectoryMixin, base_cls), {})
        _TRAJECTORY_CLASSES[base_cls] = cls
    return cls


#: The pv-search value head's units: the EXPECTED SIGNED LEVEL of the acting team on the
#: half-integer #214 scale (``rl.value_afterstate.category_signed_level``: a +0.5 takeover,
#: +1.5 for 120-159 points, -1.5 for a 40-79 defence, -3.5 for zero points), i.e. what
#: ``cwv_numpy_evaluator`` returns -- NOT the PT0 integer utility (``cwv_data.pt0_level``,
#: where +0.5 and +1.5 both map to +1).  Consumers convert explicitly; nothing here does.
PV_VALUE_UNITS = "expected-signed-level-half-integer"


class PVTrajectoryMixin:
    """Root exploration and ballot capture over ``PVSearchBot`` (#592).

    The two hooks are ``_legal`` (the scored set) and ``_admit`` (the priced
    candidates).  The exploration draw is sampled from the FULL legal set (the
    same ``sample_off_ballot`` stream as the MC mixin), forced into the scored
    set so the policy head scores it, then appended to the admitted ballot so
    the value head prices it like any other candidate.  ``production_ballot``
    is the admission WITHOUT the draw (the served bot's own list; no
    ``--knob``/``--widen`` exists for this mode).  ``last_legal`` is the
    harvester's bounded listing (``LEGAL_CAP``, default 256) with the whole
    ballot force-included -- NOT the search's 4,000-cap scored set, which is
    labelled by ``legal_complete``/``legal_count`` in the record.
    """

    EXPLORE_RATE = 0.0
    EXPLORE_K = 0
    LEGAL_CAP: int | None = DEFAULT_CAP
    WIDEN: tuple[str, ...] = ()

    def _trajectory_init(self, explore_rng: random.Random, production_probe=None) -> None:
        # every record's value_means become action values: no unpriced candidate
        if not getattr(self, "_capture_served_budget", False) or getattr(self, "single_candidate_fast", False):
            _require_value_means(self)
        self.explore_rng = explore_rng
        self.production_probe = None
        self.explore_opportunities = 0
        self.explore_fired = 0
        self.explore_added = 0
        self.explore_pool_skipped = 0
        self.widen_added = 0
        self.short_search_decisions = 0
        self.zero_world_decisions = 0
        self.search_calls = 0
        self.rollouts = 0
        self._trajectory_reset()

    def _trajectory_reset(self) -> None:
        self.last_ballot = None
        self.last_production_ballot = None
        self.last_widening = None
        self.last_exploration = None
        self.last_legal = None
        self._draw_keys: set = set()
        self._forced_draw_keys: set = set()

    def decide_play(self, rnd, seat):
        self._trajectory_reset()
        return super().decide_play(rnd, seat)

    def _legal(self, rnd, seat, must_include):
        if self.last_legal is not None:
            raise TrajectoryError("PVSearchBot._legal was consulted twice in one decision; "
                                  "the exploration draw would be repeated")
        must_include = [list(a) for a in must_include]
        exploration = None
        if self.EXPLORE_RATE > 0 and self.EXPLORE_K > 0:
            self.explore_opportunities += 1
            if self.explore_rng.random() < self.EXPLORE_RATE:
                added, pool_count = sample_off_ballot(rnd, seat, self.EXPLORE_K, self.explore_rng,
                                                      exclude=must_include)
                exploration = {"rate": float(self.EXPLORE_RATE),
                               "added": [list(a) for a in added], "pool_count": pool_count}
                self.explore_fired += 1
                self.explore_added += len(added)
                if pool_count is None:
                    self.explore_pool_skipped += 1
                self._draw_keys = {action_key(a) for a in added}
                must_include.extend(list(a) for a in added)
        self.last_exploration = exploration
        # The search's scored set is enumerated exactly as served (anchor forced in). A draw
        # that is already in that set competes for admission on its own score, as production
        # would rank it; only a draw MISSING from the capped set is appended here and masked
        # out of the admission, so production's list is never changed by exploration
        # (Codex HOLDs on #597).
        legal = super()._legal(rnd, seat, [list(a) for a in must_include if action_key(a) not in self._draw_keys])
        self._forced_draw_keys = set()
        if self._draw_keys:
            present = {action_key(a) for a in legal.actions}
            missing = [list(a) for a in must_include if action_key(a) in self._draw_keys and action_key(a) not in present]
            if missing:
                if legal.complete:
                    raise TrajectoryError("a legal exploration draw is missing from a complete enumeration")
                self._forced_draw_keys = {action_key(a) for a in missing}
                legal = LegalSet(kind=legal.kind, actions=[list(a) for a in legal.actions] + missing,
                                 count=legal.count, complete=legal.complete)
        return legal

    def _admit(self, rnd, seat, actions, preferences, anchor_index):
        # Production's admission below is the FINAL scored ballot: its optional
        # forced-component extras (#680) are admitted inside ``super()._admit``, so
        # the record and this capture never disagree.
        # Production admission sees only the served scored set. Merely masking
        # missing draws with -inf is insufficient: structural back-fill and
        # forced-component lookup can still use those actions (and consume the
        # forced-extra quota). Remove missing draws for the entire admission,
        # then map the chosen indices and diagnostics back to the scored list.
        draw = [i for i, a in enumerate(actions) if action_key(a) in self._draw_keys]
        forced = [i for i, a in enumerate(actions) if action_key(a) in getattr(self, "_forced_draw_keys", set())]
        if forced:
            if anchor_index in forced:
                raise TrajectoryError("the exploration draw cannot be the anchor")
            excluded = set(forced)
            served_indices = [i for i in range(len(actions)) if i not in excluded]
            served_actions = [actions[i] for i in served_indices]
            served_preferences = np.asarray(preferences)[served_indices]
            admitted = super()._admit(rnd, seat, served_actions, served_preferences,
                                      served_indices.index(anchor_index))
            base = [served_indices[int(i)] for i in admitted]
            self._diversity_skipped = [served_indices[int(i)]
                                       for i in getattr(self, "_diversity_skipped", ())]
            self._forced_added = [served_indices[int(i)]
                                  for i in getattr(self, "_forced_added", ())]
            self._forced_detail = [
                {**entry,
                 "throw_index": served_indices[int(entry["throw_index"])],
                 "index": (None if entry["index"] is None else
                           served_indices[int(entry["index"])])}
                for entry in getattr(self, "_forced_detail", ())]
        else:
            base = [int(i) for i in super()._admit(
                rnd, seat, actions, preferences, anchor_index)]
        chosen = list(base)
        for i in draw:                       # every draw is priced: appended unless admitted already
            if i not in chosen:
                chosen.append(i)
        self.last_production_ballot = [list(actions[i]) for i in base]
        self.last_ballot = [list(actions[i]) for i in chosen]
        self.last_legal = enumerate_legal(rnd, seat, cap=self.LEGAL_CAP, must_include=self.last_ballot)
        self.search_calls += 1
        return chosen


class ServedBudgetTrajectoryMixin:
    """Capture only after the served decision; timed search hooks remain untouched."""

    EXPLORE_RATE = 0.0
    EXPLORE_K = 0
    LEGAL_CAP = DEFAULT_CAP
    WIDEN = ()
    _trajectory_init = PVTrajectoryMixin._trajectory_init
    _trajectory_reset = PVTrajectoryMixin._trajectory_reset
    def decide_play(self, rnd, seat):
        self._trajectory_reset()
        action = super().decide_play(rnd, seat)
        if getattr(self, "_capture_served_budget", False):
            rec = self.last_decision_record
            if rec and rec.get("schema") == "pv-search-decision-v1":
                self.last_ballot = [list(a) for a in rec["admitted"]]
                self.last_production_ballot = self.last_ballot
            self.last_legal = enumerate_legal(
                rnd, seat, cap=self.LEGAL_CAP,
                must_include=[*(self.last_ballot or []), list(action)])
        return action



_PV_TRAJECTORY_CLASSES: dict[tuple[type, bool], type] = {}


def pv_trajectory_class(base_cls: type, capture_served_budget: bool = False) -> type:
    key = (base_cls, capture_served_budget)
    cls = _PV_TRAJECTORY_CLASSES.get(key)
    if cls is None:
        mixin = ServedBudgetTrajectoryMixin if capture_served_budget else PVTrajectoryMixin
        prefix = "ServedTrajectory" if capture_served_budget else "PVTrajectory"
        cls = type(f"{prefix}_{base_cls.__name__}", (mixin, base_cls), {})
        _PV_TRAJECTORY_CLASSES[key] = cls
    return cls


def _require_value_means(bot) -> None:
    from ..train.pv_search_policy import PVSearchPolicyError, require_value_means
    try:
        require_value_means(bot, "the trajectory harvest")
    except PVSearchPolicyError as exc:
        raise TrajectoryError(str(exc)) from None


def _is_pv_search(bot) -> bool:
    from ..train.pv_search_policy import PVSearchBot
    return isinstance(bot, PVSearchBot)


def make_trajectory_bot(config: dict, *, seed: int, explore_rng: random.Random):
    """The registry policy, built by name with its seed forwarded, re-classed
    onto the mixin (over the ``Knobs_`` subclass when ``config["knobs"]`` is
    non-empty) and given the run's exploration/widening/work knobs.

    With overrides, a second, UNMODIFIED registry instance at the same seed
    is attached as ``production_probe``: ``production_ballot`` is its
    ``_candidates`` list, never the overridden class's (module docstring).
    """
    from ..train.pv_search_policy import PVSearchPolicyError, refuse_single_candidate_fast_env
    try:
        refuse_single_candidate_fast_env("the trajectory harvest")
    except PVSearchPolicyError as exc:
        raise TrajectoryError(str(exc)) from None
    bot = make_bot(config["policy"], seed=seed)
    if _is_pv_search(bot):
        if config.get("knobs") or config.get("widen") or config.get("capture_full_legal_scores"):
            raise TrajectoryError("the pv-search data policy takes no --knob, --widen or full-legal capture")
        bot.__class__ = pv_trajectory_class(type(bot), bool(config.get("capture_served_budget")))
        bot._capture_served_budget = bool(config.get("capture_served_budget"))
        bot._trajectory_init(explore_rng)
        bot.EXPLORE_RATE = float(config["explore_rate"])
        bot.EXPLORE_K = int(config["explore_k"])
        bot.LEGAL_CAP = config["cap"]
        return bot
    if not isinstance(bot, MCBot):
        raise TrajectoryError(
            f"policy {config['policy']!r} is not an MCBot search policy: it "
            "has no ballot and no decision record to harvest")
    overrides = dict(config.get("knobs") or {})
    data_cls = type(bot)
    probe = None
    # A policy that declares PRODUCTION_BALLOT_POLICY does not have production's
    # ballot, so probing an unmodified instance of ITSELF -- which is the right
    # probe for a production policy under --knob -- would stamp its own ballot as
    # production_ballot. The declared policy therefore wins in BOTH branches.
    declared = getattr(bot, "PRODUCTION_BALLOT_POLICY", None)
    if overrides:
        shadowed = [name for name in overrides if name in vars(bot)]
        if shadowed:
            raise TrajectoryError(
                f"knob {shadowed[0]}: the registry factory for "
                f"{config['policy']!r} sets it per instance; a class override "
                "would be shadowed")
        data_cls = knobs_class(type(bot), overrides)
        probe = make_bot(declared or config["policy"], seed=seed)
    elif declared:
        # a policy whose own candidate generator is not production's (the CWV
        # shortlist searches a shortlist over the exhaustive legal set): its
        # ballot differs from production's on nearly every decision, so the
        # named production policy is probed and stamped as production_ballot
        probe = make_bot(bot.PRODUCTION_BALLOT_POLICY, seed=seed)
    bot.__class__ = trajectory_class(data_cls)
    bot._trajectory_init(explore_rng, production_probe=probe)
    bot.EXPLORE_RATE = float(config["explore_rate"])
    bot.EXPLORE_K = int(config["explore_k"])
    bot.LEGAL_CAP = config["cap"]
    bot.WIDEN = tuple(config.get("widen") or ())
    if config.get("capture_full_legal_scores"):
        bot.capture_full_legal_scores = True
    work = config["work"]
    if work["select_worlds"] is not None:
        bot.N_DETERMINIZATIONS = int(work["select_worlds"])
    if work["report_worlds"] is not None:
        bot.REPORT_FOLD_WORLDS = int(work["report_worlds"])
    return bot


def mirror_seat_seeds(seed: int, mirror: int) -> list[int]:
    """Bot seed per seat for one deal ``seed``: mirror 0 seats
    ``[a1, b1, a2, b2]``, mirror 1 ``[b1, a1, b2, a2]``."""
    a1, a2, b1, b2 = (seed + off for off in SEAT_SEED_OFFSETS)
    return [a1, b1, a2, b2] if mirror == 0 else [b1, a1, b2, a2]


def explore_seed(seed: int, mirror: int, seat: int) -> int:
    return _child_seed((seed, mirror, seat), EXPLORE_STREAM)


# ---------------------------------------------------------------- round mix

def round_mix_draw(round_mix: str, seed0: int, cluster: int
                   ) -> tuple[str, int | None]:
    """The ``(trump_rank, banker)`` cluster ``cluster`` plays under
    ``round_mix`` (module docstring).

    ``first``: rank 2 and no banker yet -- what ``Game.start_round`` deals
    on a fresh ``Game``.  ``sampled``: from ``random.Random(_child_seed(
    (seed0, cluster), ROUND_MIX_STREAM))`` -- its own stream, never the
    deal rng -- the rank uniform over ``RANKS``, then the banker None with
    probability ``FIRST_ROUND_SHARE`` else a uniform seat.  A pure function
    of (round_mix, seed0, cluster): both mirrors share it, and
    ``verify_shard`` re-derives it.
    """
    if round_mix == "first":
        return RANKS[0], None
    if round_mix != "sampled":
        raise TrajectoryError(f"unknown round mix {round_mix!r}: expected one of "
                              + ", ".join(ROUND_MIXES))
    rng = random.Random(_child_seed((int(seed0), int(cluster)), ROUND_MIX_STREAM))
    rank = RANKS[rng.randrange(len(RANKS))]
    banker = None if rng.random() < FIRST_ROUND_SHARE else rng.randrange(4)
    return rank, banker


def start_round_at(game: Game, trump_rank: str, banker: int | None) -> Round:
    """Begin ``game``'s round at an explicit trump rank and banker, the way
    PR #222's ``search_screen.run_cluster`` does: ``Game.start_round`` plays
    rank 2 whenever no banker is known yet, so the round is constructed
    directly and the game's levels and banker are set to match it (the
    banker team's level is the rank; with no banker yet both teams', as
    whichever seat declares first takes the deal at this rank) --
    ``finish_round`` reads them.  The deck is ``game.rng``'s shuffle,
    exactly as ``start_round`` deals it: the rank and banker do not enter
    the shuffle (``Round.__init__`` shuffles before it reads them)."""
    assert not game.game_over and game.round is None
    level = RANKS.index(trump_rank)
    if banker is None:
        game.level_idx = [level, level]
    else:
        game.level_idx[banker % 2] = level
    game.banker = banker
    game.round = Round(trump_rank, banker, game.rng)
    game.round_no += 1
    game.result = None
    return game.round


# ------------------------------------------------------------ configuration

def build_config(*, policy: str = DEFAULT_POLICY, seed0: int,
                 explore_rate: float = DEFAULT_EXPLORE_RATE,
                 explore_k: int = DEFAULT_EXPLORE_K,
                 select_worlds: int | None = None,
                 report_worlds: int | None = None,
                 cap: int | None = DEFAULT_CAP,
                 knobs=None, widen=None,
                 round_mix: str = DEFAULT_ROUND_MIX,
                 capture_full_legal_scores: bool = False,
                 capture_served_budget: bool = False) -> dict:
    """``knobs`` (``--knob NAME=VALUE`` strings or a mapping) and ``widen``
    (``--widen`` variant names) are validated here, so a bad override or an
    unknown variant refuses before any round; they land in ``config.knobs``
    (sorted, coerced) and ``config.widen`` (sorted, de-duplicated).
    ``round_mix`` (``--round-mix``) lands in ``config.round_mix``."""
    if not 0.0 <= float(explore_rate) <= 1.0:
        raise TrajectoryError("explore_rate must be in [0, 1]")
    if int(explore_k) < 0:
        raise TrajectoryError("explore_k must be >= 0")
    if cap is not None and int(cap) < 1:
        raise TrajectoryError("cap must be >= 1 (or None for unbounded)")
    if round_mix not in ROUND_MIXES:
        raise TrajectoryError(f"unknown round mix {round_mix!r}: expected one of "
                              + ", ".join(ROUND_MIXES))
    probe = make_bot(policy, seed=0)
    if type(capture_served_budget) is not bool:
        raise TrajectoryError("capture_served_budget must be boolean")
    serving_budget = getattr(probe, "serving_budget_seconds", None)
    if serving_budget is not None and not capture_served_budget:
        raise TrajectoryError("serving-fallback bury policies are not scientific data teachers")
    if type(capture_full_legal_scores) is not bool:
        raise TrajectoryError("capture_full_legal_scores must be boolean")
    if capture_full_legal_scores:
        from ..train.cwv_shortlist import CWVShortlistBot
        from ..train.cwv_bury_policy import CWVBuryBot
        if type(probe) not in (CWVShortlistBot, CWVBuryBot) or probe.shortlist_config.uniform:
            raise TrajectoryError("full-legal score capture requires a learned shortlist policy")
        sha = getattr(probe.evaluator, "checkpoint_sha256", None)
        if not isinstance(sha, str) or len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
            raise TrajectoryError("full-legal score capture requires a checkpoint SHA256")
    if _is_pv_search(probe):
        if knobs or widen or capture_full_legal_scores or select_worlds is not None or report_worlds is not None:
            raise TrajectoryError("the pv-search data policy takes no --knob, --widen, --select-worlds, "
                                  "--report-worlds or full-legal capture: its recipe is the registry name")
        if getattr(probe, "bury_serving_budget_seconds", None) is not None and not capture_served_budget:
            raise TrajectoryError("serving-fallback bury policies are not scientific data teachers")
        registered = {"worlds": int(probe.worlds), "candidates": int(probe.candidates),
                      "cap": int(probe.cap), "batch_size": int(probe.batch_size)}
        config = {
            "policy": policy,
            "policy_class": type(probe).__name__,
            "trajectory_class": pv_trajectory_class(type(probe), capture_served_budget).__name__,
            "knobs": {}, "widen": [],
            "round_mix": str(round_mix),
            "seed0": int(seed0),
            "explore_rate": float(explore_rate),
            "explore_k": int(explore_k),
            "cap": None if cap is None else int(cap),
            "work": {"select_worlds": None, "report_worlds": None,
                     "registered": registered, "effective": dict(registered), "production": True},
            "policy_flags": {
                "search": "pv-search",
                "worlds": registered["worlds"], "candidates": registered["candidates"],
                "cap": registered["cap"],
                "package_sha256": str(probe.checkpoint_sha256),
                "encoder_version": int(probe.version),
                "value_units": PV_VALUE_UNITS,
                "value_source": "model-bootstrap leaf values after the candidate's trick, mean over the sampled worlds",
                "level_objective": None,
                "mc_bury": False,
            },
        }
        if capture_served_budget:
            if serving_budget != SERVED_PLAY_BUDGET_SECONDS:
                raise TrajectoryError("capture_served_budget requires the exact "
                                      f"{SERVED_PLAY_BUDGET_SECONDS}s play budget")
            bury_budget = getattr(probe, "bury_serving_budget_seconds", None)
            if bury_budget != SERVED_BURY_BUDGET_SECONDS:
                raise TrajectoryError("capture_served_budget requires the exact "
                                      f"{SERVED_BURY_BUDGET_SECONDS}s bury budget")
            if float(explore_rate) != 0.0 or int(explore_k) != 0:
                raise TrajectoryError("capture_served_budget forbids exploration")
            config["policy_flags"]["served_budget_capture"] = True
            config["capture_served_budget"] = True
            config["served_budgets"] = {"play_seconds": serving_budget, "bury_seconds": bury_budget,
                                        "wall_clock_dependent": True}
            config["served_runtime"] = {
                k: v for k, v in sorted(os.environ.items())
                if k.startswith(("SHENGJI_PV_", "SHENGJI_CWV_", "SHENGJI_Y_CAPTURE_"))
                or k in ("SHENGJI_FAST", "SHENGJI_REQUIRE_VOIDS", "OMP_NUM_THREADS",
                         "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS",
                         "NUMEXPR_NUM_THREADS")}
        bury_identity = getattr(probe, "bury_recipe_identity", None)
        if bury_identity is not None:
            config["bury_policy"] = json.loads(canonical_json(bury_identity))
            config["policy_flags"]["mc_bury"] = bury_identity["arm"] != "heuristic"
        config["run_id"] = run_id_for(config)
        return config
    if not isinstance(probe, MCBot):
        raise TrajectoryError(
            f"policy {policy!r} is not an MCBot search policy: it has no "
            "ballot and no decision record to harvest")
    if capture_served_budget:
        raise TrajectoryError("capture_served_budget is supported only for pv-search recipes")
    base_cls = type(probe)
    overrides = parse_knob_overrides(base_cls, knobs)
    shadowed = [name for name in overrides if name in vars(probe)]
    if shadowed:
        raise TrajectoryError(
            f"knob {shadowed[0]}: the registry factory for {policy!r} sets it "
            "per instance; a class override would be shadowed")
    widen_names = parse_widen(widen)
    registered = {
        "n_determinizations": int(probe.N_DETERMINIZATIONS),
        "report_fold_worlds": int(probe.REPORT_FOLD_WORLDS),
        "report_rule": str(probe.REPORT_RULE),
    }
    # from here on the probe IS the data policy: policy_flags describe what
    # generates the records.  The whitelist keeps the search untouched, so
    # the effective report rule read below is production's (tested per knob)
    data_cls = knobs_class(base_cls, overrides) if overrides else base_cls
    probe.__class__ = data_cls
    effective = dict(registered)
    effective["report_rule"] = str(probe.REPORT_RULE)
    if select_worlds is not None:
        if int(select_worlds) < 1:
            raise TrajectoryError("select_worlds must be >= 1")
        effective["n_determinizations"] = int(select_worlds)
    if report_worlds is not None:
        if int(report_worlds) < 0:
            raise TrajectoryError("report_worlds must be >= 0")
        effective["report_fold_worlds"] = int(report_worlds)
    # MCBot refuses these combinations at decision time; refuse before any
    # compute is spent.
    rule, worlds = effective["report_rule"], effective["report_fold_worlds"]
    if rule != "none" and worlds <= 0:
        raise TrajectoryError(f"report rule {rule!r} needs report worlds > 0")
    if rule == "none" and worlds > 0:
        raise TrajectoryError("report worlds without a report rule")
    if rule == "lcb" and worlds < 30:
        raise TrajectoryError("the LCB report rule needs at least 30 report "
                              "worlds (MCBot refuses fewer)")
    config = {
        "policy": policy,
        "policy_class": base_cls.__name__,
        "trajectory_class": trajectory_class(data_cls).__name__,
        "knobs": overrides,
        "widen": widen_names,
        "round_mix": str(round_mix),
        "seed0": int(seed0),
        "explore_rate": float(explore_rate),
        "explore_k": int(explore_k),
        "cap": None if cap is None else int(cap),
        "work": {
            "select_worlds": None if select_worlds is None else int(select_worlds),
            "report_worlds": None if report_worlds is None else int(report_worlds),
            "registered": registered,
            "effective": effective,
            "production": effective == registered,
        },
        "policy_flags": {
            "adaptive_allocation": bool(probe.ADAPTIVE_ALLOCATION),
            "require_exact_work": bool(probe.REQUIRE_EXACT_WORK),
            "extra_selection_work": int(probe.EXTRA_SELECTION_WORK),
            "level_objective": bool(probe.LEVEL_OBJECTIVE),
            "tractor_lock": bool(probe.TRACTOR_LOCK),
            "mc_bury": bool(probe.MC_BURY),
            "exact_endgame": bool(probe.EXACT_ENDGAME),
        },
    }
    if capture_full_legal_scores:
        config["capture_full_legal_scores"] = True
    bury_identity = getattr(probe, "bury_recipe_identity", None)
    if bury_identity is not None:
        config["bury_policy"] = json.loads(canonical_json(bury_identity))
        # MC_BURY is kept False on the wrapper to avoid the inherited bury
        # search. Its separate helper nevertheless performs real MC work.
        config["policy_flags"]["mc_bury"] = bury_identity["arm"] != "heuristic"
    config["run_id"] = run_id_for(config)
    return config


def run_id_for(config: dict) -> str:
    """A digest of what generates the records, so a rerun at the same seed
    and knobs reproduces ``source_ref`` byte for byte.

    Class-knob overrides, widening variants and a round mix other than
    ``first`` enter the payload only when present, so a run without them
    keeps the run_id it had before those options existed."""
    payload = {
        "policy": config["policy"],
        "seed0": config["seed0"],
        "explore_rate": config["explore_rate"],
        "explore_k": config["explore_k"],
        "cap": config["cap"],
        "work": config["work"]["effective"],
    }
    if config.get("knobs"):
        payload["knobs"] = dict(sorted(config["knobs"].items()))
    if config.get("widen"):
        payload["widen"] = sorted(config["widen"])
    if config.get("round_mix", DEFAULT_ROUND_MIX) != DEFAULT_ROUND_MIX:
        payload["round_mix"] = config["round_mix"]
    if config.get("capture_full_legal_scores"):
        payload["capture_full_legal_scores"] = True
    if config.get("capture_served_budget"):
        payload["capture_served_budget"] = True
        payload["served_budgets"] = config["served_budgets"]
        payload["served_runtime"] = config["served_runtime"]
    if config.get("declare_teacher"):
        payload["declare_teacher"] = config["declare_teacher"]
    if config.get("bury_policy"):
        payload["bury_policy"] = config["bury_policy"]
    digest = hashlib.sha256(canonical_json(payload).encode("ascii")).hexdigest()
    return f"traj-s{config['seed0']}-{digest[:12]}"


# ------------------------------------------------------------- record maps

def _finite(value):
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _one_hot(k: int, index: int) -> list[float]:
    return [1.0 if i == index else 0.0 for i in range(k)]


def preference_from_evidence(means, paired_se, played_index: int,
                             refined_indices=()) -> dict:
    """The preregistered ``preference`` transform (module docstring).

    ``means`` / ``paired_se`` are per-candidate floats aligned with the
    ballot, already refined where the report fold applies; non-finite
    values are allowed and handled as documented.
    """
    means = [float(m) for m in means]
    ses = [float(s) for s in paired_se]
    k = len(means)
    final = _one_hot(k, int(played_index))
    finite_means = all(math.isfinite(m) for m in means)
    finite_ses = [s for s in ses[1:] if math.isfinite(s)]
    tau: float | None
    if finite_means and finite_ses:
        tau = max(float(statistics.median(finite_ses)), TAU_FLOOR)
        top = max(means)
        weights = [math.exp((m - top) / tau) for m in means]
        total = sum(weights)
        softmax = [w / total for w in weights]
    elif finite_means:
        tau = None                      # no finite SE: infinite temperature
        softmax = [1.0 / k] * k
    else:
        tau = None                      # no evidence: the decision itself
        softmax = list(final)
    return {
        "kind": PREFERENCE_KIND,
        "softmax": softmax,
        "final": final,
        "tau": tau,
        "means": [_finite(m) for m in means],
        "paired_se": [_finite(s) for s in ses],
        "refined_indices": [int(i) for i in refined_indices],
        "played_index": int(played_index),
    }


def preference_from_record(rec: dict) -> dict:
    """``preference`` for a searched play decision from its ``mc-decision-v2``
    record: selection-stage means and paired SEs, with the report-fold gap
    pooled into the challenger's mean and SE (module docstring)."""
    k = len(rec["candidates"])
    means = [float(m) for m in rec["means"]]
    ses = [float(s) for s in rec["paired_se"]]
    if len(means) != k or len(ses) != k:
        raise TrajectoryError("means/paired_se are not aligned with the ballot")
    refined: list[int] = []
    fold = rec.get("report_fold")
    challenger = rec.get("report_candidate_index")
    if (isinstance(fold, dict) and int(fold.get("worlds") or 0) > 0
            and challenger is not None and 0 < int(challenger) < k):
        c = int(challenger)
        n_sel = int(rec["n_by_candidate"][c])
        r = int(fold["worlds"])
        gap = float(fold["gap"])
        d_sel = means[c] - means[0]
        if math.isfinite(d_sel) and math.isfinite(gap) and n_sel + r > 0:
            means[c] = means[0] + (n_sel * d_sel + r * gap) / (n_sel + r)
            se_rep = float(fold["se"]) if fold.get("se") is not None else math.inf
            se_sel = ses[c]
            ses[c] = (math.sqrt((n_sel * se_sel) ** 2 + (r * se_rep) ** 2) / (n_sel + r)
                      if math.isfinite(se_sel) and math.isfinite(se_rep) else math.inf)
            refined = [c]
    return preference_from_evidence(means, ses, int(rec["played_index"]), refined)


def allocation_from_record(rec: dict, ballot: list[list[str]]) -> dict:
    """``allocation`` (kind ``search-work``) for a searched decision: the
    fixed-design work split, NOT a preference (module docstring)."""
    k = len(ballot)
    if [list(c) for c in rec["candidates"]] != ballot:
        raise TrajectoryError("decision record candidates differ from the "
                              "ballot handed to the search")
    n_by = [int(n) for n in rec["n_by_candidate"]]
    if len(n_by) != k:
        raise TrajectoryError("n_by_candidate is not aligned with the ballot")
    report_worlds = [0] * k
    fold = rec.get("report_fold")
    challenger = rec.get("report_candidate_index")
    if isinstance(fold, dict) and int(fold.get("worlds") or 0) > 0:
        if challenger is None or not 0 <= int(challenger) < k:
            raise TrajectoryError("report fold without a challenger index")
        for i in {0, int(challenger)}:
            report_worlds[i] += int(fold["worlds"])
    worlds = [a + b for a, b in zip(n_by, report_worlds)]
    total = sum(worlds)
    played = int(rec["played_index"])
    if total > 0:
        weights = [w / total for w in worlds]
    else:
        weights = _one_hot(k, played)
    return {
        "kind": ALLOCATION_KIND,
        "weights": weights,
        "counter": ALLOCATION_COUNTER,
        "selection_worlds": n_by,
        "report_worlds": report_worlds,
        "total_worlds": total,
        "played_index": played,
        "raw_winner_index": rec.get("raw_winner_index"),
        "report_candidate_index": challenger,
        "reason": rec.get("reason"),
        "searched": True,
        "work": {key: _finite(v) for key, v in rec["work"].items()},
    }


def point_mass_allocation(reason: str) -> dict:
    return {
        "kind": ALLOCATION_KIND,
        "weights": [1.0],
        "counter": ALLOCATION_COUNTER,
        "selection_worlds": [0],
        "report_worlds": [0],
        "total_worlds": 0,
        "played_index": 0,
        "raw_winner_index": None,
        "report_candidate_index": None,
        "reason": reason,
        "searched": False,
        "work": None,
    }


def point_mass_preference() -> dict:
    return {
        "kind": PREFERENCE_KIND,
        "softmax": [1.0],
        "final": [1.0],
        "tau": None,
        "means": None,
        "paired_se": None,
        "refined_indices": [],
        "played_index": 0,
    }


def action_values_from_record(rec: dict) -> dict:
    fold = rec.get("report_fold")
    report = None
    if isinstance(fold, dict):
        report = {key: _finite(fold.get(key)) for key in (
            "gap", "se", "worlds", "attempts", "rejected", "complete", "rule",
            "critical", "statistic", "min_gain", "bound",
            # #339 L2 measurement (absent on older records and non-throw ballots)
            "throw_fail_worlds", "p_fail_sampled")}
    return {
        "kind": ACTION_VALUES_KIND,
        "perspective": "acting-team",
        "means": [_finite(m) for m in rec["means"]],
        "paired_se": [_finite(s) for s in rec["paired_se"]],
        "eligible_indices": [int(i) for i in rec["eligible_indices"]],
        "raw_winner_index": rec.get("raw_winner_index"),
        "report": report,
    }


def pv_fields_from_record(rec: dict, ballot: list[list[str]], *,
                          capture_served_budget: bool = False) -> tuple[dict, dict, dict]:
    """``allocation`` / ``preference`` / ``action_values`` for a
    ``pv-search-decision-v1`` record (#592, Codex's adapter requirements):

    * the ballot is the record's ``admitted`` cards in admission order and
      ``played_index`` is the position of ``selected_index`` in
      ``admitted_indices`` -- never the legal index;
    * ``selection_worlds`` counts base-pass work, W per priced candidate;
      ``action_values.worlds`` counts the worlds behind the published means,
      which can be a smaller exact-solved subset;
    * ``action_values.means`` are model-bootstrap values, or sampled-world
      minimax values when the exact lead completed, ``PV_VALUE_UNITS``, acting-team
      perspective -- not completed returns and not paired MC evidence, so
      ``paired_se`` is absent and ``preference.tau`` is None (the softmax is
      the uniform "no paired evidence" case of ``preference_from_evidence``);
      the policy log-odds of the admitted candidates ride along.
    """
    admitted = [list(a) for a in rec["admitted"]]
    if [action_key(a) for a in admitted] != [action_key(b) for b in ballot]:
        raise TrajectoryError("pv-search record admitted a different ballot than the mixin captured")
    k = len(admitted)
    indices = [int(i) for i in rec["admitted_indices"]]
    if len(indices) != k or int(rec["selected_index"]) not in indices:
        raise TrajectoryError("pv-search record indices are not aligned with its ballot")
    played = indices.index(int(rec["selected_index"]))
    if action_key(admitted[played]) != action_key(rec["played"]):
        raise TrajectoryError("pv-search played_index does not map to the played cards")
    # Lead confirmation may append a challenger after the base value pass;
    # its value is intentionally None (fresh confirmation evidence is not a
    # fabricated base mean). Keep that candidate in the ballot with zero base
    # allocation and let the bridge consumer ignore its missing mean.
    means = [None if m is None else float(m) for m in rec["value_means"]]
    if len(means) != k:
        raise TrajectoryError("value_means are not aligned with the ballot")
    if any(m is None for m in means) and not capture_served_budget:
        raise TrajectoryError("unpriced pv-search candidates are not scientific data teachers")
    worlds = int(rec["worlds"])
    total = worlds * k
    priced = sum(m is not None for m in means)
    allocation = {
        "kind": ALLOCATION_KIND,
        "weights": ([1.0 / priced if m is not None else 0.0 for m in means]
                     if priced else _one_hot(k, played)),
        "counter": ("base-pass work only; confirmation work is in serving_decision"
                    if priced != k else
                    "fixed-design work split: every admitted candidate priced in every sampled world (pv-search)"),
        "selection_worlds": [worlds if m is not None else 0 for m in means],
        "report_worlds": [0] * k,
        "total_worlds": sum(worlds if m is not None else 0 for m in means),
        "played_index": played,
        "raw_winner_index": None,
        "report_candidate_index": None,
        "reason": None,
        "searched": True,
        "work": {"complete": bool(rec.get("work_complete", True)),
                 "value_evaluations": _finite(rec.get("value_evaluations")),
                 "value_batches": _finite(rec.get("value_batches")),
                 "sample_attempts": _finite(rec.get("sample_attempts")),
                 "scored_actions": _finite(rec.get("actions")),
                 "legal_complete": bool(rec.get("legal_complete", False)),
                 "legal_count": _finite(rec.get("legal_count"))},
    }
    preference = preference_from_evidence(
        [(-math.inf if m is None else m) for m in means], [math.inf] * k, played, [])
    action_values = {
        "kind": ACTION_VALUES_KIND,
        "perspective": "acting-team",
        "means": [_finite(m) for m in means],
        "paired_se": [None] * k,
        "eligible_indices": list(range(k)),
        "raw_winner_index": None,
        "report": None,
        "units": PV_VALUE_UNITS,
        "value_source": "pv-search: model-bootstrap leaf values after the candidate's trick, mean over the sampled worlds",
        "worlds": worlds,
        "policy_log_odds": [_finite(v) for v in rec.get("policy_log_odds_admitted", [])],
    }
    exact = {key: rec[key] for key in (
        "exact_lead_status", "exact_follow_attempted", "exact_follow_applied",
        "exact_follow_aborted_worlds_completed", "exact_follow_aborted_worlds_requested",
        "exact_follow_abandoned", "exact_follow_error", "exact_lead_subset_worlds",
        "exact_follow_subset_worlds") if key in rec}
    if exact:
        action_values["exact_search"] = exact
    if rec.get("exact_lead_status") == "complete":
        action_values["value_source"] = (
            "pv-search: exact-lead sampled-world minimax level values, mean over the exact-solved worlds")
        action_values["worlds"] = int(rec.get("exact_lead_subset_worlds", worlds))
    belief = {key: rec[key] for key in rec if key.startswith(BELIEF_RECORD_PREFIX)}
    if belief:
        # the belief proposal's record fields as the producer wrote them (its
        # counts and, under its log flag, the replay seed and the snapshot),
        # with the draw's counters a replay is checked against; an absent
        # counter stays absent
        belief.update({key: rec[key] for key in BELIEF_REPLAY_COUNTERS if key in rec})
        action_values["belief"] = belief
    return allocation, preference, action_values


def _play_fields(base: dict, run_id: str, cluster: int, mirror: int, rnd,
                 seat: int, prefix: list[dict], action: list[str], bot,
                 cap: int | None, stats: Counter) -> dict:
    rec = bot.last_decision_record
    ballot = bot.last_ballot
    legal = bot.last_legal
    production_ballot = None
    exploration = bot.last_exploration
    widening = bot.last_widening
    # class knobs or widening: the ballot may differ from production's list
    # on ANY decision, so production's list is stamped on every one
    if ballot is not None and (bot.production_probe is not None or bot.WIDEN):
        production_ballot = bot.last_production_ballot
    if (rec is not None and rec.get("schema") == "pv-search-decision-v1"
            and isinstance(rec.get("admitted"), list)):
        # Lead confirmation can append an admitted challenger after the PV
        # mixin's admission hook captured last_ballot.
        ballot = [list(a) for a in rec["admitted"]]
    if rec is not None and rec.get("schema") == "pv-search-fallback-v1":
        if not getattr(bot, "_capture_served_budget", False):
            raise TrajectoryError("a pv-search fallback is not data: the data policy carries no serving budget")
        if action_key(rec.get("played", [])) != action_key(action):
            raise TrajectoryError("decision record played a different action")
        stats["play_fallback"] += 1
        stats["play_fallback_" + rec["reason"]] += 1
        # A timeout/error returns the served anchor before admission. Keep the
        # actual action as a point mass and retain diagnostics without means.
        ballot = [list(action)]
        legal = enumerate_legal(rnd, seat, cap=cap, must_include=[action])
        allocation = point_mass_allocation("serving_budget_fallback")
        allocation["serving_decision"] = dict(rec)
        preference = point_mass_preference()
        action_values = None
        production_ballot = None
        exploration = None
        widening = None
    elif ballot is None:
        # a tractor-locked lead: returned before any ballot was enumerated
        stats["tractor_locked"] += 1
        ballot = [list(action)]
        legal = enumerate_legal(rnd, seat, cap=cap, must_include=[action])
        allocation = point_mass_allocation("tractor_lock")
        preference = point_mass_preference()
        action_values = None
    elif rec is None:
        if len(ballot) != 1 or action_key(ballot[0]) != action_key(action):
            raise TrajectoryError("no decision record for a contested ballot")
        stats["single_candidate"] += 1
        allocation = point_mass_allocation("single_candidate")
        preference = point_mass_preference()
        action_values = None
    elif rec.get("doomed_throw_reselect_fallback_forced"):
        # The producer keeps ``selected_index`` on the priced throw and plays
        # its forced component, which may have no column on the priced ballot.
        # The row is the k=1 point mass of what was played, like a tractor lock.
        if action_key(rec["played"]) != action_key(action):
            raise TrajectoryError("decision record played a different action")
        stats["doomed_throw_fallback"] += 1
        ballot = [list(action)]
        legal = enumerate_legal(rnd, seat, cap=cap, must_include=[action])
        allocation = point_mass_allocation("doomed_throw_fallback")
        preference = point_mass_preference()
        action_values = None
        production_ballot = None
        exploration = None                 # a draw is never on this one-row ballot
        widening = None
    elif rec.get("schema") == "pv-search-decision-v1":
        stats["searched"] += 1
        allocation, preference, action_values = pv_fields_from_record(
            rec, ballot,
            capture_served_budget=bool(getattr(bot, "_capture_served_budget", False)))
        if action_key(rec["played"]) != action_key(action):
            raise TrajectoryError("decision record played a different action")
        if rec.get("work_complete") is False:
            stats["incomplete_work"] += 1
    else:
        stats["searched"] += 1
        allocation = allocation_from_record(rec, ballot)
        preference = preference_from_record(rec)
        action_values = action_values_from_record(rec)
        if action_key(rec["played"]) != action_key(action):
            raise TrajectoryError("decision record played a different action")
        if rec["work"].get("complete") is False:
            stats["incomplete_work"] += 1
    if exploration is not None:
        stats["explore_fired"] += 1
        stats["explore_added"] += len(exploration["added"])
        if exploration["pool_count"] is None:
            stats["explore_pool_skipped"] += 1
        production_ballot = bot.last_production_ballot
        added_keys = {action_key(a) for a in exploration["added"]}
        if action_key(action) in added_keys:
            stats["explore_played"] += 1
    if widening is not None:
        stats["widen_decisions"] += 1
        stats["widen_added"] += len(widening["added"])
        if action_key(action) in {action_key(a) for a in widening["added"]}:
            stats["widen_played"] += 1
    fields = {
        **base,
        "source_ref": f"{run_id}:{cluster}:{mirror}:{seat}:{len(prefix)}",
        "decision_kind": "play",
        "plays_prefix": [dict(p) for p in prefix],
        "seat": seat,
        "ply": len(prefix),
        "trick": len(prefix) // 4,
        "role": actor_role(rnd, seat),
        "legal_actions": [list(a) for a in legal.actions],
        "legal_actions_complete": legal.complete,
        "legal_actions_count": legal.count,
        "ballot": [list(c) for c in ballot],
        "production_ballot": production_ballot,
        "allocation": allocation,
        "preference": preference,
        "action_values": action_values,
        "action": list(action),
        "exploration": exploration,
    }
    if bot.WIDEN:
        # only a widening run carries the key (null for a tractor-locked
        # lead); other runs stay byte-identical
        fields["widening"] = widening
    if getattr(bot, "capture_full_legal_scores", False):
        # Removed before the ordinary record is finalized. Scores live in an
        # optional compressed sidecar, not in the legacy training schema.
        detail = getattr(bot, "last_shortlist", None)
        fields["_full_legal_scores"] = None if detail is None else detail["full_legal_scores"]
    if getattr(bot, "_capture_served_budget", False):
        fields["allocation"]["serving_decision"] = rec
        if rec and rec.get("lead_confirm_status"):
            stats["lcc_" + rec["lead_confirm_status"]] += 1
    return fields


def _bury_fields(base: dict, run_id: str, cluster: int, mirror: int,
                 banker: int, hand_before: list[str], bury_cards: list[str],
                 raw: dict, *, capture_served_budget: bool = False) -> dict:
    # The served bbw chooser records its belief-world draw on the bot record.
    # Preserve those optional fields at the trajectory boundary so the
    # self-play manifest can consume the producer's telemetry.
    belief_fields = ({
        key: raw[key]
        for key in ("bury_belief_worlds", "bury_belief_fallbacks",
                    "bury_belief_error", "bury_belief_ms", "bury_belief_error_stage",
                    "bury_belief_prep_ms", "bury_belief_prep_slow")
        if key in raw
    } if capture_served_budget else {})
    if raw.get("schema") == "cwv-bury-fallback-v1":
        if not capture_served_budget:
            raise TrajectoryError("partial bury fallback is not MC training evidence")
        if action_key(raw["action"]) != action_key(bury_cards):
            raise TrajectoryError("bury fallback played a different burial")
        return {
            **base,
            "source_ref": f"{run_id}:{cluster}:{mirror}:{banker}:bury",
            "decision_kind": "bury", "plays_prefix": [], "seat": banker,
            "ply": None, "trick": None, "role": "banker-team",
            "legal_actions": None, "legal_actions_complete": False,
            "legal_actions_count": bury_action_count(hand_before),
            "ballot": [list(bury_cards)],
            "allocation": {"kind": ALLOCATION_KIND, "weights": [1.0],
                            "counter": BURY_ALLOCATION_COUNTER,
                            "selection_worlds": [0], "report_worlds": [0],
                            "total_worlds": 0, "played_index": 0,
                            "raw_winner_index": None,
                            "report_candidate_index": None,
                            "reason": "serving_budget_fallback", "searched": False,
                            "work": None, "serving_decision": dict(raw)},
            "preference": preference_from_evidence([0.0], [math.inf], 0),
            "action_values": None,
            "action": list(bury_cards), "exploration": None,
        }
    if raw.get("schema") == "cwv-bury-policy-v1":
        from ..train.cwv_bury_policy import trajectory_bury_record
        raw = trajectory_bury_record(raw)
    cands = [list(c["cards"]) for c in raw["candidates"]]
    n_by = [int(n) for n in raw["n_by_candidate"]]
    k = len(cands)
    if len(n_by) != k or not 0 <= int(raw["played_index"]) < k:
        raise TrajectoryError("bury record is not aligned with its candidates")
    played = int(raw["played_index"])
    if action_key(cands[played]) != action_key(bury_cards):
        raise TrajectoryError("bury record played a different burial")
    total = sum(n_by)
    weights = [n / total for n in n_by] if total > 0 else _one_hot(k, played)
    means = [c.get("mean_banker_value") for c in raw["candidates"]]
    means_f = ([-math.inf] * k if any(m is None for m in means)
               else [float(m) for m in means])      # None = no world scored it
    work = raw.get("work")
    return {
        **base,
        "source_ref": f"{run_id}:{cluster}:{mirror}:{banker}:bury",
        "decision_kind": "bury",
        "plays_prefix": [],
        "seat": banker, "ply": None, "trick": None,
        "role": "banker-team",
        "legal_actions": None, "legal_actions_complete": False,
        "legal_actions_count": bury_action_count(hand_before),
        "ballot": cands,
        "allocation": {
            "kind": ALLOCATION_KIND,
            "weights": weights,
            "counter": BURY_ALLOCATION_COUNTER,
            "selection_worlds": n_by,
            "report_worlds": [0] * k,
            "total_worlds": total,
            "played_index": played,
            "raw_winner_index": raw.get("raw_winner_index"),
            "report_candidate_index": None,
            "reason": raw.get("reason"),
            "searched": int(raw.get("candidate_count", k)) > 1,
            "work": ({key: _finite(v) for key, v in work.items()}
                     if isinstance(work, dict) else None),
            **({"serving_decision": dict(belief_fields)}
               if belief_fields else {}),
        },
        "preference": preference_from_evidence(means_f, [math.inf] * k, played),
        "action_values": {
            "kind": ACTION_VALUES_KIND,
            "perspective": "acting-team",
            "means": [_finite(m) for m in means],
            "paired_se": None,
            "eligible_indices": None,
            "raw_winner_index": raw.get("raw_winner_index"),
            "report": None,
            **({"bury_search": raw["bury_search"]} if "bury_search" in raw else {}),
        },
        "action": list(bury_cards),
        "exploration": None,
    }


# ------------------------------------------------------------------- rounds

def play_trajectory_round(config: dict, cluster: int, seed: int, mirror: int, *, teacher_hooks=None
                          ) -> tuple[list[dict], dict]:
    """One self-play round on deal ``seed``; returns (records, stats).

    Drives the round exactly as ``shengji.ai.env.play_round`` does (deal with
    declarations, the final declare pass, finalize, bury, play), so that at
    ``explore_rate == 0`` the four bots make production's decisions.  The
    round itself is the cluster's ``round_mix_draw``: a fresh game's first
    round through ``Game.start_round`` under ``first`` (today's bytes), or
    the drawn rank/banker through ``start_round_at`` under ``sampled``.
    """
    run_id = config["run_id"]
    started = time.perf_counter()
    bot_seeds = mirror_seat_seeds(seed, mirror)
    bots = [make_trajectory_bot(config, seed=s,
                                explore_rng=random.Random(explore_seed(seed, mirror, seat)))
            for seat, s in enumerate(bot_seeds)]
    declare_teacher = config.get("declare_teacher")
    teacher_rows = []
    teacher_seconds = 0.0
    if declare_teacher:
        if teacher_hooks is None:
            raise TrajectoryError("declare teacher configuration requires capture hooks")
        teacher_bots, capture_row = teacher_hooks
        teachers = teacher_bots(declare_teacher, bot_seeds)
    rank, drawn_banker = round_mix_draw(config["round_mix"], config["seed0"], cluster)
    game = Game(random.Random(seed))
    if config["round_mix"] == DEFAULT_ROUND_MIX:
        rnd = game.start_round()        # the path before --round-mix existed
    else:
        rnd = start_round_at(game, rank, drawn_banker)
    if (rnd.trump_rank, rnd.banker) != (rank, drawn_banker):
        raise TrajectoryError("the round does not play the cluster's drawn rank/banker")
    deck = list(rnd.deck)
    if deck != deck_from_seed(rnd.trump_rank, rnd.banker, seed):
        raise TrajectoryError("the deal is not reproducible from round_seed")
    declarations: list[dict] = []
    def declare(seat, final=False):
        nonlocal teacher_seconds
        cards = bots[seat].decide_declare(rnd, seat, final=final)
        if declare_teacher:
            started_label = time.perf_counter()
            label = capture_row(teachers[seat], rnd, seat, final, declare_teacher["model_sha"])
            if label is not None:
                teacher_rows.append(label)
            teacher_seconds += time.perf_counter() - started_label
        if cards:
            rnd.declare(seat, cards)
            declarations.append({"seat": seat, "cards": list(cards)})

    while rnd.phase == "deal":
        seat, _, _ = rnd.deal_next()
        declare(seat)
    for seat in range(4):
        declare(seat, final=True)
    rnd.finalize_declare()
    banker = rnd.banker
    assert banker is not None
    hand_before_bury = sorted(rnd.hands[banker])
    bury_cards = list(bots[banker].decide_bury(rnd, banker))
    bury_raw = getattr(bots[banker], "last_bury_record", None)
    rnd.bury(banker, bury_cards)
    setup = setup_from_round(rnd)
    setup["declarations"] = declarations
    twin = round_from_setup(deck, setup)
    if ([sorted(h) for h in twin.hands] != [sorted(h) for h in rnd.hands]
            or twin.turn != rnd.turn or twin.trump_suit != rnd.trump_suit
            or bool(twin.trump_is_nt) != bool(rnd.trump_is_nt)):
        raise TrajectoryError("setup does not round-trip through rebuild")
    base = {
        "source": SOURCE,
        "policy": config["policy"],
        "round_seed": seed,
        "deck": deck,
        "setup": setup,
        "authority": None,
        "hidden_hands": None,
    }
    stats: Counter = Counter()
    pending: list[dict] = []
    if bury_raw is not None:
        bury_record = _bury_fields(
            base, run_id, cluster, mirror, banker, hand_before_bury,
            bury_cards, bury_raw,
            capture_served_budget=bool(config.get("capture_served_budget")))
        pending.append(bury_record)
        stats["bury_records"] += 1
        if config.get("capture_served_budget") and bury_raw.get("schema") == "cwv-bury-fallback-v1":
            stats["bury_fallback"] += 1
            stats["bury_fallback_" + bury_raw["reason"]] += 1
        if config.get("capture_served_budget"):
            serving = bury_record.get("allocation", {}).get("serving_decision", {})
            stats["bury_belief_worlds"] += int(
                serving.get("bury_belief_worlds") is True)
            stats["bury_belief_fallbacks"] += int(
                serving.get("bury_belief_fallbacks") or 0)
    prefix: list[dict] = []
    while rnd.phase == "play":
        seat = rnd.turn
        assert seat is not None
        bot = bots[seat]
        action = list(bot.decide_play(rnd, seat))
        fields = _play_fields(base, run_id, cluster, mirror, rnd, seat, prefix,
                              action, bot, config["cap"], stats)
        prev_last = rnd.last_trick
        rnd.play(seat, action)
        played = actual_play_after(rnd, seat, prev_last)
        # every seat reads the public failed-throw notice after each committed
        # play, as ai.env.play_round and the server do (rcec's ledger needs it)
        observe_committed_play(rnd, bots)
        if action_key(played) != action_key(action):
            fields["engine_play"] = list(played)
            stats["failed_throws"] += 1
        pending.append(fields)
        prefix.append({"seat": seat, "cards": list(played)})
        stats["decisions"] += 1
    result = game.finish_round()
    records: list[dict] = []
    score_rows: list[dict] = []
    for fields in pending:
        outcome = outcome_for(result.attacker_points, banker=banker,
                              seat=fields["seat"], kitty_bonus=result.kitty_points)
        if (outcome["winner_team"] != result.winner_team
                or outcome["level_change"] != result.level_change):
            raise TrajectoryError("outcome differs from the engine's result")
        fields["outcome"] = outcome
        scores = fields.pop("_full_legal_scores", None)
        record = finalize_record(fields)
        records.append(record)
        if config.get("capture_full_legal_scores") and fields["decision_kind"] == "play":
            score_rows.append({"source_ref": record["source_ref"],
                               "record_sha256": record["record_sha256"],
                               "scores": scores})
    stats["rounds"] = 1
    stats["plays"] = len(prefix)
    stats["records"] = len(records)
    for bot in bots:
        stats["explore_opportunities"] += bot.explore_opportunities
        stats["short_searches"] += bot.short_search_decisions
        stats["zero_world"] += bot.zero_world_decisions
        stats["search_calls"] += bot.search_calls
        stats["rollouts"] += bot.rollouts
    work = production_counters(bots)
    if bury_raw is not None and bury_raw.get("schema") == "cwv-bury-policy-v1":
        # Helpers deliberately leave the play bot's counters untouched. Save
        # their work separately rather than reporting bury computation as free.
        work.update({"bury_mc_rollouts": bury_raw["mc_rollouts"],
                     "bury_model_positions": bury_raw["model_positions"],
                     "bury_candidates": len(bury_raw["candidates"]),
                     "bury_model_worlds": bury_raw["model_worlds"],
                     "bury_selection_worlds": bury_raw["selection_worlds"]})
    timing = {
        "wall_secs": round(time.perf_counter() - started, 4),
        "search_secs": round(float(work.pop("search_secs", 0.0)), 4),
    }
    if bury_raw is not None and bury_raw.get("schema") == "cwv-bury-policy-v1":
        timing["bury_wall_secs"] = float(bury_raw["elapsed_seconds"])
    result_stats = {"counts": dict(stats), "work": work, "timing": timing,
                     "cluster": cluster, "mirror": mirror, "seed": seed,
                     "trump_rank": rnd.trump_rank, "banker": banker,
                     "attacker_points": int(result.attacker_points)}
    if declare_teacher:
        result_stats["declare_teacher"] = {"rows": teacher_rows, "seconds": teacher_seconds}
    if config.get("capture_full_legal_scores"):
        result_stats["full_legal_scores"] = score_rows
    return records, result_stats


def _record_order(record: dict) -> tuple[int, int]:
    return (int(record["seat"]), -1 if record["ply"] is None else int(record["ply"]))


def _fault_injection(cluster: int) -> None:
    raw = os.environ.get(FAIL_CLUSTERS_ENV, "")
    if raw and str(cluster) in {p.strip() for p in raw.split(",") if p.strip()}:
        raise TrajectoryError(f"injected failure for cluster {cluster} "
                              f"({FAIL_CLUSTERS_ENV})")


def play_trajectory_cluster(config: dict, cluster: int, seed: int, *, teacher_hooks=None
                            ) -> tuple[list[dict], list[dict]]:
    """Both mirrors of one deal cluster: records in ``(mirror, seat, ply)``
    order (a bury record first within its seat) and per-round stats."""
    _fault_injection(cluster)
    records: list[dict] = []
    stats: list[dict] = []
    for mirror in (0, 1):
        recs, st = play_trajectory_round(config, cluster, seed, mirror, teacher_hooks=teacher_hooks)
        records.extend(sorted(recs, key=_record_order))
        stats.append(st)
    return records, stats


#: every ``ClusterResult`` alive in this process (weak references): the
#: retention witness reads it from the progress callback
LIVE_RESULTS: weakref.WeakSet = weakref.WeakSet()


class ClusterResult:
    """One cluster's records, per-round stats and task timing, as the task
    hands them back.  Instances register weakly in ``LIVE_RESULTS`` -- on
    construction in the worker, on unpickling in the parent -- so a test
    can witness that the parent drops each result once its shard is
    published (#208: the parent used to retain every published cluster)."""

    __slots__ = ("records", "stats", "timing", "__weakref__")

    def __init__(self, records: list[dict], stats: list[dict], timing: dict):
        self.records = records
        self.stats = stats
        self.timing = timing
        LIVE_RESULTS.add(self)

    def __getstate__(self):
        return (self.records, self.stats, self.timing)

    def __setstate__(self, state):
        self.records, self.stats, self.timing = state
        LIVE_RESULTS.add(self)


def _cluster_task(args, mirror: int | None = None, teacher_hooks=None) -> ClusterResult:
    """The unit of work, timed by itself: ``timing.wall_secs`` is this
    cluster's OWN duration, whichever process runs it and whenever it was
    scheduled; ``started_at`` / ``finished_at`` are wall-clock stamps."""
    config, cluster, seed = args
    require_all_native("trajectory worker")
    started_at = time.time()
    started = time.perf_counter()
    if mirror is None:
        records, stats = play_trajectory_cluster(config, cluster, seed, teacher_hooks=teacher_hooks)
    else:
        _fault_injection(cluster)
        records, round_stats = play_trajectory_round(config, cluster, seed, mirror, teacher_hooks=teacher_hooks)
        records.sort(key=_record_order)
        stats = [round_stats]
    timing = {"started_at": round(started_at, 3),
              "finished_at": round(time.time(), 3),
              "wall_secs": round(time.perf_counter() - started, 4)}
    return ClusterResult(records, stats, timing)


# ------------------------------------------------------------------- shards

def shard_paths(out_dir: Path, cluster: int) -> tuple[Path, Path]:
    name = f"cluster-{cluster:06d}"
    return out_dir / "shards" / f"{name}.jsonl", out_dir / "shards" / f"{name}.json"


def _atomic_write_text(path: Path, text: str, mode: int = 0o644) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def publish_shard(out_dir: Path, config: dict, cluster: int, seed: int,
                  records: list[dict], stats: list[dict]) -> dict:
    """Write the cluster's shard + sidecar atomically (temp name, then
    ``os.replace``), read-only once published.  Returns the sidecar.

    A ``sampled`` sidecar names the round the cluster played (``round_mix``,
    the drawn ``trump_rank`` / ``banker``, the resolved banker per round);
    a ``first`` sidecar stays byte-identical to one written before the
    option existed."""
    rank, drawn_banker = round_mix_draw(config["round_mix"], config["seed0"], cluster)
    if any(st["trump_rank"] != rank for st in stats) or (
            drawn_banker is not None and any(st["banker"] != drawn_banker for st in stats)):
        raise TrajectoryError(f"cluster {cluster} played a round other than its draw")
    jsonl, side = shard_paths(out_dir, cluster)
    jsonl.parent.mkdir(parents=True, exist_ok=True)
    tmp = jsonl.with_name(jsonl.name + ".tmp")
    n, digest = write_jsonl(tmp, records)
    os.chmod(tmp, 0o444)
    os.replace(tmp, jsonl)
    counts: Counter = Counter()
    work: Counter = Counter()
    for st in stats:
        counts.update(st["counts"])
        work.update(st["work"])
    sidecar = {
        "schema": SHARD_SCHEMA,
        "record_schema": SCHEMA,
        "source": SOURCE,
        "run_id": config["run_id"],
        "cluster": int(cluster),
        "seed": int(seed),
        "path": f"shards/{jsonl.name}",
        "records": n,
        "sha256": digest,
        "bytes": jsonl.stat().st_size,
        "counts": {k: int(counts[k]) for k in sorted(counts)},
        "work": {k: int(work[k]) for k in sorted(work)},
        "rounds": [{"mirror": st["mirror"], "seed": st["seed"],
                    "decisions": st["counts"].get("decisions", 0),
                    "attacker_points": st["attacker_points"]} for st in stats],
    }
    if config.get("declare_teacher"):
        sidecar["declare_teacher"] = {
            "model_sha": config["declare_teacher"]["model_sha"],
            "rounds": [{"mirror": st["mirror"], "seed": st["seed"], **st["declare_teacher"]}
                       for st in stats],
        }
    if config["round_mix"] != DEFAULT_ROUND_MIX:
        sidecar["round_mix"] = config["round_mix"]
        sidecar["trump_rank"] = rank
        sidecar["banker"] = drawn_banker
        for entry, st in zip(sidecar["rounds"], stats):
            entry["banker"] = st["banker"]
    if config.get("capture_full_legal_scores"):
        from .shortlist_scores import publish_scores
        sidecar["full_legal_scores"] = publish_scores(
            out_dir, cluster, records,
            [row for st in stats for row in st["full_legal_scores"]])
    _atomic_write_text(side, json.dumps(sidecar, indent=1, sort_keys=True) + "\n",
                       mode=0o444)
    return sidecar


def verify_shard(out_dir: Path, config: dict, cluster: int, seed: int
                 ) -> tuple[dict | None, str]:
    """The sidecar when the published shard verifies (identity, sha256, byte
    size, record count, and the round the cluster played), else ``(None,
    reason)``.

    The round is re-derived from (config, cluster) -- ``round_mix_draw`` --
    and checked against the sidecar (a ``sampled`` one names it) and against
    EVERY record's stored ``setup.trump_rank`` / ``setup.banker``: a drawn
    banker verbatim, a first round's as the engine resolves it (the declarer,
    seat 0 when nobody declared).  A shard played at another round never
    verifies, so ``--resume`` regenerates it."""
    jsonl, side = shard_paths(out_dir, cluster)
    if not jsonl.is_file() or not side.is_file():
        return None, "missing"
    try:
        sidecar = json.loads(side.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, "sidecar unreadable"
    if (not isinstance(sidecar, dict) or sidecar.get("schema") != SHARD_SCHEMA
            or sidecar.get("run_id") != config["run_id"]
            or sidecar.get("cluster") != cluster or sidecar.get("seed") != seed
            or sidecar.get("path") != f"shards/{jsonl.name}"):
        return None, "sidecar identity"
    round_mix = config.get("round_mix", DEFAULT_ROUND_MIX)
    rank, banker = round_mix_draw(round_mix, config["seed0"], cluster)
    if sidecar.get("round_mix", DEFAULT_ROUND_MIX) != round_mix:
        return None, "round mix"
    if round_mix != DEFAULT_ROUND_MIX and (
            sidecar.get("trump_rank") != rank
            or "banker" not in sidecar or sidecar["banker"] != banker):
        return None, "round mix"
    teacher = config.get("declare_teacher")
    if teacher:
        labels = sidecar.get("declare_teacher")
        if (not isinstance(labels, dict) or labels.get("model_sha") != teacher["model_sha"]
                or not isinstance(labels.get("rounds"), list)
                or any(not isinstance(row, dict) or not isinstance(row.get("rows"), list)
                       for row in labels["rounds"])
                or [(row.get("mirror"), row.get("seed")) for row in labels["rounds"]]
                != [(0, seed), (1, seed)]):
            return None, "declare teacher coverage"
    elif "declare_teacher" in sidecar:
        return None, "unexpected declare teacher labels"
    if jsonl.stat().st_size != sidecar.get("bytes"):
        return None, "byte size"
    if sha256_file(jsonl) != sidecar.get("sha256"):
        return None, "sha256"
    n = 0
    with jsonl.open("rb") as fh:
        for line in fh:
            n += 1
            try:
                setup = json.loads(line)["setup"]
                stored_rank, stored_banker = setup["trump_rank"], setup["banker"]
                declaration = setup["declaration"]
            except (ValueError, KeyError, TypeError):
                return None, "record unreadable"
            if stored_rank != rank:
                return None, "trump rank"
            if banker is None:
                expected = declaration["seat"] if declaration else 0
            else:
                expected = banker
            if stored_banker != expected:
                return None, "banker"
    if n != sidecar.get("records"):
        return None, "record count"
    if config.get("capture_full_legal_scores"):
        from .shortlist_scores import verify_scores
        reason = verify_scores(out_dir, cluster, sidecar.get("full_legal_scores"), jsonl)
        if reason is not None:
            return None, reason
    elif "full_legal_scores" in sidecar:
        return None, "unexpected full-legal scores"
    return sidecar, "ok"


def run_clusters(config: dict, *, rounds: int, seed0: int, out_dir: Path,
                 workers: int = 1, resume: bool = False, split_tail_mirrors: bool = False,
                 progress: Callable[[dict], None] | None = None, teacher_hooks=None
                 ) -> tuple[dict[int, dict], list[tuple[int, str]], dict]:
    """Play the clusters that need playing and publish each shard as soon as
    it finishes.  Returns (sidecars by cluster, failures, receipt)."""
    if rounds < 2 or rounds % 2:
        raise TrajectoryError("rounds must be an even number >= 2: every "
                              "deal cluster plays both mirrors")
    if workers < 1:
        raise TrajectoryError("workers must be >= 1")
    clusters = list(range(rounds // 2))
    sidecars: dict[int, dict] = {}
    failures: list[tuple[int, str]] = []
    reused: list[int] = []
    timing: dict[int, dict] = {}
    done = 0
    total_decisions = 0

    def note(cluster: int, sidecar: dict, was_reused: bool) -> None:
        nonlocal done, total_decisions
        done += 1
        decisions = int(sidecar["counts"].get("decisions", 0))
        total_decisions += decisions
        if progress:
            progress({"cluster": cluster, "done": done, "total": len(clusters),
                      "decisions": decisions, "total_decisions": total_decisions,
                      "reused": was_reused})

    todo: list[int] = []
    for c in clusters:
        if resume:
            sidecar, _why = verify_shard(out_dir, config, c, seed0 + c)
            if sidecar is not None:
                sidecars[c] = sidecar
                reused.append(c)
                note(c, sidecar, True)
                continue
        todo.append(c)

    def publish(cluster: int, result: ClusterResult) -> None:
        sidecars[cluster] = publish_shard(out_dir, config, cluster, seed0 + cluster,
                                          result.records, result.stats)
        timing[cluster] = {
            **result.timing,        # the task's OWN duration and wall-clock stamps
            "round_wall_secs": [st["timing"]["wall_secs"] for st in result.stats],
            "search_secs": round(sum(st["timing"]["search_secs"]
                                     for st in result.stats), 4),
            **({"bury_wall_secs": sum(st["timing"].get("bury_wall_secs", 0.0)
                                      for st in result.stats)}
               if any("bury_wall_secs" in st["timing"] for st in result.stats) else {}),
        }
        note(cluster, sidecars[cluster], False)

    partials: dict[int, ClusterResult] = {}
    failed_clusters: set[int] = set()

    def consume(cluster: int, mirror: int | None, future) -> None:
        try:
            result = future.result()
        except Exception as exc:  # noqa: BLE001 - drain the pool and report once per cluster
            if cluster not in failed_clusters:
                failures.append((cluster, f"{type(exc).__name__}: {exc}"))
                failed_clusters.add(cluster)
            partials.pop(cluster, None)
            return
        if mirror is not None:
            if cluster in failed_clusters:
                return
            other = partials.pop(cluster, None)
            if other is None:
                partials[cluster] = result
                return
            first, second = (result, other) if mirror == 0 else (other, result)
            first.records.extend(second.records)
            first.stats.extend(second.stats)
            start = min(first.timing["started_at"], second.timing["started_at"])
            end = max(first.timing["finished_at"], second.timing["finished_at"])
            first.timing = {"started_at": start, "finished_at": end,
                            "wall_secs": round(end - start, 4),
                            "worker_wall_secs": round(first.timing["wall_secs"]
                                                      + second.timing["wall_secs"], 4)}
            result = first
        publish(cluster, result)

    if workers == 1:
        for c in todo:
            try:
                result = _cluster_task((config, c, seed0 + c), teacher_hooks=teacher_hooks)
            except Exception as exc:  # noqa: BLE001 - reported, then re-raised as one
                failures.append((c, f"{type(exc).__name__}: {exc}"))
                continue
            publish(c, result)
            del result
    elif todo:
        ctx = multiprocessing.get_context("spawn")
        max_workers = min(workers, len(todo) * (2 if split_tail_mirrors else 1))
        window = INFLIGHT_PER_WORKER * max_workers
        split_at = max(0, len(todo) - workers) if split_tail_mirrors else len(todo)
        jobs = ((cluster, mirror) for i, cluster in enumerate(todo)
                for mirror in ((None,) if i < split_at else (0, 1)))
        # Future -> cluster for the clusters in flight only.  Each Future is
        # popped as it completes, so its result is reclaimed once published;
        # submitting everything up front and keeping the whole mapping
        # retained every published cluster's records until the pool closed
        # (#208: 12 GiB parent RSS, +2.8 MiB per cluster).
        in_flight: dict = {}
        with ProcessPoolExecutor(max_workers=max_workers, mp_context=ctx) as pool:
            def fill() -> None:
                while len(in_flight) < window:
                    job = next(jobs, None)
                    if job is None:
                        break
                    cluster, mirror = job
                    future = pool.submit(_cluster_task, (config, cluster, seed0 + cluster), mirror, teacher_hooks)
                    in_flight[future] = job

            fill()
            while in_flight:
                finished, _ = wait(list(in_flight), return_when=FIRST_COMPLETED)
                completed = sorted(finished, key=in_flight.__getitem__)
                del finished
                while completed:
                    future = completed.pop(0)
                    cluster, mirror = in_flight.pop(future)
                    consume(cluster, mirror, future)
                    del future                   # the last reference to the result
                fill()
    failures.sort()
    receipt = {
        "requested": len(clusters),
        "reused": reused,
        "generated": sorted(c for c in todo if c in sidecars),
        "failed": [[c, why] for c, why in failures],
        "timing": {str(c): timing[c] for c in sorted(timing)},
    }
    return sidecars, failures, receipt


def merge_shards(out_dir: Path, sidecars: dict[int, dict]) -> dict:
    """Stream the shards in cluster order into ``trajectory.jsonl``."""
    path = out_dir / "trajectory.jsonl"
    tmp = path.with_name(path.name + ".tmp")
    digest = hashlib.sha256()
    n = size = 0
    with tmp.open("wb") as dst:
        for c in sorted(sidecars):
            with (out_dir / sidecars[c]["path"]).open("rb") as src:
                for line in src:
                    dst.write(line)
                    digest.update(line)
                    n += 1
                    size += len(line)
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)
    return {"path": path.name, "sha256": digest.hexdigest(), "bytes": size,
            "records": n}


# ----------------------------------------------------------------- identity

def _git(args, cwd) -> str | None:
    try:
        return subprocess.run(["git", *args], cwd=cwd, check=True,
                              capture_output=True, text=True).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None


def _digest(path: Path) -> str | None:
    if not path.exists():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def _source_tree_digest(root: Path) -> str:
    """Content-bind every Python source that can participate in generation.

    Resume must not mix shards produced before and after a change in a
    transitive engine, policy, rebuild, schema, or serialization dependency.
    Relative-path and byte-length framing makes the digest unambiguous while
    allowing documentation-only commits at a different Git SHA.
    """
    digest = hashlib.sha256()
    paths = sorted(root.rglob("*.py"),
                   key=lambda path: path.relative_to(root).as_posix())
    for path in paths:
        relative = path.relative_to(root).as_posix().encode("utf-8")
        payload = path.read_bytes()
        digest.update(len(relative).to_bytes(4, "big"))
        digest.update(relative)
        digest.update(len(payload).to_bytes(8, "big"))
        digest.update(payload)
    return digest.hexdigest()


#: environment inputs that change generation: the import-time sampling
#: switches of ``ai/mcbot.py`` (they change world sampling), the engine
#: backend and the void constraint.  ``identity()["env"]`` records each as
#: given (null when unset) AND as the value the code resolved; ``--resume``
#: compares both, so a store generated under one setting never continues
#: under another (Codex review of #218, blocker 2).
ENV_IDENTITY_KEYS = ("SHENGJI_WEIGHTED_SPLITS", "SHENGJI_UNIFORM_DEAL",
                     "SHENGJI_PHYSICAL_FILLS", "SHENGJI_FAST", "SHENGJI_REQUIRE_VOIDS")
CODE_IDENTITY_KEYS = ("source_tree_sha256", "fast_module_sha256_16", "ballot",
                      "fast_engine", "require_voids", "env")


def _fast_engine_active() -> bool:
    """Observe activation without importing an unused optional extension."""
    from ..engine import combos
    fast = sys.modules.get("shengji.engine.fast")
    return bool(fast is not None and fast.HAVE_FAST
                and combos.decompose is fast.decompose)


def _fast_module_path() -> str | None:
    """Fingerprint a discoverable native file without executing it in pure mode."""
    import importlib.util
    native = sys.modules.get("shengji.engine._fast")
    if native is not None:
        return getattr(native, "__file__", None)
    spec = importlib.util.find_spec("shengji.engine._fast")
    return spec.origin if spec is not None and spec.has_location else None


def environment_identity() -> dict:
    """The behaviour-changing environment inputs, raw and resolved.

    The mcbot switches are read once, when the module is imported, so the
    resolved values are the module's constants, not a fresh look at
    ``os.environ``."""
    from ..ai import mcbot
    return {
        "raw": {name: os.environ.get(name) for name in ENV_IDENTITY_KEYS},
        "resolved": {
            "weighted_splits": bool(mcbot.WEIGHTED_SPLITS),
            "uniform_deal": bool(mcbot.UNIFORM_DEAL),
            "physical_fills": bool(mcbot.PHYSICAL_FILLS),
            "fast_engine": _fast_engine_active(),
            "require_voids": bool(os.environ.get("SHENGJI_REQUIRE_VOIDS")),
        },
    }


def _env_drift(old: dict | None, new: dict) -> list[str]:
    """The raw variables and resolved switches that differ between a stored
    environment identity and the current one; every name when the store
    predates the binding and recorded no environment at all."""
    if not old:
        return sorted(new.get("raw") or {}) + sorted(new.get("resolved") or {})
    names: list[str] = []
    for part in ("raw", "resolved"):
        before, after = old.get(part) or {}, new.get(part) or {}
        names.extend(sorted(n for n in set(before) | set(after)
                            if before.get(n) != after.get(n)))
    return names


def identity(config: dict) -> dict:
    from ..engine.ballot import mc_ballot
    repo = SERVER.parent
    probe = make_trajectory_bot(config, seed=0, explore_rng=random.Random(0))
    fast_path = _fast_module_path()
    return {
        "git_sha": _git(["rev-parse", "HEAD"], repo),
        "git_dirty": bool(_git(["status", "--porcelain", "--untracked-files=no"],
                               repo)),
        "source_tree_sha256": _source_tree_digest(SERVER / "shengji"),
        "fast_module_sha256_16": (_digest(Path(fast_path)) if fast_path else None),
        "trajectory_module_sha256_16": _digest(Path(__file__)),
        "mcbot_sha256_16": _digest(SERVER / "shengji" / "ai" / "mcbot.py"),
        "registry_sha256_16": _digest(SERVER / "shengji" / "ai" / "registry.py"),
        "legal_sha256_16": _digest(SERVER / "shengji" / "harvest" / "legal.py"),
        "fast_engine": _fast_engine_active(),
        "require_voids": bool(os.environ.get("SHENGJI_REQUIRE_VOIDS")),
        "env": environment_identity(),
        "ballot": str(mc_ballot(probe)),
        # the round mix is a run knob (config.round_mix, part of run_id when
        # not ``first``): stamped here for the reader, not a code-identity key
        "round_mix": config["round_mix"],
        "python": sys.version.split()[0],
    }


# ------------------------------------------------------------------- driver

def build_run_manifest(config: dict, ident: dict, *, rounds: int,
                       sidecars: dict[int, dict], merged: dict | None,
                       out_dir: Path, seed_window: dict | None = None) -> dict:
    counts: Counter = Counter()
    work: Counter = Counter()
    shards = []
    for c in sorted(sidecars):
        side = sidecars[c]
        counts.update(side["counts"])
        work.update(side["work"])
        _jsonl, side_path = shard_paths(out_dir, c)
        shards.append({
            "cluster": c, "seed": side["seed"], "path": side["path"],
            "sha256": side["sha256"], "bytes": side["bytes"],
            "records": side["records"],
            "sidecar": f"shards/{side_path.name}",
            "sidecar_sha256": sha256_file(side_path),
        })
        if config.get("capture_full_legal_scores"):
            shards[-1]["full_legal_scores"] = side["full_legal_scores"]
    for key in COUNT_KEYS:
        counts.setdefault(key, 0)
    if config.get("capture_served_budget"):
        for key in ("play_fallback", "play_fallback_budget", "play_fallback_search-error",
                    "bury_fallback", "bury_fallback_budget", "bury_fallback_search-error",
                    "bury_belief_worlds", "bury_belief_fallbacks"):
            counts.setdefault(key, 0)
    return {
        "schema": MANIFEST_SCHEMA,
        "record_schema": SCHEMA,
        "source": SOURCE,
        "run_id": config["run_id"],
        "config": config,
        "seed0": config["seed0"],
        "rounds": int(rounds),
        "clusters": len(shards),
        "shards": shards,
        "counts": {k: int(counts[k]) for k in sorted(counts)},
        "work_realized": {k: int(work[k]) for k in sorted(work)},
        "merged": merged,
        "identity": ident,
        # the registered deal window and the windows it deliberately overlaps
        # (only with --allow-seed-overlap; see shengji/seeds.py)
        "seed_window": seed_window,
        "seeds": {"deal": "seed0 + cluster; Game(random.Random(seed))",
                  "seats": "seed + (0, 500000, 1000000, 1500000) as a1, a2, "
                           "b1, b2; mirror 0 seats [a1, b1, a2, b2], mirror 1 "
                           "[b1, a1, b2, a2]",
                  "explore": f"random.Random(_child_seed((seed, mirror, seat), "
                             f"{EXPLORE_STREAM!r}))",
                  "round_mix": f"{config['round_mix']}: "
                               + ROUND_MIX_SEEDS[config["round_mix"]]},
        "notes": [
            "allocation (kind search-work) = the fixed-design work split "
            "(selection worlds per candidate + report-fold worlds credited to "
            "both finalists), NOT a preference; do not use as a policy target",
            "preference.softmax_i = exp((m_i - max m) / tau) normalized, tau = "
            "max(median(finite paired SEs of candidates 1..K-1), 1e-6), with the "
            "report-fold gap pooled into the challenger by world count; "
            "preference.final = one-hot on the played action",
            "exploration draws are uniform over the FULL legal enumeration "
            "(reservoir sampling); legal_actions is the bounded listing, the "
            "exhaustive set is re-derivable from deck + setup + plays_prefix",
            "shard records ordered by (mirror, seat, ply); a bury record "
            "precedes its seat's plays; shards listed in cluster order",
            "bury records only when the policy's bury path exposes "
            "last_bury_record (MC_BURY); the default policy emits none",
        ],
    }


def _rss_bytes(value: int) -> int:
    return int(value) if sys.platform == "darwin" else int(value) * 1024


def runtime_receipt(*, argv, workers: int, resume: bool, merge: bool,
                    wall_secs: float, receipt: dict) -> dict:
    return {
        "schema": RUNTIME_SCHEMA,
        "argv": list(argv) if argv is not None else None,
        "host": platform.node(),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "logical_cpus": os.cpu_count(),
        "workers": int(workers),
        "resume": bool(resume),
        "merge": bool(merge),
        "wall_secs": round(wall_secs, 3),
        "clusters": {k: receipt[k] for k in ("requested", "reused", "generated", "failed")},
        "per_cluster": receipt["timing"],
        "peak_rss_bytes": {
            "self": _rss_bytes(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss),
            "children_max": _rss_bytes(
                resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss),
        },
        "require_voids": bool(os.environ.get("SHENGJI_REQUIRE_VOIDS")),
        # generation is ~99% search, so the engine that ran it is the run's
        # cost story. manifest.json already carries it as a code-identity
        # key; it is repeated here, and printed, because the identity block
        # is not what anyone reads while a 16-hour run is in flight.
        "fast_engine": bool(environment_identity()["resolved"]["fast_engine"]),
        "started": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def _open_run(out_dir: Path, config: dict, ident: dict, *, resume: bool) -> bool:
    """Pin or check the run identity in ``out_dir/run.json``.  Returns True
    when an existing run is being resumed."""
    run_path = out_dir / "run.json"
    if run_path.exists():
        existing = json.loads(run_path.read_text(encoding="utf-8"))
        if not resume:
            raise TrajectoryError(
                f"{out_dir} already holds run {existing.get('run_id')}; pass "
                "--resume to continue it or choose a fresh directory")
        old_config = existing.get("config") or {}
        old_knobs = dict(old_config.get("knobs") or {})
        if old_knobs != dict(config["knobs"]):
            raise TrajectoryError(
                f"resume refused: {out_dir} holds run {existing.get('run_id')} "
                f"with class-knob overrides {old_knobs} but {dict(config['knobs'])} "
                "were requested; shards of different data policies never mix")
        old_widen = sorted(old_config.get("widen") or [])
        if old_widen != sorted(config["widen"]):
            raise TrajectoryError(
                f"resume refused: {out_dir} holds run {existing.get('run_id')} "
                f"widened by {old_widen} but {sorted(config['widen'])} was "
                "requested; shards of different ballots never mix")
        old_mix = old_config.get("round_mix") or DEFAULT_ROUND_MIX
        if old_mix != config["round_mix"]:
            raise TrajectoryError(
                f"resume refused: {out_dir} holds run {existing.get('run_id')} "
                f"with round mix {old_mix!r} but {config['round_mix']!r} was "
                "requested; shards of different round mixes never mix")
        if existing.get("run_id") != config["run_id"]:
            raise TrajectoryError(
                f"resume refused: {out_dir} holds run {existing.get('run_id')} "
                f"but the requested policy/seed/knobs/work give {config['run_id']}")
        old = existing.get("identity") or {}
        drift = [k for k in CODE_IDENTITY_KEYS if old.get(k) != ident.get(k)]
        if drift:
            detail = ""
            if "env" in drift:
                detail = ("; the sampling environment differs: "
                          + ", ".join(_env_drift(old.get("env"), ident["env"])))
            raise TrajectoryError(
                "resume refused: the generator/engine code identity differs "
                f"from the run's ({', '.join(drift)}){detail}; shards would not "
                "be byte-comparable")
        return True
    if (out_dir / "shards").exists():
        raise TrajectoryError(f"{out_dir}/shards exists without run.json; "
                              "choose a fresh directory")
    out_dir.mkdir(parents=True, exist_ok=True)
    _atomic_write_text(run_path, json.dumps(
        {"schema": RUN_SCHEMA, "run_id": config["run_id"], "config": config,
         "identity": ident}, indent=2, sort_keys=True) + "\n")
    return False


def generate(*, rounds: int, seed0: int, out_dir: str | os.PathLike,
             workers: int = 1, policy: str = DEFAULT_POLICY, split_tail_mirrors: bool = False,
             explore_rate: float = DEFAULT_EXPLORE_RATE,
             explore_k: int = DEFAULT_EXPLORE_K,
             select_worlds: int | None = None, report_worlds: int | None = None,
             cap: int | None = DEFAULT_CAP, merge: bool = False,
             resume: bool = False, knobs=None, widen=None,
             round_mix: str = DEFAULT_ROUND_MIX,
             capture_full_legal_scores: bool = False,
             capture_served_budget: bool = False,
             declare_teacher=None, teacher_hooks=None,
             progress: Callable[[dict], None] | None = None,
             argv: list[str] | None = None,
             allow_seed_overlap: bool = False,
             seed_windows: str | os.PathLike | None = None) -> dict:
    """Generate the shard store in ``out_dir`` (+ ``trajectory.jsonl`` with
    ``merge``); returns the manifest.  Raises ``TrajectoryError`` when any
    cluster failed (published shards are kept for ``--resume``).
    ``knobs`` / ``widen`` are the ``--knob`` / ``--widen`` lists;
    ``round_mix`` is ``--round-mix``.

    Before anything is dealt the deal window ``[seed0, seed0 + rounds/2)``
    is checked against the seed-window registry (``shengji.seeds``): an
    overlap with ANY registered window refuses (Run B re-dealt 7,999 of Run
    A's 8,000 deals this way) unless ``allow_seed_overlap``, in which case
    the manifest's ``seed_window.conflicts`` records what was overlapped.
    The run registers its window (name = run_id) on start; ``--resume``
    accepts its own already-registered window.  ``seed_windows`` names the
    registry file (default: ``$SHENGJI_SEED_WINDOWS`` or the committed
    ``runs/seed_windows.json``); ``runtime.json`` records which was used."""
    os.environ.setdefault("SHENGJI_REQUIRE_VOIDS", "1")
    if rounds < 2 or rounds % 2:
        raise TrajectoryError("rounds must be an even number >= 2: every "
                              "deal cluster plays both mirrors")
    if workers < 1:
        raise TrajectoryError("workers must be >= 1")
    config = build_config(policy=policy, seed0=seed0, explore_rate=explore_rate,
                          explore_k=explore_k, select_worlds=select_worlds,
                          report_worlds=report_worlds, cap=cap, knobs=knobs,
                          widen=widen, round_mix=round_mix,
                          capture_full_legal_scores=capture_full_legal_scores,
                          capture_served_budget=capture_served_budget)
    if (declare_teacher is None) != (teacher_hooks is None):
        raise TrajectoryError("declare teacher configuration and capture hooks must be supplied together")
    if declare_teacher is not None:
        config["declare_teacher"] = declare_teacher
        config["run_id"] = run_id_for(config)
    out = Path(out_dir)
    ident = identity(config)
    clusters = rounds // 2
    registry = seeds.registry_path(seed_windows)
    try:
        # refuse BEFORE any generation: a fresh run before run.json is even
        # written; a --resume after _open_run has validated the run identity
        # (its refusals name the run, the knobs, the round mix)
        def disjoint():
            seeds.require_disjoint(seeds.load(registry), seed0, clusters,
                                   exclude_name=config["run_id"] if resume else None,
                                   what=f"trajectory run {config['run_id']}",
                                   allow=allow_seed_overlap)
        if not resume:
            disjoint()
        resumed = _open_run(out, config, ident, resume=resume)
        if resume:
            disjoint()
        seed_window = seeds.check_and_register(
            name=config["run_id"], purpose="trajectory", seed0=seed0, clusters=clusters,
            refuse=(), allow_overlap=allow_seed_overlap, resume=resume, path=registry,
            note=f"trajectory {config['policy']} rounds={rounds} out={out.resolve()}",
            what=f"trajectory run {config['run_id']}")
    except seeds.SeedWindowError as exc:
        raise TrajectoryError(str(exc)) from exc
    # the registry's location and whether this invocation resumed are the
    # invocation's, not the run's: they go to runtime.json, and manifest.json
    # (deterministic) keeps the window and its recorded conflicts
    seed_window_runtime = {"registry": seed_window.pop("registry"),
                           "resumed": seed_window.pop("resumed")}
    started = time.perf_counter()
    sidecars, failures, receipt = run_clusters(
        config, rounds=rounds, seed0=seed0, out_dir=out, workers=workers,
        resume=resumed, progress=progress, split_tail_mirrors=split_tail_mirrors, teacher_hooks=teacher_hooks)
    runtime = runtime_receipt(argv=argv, workers=workers, resume=resumed,
                              merge=merge, wall_secs=time.perf_counter() - started,
                              receipt=receipt)
    if split_tail_mirrors:
        runtime["split_tail_mirrors"] = True
    runtime["seed_window"] = seed_window_runtime
    _atomic_write_text(out / "runtime.json",
                       json.dumps(runtime, indent=2, sort_keys=True) + "\n")
    if failures:
        raise TrajectoryError(
            f"{len(failures)} of {rounds // 2} cluster(s) failed: "
            + "; ".join(f"cluster {c}: {why}" for c, why in failures)
            + f". {len(sidecars)} shard(s) are published and verified in "
            f"{out / 'shards'}; rerun with --resume to complete the run")
    merged = merge_shards(out, sidecars) if merge else None
    manifest = build_run_manifest(config, ident, rounds=rounds, sidecars=sidecars,
                                  merged=merged, out_dir=out, seed_window=seed_window)
    _atomic_write_text(out / "manifest.json",
                       json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return manifest


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="trajectory", description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--rounds", type=int, required=True,
                        help="total rounds (even): rounds/2 clusters x 2 mirrors")
    parser.add_argument("--seed", type=int, required=True,
                        help="seed0; cluster c deals from seed0 + c")
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--split-tail-mirrors", action="store_true",
                        help="schedule the final worker wave as independent mirror rounds")
    parser.add_argument("--out", required=True, type=Path,
                        help="output directory (shard store)")
    parser.add_argument("--policy", default=DEFAULT_POLICY,
                        help=f"registry policy for all four seats (default {DEFAULT_POLICY})")
    parser.add_argument("--explore-rate", type=float, default=DEFAULT_EXPLORE_RATE,
                        help="per-decision probability of widening the ballot "
                             f"(default {DEFAULT_EXPLORE_RATE}; 0 = production)")
    parser.add_argument("--explore-k", type=int, default=DEFAULT_EXPLORE_K,
                        help=f"legal actions added per exploring decision (default {DEFAULT_EXPLORE_K})")
    parser.add_argument("--select-worlds", type=int, default=None,
                        help="override N selection worlds (reduced work; stamped as effective)")
    parser.add_argument("--report-worlds", type=int, default=None,
                        help="override R report worlds (reduced work; LCB needs >= 30)")
    parser.add_argument("--cap", type=int, default=DEFAULT_CAP,
                        help=f"max legal actions listed per record (default {DEFAULT_CAP}; 0 = unbounded)")
    parser.add_argument("--knob", action="append", default=[], metavar="NAME=VALUE",
                        help="override one candidate-generator class knob of the "
                             "policy's class for the DATA policy (repeatable; one of "
                             f"{', '.join(KNOB_WHITELIST)}; caps >= 1); "
                             "production_ballot stays the unmodified class's list; "
                             "every other name refuses (search work goes through "
                             "--select-worlds/--report-worlds)")
    parser.add_argument("--widen", action="append", default=[], metavar="VARIANT",
                        help="append a ballot_capture candidate-set variant to every "
                             f"search ballot (repeatable; one of {', '.join(WIDEN_VARIANTS)})")
    parser.add_argument("--round-mix", choices=ROUND_MIXES, default=DEFAULT_ROUND_MIX,
                        help="the round each cluster plays: 'first' = a fresh game's "
                             "first round (trump rank 2, banker by declaration; the "
                             "default, byte-identical to before this option); 'sampled' "
                             f"= per cluster a trump rank uniform over the {len(RANKS)} "
                             f"ranks and a banker (none with probability {FIRST_ROUND_SHARE}, "
                             "else a uniform seat) from a stream seeded by (seed0, "
                             "cluster); both mirrors share it")
    parser.add_argument("--merge", action="store_true",
                        help="also write trajectory.jsonl (shards concatenated in cluster order)")
    parser.add_argument("--capture-full-legal-scores", action="store_true",
                        help="retain every learned shortlist model mean in compressed "
                             "per-cluster sidecars; no additional search or model evaluations")
    parser.add_argument("--capture-served-budget", action="store_true",
                        help="explicitly capture the exact pv-search serving recipe; "
                             "timeouts are retained as actual-action point masses")
    parser.add_argument("--resume", action="store_true",
                        help="continue a run in --out with the same run_id: verified "
                             "shards are kept, missing/invalid ones regenerated")
    parser.add_argument("--allow-seed-overlap", action="store_true",
                        help="deal a window that overlaps a registered seed window "
                             f"({seeds.DEFAULT_REGISTRY.name}; refused by default -- Run B "
                             "re-dealt 7,999 of Run A's deals); the overlapped windows are "
                             "recorded in manifest.json seed_window.conflicts")
    return parser


def main(argv: list[str] | None = None, *, declare_teacher=None, teacher_hooks=None) -> int:
    os.environ.setdefault("SHENGJI_REQUIRE_VOIDS", "1")
    args = build_parser().parse_args(argv)
    require_all_native("trajectory")
    cap = None if args.cap == 0 else args.cap

    def progress(event: dict) -> None:
        state = "reused" if event["reused"] else "done"
        print(f"  cluster {event['cluster']} {state} ({event['done']}/{event['total']}): "
              f"decisions={event['decisions']} total={event['total_decisions']}",
              flush=True)

    # before anything is dealt, and flushed: a 16-hour run must not have to
    # finish before it says which engine it is spending those hours in
    _engine_on = environment_identity()["resolved"]["fast_engine"]
    print(f"{SOURCE}: fast_engine={'on' if _engine_on else 'OFF'} "
          f"workers={args.workers} rounds={args.rounds}", flush=True)

    try:
        manifest = generate(
            rounds=args.rounds, seed0=args.seed, out_dir=args.out,
            workers=args.workers, policy=args.policy, split_tail_mirrors=args.split_tail_mirrors,
            explore_rate=args.explore_rate, explore_k=args.explore_k,
            select_worlds=args.select_worlds, report_worlds=args.report_worlds,
            cap=cap, merge=args.merge, resume=args.resume, knobs=args.knob,
            widen=args.widen, round_mix=args.round_mix, progress=progress,
            capture_full_legal_scores=args.capture_full_legal_scores,
            capture_served_budget=args.capture_served_budget,
            declare_teacher=declare_teacher, teacher_hooks=teacher_hooks,
            argv=sys.argv if argv is None else ["trajectory", *argv],
            allow_seed_overlap=args.allow_seed_overlap)
    except TrajectoryError as exc:
        print(f"REFUSING: {exc}", file=sys.stderr)
        return 2
    counts = manifest["counts"]
    runtime = json.loads((Path(args.out) / "runtime.json").read_text(encoding="utf-8"))
    wall = runtime["wall_secs"]
    rss = runtime["peak_rss_bytes"]
    print(f"{SOURCE}: run_id={manifest['run_id']} clusters={manifest['clusters']} "
          f"round_mix={manifest['config']['round_mix']} "
          f"rounds={counts['rounds']} decisions={counts['decisions']} "
          f"bury_records={counts['bury_records']} searched={counts['searched']} "
          f"explored={counts['explore_fired']} added={counts['explore_added']} "
          f"widened={counts['widen_decisions']} widen_added={counts['widen_added']} "
          f"short={counts['short_searches']} wall={wall}s "
          f"decisions/s={round(counts['decisions'] / wall, 3) if wall else None} "
          f"peak_rss_mb=self:{rss['self'] / 1e6:.1f},children:{rss['children_max'] / 1e6:.1f} "
          f"fast_engine={'on' if runtime.get('fast_engine') else 'OFF'}",
          flush=True)
    for shard in manifest["shards"]:
        print(f"  {shard['path']}: records={shard['records']} sha256={shard['sha256']}",
              flush=True)
    if manifest["merged"]:
        m = manifest["merged"]
        print(f"  {m['path']}: records={m['records']} sha256={m['sha256']} bytes={m['bytes']}",
              flush=True)
    print(f"manifest -> {Path(args.out) / 'manifest.json'}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
