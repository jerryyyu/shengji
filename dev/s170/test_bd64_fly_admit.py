import json
from pathlib import Path
import subprocess
import sys
import tomllib

import pytest

import bd64_fly_admit


@pytest.mark.parametrize("override", [{}, {"cpu_kind": "shared"}, {"cpus": 2}, {"memory_mb": 1024}])
def test_guest_inventory_admission_matches_served_cpu(tmp_path, override):
    with (Path(__file__).resolve().parents[2] / "fly.toml").open("rb") as config:
        vm, = tomllib.load(config)["vm"]
    kind, cpus = vm["size"].split("-")
    served = dict(cpu_kind=kind, cpus=int(cpus.removesuffix("x")), memory_mb=vm["memory_mb"])
    guest = dict(served, **override)
    machine = dict(
        id="123abc", state="started", region="ewr",
        image_ref=dict(digest=bd64_fly_admit.IMAGE),
        config=dict(guest=guest, auto_destroy=True, restart={"policy": "no"},
                    init={"cmd": ["/bin/sleep", "3600"]}),
    )
    inventory = tmp_path / "inventory.json"
    inventory.write_text(json.dumps([machine]))
    result = subprocess.run(
        [sys.executable, "-IB", bd64_fly_admit.__file__, str(inventory), machine["id"]],
        capture_output=True, text=True,
    )
    if override:
        assert result.returncode and result.stdout == ""
        assert "guest image, identity, geometry or state differs" in result.stderr
    else:
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout)["guest"] == served
