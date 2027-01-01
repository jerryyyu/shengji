"""The app's offline bot is never packaged from stale sources (``web/ios/pybot/inputs.sh``).

``build_payload.sh`` and ``build_fast_ext.sh`` record the inputs each built part
came from; the Xcode phase ``xcode_install_python.sh`` refuses, before it
copies anything into the app, a part whose inputs have changed since, and
prints the bundle's input digest when they have not.  These tests run the real
scripts on a small stand-in checkout: a changed ``.py``, ``.pyx``, ``fly.toml``
or weight manifest (a new pinned weight file, such as the Standard level's
scorer package) is refused, an unchanged one is reused.
"""

import ast
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Iterator
from importlib.util import resolve_name
from pathlib import Path

import pytest

PYBOT = Path(__file__).resolve().parents[2] / "web" / "ios" / "pybot"
SCRIPTS = ("inputs.sh", "xcode_install_python.sh", "build_fast_ext.sh", "build_payload.sh", "offline_bot.py",
           "belief_bundle.py", "MANIFEST.sha256", "compile_payload.py")
PYX = ("engine/_fast", "ai/_cwv_math", "ai/_endgame_fast", "train/_pv_fast", "train/_reply_fast")

@pytest.fixture
def tree(tmp_path):
    """A checkout with the pybot scripts, a tiny shengji package and fly.toml,
    a stand-in xcframework, and both parts recorded as built."""
    if shutil.which("bash") is None or shutil.which("rsync") is None:
        pytest.skip("needs bash and rsync")
    pkg = tmp_path / "server" / "shengji"
    for rel in ("__init__.py", "engine/round.py", "ai/smart.py"):
        (pkg / rel).parent.mkdir(parents=True, exist_ok=True)
        (pkg / rel).write_text(f"# {rel}\n")
    for rel in PYX:
        (pkg / f"{rel}.pyx").parent.mkdir(parents=True, exist_ok=True)
        (pkg / f"{rel}.pyx").write_text(f"# {rel}\n")
    (tmp_path / "fly.toml").write_text("[env]\n  SHENGJI_RELEASE = '57'\n")
    (tmp_path / "server/releases").mkdir()
    (tmp_path / "server/releases/r57.json").write_text("{}\n")
    pybot = tmp_path / "web" / "ios" / "pybot"
    pybot.mkdir(parents=True)
    for name in SCRIPTS:
        shutil.copy2(PYBOT / name, pybot / name)
    xc = pybot / "Python.xcframework"
    (xc / "build").mkdir(parents=True)
    (xc / "Info.plist").write_text("<plist/>\n")
    for sl in ("ios-arm64", "ios-arm64_x86_64-simulator"):
        inc = xc / sl / "include" / "python3.14"
        inc.mkdir(parents=True)
        (inc / "patchlevel.h").write_text(f'#define PY_VERSION "{sys.version.split()[0]}"\n')
        (inc / "pyconfig.h").write_text("\n")
        (inc / "internal").mkdir()
        magic = int.from_bytes(importlib.util.MAGIC_NUMBER[:2], "little")
        (inc / "internal" / "pycore_magic_number.h").write_text(f"#define PYC_MAGIC_NUMBER {magic}\n")
    # the packaging helpers the phase sources (BeeWare's utils.sh), reduced to the layout
    (xc / "build" / "utils.sh").write_text(
        'install_stdlib() { mkdir -p "$CODESIGNING_FOLDER_PATH/python/lib/python3.14"; }\n'
        'process_dylibs() { :; }\n')
    for part in ("payload", "fast"):
        (pybot / part).mkdir()
        _run(pybot, "inputs.sh", "record", part, str(pybot / part))
    (pybot / "fast" / "iphonesimulator").mkdir()
    (pybot / "fast" / "iphonesimulator" / "ext.so").write_text("so\n")
    (pybot / "payload" / "fly.toml").write_text("[env]\n")
    (pybot / "site" / "iphonesimulator").mkdir(parents=True)
    (tmp_path / "web" / "ios" / "App").mkdir()
    return tmp_path


def _run(pybot: Path, script: str, *args, env=None):
    return subprocess.run(["bash", str(pybot / script), *args], capture_output=True, text=True,
                          env={**os.environ, **(env or {})})


def _check(tree: Path, part: str):
    pybot = tree / "web" / "ios" / "pybot"
    return _run(pybot, "inputs.sh", "check", part, str(pybot / part))


def _package(tree: Path, *, precompile: bool = False):
    app = tree / "App.app"
    pybot = tree / "web" / "ios" / "pybot"
    return app, _run(pybot, "xcode_install_python.sh", env={
        "PROJECT_DIR": str(tree / "web" / "ios" / "App"), "EFFECTIVE_PLATFORM_NAME": "-iphonesimulator",
        "CODESIGNING_FOLDER_PATH": str(app), "PYBOT_PYTHON": sys.executable,
        "PYBOT_PRECOMPILE": "1" if precompile else "0"})


def test_site_packages_keep_runtime_and_licenses_without_build_inputs(tree):
    site = tree / "web/ios/pybot/site/iphonesimulator/numpy"
    staged = tree / "App.app/python/app_packages/numpy"
    site.mkdir()
    staged.mkdir(parents=True)
    runtime = ["__init__.py", "core.so", "LICENSE.txt", "data.npy"]
    development = ["core.a", "core.pyi", "core.pxd", "core.h"]
    for name in runtime + development:
        (site / name).write_text(name)
    for name in development:
        (staged / name).write_text("stale")
    _, out = _package(tree)
    assert out.returncode == 0, out.stdout + out.stderr
    assert {file.name: file.read_text() for file in staged.iterdir()} == {name: name for name in runtime}
    assert all((site / name).exists() for name in development)


def test_unchanged_sources_are_reused_and_the_bundle_identity_printed(tree):
    assert _check(tree, "payload").returncode == 0
    assert _check(tree, "fast").returncode == 0
    app, out = _package(tree)
    assert out.returncode == 0, out.stdout + out.stderr
    line = next(ln for ln in out.stdout.splitlines() if ln.startswith("pybot bundle: inputs "))
    identity = line.split()[3]
    assert len(identity) == 64
    assert (app / "python" / "app" / "BUNDLE_INPUTS").read_text().strip() == identity
    assert (app / "python" / "app" / "offline_bot.py").exists()
    # the same inputs give the same identity
    _, again = _package(tree)
    assert line in again.stdout


@pytest.mark.parametrize("rel, part", [
    ("server/shengji/engine/round.py", "payload"),
    ("server/shengji/ai/new_module.py", "payload"),
    ("fly.toml", "payload"),
    ("server/releases/r57.json", "payload"),
    ("web/ios/pybot/MANIFEST.sha256", "payload"),
    ("web/ios/pybot/build_payload.sh", "payload"),
    ("web/ios/pybot/belief_bundle.py", "payload"),
    ("server/shengji/engine/_fast.pyx", "fast"),
    ("web/ios/pybot/Python.xcframework/ios-arm64/include/python3.14/patchlevel.h", "fast"),
])
def test_a_changed_input_is_refused_before_packaging(tree, rel, part):
    path = tree / rel
    path.write_text((path.read_text() if path.exists() else "") + "# changed\n")
    other = {"payload": "fast", "fast": "payload"}[part]
    refused = _check(tree, part)
    assert refused.returncode == 1 and "stale" in refused.stderr and rel.split("/")[-1] in refused.stderr
    assert _check(tree, other).returncode == 0
    app, out = _package(tree)
    assert out.returncode == 1 and "stale" in out.stderr + out.stdout
    assert not (app / "python").exists()


def test_a_part_built_before_input_tracking_is_refused(tree):
    (tree / "web" / "ios" / "pybot" / "payload" / "INPUTS.sha256").unlink()
    out = _check(tree, "payload")
    assert out.returncode == 1 and "predates input tracking" in out.stderr


def _import_names(node: ast.AST, package: str) -> Iterator[str]:
    if isinstance(node, ast.Import):
        yield from (alias.name for alias in node.names)
    elif isinstance(node, ast.ImportFrom):
        imported = node.module or ""
        if node.level:
            imported = resolve_name("." * node.level + imported, package)
        yield imported
        # An imported attribute may itself be a submodule.
        yield from (f"{imported}.{alias.name}" for alias in node.names)
    elif isinstance(node, ast.Call) and node.args:
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
        arg = node.args[0]
        if (
            name in {"import_module", "__import__"}
            and isinstance(arg, ast.Constant)
            and isinstance(arg.value, str)
        ):
            yield arg.value


def _excluded_offline_imports(pybot: Path, server: Path) -> set[str]:
    """Return imports from the offline Python source closure into stripped packages."""
    recipe = (pybot / "build_payload.sh").read_text()
    excluded = {path.replace("/", ".") for path in re.findall(r"""--exclude\s+['"]/(shengji/[\w/]+)/['"]""", recipe)}
    modules = {
        ".".join(path.relative_to(server).with_suffix("").parts).removesuffix(".__init__"): path
        for path in (server / "shengji").rglob("*.py")
    }
    modules.update({path.stem: path for path in pybot.glob("*.py")})
    pending = ["offline_bot"]
    seen: set[str] = set()
    missing: set[str] = set()
    while pending:
        module = pending.pop()
        if module in seen:
            continue
        seen.add(module)
        source = modules[module]
        package = module if source.name == "__init__.py" else module.rpartition(".")[0]
        tree = ast.parse(source.read_text(), filename=str(source))
        imports = (name for node in ast.walk(tree) for name in _import_names(node, package))
        for imported in imports:
            parts = imported.split(".")
            prefixes = {".".join(parts[:end]) for end in range(1, len(parts) + 1)}
            missing.update(f"{module} imports stripped {name}" for name in prefixes & excluded)
            pending.extend((prefixes & modules.keys()) - seen)
    return missing


def test_payload_keeps_offline_import_closure():
    assert not _excluded_offline_imports(PYBOT, PYBOT.parents[2] / "server")


def test_closure_checks_package_init_and_lazy_imports(tmp_path):
    pybot = tmp_path / "pybot"
    pybot.mkdir()
    pkg = tmp_path / "server" / "shengji"
    pkg.mkdir(parents=True)
    (pybot / "build_payload.sh").write_text(
        "rsync --exclude '/shengji/api/' --exclude '/shengji/ladder/' --exclude '/shengji/oracle/'"
    )
    (pybot / "offline_bot.py").write_text("from shengji import wrapper")
    (pkg / "__init__.py").write_text("from . import api")
    (pkg / "wrapper.py").write_text(
        "def run():\n"
        "    import shengji.oracle.eval\n"
        "    importlib.import_module('shengji.ladder')\n"
    )
    assert _excluded_offline_imports(pybot, pkg.parent) == {
        "shengji imports stripped shengji.api",
        "shengji.wrapper imports stripped shengji.ladder",
        "shengji.wrapper imports stripped shengji.oracle",
    }


def test_bytecode_can_import_and_preserves_sources_read_for_model_identity(tree):
    payload = tree / "web/ios/pybot/payload"
    pkg = payload / "shengji"
    (pkg / "rl").mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    source = "class Pinned:\n    '''The packaged docs survive.'''\n    pass\n"
    (pkg / "rl/encode.py").write_text(source)
    (pkg / "ordinary.py").write_text("pass")
    (pkg / "train").mkdir()
    (pkg / "train/pv_native.py").write_text("def answer():\n    assert False\n")
    app, out = _package(tree, precompile=True)
    assert out.returncode == 0, out.stdout + out.stderr
    result = subprocess.run([sys.executable, "-I", "-B", "-c", """
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from shengji.train import pv_native as ordinary
from shengji.rl import encode

assert ordinary.__file__.endswith(".pyc")
assert not Path(ordinary.__file__).with_suffix(".py").exists()
assert encode.__file__.endswith(".py")
assert Path(encode.__file__).read_text() == sys.argv[2]
assert not Path(encode.__cached__).exists()
assert (Path(sys.argv[1]) / "shengji/ordinary.py").is_file()
assert encode.Pinned.__doc__ == "The packaged docs survive."
try:
    ordinary.answer()
except AssertionError:
    pass
else:
    raise AssertionError("assertions must survive packaging")
""", str(app / "python/app"), source], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr


def test_matching_magic_wrong_patch_refuses_precompile(tree):
    inc = tree / "web/ios/pybot/Python.xcframework/ios-arm64_x86_64-simulator/include/python3.14"
    (inc / "patchlevel.h").write_text('#define PY_VERSION "3.14.999"\n')
    pybot = tree / "web/ios/pybot"
    _run(pybot, "inputs.sh", "record", "fast", str(pybot / "fast")).check_returncode()
    app, out = _package(tree, precompile=True)
    assert out.returncode != 0 and "set PYBOT_PYTHON" in out.stderr
    assert (app / "python/app/offline_bot.py").is_file()
    assert not (app / "python/app/offline_bot.pyc").exists()
    _package(tree)[1].check_returncode()


def test_mismatched_bytecode_format_refuses_build(tree):
    header = tree / ("web/ios/pybot/Python.xcframework/ios-arm64_x86_64-simulator"
                     "/include/python3.14/internal/pycore_magic_number.h")
    header.write_text("#define PYC_MAGIC_NUMBER 9\n")
    app, out = _package(tree, precompile=True)
    assert out.returncode != 0
    assert "host Python bytecode does not match" in out.stderr
    assert (app / "python/app/offline_bot.py").is_file()
    assert not (app / "python/app/offline_bot.pyc").exists()


def test_source_build_retires_adjacent_bytecode_from_a_previous_build(tree):
    payload = tree / "web/ios/pybot/payload"
    (payload / "shengji/train").mkdir(parents=True)
    source = payload / "shengji/train/pv_native.py"
    source.write_text("VERSION = 1\n")
    app, out = _package(tree, precompile=True)
    assert out.returncode == 0, out.stderr
    staged = app / "python/app/shengji/train"
    assert not (staged / "__pycache__").exists()
    assert (app / "python/app/offline_bot.py").is_file()
    assert (staged / "pv_native.pyc").is_file()
    source.write_text("VERSION = 20\n")
    _, out = _package(tree)
    assert out.returncode == 0, out.stderr
    assert (staged / "pv_native.py").read_text() == "VERSION = 20\n"
    assert not (staged / "__pycache__").exists()
    assert not (staged / "pv_native.pyc").exists()


@pytest.mark.skipif(not os.environ.get("SHENGJI_OFFLINE_BOT_PAYLOAD"), reason="needs a built offline payload")
@pytest.mark.parametrize("native", [False, True], ids=["pure-ballot", "native-init"])
def test_boot_bytecode_matches_source_bot_identity(tmp_path, native):
    payload = Path(os.environ["SHENGJI_OFFLINE_BOT_PAYLOAD"])
    if native and not any((payload / "shengji/engine").glob("_fast*.so")):
        pytest.skip("native init requires host extensions copied into the offline payload")
    app = tmp_path / "app"
    shutil.copytree(payload, app, ignore=shutil.ignore_patterns("__pycache__"))

    def boot(mode):
        code = """
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
identity = {}
if sys.argv[4] == "True":
    import offline_bot
    assert Path(offline_bot.__file__).suffix == ".py"
    identity = json.loads(offline_bot.init(sys.argv[1], sys.argv[2], 13))
    assert Path(sys.modules["shengji.ai.registry"].__file__).suffix == sys.argv[3]
from shengji.ai.mcbot import _ballot_identity
from shengji.ai.registry import make_bot
identity["ballot"] = _ballot_identity(make_bot("mc", seed=13))
print(json.dumps(identity))
"""
        result = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(app), str(tmp_path / mode), mode, str(native)],
                                capture_output=True, text=True, check=True, timeout=90)
        identity = json.loads(result.stdout.splitlines()[-1])
        if not native:
            return identity
        assert identity["matches_fly_toml"] and not identity["standard_error"] and not identity["beginner_error"]
        identity.pop("seconds")
        return identity

    original = boot(".py")
    (tmp_path / "patchlevel.h").write_text(f'#define PY_VERSION "{sys.version.split()[0]}"\n')
    header = tmp_path / "internal" / "pycore_magic_number.h"
    header.parent.mkdir()
    magic = int.from_bytes(importlib.util.MAGIC_NUMBER[:2], "little")
    header.write_text(f"#define PYC_MAGIC_NUMBER {magic}\n")
    subprocess.run([sys.executable, "-I", "-B", str(PYBOT / "compile_payload.py"), str(tmp_path), str(header)],
                   check=True, timeout=60)
    assert boot(".pyc") == original
