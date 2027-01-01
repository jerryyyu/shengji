"""Every bot level on the release ``fly.toml`` names, from a process started as the live server is.

A room builds its own bot at each level and plays a round.  Advanced is the release's bot; Standard and
Beginner are that bot with their own scorer playing the cards.  The server opens a room on the release's bot
when the scorer does not load, so each play is checked to be the scorer's own.

The iOS app's offline bot, staged from the same packages as its build stages them, then chooses exactly what
a live room chose at each level, with every wall-clock limit lifted on both sides.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import test_decision_replay as decisions
from shengji.ai import belief_numpy
from shengji.eval import served_config
from shengji.served_release import served_release
from shengji.train import relaxed_play

SERVER = Path(__file__).resolve().parents[1]
PYBOT = SERVER.parent / "web" / "ios" / "pybot"
sys.path.insert(0, str(PYBOT))
import belief_bundle  # noqa: E402
import bridge_harness  # noqa: E402
import offline_bot  # noqa: E402

PACKAGES = os.environ.get("SHENGJI_RELEASE_PACKAGE_DIR")
SUFFIX = {
    "advanced": "",
    "standard": f"-{relaxed_play.casual_suffix()}",
    "beginner": "-" + relaxed_play.casual_suffix(tau=relaxed_play.BEGINNER_TAU, delta=relaxed_play.BEGINNER_DELTA),
}
PLAY = """
import asyncio, json, random, sys
from collections import Counter
from pathlib import Path
from shengji.api import server
from shengji.engine.game import Game

level, log_dir = sys.argv[1:]
server.DEAL_DELAY = server.BOT_DELAY = server.DECLARE_GRACE = 0.0
commit, plays = server._commit_bot_turn, Counter()


def counted(room, prepared):
    acted = commit(room, prepared)
    snapshot = prepared.decision.snapshot
    if acted and snapshot.phase == "play":
        plays[snapshot.bot_copy.last_decision_record["schema"]] += 1
    return acted


async def main():
    room = server.Room(code="LEVL", game=Game(random.Random(5)), bot_seed=13, bot_level=level, log_dir=Path(log_dir),
                       seats=[server.Seat(str(seat), is_bot=True) for seat in range(4)])
    room.game.start_round()
    room.index_round()
    await server.run_deal(room)
    await room.bot_task
    return room.bot.policy_name, room.round.phase


server._commit_bot_turn = counted
name, phase = asyncio.run(main())
print(json.dumps({"name": name, "phase": phase, "plays": plays}))
"""


def _packages(level) -> Path:
    """The package directory, holding what ``level`` needs."""
    if PACKAGES is None:
        pytest.skip("set SHENGJI_RELEASE_PACKAGE_DIR to a directory holding the release's packages")
    scorer = Path(PACKAGES) / relaxed_play.CASUAL_PACKAGE
    if level != "advanced" and not scorer.exists():
        if os.environ.get("SHENGJI_REQUIRE_PV_PACKAGE") == "1":
            pytest.fail(f"{scorer} is missing")
        pytest.skip(f"{scorer} is missing")
    return Path(PACKAGES)


@pytest.mark.parametrize("level", SUFFIX)
def test_a_room_at_each_level_plays_the_release(level, tmp_path):
    packages = _packages(level)
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("SHENGJI_BOT", "SHENGJI_PV_", "SHENGJI_CWV_"))}
    env.update(SHENGJI_RELEASE="57", SHENGJI_MODEL_DIR=str(packages),
               SHENGJI_RELAXED_SF_CKPT=str(packages / relaxed_play.CASUAL_PACKAGE),
               SHENGJI_LOG_DIR=str(tmp_path), SHENGJI_DATA_DIR=str(tmp_path))
    played = subprocess.run([sys.executable, "-c", PLAY, level, str(tmp_path)], cwd=SERVER, env=env,
                            capture_output=True, text=True, check=False, timeout=600)
    assert played.returncode == 0, played.stderr[-3000:]
    result = json.loads(played.stdout.splitlines()[-1])
    release = served_release(env)
    assert release is not None and result["name"] == release.name + SUFFIX[level]
    assert result["phase"] == "round_end"
    schema = "pv-search-decision-v1" if level == "advanced" else relaxed_play.RECORD_SCHEMA
    print(level, result["plays"])
    assert result["plays"].get(schema, 0) >= 40, result["plays"]


@pytest.fixture
def unhurried(monkeypatch):
    """No wall clock decides in this process, and its environment is put back."""
    saved, build = dict(os.environ), served_config.build_served_bot

    def lifted(*args, **kwargs):
        name, bot = build(*args, **kwargs)
        decisions.replay._lift(bot)
        return name, bot

    monkeypatch.setattr(belief_numpy, "PREP_SECONDS", belief_numpy.PREP_SECONDS)
    monkeypatch.setattr(served_config, "build_served_bot", lifted)
    yield
    os.environ.clear()
    os.environ.update(saved)


@pytest.mark.usefixtures("unhurried")
@pytest.mark.parametrize("level", SUFFIX)
def test_the_offline_bot_plays_as_a_live_room(level, tmp_path):
    packages, config = _packages(level), SERVER.parent / "fly.toml"
    app = tmp_path / "app"
    (app / "models").mkdir(parents=True)
    (app / "releases").mkdir()
    shutil.copy(config, app)
    shutil.copy(SERVER / "releases" / "r57.json", app / "releases")
    settings = belief_bundle.served_settings(app / "fly.toml", app / "releases")
    # Advanced needs no scorer: naming a package already staged adds nothing
    extra = (relaxed_play.CASUAL_PACKAGE if level != "advanced"
             else Path(settings["SHENGJI_PV_CKPT"]).name)
    belief_bundle.stage_models(settings, PYBOT / "MANIFEST.sha256", packages, dest=app / "models", casual=extra)

    room_bot = bridge_harness.served_bot_factory(str(app), str(tmp_path / "room"), seed=13)
    wrapped = {} if level == "advanced" else {"standard": (offline_bot.standard_package(str(app)), 13), "level": level}
    records, _ = bridge_harness.record_session(41_000, 1, {"startLevel": None, "throws": False}, room_bot, **wrapped)

    identity = json.loads(offline_bot.init(str(app), str(tmp_path / "phone"), 13))
    release = served_release({"SHENGJI_RELEASE": "57"})
    assert release is not None and identity["matches_fly_toml"]
    assert identity["levels"][level] == release.name + SUFFIX[level]
    chosen, worked = [], 0
    for index, record in enumerate(records):
        token = f"t{index}"
        settled = [[f"t{index - 1}", True]] if index else []
        request = {**record["request"], "level": level, "token": token, "settle": settled}
        answer = json.loads(offline_bot.call("decide", json.dumps([json.dumps(request)])))
        chosen.append(answer["cards"])
        searched = offline_bot._SESSIONS[level]["pending"][token]["bot"]
        worked += bridge_harness.worked(searched, record["request"]["kind"])
    assert chosen == [record["cards"] for record in records]
    assert len(records) > 100 and worked >= 30
