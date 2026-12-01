#!/bin/sh
set -eu
cd /tmp/s171-fly-timing
machine="${FLY_MACHINE_ID:?}"
digest="${1:?}"
test "${FLY_APP_NAME:-}" = shengji-s171-timing
test "$(cat launcher.RELEASE)" = "$digest $machine"
test ! -e launcher.HOLD
test "$(sha256sum bundle.tgz | cut -d ' ' -f 1)" = "$digest"
tar -xOf bundle.tgz SHA256SUMS | cmp -s - SHA256SUMS
sha256sum --quiet --strict --check SHA256SUMS
(cd /app && sha256sum --quiet --strict --check /tmp/s171-fly-timing/image-source.sha256)
candidate_worlds="$(tar -xOf bundle.tgz candidate-worlds)"
case "$candidate_worlds" in 16|64) ;; *) exit 6 ;; esac
set --
if LC_ALL=C grep -q '  candidate-arms$' SHA256SUMS; then
    test "$(tar -xOf bundle.tgz candidate-arms)" = BD
    test "$candidate_worlds" = 16
    set -- --bd-only
fi
test "$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)" -ge 307200
test ! -e launcher.HOLD
# The guest is single-use. The marker survives a fault or an observer disconnect.
(set -C; printf '%s %s\n' "$digest" "$machine" > started)
export SHENGJI_FAST=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
export SHENGJI_MODEL_SEARCH_CONCURRENCY=1
export SHENGJI_DATA_DIR="$PWD" SHENGJI_LOG_DIR="$PWD/logs" SHENGJI_TELEMETRY_DIR="$PWD/telemetry"
export SHENGJI_SEED_WINDOWS="$PWD/server/runs/seed_windows.json"
export PYTHONPATH=/app/server:"$PWD/server"
status=0
timeout --kill-after=15s 1800s /app/server/.venv/bin/python -B dev/s171/fly_declare_timing.py \
    --candidate-worlds "$candidate_worlds" "$@" --inputs "$PWD/models" --scratch "$PWD" > report.tmp || status=$?
case "$status" in
    0|3|4)
        test ! -e launcher.HOLD
        mv report.tmp result.json
        result="$(sha256sum result.json | cut -d ' ' -f 1)"
        (set -C; printf '%s %s %s rc=%s\n' "$digest" "$machine" "$result" "$status" > producer.done)
        ;;
esac
exit "$status"
