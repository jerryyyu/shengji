"""Synthetic seals exercise the diagnostic without touching the run."""
import hashlib
import json

import pytest

from dev.r55stack import diagnose_belief_slot as diagnostic


def _seal(path, obj):
    path.parent.mkdir(exist_ok=True, parents=True)
    raw = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


@pytest.fixture
def sealed_fixture(tmp_path, monkeypatch):
    root = tmp_path / "output"
    monkeypatch.setattr(diagnostic, "ROOT", root)
    first_seed, deals = diagnostic.arms.reservation("STACK", "screen")
    seed = diagnostic.SEED
    names = diagnostic.arms.expected_names("STACK")
    complete = dict(terminal_sha256="", arm="STACK", kind="screen", rehearsal=False, deals=deals)

    def seal(*, belief=None, status="search", proposal=None):
        admissions = f"source={diagnostic.SOURCE}\nidentity={diagnostic.DISPATCH}\nreader=Codex\n".encode()
        monkeypatch.setattr(diagnostic, "ADMISSION_SHA256", _seal(root.parent / "screen.admission", admissions))
        play = dict(
            mirror=0, ex_team=0, names=names,
            plays=[["ex", status, 64, 0, 0.1], ["def", "search", 64, 0, 0.1]],
            exact_by_play=[[0, 0, 0, 25, 1], [1, 0, 1, 25, 1]],
            play_stages=[dict(belief=belief or [proposal, 64, None, 0, 0, 0, 64, 64]),
                         dict(belief=[None, 64, None, 0, 0, None, None, 64])],
            ex_levels="outcome sentinel",
        )
        slot_file = root / "slots" / str(seed) / "result.json"
        slot = dict(schema="s170-seed-v1", status="complete", seed=seed, arm="STACK", kind="screen",
                    names=dict(ex=names["ex"], defender=names["def"]),
                    mirrors=[play, {"other_mirror": "sentinel"}])
        manifest = dict.fromkeys((str(s) for s in range(first_seed, first_seed + deals)), "a" * 64)
        manifest[str(seed)] = _seal(slot_file, slot)
        manifest_hash = _seal(root / "slot-seals.json", manifest)
        terminal = dict(complete, schema="s170-terminal-v1", root=str(root), status="LANE DONE",
                        first_seed=first_seed, reserved_deals=deals, workers=8, play_cap_seconds=300,
                        dispatch_sha256=diagnostic.DISPATCH, exploiter_name=names["ex"],
                        defender_name=names["def"], manifest_sha256=manifest_hash)
        terminal_hash = _seal(root / "terminal.json", terminal)
        monkeypatch.setattr(diagnostic, "TERMINAL_SHA256", terminal_hash)
        saved = dict(complete, terminal_sha256=terminal_hash, verdict="DEV_INVALID",
                     reason=diagnostic.INVALID_REASON, seed=seed)
        monkeypatch.setattr(diagnostic, "INVALID_SHA256", _seal(root / "readout/result.json", saved))
        return slot_file

    return seal


def test_projects_missing_treatment_exposure_and_wrong_proposal(sealed_fixture):
    sealed_fixture()
    result = diagnostic.diagnose()
    assert set(result) == {"seed", "mirror", "model_faults", "guard_fallbacks", "play_fallbacks", "witnessed_draws"}
    assert result["model_faults"] == {"ex": 0, "def": 0}
    assert result["guard_fallbacks"]["ex"]["proposal"] == 1
    assert result["witnessed_draws"] == {"ex": 0, "def": 1}


def test_projects_zero_exposure_without_faults(sealed_fixture):
    sealed_fixture(belief=[None, 0, None, 0, 0, 0, 0, 0])
    result = diagnostic.diagnose()
    assert all(sum(counts.values()) == 0 for counts in result["guard_fallbacks"].values())
    assert result["model_faults"] == {"ex": 0, "def": 0}
    assert result["witnessed_draws"] == {"ex": 0, "def": 1}


def test_projects_model_fault_and_play_fallback(sealed_fixture):
    sealed_fixture(belief=["faithful", 64, "private error", 0, 0, 0, 64, 64])
    result = diagnostic.diagnose()
    assert result["model_faults"] == {"ex": 1, "def": 0}
    assert result["guard_fallbacks"]["ex"]["belief_error"] == 1
    assert "private error" not in json.dumps(result)

    sealed_fixture(status="fallback")
    result = diagnostic.diagnose()
    assert result["play_fallbacks"]["ex"]["play"] == 1
    assert result["model_faults"] == {"ex": 0, "def": 0}


@pytest.mark.parametrize("file", ["terminal.json", "slot-seals.json", "readout/result.json", "../screen.admission"])
def test_refuses_wrong_seal_before_slot(sealed_fixture, monkeypatch, file):
    slot = sealed_fixture()
    (diagnostic.ROOT / file).write_bytes(b"{}")
    verified = diagnostic._verified

    def never_open_slot(path, digest):
        assert path != slot
        return verified(path, digest)

    monkeypatch.setattr(diagnostic, "_verified", never_open_slot)
    with pytest.raises(ValueError, match="seal mismatch"):
        diagnostic.diagnose()


def test_refuses_wrong_slot_seal(sealed_fixture):
    slot = sealed_fixture()
    slot.write_bytes(b"{}")
    with pytest.raises(ValueError, match="seal mismatch"):
        diagnostic.diagnose()


def test_honors_hold_before_slot_and_before_reporting(sealed_fixture, monkeypatch):
    slot = sealed_fixture()
    verified = diagnostic._verified
    held = diagnostic.ROOT.parent / "readout.HOLD"

    def hold_after_metadata(path, digest):
        result = verified(path, digest)
        assert path != slot
        if path.name == "slot-seals.json":
            held.touch()
        return result

    monkeypatch.setattr(diagnostic, "_verified", hold_after_metadata)
    with pytest.raises(diagnostic.ReadoutHold):
        diagnostic.diagnose()
    held.unlink()

    def hold_after_slot(path, digest):
        result = verified(path, digest)
        if path == slot:
            held.touch()
        return result

    monkeypatch.setattr(diagnostic, "_verified", hold_after_slot)
    with pytest.raises(diagnostic.ReadoutHold):
        diagnostic.diagnose()
