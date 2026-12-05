#!/bin/bash
set -u -o pipefail

cd /tmp/shengji-udv || exit 6
[ "$#" -eq 8 ] || exit 6
bundle_sha=$1
image=$2
inventory_sha=$3
window=$4
seed0=$5
start=$6
count=$7
mode=$8
machine=${FLY_MACHINE_ID:?}
[ "${FLY_APP_NAME:-}" = shengji-s171-timing ] || exit 6
admission=(/app/server/.venv/bin/python -B dev/s171/fly_declare_admission.py inventory.json "$machine" "$image")
mode_args=(--app "$FLY_APP_NAME")
case "$mode" in
  serial) ;;
  async) mode_args+=(--async-deal) ;;
  student)
    mode_args+=(--student-report "$PWD/student-report.json")
    admission+=(--student-wave)
    ;;
  *) exit 6 ;;
esac

[ ! -e launcher.HOLD ] && [ ! -L launcher.HOLD ] &&
  [ ! -e started ] && [ ! -L started ] || exit 6
[ "$(sha256sum bundle.tgz | cut -d ' ' -f 1)" = "$bundle_sha" ] || exit 6
tar -xOf bundle.tgz SHA256SUMS | cmp -s - SHA256SUMS || exit 6
sha256sum --quiet --strict --check SHA256SUMS || exit 6
if [ "$mode" = student ]; then
  student_sha=$(awk '$2 == "student-report.json" { print $1 }' SHA256SUMS)
  [[ "$student_sha" =~ ^[a-f0-9]{64}$ ]] || exit 6
  mode_args+=("$student_sha")
  if awk '$2 == "dev/bd_declare_speed/joint_candidate.py" {found=1} END {exit !found}' SHA256SUMS; then
    mode_args+=(--joint-artifacts "$PWD/models/joint-declare.npz" "$PWD/joint-declare-head.json")
  fi
fi
(cd /app && sha256sum --quiet --strict --check /tmp/shengji-udv/image-source.sha256) || exit 6
[ "$(sha256sum inventory.json | cut -d ' ' -f 1)" = "$inventory_sha" ] || exit 6
"${admission[@]}" || exit 6
[ "$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)" -ge 307200 ] || exit 6

source server/scripts/lanes/lane_lib.sh
# The slim guest can probe its owned producer group without procps.
lane_group_alive() { [ -n "$LANE_GPID" ] && kill -0 -- "-$LANE_GPID" 2>/dev/null; }
LANE_NAME=rt5-udv-fly-shard
LANE_STATUS=$PWD/launcher.status
LANE_LOG=$PWD/producer.log
LANE_HOSTNAME=$(hostname)
LANE_RELEASE=$PWD/launcher.RELEASE
LANE_HOLDS=$PWD/launcher.HOLD
LANE_LOCK=$PWD/launcher.lock
LANE_FILES=(dev/s171/run_fly_udv.sh)
LANE_PY=/app/server/.venv/bin/python
LANE_MAX_SECONDS=3000
LANE_WAIT_CEILING=15
LANE_MON_POLL=1
LANE_POLL=1
LANE_DISK_DIR=$PWD
LANE_MIN_FREE_GIB=1
LANE_GATES=
LANE_YIELD_DIR=
LANE_USE_LOCK=1

lane_init
lane_arm || lane_abort 6 "$LANE_MSG"
lane_lock_acquire || lane_abort 6 "$LANE_MSG"
lane_admit before-dispatch || lane_abort 6 "$LANE_MSG"
release="$LANE_ARMED_ID $bundle_sha $image $inventory_sha $machine $window $seed0 $start $count $mode"
[ "$(cat "$LANE_RELEASE")" = "$release" ] || lane_abort 6 "RELEASE does not match this shard"
(set -C; printf '%s\n' "$release" > started) || lane_abort 6 "guest already used"

export SHENGJI_FAST=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
export SHENGJI_MODEL_SEARCH_CONCURRENCY=1
export SHENGJI_DATA_DIR="$PWD" SHENGJI_LOG_DIR="$PWD/logs" SHENGJI_TELEMETRY_DIR="$PWD/telemetry"
export SHENGJI_SEED_WINDOWS="$PWD/server/runs/seed_windows.json"
lane_supervise "$LANE_PY" -IB dev/s171/rt5_udv_guest.py \
  --inputs "$PWD/models" --rt5-pair "$PWD/rt5-pair.json" \
  --scratch "$PWD" --window "$window" --seed0 "$seed0" --start-index "$start" --count "$count" \
  --out "$PWD/tape.jsonl" --shard-receipt "$PWD/receipt.json" "${mode_args[@]}" ||
  lane_abort "$?" "shard producer failed"

lane_hold_present && lane_pause "$LANE_MSG"
receipt_sha=$(lane_sha receipt.json) || lane_abort 6 "missing producer receipt"
(set -C; printf '%s %s rc=0\n' "$release" "$receipt_sha" > producer.done) ||
  lane_abort 6 "terminal already exists"
lane_done "receipt_sha256=$receipt_sha"
