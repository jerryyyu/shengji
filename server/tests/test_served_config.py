"""The served configuration comes from fly.toml (`shengji.eval.served_config`), and no harness keeps its own copy.

Package-free: the registry names are derived with the package hashes taken from the env's own pins (the
hashing is stubbed), so every check here runs without the model files.

- `served_env` is fly.toml's [env] exactly, with mapped volume paths and named overrides only;
- each named override touches exactly the keys it declares, builds a valid recipe, and an unknown name refuses;
- fly.toml's SHENGJI_BOT is the name its own recipe registers, and an override re-derives it;
- every harness entry point that claims the served bot returns fly.toml's env up to its named overrides
  (`SERVED_HARNESSES`);
- no module under shengji/ or scripts/ hand-sets a play recipe (a literal with SHENGJI_PV_WORLDS /
  _CANDIDATES / _CAP) except the named historical baselines in `HISTORICAL_RECIPES`.
"""
import json
import ast
from pathlib import Path

import pytest

from shengji import releases
from shengji.eval import served_config as sc

SERVER = Path(__file__).resolve().parents[1]
FLY = sc.fly_env()
MAP = {FLY["SHENGJI_PV_CKPT"]: "/local/pv.npz", FLY["SHENGJI_PV_BELIEF_CKPT"]: "/local/belief.npz"}

#: hand-set recipes that are deliberately NOT the served bot: each a fixed historical baseline, named by its
#: release, that recorded evidence is bound to.  (file, assigned or enclosing name) -> why it stays.
HISTORICAL_RECIPES = {
    ("shengji/eval/tactical.py", "RELEASE36_PLAY_ENV"):
        "the release-36 baseline the recorded fixture verdicts and the frozen r36-SMV3 observation control use",
    ("scripts/qualify_exact_lead.py", "qualification_env"):
        "the release 44 / 45 exact-lead qualification recipes, bound to their recorded baselines",
}


@pytest.fixture
def pinned_hashes(monkeypatch):
    """Package hashes from the env's own pins: a name derives without the files."""
    from shengji.train import pv_search_policy as pv
    pins = {"/local/pv.npz": FLY["SHENGJI_PV_SHA256"], FLY["SHENGJI_PV_CKPT"]: FLY["SHENGJI_PV_SHA256"],
            "/local/belief.npz": FLY["SHENGJI_PV_BELIEF_SHA256"],
            FLY["SHENGJI_PV_BELIEF_CKPT"]: FLY["SHENGJI_PV_BELIEF_SHA256"]}
    monkeypatch.setattr(pv, "file_sha256", lambda path: pins[str(path)])
    # the unified pair registers by loading both packages and matching their trunks; with the
    # files absent, the loads are stood in and only the names derive
    from shengji.train import unified_serving, unified_slots
    monkeypatch.setattr(unified_serving, "load_unified", lambda path, sha256: object())
    monkeypatch.setattr(pv, "_load_belief", lambda path, sha256: object())
    monkeypatch.setattr(unified_slots, "shared_trunk_belief", lambda belief, model: None)


def test_served_env_is_fly_toml_with_mapped_paths():
    assert sc.served_env() == FLY
    env = sc.served_env(mappings=MAP)
    assert sc.env_diff(env, FLY) == sorted({"SHENGJI_PV_CKPT", "SHENGJI_PV_BELIEF_CKPT"})
    assert env["SHENGJI_PV_CKPT"] == "/local/pv.npz"
    assert sc.unexplained_diff(env, mappings=MAP) == []


def test_pinned_release_supplies_the_reference_for_mapping_and_drift():
    reference = releases.load(55)["env"]
    mappings = {reference["SHENGJI_PV_UNIFIED_CKPT"]: "/local/r55-unified.npz"}
    env = sc.served_env(base_env=reference, mappings=mappings)
    assert env["SHENGJI_PV_UNIFIED_CKPT"] == "/local/r55-unified.npz"
    assert env["SHENGJI_BOT"] == reference["SHENGJI_BOT"]
    assert sc.unexplained_diff(env, base_env=reference, mappings=mappings) == []
    env["SHENGJI_BOT"] = "different-policy"
    assert sc.unexplained_diff(env, base_env=reference, mappings=mappings) == ["SHENGJI_BOT"]
    with pytest.raises(sc.ServedConfigError, match="choose one reference"):
        sc.served_env(base_env=reference, fly_toml=sc.FLY_TOML)


def served_already(name: str) -> bool:
    """The override's every key is already set to its value in fly.toml."""
    return all(FLY.get(k) == v for k, v in sc.NAMED_OVERRIDES[name].items())


def test_named_overrides_touch_only_their_keys():
    assert served_already("sc8") and not served_already("lcc32")
    for name, keys in sc.NAMED_OVERRIDES.items():
        assert keys and all(k.startswith("SHENGJI_PV_") for k in keys), name
        changed = set(sc.env_diff(sc.apply_overrides(FLY, [name]), FLY))
        assert changed <= set(keys), (name, changed)
        assert bool(changed) != served_already(name), f"{name} changes {changed} in fly.toml"
    with pytest.raises(sc.ServedConfigError, match="unknown override"):
        sc.apply_overrides(FLY, ["wla-not-a-knob"])
    with pytest.raises(sc.ServedConfigError, match="unknown override"):
        sc.override_keys(["wla-not-a-knob"])


def test_fly_toml_name_is_its_recipe_and_overrides_rederive_it(pinned_hashes):
    assert sc.registry_name(sc.served_env(mappings=MAP)) == FLY["SHENGJI_BOT"]
    seen = {FLY["SHENGJI_BOT"]}
    for name in sc.NAMED_OVERRIDES:
        env = sc.served_env(mappings=MAP, overrides=[name])
        if served_already(name):
            assert env["SHENGJI_BOT"] == FLY["SHENGJI_BOT"], name
            continue
        assert env["SHENGJI_BOT"] == sc.registry_name(env) and env["SHENGJI_BOT"] not in seen, name
        seen.add(env["SHENGJI_BOT"])
        assert sc.unexplained_diff(env, mappings=MAP, overrides=[name]) == []


def test_teacher_override_unbudgets_the_recipe(pinned_hashes):
    from shengji.train.pv_search_policy import pv_env_recipe
    served = pv_env_recipe(sc.served_env(mappings=MAP))
    teacher = pv_env_recipe(sc.served_env(mappings=MAP, overrides=["teacher-unbudgeted"]))
    assert served["serving_budget_seconds"] and served["leaf_greedy_deadline_ms"]
    for key in ("serving_budget_seconds", "bury_serving_budget_seconds", "leaf_greedy_deadline_ms"):
        assert not teacher.get(key), key   # absent: the recipe default, off


def test_unexplained_diff_names_a_hand_change():
    env = {**sc.served_env(mappings=MAP), "SHENGJI_PV_CANDIDATES": "16"}
    assert sc.unexplained_diff(env, mappings=MAP) == ["SHENGJI_PV_CANDIDATES"]
    env = sc.served_env(mappings=MAP)
    env.pop("SHENGJI_PV_ENCODE_NATIVE")
    assert sc.unexplained_diff(env, mappings=MAP) == ["SHENGJI_PV_ENCODE_NATIVE"]


def _tactical(overrides):
    from shengji.eval import tactical
    return tactical.served_environ(MAP, overrides=overrides)


def _smoke(overrides):
    assert not overrides
    import sys
    sys.path.insert(0, str(SERVER))
    from scripts.cwv_serving_smoke import env_from_fly_toml
    return env_from_fly_toml(sc.FLY_TOML, MAP)


#: every entry point that claims the served bot: label -> env builder(overrides)
SERVED_HARNESSES = {"tactical.served_environ": _tactical, "cwv_serving_smoke.env_from_fly_toml": _smoke}


@pytest.mark.parametrize("label", sorted(SERVED_HARNESSES))
def test_every_served_harness_is_fly_toml(label, pinned_hashes):
    cases = [()] if label.startswith("cwv_serving_smoke") else [()] + [(n,) for n in sc.NAMED_OVERRIDES]
    for overrides in cases:
        env = SERVED_HARNESSES[label](overrides)
        assert sc.unexplained_diff(env, mappings=MAP, overrides=overrides) == [], (label, overrides)


def _hand_set_recipes(root=SERVER):
    """(file, name) of every literal that sets a play recipe: a dict display or dict(...) call with
    SHENGJI_PV_WORLDS, _CANDIDATES or _CAP among its keys; name = the enclosing function or class, else the
    module-level name assigned."""
    recipe_keys = {"SHENGJI_PV_WORLDS", "SHENGJI_PV_CANDIDATES", "SHENGJI_PV_CAP"}
    found = set()
    files = sorted((root / "shengji").rglob("*.py")) + sorted((root / "scripts").glob("*.py"))
    for path in files:
        tree = ast.parse(path.read_text())
        rel = str(path.relative_to(root))

        def visit(node, owner):
            for child in ast.iter_child_nodes(node):
                name = owner
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    name = child.name
                elif (owner == "<module>" and isinstance(child, ast.Assign) and len(child.targets) == 1
                      and isinstance(child.targets[0], ast.Name)):
                    name = child.targets[0].id
                keys = set()
                if isinstance(child, ast.Dict):
                    keys = {k.value for k in child.keys if isinstance(k, ast.Constant)}
                elif isinstance(child, ast.Call) and getattr(child.func, "id", None) == "dict":
                    keys = {k.arg for k in child.keywords}
                if keys & recipe_keys:
                    found.add((rel, owner))
                visit(child, name)
        visit(tree, "<module>")
    return found


def test_no_harness_hand_sets_the_served_recipe():
    found = _hand_set_recipes()
    assert found == set(HISTORICAL_RECIPES), (
        "a hand-set play recipe: build the served bot from fly.toml (shengji.eval.served_config) or, for a "
        f"fixed historical baseline, name it by its release and list it in HISTORICAL_RECIPES: {sorted(found)}")


def test_the_scan_finds_a_hand_set_recipe(tmp_path):
    (tmp_path / "shengji").mkdir()
    (tmp_path / "scripts").mkdir()
    (tmp_path / "shengji" / "a.py").write_text('SERVED_ENV = {"SHENGJI_PV_WORLDS": "64", "SHENGJI_PV_CANDIDATES": "8"}\n')
    (tmp_path / "scripts" / "b.py").write_text('def production():\n    return dict(SHENGJI_PV_CAP="4000")\n')
    (tmp_path / "scripts" / "c.py").write_text('ENV = {"SHENGJI_PV_LEAD_CONFIRM": "32"}\n')
    assert _hand_set_recipes(tmp_path) == {("shengji/a.py", "SERVED_ENV"), ("scripts/b.py", "production")}


@pytest.mark.parametrize('overrides', [[], ['teacher-unbudgeted']])
def test_shell_export_replaces_inherited_recipe(overrides, pinned_hashes, capsys):
    import json
    import os
    import shlex
    import subprocess
    import sys
    from shengji.train.pv_search_policy import pv_env_recipe

    args = ['env']
    for src, dst in MAP.items():
        args += ['--map', f'{src}={dst}']
    for override in overrides:
        args += ['--override', override]
    assert sc.main(args) == 0
    script = capsys.readouterr().out
    inherited = dict(os.environ, SHENGJI_PV_SERVING_BUDGET_SECONDS='3',
                     SHENGJI_PV_BURY_SERVING_BUDGET_SECONDS='2',
                     SHENGJI_PV_LEAF_GREEDY_DEADLINE='2',
                     SHENGJI_PV_LEAD_CONFIRM='32', KEEP_UNRELATED='present')
    probe = shlex.join([sys.executable, '-c',
                       'import os,json; print(json.dumps(dict(os.environ)))'])
    result = subprocess.run(['/bin/sh', '-c', script + '\n' + probe], env=inherited,
                            text=True, capture_output=True, check=True)
    actual = json.loads(result.stdout)
    expected = sc.served_env(mappings=MAP, overrides=overrides)
    assert pv_env_recipe(actual) == pv_env_recipe(expected)
    assert actual['SHENGJI_BOT'] == sc.registry_name(actual)
    assert actual['KEEP_UNRELATED'] == 'present'


def test_builder_refuses_previous_registration(monkeypatch, pinned_hashes):
    from shengji.ai import registry
    from shengji.train import pv_search_policy as pv
    from shengji.train import cwv_bury_policy, cwv_shortlist

    monkeypatch.setattr(cwv_bury_policy, 'bury_env_recipe', lambda env: None)
    monkeypatch.setattr(cwv_shortlist, 'shortlist_env_recipe', lambda env: None)
    monkeypatch.setattr(registry, 'REGISTRY', {})
    built = []

    def register(checkpoint, **recipe):
        entries = pv.pv_registry_entries(checkpoint, **recipe)
        registry.REGISTRY.update(entries)
        return sorted(entries)

    def make(name, seed):
        built.append(name)
        return name

    monkeypatch.setattr(registry, 'register_pv_search_policies', register)
    monkeypatch.setattr(registry, 'make_bot', make)
    base = sc.served_env(mappings=MAP)
    sc.build_served_bot(base)
    changed = {**base, 'SHENGJI_PV_CANDIDATES': '9'}
    with pytest.raises(sc.ServedConfigError, match='not registered by this env'):
        sc.build_served_bot(changed)
    assert built == [base['SHENGJI_BOT']]
    changed['SHENGJI_BOT'] = sc.registry_name(changed)
    assert sc.build_served_bot(changed)[0] == changed['SHENGJI_BOT']


def test_singleton_stack_is_named_and_explicitly_registered(monkeypatch, pinned_hashes):
    from shengji.ai import registry
    from shengji.train import cwv_bury_policy, cwv_shortlist

    monkeypatch.setattr(cwv_bury_policy, 'bury_env_recipe', lambda env: None)
    monkeypatch.setattr(cwv_shortlist, 'shortlist_env_recipe', lambda env: None)
    monkeypatch.setattr(registry, 'REGISTRY', {})
    monkeypatch.setattr(registry, 'make_bot', lambda name, seed: registry.REGISTRY[name])
    assert sc.served_env(mappings=MAP, overrides=['sc8']) == sc.served_env(mappings=MAP)
    # the served name's unified tokens follow -sc8; the stack is checked on the env without them
    assert '-sc8-ushare' in sc.served_env(mappings=MAP)['SHENGJI_BOT']
    candidate = {k: v for k, v in sc.served_env(mappings=MAP).items() if '_UNIFIED_' not in k}
    candidate['SHENGJI_BOT'] = sc.registry_name(candidate)
    base = {**candidate, 'SHENGJI_PV_SINGLETON_CHALLENGER': '0'}
    base['SHENGJI_BOT'] = sc.registry_name(base)
    assert candidate['SHENGJI_BOT'] == base['SHENGJI_BOT'] + '-sc8'
    name, factory = sc.build_served_bot(candidate)
    assert name == candidate['SHENGJI_BOT'] and callable(factory)
    assert base['SHENGJI_BOT'] in registry.REGISTRY
    with pytest.raises(sc.ServedConfigError, match='must be 0 or 1'):
        sc.registry_name({**base, 'SHENGJI_PV_SINGLETON_CHALLENGER': 'invalid'})


def test_another_checkouts_release_is_read_from_that_checkout(tmp_path):
    fly = tmp_path / "fly.toml"
    fly.write_text("[env]\n  SHENGJI_RELEASE = '57'\n  OMP_NUM_THREADS = '1'\n")
    with pytest.raises(FileNotFoundError):
        sc.fly_env(fly)
    (tmp_path / "server" / "releases").mkdir(parents=True)
    manifest = json.loads((sc.FLY_TOML.parent / "server" / "releases" / "r57.json").read_text())
    manifest["env"]["SHENGJI_PV_BATCH_SIZE"] = "77"
    (tmp_path / "server" / "releases" / "r57.json").write_text(json.dumps(manifest))
    assert sc.fly_env(fly)["SHENGJI_PV_BATCH_SIZE"] == "77"
    assert FLY.get("SHENGJI_PV_BATCH_SIZE") != "77"


def test_a_release_file_under_another_number_is_refused(tmp_path):
    fly, directory = tmp_path / "fly.toml", tmp_path / "server" / "releases"
    directory.mkdir(parents=True)
    (directory / "r57.json").write_bytes((sc.FLY_TOML.parent / "server" / "releases" / "r56.json").read_bytes())
    fly.write_text("[env]\n  SHENGJI_RELEASE = '57'\n")
    with pytest.raises(ValueError, match=r"r57\.json holds release 56"):
        sc.fly_env(fly)
    (directory / "r57.json").write_bytes((sc.FLY_TOML.parent / "server" / "releases" / "r57.json").read_bytes())
    fly.write_text("[env]\n  SHENGJI_RELEASE = '57'\n  SHENGJI_PV_WORLDS = '64'\n")
    with pytest.raises(ValueError, match=r"remove SHENGJI_PV_WORLDS"):
        sc.fly_env(fly)
