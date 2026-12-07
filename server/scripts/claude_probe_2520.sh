#!/bin/bash
# Hosted probe for PR 2520: registry checks on main and the PR tree, then guard-deletion mutants.
set -uo pipefail
PR=6b8b0fab867562598b3dae780ae274e5bdbd1a79
fail=0
bad() { echo "PROBE FAIL: $*"; fail=1; }
git fetch -q origin main pull/2506/head:p2506 pull/2518/head:p2518 pull/2519/head:p2519
NEW="3000100000 3000105000 3000110000 3000115000 3000120000 3000125000 3000130000 3000135000 3001080060 3001085060 3001090060 3001095060 3001100060 3001105060"
mk() {  # $1=dest $2=ref : registry tree at ref plus the pending reservation files
  mkdir -p "$1/seed_windows.d"
  git show "$2:server/runs/seed_windows.json" > "$1/seed_windows.json"
  for f in $(git ls-tree --name-only "$2" server/runs/seed_windows.d/); do git show "$2:$f" > "$1/seed_windows.d/$(basename "$f")"; done
  for p in p2506 p2518 p2519; do
    for f in $(git diff --name-only origin/main..."$p" -- server/runs/seed_windows.d/); do git show "$p:$f" > "$1/seed_windows.d/$(basename "$f")"; done
  done
}
CLI=server/scripts/seed_windows.py
mk /tmp/main origin/main
mk /tmp/pr "$PR"
echo "main=$(git rev-parse origin/main) pr=$PR"
python -P -B $CLI --registry /tmp/main/seed_windows.json list | head -1
python -P -B $CLI --registry /tmp/pr/seed_windows.json list | head -1
echo "== 1. each new span on main (+pending 2506/2518/2519): expect rc 0"
for s in $NEW; do python -P -B $CLI --registry /tmp/main/seed_windows.json check $s 5000 --purpose trajectory; rc=$?; [ $rc -eq 0 ] || bad "main $s rc=$rc"; done
echo "== 2. each new span on PR tree (+pending): expect rc 2 hitting only itself"
for s in $NEW; do out=$(python -P -B $CLI --registry /tmp/pr/seed_windows.json check $s 5000 --purpose trajectory); rc=$?; echo "$out" | head -2
  [ $rc -eq 2 ] && echo "$out" | grep -q "overlaps 1 registered window" && echo "$out" | grep -q -- "-$s" || bad "pr $s rc=$rc"; done
echo "== 3. pending screen windows (S190 combo, S212) on PR tree hit only themselves"
for spec in "2941260000 1000" "3120000000 2000" "3120010000 1000" "3120020000 40"; do set -- $spec
  out=$(python -P -B $CLI --registry /tmp/pr/seed_windows.json check $1 $2 --purpose screen); echo "$out" | head -2
  echo "$out" | grep -q "overlaps 1 registered window" || bad "screen $1"; done
echo "== 4. guard-deletion mutants"
cp -r /tmp/pr /tmp/m1
cat > /tmp/m1/seed_windows.d/probe-overlap.json <<J
{"name":"probe-overlap","purpose":"trajectory","seed0":3000104999,"clusters":2,"span":[3000104999,3000105001],"created_at":"2026-12-07T00:00:00Z","host":"ci","git_head":"$PR","note":"probe"}
J
python -P -B $CLI --registry /tmp/m1/seed_windows.json check 3000105000 5000 --purpose trajectory; rc=$?
[ $rc -eq 2 ] || bad "4a overlap mutant not refused rc=$rc"
cp -r server /tmp/mutsrv
sed -i 's/    return (lo, hi) if lo < hi else None/    return None/' /tmp/mutsrv/shengji/seeds.py
grep -q "^    return None$" /tmp/mutsrv/shengji/seeds.py || bad "4a mutation did not apply"
python -P -B /tmp/mutsrv/scripts/seed_windows.py --registry /tmp/m1/seed_windows.json check 3000105000 5000 --purpose trajectory; rc=$?
[ $rc -eq 0 ] && echo "4a guard deleted -> accepted (probe sensitive)" || bad "4a guard-deleted mutant still refused rc=$rc"
cp -r /tmp/pr /tmp/m2; cp /tmp/m2/seed_windows.d/rt6-ultra-leg21-3000100000.json /tmp/m2/seed_windows.d/rt6-ultra-leg21-copy.json
python -P -B $CLI --registry /tmp/m2/seed_windows.json list >/dev/null; rc=$?
[ $rc -eq 2 ] || bad "4b misnamed copy not refused rc=$rc"
cp -r server /tmp/mutsrv2
python - <<'P'
import re,pathlib
p=pathlib.Path('/tmp/mutsrv2/shengji/seeds.py'); s=p.read_text()
s2=s.replace('        if item.name != f"{entry[\'name\']}.json":', '        if False:')
s2=s2.replace("        if entry[\"name\"] in names:\n", "        if False:\n")
assert s2!=s and s2.count("if False:")==2, "mutation did not apply"
p.write_text(s2)
P
python -P -B /tmp/mutsrv2/scripts/seed_windows.py --registry /tmp/m2/seed_windows.json list >/dev/null; rc=$?
[ $rc -eq 0 ] && echo "4b guard deleted -> accepted (probe sensitive)" || bad "4b guard-deleted mutant still refused rc=$rc"
echo "== RESULT fail=$fail"
exit $fail
