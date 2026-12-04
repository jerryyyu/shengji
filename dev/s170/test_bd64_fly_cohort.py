from hashlib import sha256
import json
from pathlib import Path

import pytest

import bd64_fly_admit
import bd64_fly_cohort as cohort
import bd64_fly_guest as guest
import bd64_timing as timing
from test_bd64_timing import FixtureSide, TimingFixtureBot


def write(path, obj):
    raw = json.dumps(obj).encode()
    path.write_bytes(raw)
    return sha256(raw).hexdigest()


def machine(index):
    return dict(id=f"{index:04x}", state="started", region="ewr",
                image_ref=dict(digest=bd64_fly_admit.IMAGE),
                config=dict(guest=dict(cpu_kind="performance", cpus=1, memory_mb=2048),
                            auto_destroy=True, restart={"policy": "no"}, init={"cmd": ["/bin/sleep", "3600"]}))


def test_frozen_guest_mapping(tmp_path):
    inventory = [machine(i) for i in range(17)]
    plan = cohort.freeze_map(inventory[::-1], "a"*64, b"{}")
    path = tmp_path / "map.json"
    assert cohort.load_map(path, write(path, plan)) == plan
    assert plan["spans"][-1]["count"] == 4
    with pytest.raises(ValueError, match="digest"):
        cohort.load_map(path, "a"*64)
    for change in (dict(start=6), dict(count=7), dict(machine=plan["spans"][1]["machine"])):
        wrong = dict(plan, spans=[dict(plan["spans"][0], **change), *plan["spans"][1:]])
        with pytest.raises(ValueError, match="span|machine"):
            cohort.load_map(path, write(path, wrong))
    with pytest.raises(ValueError, match="seventeen"):
        cohort.freeze_map(inventory[:-1], "a"*64, b"{}")


def test_declare_budget_allows_faster_and_refuses_either_slow_quantile():
    control = dict(declare=dict(median=1, p90=2), bury=dict(p99=1), play=dict(p90=1, p99=1))
    faster = dict(control, declare=dict(median=0.5, p90=1))
    assert all(cohort.latency_bars(control, faster).values())
    slow_median = dict(control, declare=dict(median=1.16, p90=2))
    assert not cohort.latency_bars(control, slow_median)["declare_median"]
    slow_p90 = dict(control, declare=dict(median=1, p90=2.31))
    assert not cohort.latency_bars(control, slow_p90)["declare_p90"]


def test_steal_checks_intervals_and_coverage():
    clean = [[90, 0, 0, 0, 0, 0, 0, 0, 0], [120, 90, 0, 0, 0, 0, 0, 0, 10]]
    assert cohort.steal(clean, 100, 115) == 0.1
    with pytest.raises(ValueError, match="bracket"):
        cohort.steal(clean, 100, 121)
    with pytest.raises(ValueError, match="interval"):
        cohort.steal([clean[0], [181, *clean[1][1:]]], 100, 115)
    with pytest.raises(ValueError, match="interval"):
        cohort.steal([clean[0], [120, 65, 0, 0, 0, 0, 0, 0, 35]], 100, 115)
    with pytest.raises(ValueError, match="aggregate"):
        cohort.steal([clean[0], [120, 89, 0, 0, 0, 0, 0, 0, 11]], 100, 115)


def test_guest_receipts_to_pooled_cohort(tmp_path, monkeypatch):
    class BuryBot(TimingFixtureBot):
        def decide_declare(self, rnd, seat, final=False):
            self.unified = False
            return super().decide_declare(rnd, seat, final=final)

        def decide_bury(self, rnd, seat):
            self.unified = self.policy_name == "fixture-a-ubv"
            cards = super().decide_bury(rnd, seat)
            if self.unified:
                self.last_bury_record["model_ids"]["value"] = "a"*8
                self.last_bury_record["unified_value"]["package"] = "a"*8
            return cards

    envs = (dict(SHENGJI_BOT="fixture-r55"),
            dict(SHENGJI_BOT="fixture-a-ubv", SHENGJI_PV_UNIFIED_SHA256="a"*64))

    class Side(FixtureSide):
        def __init__(self, env):
            super().__init__(env["SHENGJI_BOT"])

        def make(self, seed):
            return BuryBot(self.name, False)

    source = Path(__file__).resolve().parents[2]
    shards = tmp_path / "shards"
    shards.mkdir()
    map_path = tmp_path / "map.json"
    pair = tmp_path / "pair.json"
    inputs = tmp_path / "models"
    inputs.mkdir()
    packages = {}
    for model in ("UNIFIED", "BELIEF"):
        name = model.lower() + ".npz"
        (inputs / name).touch()
        packages[f"SHENGJI_PV_{model}_CKPT"] = f"/tmp/shengji-bd64/models/{name}"
        packages[f"SHENGJI_PV_{model}_SHA256"] = sha256(b"").hexdigest()
    write(pair, packages)
    bundle = b"fixture bundle"
    bundle_sha = sha256(bundle).hexdigest()
    inventory = [machine(i) for i in range(17)]
    plan = cohort.freeze_map(inventory, bundle_sha, pair.read_bytes())
    map_sha = write(map_path, plan)
    monkeypatch.setenv("FLY_APP_NAME", bd64_fly_admit.APP)
    monkeypatch.setattr(guest, "sys", type("Guest", (), {"platform": "linux"}))
    monkeypatch.setattr(guest.fast, "is_active", lambda: True)
    monkeypatch.setattr(guest.belief_numpy, "_native_erf", object())
    monkeypatch.setattr(guest.releases, "RELEASES_DIR", guest.releases.RELEASES_DIR)
    monkeypatch.setattr(guest.served_config, "FLY_TOML", guest.served_config.FLY_TOML)
    monkeypatch.setattr(timing.duel, "Side", Side)
    monkeypatch.setattr(timing, "rt5_envs", lambda *_: envs)
    monkeypatch.setattr(timing.time, "sleep", lambda _: None)
    for definition, span in zip(inventory, plan["spans"], strict=True):
        machine_id = span["machine"]
        directory = shards / machine_id
        directory.mkdir()
        (directory / "server").mkdir()
        (directory / "server/runs").symlink_to(source / "server/runs")
        (directory / "cohort-map.json").write_bytes(map_path.read_bytes())
        (directory / "bundle.tgz").write_bytes(bundle)
        (directory / "rt5-bury-pair.json").write_bytes(pair.read_bytes())
        monkeypatch.setenv("FLY_MACHINE_ID", machine_id)
        monkeypatch.setattr(guest, "root", directory)
        monkeypatch.setattr(guest, "time", iter([100, 110]).__next__)
        if span["start"] == 0:
            with pytest.raises(ValueError, match="does not own"):
                guest.main(cohort.PHASE, human_turn_seconds=6, start_index=6, count=6, map_sha256=map_sha)
        assert guest.main(cohort.PHASE, human_turn_seconds=6, start_index=span["start"],
                          count=span["count"], map_sha256=map_sha) == 0
        result_sha = guest.digest(directory / "result.json")
        (directory / "producer.done").write_text(
            f"{bundle_sha} {machine_id} {cohort.PHASE} 6 {span['start']} {span['count']} {map_sha} {result_sha} rc=0\n"
        )
        write(directory / "inventory.json", [definition])
        write(directory / "cpu.json", dict(machine=machine_id, samples=[
            [95, 0, 0, 0, 0, 0, 0, 0, 0], [115, 100, 0, 0, 900, 0, 0, 0, 0],
        ]))
    result = cohort.read(shards, map_path, map_sha, [inputs], pair, claim=tmp_path / "read.claim")
    assert result["deals"] == 100 and len(result["shards"]) == 17
    assert result["timing"]["R55"]["play"]["n"] > 100
    with pytest.raises(FileExistsError):
        cohort.read(shards, map_path, map_sha, [inputs], pair, claim=tmp_path / "read.claim")
    last_machine = plan["spans"][-1]["machine"]
    last = shards / last_machine
    cpu_path = last / "cpu.json"
    original = json.loads(cpu_path.read_bytes())
    for machine_id, samples, match in (
        (last_machine, [[95, *([0] * 8)], [115, 89, 0, 0, 0, 0, 0, 0, 11]], "aggregate"),
        (last_machine, [[95, *([0] * 8)], [115, 70, 0, 0, 0, 0, 0, 0, 30]], "interval"),
        (last_machine, [[101, *([0] * 8)], [115, 100, 0, 0, 0, 0, 0, 0, 0]], "bracket"),
        (plan["spans"][0]["machine"], original["samples"], "another guest"),
    ):
        write(cpu_path, dict(machine=machine_id, samples=samples))
        with pytest.raises(ValueError, match=match):
            cohort.read(shards, map_path, map_sha, [inputs], pair)
    write(cpu_path, original)

    terminal_path = last / "producer.done"
    original_terminal = terminal_path.read_text()
    terminal = original_terminal.split()
    terminal[4] = "0"
    terminal_path.write_text(" ".join(terminal) + "\n")
    with pytest.raises(ValueError, match="terminal differs"):
        cohort.read(shards, map_path, map_sha, [inputs], pair)
    terminal_path.write_text(original_terminal)

    directory = shards / plan["spans"][0]["machine"]
    with (directory / "tape.jsonl").open("ab") as stream:
        stream.write(b"{}\n")
    with pytest.raises(ValueError, match="digest"):
        cohort.read(shards, map_path, map_sha, [inputs], pair)
    write(directory / "inventory.json", [dict(inventory[0], region="wrong")])
    with pytest.raises(ValueError, match="geometry"):
        cohort.read(shards, map_path, map_sha, [inputs], pair)
