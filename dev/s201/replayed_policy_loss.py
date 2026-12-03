"""Join selected harvest ballots to the frozen trunk using the served actor inputs."""

import numpy as np
import torch

from shengji.ai.belief_numpy import decision_inputs
from shengji.train.unified_seq import trunk_forward

from dev.s201.policy_recall import selected_decisions, verified_ballot
from dev.s201.search_policy_loss import search_policy_loss


def replay_policy_batch(cluster, source_refs):
    """Replay one cluster, returning the requested records and aligned actor inputs."""
    pairs = []
    for decision in selected_decisions(cluster, source_refs):
        verified_ballot(decision)
        actor = decision_inputs(decision.rnd, decision.seat, decision.refusals)
        pairs.append((decision.record, actor))
    return pairs


def frozen_card_states(model, actors):
    """Run the checkpoint's trunk on causal, padded prefixes; keep the policy head trainable."""
    if model.trunk.training or not actors:
        raise ValueError("expected a frozen evaluation-mode trunk and a nonempty batch")
    lengths = np.asarray([len(actor["tok_int"]) for actor in actors], np.int64)
    longest = max(1, int(lengths.max()))
    batch = {}
    for key in ("tok_int", "tok_f", "tok_cards", "tok_att"):
        batch[key] = np.stack([np.pad(actor[key], ((0, longest - length), (0, 0)))
                               for actor, length in zip(actors, lengths, strict=True)])
    for key in ("card_feat", "banker", "seat", "X", "row_card", "M"):
        batch[key] = np.stack([actor[key] for actor in actors])
    batch.update(ply=lengths, rr=np.arange(len(actors), dtype=np.int64))
    device = next(model.trunk.parameters()).device
    tensors = {key: torch.as_tensor(value, device=device) for key, value in batch.items()}
    with torch.no_grad():
        return trunk_forward(model.trunk, tensors)[2]


def replayed_policy_loss(model, cluster, source_refs, *, temperature):
    pairs = replay_policy_batch(cluster, source_refs)
    records, actors = zip(*pairs, strict=True)
    return search_policy_loss(model, frozen_card_states(model, actors), records, temperature=temperature)
