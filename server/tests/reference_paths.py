"""The pv-search bot's fast paths, every one declined: the references they reproduce."""
from contextlib import contextmanager

import numpy as np

from shengji.train import pv_encode_prefix as pe
from shengji.train import pv_native
from shengji.train import pv_tree_search as pts
from shengji.train.cwv_prior_admission import root_clone
from shengji.train.prior_rows import flat_input, root_tensors


def reference_prior(rnd, seat, worlds, version):
    return np.stack([flat_input(root_tensors(root_clone(rnd, hands, buried), seat, version), version)
                     for hands, buried in worlds]).astype(np.float32)


@contextmanager
def reference_paths(monkeypatch):
    """Inside, a decision encodes every row by the reference encoder, copies clones with
    ``copy.copy`` and without seeded trick caches, lists and scores replies as `legal_replies`
    does, and draws and completes belief worlds in Python."""
    with monkeypatch.context() as patch:
        patch.setattr(pe.HistoryPrefix, "of", classmethod(lambda cls, rnd, **kw: None))
        patch.setattr(pe, "prior_rows", reference_prior)
        patch.setattr(pts, "clone_references_intact", lambda *functions: False)
        patch.setattr(pts, "seed_trick_caches", lambda clone: None)
        patch.setattr(pts, "legal_replies_compact",
                      lambda bot, clone, seat, cache, slot, native: pts.legal_replies(
                          bot, clone, seat, cache))
        patch.setattr(pv_native, "_pv_fast", None)
        patch.setattr(pv_native, "expand_belief_hands", None)
        patch.setattr(pv_native, "world_completion", lambda bot, rnd, seat: None)
        yield
