#!/bin/sh
set -eu
cd /tmp/shengji-bd64
bundle_sha=${1:?}
phase=${2:?}
machine=${FLY_MACHINE_ID:?}
test "${FLY_APP_NAME:-}" = shengji-bd64-ewr-dec03
release="$bundle_sha $machine $phase"
case "$phase:$#" in
    rehearsal:2|rt5-rehearsal:2) ceiling=3000; set -- "$phase" ;;
    rehearsal:3|rt5-rehearsal:3)
        ceiling=3000; release="$release $3"; set -- "$phase" --human-turn-seconds "$3" ;;
    rt5-cohort:6)
        ceiling=3000
        release="$release $3 $4 $5 $6"
        set -- "$phase" --human-turn-seconds "$3" --start-index "$4" --count "$5" --map-sha256 "$6" ;;
    *) exit 6 ;;
esac
test "$(cat launcher.RELEASE)" = "$release"
test ! -e launcher.HOLD && test ! -L launcher.HOLD
test "$(sha256sum bundle.tgz | cut -d ' ' -f 1)" = "$bundle_sha"
tar -xOf bundle.tgz SHA256SUMS | cmp -s - SHA256SUMS
sha256sum --quiet --strict --check SHA256SUMS
(cd /app && sha256sum --quiet --strict --check /tmp/shengji-bd64/image-source.sha256)
test "$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)" -ge 307200
test ! -e launcher.HOLD && test ! -L launcher.HOLD
(set -C; printf '%s %s %s\n' "$bundle_sha" "$machine" "$phase" > started)
export SHENGJI_FAST=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
export SHENGJI_MODEL_SEARCH_CONCURRENCY=1
export SHENGJI_DATA_DIR="$PWD" SHENGJI_LOG_DIR="$PWD/logs" SHENGJI_TELEMETRY_DIR="$PWD/telemetry"
export SHENGJI_SEED_WINDOWS="$PWD/server/runs/seed_windows.json"
timeout --kill-after=15s "${ceiling}s" /app/server/.venv/bin/python -IB "$PWD/guest.py" "$@" || {
    rc=$?
    (set -C; printf '%s %s %s rc=%s\n' "$bundle_sha" "$machine" "$phase" "$rc" > producer.failed)
    exit "$rc"
}
test ! -e launcher.HOLD && test ! -L launcher.HOLD
result_sha=$(sha256sum result.json | cut -d ' ' -f 1)
if [ "$phase" = rt5-cohort ]; then
    (set -C; printf '%s %s rc=0\n' "$release" "$result_sha" > producer.done)
else
    (set -C; printf '%s %s %s %s rc=0\n' "$bundle_sha" "$machine" "$phase" "$result_sha" > producer.done)
fi
