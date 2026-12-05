#!/bin/bash
set -u

ROOT=$(git -C "$(dirname "$0")" rev-parse --show-toplevel) || exit 6
RUN=/Users/jeryyu/fleet/claude-udv-tranche-ultra
INPUT=/Users/jeryyu/fleet/claude-udv-tranche-inputs
PAIR=$INPUT/ultra-pair.json
MODELS=$INPUT/models
INVENTORY=$INPUT/rt5-verified-window-spans.json
MANIFESTS=$INPUT/rt5-seed-manifests.json
INVENTORY_SHA=5af22626ee20db4bf5d4d0bfc0b92fce7e43e34cc668a1d197d8b0db66f70447
MANIFESTS_SHA=78011e31f95197017532b072b1f779ac36f1c104d4df27d4f2c991005ced1b19
LIB=$ROOT/server/scripts/lanes/lane_lib.sh
. "$ROOT/server/scripts/lanes/lane_lib.sh"

LANE_NAME=udv-teacher-tranche
LANE_HOSTNAME=Jerrys-Mac-Studio.local
LANE_PY=/Users/jeryyu/Projects/shengji/server/.venv/bin/python
LANE_STATUS=$RUN/tranche.status
LANE_LOG=$RUN/tranche.log
LANE_LOCK=/Users/jeryyu/fleet/.claude-host.lock
LANE_HOLDS="/Users/jeryyu/fleet/claude_screen.HOLD /Users/jeryyu/claude_screen.HOLD $RUN/HOLD"
LANE_RELEASE=$RUN/tranche.RELEASE
LANE_WAIT_CEILING=60
LANE_MAX_SECONDS=18000
LANE_DISK_DIR=$RUN
LANE_MIN_FREE_GIB=25
LANE_FILES=("$ROOT/server/scripts/lanes/s208/teacher_tranche_ultra.sh" "$LIB" "$RUN/source-head")
LANE_PINS="1030d303d8f672a9c140b0e065c27089a2d408fd066d49e5a26dafb214c716d6  $PAIR
911fd56fe3886309ce6cbb4ea05bc9a368b074a47184a5f8236bff5dfb7d129b  $INPUT/models.SHA256SUMS
$INVENTORY_SHA  $INVENTORY
$MANIFESTS_SHA  $MANIFESTS"

source_check() {
  [ "$(id -un)" = jeryyu ] &&
    [ "$(git -C "$ROOT" rev-parse HEAD)" = "$(cat "$RUN/source-head")" ] &&
    [ -z "$(git -C "$ROOT" status --porcelain --untracked-files=all)" ] &&
    (cd "$MODELS" && shasum -c "$INPUT/models.SHA256SUMS") &&
    "$LANE_PY" - "$RUN/queue.json" "$LANE_ARMED_ID" <<'PY'
import json
from pathlib import Path
import sys

queue = Path(sys.argv[1])
if queue.is_symlink() or not queue.is_file():
    sys.exit("expected a regular Ultra queue projection")
lanes = json.loads(queue.read_bytes())["hosts"]["ultra"]
picked = next((lane for lane in lanes if lane["state"] == "running"), None)
if picked is None:
    picked = next((lane for lane in lanes if not lane.get("filler")), {})
if (picked.get("id"), picked.get("state"), picked.get("kind"), picked.get("sha")) != (
        "udv-teacher-tranche", "released", "store", sys.argv[2]):
    sys.exit("Ultra queue has not released this exact tranche collection")
PY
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
lane_lock_acquire
rc=$?
[ "$rc" = 3 ] && lane_pause "$LANE_MSG"
[ "$rc" = 0 ] || lane_abort "$rc" "$LANE_MSG"
lane_admit after-wait
rc=$?
[ "$rc" = 3 ] && lane_pause "$LANE_MSG"
[ "$rc" = 0 ] || lane_abort "$rc" "$LANE_MSG"
lane_supervise "$LANE_PY" -m dev.bd_declare_speed.tranche_collect collect \
  --out "$RUN/labels" --inventory "$INVENTORY" --inventory-sha "$INVENTORY_SHA" \
  --source-manifests "$MANIFESTS" --source-manifests-sha "$MANIFESTS_SHA" \
  --source-head "$(cat "$RUN/source-head")" --pair "$PAIR" --packages "$MODELS"
rc=$?
[ "$rc" = 0 ] || lane_abort "$rc" "collection rc=$rc"
lane_done "historical_legs=50; cumulative checkpoints use the sealed fresh teacher manifest"
