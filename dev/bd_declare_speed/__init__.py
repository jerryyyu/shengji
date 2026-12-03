"""Zero-retrain BD declaration speedups: W=16->W=64 paired early-stop and event gating."""
from .bot import FastDeclareMixin, wrap_with_fast_declare
from .screen import (
    DeclareScreenResult,
    FastDeclareConfig,
    MidDealCacheEntry,
    combine_declare_means,
    screen_declare_outcomes,
    should_skip_mid_deal_reeval,
)

__all__ = [
    "DeclareScreenResult",
    "FastDeclareConfig",
    "FastDeclareMixin",
    "MidDealCacheEntry",
    "combine_declare_means",
    "screen_declare_outcomes",
    "should_skip_mid_deal_reeval",
    "wrap_with_fast_declare",
]
