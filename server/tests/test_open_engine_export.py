"""The public engine export: it builds, carries nothing private, and plays the
golden games exactly as the server engine does (in either engine mode)."""
from __future__ import annotations

import ast
import importlib
import io
import json
import sys
import tokenize

import pytest

from scripts import export_open_engine as exp
from scripts import open_fixtures as fx
from scripts import open_spec


@pytest.fixture(scope="module")
def exported(tmp_path_factory: pytest.TempPathFactory) -> fx.Engine:
    root = tmp_path_factory.mktemp("open_engine")
    pkg = root / exp.PACKAGE
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    for item in exp.EXPORTS:
        (pkg / item.dest).write_text(exp.build_module(item, layout=False))
    sys.path.insert(0, str(root))
    try:
        mods = [importlib.import_module(f"{exp.PACKAGE}.{n}") for n in ("game", "round", "enumerate", "view")]
        yield fx.Engine(*mods)
    finally:
        sys.path.remove(str(root))
        for name in [m for m in sys.modules if m == exp.PACKAGE or m.startswith(exp.PACKAGE + ".")]:
            del sys.modules[name]


def test_export_has_no_comments_or_docstrings():
    for item in exp.EXPORTS:
        text = exp.build_module(item, layout=False)
        body = text.removeprefix(exp.HEADER)
        comments = [t for t in tokenize.generate_tokens(io.StringIO(body).readline) if t.type == tokenize.COMMENT]
        assert comments == [], item.dest
        for node in ast.walk(ast.parse(body)):
            if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                assert ast.get_docstring(node) is None, item.dest


def test_export_imports_stay_inside_the_package():
    for item in exp.EXPORTS:
        for node in ast.walk(ast.parse(exp.build_module(item, layout=False))):
            if isinstance(node, ast.ImportFrom) and node.level == 0:
                assert not (node.module or "").startswith("shengji"), item.dest
            if isinstance(node, ast.ImportFrom) and node.level:
                assert node.level == 1 and (node.module or "") in {"", *exp.MODULES.values()}, item.dest


def test_export_carries_no_private_pattern():
    for item in exp.EXPORTS:
        assert exp.scan(item.dest, exp.build_module(item, layout=False)) == []


def test_scan_catches_private_text():
    assert exp.scan("x", "see /Users/someone and TODO") == ["x: /Users/", "x: \\bTODO\\b"]


def test_unexported_dependency_refuses():
    source = exp.Source("ladder/view.py", ("view_to_round",))
    with pytest.raises(exp.ExportError, match=r"not kept|not exported"):
        exp.build_module(exp.Export("view.py", (source,)), layout=False)


def test_golden_games_replay_on_the_export(exported):
    for seed, level in fx.GAMES[:4]:
        record, _ = fx.generate(seed, level)
        # through JSON, as the public test reads them
        assert fx.replay(json.loads(json.dumps(record)), exported) > 0


def test_replay_refuses_a_changed_record(exported):
    record, _ = fx.generate(*fx.GAMES[5])
    event = next(e for r in record["rounds"] for e in r["events"] if "trick" in e)
    event["trick"][1] += 5
    with pytest.raises(fx.Mismatch, match="want"):
        fx.replay(record, exported)


def test_golden_games_cover_the_rules():
    events = []
    nt = flips = 0
    for seed, level in fx.GAMES:
        record, _ = fx.generate(seed, level)
        for r in record["rounds"]:
            events += r["events"]
        nt += sum(1 for r in record["rounds"] for e in r["events"] if e["e"] in ("declare", "window")
                  and e["cards"] and e["cards"][0] in ("LJ", "BJ"))
        flips += sum(1 for r in record["rounds"] if not any(e["cards"] for e in r["events"]
                                                            if e["e"] in ("declare", "window")))
    kinds = {e["e"] for e in events}
    assert kinds == {"declare", "window", "bury", "play"}
    assert any("played" in e for e in events), "no failed throw"
    assert any(e["e"] == "window" and e["cards"] for e in events), "no final-window declaration"
    assert nt and flips


def test_spec_blocks_render():
    text = "\n".join(f"<!-- BEGIN generated:{n} -->\nPLACEHOLDER\n<!-- END generated:{n} -->" for n in (
        "routes", "errors", "limits", "constants", "illegal", "info", "view_follow", "view_declare", "view_bury"))
    _, views = fx.generate(*fx.GAMES[0])
    out = open_spec.render_spec(text, views=views)
    assert "PLACEHOLDER" not in out
    assert "`/api/ladder/games/{game_id}/view`" in out
    assert "| 409 | `stale_rev` |" in out
    assert "| 429 | `rate_limited` |" in out
    assert "admin" not in out.split("generated:routes -->")[1].split("<!-- END")[0]


def test_spec_targets_follow_the_live_rules(monkeypatch):
    monkeypatch.setattr(open_spec.ratings, "PROVISIONAL_ROUNDS", 37)
    monkeypatch.setattr(open_spec.ratings, "PROVISIONAL_PARTNERS", 4)
    monkeypatch.setattr(open_spec.matchmaker, "NETWORK_SLOTS", 5)
    constants = open_spec.render_constants()
    assert "| `placement_rounds` | `37` |" in constants
    assert "| `placement_partners` | `4` |" in constants
    assert "| `network_slots` | `5` |" in constants


def test_route_table_marks_every_keyed_route():
    rows = [row.split(" | ") for row in open_spec.render_routes().splitlines()[2:]]
    keyed = {path.strip("`").removeprefix("/api/ladder") for _, path, auth in rows if auth == "key |"}
    assert keyed == {"/bots/me", "/bots/{bot_id}/rotate-key", "/queue", "/games/active", "/games/{game_id}/view",
                     "/games/{game_id}/action"}


def test_public_errors_skip_operator_handlers(monkeypatch):
    source = open_spec.inspect.getsource
    original = source(open_spec.routes)
    injected = original.replace("ladder.admin(request)", """ladder.admin(request)
    raise ApiError(400, "bad_request", "operator only")""")
    assert injected != original
    monkeypatch.setattr(open_spec.inspect, "getsource", lambda obj: injected if obj is open_spec.routes else source(obj))
    errors = open_spec.render_errors()
    assert "operator only" not in errors
    assert "network queue limit reached" in errors


def test_spec_without_a_block_refuses():
    with pytest.raises(KeyError, match="lacks blocks"):
        open_spec.render_spec("no blocks", views={})


def test_export_writes_and_checks(tmp_path, monkeypatch):
    monkeypatch.setattr(exp, "build_module", lambda item, layout=True: exp.HEADER + f"X = {item.dest!r}\n")
    monkeypatch.setattr(exp, "write_fixtures", lambda _p: {"games.jsonl": b"{}\n", "views.json": b"{}\n"})
    assert exp.main(["--out", str(tmp_path)]) == 0
    assert exp.main(["--out", str(tmp_path), "--check"]) == 0
    manifest = json.loads((tmp_path / "engine/MANIFEST.json").read_text())
    assert set(manifest["files"]) == {e.dest for e in exp.EXPORTS}
    (tmp_path / "engine" / exp.PACKAGE / "cards.py").write_text("changed")
    assert exp.main(["--out", str(tmp_path), "--check"]) == 1
