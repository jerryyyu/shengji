"""S197 TD(lambda) categorical leaf-polish target producer and consumer under dev/."""

from .polish_consumer import (
    load_soft_td_sidecar,
    polish_with_td_targets,
    verify_sidecar_compatible_with_sparse_teacher,
)
from .targets import (
    OUTCOME_SUPPORT,
    build_shard_td_lambda_targets,
    compute_categorical_td_lambda_targets,
    compute_td_lambda_targets,
    flip_perspective_class,
    flip_perspective_dist,
    scalar_to_outcome_category,
    write_td_sidecar,
)

__all__ = [
    "OUTCOME_SUPPORT",
    "build_shard_td_lambda_targets",
    "compute_categorical_td_lambda_targets",
    "compute_td_lambda_targets",
    "flip_perspective_class",
    "flip_perspective_dist",
    "load_soft_td_sidecar",
    "polish_with_td_targets",
    "scalar_to_outcome_category",
    "verify_sidecar_compatible_with_sparse_teacher",
    "write_td_sidecar",
]
