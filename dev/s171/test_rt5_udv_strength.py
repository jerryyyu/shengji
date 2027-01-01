import asyncio
from collections import Counter
import copy
import json
import os
from pathlib import Path
import socket
import weakref
from time import perf_counter

import pytest
from shengji.engine import fast

import rt5_udv_strength as strength
import rt5_udv_strength_packet as packet


@pytest.mark.parametrize(("shards", "full_w64"), [(None, False), ([1, 1], True)])
def test_strength_collect_scores_paired_room_modes_with_pinned_bots(monkeypatch, tmp_path, shards, full_w64):
    if not fast.is_active():
        pytest.skip("the sealed strength producer requires the compiled engine")
    srv = strength.room.srv
    pair = os.environ.get("S208_RT5_PAIR")
    inputs = os.environ.get("S208_R55_INPUTS")
    if not hasattr(srv, "ASYNC_DEAL_DECLARES") or not pair or not inputs:
        pytest.skip("requires async declaration and the pinned RT5/R55 fixtures")
    sides = strength.build_sides([Path(item) for item in inputs.split(os.pathsep)],
                                 json.loads(Path(pair).read_bytes()), include_full_w64=full_w64)
    monkeypatch.setattr(srv, "DEAL_DELAY", 0)
    count = sum(shards) if shards else 1
    clock_samples = []

    def wall_clock():
        value = perf_counter()
        clock_samples.append(value)
        return value

    assert strength.perf_counter is perf_counter
    monkeypatch.setattr(strength, "perf_counter", wall_clock)

    async def capture():
        return [row async for row in strength.collect(sides, 23, count, tmp_path, tmp_path / "HOLD")]

    records = asyncio.run(capture())
    waits = [record["row"]["defender_drain_seconds"] for record in records if record["mode"] == "async"]
    assert all(room_waits and all(seconds > 0 for seconds in room_waits) for room_waits in waits)
    assert [seconds for room_waits in waits for seconds in room_waits] == [
        end - start for start, end in zip(clock_samples[::2], clock_samples[1::2], strict=True)
    ]
    assert [(r["mode"], r["row"]["mirror"]) for r in records[:4]] == [
        ("sync", 0), ("sync", 1), ("async", 0), ("async", 1)]
    assert ("sync_full_w64" in {r["mode"] for r in records}) is full_w64
    assert len({r["row"]["deal_key"] for r in records}) == count
    assert sides["async"].name != sides["sync"].name
    assert all(r["row"]["names"] == {"def": sides["incumbent"].name, "ex": sides[r["mode"]].name}
               for r in records)
    assert all(r["outcome"]["winner_team"] in (0, 1) and r["outcome"]["level_change"] >= 0
               for r in records)
    assert all(len(r["bury"]["cards"]) == 8 and r["plays"] for r in records)

    report = strength.summarize(records, sides, 23, count)
    assert report["paired_delta"]["n"] == count
    assert report["changed_declares"]["total"] == 2 * count
    if full_w64:
        assert sides["sync_full_w64"] is sides["async"]
        assert report["work"]["sync_full_w64"]["ex"]["async_declare_tasks"] == 0
        assert report["vs_full_w64"]["paired_delta"]["n"] == count
        assert report["vs_full_w64"]["changed_declares"]["total"] == 2 * count
        missing_control = [row for row in records if row["mode"] != "sync_full_w64"]
        with pytest.raises(ValueError, match="incomplete paired"):
            strength.summarize(missing_control, sides, 23, count)
    assert report["work"]["async"]["ex"]["async_declare_tasks"] > 0
    cadence = report["cadence"]
    assert cadence["defender_wait"]["total_async_rooms"] == 2 * count
    assert cadence["card_gaps"]["async"]["n"] == 2 * count * (4 * strength.room.HAND_SIZE - 1)
    assert cadence["admitted_compute"]["async"]["ex"]["n"] == report["work"]["async"]["ex"]["async_declare_tasks"]
    bad = copy.deepcopy(records)
    bad[0]["row"]["defender_drain_seconds"] = [0.01]
    with pytest.raises(ValueError, match="invalid mixed-room"):
        strength.summarize(bad, sides, 23, count)
    for mode in ("sync", "async"):
        opponent = report["work"][mode]["def"]
        assert opponent["superseded_admissions"] == opponent["older_hand_commits"] == 0
    assert all(row["row"]["async_declare_tasks"]["def"] == 0 for row in records)
    if shards is None:
        run_deal = srv.run_deal

        async def flag_off(room):
            with monkeypatch.context() as override:
                override.setattr(srv, "ASYNC_DEAL_DECLARES", False)
                return await run_deal(room)

        with monkeypatch.context() as override:
            override.setattr(srv, "run_deal", flag_off)
            flag_off_rows = asyncio.run(capture())
        with pytest.raises(ValueError, match="room tasks differ|no async candidate"):
            strength.summarize(flag_off_rows, sides, 23, count)
    wrong = copy.deepcopy(records)
    wrong[0]["row"]["names"]["ex"] = sides["async"].name
    with pytest.raises(ValueError, match="reserved comparison"):
        strength.summarize(wrong, sides, 23, count)
    assert all(side["played_turns"] for mode in report["work"].values() for side in mode.values())
    bad = copy.deepcopy(records)
    bad[-1]["outcome"]["level_change"] += 1
    with pytest.raises(ValueError, match="engine scoring"):
        strength.summarize(bad, sides, 23, count)
    with pytest.raises(ValueError, match="incomplete paired"):
        strength.summarize(records[:-1], sides, 23, count)


    faulted = copy.deepcopy(records)
    faulted[-1]["plays"][0]["belief_fallback"] = True
    invalid = strength.summarize(faulted, sides, 23, count, max_play_fault_share=0)
    assert invalid["verdict"] == "DEV_INVALID"
    assert "paired_delta" not in invalid

    root = tmp_path.resolve()
    window = "udv-strength-fixture"
    monkeypatch.setattr(packet.seeds, "load", lambda _: {
        "windows": [{"name": window, "purpose": "screen", "seed0": 23,
                     "clusters": count, "span": [23, 23 + count]}]
    })
    reader = Path(packet.__file__).resolve()
    plan = dict(root=str(root), host=socket.gethostname(), seed0=23, deals=count, window=window,
                reader=dict(name="codex", path=str(reader), sha256=packet._sha(reader)),
                producer_sha256=packet._sha(Path(strength.__file__)),
                room_sha256=packet._sha(Path(strength.room.__file__)),
                runtime_sha256=packet._sha(Path(srv.__file__)),
                pair_path=str(Path(pair).resolve()), pair_sha256=packet._sha(Path(pair)),
                package_dirs=inputs.split(os.pathsep), deal_delay_seconds=0.05,
                bar=dict(lb95_min=-100, max_play_fault_share=1))
    if shards:
        plan["shards"] = shards
    if full_w64:
        plan["bar"]["full_w64_lb95_min"] = 100
    reservation = root / "reservation.json"
    reservation.write_text(json.dumps(plan))
    reservation_sha = packet._sha(reservation)

    async def replay(replay_sides, seed, length, _scratch, _hold, *, start):
        assert srv.DEAL_DELAY == plan["deal_delay_seconds"]
        assert replay_sides.keys() == sides.keys()
        for row in records:
            if seed + start <= row["seed"] < seed + start + length:
                yield dict(row, deal_delay_seconds=srv.DEAL_DELAY)

    monkeypatch.setattr(strength, "collect", replay)
    monkeypatch.setattr(srv, "DEAL_DELAY", 0.2)
    if shards:
        digests = [asyncio.run(packet.capture(root, reservation_sha, index=0))]
        with pytest.raises(ValueError, match="one terminal seal"):
            packet.seal_shards(root, reservation_sha, digests)
        assert not (root / "terminal.json").exists()
        with pytest.raises(FileExistsError):
            asyncio.run(packet.capture(root, reservation_sha, index=0))
        digests.append(asyncio.run(packet.capture(root, reservation_sha, index=1)))
        with pytest.raises(ValueError, match="size or seal differs"):
            packet.seal_shards(root, reservation_sha, digests[::-1])
        terminal_sha = packet.seal_shards(root, reservation_sha, digests)
        tapes = [root / f"shard-{index:05d}" / "rooms.jsonl" for index in range(2)]
    else:
        terminal_sha = asyncio.run(packet.capture(root, reservation_sha))
        tapes = [root / "rooms.jsonl"]
    with pytest.raises(ValueError, match="another reader"):
        packet.read(root, reservation_sha, terminal_sha, "other")
    hold = root / "READOUT.HOLD"
    hold.touch()
    with pytest.raises(ValueError, match="HOLD"):
        packet.read(root, reservation_sha, terminal_sha, "codex")
    hold.unlink()
    assert not (root / "readout").exists()
    pooled = packet.read(root, reservation_sha, terminal_sha, "codex")
    assert pooled["verdict"] == "PASS"
    if full_w64:
        assert pooled["vs_full_w64"] == dict(report["vs_full_w64"], verdict="FAIL")
        assert pooled["both_strength_bars_pass"] is False
    else:
        assert "both_strength_bars_pass" not in pooled
    assert pooled["deal_delay_seconds"] == 0.05
    assert srv.DEAL_DELAY == 0.2
    assert pooled["paired_delta"] == report["paired_delta"]
    for tape in tapes:
        tape.unlink()
    assert packet.read(root, reservation_sha, terminal_sha, "codex") == pooled


def test_direct_duel_pool_and_mirrored_score(monkeypatch, tmp_path):
    pair = os.environ.get("S208_RT5_PAIR")
    inputs = os.environ.get("S208_R55_INPUTS")
    if not fast.is_active() or not pair or not inputs:
        pytest.skip("requires compiled room and pinned RT5 fixtures")
    _, baseline = strength.timing.rt5_envs([Path(p) for p in inputs.split(os.pathsep)],
                                            json.loads(Path(pair).read_bytes()))
    sides = strength.direct_sides(baseline)
    monkeypatch.setattr(strength.room.srv, "DEAL_DELAY", 0)

    async def capture():
        return [r async for r in strength.collect(sides, 23, 1, tmp_path, tmp_path / "HOLD")]

    records = asyncio.run(capture())

    def score():
        return strength.summarize(records, sides, 23, 1, max_play_fault_share=0.0001)

    report = score()
    assert [r["row"]["mirror"] for r in records] == [0, 1]
    expected = sum(r["outcome"]["level_change"] * (1 if r["outcome"]["winner_team"] == i else -1)
                   for i, r in enumerate(records)) / 2
    assert report["direct_levels"]["n"] == 1
    assert report["direct_levels"]["mean"] == report["direct_levels"]["lb95_one_sided"] == expected
    assert report["work"]["async"]["ex"]["async_declare_tasks"] > 0
    for pooled in (True, False):
        attempt = next(a for r in records for a in r["row"]["declare_admissions"]
                       if a["world_pool_reused"] is pooled)
        attempt["world_pool_reused"] = not pooled
        with pytest.raises(ValueError, match="pool binding"):
            score()
        attempt["world_pool_reused"] = pooled
    for team in (0, 1):
        play = next(p for p in records[0]["plays"] if p["seat"] % 2 == team)
        play["belief_fallback"] = True
        assert score()["verdict"] == "DEV_INVALID"
        play["belief_fallback"] = False
    committed = next(a for r in records for a in r["row"]["declare_admissions"] if "commit_seconds" in a)
    with monkeypatch.context() as patch:
        patch.setitem(committed, "commit_seconds", -1)
        with pytest.raises(ValueError, match="commit time"):
            score()
    with monkeypatch.context() as patch:
        patch.setitem(sides["async"].full.env, "SHENGJI_PV_UNIFIED_BURY_VALUE", "0")
        with pytest.raises(ValueError, match="outside declaration"):
            score()
    with pytest.raises(ValueError, match="fault ceiling"):
        strength.summarize(records, sides, 23, 1)
    records[0]["row"]["committed_declare_count"] += 1
    with pytest.raises(ValueError, match="commit count"):
        score()


@pytest.mark.parametrize("case", ["duel", "smoke", "timeout"])
def test_direct_packet_sealed_room(monkeypatch, tmp_path, case):
    smoke = case == "smoke"
    _inject_timeout(monkeypatch, case)
    packages = os.environ.get("S217_PACKAGES")
    if not fast.is_active() or not packages:
        pytest.skip("requires compiled room and R57 packages")
    if directory := os.environ.get("S217_FIXTURE_RELEASES"):
        monkeypatch.setattr(packet.releases, "RELEASES_DIR", Path(directory))
    root = tmp_path.resolve()
    reader = Path(packet.__file__).resolve()
    window = "direct-room-smoke-fixture" if smoke else "s217-c2-23"
    seed = 23
    if smoke:
        monkeypatch.setattr(packet, "SMOKE_SEED0", seed)
        monkeypatch.setattr(packet, "SMOKE_WINDOW", window)
    plan = {
        "root": str(root), "host": socket.gethostname(), "window": window, "seed0": seed, "deals": 1,
        "reader": {"name": "codex", "path": str(reader), "sha256": packet._sha(reader)},
        "producer_sha256": packet._sha(Path(strength.__file__)),
        "room_sha256": packet._sha(Path(strength.room.__file__)),
        "runtime_sha256": packet._sha(Path(strength.room.srv.__file__)),
        "direct_release": 57, "manifest_sha256": packet._sha(packet.releases.manifest_path(57)),
        "package_dirs": [packages], "deal_delay_seconds": 0.2, "workers": 1, "shards": [1],
        "bar": {"lb95_min": -0.010, "max_play_fault_share": 0.0001}, "lower_bound": "lb95_one_sided",
    }
    if smoke:
        plan["smoke"] = True
        del plan["bar"], plan["lower_bound"]
    purpose = "other" if smoke else "screen"
    monkeypatch.setattr(packet.seeds, "load", lambda _: {
        "windows": [{"name": window, "purpose": purpose, "seed0": seed, "clusters": 1,
                     "span": [seed, seed + 1]}]
    })
    reservation = root / "reservation.json"
    reservation.write_text(json.dumps(plan))
    pin = packet._sha(reservation)
    with pytest.raises(ValueError, match=r"reserved R57 smoke|complete R57"):
        packet._reservation(root, pin)
    monkeypatch.setattr(packet, "DIRECT_SEED0", seed)
    monkeypatch.setattr(packet, "DIRECT_DEALS", 1)
    monkeypatch.setattr(packet, "SMOKE_DEALS", 1)
    with pytest.raises(ValueError, match="seal differs"):
        packet._sides({**plan, "manifest_sha256": "0" * 64})
    with pytest.raises(ValueError, match="incomplete local"):
        packet._sides({**plan, "package_dirs": [str(root)]})
    shard = asyncio.run(packet.capture(root, pin, index=0))
    with pytest.raises(FileExistsError):
        asyncio.run(packet.capture(root, pin, index=0))
    terminal = packet.seal_shards(root, pin, [shard])
    tape = root / "shard-00000" / "rooms.jsonl"
    assert json.loads((root / "terminal.json").read_bytes())["rooms"] == 2

    class Plays(list):
        pass

    summarize = strength._summarize
    released = []

    def track(records):
        first = next(records)
        first["plays"] = Plays(first["plays"])
        reference = weakref.ref(first["plays"])
        yield first
        del first
        yield from records
        # Check before the scorer returns and releases its pairing table.
        released.append(reference() is None)

    def observed(records, *args, **kwargs):
        return summarize(track(records), *args, **kwargs)

    with monkeypatch.context() as scoped:
        scoped.setattr(strength, "_summarize", observed)
        result = packet.read(root, pin, terminal, "codex")
    assert released == [True]
    _check_direct_result(case, result, tape, plan, seed)
    tape.unlink()
    assert packet.read(root, pin, terminal, "codex") == result


def _inject_timeout(monkeypatch, case):
    if case == "timeout":
        event = strength.RoundEvidence.event

        def timed_out(self, kind, fields, bot):
            if kind == "play" and not self.plays:
                decision = {"schema": "pv-search-fallback-v1", "work_complete": False,
                            "reason": "budget", "elapsed_seconds": 3.01,
                            "model_ids": fields["decision"]["model_ids"]}
                fields = dict(fields, decision=decision)
            event(self, kind, fields, bot)

        monkeypatch.setattr(strength.RoundEvidence, "event", timed_out)


def _check_direct_result(case, result, tape, plan, seed):
    if case == "smoke":
        assert set(result) == {"rooms", "room_wall_s", "rooms_per_worker_minute", "work"}
        assert len(result["room_wall_s"]) == 2
        assert result["rooms_per_worker_minute"] == 120 / sum(result["room_wall_s"])
        for side in result["work"].values():
            assert side["played_turns"] > 0
            assert side["play_budget_share"]["max"] == side["play_elapsed_s"]["max"] / 3
            assert side["belief_observed"] + side["belief_unobserved"] == side["played_turns"]
        records = [json.loads(line) for line in tape.read_bytes().splitlines()]
        sides = packet._sides(plan)
        assert sum(w["bury_belief_observed"] for w in result["work"].values()) == 2
        for record in records:
            team = "ex" if record["bury"]["seat"] % 2 == record["row"]["mirror"] else "def"
            work = record["bury"]["receipt"]["work"]
            assert work["belief_fallbacks"] == 0
            for value, key in [(1, "bury_belief_fallbacks"), (None, "bury_belief_unobserved")]:
                work["belief_fallbacks"] = value
                measured = strength.summarize_smoke(records, sides, (seed, 1))["work"]
                assert measured[team][key] == 1
                assert sum(w[key] for w in measured.values()) == 1
            work["belief_fallbacks"] = 0
        play = records[0]["plays"][0]
        side = "ex" if play["seat"] % 2 == records[0]["row"]["mirror"] else "def"
        play.update(fallback=True, belief_fallback=None, elapsed_s=3)
        faulted = strength.summarize_smoke(records, sides, (seed, 1))["work"][side]
        assert faulted["play_fallbacks"] >= 1
        assert faulted["belief_unobserved"] >= 1
        assert faulted["play_elapsed_s"]["max"] >= 3
        play["elapsed_s"] = float("nan")
        with pytest.raises(ValueError, match="smoke play time"):
            strength.summarize_smoke(records, sides, (seed, 1))
    elif case == "timeout":
        assert result["verdict"] == "DEV_INVALID"
        assert "direct_levels" not in result
        work = result["work"]["async"]
        assert sum(side["belief_unobserved"] for side in work.values()) == 2
        assert sum(side["play_fallbacks"] for side in work.values()) == 2
        assert all(side["played_turns"] > 1 for side in work.values())
    else:
        assert result["direct_levels"]["n"] == 1
        assert result["verdict"] == ("PASS" if result["direct_levels"]["lb95_one_sided"] > -0.010 else "FAIL")
        assert result["manifest_sha256"] == plan["manifest_sha256"]


def test_unobserved_belief_blocks_strength_even_below_fault_ceiling():
    work = Counter(played_turns=20000, play_fallbacks=1, belief_fallbacks=2)
    assert not strength._invalid_play_work(work, 0.0001)
    assert strength._invalid_play_work(work + Counter(play_fallbacks=2), 0.0001)
    assert strength._invalid_play_work(work + Counter(belief_fallbacks=1), 0.0001)
    assert strength._invalid_play_work(work + Counter(belief_unobserved=1), 0.0001)


def test_direct_verdict_uses_strict_one_sided_bound():
    levels = {"n": 3920, "lb95_one_sided": -0.010, "ci95": [-0.02, 0.02]}
    assert packet._direct_verdict(levels, 3920, -0.010) == "FAIL"
    levels["lb95_one_sided"] = -0.00999
    assert packet._direct_verdict(levels, 3920, -0.010) == "PASS"
    with pytest.raises(ValueError, match="paired direct"):
        packet._direct_verdict(levels, 3921, -0.010)
    for bad in (float("nan"), float("inf"), False):
        with pytest.raises(ValueError, match="paired direct"):
            packet._direct_verdict({**levels, "lb95_one_sided": bad}, 3920, -0.010)


def test_smoke_plan_requires_the_full_distinct_workload():
    plan = {
        "direct_release": 57, "seed0": 3217020000, "deals": 16, "workers": 16,
        "window": "s217-c2-3217020000", "shards": [1] * 16, "deal_delay_seconds": 0.2,
    }
    packet._validate_smoke_plan(plan)
    for change in (
        {"direct_release": 56}, {"workers": 4}, {"shards": [4] * 4}, {"seed0": 3217000000},
        {"deal_delay_seconds": 0.05}, {"bar": {}}, {"lower_bound": "lb95_one_sided"},
    ):
        with pytest.raises(ValueError, match="reserved R57 smoke"):
            packet._validate_smoke_plan({**plan, **change})


def test_direct_screen_matches_registered_window_and_smoke_load():
    plan = {
        "direct_release": 57, "seed0": 3217000000, "deals": 3920, "workers": 16,
        "window": "s217-c2-3217000000", "shards": [10] * 392, "deal_delay_seconds": 0.2,
        "bar": {"lb95_min": -0.010, "max_play_fault_share": 0.0001}, "lower_bound": "lb95_one_sided",
    }
    assert packet._validate_mode(plan) is False
    for change in (
        {"workers": 4}, {"workers": 17}, {"workers": 16.0}, {"shards": [3920]}, {"shards": None},
        {"seed0": 3217020000}, {"window": "s217-c2-3217020000"}, {"deal_delay_seconds": 0.05},
    ):
        with pytest.raises(ValueError, match="registered screen"):
            packet._validate_mode({**plan, **change})


@pytest.mark.parametrize("key", ["SHENGJI_PV_SERVING_BUDGET_SECONDS", "SHENGJI_PV_BURY_SERVING_BUDGET_SECONDS"])
def test_direct_screen_rejects_budget_drift(monkeypatch, tmp_path, key):
    manifest = packet.releases.manifest_path(57)
    packages = json.loads(manifest.read_bytes())["packages"]
    monkeypatch.setattr(packet.releases, "package_paths", lambda *_: packages)
    monkeypatch.setattr(packet.releases, "local_env", lambda *_: {**packet.releases.load(57)["env"], key: "4"})
    plan = {"direct_release": 57, "manifest_sha256": packet._sha(manifest), "package_dirs": [str(tmp_path)]}
    with pytest.raises(ValueError, match="three-second R57"):
        packet._sides(plan)


@pytest.mark.parametrize("stage", ["capture", "read"])
@pytest.mark.parametrize("fault", ["fast", "close", "play", "nonfinite"])
def test_direct_observed_pace_before_seal_and_score(tmp_path, monkeypatch, stage, fault):
    root = tmp_path.resolve()
    plan = {"host": socket.gethostname(), "direct_release": 57, "reader": {"name": "codex"},
            "seed0": 23, "deals": 1, "deal_delay_seconds": 0.2, "bar": {"max_play_fault_share": 0.0001}}
    monkeypatch.setattr(packet, "_reservation", lambda *_: plan)
    monkeypatch.setattr(packet, "_sides", lambda _: {})
    monkeypatch.setattr(packet.timing.fast, "is_active", lambda: True)
    monkeypatch.setattr(packet.timing, "_gelu_float32", object())
    row = {"card_gaps": [0.2] * 99, "first_card_to_declare_close": 20, "first_card_to_play": 21}
    record = {"seed": 23, "deal_delay_seconds": 0.2, "row": row}
    other = copy.deepcopy(record)
    if fault == "fast":
        # Preserve the total while one frame is rushed.
        row["card_gaps"][:2] = [0.05, 0.35]
    elif fault == "close":
        row["first_card_to_declare_close"] = 19
    elif fault == "play":
        row["first_card_to_play"] = 19.9
    else:
        row["first_card_to_play"] = float("inf")

    async def collect(*args, **kwargs):
        yield other
        yield record

    monkeypatch.setattr(strength, "collect", collect)
    pin = "a" * 64
    if stage == "capture":
        with pytest.raises(ValueError, match="publication"):
            asyncio.run(packet.capture(root, pin))
        assert not (root / "terminal.json").exists()
        return

    def score(records, *args, **kwargs):
        list(records)
        pytest.fail("invalid room reached scoring")

    monkeypatch.setattr(strength, "summarize", score)
    tape = root / "rooms.jsonl"
    tape.write_text("".join(json.dumps(r) + "\n" for r in (other, record)))
    terminal = root / "terminal.json"
    terminal.write_text(json.dumps({"status": "LANE DONE", "reservation_sha256": pin, "rooms": 2,
                                    "bytes": tape.stat().st_size, "tape_sha256": packet._sha(tape)}))
    with pytest.raises(ValueError, match="publication"):
        packet.read(root, pin, packet._sha(terminal), "codex")
    assert not (root / "readout/result.json").exists()


def test_direct_observed_pace_allows_delays_but_requires_every_interval():
    plan = {"direct_release": 57, "deal_delay_seconds": 0.2}
    row = {"card_gaps": [0.2] * 98 + [0.6], "first_card_to_declare_close": 21, "first_card_to_play": 22}
    record = {"deal_delay_seconds": 0.2, "row": row}
    packet._check_cadence(plan, record)
    row["card_gaps"].pop()
    with pytest.raises(ValueError, match="publication"):
        packet._check_cadence(plan, record)


@pytest.mark.parametrize("seat", [0, 1])
@pytest.mark.parametrize("wrong", ["value", "prior", "belief", "missing"])
def test_direct_play_rejects_model_drift_before_recording(seat, wrong):
    from types import SimpleNamespace

    manifest = packet.releases.load(57)
    expected = packet.releases.expected_model_ids(manifest)
    env = {key: pkg["sha256"] for pkg in manifest["packages"].values() for key in pkg["env_sha256"]}
    sides = {"incumbent": SimpleNamespace(env=env)}
    models = strength._play_models(sides, ("async",))
    assert models == expected["lead"] == expected["follow"]
    assert strength._play_models(sides, ("sync", "async")) is None
    evidence = strength.RoundEvidence(play_models=models)
    evidence.bury = {}
    decision = {"played": ["SA"], "worlds": 64, "belief_fallback": False, "model_ids": expected["lead"].copy(),
                "schema": "pv-search-decision-v1", "work_complete": True}
    bot = SimpleNamespace(last_decision_record=decision)
    room = SimpleNamespace(bot=bot, round=None, log_event=lambda kind, **fields: evidence.event(kind, fields, bot))
    strength.room.srv._log_play(room, seat, ["SA"], True, None)
    if wrong == "missing":
        del decision["model_ids"]
    else:
        decision["model_ids"][wrong] = "00000000"
    with pytest.raises(ValueError, match="direct room play model mismatch"):
        strength.room.srv._log_play(room, seat, ["SA"], True, None)
    assert len(evidence.plays) == 1


@pytest.mark.parametrize("change", [
    {"work_complete": None}, {"work_complete": 1}, {"work_complete": False},
    {"schema": "unknown"}, {"schema": "pv-search-fallback-v1"}, {"worlds": 64.0},
])
def test_direct_play_requires_explicit_search_completion(change):
    from types import SimpleNamespace

    models = packet.releases.expected_model_ids(packet.releases.load(57))["lead"]
    evidence = strength.RoundEvidence(play_models=models)
    evidence.bury = {}
    decision = {"played": ["SA"], "worlds": 64, "belief_fallback": False, "model_ids": models,
                "schema": "pv-search-decision-v1", "work_complete": True}
    decision.update(change)
    if decision["work_complete"] is None:
        del decision["work_complete"]
    bot = SimpleNamespace(last_decision_record=decision)
    room = SimpleNamespace(bot=bot, round=None, log_event=lambda kind, **fields: evidence.event(kind, fields, bot))
    with pytest.raises(ValueError, match="direct room play receipt"):
        strength.room.srv._log_play(room, 0, ["SA"], True, None)
    assert not evidence.plays


@pytest.mark.parametrize("extra", [
    {"SHENGJI_PV_SERVING_BUDGET_SECONDS": "30"},
    {"SHENGJI_PV_BURY_SERVING_BUDGET_SECONDS": "15"},
    {"SHENGJI_PV_WORLD_FAST": ""},
    {"SHENGJI_PV_UNIFIED_DECLARE_VALUE": "0"},
])
def test_direct_challenger_only_changes_declaration(monkeypatch, extra):
    config = strength.timing.served_config
    baseline = packet.releases.load(57)["env"]
    monkeypatch.setattr(config, "registry_name", lambda _: "fixture")
    monkeypatch.setitem(config.NAMED_OVERRIDES, "udv", {**config.NAMED_OVERRIDES["udv"], **extra})
    with pytest.raises(ValueError, match="outside declaration"):
        strength._direct_env(baseline)


@pytest.mark.parametrize("field", ["serving_budget_seconds", "bury_serving_budget_seconds"])
@pytest.mark.parametrize("arm", ["incumbent", "async"])
def test_direct_seat_checks_effective_budget(monkeypatch, arm, field):
    models = os.environ.get("S217_PACKAGES")
    if not fast.is_active() or not models:
        pytest.skip("requires compiled room and R57 packages")
    manifest = packet.releases.load(57)
    paths = packet.releases.package_paths(manifest, Path(models))
    baseline = packet.releases.local_env(manifest, paths)
    side = strength.direct_sides(baseline)[arm]
    assert getattr(side.make(13), field) == 3
    original = strength.room.dev.duel.Side.make

    def changed(self, seed):
        bot = original(self, seed)
        setattr(bot, field, 15)
        return bot

    monkeypatch.setattr(strength.room.dev.duel.Side, "make", changed)
    with pytest.raises(ValueError, match="seat budget"):
        side.make(13)
