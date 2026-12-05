#!/bin/bash
set -u

ROOT=$(git -C "$(dirname "$0")" rev-parse --show-toplevel) || exit 6
RUN=$HOME/fleet/claude-udv-teacher-scale-dec05
OUT=$RUN/labels
PY=$HOME/Projects/shengji/server/.venv/bin/python
PAIR=$HOME/fleet/codex-rt5-udv-dec04-prep/mini-wide.VlR5Xh/local-pair.json
PACKAGES=$HOME/fleet/codex-rt5-udv-dec04-prep/rebased-bundle-witness/guest/models
QUEUE=$HOME/.claude/jobs/68f9c8bd/tmp/fl-pilot/tools/fleet_queue.json
LIB=$ROOT/server/scripts/lanes/lane_lib.sh
. "$ROOT/server/scripts/lanes/lane_lib.sh"

LANE_NAME=udv-teacher-scale
LANE_HOSTNAME=Jerrys-Mac-mini.local
LANE_PY=$PY
LANE_STATUS=$RUN/teacher.status
LANE_LOG=$RUN/teacher.log
LANE_LOCK=$HOME/.claude-host.lock
LANE_HOLDS="$HOME/fleet/claude_screen.HOLD $HOME/claude_screen.HOLD $RUN/HOLD"
LANE_RELEASE=$RUN/teacher.RELEASE
LANE_YIELD_DIR=$RUN
LANE_WAIT_CEILING=60
LANE_MAX_SECONDS=14400
LANE_DISK_DIR=$RUN
LANE_MIN_FREE_GIB=15
LANE_SEED_TREE=$ROOT
LANE_SEED_PURPOSE=trajectory
LANE_FILES=("$ROOT/server/scripts/lanes/s208/teacher_scale.sh" "$LIB" "$RUN/source-head" "$RUN/exposure.json")
LANE_PINS="437833d187681d1b78f99dab9c48c6e916cacd2f31b4a3c4667e004ca6165448  $PAIR
dd69ae028f6b52a88ad932db7cb8b17d0c3ecdb6fa5015bb48e734e2d450c571  $RUN/exposure.json"
source_check() {
  local competing_lock=$HOME/fleet/.claude-host.lock
  [ ! -e "$competing_lock" ] && [ ! -L "$competing_lock" ] || return 1
  "$PY" - "$QUEUE" "$LANE_ARMED_ID" <<'PYQUEUE' || return 1
import json
import sys

with open(sys.argv[1]) as source:
    lanes = json.load(source)["hosts"].get("mini", [])
picked = next((lane for lane in lanes if lane["state"] == "running"), None)
if picked is None:
    picked = next((lane for lane in lanes if not lane.get("filler")), lanes[0] if lanes else {})
if (picked.get("id"), picked.get("state"), picked.get("kind"), picked.get("sha")) != (
    "udv-teacher-scale", "released", "store", sys.argv[2]
):
    sys.exit("Mini queue has not released this exact collection")
PYQUEUE
  [ "$(git -C "$ROOT" rev-parse HEAD)" = "$(cat "$RUN/source-head")" ] &&
    [ -z "$(git -C "$ROOT" status --porcelain --untracked-files=all)" ]
}
LANE_PIN_HOOK=source_check

case "${1:-}" in
  --identity) lane_identity "${LANE_FILES[@]}"; exit $? ;;
  "") ;;
  *) exit 2 ;;
esac
[ -d "$RUN" ] && [ ! -L "$RUN" ] || exit 6
cd "$ROOT" || exit 6
export PYTHONPATH="$ROOT:$ROOT/server:$ROOT/dev/s171:$ROOT/dev/s170:$ROOT/dev/s167"
unset SHENGJI_SEED_WINDOWS
export SHENGJI_FAST=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 MKL_NUM_THREADS=1 OMP_THREAD_LIMIT=1
lane_init
lane_arm
rc=$?
[ "$rc" = 3 ] && lane_pause "$LANE_MSG"
[ "$rc" = 0 ] || lane_abort "$rc" "$LANE_MSG"
lane_require_registered_seeds 2942000000 65536 || lane_abort 6 "$LANE_MSG"
lane_lock_acquire
rc=$?
[ "$rc" = 3 ] && lane_pause "$LANE_MSG"
[ "$rc" = 0 ] || lane_abort "$rc" "$LANE_MSG"
lane_admit after-wait
rc=$?
[ "$rc" = 3 ] && lane_pause "$LANE_MSG"
[ "$rc" = 0 ] || lane_abort "$rc" "$LANE_MSG"
lane_supervise "$PY" -m dev.bd_declare_speed.scale_teacher --rt5-pair "$PAIR" \
  --packages "$PACKAGES" --out "$OUT" --source-head "$(cat "$RUN/source-head")"
rc=$?
[ "$rc" = 0 ] || lane_abort "$rc" "collection rc=$rc"
seal=$(lane_sha "$OUT/SHA256SUMS") || lane_abort 4 "training manifest missing"
lane_done "shards=1024 manifest_sha256=$seal"
