"""The ladder's ratings: a team Bradley-Terry fit over every rated round.

**The model.** For one round, the banker team's expected score is
``1 / (1 + 10 ** (-(R_banker - R_attackers + b) / 400))``, where a team's
strength is the mean of its two seats' ratings and ``b`` is the banker's
edge: one value for a banker who won the deal by declaring, one for a preset
banker, both fitted over all rounds. The banker team's actual score is the
human ladder's ``round_score``: graded by levels, ``TAKEOVER_WIN_SCORE`` for
a takeover. A bot seated twice at a table counts in both seats.

**The fit** is one penalized maximum-likelihood batch over every round, so
the result does not depend on the order games were played. Standard and R56
are pinned at the human scale's anchors (1000 and 1059), which fixes the
gauge. Every other bot carries ``PRIOR_GAMES`` virtual drawn rounds against
1000, and each banker edge a Gaussian prior around the human ladder's
value, so a bot that won or lost everything still has a finite rating and
the Hessian is always invertible. Newton's method with step halving runs
for at most ``MAX_ITERATIONS``, and a fit that does not converge is never
saved.

**The luck of the cards** (``_without_luck``) is taken out of the scores once
House R56 has replayed enough of the rounds (``replays``). A second fit then
scores each round less what its cards brought House R56 beyond the usual,
times the share of that luck the ladder's own results show. The luck averages
zero for either kind of banker, so ratings keep their meaning and only their
errors shrink.

**The standard errors** (``_errors``) have two parts. The noise of the games
is scaled by the dispersion they show (``_dispersion``): the Hessian alone
assumes each round is won or lost, but a graded score varies about a third as
much. The dispersion pools every game's residual for one side, so rounds of
one game may be correlated. It is one number for the ladder, because a bot's
own residuals say little until it has many games. The other part is the pull
of the virtual rounds against 1000: a bot may be ``PRIOR_SD`` from there, and
so may the whole field, which matters while few games seat an anchor.

**What counts** is what the table marked: only rounds of ``finished`` games
stored with ``rated`` (``LadderStore.rated_rounds``). A game with a house
fallback, a voided game or one that never finished adds nothing. A forfeit
ends the sample before its round for every seat.

**Provisional:** a bot with fewer than ``PROVISIONAL_ROUNDS`` rated rounds or
fewer than ``PROVISIONAL_PARTNERS`` distinct partners is listed without a
rank. The pinned anchors never are.

**Rank** follows the rating alone, so a bot never passes a higher-rated one
just by playing more. ``PROVISIONAL_ROUNDS`` is what keeps a few lucky games
from taking a place: by then the 95% range is about ±30.

The same rounds always give the same ratings: the store returns them in
game and round order, bots are indexed in sorted order, and nothing is
random.
"""
from __future__ import annotations

import json
import logging
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

import numpy as np
import numpy.typing as npt

from ..api.ratings import (ADVANCED_BOT_RATING, BANKER_ADVANTAGE_DECLARED, BANKER_ADVANTAGE_PRESET,
                           STANDARD_BOT_RATING, round_score)
from . import versus
from .moderation import StaleFit
from .replays import Replay, saved
from .store import Bot, FitRow, LadderStore, RatingRow, RoundRow

log = logging.getLogger(__name__)

ANCHORS: Mapping[str, float] = {"h_standard": STANDARD_BOT_RATING, "h_r56": ADVANCED_BOT_RATING}
BENCHMARK = "h_r56"      # the bot the web pages compare every other one with
PRIOR_MEAN = STANDARD_BOT_RATING
PRIOR_GAMES = 2.0
BANKER_PRIOR = (BANKER_ADVANTAGE_DECLARED, BANKER_ADVANTAGE_PRESET)
BANKER_PRIOR_SD = 50.0
PROVISIONAL_ROUNDS = 300
PROVISIONAL_PARTNERS = 2
MAX_ITERATIONS = 100
MAX_HALVINGS = 40
TOLERANCE = 1e-6
# a refit runs this often, or sooner once this many games have finished
FIT_EVERY_S = 3600.0
FIT_AFTER_GAMES = 5
KEEP_FITS = 48
Z95 = 1.96
# the dispersion of graded rounds between bots, measured on 352,404 engine
# rounds, and the information (about 20 games) a young ladder starts it with
DISPERSION_PRIOR = 0.10
DISPERSION_WEIGHT = 100.0
# how far from PRIOR_MEAN one bot, and the field as a whole, may truly be
PRIOR_SD = 100.0
# replays count once they cover this share of the rounds, so one error scale
# fits every round, and this many rounds of each kind of banker
REPLAY_COVERAGE = 0.9
REPLAY_ROUNDS = 100
_C = math.log(10.0) / 400.0
# a round's terms: at most four seats and one banker edge
_TERMS = 5

type Array = npt.NDArray[np.float64]
type Rounds = Sequence[tuple[Sequence[str], RoundRow]]
type Replays = Mapping[tuple[str, int], Replay]


@dataclass(frozen=True)
class Fit:
    ratings: list[RatingRow]
    banker: tuple[float, float]
    iterations: int
    converged: bool
    n_rounds: int
    dispersion: float
    # replayed rounds the scores were corrected with; 0 when too few
    replayed: int = 0


@dataclass(frozen=True)
class _Design:
    """The rounds as a sparse linear model: round ``r``'s rating gap is
    ``const[r] + sum(coef[r] * theta[idx[r]])``; column ``n_free + 2`` is a
    zero padding slot."""
    idx: npt.NDArray[np.int64]
    coef: Array
    const: Array
    score: Array
    n_free: int


def _design(rounds: Rounds, col: Mapping[str, int], anchors: Mapping[str, float]) -> _Design:
    n = len(col)
    idx = np.full((len(rounds), _TERMS), n + 2, dtype=np.int64)
    coef = np.zeros((len(rounds), _TERMS))
    const = np.zeros(len(rounds))
    score = np.zeros(len(rounds))
    for r, (seats, row) in enumerate(rounds):
        team = row.banker % 2
        terms = {n + (0 if row.banker_declared else 1): 1.0}
        for s, bot in enumerate(seats):
            sign = 0.5 if s % 2 == team else -0.5
            if bot in anchors:
                const[r] += sign * anchors[bot]
            else:
                terms[col[bot]] = terms.get(col[bot], 0.0) + sign
        for k, (j, c) in enumerate(sorted(terms.items())):
            idx[r, k], coef[r, k] = j, c
        score[r] = round_score(row.winner_team == team, row.level_change)
    return _Design(idx, coef, const, score, n)


def _sigmoid(x: Array) -> Array:
    return 0.5 * (1.0 + np.tanh(0.5 * x))


class _Objective:
    """The penalized negative log-likelihood, its gradient and Hessian."""

    def __init__(self, design: _Design) -> None:
        self.d = design
        self.size = design.n_free + 2
        self.prior = np.array(BANKER_PRIOR)
        self.lam = 1.0 / BANKER_PRIOR_SD**2

    def _x(self, theta: Array) -> tuple[Array, Array]:
        padded = np.append(theta, 0.0)
        rounds = _C * (self.d.const + (self.d.coef * padded[self.d.idx]).sum(axis=1))
        bots = _C * (theta[:self.d.n_free] - PRIOR_MEAN)
        return rounds, bots

    def loss(self, theta: Array) -> float:
        x, xb = self._x(theta)
        edge = theta[self.d.n_free:] - self.prior
        return float((np.logaddexp(0.0, x) - self.d.score * x).sum()
                     + PRIOR_GAMES * (np.logaddexp(0.0, xb) - 0.5 * xb).sum() + 0.5 * self.lam * (edge @ edge))

    def derivatives(self, theta: Array) -> tuple[Array, Array]:
        x, xb = self._x(theta)
        p, pb = _sigmoid(x), _sigmoid(xb)
        n, width = self.d.n_free, self.size + 1
        flat_idx = self.d.idx.ravel()
        # with no rounds bincount answers integers
        grad = np.bincount(flat_idx, (self.d.coef * (_C * (p - self.d.score))[:, None]).ravel(),
                           minlength=width).astype(np.float64)
        curve = _C * _C * p * (1.0 - p)
        hess = np.zeros(width * width)
        for a in range(_TERMS):
            for b in range(_TERMS):
                hess += np.bincount(self.d.idx[:, a] * width + self.d.idx[:, b],
                                    curve * self.d.coef[:, a] * self.d.coef[:, b], minlength=width * width)
        grad, hess = grad[:self.size], hess.reshape(width, width)[:self.size, :self.size]
        grad[:n] += PRIOR_GAMES * _C * (pb - 0.5)
        grad[n:] += self.lam * (theta[n:] - self.prior)
        hess[np.arange(n), np.arange(n)] += PRIOR_GAMES * _C * _C * pb * (1.0 - pb)
        hess[np.arange(n, self.size), np.arange(n, self.size)] += self.lam
        return grad, hess


def _newton(obj: _Objective, theta: Array) -> tuple[Array, Array, int, bool]:
    """The minimum from ``theta``, the Hessian there, the iterations used,
    and whether it converged: a full Newton step under ``TOLERANCE``. A line
    search that finds no lower loss within ``MAX_HALVINGS`` ends the fit
    unconverged; a higher loss is never accepted."""
    loss = obj.loss(theta)
    for it in range(1, MAX_ITERATIONS + 1):
        grad, hess = obj.derivatives(theta)
        step = np.linalg.solve(hess, grad)
        if float(np.abs(step).max(initial=0.0)) < TOLERANCE:
            return theta, hess, it, True
        t = 1.0
        for _ in range(MAX_HALVINGS):
            trial = theta - t * step
            trial_loss = obj.loss(trial)
            if trial_loss <= loss:
                theta, loss = trial, trial_loss
                break
            t *= 0.5
        else:
            return theta, hess, it, False
    return theta, obj.derivatives(theta)[1], MAX_ITERATIONS, False


def _dispersion(rounds: Rounds, obj: _Objective, theta: Array, *, inverse: Array) -> float:
    """How far game results scatter around the fit, relative to won-or-lost
    rounds. Each game gives one residual, the sum over its rounds of what
    team 0 scored beyond the fit, against the variance the fit left it."""
    if not rounds:
        return DISPERSION_PRIOR
    d, p = obj.d, _sigmoid(obj._x(theta)[0])
    var = p * (1.0 - p)
    side = np.array([1.0 if row.banker % 2 == 0 else -1.0 for _, row in rounds])
    ids: dict[str, int] = {}
    game = np.array([ids.setdefault(row.game_id, len(ids)) for _, row in rounds])
    residual = np.bincount(game, side * (d.score - p), minlength=len(ids))
    # what the fitted parameters already absorbed of each game
    pull = np.zeros((len(ids), obj.size + 1))
    for k in range(_TERMS):
        np.add.at(pull, (game, d.idx[:, k]), _C * side * var * d.coef[:, k])
    pull = pull[:, :obj.size]
    left = np.bincount(game, var, minlength=len(ids)) - ((pull @ inverse) * pull).sum(axis=1)
    return float((DISPERSION_PRIOR * DISPERSION_WEIGHT + residual @ residual) / (DISPERSION_WEIGHT + left.sum()))


def _centre(rounds: Rounds, luck: Array, *, found: npt.NDArray[np.bool_]) -> None:
    """Replay scores as the luck beyond the usual for their kind of banker, in
    place; a kind with too few replays has none, and leaves ``found``."""
    declared = np.array([row.banker_declared for _, row in rounds], dtype=bool)
    for kind in (found & declared, found & ~declared):
        if kind.sum() < REPLAY_ROUNDS:
            found &= ~kind
        else:
            luck[kind] -= luck[kind].mean()
    luck[~found] = 0.0


def _without_luck(rounds: Rounds, obj: _Objective, theta: Array, *, replays: Replays) -> tuple[Array, int]:
    """The banker teams' scores less the luck of their cards, and how many
    rounds have a replay; the scores as they were when too few do."""
    score = obj.d.score
    luck, found = np.zeros(len(rounds)), np.zeros(len(rounds), dtype=bool)
    for i, (_seats, row) in enumerate(rounds):
        again = replays.get((row.game_id, row.round_no))
        if again is not None:
            # a first round's replay may give the deal to another seat
            luck[i], found[i] = round_score(again.winner_team == row.banker % 2, again.level_change), True
    if found.sum() < REPLAY_COVERAGE * len(rounds):
        return score, 0
    _centre(rounds, luck, found=found)
    if not luck.any():
        return score, 0
    share = float(luck @ (score - _sigmoid(obj._x(theta)[0]))) / float(luck @ luck)
    return score - share * luck, int(found.sum())


def _solve(rounds: Rounds, obj: _Objective, start: Array, *,
           replays: Replays) -> tuple[_Objective, tuple[Array, Array, int, bool], int]:
    """The fit, made again without the cards' luck when enough rounds have a
    replay: the objective solved, its solution and those rounds."""
    solution = _newton(obj, start)
    score, replayed = _without_luck(rounds, obj, solution[0], replays=replays)
    if not replayed or not solution[3]:
        return obj, solution, 0
    obj = _Objective(replace(obj.d, score=score))
    return obj, _newton(obj, solution[0]), replayed


def _errors(rounds: Rounds, obj: _Objective, theta: Array, *, hess: Array) -> tuple[Array, float]:
    """The standard error of every parameter, and the dispersion."""
    inverse = np.linalg.inv(hess)
    dispersion = _dispersion(rounds, obj, theta, inverse=inverse)
    n = obj.d.n_free
    pb = _sigmoid(obj._x(theta)[1])
    pull = PRIOR_GAMES * _C * _C * pb * (1.0 - pb)      # the information of each bot's virtual rounds
    prior = np.diag(np.append(pull, [obj.lam, obj.lam]))
    spread = np.diag(np.append((PRIOR_SD * pull)**2, [obj.lam, obj.lam]))
    spread[:n, :n] += PRIOR_SD**2 * np.outer(pull, pull)
    return np.sqrt(np.diag(inverse @ (dispersion * (hess - prior) + spread) @ inverse)), dispersion


def _exposure(rounds: Rounds) -> tuple[dict[str, int], dict[str, set[str]]]:
    played: dict[str, int] = {}
    partners: dict[str, set[str]] = {}
    for seats, _row in rounds:
        for bot in set(seats):
            played[bot] = played.get(bot, 0) + 1
        for s, bot in enumerate(seats):
            mate = seats[(s + 2) % 4]
            if mate != bot:
                partners.setdefault(bot, set()).add(mate)
    return played, partners


def _rows(rounds: Rounds, bots: Iterable[str], *, anchors: Mapping[str, float],
          fitted: Mapping[str, tuple[float, float]]) -> list[RatingRow]:
    played, partners = _exposure(rounds)
    rows = []
    for bot in sorted(bots):
        pinned = bot in anchors
        rating, se = (anchors[bot], 0.0) if pinned else fitted[bot]
        n_played, n_partners = played.get(bot, 0), len(partners.get(bot, ()))
        rows.append(RatingRow(bot_id=bot, rating=rating, se=se, rounds=n_played, partners=n_partners,
                              provisional=not pinned and (n_played < PROVISIONAL_ROUNDS
                                                          or n_partners < PROVISIONAL_PARTNERS)))
    return rows


def fit(rounds: Rounds, *, anchors: Mapping[str, float] = ANCHORS, include: Iterable[str] = (),
        replays: Replays = {}) -> Fit:  # noqa: B006 - never written
    """Ratings for every bot in ``rounds`` and in ``include``."""
    bots = set(include).union(*(seats for seats, _ in rounds))
    free = sorted(b for b in bots if b not in anchors)
    obj = _Objective(_design(rounds, {b: i for i, b in enumerate(free)}, anchors))
    start = np.concatenate([np.full(len(free), PRIOR_MEAN), np.array(BANKER_PRIOR)])
    obj, (theta, hess, iterations, converged), replayed = _solve(rounds, obj, start, replays=replays)
    se, dispersion = _errors(rounds, obj, theta, hess=hess)
    fitted = dict(zip(free, zip(theta.tolist(), se.tolist(), strict=True), strict=False))
    return Fit(_rows(rounds, bots, anchors=anchors, fitted=fitted), (float(theta[-2]), float(theta[-1])), iterations, converged,
               len(rounds), dispersion, replayed)


def refit(store: LadderStore) -> int | None:
    """Fit every rated round and save it as the newest fit. Returns its id,
    or None when no rated round or replay has arrived since the last fit,
    made under the same placement rule, or the fit did not converge; an unconverged fit is never saved, so the board
    keeps the last good one and the next period fits the same rounds again."""
    generation = store.moderation_generation()
    rounds = store.rated_rounds()
    last = store.latest_fit()
    if not rounds and last is None:
        return None
    replays = store.using(saved)
    if last is not None and len(rounds) == last.n_rounds:
        gauge = json.loads(last.gauge)
        if ("dispersion" in gauge and gauge.get("replays", 0) == len(replays)
                and gauge.get("placement") == [PROVISIONAL_ROUNDS, PROVISIONAL_PARTNERS]):
            return None
    result = fit(rounds, include=[b for b in ANCHORS if store.bot(b) is not None], replays=replays)
    if not result.converged:
        log.warning("ladder ratings fit did not converge rounds=%d iterations=%d", result.n_rounds, result.iterations)
        return None
    written = json.dumps({"dispersion": result.dispersion, "anchors": dict(ANCHORS), "prior_games": PRIOR_GAMES,
                          "placement": [PROVISIONAL_ROUNDS, PROVISIONAL_PARTNERS],
                          "banker": {"declared": result.banker[0], "preset": result.banker[1]},
                          "replays": len(replays), "replayed": result.replayed,
                          "iterations": result.iterations, "converged": result.converged}, sort_keys=True)
    try:
        return store.save_fit(n_rounds=result.n_rounds, gauge=written, rows=result.ratings, keep=KEEP_FITS,
                              generation=generation)
    except StaleFit:
        log.info("discarded ladder fit after moderation")
        return None


def _entry(rank: int | None, row: RatingRow | None, bot: Bot, *, exposure: tuple[int, int]) -> dict[str, Any]:
    """A board row; ``row`` None is a bot no fit has rated yet, listed with
    no rating. ``exposure`` is its rounds and partners so far."""
    if row is None:
        return {"rank": None, "id": bot.id, "name": bot.name, "rating": None, "se": None, "ci95": None,
                "rounds": exposure[0], "partners": exposure[1], "provisional": True, "house": bot.kind == "house",
                "pinned": False}
    return {"rank": rank, "id": bot.id, "name": bot.name, "rating": round(row.rating, 1), "se": round(row.se, 1),
            "ci95": [round(row.rating - Z95 * row.se, 1), round(row.rating + Z95 * row.se, 1)],
            "rounds": exposure[0], "partners": exposure[1], "provisional": row.provisional,
            "house": bot.kind == "house", "pinned": bot.id in ANCHORS}


type Listed = tuple[RatingRow | None, Bot, tuple[int, int]]


def _listed(store: LadderStore, latest: FitRow | None, house: frozenset[str]) -> list[Listed]:
    """Every active bot with a rating or a round, and the house bots in
    ``house``: its newest rating if a fit has one, its row, and its rounds
    and partners so far."""
    played = store.live_exposure()
    rows: list[Listed] = [(row, bot, played.get(bot.id, (0, 0)))
                          for row, bot in (store.fit_ratings(latest.id) if latest is not None else [])]
    for bot_id in {*house, *played} - {bot.id for _, bot, _ in rows}:
        new = store.bot(bot_id)
        if new is not None and (bot_id in played or new.kind == "house"):
            rows.append((_anchor(bot_id), new, played.get(bot_id, (0, 0))))
    return [entry for entry in rows if entry[1].status == "active"]


def _anchor(bot_id: str) -> RatingRow | None:
    """An anchor's pinned rating; None for any other bot."""
    if bot_id not in ANCHORS:
        return None
    return RatingRow(bot_id=bot_id, rating=ANCHORS[bot_id], se=0.0, rounds=0, partners=0, provisional=False)


def _order(entry: Listed) -> tuple[object, ...]:
    """Ranked bots by rating, then provisional ones, then unrated."""
    row, bot, _ = entry
    rating = 0.0 if row is None else row.rating
    return row is None or row.provisional, row is None, -rating, bot.name.lower(), bot.id


def _board(store: LadderStore, latest: FitRow | None, house: Iterable[str]) -> tuple[list[dict[str, Any]], list[Listed]]:
    """The board's entries, and the bots it leaves off: a house bot the
    server no longer seats, unless it is an anchor that has played, and one an
    operator hid."""
    seated, hidden = frozenset(house), store.hidden_bots()
    on: list[Listed] = []
    off: list[Listed] = []
    for entry in _listed(store, latest, seated):
        _, bot, (rounds, _) = entry
        listed = bot.kind != "house" or bot.id in seated or (bot.id in ANCHORS and rounds > 0)
        (on if listed and bot.id not in hidden else off).append(entry)
    on.sort(key=_order)
    ranked = sum(1 for row, _, _ in on if row is not None and not row.provisional)
    return [_entry(i + 1 if i < ranked else None, r, b, exposure=e) for i, (r, b, e) in enumerate(on)], off


def _with_results(store: LadderStore, bots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Board entries with each bot's games and rounds won and last finished game."""
    results = store.results()
    return [bot | (results.get(bot["id"]) or versus.UNPLAYED) for bot in bots]


def newest(store: LadderStore) -> dict[str, float]:
    """Each bot's rating in the newest fit."""
    fitted = store.latest_fit()
    return {row.bot_id: round(row.rating, 1) for row, _ in store.fit_ratings(fitted.id)} if fitted is not None else {}


def leaderboard(store: LadderStore, house: Iterable[str] = ()) -> dict[str, Any]:
    """The newest fit as the public board: ranked bots by rating, then
    the provisional ones unranked. A bot no fit includes yet is listed as
    provisional with no rating once it has finished a round. The house bots
    in ``house`` (the ones the server seats) are listed even before that, an
    anchor at its pinned rating, ranked. An anchor that has played stays when
    it is no longer seated; other house bots and hidden bots are left off,
    though the fit still counts them. ``rounds`` counts eligible rounds,
    including running games. Placement counts finished games. Ratings
    and ranks move with a fit. Names and numbers only; a bot's tags and keys
    never leave the store."""
    latest = store.latest_fit()
    bots = _with_results(store, _board(store, latest, house)[0])
    if latest is None:
        return {"bots": bots, "fit": None}
    gauge = json.loads(latest.gauge)
    return {"bots": bots,
            "fit": {"at": latest.at, "rounds": latest.n_rounds, "anchors": gauge["anchors"],
                    "banker": {k: round(v, 1) for k, v in gauge["banker"].items()}}}


def standing(store: LadderStore, bot_id: str, house: Iterable[str] = ()) -> dict[str, Any] | None:
    """The bot's board entry, or the same numbers without a rank when the
    board leaves it off; None before its first round."""
    bots, off = _board(store, store.latest_fit(), house)
    entry = next((b for b in bots if b["id"] == bot_id), None)
    entry = entry or next((_entry(None, r, b, exposure=e) for r, b, e in off if b.id == bot_id), None)
    return _with_results(store, [entry])[0] if entry is not None else None
