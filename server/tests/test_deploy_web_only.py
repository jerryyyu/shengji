"""deploy_web_only.sh on a scratch git repo, with fly and curl replaced by PATH stubs.

No network and no flyctl: the stub fly answers releases/machines from files and,
for `fly deploy`, copies the site's `after/` files over the live ones.
"""
import json
import os
import shutil
import shlex
import subprocess
from pathlib import Path

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "deploy_web_only.sh"
BASH = shutil.which("bash")

FAKE_FLY = r"""#!/usr/bin/env bash
set -euo pipefail
echo "$*" >> "$FAKE_SITE/fly.log"
case "$1" in
  releases) cat "$FAKE_SITE/releases.json" ;;
  machines) cat "$FAKE_SITE/machines.json" ;;
  deploy)
    test -n "${FAKE_DEPLOY_OK:-}" || exit 99
    pwd > "$FAKE_SITE/deploy_cwd"
    cp -R "$FAKE_SITE/after/." "$FAKE_SITE/" ;;
  *) exit 98 ;;
esac
"""

FAKE_CURL = r"""#!/usr/bin/env bash
set -euo pipefail
url="${@: -1}"
out= fmt=
while [ $# -gt 1 ]; do
  case "$1" in -o) out=$2; shift 2 ;; -w) fmt=$2; shift 2 ;; *) shift ;; esac
done
path="/${url#*://*/}"
[ "$url" = "${url#*://*/}" ] && path=/
case "$url" in https://shengji.fly.dev*) ;; *) path=/__foreign__ ;; esac
code=200
case "$path" in
  /) file="$FAKE_SITE/index.html"; type="text/html; charset=utf-8" ;;
  /healthz) file="$FAKE_SITE/healthz.json"; type="application/json" ;;
  *.js) file="$FAKE_SITE$path"; type="${FAKE_JS_TYPE:-text/javascript; charset=utf-8}" ;;
  *) file="$FAKE_SITE$path"; type="application/octet-stream" ;;
esac
if [ ! -f "$file" ]; then
  if [ -n "${FAKE_HTML_FALLBACK:-}" ]; then
    file="$FAKE_SITE/index.html"; type="text/html; charset=utf-8"
  else
    code=404 file=/dev/null type="application/json"
  fi
fi
if [ -z "$fmt" ] && [ "$code" != 200 ]; then exit 22; fi
if [ -n "$out" ]; then cat "$file" > "$out"; else cat "$file"; fi
[ -z "$fmt" ] || printf '%s %s' "$code" "$type"
case "$path" in *.js) [ -z "${FAKE_SHORT_BODY:-}" ] || exit 18 ;; esac
"""

FAKE_NPM = r"""#!/usr/bin/env bash
set -euo pipefail
echo "$* | $(pwd) | VITE_SHENGJI_APP_STORE=${VITE_SHENGJI_APP_STORE:-} SHENGJI_NEARBY_SPIKE=${SHENGJI_NEARBY_SPIKE:-}" >> "$FAKE_SITE/npm.log"
case "$1" in
  ci) mkdir -p node_modules/dep && echo x > node_modules/dep/index.js ;;
  run)
    test -z "${FAKE_BUILD_FAIL:-}" || exit 1
    mkdir -p dist
    cp -R "$FAKE_SITE/build/." dist/ ;;
  *) exit 97 ;;
esac
"""

#: the served release binds no CWV prior, so ``/healthz`` reports ``prior: null``
IDENTITY = {"bot": "pv-search-r51", "fast": True,
            "prior": None,
            "pv_search": {"sha256": "f4f4127e" * 8, "worlds": 8, "candidates": 8,
                          "budget_seconds": "1.0", "bury_arm": "heuristic",
                          "bury_budget_seconds": None,
                          "latency_switches": {"single_candidate_fast": False}}}
#: a release that binds one (the older rollback targets) reports the whole package
PRIOR = {"sha256": "0d17fd03" * 8, "threshold": 1, "top": 3}


def _git(cwd, *args, env=None):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, text=True,
                          capture_output=True, env=env).stdout.strip()


def _write(root: Path, rel: str, text: str):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


@pytest.fixture
def env(tmp_path):
    e = os.environ.copy()
    e.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
             GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
             GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com",
             DEPLOY_WEB_HEALTHZ_WAIT="0", SAFE_RM_ROOTS=str(tmp_path), TMPDIR=str(tmp_path))
    return e


@pytest.fixture
def repo(tmp_path, env):
    """origin (bare) with main two commits ahead of the served commit: one in web/
    (edit, delete, add) and one in server/ that must not ship."""
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True, env=env)
    work = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], check=True, env=env)
    _git(work, "remote", "add", "origin", str(origin), env=env)
    _write(work, "server/app.py", "served = True\n")
    _write(work, "fly.toml", "app = 'shengji'\n")
    _write(work, "Dockerfile", "FROM scratch\n")
    _write(work, "web/src/App.tsx", "old ui\n")
    _write(work, "web/src/gone.tsx", "removed upstream\n")
    _git(work, "add", "-A", env=env)
    _git(work, "commit", "-q", "-m", "served release", env=env)
    served = _git(work, "rev-parse", "HEAD", env=env)
    _write(work, "web/src/App.tsx", "new ui PHONE_MARKER\n")
    (work / "web/src/gone.tsx").unlink()
    _write(work, "web/src/added.tsx", "added upstream\n")
    _git(work, "add", "-A", env=env)
    _git(work, "commit", "-q", "-m", "web change", env=env)
    _write(work, "server/app.py", "served = False  # unscreened bot path\n")
    _git(work, "commit", "-q", "-am", "unscreened server change", env=env)
    _git(work, "push", "-q", "origin", "main", env=env)
    return {"work": work, "origin": origin, "served": served,
            "main": _git(work, "rev-parse", "HEAD", env=env)}


def _call(fn, *args, env):
    return subprocess.run(
        [BASH, "-c", f'source "{SCRIPT}"; {fn} "$@"', "_", *map(str, args)],
        text=True, capture_output=True, env=env)


def _build(repo, tmp_path, env):
    wt = tmp_path / "wt"
    r = _call("build_deploy_tree", repo["work"], repo["served"], repo["main"], wt,
              "claude/deploy-test", env=env)
    assert r.returncode == 0, r.stderr
    return wt, r.stdout.strip()


def test_build_takes_only_web_from_the_web_ref(repo, tmp_path, env):
    wt, deploy = _build(repo, tmp_path, env)
    assert (wt / "server/app.py").read_text() == "served = True\n"
    assert (wt / "web/src/App.tsx").read_text() == "new ui PHONE_MARKER\n"
    assert not (wt / "web/src/gone.tsx").exists()
    assert (wt / "web/src/added.tsx").exists()
    assert _git(wt, "rev-parse", "HEAD^", env=env) == repo["served"]
    r = _call("check_deploy_tree", repo["work"], deploy, repo["served"], repo["main"], env=env)
    assert r.returncode == 0, r.stderr
    assert _call("check_clean_worktree", wt, env=env).returncode == 0


def test_check_refuses_a_change_outside_web(repo, tmp_path, env):
    wt, _ = _build(repo, tmp_path, env)
    _write(wt, "fly.toml", "app = 'shengji'\n[env]\n")
    _git(wt, "commit", "-q", "-am", "stray", env=env)
    deploy = _git(wt, "rev-parse", "HEAD", env=env)
    r = _call("check_deploy_tree", repo["work"], deploy, repo["served"], repo["main"], env=env)
    assert r.returncode != 0
    assert "fly.toml" in r.stderr


def test_check_refuses_web_that_differs_from_the_web_ref(repo, tmp_path, env):
    wt, _ = _build(repo, tmp_path, env)
    _write(wt, "web/src/App.tsx", "hand edit\n")
    _git(wt, "commit", "-q", "-am", "hand edit", env=env)
    deploy = _git(wt, "rev-parse", "HEAD", env=env)
    r = _call("check_deploy_tree", repo["work"], deploy, repo["served"], repo["main"], env=env)
    assert r.returncode != 0
    assert "web/ differs" in r.stderr


def test_check_refuses_the_web_ref_itself(repo, env):
    r = _call("check_deploy_tree", repo["work"], repo["main"], repo["served"], repo["main"], env=env)
    assert r.returncode != 0
    assert "server/app.py" in r.stderr


def test_dirty_worktree_is_refused(repo, tmp_path, env):
    wt, _ = _build(repo, tmp_path, env)
    _write(wt, "web/stray.txt", "untracked\n")
    r = _call("check_clean_worktree", wt, env=env)
    assert r.returncode != 0
    assert "stray.txt" in r.stderr


@pytest.fixture
def routed(repo, env):
    """main also changes a route file outside web/ that new pages need."""
    work = repo["work"]
    _write(work, "server/routes.py", "GUIDES = ['/guides', '/zh-hant/guides']\n")
    _git(work, "add", "server/routes.py", env=env)
    _git(work, "commit", "-q", "-m", "route the new pages", env=env)
    _git(work, "push", "-q", "origin", "main", env=env)
    return {**repo, "main": _git(work, "rev-parse", "HEAD", env=env)}


def test_with_takes_the_named_file_and_nothing_else_outside_web(routed, tmp_path, env):
    wt = tmp_path / "wt"
    r = _call("build_deploy_tree", routed["work"], routed["served"], routed["main"], wt,
              "claude/deploy-with", "server/routes.py", env=env)
    assert r.returncode == 0, r.stderr
    deploy = r.stdout.strip()
    assert (wt / "server/routes.py").read_text() == "GUIDES = ['/guides', '/zh-hant/guides']\n"
    assert (wt / "server/app.py").read_text() == "served = True\n"
    ok = _call("check_deploy_tree", routed["work"], deploy, routed["served"], routed["main"], "server/routes.py", env=env)
    assert ok.returncode == 0, ok.stderr
    # without naming it, the same tree is refused
    bare = _call("check_deploy_tree", routed["work"], deploy, routed["served"], routed["main"], env=env)
    assert bare.returncode != 0 and "server/routes.py" in bare.stderr


def test_with_refuses_a_second_unnamed_change_and_a_named_file_unlike_the_web_ref(routed, tmp_path, env):
    wt = tmp_path / "wt"
    r = _call("build_deploy_tree", routed["work"], routed["served"], routed["main"], wt,
              "claude/deploy-with", "server/routes.py", env=env)
    assert r.returncode == 0, r.stderr
    _write(wt, "server/app.py", "served = False\n")
    _git(wt, "commit", "-q", "-am", "stray", env=env)
    stray = _git(wt, "rev-parse", "HEAD", env=env)
    r = _call("check_deploy_tree", routed["work"], stray, routed["served"], routed["main"], "server/routes.py", env=env)
    assert r.returncode != 0 and "server/app.py" in r.stderr
    _git(wt, "reset", "-q", "--hard", "HEAD^", env=env)
    _write(wt, "server/routes.py", "GUIDES = []\n")
    _git(wt, "commit", "-q", "-am", "hand edit", env=env)
    edited = _git(wt, "rev-parse", "HEAD", env=env)
    r = _call("check_deploy_tree", routed["work"], edited, routed["served"], routed["main"], "server/routes.py", env=env)
    assert r.returncode != 0 and "--with server/routes.py differs" in r.stderr


@pytest.mark.parametrize("path, why", [("fly.toml", "fly.toml always ships"), ("web/src/App.tsx", "taken whole"),
                                       ("server/missing.py", "not a regular file"), ("server", "not a regular file"),
                                       ("../x", "repo-relative"), ("server/routes .py", "no whitespace"),
                                       ("server/*.py", "no whitespace, glob")])
def test_with_refuses_fly_toml_web_and_non_files(routed, tmp_path, env, path, why):
    r = _call("build_deploy_tree", routed["work"], routed["served"], routed["main"], tmp_path / "wt",
              "claude/deploy-with", path, env=env)
    assert r.returncode != 0
    assert why in r.stderr
    assert not (tmp_path / "wt").exists()


def _commit_on_main(repo, env, msg, *cmds):
    work = repo["work"]
    for c in cmds:
        c(work)
    _git(work, "add", "-A", env=env)
    _git(work, "commit", "-q", "-m", msg, env=env)
    _git(work, "push", "-q", "origin", "main", env=env)
    return {**repo, "main": _git(work, "rev-parse", "HEAD", env=env)}


def test_with_refuses_a_symlink_and_an_executable_at_the_web_ref(routed, tmp_path, env):
    linked = _commit_on_main(routed, env, "link", lambda w: (w / "server/link.py").symlink_to("routes.py"))
    r = _call("build_deploy_tree", linked["work"], linked["served"], linked["main"], tmp_path / "wt1",
              "claude/deploy-link", "server/link.py", env=env)
    assert r.returncode != 0 and "not a regular file" in r.stderr
    execd = _commit_on_main(linked, env, "exec", lambda w: (w / "server/routes.py").chmod(0o755))
    r = _call("build_deploy_tree", execd["work"], execd["served"], execd["main"], tmp_path / "wt2",
              "claude/deploy-exec", "server/routes.py", env=env)
    assert r.returncode != 0 and "not a regular file" in r.stderr


def test_with_refuses_a_deploy_tree_whose_named_file_mode_differs(routed, tmp_path, env):
    wt = tmp_path / "wt"
    r = _call("build_deploy_tree", routed["work"], routed["served"], routed["main"], wt,
              "claude/deploy-with", "server/routes.py", env=env)
    assert r.returncode == 0, r.stderr
    (wt / "server/routes.py").chmod(0o755)
    _git(wt, "commit", "-q", "-am", "mode only", env=env)
    moded = _git(wt, "rev-parse", "HEAD", env=env)
    r = _call("check_deploy_tree", routed["work"], moded, routed["served"], routed["main"], "server/routes.py", env=env)
    assert r.returncode != 0 and "--with server/routes.py differs" in r.stderr


def test_dry_run_with_a_route_file_records_it(routed, tmp_path, env):
    site = _site(tmp_path)
    r, data, log = _run(routed, tmp_path, env, site, "--dry-run", "--with", "server/routes.py")
    assert r.returncode == 0, r.stderr
    assert data["status"] == "dry-run-ok" and data["with_paths"] == ["server/routes.py"]
    assert "deploy" not in log.split()


def test_build_refuses_when_web_is_unchanged(repo, tmp_path, env):
    r = _call("build_deploy_tree", repo["work"], repo["served"], repo["served"],
              tmp_path / "wt", "claude/deploy-same", env=env)
    assert r.returncode != 0
    assert "nothing to deploy" in r.stderr


def test_build_refuses_an_existing_worktree_path(repo, tmp_path, env):
    (tmp_path / "wt").mkdir()
    r = _call("build_deploy_tree", repo["work"], repo["served"], repo["main"],
              tmp_path / "wt", "claude/deploy-x", env=env)
    assert r.returncode != 0
    assert "already exists" in r.stderr


def _site(tmp_path, rooms=0, after_identity=None, after_marker=True):
    site = tmp_path / "site"
    (site / "assets").mkdir(parents=True)
    (site / "after" / "assets").mkdir(parents=True)
    (site / "healthz.json").write_text(json.dumps({"ok": True, "rooms": rooms, **IDENTITY}))
    (site / "index.html").write_text('<script type="module" src="/assets/index-old1.js"></script>')
    (site / "assets/index-old1.js").write_text("old bundle")
    (site / "releases.json").write_text(json.dumps([
        {"Version": 63, "ImageRef": "registry.fly.io/shengji:old"},
        {"Version": 62, "ImageRef": "registry.fly.io/shengji:older"}]))
    (site / "machines.json").write_text(json.dumps([{"id": "m1", "state": "started"}]))
    after = dict(IDENTITY, **(after_identity or {}))
    (site / "after/healthz.json").write_text(json.dumps({"ok": True, "rooms": 0, **after}))
    (site / "after/index.html").write_text('<script type="module" src="/assets/index-new2.js"></script>')
    (site / "after/assets/index-new2.js").write_text(
        "new bundle PHONE_MARKER" if after_marker else "new bundle")
    (site / "after/releases.json").write_text(json.dumps([
        {"Version": 64, "ImageRef": "registry.fly.io/shengji:new"},
        {"Version": 63, "ImageRef": "registry.fly.io/shengji:old"}]))
    _local_build(site)
    return site


def _local_build(site):
    """What `npm run build` of the deploy tree produces: the deploy's index.html and assets."""
    build = site / "build"
    if build.exists():
        shutil.rmtree(build)
    (build / "assets").mkdir(parents=True)
    shutil.copy(site / "after/index.html", build / "index.html")
    for f in (site / "after/assets").iterdir():
        shutil.copy(f, build / "assets" / f.name)


def _run(repo, tmp_path, env, site, *extra, deploy_ok=False, build_env=None):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name, body in (("fly", FAKE_FLY), ("curl", FAKE_CURL), ("npm", FAKE_NPM)):
        (bin_dir / name).write_text(body)
        (bin_dir / name).chmod(0o755)
    e = dict(env, FAKE_SITE=str(site), PATH=str(bin_dir) + os.pathsep + env["PATH"])
    if deploy_ok:
        e["FAKE_DEPLOY_OK"] = "1"
    e.update(build_env or {})
    receipt = tmp_path / "receipt.json"
    r = subprocess.run(
        [BASH, str(SCRIPT), "--repo", str(repo["work"]), "--served-sha", repo["served"][:10],
         "--web-ref", "origin/main", "--branch", "claude/deploy-web-test",
         "--worktree", str(tmp_path / "wt"), "--receipt", str(receipt), *extra],
        text=True, capture_output=True, env=e)
    data = json.loads(receipt.read_text()) if receipt.exists() else None
    log = (site / "fly.log").read_text() if (site / "fly.log").exists() else ""
    return r, data, log


def _remote_branches(repo, env):
    return _git(repo["origin"], "branch", "--list", env=env)


def test_dry_run_checks_everything_but_neither_pushes_nor_deploys(repo, tmp_path, env):
    site = _site(tmp_path)
    r, data, log = _run(repo, tmp_path, env, site, "--dry-run", "--marker", "PHONE_MARKER")
    assert r.returncode == 0, r.stderr
    assert "deploy" not in log.split()
    assert "claude/deploy-web-test" not in _remote_branches(repo, env)
    assert data["status"] == "dry-run-ok"
    assert data["served_sha"] == repo["served"]
    assert data["web_ref_sha"] == repo["main"]
    wt = tmp_path / "wt"
    assert data["tree_sha"] == _git(wt, "rev-parse", "HEAD^{tree}", env=env)
    assert data["healthz_before"]["bot"] == "pv-search-r51"
    assert data["healthz_after"] == data["healthz_before"]
    assert data["fly_version_before"] == data["fly_version_after"] == 63
    assert data["started_machines"] == 1
    assert data["marker_found"] is False
    assert shlex.split(data["rollback_command"]) == [
        "fly", "deploy", "--app", "shengji", "--ha=false", "--image",
        "registry.fly.io/shengji:old", "--config",
        str(tmp_path / "receipt.json.rollback.fly.toml")]
    assert not data["pushed"] and not data["fly_deploy_ran"]


def test_refuses_when_rooms_are_open(repo, tmp_path, env):
    site = _site(tmp_path, rooms=2)
    r, data, log = _run(repo, tmp_path, env, site, "--dry-run")
    assert r.returncode == 1
    assert "rooms = 2" in r.stderr
    assert data["status"].startswith("refused")
    assert "deploy" not in log.split()


def test_real_mode_requires_a_marker(repo, tmp_path, env):
    r, _, log = _run(repo, tmp_path, env, _site(tmp_path))
    assert r.returncode == 2
    assert "--marker" in r.stderr
    assert log == ""


def test_identity_change_refuses_and_prints_the_rollback(repo, tmp_path, env):
    site = _site(tmp_path, after_identity={"bot": "pv-search-unscreened"})
    r, data, log = _run(repo, tmp_path, env, site, "--marker", "PHONE_MARKER", deploy_ok=True)
    assert r.returncode == 1
    assert "identity changed" in r.stderr
    assert "fly deploy --app shengji --ha=false --image registry.fly.io/shengji:old" in r.stderr
    assert data["status"].startswith("refused")
    assert data["healthz_after"]["bot"] == "pv-search-unscreened"
    assert "deploy --ha=false -a shengji" in log
    assert log.count("deploy") == 1


def test_real_mode_with_stub_fly_pushes_deploys_and_records(repo, tmp_path, env):
    site = _site(tmp_path)
    r, data, log = _run(repo, tmp_path, env, site, "--marker", "PHONE_MARKER", deploy_ok=True)
    assert r.returncode == 0, r.stderr
    assert "claude/deploy-web-test" in _remote_branches(repo, env)
    assert (site / "deploy_cwd").read_text().strip() == str((tmp_path / "wt").resolve())
    assert data["status"] == "deployed"
    assert (data["fly_version_before"], data["fly_version_after"]) == (63, 64)
    assert data["fly_image_after"] == "registry.fly.io/shengji:new"
    assert data["marker_found"] is True
    assert data["bundles_before"] == ["/assets/index-old1.js"]
    assert data["bundles_after"] == ["/assets/index-new2.js"]


def test_real_mode_refuses_before_the_push_when_the_local_build_lacks_the_marker(repo, tmp_path, env):
    site = _site(tmp_path, after_marker=False)
    r, data, log = _run(repo, tmp_path, env, site, "--marker", "PHONE_MARKER", deploy_ok=True)
    assert r.returncode == 1
    assert "local build of the deploy tree lacks the marker" in r.stderr
    assert not data["pushed"] and not data["fly_deploy_ran"]
    assert "deploy" not in log.split()
    assert "claude/deploy-web-test" not in _remote_branches(repo, env)


def test_real_mode_refuses_when_the_served_entry_is_not_the_local_build(repo, tmp_path, env):
    site = _site(tmp_path)
    # the deploy leaves the previous index.html live
    (site / "after/index.html").unlink()
    r, data, _ = _run(repo, tmp_path, env, site, "--marker", "PHONE_MARKER", deploy_ok=True)
    assert r.returncode == 1
    assert "the served index.html differs from the local build's; the new web build is not served" in r.stderr
    assert data["marker_found"] is False
    assert data["local_entries"] == ["/assets/index-new2.js"]
    assert data["served_entries"] == ["/assets/index-old1.js"]


def test_the_local_build_exports_the_tree_and_unsets_the_build_switches(repo, tmp_path, env):
    site = _site(tmp_path)
    r, data, _ = _run(repo, tmp_path, env, site, "--marker", "PHONE_MARKER", deploy_ok=True,
                      build_env={"VITE_SHENGJI_APP_STORE": "1", "SHENGJI_NEARBY_SPIKE": "1"})
    assert r.returncode == 0, r.stderr
    calls = (site / "npm.log").read_text().splitlines()
    assert [c.split(" | ")[0] for c in calls] == ["ci --no-audit --no-fund", "run build"]
    assert all(c.endswith("VITE_SHENGJI_APP_STORE= SHENGJI_NEARBY_SPIKE=") for c in calls)
    build_dir = calls[0].split(" | ")[1]
    assert build_dir != str(tmp_path / "wt" / "web") and build_dir.endswith("/web")
    assert (Path(build_dir) / "src/App.tsx").read_text() == "new ui PHONE_MARKER\n"
    assert data["local_build"] == build_dir + "/dist"
    assert not (tmp_path / "wt" / "web" / "dist").exists()
    # the real safe_rm gets exactly the build's node_modules; whether it may delete it depends on the host's
    # process inventory, so either it is gone or the refusal is reported and the directory is kept
    nm = build_dir + "/node_modules"
    if f"safe_rm: DELETED {nm}" in r.stderr:
        assert not Path(nm).exists()
    else:
        assert f"safe_rm: REFUSED {nm}" in r.stderr, r.stderr
        assert f"could not remove {nm}" in r.stderr and Path(nm).is_dir()
    assert (Path(build_dir) / "dist/index.html").exists()


def test_a_local_build_that_names_no_entry_refuses_before_the_push(repo, tmp_path, env):
    site = _site(tmp_path)
    (site / "build/index.html").write_text("<html></html>")
    r, data, log = _run(repo, tmp_path, env, site, "--marker", "PHONE_MARKER", deploy_ok=True)
    assert r.returncode == 1
    assert "the local build's index.html names no /assets entry" in r.stderr
    assert data["status"].startswith("refused") and not data["pushed"]
    assert "deploy" not in log.split()


def test_a_failed_local_build_refuses_before_the_push(repo, tmp_path, env):
    site = _site(tmp_path)
    r, data, log = _run(repo, tmp_path, env, site, "--marker", "PHONE_MARKER", deploy_ok=True,
                        build_env={"FAKE_BUILD_FAIL": "1"})
    assert r.returncode == 1
    assert "could not build web/ of the deploy tree locally" in r.stderr
    assert not data["pushed"] and "deploy" not in log.split()


@pytest.mark.parametrize("phase", ["before", "after"])
@pytest.mark.parametrize("bad", [
    {"rooms": 0},
    {"ok": False},
    {"fast": False},
    {"bot": ""},
    {"rooms": False},
    {"rooms": "0"},
    {"rooms": -1},
    {"prior": {"error": "missing package"}},
    {"prior": "0d17fd03" * 8},
    {"pv_search": {"sha256": "truncated"}},
])
def test_invalid_health_refuses_real_cli(repo, tmp_path, env, phase, bad):
    site = _site(tmp_path)
    path = site / ("healthz.json" if phase == "before" else "after/healthz.json")
    health = json.loads(path.read_text())
    if bad == {"rooms": 0}:
        health = bad
    else:
        health.update(bad)
    path.write_text(json.dumps(health))
    r, data, log = _run(repo, tmp_path, env, site, "--marker", "PHONE_MARKER", deploy_ok=True)
    assert r.returncode == 1, r.stderr
    assert data["status"].startswith("refused: invalid /healthz")
    assert data["fly_deploy_ran"] == (phase == "after")
    assert data["pushed"] == (phase == "after")
    assert ("claude/deploy-web-test" in _remote_branches(repo, env)) == (phase == "after")
    assert log.count("deploy --ha=false") == (1 if phase == "after" else 0)


def test_new_room_after_deploy_does_not_invalidate_identity(repo, tmp_path, env):
    site = _site(tmp_path)
    path = site / "after/healthz.json"
    health = json.loads(path.read_text())
    health["rooms"] = 1
    path.write_text(json.dumps(health))
    r, data, _ = _run(repo, tmp_path, env, site, "--marker", "PHONE_MARKER", deploy_ok=True)
    assert r.returncode == 0, r.stderr
    assert data["status"] == "deployed"


@pytest.mark.parametrize("section,key", [
    ("prior", "sha256"), ("prior", "threshold"), ("prior", "top"),
    ("pv_search", "sha256"), ("pv_search", "worlds"),
    ("pv_search", "candidates"), ("pv_search", "budget_seconds"),
    ("pv_search", "bury_arm"), ("pv_search", "bury_budget_seconds"),
    ("pv_search", "latency_switches"),
])
def test_identity_requires_each_package_field(env, section, key):
    health = json.loads(json.dumps({"ok": True, "rooms": 0, **IDENTITY, "prior": PRIOR}))
    del health[section][key]
    result = _call("healthz_identity", json.dumps(health), "before", env=env)
    assert result.returncode != 0


@pytest.mark.parametrize("prior", [None, PRIOR])
def test_identity_carries_the_bot_and_an_unbound_or_bound_prior(env, prior):
    health = {"ok": True, "rooms": 0, **IDENTITY, "prior": prior}
    result = _call("healthz_identity", json.dumps(health), "before", env=env)
    assert result.returncode == 0, result.stderr
    identity = json.loads(result.stdout)
    assert identity["bot"] == IDENTITY["bot"] and identity["prior"] == prior
    del health["prior"]
    assert _call("healthz_identity", json.dumps(health), "before", env=env).returncode != 0
    health = {"ok": True, "rooms": 0, **IDENTITY, "prior": prior, "bot": "smart"}
    assert _call("healthz_identity", json.dumps(health), "before", env=env).returncode != 0


def test_rollback_command_uses_preserved_config_from_foreign_cwd(repo, tmp_path, env):
    root = tmp_path / "receipt space's"
    root.mkdir()
    site = _site(root)
    r, data, _ = _run(repo, root, env, site, "--marker", "PHONE_MARKER", deploy_ok=True)
    assert r.returncode == 0, r.stderr
    args = shlex.split(data["rollback_command"])
    config = Path(args[args.index("--config") + 1])
    expected = _git(repo["work"], "show", repo["served"] + ":fly.toml", env=env) + "\n"
    assert config.is_absolute() and config.read_text() == expected
    foreign = root / "foreign"
    foreign.mkdir()
    (foreign / "fly.toml").write_text("app = 'different'\n[env]\nBOT = 'candidate'\n")
    (root / "wt/fly.toml").write_text("app = 'modified-worktree'\n")
    stub = root / "bin/fly"
    stub.write_text("#!/usr/bin/env python3\nimport json, pathlib, sys\na=sys.argv[1:]\np=pathlib.Path(a[a.index('--config')+1])\nprint(json.dumps({'args':a,'config':p.read_text()}))\n")
    result = subprocess.run([BASH, "-c", data["rollback_command"]], cwd=foreign,
                            env=dict(env, PATH=str(root / "bin") + os.pathsep + env["PATH"]),
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    recovered = json.loads(result.stdout)
    assert recovered["config"] == expected
    assert recovered["args"][recovered["args"].index("--image") + 1] == "registry.fly.io/shengji:old"


@pytest.mark.parametrize("missing", ["image", "config", "existing-snapshot"])
def test_missing_rollback_inputs_refuse_before_push_or_deploy(repo, tmp_path, env, missing):
    site = _site(tmp_path)
    if missing == "image":
        (site / "releases.json").write_text(json.dumps([{"Version": 63}]))
    elif missing == "config":
        _git(repo["work"], "rm", "fly.toml", env=env)
        _git(repo["work"], "commit", "-qm", "missing config", env=env)
        repo["served"] = _git(repo["work"], "rev-parse", "HEAD", env=env)
        _write(repo["work"], "web/src/App.tsx", "another web change\n")
        _git(repo["work"], "commit", "-qam", "web change", env=env)
        _git(repo["work"], "push", "-q", "origin", "main", env=env)
    else:
        (tmp_path / "receipt.json.rollback.fly.toml").write_text("do not overwrite\n")
    r, data, log = _run(repo, tmp_path, env, site, "--marker", "PHONE_MARKER", deploy_ok=True)
    assert r.returncode == 1, r.stderr
    assert "could not preserve" in data["status"]
    assert not data["pushed"] and not data["fly_deploy_ran"]
    assert "claude/deploy-web-test" not in _remote_branches(repo, env)
    assert "deploy --ha=false" not in log
    if missing == "existing-snapshot":
        assert (tmp_path / "receipt.json.rollback.fly.toml").read_text() == "do not overwrite\n"


def _lazy_site(tmp_path, chunk_has_marker=True):
    """After the deploy the entry bundle lacks the marker and lazily imports a chunk
    that carries it; a chunk on another origin also carries it."""
    site = _site(tmp_path, after_marker=False)
    (site / "after/assets/index-new2.js").write_text(
        'const a=()=>import("./held_seat-ab12.js");'
        'import("https://cdn.example.com/assets/foreign-ef56.js");')
    (site / "after/assets/held_seat-ab12.js").write_text(
        "chunk PHONE_MARKER" if chunk_has_marker else "chunk")
    _local_build(site)
    # served only, never built: a fetch of a foreign or stale file would read these
    (site / "after/assets/foreign-ef56.js").write_text("foreign PHONE_MARKER")
    return site


def _logging_curl_env(tmp_path, env, site):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    log = tmp_path / "curl.log"
    (bin_dir / "curl").write_text(
        FAKE_CURL.replace('url="${@: -1}"', f'url="${{@: -1}}"; echo "$url" >> "{log}"'))
    (bin_dir / "curl").chmod(0o755)
    return dict(env, FAKE_SITE=str(site), PATH=str(bin_dir) + os.pathsep + env["PATH"]), log


def _marker_served(tmp_path, env, site, marker="PHONE_MARKER", deployed=True, **site_env):
    """marker_served after the deploy, against the site's local build; prints MARKER_DETAIL."""
    if deployed:
        shutil.copytree(site / "after", site, dirs_exist_ok=True)
    e, log = _logging_curl_env(tmp_path, env, site)
    e.update(site_env)
    r = subprocess.run(
        [BASH, "-c", f'source "{SCRIPT}"; URL=https://shengji.fly.dev; MARKER="$1"; '
         'LOCAL_DIST="$2"; LOCAL_ENTRIES=$(entry_refs < "$2/index.html" | tr "\\n" " " || true); '
         'if marker_served; then rc=0; else rc=$?; fi; echo "detail=$MARKER_DETAIL asset=$MARKER_ASSET"; exit $rc',
         "_", marker, str(site / "build")], text=True, capture_output=True, env=e)
    return r, log.read_text().split() if log.exists() else []


def test_marker_in_a_lazily_imported_chunk_of_the_build_counts_as_served(tmp_path, env):
    r, fetched = _marker_served(tmp_path, env, _lazy_site(tmp_path))
    assert r.returncode == 0, r.stdout + r.stderr
    # the served index.html, then the marker-bearing asset at its exact URL; no chunk is parsed
    assert fetched == ["https://shengji.fly.dev/", "https://shengji.fly.dev/assets/held_seat-ab12.js"]
    assert "asset=/assets/held_seat-ab12.js" in r.stdout


def test_marker_absent_from_the_build_is_not_served(tmp_path, env):
    r, fetched = _marker_served(tmp_path, env, _lazy_site(tmp_path, chunk_has_marker=False))
    assert r.returncode == 1
    assert "detail=no local asset contains the marker" in r.stdout
    assert fetched == []


INERT_ENTRIES = [
    # a string that only mentions an import
    "const help='Example: import(\"./retired.js\")';",
    # a preserved comment
    '/*! import("./retired.js") */',
    # a printed absolute path
    'console.log("/assets/retired.js");',
    # forms that fooled earlier reference scanners
    'fetch("https://cdn.example.com/x?u=/assets/retired.js");',
    '"./retired.js#frag";"assets/retired.js";x=/assets/retired.js;',
    '"see /assets/retired.js here";"prefix./old.js";',
    '\n//# sourceMappingURL=./old.js.map\n//# sourceMappingURL=old.js',
]


@pytest.mark.parametrize("entry", INERT_ENTRIES)
def test_a_marker_only_in_files_the_build_does_not_contain_is_not_served(tmp_path, env, entry):
    site = _site(tmp_path, after_marker=False)
    (site / "after/assets/index-new2.js").write_text(entry)
    _local_build(site)
    for name in ("retired.js", "old.js", "old.js.map"):
        (site / "after/assets" / name).write_text("stale PHONE_MARKER")
    r, fetched = _marker_served(tmp_path, env, site)
    assert r.returncode == 1
    assert fetched == []  # the build lacks the marker, so nothing is fetched


@pytest.mark.parametrize("prefix", ['const title="hello world";', 'const sample="//[";',
                                    "const q='it\\'s';const t=`a \"b\" c`;"])
def test_a_marker_in_a_built_chunk_imported_after_unrelated_literals_is_served(tmp_path, env, prefix):
    site = _site(tmp_path, after_marker=False)
    (site / "after/assets/index-new2.js").write_text(prefix + 'import("./live-9a8b.js");')
    (site / "after/assets/live-9a8b.js").write_text("live PHONE_MARKER")
    _local_build(site)
    r, _ = _marker_served(tmp_path, env, site)
    assert r.returncode == 0, r.stderr


def test_a_stylesheet_entry_must_match_too(tmp_path, env):
    site = _site(tmp_path)
    (site / "after/index.html").write_text(
        '<script type="module" src="/assets/index-new2.js"></script>'
        '<link rel="stylesheet" href="/assets/index-c55a.css">')
    _local_build(site)
    (site / "build/index.html").write_text(
        '<script type="module" src="/assets/index-new2.js"></script>'
        '<link rel="stylesheet" href="/assets/index-d66b.css">')
    r, _ = _marker_served(tmp_path, env, site)
    assert r.returncode == 1
    assert "detail=the served index.html differs from the local build's" in r.stdout


def _served_lazy_site(tmp_path):
    """A lazy-chunk build whose index.html the deploy serves byte for byte."""
    site = _lazy_site(tmp_path)
    shutil.copytree(site / "after", site, dirs_exist_ok=True)
    return site


def test_every_asset_404_is_not_served(tmp_path, env):
    site = _served_lazy_site(tmp_path)
    shutil.rmtree(site / "assets")
    r, fetched = _marker_served(tmp_path, env, site, deployed=False)
    assert r.returncode == 1
    assert "/assets/held_seat-ab12.js returned HTTP 404" in r.stdout
    assert fetched[-1] == "https://shengji.fly.dev/assets/held_seat-ab12.js"


def test_an_html_fallback_with_http_200_is_not_served(tmp_path, env):
    site = _served_lazy_site(tmp_path)
    shutil.rmtree(site / "assets")
    r, _ = _marker_served(tmp_path, env, site, deployed=False, FAKE_HTML_FALLBACK="1")
    assert r.returncode == 1
    assert "is served as text/html; charset=utf-8, not JavaScript" in r.stdout


def test_an_asset_served_with_a_non_javascript_type_is_not_served(tmp_path, env):
    r, _ = _marker_served(tmp_path, env, _served_lazy_site(tmp_path), deployed=False,
                          FAKE_JS_TYPE="text/plain")
    assert r.returncode == 1
    assert "is served as text/plain, not JavaScript" in r.stdout


def test_an_asset_shorter_than_its_content_length_is_not_served(tmp_path, env):
    # the exact local bytes arrive, but curl exits 18 (transfer closed with bytes remaining)
    r, _ = _marker_served(tmp_path, env, _served_lazy_site(tmp_path), deployed=False,
                          FAKE_SHORT_BODY="1")
    assert r.returncode == 1
    assert "/assets/held_seat-ab12.js failed (curl exit 18)" in r.stdout


@pytest.mark.parametrize("mime", ["application/javascript-disabled", "text/javascriptx", "text/java script",
                                  "text/plain; x=text/javascript", "javascript"])
def test_a_mime_that_only_starts_like_javascript_is_not_served(tmp_path, env, mime):
    r, _ = _marker_served(tmp_path, env, _served_lazy_site(tmp_path), deployed=False,
                          FAKE_JS_TYPE=mime)
    assert r.returncode == 1
    assert f"is served as {mime}, not JavaScript" in r.stdout


@pytest.mark.parametrize("mime", ["text/javascript; charset=utf-8", "Application/JavaScript",
                                  " text/javascript ;charset=UTF-8"])
def test_a_javascript_mime_with_parameters_or_case_is_served(tmp_path, env, mime):
    r, _ = _marker_served(tmp_path, env, _served_lazy_site(tmp_path), deployed=False,
                          FAKE_JS_TYPE=mime)
    assert r.returncode == 0, r.stdout + r.stderr


def test_an_asset_whose_served_bytes_differ_is_not_served(tmp_path, env):
    site = _served_lazy_site(tmp_path)
    (site / "assets/held_seat-ab12.js").write_text("chunk PHONE_MARKER, rebuilt")
    r, _ = _marker_served(tmp_path, env, site, deployed=False)
    assert r.returncode == 1
    assert "/assets/held_seat-ab12.js differs from the local build's bytes" in r.stdout


@pytest.mark.parametrize("index", [
    # a comment that lists the local entry names
    '<!-- <script type="module" src="/assets/index-new2.js"></script> -->',
    # a script on another origin with the same path
    '<script type="module" src="https://cdn.example.com/assets/index-new2.js"></script>',
    # the same tag with a query string
    '<script type="module" src="/assets/index-new2.js?v=1"></script>',
])
def test_a_served_index_that_is_not_the_local_bytes_is_not_served(tmp_path, env, index):
    site = _served_lazy_site(tmp_path)
    (site / "index.html").write_text(index)
    r, fetched = _marker_served(tmp_path, env, site, deployed=False)
    assert r.returncode == 1
    assert "detail=the served index.html differs from the local build's" in r.stdout
    assert fetched == ["https://shengji.fly.dev/"]


def test_an_empty_local_entry_list_is_not_served(tmp_path, env):
    site = _served_lazy_site(tmp_path)
    (site / "build/index.html").write_text("<html></html>")
    (site / "index.html").write_text("<html></html>")
    r, fetched = _marker_served(tmp_path, env, site, deployed=False)
    assert r.returncode == 1
    assert "detail=the local build names no /assets entry" in r.stdout
    assert fetched == []


def test_real_mode_accepts_a_marker_only_in_a_lazy_chunk(repo, tmp_path, env):
    site = _lazy_site(tmp_path)
    r, data, _ = _run(repo, tmp_path, env, site, "--marker", "PHONE_MARKER", deploy_ok=True)
    assert r.returncode == 0, r.stderr
    assert data["status"] == "deployed"
    assert data["marker_found"] is True
    assert data["local_entries"] == data["served_entries"] == ["/assets/index-new2.js"]
    assert data["marker_asset"] == "/assets/held_seat-ab12.js" and data["marker_detail"] is None
