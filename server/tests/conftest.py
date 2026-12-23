"""Suite-wide switches.

SHENGJI_FAST=1 routes the whole suite (incl. golden histories) through the
Cython fast path — the differential gate for the docs_archive/perf-through-2026-09-22.md #2+#3 prototype:

    SHENGJI_FAST=1 uv run python -m pytest tests/ -q

Fails loudly if requested but not built (a silent pure fallback would
make the gate meaningless).
"""

import os
import sys
from pathlib import Path

import pytest

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))
from review_ledger_guard import enforce_pr_head_extends_base
# Hooks: a production_package test that skips FAILS under SHENGJI_REQUIRE_PV_PACKAGE=1.
from production_package_gate import (  # noqa: F401
    pytest_collection_modifyitems,
    pytest_configure,
    pytest_runtest_makereport,
)

sys.path.insert(0, ".")
sys.path.insert(0, str(TESTS.parent / "scripts" / "ci"))
import pytest_session as _ci_session  # noqa: E402


def pytest_sessionstart(session):
    """CI selection, sharding and duration recording (scripts/ci/pytest_session.py)."""
    _ci_session.install(session)


# Every required server CI invocation loads this file.  On pull-request jobs,
# compare the literal head SHA from the event payload with the literal base SHA;
# GitHub's synthetic merge checkout can otherwise mask a stale branch ledger.
enforce_pr_head_extends_base(Path(__file__).parents[2])

# Tests exercise the pure-Python twins on purpose, in-process and in child
# processes; test_native_check.py clears this to test the refusal itself.
os.environ.setdefault("SHENGJI_ALLOW_PURE", "1")

if os.environ.get("SHENGJI_FAST"):
    from shengji.engine import fast

    assert fast.activate(), (
        "SHENGJI_FAST=1 but shengji/engine/_fast is not built; run: "
        "uv run python setup.py build_ext --inplace"
    )


@pytest.fixture(autouse=True, scope="session")
def _session_seed_windows(tmp_path_factory):
    """No test may write the committed ``server/runs/seed_windows.json``:
    the whole session registers seed windows in a scratch registry (module-
    and session-scoped fixtures included, which run before any function-
    scoped fixture)."""
    scratch = tmp_path_factory.mktemp("seed-windows") / "seed_windows.json"
    previous = os.environ.get("SHENGJI_SEED_WINDOWS")
    os.environ["SHENGJI_SEED_WINDOWS"] = str(scratch)
    yield scratch
    if previous is None:
        os.environ.pop("SHENGJI_SEED_WINDOWS", None)
    else:
        os.environ["SHENGJI_SEED_WINDOWS"] = previous


@pytest.fixture(scope="session")
def cwv_corpus_factory(tmp_path_factory):
    """Lazily build each named CWV corpus once, then serve it to modules.

    The returned callable owns the generated source tree for the session.  A
    caller still copies that tree into its module scratch directory, so tests
    may mutate their copy without changing another module's input.  Generation
    gets a registry dedicated to this source tree and restores the caller's
    environment exactly, including when the generator raises.
    """
    generated = {}

    def get(recipe, generate):
        if recipe in generated:
            return generated[recipe]

        attempt = tmp_path_factory.mktemp("cwv-corpus-source")
        source = attempt / "run"
        registry = attempt / "seed_windows.json"
        previous = os.environ.get("SHENGJI_SEED_WINDOWS")
        os.environ["SHENGJI_SEED_WINDOWS"] = str(registry)
        try:
            generate(source)
        finally:
            if previous is None:
                os.environ.pop("SHENGJI_SEED_WINDOWS", None)
            else:
                os.environ["SHENGJI_SEED_WINDOWS"] = previous
        generated[recipe] = source
        return source

    return get


@pytest.fixture(scope="session")
def cwv_gru_checkpoint_factory(tmp_path_factory):
    """Build the fixed tiny GRU recipe once per session."""
    return _cwv_checkpoint_factory(tmp_path_factory, "gru")


@pytest.fixture(scope="session")
def cwv_mlp_checkpoint_factory(tmp_path_factory):
    """Build the fixed tiny MLP recipe once per session."""
    return _cwv_checkpoint_factory(tmp_path_factory, "mlp")


def _cwv_checkpoint_factory(tmp_path_factory, architecture):
    """Build one tiny checkpoint, then make isolated consumer files.

    This is deliberately a fixed TEST-ONLY recipe rather than a generic
    recipe cache: each architecture has its own fixed recipe and cache.
    The successful checkpoint is retained as immutable bytes, while every
    consumer receives a fresh file written with exclusive creation.  Training
    runs inside a CPU-only ``fork_rng`` context so the helper's seeding cannot
    change a caller's Torch RNG state, including when the build raises.
    """
    cached_bytes = None
    recipe = {
        "seed0": 4_200_000,
        "rounds": 2,
        "architecture": architecture,
        "width": 16,
        "max_epochs": 2,
        "patience": 4,
        "seed": 0,
        "quiet": True,
    }

    def get(destination, build):
        nonlocal cached_bytes
        destination = Path(destination)
        if cached_bytes is None:
            staging = tmp_path_factory.mktemp(f"cwv-{architecture}-checkpoint") / "checkpoint.pt"
            import torch

            with torch.random.fork_rng(devices=[]):
                build(str(staging), **recipe)
            cached_bytes = staging.read_bytes()

        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("xb") as handle:
            handle.write(cached_bytes)
        return str(destination)

    return get


@pytest.fixture(autouse=True, scope="module")
def _module_seed_windows(tmp_path_factory):
    """Each test *module* gets its own fresh scratch registry.

    Module-scoped corpus fixtures (a trajectory harvest, say) register their
    seed window during module setup, which happens after the session fixture
    but before any function-scoped fixture — so without this, two modules that
    each build a corpus over the same seed0 collide in the one session-wide
    ledger and the suite becomes order-dependent (``SeedWindowError:
    ... overlaps``).  Autouse conftest fixtures of a given scope are set up
    before a test module's own fixtures of that scope, so this lands first.
    ``monkeypatch`` is function-scoped, hence the manual save/restore."""
    scratch = tmp_path_factory.mktemp("seed-windows-module") / "seed_windows.json"
    previous = os.environ.get("SHENGJI_SEED_WINDOWS")
    os.environ["SHENGJI_SEED_WINDOWS"] = str(scratch)
    yield scratch
    if previous is None:
        os.environ.pop("SHENGJI_SEED_WINDOWS", None)
    else:
        os.environ["SHENGJI_SEED_WINDOWS"] = previous


@pytest.fixture(autouse=True)
def _scratch_seed_windows(tmp_path, monkeypatch):
    """Each test gets its own fresh scratch registry (read the real ledger
    explicitly through ``shengji.seeds.DEFAULT_REGISTRY`` when wanted)."""
    monkeypatch.setenv("SHENGJI_SEED_WINDOWS", str(tmp_path / "seed_windows.json"))


@pytest.fixture(autouse=True)
def _fresh_seen_looks():
    """Every test starts with no cached companion looks or rings on the process's
    store: a look one test equips must not reach another test's frames."""
    accounts = sys.modules.get("shengji.api.accounts")
    if accounts is not None:
        accounts.STORE.seen_looks.clear()
        accounts.boards.seen_rings.clear()
    yield


@pytest.fixture(autouse=True)
def _fresh_connection_limits():
    """Every test starts with no per-address counts: the suite's sockets
    all come from one test-client address."""
    limits = sys.modules.get("shengji.api.limits")
    if limits is not None:
        limits.reset()
    yield
