"""Join selected harvest ballots to the frozen trunk using the served actor inputs."""

import numpy as np
import torch

from shengji.ai.belief_numpy import decision_inputs
from shengji.ai.unified_readout_numpy import save_package
from shengji.train.data import deal_key
from dev.s201.fit_exposure import fit_metadata, read_fit_deals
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


class PolicyHeadFit:
    """Start from a pinned served package, track training exposure, and export the updated head."""

    def __init__(self, model, baseline, *, learning_rate, temperature):
        self.model = model.eval()
        self.baseline = baseline
        self.temperature = temperature
        self.deals = set()
        if "s201_fit_deals" in baseline.metadata:
            self.deals.update(read_fit_deals(baseline.metadata)[0])
        weights = {f"trunk.{k}": v for k, v in baseline.trunk.w.items()}
        weights.update(baseline.h)
        weights.update({f"readout.{k}": v for k, v in baseline.r.items()})
        if model.config != baseline.config:
            raise ValueError("policy fit model differs from the package configuration")
        model.load_state_dict({k: torch.tensor(v) for k, v in weights.items()}, strict=True)
        self.optimizer = torch.optim.SGD(model.p_head.parameters(), lr=learning_rate)

    def step(self, cluster, source_refs):
        records, actors = zip(*replay_policy_batch(cluster, source_refs), strict=True)
        keys = {deal_key(row["deck"]) for row in records}
        loss = search_policy_loss(self.model, frozen_card_states(self.model, actors), records,
                                  temperature=self.temperature)
        self.optimizer.zero_grad(set_to_none=True)
        loss.backward()
        # Include the input even if a partially applied optimizer step raises.
        self.deals.update(keys)
        self.optimizer.step()
        return loss.detach()

    def export(self, path, *, fit_recipe=None):
        baseline = self.baseline
        heads = dict(baseline.h)
        for key, weight in self.model.p_head.state_dict().items():
            values = weight.detach().cpu().numpy()
            if not np.isfinite(values).all():
                raise ValueError(f"nonfinite policy head parameter: {key}")
            heads[f"p_head.{key}"] = values
        metadata = dict(baseline.metadata, **fit_metadata(self.deals))
        metadata.pop("s201_fit_recipe", None)
        if fit_recipe is not None:
            metadata["s201_fit_recipe"] = fit_recipe
        return save_package(path, baseline.config, baseline.trunk.w, heads, baseline.r, metadata)
