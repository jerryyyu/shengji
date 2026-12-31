"""Differentiable declaration ballots for joint unified-trunk training."""

from __future__ import annotations

from contextlib import nullcontext
import math
from typing import TYPE_CHECKING

import numpy as np

from . import recipe_upgrades as ru
from .declare_features import _trunk_input, ballot_layout


if TYPE_CHECKING:
    import torch


def card_states(trunk, inputs):
    """Batch the null-history card queries used by the declaration runtime."""
    import torch

    if any(len(inp["tok_int"]) for inp in inputs):
        raise ValueError("declaration features cannot have play history")
    device = trunk.card_id.device

    def tensor(field):
        return torch.as_tensor(np.stack([inp[field] for inp in inputs]),
                               dtype=trunk.card_id.dtype, device=device)

    g = trunk.x_mlp(tensor("X"))
    q = (trunk.card_id[None] + trunk.card_feat(tensor("card_feat"))
         + trunk.row_card(torch.cat((tensor("row_card"), tensor("M")), dim=-1))
         + trunk.x_to_q(g)[:, None])
    for kv, attention, ff in zip(trunk.kv, trunk.xattn, trunk.ff, strict=True):
        # A single visible token has attention weight one for every query.
        value = kv(trunk.null_kv).chunk(2, dim=-1)[1]
        q = q + attention.o(value)
        q = q + ff(q)
    if hasattr(trunk, "self_attn"):
        x = trunk.self_ln(q)
        q = q + trunk.self_attn(x, x, x, need_weights=False)[0]
        q = q + trunk.self_ff(q)
    return q, g


def ballot_features(trunk, rows):
    """Compute actor and candidate features without detaching trunk activations."""
    import torch

    q, g = card_states(trunk, [_trunk_input(row["actor"]) for row in rows])
    batches = []
    for cards, context, row in zip(q, g, rows, strict=True):
        held, flags, options, metadata = ballot_layout(row["actor"], row["candidates"])
        zero = cards.new_zeros(cards.shape[-1])
        own = cards[held].mean(dim=0) if held else zero
        common = torch.cat((context, own, cards.mean(dim=0), cards.new_tensor(flags)))
        selected = torch.stack([cards[indices].mean(dim=0) if indices else zero for indices in options])
        batches.append(torch.cat((common.expand(len(options), -1), selected, cards.new_tensor(metadata)), dim=-1))
    return batches


def auxiliary_loss_terms(trunk, head, rows, *, detach_trunk=False, regret_weight: float = 0.0):
    """Match the frozen comparator's choice CE and candidate-value MSE, with optional regret penalty."""
    import torch
    from torch.nn import functional as F
    from torch.nn.utils.rnn import pad_sequence

    with torch.no_grad() if detach_trunk else nullcontext():
        features = ballot_features(trunk, rows)
    predictions = head(torch.cat(features)).split([len(batch) for batch in features])
    choices = [[option["cards"] for option in row["candidates"]].index(row["choice"]) for row in rows]
    logits = pad_sequence([prediction[:, 0] for prediction in predictions], batch_first=True,
                          padding_value=-float("inf"))
    choice_idx = torch.tensor(choices, device=logits.device)
    choice_loss = F.cross_entropy(logits, choice_idx)
    values = torch.cat([prediction[:, 1] for prediction in predictions])
    targets = values.new_tensor([value for row in rows for value in row["values"]])
    if targets.shape != values.shape or not torch.isfinite(targets).all():
        raise ValueError("invalid candidate-aligned W64 targets")
    if regret_weight > 0.0:
        choice_loss = choice_loss + float(regret_weight) * ru.declare_regret_penalty(logits, rows, choice_idx)
    return choice_loss, F.mse_loss(values, targets), len(targets)


def auxiliary_loss(trunk, head, rows):
    ce, mse, _ = auxiliary_loss_terms(trunk, head, rows)
    return ce + mse


def declare_loss_vector(ce, mse, ballots, candidates):
    import torch

    return torch.stack((ce.detach() * ballots, mse.detach() * candidates,
                        ce.new_tensor(ballots), mse.new_tensor(candidates)))


def declare_loss_summary(sums):
    ce, mse, ballots, candidates = sums
    return dict(declare_choice_ce=ce / max(ballots, 1), declare_value_mse=mse / max(candidates, 1),
                declare_ballots=int(ballots), declare_candidates=int(candidates))


def backward_with_trunk_gradient_witness(
    loss: torch.Tensor, trunk: torch.nn.Module,
) -> dict[str, float | None]:
    """Measure the two pre-clip trunk gradient norms without a second backward pass."""
    torch_api = ru._torch()

    params = [p for p in trunk.parameters() if p.requires_grad]
    play = [torch_api.linalg.vector_norm(p.grad.detach(), dtype=torch_api.float32)
            for p in params if p.grad is not None]
    declare: list[torch.Tensor] = []

    def observe(grad: torch.Tensor) -> None:
        declare.append(torch_api.linalg.vector_norm(grad.detach(), dtype=torch_api.float32))

    handles = [p.register_hook(observe) for p in params]
    try:
        loss.backward()
    finally:
        for handle in handles:
            handle.remove()
    play_norm = float(torch_api.stack(play).norm()) if play else 0.0
    declare_norm = float(torch_api.stack(declare).norm()) if declare else 0.0
    if not (math.isfinite(play_norm) and math.isfinite(declare_norm)):
        raise ValueError("nonfinite declaration gradient witness")
    return {"play_trunk_l2": play_norm, "weighted_declare_trunk_l2": declare_norm,
            "weighted_declare_to_play": declare_norm / play_norm if play_norm else None}


def gradient_capacity_fields(
    warmup: dict | None, attached: dict | None,
) -> dict[str, dict]:
    return {
        "declare_gradient_warmup_witness": ({"status": "measured", **warmup}
                                            if warmup is not None else {"status": "no_warmup_update"}),
        "declare_gradient_witness": ({"status": "measured", **attached}
                                     if attached is not None else {"status": "no_post_warmup_update"}),
    }


def make_head(trunk_config, width):
    from torch import nn

    if type(width) is not int or width < 1:
        raise ValueError("declare head width must be positive")
    inputs = int(trunk_config["x_hidden"]) + 3 * int(trunk_config["d"]) + 17
    return nn.Sequential(nn.Linear(inputs, width), nn.ReLU(), nn.Linear(width, width), nn.ReLU(),
                         nn.Linear(width, 2))


SHUFFLE_ORDER_VERSION = ru.SHUFFLE_ORDER_VERSION
parse_shuffle_lineage = ru.parse_shuffle_lineage


def export_lineage(run):
    lineage = dict(teacher_sha256=run["model_sha"],
                   excluded_keys_sha256=run["excluded_keys"][1],
                   terminal_sha256=[leg[2] for leg in run["legs"]],
                   play_holdout_checked=run.get("play_holdout_checked") is True)
    if run.get("r55_prefix") is not None:
        lineage["r55_checkpoint_sha256"] = run["r55_prefix"][2]
    if "deals_seen" in run:
        lineage.update(deals_seen=run["deals_seen"], split=run["split"],
                       deals_per_step=run["deals_per_step"])
    if run.get("shuffle_seed") is not None or run.get("shuffle_order") is not None:
        lineage.update(shuffle_order=run.get("shuffle_order", SHUFFLE_ORDER_VERSION),
                       shuffle_seed=run["shuffle_seed"])
    return lineage


def declare_checkpoint_run(run, state):
    if "declare" not in run:
        return run
    return dict(run, declare=dict(run["declare"], deals_seen=state["declare_cursor"]))


def export_payload(head, package_sha):
    """Write the existing runtime head layout bound to the jointly exported trunk."""
    width = head[0].in_features
    payload = dict(model_sha=package_sha, center=[0.0] * width, scale=[1.0] * width)
    for layer, name in ((head[0], "hidden"), (head[2], "second"), (head[4], "output")):
        payload[f"{name}_weight"] = layer.weight.detach().cpu().float().tolist()
        payload[f"{name}_bias"] = layer.bias.detach().cpu().float().tolist()
    return payload


class JointLabelBatches:
    """Index sealed training deals once and read one bounded batch per step."""

    def __init__(self, legs, *, model_sha, excluded_keys, split, deals_per_step, r55_prefix=None,
                 guard=lambda: None, shuffle_seed: int | None = None):
        from .belief_labels import split_of
        from .rt6_declare_labels import open_leg

        self.deals_per_step = deals_per_step
        self.split = split
        self.shuffle_seed = shuffle_seed
        self._epoch_orders: dict[int, list[int]] = {}
        seen = set(excluded_keys)

        rt6 = []
        for store, terminal, digest in legs:
            leg = open_leg(store, terminal, digest, model_sha=model_sha, excluded_keys=seen,
                           before_read=guard)
            seen.update(leg.keys)
            rt6.extend((leg, index) for index, key in enumerate(leg.keys)
                       if split_of(key, split["calib"], split["test"]) == "train")
        if not rt6:
            raise ValueError("no RT6 declare deals in the training split")
        self.locations = rt6
        if r55_prefix is not None:
            from .r55_declare_labels import open_sources

            guard()
            historical = []
            for leg in open_sources(*r55_prefix, model_sha=model_sha):
                keys = set(leg.keys)
                if len(keys) != len(leg.keys) or not seen.isdisjoint(keys):
                    raise ValueError("historical declare labels contain a duplicate or excluded deal")
                seen.update(keys)
                historical.extend((leg, i) for i, key in enumerate(leg.keys)
                                  if split_of(key, split["calib"], split["test"]) == "train")
            if not historical:
                raise ValueError("no historical declare deals in the training split")
            self.locations = []
            for start in range(0, max(len(rt6), len(historical)), deals_per_step):
                self.locations.extend(rt6[start:start + deals_per_step])
                self.locations.extend(historical[start:start + deals_per_step])

    def unique_prefix(self, deals_seen, *, guard):
        if type(deals_seen) is not int or deals_seen < 1:
            raise ValueError("missing or invalid joint declaration exposure")
        total = len(self.locations)
        for position in range(min(deals_seen, total)):
            leg, index = self.locations[self._slot_index(position, total)]
            guard()
            yield leg.read(index)

    def _slot_index(self, linear_pos: int, total: int) -> int:
        if self.shuffle_seed is None:
            return linear_pos % total
        epoch = linear_pos // total
        order = self._epoch_orders.get(epoch)
        if order is None:
            order = np.random.default_rng([int(self.shuffle_seed), int(epoch)]).permutation(total).tolist()
            self._epoch_orders[epoch] = order
        return order[linear_pos % total]

    def read(self, cursor):
        if type(cursor) is not int or cursor < 0:
            raise ValueError("invalid declare training cursor")
        total = len(self.locations)
        rows = []
        for visited in range(0, total, self.deals_per_step):
            count = min(self.deals_per_step, total - visited)
            for offset in range(count):
                leg, index = self.locations[self._slot_index(cursor + visited + offset, total)]
                rows.extend(leg.read(index)["rows"])
            if rows:
                return rows, cursor + visited + count
        raise ValueError("no admitted declaration ballots in the RT6 training split")
