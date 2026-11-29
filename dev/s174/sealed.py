"""Read the reviewed S174 reservation or reuse its saved result."""
import argparse
import json
from pathlib import Path

from dev.s158b import sealed_reader
from dev.s174 import stage_a
from shengji import releases


def read_once(handoff, digest):
    sources = (("sealed_reader", Path(sealed_reader.__file__).resolve()),
               ("shared_analysis", Path(stage_a.shared.__file__).resolve()),
               ("validity", Path(stage_a.shared.validity.__file__).resolve()))
    return sealed_reader.read_reservation(handoff, digest, reader=Path(__file__).resolve(),
                                          analysis=stage_a, lane="s174", extra_sources=sources,
                                          required_arm=releases.load(55)["bot_name"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("handoff")
    parser.add_argument("sha256")
    args = parser.parse_args()
    print(json.dumps(read_once(args.handoff, args.sha256), sort_keys=True))
