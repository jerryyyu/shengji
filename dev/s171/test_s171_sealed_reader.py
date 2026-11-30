import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_declare_duel import cohort as cohort
from dev.s171 import sealed_reader as reader, supervisor
from dev.s171.test_supervisor import InlinePool


_HEAD = "a" * 40


def _write(path, value):
    encoded = json.dumps(value, sort_keys=True).encode()
    path.write_bytes(encoded)
    return hashlib.sha256(encoded).hexdigest()


def _seal(run, monkeypatch, deals, *, rehearsal=False):
    root = run / "paired"
    raw = root / "slots"
    r55 = reader.releases.load(55)["bot_name"]
    names = {"BD": {"def": r55, "ex": r55 + "-ubv-udv"},
             "A": {"def": r55, "ex": r55.replace("-vdef", "-vdef-vde") + "-ubv-udv"}}

    def environment(name):
        return {"SHENGJI_BOT": name, "SHENGJI_FAST": "1" if reader.duel.fast.is_active() else "0"}

    def play_deal(seed, _seed0, defender, candidate, *, declare_details):
        assert declare_details
        pair = reader.duel.names(defender, candidate)
        arm = next(arm for arm, named in names.items() if named == pair)
        saved = json.loads((run / arm / f"{seed}.json").read_text())
        mirrors = saved["mirrors"]
        for mirror in mirrors:
            mirror["names"] = pair
        return mirrors

    monkeypatch.setattr(supervisor, "duel", reader.duel)
    monkeypatch.setattr(supervisor, "_source_head", lambda: _HEAD)
    monkeypatch.setattr(supervisor, "ProcessPoolExecutor", InlinePool)
    monkeypatch.setattr(reader.duel, "control_env", lambda _dirs: (environment(r55), {}))
    monkeypatch.setattr(reader.duel, "candidate_env", lambda arm, _defender, _maps: environment(names[arm]["ex"]))
    monkeypatch.setattr(reader.duel.duel, "play_deal", play_deal)
    reader_path = Path(reader.__file__).resolve()
    reader_sha = hashlib.sha256(reader_path.read_bytes()).hexdigest()
    identity = {"owner": "codex", "path": str(reader_path), "sha256": reader_sha}

    def check_source(head, sha):
        if head != _HEAD or sha != reader_sha:
            raise ValueError("wrong reader source")
        return identity
    monkeypatch.setattr(reader, "_check_source", check_source)
    monkeypatch.setattr(reader.duel, "check_seed_window", lambda seed: None)
    common = dict(root=str(root), source_head=_HEAD, arms=list(reader.duel.DEV_ARMS), kind="duel",
                  first_seed=reader.duel.SEED0, deals=deals, reserved_deals=reader.duel.DEALS,
                  rehearsal=rehearsal, workers=1)
    dispatch = dict(schema=reader.DISPATCH_SCHEMA, **common, reader=dict(identity), names=names, host="test",
                    hold_paths=[str(run / "global.HOLD")])
    dispatch_file = run / "dispatch.json"
    dispatch_sha = _write(dispatch_file, dispatch)
    terminal = supervisor.run_reserved(dispatch_file, dispatch_sha, [])
    assert terminal["status"] == "LANE DONE"
    args = dict(source_head=_HEAD, reader_sha256=reader_sha, dispatch_sha256=dispatch_sha,
                terminal_sha256=hashlib.sha256((root / "terminal.json").read_bytes()).hexdigest(),
                deals=deals, rehearsal=rehearsal)
    return SimpleNamespace(root=root, raw=raw, args=args, terminal=terminal, dispatch=dispatch)


@pytest.fixture
def sealed(cohort, monkeypatch):
    return _seal(cohort[0], monkeypatch, reader.duel.DEALS)


def _observe_raw_reads(sealed, monkeypatch):
    reads = []
    verified = reader._verified

    def observe(path, expected):
        if path.is_relative_to(sealed.raw):
            reads.append(path)
        return verified(path, expected)
    monkeypatch.setattr(reader, "_verified", observe)
    return reads


def test_sealed_mirrors_yield_a_pairwise_comparison_and_reuse_saved_result(sealed, monkeypatch):
    reads = _observe_raw_reads(sealed, monkeypatch)
    result = reader.read_once(sealed.root, **sealed.args)
    assert result["verdict"] == "VALID"
    assert result["outcome"]["A_minus_BD"]["mean"] == 0.5
    assert result["timing"]["A"]["ex"]["calls"]["n"] == 208
    assert len(reads) == len(set(reads)) == 4
    assert reader.read_once(sealed.root, **sealed.args, saved_only=True) == result
    assert reader.read_once(sealed.root, **sealed.args) == result
    assert len(reads) == 4


@pytest.mark.parametrize("change", ("names", "owner", "status", "manifest", "hold", "saved_only"))
def test_bad_handoff_refuses_before_raw_read(sealed, monkeypatch, change):
    reads = _observe_raw_reads(sealed, monkeypatch)
    if change == "names":
        sealed.dispatch["names"]["A"]["ex"] = "wrong"
    elif change == "owner":
        sealed.dispatch["reader"]["owner"] = "claude"
    elif change == "status":
        sealed.terminal["status"] = "LANE FAILED"
    elif change == "manifest":
        (sealed.raw / "A" / f"{reader.duel.SEED0}.json").unlink()
    elif change == "hold":
        (Path(sealed.dispatch["hold_paths"][0])).touch()
    if change in ("names", "owner"):
        sealed.args["dispatch_sha256"] = sealed.terminal["dispatch_sha256"] = _write(
            sealed.root / "dispatch.json", sealed.dispatch)
    sealed.args["terminal_sha256"] = _write(sealed.root / "terminal.json", sealed.terminal)
    with pytest.raises(ValueError):
        reader.read_once(sealed.root, **sealed.args, saved_only=change == "saved_only")
    assert not reads
    assert not (sealed.root / "readout").exists()


def test_tampered_slot_never_reaches_analysis_and_retains_claim(sealed, monkeypatch):
    def refuse_analysis(*args):
        pytest.fail("analysis entered before all slot commitments were checked")
    monkeypatch.setattr(reader.duel, "analyze", refuse_analysis)
    (sealed.raw / "A" / f"{reader.duel.SEED0 + 1}.json").write_text("{}")
    with pytest.raises(ValueError, match="seal mismatch"):
        reader.read_once(sealed.root, **sealed.args)
    with pytest.raises(ValueError, match="already claimed"):
        reader.read_once(sealed.root, **sealed.args)


def test_rehearsal_validates_slots_without_strength_results(cohort, monkeypatch):
    sealed = _seal(cohort[0], monkeypatch, 1, rehearsal=True)
    result = reader.read_once(sealed.root, **sealed.args)
    assert result["verdict"] == "REHEARSAL_VALID"
    assert "outcome" not in result


def test_hold_added_during_read_leaves_claim_and_stops_before_next_slot(sealed, monkeypatch):
    verified = reader._verified
    reads = []

    def hold_on_first_slot(path, expected):
        value = verified(path, expected)
        if path.is_relative_to(sealed.raw):
            reads.append(path)
            (sealed.root / "READOUT.HOLD").touch()
        return value
    monkeypatch.setattr(reader, "_verified", hold_on_first_slot)
    with pytest.raises(reader.ReadoutHold):
        reader.read_once(sealed.root, **sealed.args)
    assert len(reads) == 1
    assert (sealed.root / "readout").is_dir()
    assert not (sealed.root / "readout" / "receipt.json").exists()
