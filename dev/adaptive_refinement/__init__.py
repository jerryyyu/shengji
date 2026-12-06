"""Zero-retrain Adaptive Contender World Refinement + Held-Out Lead Confirmation.

Spends R55's unused serving headroom on the two search levers that drove
X1-R55's +0.0425 [+0.010, +0.074] gain over served R55 without changing any
model weights:

1. **Contender-only paired world refinement (W=64 -> W=256):** keeps R55's
   exact W=64 x K=8 base pass (zero premature pruning) and exact endgames
   (ed7/xf7), then draws fresh paired batches from the ALREADY-COMPUTED
   ``BeliefProposal`` marginals (zero extra trunk forwards) for only the
   statistically unresolved contenders (typically 2-4 actions).
2. **Cached-proposal held-out lead confirmation (LCC32):** screens policy
   ranks 9..32 on 32 base worlds and confirms up to 2 challengers on an
   independent held-out paired world batch drawn through the cached root
   proposal (zero extra trunk forwards, paired z >= 1.0 gate).
"""
from .bot import AdaptiveRefinementMixin, wrap_with_adaptive_refinement
from .refinement import (
    AdaptiveRefinementConfig,
    ContenderSelection,
    HeldOutChallengeResult,
    combine_contender_means,
    evaluate_heldout_challengers,
    select_contenders,
)

__all__ = [
    "AdaptiveRefinementConfig",
    "AdaptiveRefinementMixin",
    "ContenderSelection",
    "HeldOutChallengeResult",
    "combine_contender_means",
    "evaluate_heldout_challengers",
    "select_contenders",
    "wrap_with_adaptive_refinement",
]
