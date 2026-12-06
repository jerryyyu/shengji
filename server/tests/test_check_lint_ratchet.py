"""The lint ratchet refuses a rise and accepts a fall (`scripts/check_lint_ratchet.py`)."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_lint_ratchet.py"
spec = importlib.util.spec_from_file_location("check_lint_ratchet", SCRIPT)
assert spec is not None and spec.loader is not None
ratchet = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ratchet)

LONG = ratchet.MAX_FILE_LINES + 5


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                   cwd=repo, check=True, capture_output=True)


def write(repo: Path, name: str, lines: int = 1) -> None:
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x = 1\n" * lines)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A repository whose base commit records two B006 findings and one long file."""
    git(tmp_path, "init", "-q", "-b", "main")
    write(tmp_path, "server/shengji/old.py", LONG)
    baseline = {"server/shengji": {"B006": 2, ratchet.LINES: LONG}}
    (tmp_path / ratchet.BASELINE).write_text(json.dumps(baseline))
    git(tmp_path, "add", "server/shengji/old.py", ratchet.BASELINE)
    git(tmp_path, "commit", "-q", "-m", "base")
    git(tmp_path, "checkout", "-q", "-b", "work")
    findings(monkeypatch, [("server/shengji/old.py", "B006")] * 2)
    return tmp_path


def findings(monkeypatch: pytest.MonkeyPatch, rows: list[tuple[str, str]]) -> None:
    monkeypatch.setattr(ratchet, "ruff_findings", lambda repo: rows)


def run(repo: Path, *args: str) -> int:
    return ratchet.main(["--repo", str(repo), *args])


def test_the_recorded_counts_hold(repo: Path) -> None:
    assert run(repo, "--base", "main") == 0


def test_a_new_finding_in_old_code_is_refused(repo: Path, monkeypatch: pytest.MonkeyPatch,
                                              capsys: pytest.CaptureFixture[str]) -> None:
    findings(monkeypatch, [("server/shengji/old.py", "B006")] * 3)
    assert run(repo) == 1
    assert "server/shengji B006: measured 3 > 2" in capsys.readouterr().out


def test_a_rule_the_baseline_never_saw_is_refused(repo: Path,
                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    findings(monkeypatch, [("dev/lane.py", "C901")])
    assert run(repo) == 1


def test_a_fall_passes_and_update_records_it(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    findings(monkeypatch, [("server/shengji/old.py", "B006")])
    assert run(repo, "--base", "main") == 0
    assert run(repo, "--update") == 0
    recorded = json.loads((repo / ratchet.BASELINE).read_text())
    assert recorded["server/shengji"] == {"B006": 1, ratchet.LINES: LONG}


def test_raising_the_recorded_count_is_refused_against_the_base(
        repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    findings(monkeypatch, [("server/shengji/old.py", "B006")] * 3)
    assert run(repo, "--update") == 0
    assert run(repo) == 0
    assert run(repo, "--base", "main") == 1
    assert "server/shengji B006: recorded 3 > 2" in capsys.readouterr().out


def test_a_long_file_cannot_grow(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write(repo, "server/shengji/old.py", LONG + 1)
    assert run(repo) == 1
    assert f"server/shengji {ratchet.LINES}: measured {LONG + 1} > {LONG}" in capsys.readouterr().out


def test_a_new_file_meets_every_rule(repo: Path, monkeypatch: pytest.MonkeyPatch,
                                     capsys: pytest.CaptureFixture[str]) -> None:
    write(repo, "server/shengji/new.py", LONG)
    git(repo, "add", "server/shengji/new.py")
    git(repo, "commit", "-q", "-m", "new")
    # one old finding is fixed, so the area totals alone would let the new one through
    findings(monkeypatch, [("server/shengji/old.py", "B006"), ("server/shengji/new.py", "B006")])
    write(repo, "server/shengji/old.py", 1)
    assert run(repo) == 0
    assert run(repo, "--base", "main") == 1
    out = capsys.readouterr().out
    assert "server/shengji/new.py B006: a new file meets every rule" in out
    assert f"server/shengji/new.py {ratchet.LINES}: a new file has at most" in out


MEASURE_RUFF = ratchet.ruff_findings


def fake_ruff(bin_dir: Path, monkeypatch: pytest.MonkeyPatch, script: str) -> None:
    """Put a ``ruff`` running ``script`` first on PATH and measure through it."""
    tool = bin_dir / "ruff"
    tool.write_text(f"#!/bin/sh\n{script}\n")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setattr(ratchet, "ruff_findings", MEASURE_RUFF)


@pytest.mark.parametrize("script", ["echo 'error: bad config' >&2; exit 2",
                                    "exit 1",
                                    "echo '{\"not\": \"a list\"}'; exit 0"])
def test_a_failed_measurement_checks_and_writes_nothing(
        repo: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str], script: str) -> None:
    fake_ruff(tmp_path_factory.mktemp("bin"), monkeypatch, script)
    before = (repo / ratchet.BASELINE).read_bytes()
    assert run(repo) == 2
    assert run(repo, "--base", "main") == 2
    assert run(repo, "--update") == 2
    assert (repo / ratchet.BASELINE).read_bytes() == before
    assert "measurement failed" in capsys.readouterr().err


def test_a_clean_ruff_run_is_measured(repo: Path, tmp_path_factory: pytest.TempPathFactory,
                                      monkeypatch: pytest.MonkeyPatch) -> None:
    fake_ruff(tmp_path_factory.mktemp("bin"), monkeypatch, "echo '[]'; exit 0")
    assert run(repo, "--base", "main") == 0


def test_a_base_git_cannot_resolve_is_a_failed_measurement(repo: Path) -> None:
    assert run(repo, "--base", "no-such-ref") == 2


def test_a_base_without_a_baseline_is_the_first_one(
        repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    git(repo, "checkout", "-q", "--orphan", "first")
    git(repo, "rm", "-q", "--cached", ratchet.BASELINE)
    git(repo, "commit", "-q", "-m", "before the ratchet")
    git(repo, "checkout", "-q", "-b", "adds-ratchet")
    git(repo, "add", ratchet.BASELINE)
    git(repo, "commit", "-q", "-m", "ratchet")
    assert run(repo, "--base", "first") == 0
    assert "first records no lint_baseline.json" in capsys.readouterr().out


def fake_basedpyright(repo: Path, bin_dir: Path, monkeypatch: pytest.MonkeyPatch,
                      script: str) -> None:
    """A dev environment and a ``basedpyright`` running ``script`` first on PATH."""
    python = repo / "server" / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("")
    tool = bin_dir / "basedpyright"
    tool.write_text(f"#!/bin/sh\n{script}\n")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")


def pyright_json(repo: Path, rows: tuple[tuple[str, str, str], ...], *,
                 analyzed: int = 1, errors: int | None = None) -> dict[str, object]:
    """A basedpyright report with ``(path, rule, severity)`` rows and its summary."""
    diagnostics = [{"file": str(repo / path), "rule": rule, "severity": level}
                   for path, rule, level in rows]
    counted = sum(level == "error" for _, _, level in rows) if errors is None else errors
    return {"generalDiagnostics": diagnostics,
            "summary": {"filesAnalyzed": analyzed, "errorCount": counted}}


def pyright_report(repo: Path, *rows: tuple[str, str, str]) -> str:
    """``echo`` of a basedpyright JSON report with ``(path, rule, severity)`` rows."""
    report = pyright_json(repo, rows)
    return f"echo '{json.dumps(report)}'; exit 1"


def test_type_errors_are_counted_apart_from_ruff_and_start_against_the_base(
        repo: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    fake_basedpyright(repo, tmp_path_factory.mktemp("bin"), monkeypatch, pyright_report(
        repo, ("server/shengji/old.py", "reportArgumentType", "error"),
        ("server/shengji/old.py", "reportAny", "warning")))
    assert run(repo, "--tool", "basedpyright", "--update") == 0
    recorded = json.loads((repo / ratchet.BASELINE).read_text())
    assert recorded["types:server/shengji"] == {"reportArgumentType": 1}
    assert recorded["server/shengji"] == {"B006": 2, ratchet.LINES: LONG}   # ruff's, untouched
    git(repo, "add", ratchet.BASELINE)
    git(repo, "commit", "-q", "-m", "type baseline")
    assert run(repo, "--tool", "basedpyright", "--base", "main") == 0
    assert "main records no types:server/shengji" in capsys.readouterr().out


def test_a_new_type_error_is_refused(repo: Path, tmp_path_factory: pytest.TempPathFactory,
                                     monkeypatch: pytest.MonkeyPatch,
                                     capsys: pytest.CaptureFixture[str]) -> None:
    fake_basedpyright(repo, tmp_path_factory.mktemp("bin"), monkeypatch, pyright_report(
        repo, ("server/scripts/x.py", "reportCallIssue", "error")))
    assert run(repo, "--tool", "basedpyright") == 1
    assert "types:server/scripts reportCallIssue: measured 1 > 0" in capsys.readouterr().out


def test_a_failed_type_check_writes_nothing(repo: Path, tmp_path_factory: pytest.TempPathFactory,
                                            monkeypatch: pytest.MonkeyPatch) -> None:
    fake_basedpyright(repo, tmp_path_factory.mktemp("bin"), monkeypatch, "exit 3")
    before = (repo / ratchet.BASELINE).read_bytes()
    assert run(repo, "--tool", "basedpyright", "--update") == 2
    assert (repo / ratchet.BASELINE).read_bytes() == before


@pytest.mark.parametrize("report", [
    {"generalDiagnostics": [], "summary": {"filesAnalyzed": 0, "errorCount": 0}},
    {"generalDiagnostics": []},
    {"generalDiagnostics": [], "summary": {"filesAnalyzed": 1, "errorCount": 2}},
    # one area dropped: the other area's files alone were analysed
    {"generalDiagnostics": [], "summary": {"filesAnalyzed": 1, "errorCount": 0}, "area": 2},
])
def test_an_empty_or_inconsistent_type_check_writes_nothing(
        repo: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str], report: dict[str, object]) -> None:
    """A misspelled include root: basedpyright exits 0 with valid JSON and fewer files."""
    if report.pop("area", None):
        write(repo, "server/scripts/tool.py")
        git(repo, "add", "server/scripts/tool.py")
    baseline = json.loads((repo / ratchet.BASELINE).read_text())
    baseline["types:server/shengji"] = {"reportArgumentType": 4}
    (repo / ratchet.BASELINE).write_text(json.dumps(baseline))
    fake_basedpyright(repo, tmp_path_factory.mktemp("bin"), monkeypatch,
                      f"echo '{json.dumps(report)}'; exit 0")
    before = (repo / ratchet.BASELINE).read_bytes()
    assert run(repo, "--tool", "basedpyright") == 2
    assert run(repo, "--tool", "basedpyright", "--update") == 2
    assert (repo / ratchet.BASELINE).read_bytes() == before
    assert "measurement failed" in capsys.readouterr().err
