"""Tests for scripts/check_lifecycle_checklist.py."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "server" / "scripts" / "check_lifecycle_checklist.py"
_spec = importlib.util.spec_from_file_location("check_lifecycle_checklist", SCRIPT)
check = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = check
_spec.loader.exec_module(check)

CHECKLIST = """# Lifecycle checklist

Re-check under `room.lock`.

## 1. Cancel

- `test_sched.py`: `_blocking_room`, as in
  `test_cancel_stops_it`.
- `web/src/restart.test.ts`: `phone(t, { oldHost: true })`, `forgetSeat`.
"""

SCHED = """import pytest

def _blocking_room():
    pass

async def test_cancel_stops_it():
    pass
"""


def _write(repo: Path, path: str, text: str) -> None:
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _write(tmp_path, check.CHECKLIST, CHECKLIST)
    _write(tmp_path, "server/tests/test_sched.py", SCHED)
    _write(tmp_path, "server/tests/test_other.py", "def test_elsewhere():\n    pass\n")
    _write(tmp_path, "web/src/restart.test.ts", "function forgetSeat() {}\n")
    return tmp_path


def test_the_live_checklist_names_only_tests_and_helpers_that_exist():
    assert check.check_names(ROOT) == []


def test_a_checklist_whose_names_all_exist_passes(repo):
    assert check.check_names(repo) == []


def test_a_renamed_test_is_refused(repo):
    _write(repo, "server/tests/test_sched.py", SCHED.replace("test_cancel_stops_it", "test_cancel_stops_it_now"))
    assert check.check_names(repo) == ["test_cancel_stops_it: not defined in test_sched.py"]


def test_a_test_defined_only_in_another_module_than_the_cited_one_is_refused(repo):
    _write(repo, check.CHECKLIST, CHECKLIST.replace("`test_cancel_stops_it`", "`test_elsewhere`"))
    assert check.check_names(repo) == ["test_elsewhere: not defined in test_sched.py"]


def test_a_removed_helper_is_refused(repo):
    _write(repo, "server/tests/test_sched.py", SCHED.replace("_blocking_room", "_blocking"))
    assert check.check_names(repo) == ["_blocking_room: not defined in test_sched.py"]


def test_a_missing_cited_file_and_a_missing_web_name_are_refused(repo):
    (repo / "server/tests/test_sched.py").unlink()
    _write(repo, "web/src/restart.test.ts", "function keepSeat() {}\n")
    problems = check.check_names(repo)
    assert "test_sched.py: no such file" in problems
    assert "forgetSeat: not found in restart.test.ts" in problems


def test_snippets_and_dotted_names_are_not_checked(repo):
    assert all("room.lock" not in p and "oldHost" not in p for p in check.check_names(repo))


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


@pytest.fixture
def branch(repo: Path) -> Path:
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    _write(repo, "server/shengji/api/server.py", "x = 1\n")
    _write(repo, "server/shengji/api/ratings.py", "y = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    _git(repo, "checkout", "-q", "-b", "topic")
    return repo


def _commit(repo: Path, path: str, message: str = "topic") -> None:
    _write(repo, path, "changed\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)


def test_a_server_change_without_a_walk_is_refused(branch):
    _commit(branch, "server/shengji/api/server.py")
    assert check.check_walk(branch, "main", "") == [
        "server/shengji/api/server.py: modified without a lifecycle checklist walk"
    ]


@pytest.mark.parametrize(
    "body",
    [
        "## Lifecycle checklist (`docs/dev/LIFECYCLE_CHECKLIST.md`)\n\n§2: the pump re-reads the round.",
        "Lifecycle checklist §§1 and 6. The test witnesses the real log write.",
        "- **Lifecycle checklist:** none, the change only adds a log line.",
        "- **Lifecycle checklist:** `create_room` crosses no transition.",
        "Lifecycle: none, a log line only",
        "Walked docs/dev/LIFECYCLE_CHECKLIST.md items 2 and 3.",
    ],
)
def test_a_walk_in_the_pr_body_answers_it(branch, body):
    _commit(branch, "server/shengji/api/server.py")
    assert check.check_walk(branch, "main", body) == []


def test_a_walk_in_a_commit_message_answers_it(branch):
    _commit(branch, "server/shengji/api/server.py", "Fix the pump\n\nLifecycle: 2 (round replaced)")
    assert check.check_walk(branch, "main", "") == []


NOT_WALKS = [
    "Lifecycle checklist pending.",
    "I did not walk docs/dev/LIFECYCLE_CHECKLIST.md.",
    "Lifecycle: none",
    "- **Lifecycle checklist:** TODO",
    "## Lifecycle\n\nLater.\n\n## Tests\n\n§2 of the spec is covered.",
]


@pytest.mark.parametrize("text", NOT_WALKS)
def test_a_marker_naming_no_item_and_no_reason_is_refused_in_the_body(branch, text):
    _commit(branch, "server/shengji/api/server.py")
    assert check.check_walk(branch, "main", text) != []


@pytest.mark.parametrize("text", NOT_WALKS)
def test_a_marker_naming_no_item_and_no_reason_is_refused_in_a_commit_message(branch, text):
    _commit(branch, "server/shengji/api/server.py", "Fix the pump\n\n" + text)
    assert check.check_walk(branch, "main", "") != []


def test_an_item_title_from_the_live_checklist_counts_as_an_item(branch):
    _write(branch, check.CHECKLIST, (ROOT / check.CHECKLIST).read_text())
    _commit(branch, "server/shengji/api/server.py")
    body = "## Lifecycle\n\nSeat or identity change mid-game: the holder is re-read."
    assert check.check_walk(branch, "main", body) == []


def test_a_passing_mention_is_not_a_walk(branch):
    _commit(branch, "server/shengji/api/server.py")
    assert check.check_walk(branch, "main", "Two real-thread lifecycle tests drive it.") != []


@pytest.mark.parametrize(
    "path", ["server/shengji/api/ratings.py", "web/src/offline/server/nearby/host.test.ts"]
)
def test_modules_outside_the_list_and_tests_need_no_walk(branch, path):
    _commit(branch, path)
    assert check.check_walk(branch, "main", "") == []


def test_a_nearby_host_change_needs_a_walk(branch):
    _commit(branch, "web/src/offline/server/nearby/host.ts")
    assert check.check_walk(branch, "main", "") != []


def test_main_exits_nonzero_and_names_the_problem(repo, capsys):
    _write(repo, "server/tests/test_sched.py", "")
    assert check.main(["--repo", str(repo)]) == 1
    assert "test_cancel_stops_it: not defined" in capsys.readouterr().out
