"""Model v0: trunk MLP 531 -> 512 -> 256 (GELU, dropout 0.1); value head
256 -> 64 -> 1; prior head per candidate concat(trunk embedding, action
features 60) -> 128 -> 1 logit, softmax over the record's ballot only
(candidates outside the ballot get exactly zero probability).

Auxiliary search-mean head (``arch["aux_search_mean"]``): a second
regression head on the trunk, 256 -> 64 -> 1, trained on the search's own
estimate for the played action in points / 100.  ``arch["trunk"]`` is
``[hidden, hidden // 2]`` (default [512, 256]).
"""

from __future__ import annotations

from typing import NamedTuple

import torch
from torch import nn

from ..rl.encode import ACT_DIM, OBS_DIM
from ..rl.encode_versions import encoder_version_for

MODEL_SCHEMA = "shengji-train-v0-model-v1"
DEFAULT_HIDDEN = 512
DEFAULT_ARCH = {
    "obs_dim": OBS_DIM,
    "act_dim": ACT_DIM,
    "trunk": [DEFAULT_HIDDEN, DEFAULT_HIDDEN // 2],
    "value_hidden": 64,
    "prior_hidden": 128,
    "dropout": 0.1,
    "aux_points": False,
    "aux_search_mean": False,
}


class Outputs(NamedTuple):
    value: torch.Tensor           # [B]
    aux: torch.Tensor | None      # [B] attacker points / 100, or None
    logits: torch.Tensor          # [B, K], -inf outside the ballot
    search: torch.Tensor | None   # [B] search mean / 100, or None


class ValuePriorNet(nn.Module):
    def __init__(self, arch: dict | None = None):
        super().__init__()
        arch = {**DEFAULT_ARCH, **(arch or {})}
        self.arch = arch
        #: the encoder version this net's inputs must come from.  ``arch``
        #: is persisted with the checkpoint, so a loaded net keeps naming
        #: the encoder it was trained on (``encode_obs(..., version=)``).
        self.enc_version = encoder_version_for(int(arch["obs_dim"]))
        layers: list[nn.Module] = []
        width = int(arch["obs_dim"])
        for hidden in arch["trunk"]:
            layers += [nn.Linear(width, int(hidden)), nn.GELU(), nn.Dropout(float(arch["dropout"]))]
            width = int(hidden)
        self.trunk = nn.Sequential(*layers)
        self.embed_dim = width
        outputs = 2 if arch["aux_points"] else 1
        self.value_head = nn.Sequential(
            nn.Linear(width, int(arch["value_hidden"])), nn.GELU(),
            nn.Linear(int(arch["value_hidden"]), outputs))
        self.prior_head = nn.Sequential(
            nn.Linear(width + int(arch["act_dim"]), int(arch["prior_hidden"])), nn.GELU(),
            nn.Linear(int(arch["prior_hidden"]), 1))
        self.search_head = (nn.Sequential(
            nn.Linear(width, int(arch["value_hidden"])), nn.GELU(),
            nn.Linear(int(arch["value_hidden"]), 1))
            if arch["aux_search_mean"] else None)

    def forward(self, obs: torch.Tensor, cand: torch.Tensor, mask: torch.Tensor) -> Outputs:
        """``Outputs(value [B], aux points [B] | None, masked logits [B, K],
        search mean [B] | None)``; masked logits are ``-inf`` outside the
        ballot."""
        emb = self.trunk(obs)
        head = self.value_head(emb)
        value = head[:, 0]
        aux = head[:, 1] if head.shape[1] > 1 else None
        k = cand.shape[1]
        joined = torch.cat([emb.unsqueeze(1).expand(-1, k, -1), cand], dim=2)
        logits = self.prior_head(joined).squeeze(2)
        logits = logits.masked_fill(~mask, float("-inf"))
        search = self.search_head(emb).squeeze(1) if self.search_head is not None else None
        return Outputs(value, aux, logits, search)


