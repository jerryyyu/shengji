"""Fixture coverage for the separate informational BD-16 read."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import arms
import bd16_informational
import readout
from test_bd16 import _slots


@pytest.fixture
def invalid_confirmation(monkeypatch):
    monkeypatch.setattr(arms, "CONFIRM_DEALS", 3)
    kind, arm = "confirmation", arms.BD16_ARM
    names = arms.expected_names(arm)
    slots = _slots([True, False, True], kind)
    seed = min(slots) + 1
    slots[seed]["mirrors"][1]["plays"][7][3] = 1
    check, rows = readout.validate(slots, arm=arm, kind=kind, deals=3, names=names)
    location = {"seed": seed, "mirror": 1, "play": 7}
    assert check["verdict"] == "DEV_INVALID" and rows is None
    assert check.pop("first_belief_fallback") == {"ex": location}
    # The prior validity is the saved JSON from the reader predating locations.
    prior = json.loads(json.dumps(check))
    return slots, prior, names, location


def test_information_only_estimator_keeps_the_invalid_verdict(invalid_confirmation):
    slots, prior, names, location = invalid_confirmation
    original = deepcopy((slots, prior))
    result = bd16_informational.summarize(slots, prior_validity=prior, names=names)
    assert result["verdict"] == "DEV_INVALID"
    assert result["label"] == "informational, invalid run"
    assert result["fault"] == location
    assert result["all_pairs"] == {"pairs": 3, "levels": readout.boot([0.5, 0.0, 0.5])}
    assert result["excluding_fault_pair"] == {"pairs": 2, "levels": readout.boot([0.5, 0.5])}
    assert "bar" not in result and (slots, prior) == original


@pytest.mark.parametrize("change", ["extra_candidate_fault", "control_fault", "no_fault", "outcome", "mirror"])
def test_changed_fault_or_mirror_refuses_before_estimating(invalid_confirmation, monkeypatch, change):
    slots, prior, names, location = invalid_confirmation
    affected = slots[location["seed"]]["mirrors"][location["mirror"]]
    first = slots[min(slots)]["mirrors"][0]
    if change == "extra_candidate_fault":
        first["plays"][0][3] = 1
    elif change == "control_fault":
        affected["plays"][location["play"]][3] = 0
        next(play for play in first["plays"] if play[0] == "def")[3] = 1
    elif change == "no_fault":
        affected["plays"][location["play"]][3] = 0
    elif change == "outcome":
        affected["ex_levels"] += 1
    else:
        slots[location["seed"]]["mirrors"].reverse()

    def fail_boot(_values):
        pytest.fail("invalid inputs reached estimation")

    monkeypatch.setattr(readout, "boot", fail_boot)
    with pytest.raises(ValueError):
        bd16_informational.summarize(slots, prior_validity=prior, names=names)


def test_prior_invalid_aggregate_must_match(invalid_confirmation):
    slots, prior, names, _ = invalid_confirmation
    prior["counts"]["ex"]["search"] -= 1
    with pytest.raises(ValueError):
        bd16_informational.summarize(slots, prior_validity=prior, names=names)


@pytest.mark.parametrize("change", ["second_belief_fallback", "extra_play_fallback"])
def test_matching_prior_cannot_authorize_other_fault_patterns(invalid_confirmation, change):
    slots, _prior, names, _location = invalid_confirmation
    play = slots[min(slots)]["mirrors"][0]["plays"][0]
    if change == "second_belief_fallback":
        play[3] = 1
    else:
        play[1:3] = ["fallback", None]
    check, rows = readout.validate(slots, arm=arms.BD16_ARM, kind="confirmation", deals=3, names=names)
    assert check["verdict"] == "DEV_INVALID" and rows is None
    check.pop("first_belief_fallback")
    with pytest.raises(ValueError):
        bd16_informational.summarize(slots, prior_validity=json.loads(json.dumps(check)), names=names)


def _write_seal(path, value):
    raw = json.dumps(value, sort_keys=True).encode()
    path.write_bytes(raw)
    return sha256(raw).hexdigest()


@pytest.fixture
def sealed_fixture(tmp_path, monkeypatch, invalid_confirmation):
    slots, prior, names, _location = invalid_confirmation
    packet = tmp_path.resolve() / "packet"
    root = packet / "output"
    (root / "slots").mkdir(parents=True)
    (root / "readout").mkdir()
    manifest = {}
    for seed, slot in slots.items():
        path = root / "slots" / str(seed) / "result.json"
        path.parent.mkdir()
        manifest[str(seed)] = _write_seal(path, slot)
    manifest_pin = _write_seal(root / "slot-seals.json", manifest)
    terminal_pin = _write_seal(root / "terminal.json", {
        "root": str(root), "status": "LANE DONE", "rehearsal": False,
        "arm": arms.BD16_ARM, "kind": "confirmation", "first_seed": min(slots),
        "deals": len(slots), "reserved_deals": len(slots),
        "dispatch_sha256": bd16_informational.IDENTITY, "manifest_sha256": manifest_pin,
    })
    saved = {"verdict": "DEV_INVALID", "validity": prior}
    invalid_pin = _write_seal(root / "readout/result.json", {
        **saved, "terminal_sha256": terminal_pin, "names": names,
    })
    monkeypatch.setattr(bd16_informational, "PACKET", packet)
    monkeypatch.setattr(bd16_informational, "TERMINAL", terminal_pin)
    monkeypatch.setattr(bd16_informational, "INVALID_RESULT", invalid_pin)
    calls = []

    def saved_only(argv, **kwargs):
        assert argv == ["/bin/bash", str(packet / "launcher.sh"), "saved", "confirmation",
                        bd16_informational.IDENTITY, terminal_pin]
        assert kwargs == {"capture_output": True, "text": True}
        calls.append(argv)
        stdout = f"Verified read terminal {terminal_pin}\n" + json.dumps(saved) + "\n"
        return SimpleNamespace(returncode=3, stdout=stdout)

    monkeypatch.setattr(bd16_informational.subprocess, "run", saved_only)
    reader_pin = sha256(Path(bd16_informational.__file__).read_bytes()).hexdigest()
    return root, reader_pin, invalid_pin, calls


def test_sealed_one_shot_reuses_saved_output_without_slots(sealed_fixture):
    root, reader_pin, invalid_pin, calls = sealed_fixture
    result = bd16_informational.read_once(reader_pin)
    assert result["verdict"] == "DEV_INVALID"
    assert result["label"] == "informational, invalid run"
    assert result["invalid_result_sha256"] == invalid_pin
    assert sha256((root / "readout/result.json").read_bytes()).hexdigest() == invalid_pin
    assert (root / "informational-readout/receipt.json").is_file()
    (root / "slots").rename(root / "slots-unavailable")
    assert bd16_informational.read_once(reader_pin) == result
    assert len(calls) == 2


def test_tampered_slot_leaves_claim_without_a_receipt(sealed_fixture):
    root, reader_pin, _invalid_pin, _calls = sealed_fixture
    slot = next((root / "slots").glob("*/result.json"))
    slot.write_bytes(slot.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="seal mismatch"):
        bd16_informational.read_once(reader_pin)
    assert (root / "informational-readout").is_dir()
    assert not (root / "informational-readout/receipt.json").exists()


def test_readout_hold_refuses_before_original_saved_reader_or_claim(sealed_fixture):
    root, reader_pin, _invalid_pin, calls = sealed_fixture
    (root / "READOUT.HOLD").touch()
    with pytest.raises(bd16_informational.ReadoutHold):
        bd16_informational.read_once(reader_pin)
    assert not calls
    assert not (root / "informational-readout").exists()
