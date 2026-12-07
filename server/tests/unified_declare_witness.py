"""Check the resumed joint-declaration fit through its reports and checkpoint."""

import json
from pathlib import Path


def assert_capacity_and_history(out: Path, stopped: dict, final: dict) -> None:
    assert final["declare_cursor"] > stopped["declare_cursor"]
    status_lines = (out / "status.log").read_text().splitlines()
    capacity, = [json.loads(line.split(" CAPACITY ", 1)[1]) for line in status_lines
                 if " CAPACITY " in line]
    warmup = capacity["declare_gradient_warmup_witness"]
    assert warmup == {"status": "measured", **stopped["declare_warmup_witness"]}
    assert warmup["global_buffer_index"] == 0
    assert warmup["play_trunk_l2"] > 0
    assert warmup["weighted_declare_trunk_l2"] == warmup["weighted_declare_to_play"] == 0
    witness = capacity["declare_gradient_witness"]
    assert witness["status"] == "measured" and witness["global_buffer_index"] == 1
    assert witness["declare_ballots"] > 0 and witness["declare_candidates"] >= witness["declare_ballots"]
    assert witness["weighted_declare_to_play"] > 0
    train = final["history"][-1]["train"]
    assert train["declare_ballots"] > stopped["epoch_declare_sums"][2]
    assert train["declare_candidates"] >= train["declare_ballots"]
    assert train["declare_choice_ce"] > 0 and train["declare_value_mse"] > 0
    assert any("declare_ballots" in line for line in status_lines if " EPOCH " in line)
