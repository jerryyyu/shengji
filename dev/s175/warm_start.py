"""Build a joint-training initializer from the two published release-55 packages."""
import argparse
import os
from pathlib import Path
import tempfile

import torch

from scripts.rt4m_deepen import deepen
from shengji import releases
from shengji.ai.belief_numpy import load_belief_numpy
from shengji.ai.unified_readout_numpy import load_unified_readout_numpy
from shengji.train import unified_readout as ur
from shengji.train.unified_seq import sha256_file
from shengji.train.unified_slots import shared_trunk_belief


def initialize(packages, output, *, medium_seed=None):
    manifest = releases.load(55)["packages"]
    unified = manifest["ut-rt4-e2951d35"]
    belief = manifest["ut-rt4-belief-35e225cf"]
    served = load_unified_readout_numpy(packages / unified["basename"], unified["sha256"])
    served_belief = load_belief_numpy(packages / belief["basename"], belief["sha256"])
    shared_trunk_belief(served_belief, served)
    weights = {f"trunk.{key}": tensor for key, tensor in served.trunk.w.items()}
    weights.update(served.h)
    weights.update({f"readout.{key}": tensor for key, tensor in served.r.items()})
    source = dict(schema=ur.CKPT_SCHEMA, config=served.config,
                  model={key: torch.tensor(tensor) for key, tensor in weights.items()},
                  initialization=dict(unified_sha256=unified["sha256"], belief_sha256=belief["sha256"],
                                      belief_temperature=served_belief.temperature))
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        small = Path(temp) / "small.pt"
        torch.save(source, small)
        if medium_seed is None:
            os.link(small, output)
        else:
            medium = Path(temp) / "medium.pt"
            deepen(small, sha256_file(small), medium, seed=medium_seed, medium_keep_outcome_history=True)
            # Retain both production pins alongside the widening seed in the published checkpoint.
            widened = torch.load(medium, weights_only=True, map_location="cpu")
            widened["initialization"].update(source["initialization"])
            staged = Path(temp) / "warm.pt"
            torch.save(widened, staged)
            os.link(staged, output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--packages", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--medium-seed", type=int, help="widen the production weights for the medium arm")
    args = parser.parse_args()
    initialize(args.packages, args.output, medium_seed=args.medium_seed)
