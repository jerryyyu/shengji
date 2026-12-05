"""One frozen RT5 trunk pass and a small option head for a declaration ballot."""
from __future__ import annotations

from dataclasses import dataclass, fields
import math
from types import SimpleNamespace

import numpy as np

from shengji.ai.belief_numpy import decision_inputs
from shengji.engine.cards import Ordering, SUITS, card_suit, is_joker
from shengji.rl.encode import CARD_INDEX
from shengji.train.value_declare import PASS, candidate_outcomes

from .distill_teacher import actor_view

SCALE_SCHEDULE_EPOCHS = {"pilot": 60, "shard": 8}
SCALE_SHARD_ORDER_SEED = 0


class _PublicRound(SimpleNamespace):
    def is_attacker(self, seat):
        return self.banker is not None and seat % 2 != self.banker % 2


def _trunk_input(view):
    seat = view["seat"]
    show = view["declaration"]
    card = show["cards"][0] if show else None
    suit = card_suit(card) if card else None
    hands = [(None,) * count for count in view["hand_sizes"]]
    hands[seat] = view["hand"]
    rnd = _PublicRound(hands=hands, banker=view["banker"], declaration=show,
                       trump_rank=view["trump_rank"], trump_suit=suit,
                       trump_is_nt=bool(card and is_joker(card)),
                       ordering=Ordering(suit, view["trump_rank"]), buried=(),
                       trick=None, history=(), attacker_points=0)
    return decision_inputs(rnd, seat)


def ballot_features(trunk, view, candidates):
    """Per-candidate features from one actor-visible trunk call and public options."""
    q, g = trunk.first_lead_card_states([_trunk_input(view)])
    q, g = q[0], g[0]
    seat = view["seat"]
    held = [CARD_INDEX[card] for card in view["hand"]]
    zeros = np.zeros_like(q[0])
    own = q[held].mean(axis=0) if held else zeros
    common = np.concatenate((g, own, q.mean(axis=0), [view["final"]],
                             [(seat + i) % 4 in view["passed"] for i in range(4)]))
    bank = np.eye(4, dtype=np.float32)
    trump = np.eye(6, dtype=np.float32)
    rows = []
    for candidate in candidates:
        cards = candidate["cards"]
        indices = [] if cards == PASS else [CARD_INDEX[card] for card in cards.split()]
        rows.append(np.concatenate((
            common, q[indices].mean(axis=0) if indices else zeros, [len(indices), not indices],
            bank[(candidate["banker"] - seat) % 4],
            trump[(*SUITS, "NT", "flip").index(candidate["trump"])],
        )))
    return np.asarray(rows, dtype=np.float32)


@dataclass(frozen=True)
class DeclareHead:
    model_sha: str
    center: np.ndarray
    scale: np.ndarray
    hidden_weight: np.ndarray
    hidden_bias: np.ndarray
    output_weight: np.ndarray
    output_bias: np.ndarray
    second_weight: np.ndarray | None = None
    second_bias: np.ndarray | None = None

    def __post_init__(self):
        if (self.second_weight is None) != (self.second_bias is None):
            raise ValueError("incomplete second declaration head layer")
        for field in fields(self):
            if field.name != "model_sha" and getattr(self, field.name) is not None:
                value = np.array(getattr(self, field.name), dtype=np.float32, copy=True)
                value.setflags(write=False)
                object.__setattr__(self, field.name, value)

        first_width = self.hidden_bias.size
        last_width = first_width
        if self.second_weight is not None:
            last_width = self.second_bias.size
            if (self.second_bias.ndim != 1 or not last_width
                    or self.second_weight.shape != (last_width, first_width)):
                raise ValueError("invalid second declaration head dimensions")
        if (self.center.ndim != 1 or self.scale.shape != self.center.shape
                or self.hidden_bias.ndim != 1 or not first_width
                or self.hidden_weight.shape != (self.hidden_bias.size, self.center.size)
                or self.output_weight.shape != (2, last_width) or self.output_bias.shape != (2,)
                or not all(np.isfinite(getattr(self, field.name)).all()
                           for field in fields(self) if field.name != "model_sha" and getattr(self, field.name) is not None)
                or not (self.scale > 0).all()):
            raise ValueError("invalid distilled head dimensions or weights")

    def __deepcopy__(self, memo):
        return self

    def to_payload(self):
        return dict(model_sha=self.model_sha, **{
            field.name: getattr(self, field.name).tolist()
            for field in fields(self) if field.name != "model_sha" and getattr(self, field.name) is not None
        })

    @classmethod
    def from_payload(cls, payload):
        if ("second_weight" in payload) != ("second_bias" in payload):
            raise ValueError("incomplete second declaration head layer")
        return cls(model_sha=payload["model_sha"], **{
            field.name: np.asarray(payload[field.name], dtype=np.float32)
            for field in fields(cls) if field.name != "model_sha" and field.name in payload
        })

    def predict(self, features):
        hidden = np.maximum(0, ((features - self.center) / self.scale)
                            @ self.hidden_weight.T + self.hidden_bias)
        if self.second_weight is not None:
            hidden = np.maximum(0, hidden @ self.second_weight.T + self.second_bias)
        result = hidden @ self.output_weight.T + self.output_bias
        if not np.isfinite(result).all():
            raise ValueError("distilled declaration produced a nonfinite score")
        return result

    def decide(self, bot, rnd, seat, final=False):
        """Score an admitted live snapshot without world sampling."""
        heuristic, admitted = bot.declare_gate(rnd, seat, final)
        if not admitted:
            return heuristic
        return self.score_admitted(bot, rnd, seat, final, heuristic)[0]

    def score_admitted(self, bot, rnd, seat, final, heuristic, *, feature_encoder=None):
        trunk = bot.unified_value_model
        if trunk.package_sha256 != self.model_sha:
            raise ValueError("distilled declaration head requires its pinned trunk")
        outcomes = candidate_outcomes(rnd, seat, rnd.declare_options(seat), heuristic)
        ballot = [dict(banker=banker, trump=trump, cards=" ".join(cards) if cards else PASS)
                  for (banker, trump), cards in outcomes]
        encode = ballot_features if feature_encoder is None else feature_encoder
        scores = self.predict(encode(trunk, actor_view(rnd, seat, final), ballot))
        return outcomes[int(np.argmax(scores[:, 0]))][1], len(ballot)


def _positive_regret(option_values, chosen):
    reference = option_values.gather(1, chosen[:, None])
    return (reference - option_values).clamp_min(0)


def encode_ballots(trunk, rows, *, feature_encoder=None):
    """Encode ordered candidate features and their W64 choice and value targets."""
    rows = list(rows)
    if not rows:
        raise ValueError("fitting needs teacher examples")
    if any(not row["candidates"] or len(row["values"]) != len(row["candidates"]) for row in rows):
        raise ValueError("invalid candidate-aligned W64 targets")
    encode = ballot_features if feature_encoder is None else feature_encoder
    batches = [encode(trunk, row["actor"], row["candidates"]) for row in rows]
    inputs = np.concatenate(batches)
    lengths = [len(batch) for batch in batches]
    chosen = [[candidate["cards"] for candidate in row["candidates"]].index(row["choice"])
              for row in rows]
    values = np.array([value for row in rows for value in row["values"]], dtype=np.float32)
    if not np.isfinite(inputs).all() or len(values) != len(inputs) or not np.isfinite(values).all():
        raise ValueError("invalid candidate-aligned W64 targets")
    return inputs, np.asarray(lengths), np.asarray(chosen), values


def new_head(features, width, second_layer, seed):
    import torch
    from torch import nn

    with torch.random.fork_rng(devices=[]):
        torch.manual_seed(seed)
        hidden_layers = [nn.Linear(features, width), nn.ReLU()]
        if second_layer:
            hidden_layers.extend((nn.Linear(width, width), nn.ReLU()))
        net = nn.Sequential(*hidden_layers, nn.Linear(width, 2))
    return net


def export_head(trunk, net, center, scale, second_layer):
    params = [p.detach().numpy().copy() for p in net.parameters()]
    first = params[:2]
    second = params[2:4] if second_layer else ()
    return DeclareHead(trunk.package_sha256, center, scale, *first, *params[-2:], *second)


def fit_head(trunk, rows, *, epochs=60, width=32, seed=0, second_layer=False, regret_scale=None):
    """Fit an option logit and W64 value on shared, frozen actor features."""
    import torch
    from torch.nn import functional as F

    if regret_scale is not None and (not math.isfinite(regret_scale) or regret_scale <= 0):
        raise ValueError("regret scale must be finite and positive")
    if epochs <= 0:
        raise ValueError("fitting needs positive epochs")
    inputs, lengths, chosen, values = encode_ballots(trunk, rows)
    values = torch.from_numpy(values)
    center, scale = inputs.mean(axis=0), np.maximum(inputs.std(axis=0), 1e-3)
    x = torch.from_numpy((inputs - center) / scale)
    net = new_head(x.shape[1], width, second_layer, seed)
    # Pad indices for variable-width classification. Masking keeps padded options out of the loss.
    options = torch.arange(max(lengths))[None, :]
    valid = options < torch.tensor(lengths)[:, None]
    offsets = torch.tensor([0, *np.cumsum(lengths[:-1])])[:, None]
    option_indices = (offsets + options).masked_fill(~valid, 0)
    target_choice = torch.tensor(chosen)
    regret_costs = None
    if regret_scale is not None:
        regret_costs = _positive_regret(values[option_indices], target_choice).masked_fill(~valid, 0)
        regret_costs = regret_costs / regret_scale
    optimizer = torch.optim.AdamW(net.parameters(), lr=0.003)
    for _ in range(epochs):
        optimizer.zero_grad()
        predictions = net(x)
        logits = predictions[option_indices, 0].masked_fill(~valid, -torch.inf)
        loss = F.cross_entropy(logits, target_choice) + F.mse_loss(predictions[:, 1], values)
        if regret_costs is not None:
            loss = loss + (logits.softmax(dim=1) * regret_costs).sum(dim=1).mean()
        loss.backward()
        optimizer.step()
    return export_head(trunk, net, center, scale, second_layer)
