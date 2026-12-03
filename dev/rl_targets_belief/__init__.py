"""TD(lambda), exact-endgame bootstrapping, KataGo aux targets, PBS V_IS, and piKL (#2286)."""
from __future__ import annotations

from .pbs_value import (
    PublicBeliefValueHead,
    belief_entropy_features,
    blend_world_and_pbs,
    encode_pbs_action_input,
)
from .pikl_partner import (
    evaluate_mixed_partner,
    kl_divergence,
    pikl_objective,
    pikl_policy,
)
from .targets import (
    AuxLossConfig,
    AuxTargets,
    AuxValueLoss,
    compute_td_lambda_targets,
    extract_dense_aux_targets,
)

__all__ = [
    "AuxLossConfig",
    "AuxTargets",
    "AuxValueLoss",
    "PublicBeliefValueHead",
    "belief_entropy_features",
    "blend_world_and_pbs",
    "compute_td_lambda_targets",
    "encode_pbs_action_input",
    "evaluate_mixed_partner",
    "extract_dense_aux_targets",
    "kl_divergence",
    "pikl_objective",
    "pikl_policy",
]
