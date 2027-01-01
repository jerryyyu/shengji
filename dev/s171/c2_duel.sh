#!/bin/bash
# Run from a clean environment. Execute only in the canonical one-attempt directory.
set -u -o pipefail
umask 077
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
for var in ${!C2_@} ${!LANE_@} ${!SHENGJI_@} ${!PYTHON@}; do echo "unexpected setting $var"; exit 6; done
fleet=/Users/jeryyu/fleet
root=$fleet/codex-s217-screen-v1
tree=$root/source
script=$tree/dev/s171/c2_duel.sh
worker=$tree/dev/s171/c2_duel.py
lib=$tree/server/scripts/lanes/lane_lib.sh
py=/Users/jeryyu/Projects/shengji/server/.venv/bin/python
cd "$root" || exit 6
[ "$(pwd -P)" = "$root" ] && [ "$0" = "$script" ] && [ "$(hostname)" = Jerrys-Mac-Studio.local ] || exit 6
# nice adds to inherited priority. Refuse an unsupported parent before either one-shot claim.
case "${1:-}" in
  detach|execute)
    inherited=$("$py" -I -B -c 'import os; print(os.getpriority(os.PRIO_PROCESS, 0))') || exit 6
    case "$inherited" in
      [0-9]|1[0-9]) nice_delta=$((19 - inherited)) ;;
      *) echo "unsupported parent nice value: $inherited" >&2; exit 6 ;;
    esac
    ;;
esac
if [ "${1:-}" = detach ]; then
  exec "$py" -I -B -c 'import os, subprocess, sys
with open("supervisor.log","xb") as log:
    p=subprocess.Popen(["/bin/bash",sys.argv[1],"execute"],stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
    print(p.pid)' "$script"
fi
export PYTHONPATH=$tree/dev/s171:$tree/server:$tree
export PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 SHENGJI_FAST=1
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 NUMEXPR_NUM_THREADS=1
clean_source() {
  git -C source diff --quiet HEAD &&
  [ -z "$(git -C source ls-files -o --exclude-standard)" ] &&
  [ "$(git -C source rev-parse HEAD)" = "$(git -C source rev-parse origin/main)" ]
}
clean_source || exit 6
LANE_NAME=codex-s217-screen-v1
LANE_HOSTNAME=Jerrys-Mac-Studio.local
LANE_RELEASE=$root/launcher.RELEASE
LANE_STATUS=$root/launcher.status
LANE_LOG=$root/producer.log
LANE_SEED_TREE=$tree
LANE_SEED_PURPOSE=screen
LANE_LOCK=$fleet/.claude-host.lock
LANE_HOLDS="$root/HOLD $root/READOUT.HOLD $root/launcher.HOLD $fleet/codex_s217.HOLD $fleet/claude_screen.HOLD $HOME/claude_screen.HOLD $HOME/.claude-host.lock"
prior=$fleet/codex-s217-smoke-v1
LANE_HOLDS="$LANE_HOLDS $prior/HOLD $prior/READOUT.HOLD $prior/launcher.HOLD $prior/attempt $prior/supervisor.claim $prior/launcher.RELEASE"
completed=$fleet/codex-s217-smoke-v2
LANE_HOLDS="$LANE_HOLDS $completed/HOLD $completed/READOUT.HOLD $completed/launcher.HOLD"
LANE_PY=$py
LANE_DISK_DIR=$root
LANE_MIN_FREE_GIB=40
LANE_WAIT_CEILING=3
LANE_POLL=1
LANE_MON_POLL=2
LANE_STOP_GRACE=10
smoke=$fleet/codex-s217-smoke-v3
LANE_HOLDS="$LANE_HOLDS $smoke/HOLD $smoke/READOUT.HOLD $smoke/launcher.HOLD"
export C2_OWNER=$$ C2_PLAN_SHA
C2_PLAN_SHA=$(shasum -a 256 < reservation.json | awk '{print $1}') || exit 6
LANE_MAX_SECONDS=$("$py" -B "$worker" ceiling) || exit 6
case "$LANE_MAX_SECONDS" in ''|*[!0-9]*|0) exit 6;; esac
export LANE_MAX_SECONDS
LANE_FILES=("$script" "$worker" "$lib" pins reservation.json)
for f in "${LANE_FILES[@]}"; do [ -s "$f" ] && [ ! -L "$f" ] || exit 6; done
LANE_PINS=$(cat pins) || exit 6
. "$tree/server/scripts/lanes/lane_lib.sh" || exit 6
preflight() {
  clean_source && [ "$(lane_sha reservation.json)" = "$C2_PLAN_SHA" ] &&
  "$py" -B "$worker" guard
}
LANE_PIN_HOOK=preflight
case "${1:-}" in
  identity) lane_identity "${LANE_FILES[@]}"; exit $? ;;
  execute) mkdir supervisor.claim || exit 6 ;;
  *) exit 6 ;;
esac
lane_init
guard() {
  "$@"; g=$?
  [ "$g" = 3 ] && lane_pause "$LANE_MSG"
  [ "$g" = 0 ] || lane_abort "$g" "$LANE_MSG"
}
guard lane_arm
guard lane_require_registered_seeds 3217000000 3920
guard lane_lock_acquire
guard lane_admit after-wait
shasum -a 256 -c pins || lane_abort 6 "pin drift"
lane_hold_present && lane_pause "$LANE_MSG"
mkdir attempt || lane_abort 6 "already attempted"
lane_supervise nice -n "$nice_delta" "$py" -B "$worker" capture
rc=$?
[ "$rc" = 0 ] || lane_abort "$rc" "capture failed"
[ -s terminal.json ] && [ ! -L terminal.json ] || lane_abort 4 "missing terminal"
lane_hold_present && lane_pause "$LANE_MSG"
lane_done "screen $(lane_sha terminal.json)"
