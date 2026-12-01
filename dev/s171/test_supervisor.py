from concurrent.futures import Future
import fcntl
import json

import pytest

from dev.s171 import supervisor as sup


class InlinePool:
    """Run the worker path deterministically without model packages or spawned workers."""
    def __init__(self, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def submit(self, _bounded, worker, index, slots, ctx, _seconds):
        future = Future()
        try:
            future.set_result(worker(index, slots, ctx))
        except Exception as exc:
            future.set_exception(exc)
        return future


@pytest.fixture
def setup(tmp_path, monkeypatch):
    dev = sup.duel
    monkeypatch.setattr(sup, "_source_head", lambda: "a" * 40)
    monkeypatch.setattr(dev, "check_seed_window", lambda seed0: None)
    monkeypatch.setattr(sup, "ProcessPoolExecutor", InlinePool)
    monkeypatch.setattr(dev, "_SIDES", {})
    names = {arm: {"def": "R55", "ex": arm} for arm in dev.DEV_ARMS}

    def side(name):
        return {"SHENGJI_BOT": name, "SHENGJI_FAST": "1" if dev.fast.is_active() else "0"}

    monkeypatch.setattr(dev, "control_env", lambda directories: (side("R55"), {}))
    monkeypatch.setattr(dev, "candidate_env", lambda arm, defender, maps: side(arm))
    monkeypatch.setattr(dev.duel, "Side", lambda env: env)
    calls = []
    faults = set()

    def play(seed, _seed0, defender, candidate, *, declare_details):
        assert declare_details
        names = dev.names(defender, candidate)
        pair = names["ex"], seed
        calls.append(pair)
        if pair in faults:
            raise RuntimeError("synthetic worker error")
        return [{"names": names, "mirror": team, "ex_team": team} for team in (0, 1)]

    monkeypatch.setattr(dev.duel, "play_deal", play)
    root = tmp_path / "run"
    dispatch = dict(schema=sup.DISPATCH_SCHEMA, source_head="a" * 40, root=str(root),
                    arms=list(dev.DEV_ARMS), kind="duel", first_seed=dev.SEED0, deals=2,
                    reserved_deals=dev.DEALS, rehearsal=True, workers=1, host="mini",
                    reader=dict(owner="codex", path="/tests/reader.py", sha256="b" * 64),
                    hold_paths=[str(tmp_path / "dispatch.hold")], names=names)
    path = tmp_path / "dispatch.json"

    def run(*, resume=False, sha=None):
        raw = json.dumps(dispatch).encode()
        path.write_bytes(raw)
        return sup.run_reserved(path, sup.digest(raw) if sha is None else sha, [], resume=resume)

    return root, dispatch, calls, faults, run


def test_seals_both_arms_in_paired_order(setup):
    root, dispatch, calls, _, run = setup
    terminal = run()
    assert terminal["status"] == "LANE DONE"
    assert terminal["source_head"] == dispatch["source_head"]
    assert terminal["arms"] == dispatch["arms"]
    assert json.loads((root / "dispatch.json").read_bytes()) == dispatch
    for field, path in (("wiring_sha256", "wiring.json"), ("manifest_sha256", "slot-seals.json")):
        assert terminal[field] == sup.digest((root / path).read_bytes())
    wiring = json.loads((root / "wiring.json").read_bytes())
    assert wiring["names"] == dispatch["names"]
    assert wiring["overrides"] == {arm: list(sup.duel.ARMS[arm]) for arm in sup.duel.DEV_ARMS}
    seals = json.loads((root / "slot-seals.json").read_bytes())
    assert list(calls) == [(arm, seed) for seed in range(sup.duel.SEED0, sup.duel.SEED0 + 2)
                          for arm in sup.duel.DEV_ARMS]
    for arm, seed in calls:
        assert sup.digest((root / "slots" / arm / f"{seed}.json").read_bytes()) == seals[arm][str(seed)]
    with pytest.raises(ValueError, match="cannot resume a sealed"):
        run(resume=True)


def test_fault_preserves_completed_shards_and_rejects_rebinding(setup):
    root, dispatch, calls, faults, run = setup
    faults.add(("A", sup.duel.SEED0))
    with pytest.raises(RuntimeError, match="synthetic worker error"):
        run()
    assert json.loads((root / "terminal.json").read_bytes())["status"] == "FAULT"
    assert not (root / "slot-seals.json").exists()
    path = root / "slots" / "BD" / f"{sup.duel.SEED0}.json"
    raw = path.read_bytes()
    dispatch["host"] = "other-host"
    with pytest.raises(ValueError, match="cannot resume another dispatch"):
        run(resume=True)
    dispatch["host"] = "mini"
    path.write_bytes(raw + b" ")
    with pytest.raises(ValueError, match="changed since it was first sealed"):
        run(resume=True)
    path.write_bytes(raw)
    faults.clear()
    result = run(resume=True)
    assert result["status"] == "LANE DONE"
    assert path.read_bytes() == raw
    assert calls.count(("BD", sup.duel.SEED0)) == 1
    assert calls.count(("A", sup.duel.SEED0)) == 2


def test_output_lock_refuses_overlap(setup):
    root, _, calls, faults, run = setup
    faults.add(("BD", sup.duel.SEED0))
    with pytest.raises(RuntimeError):
        run()
    with (root / "supervisor.lock").open("rb+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(BlockingIOError):
            run(resume=True)
    assert len(calls) == 1


def test_hold_and_dispatch_mismatch_stop_before_workers(setup):
    root, dispatch, calls, _, run = setup
    hold = root.parent / "dispatch.hold"
    hold.touch()
    with pytest.raises(ValueError, match="dispatch HOLD"):
        run()
    assert not root.exists()
    hold.unlink()
    with pytest.raises(ValueError, match="dispatch seal mismatch"):
        run(sha="c" * 64)
    assert not root.exists()
    dispatch["source_head"] = "c" * 40
    with pytest.raises(ValueError, match="checkout head"):
        run()
    assert not root.exists()
    dispatch["source_head"] = "a" * 40
    dispatch["names"]["A"]["ex"] = "other-bot"
    with pytest.raises(ValueError, match="live policy names disagree"):
        run()
    assert not (root / "slots").exists() and not calls
