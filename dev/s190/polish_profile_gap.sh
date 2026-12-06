#!/bin/bash
# S190 polish stage profile in the Ultra GPU gap after the S190 arms chain exits: read-only on the RT5 A cache and
# fit, writes only under $OUT. Waits (bounded) for the named chain pid to exit and the GPU lock to be free, takes
# the GPU mkdir lock (never the host lock), pauses Darkbloom with the pinned helper and restores it on every exit.
# Each profile run is capped at RUN_CAP_S; the whole window must end before DEADLINE.
# Usage: polish_profile_gap.sh CHAIN_PID      (needs $LANE/gap.RELEASE = this file's sha256)
set -u
export PATH=/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin
LANE=/Users/jeryyu/fleet/claude-s190-profile
OUT=$LANE/gap
PROFILER=$LANE/polish_profile.py
PROFILER_SHA=b4c9ceabd4dc9b25e30176af2ab1cd103a9cf2388982cf502ee68ebabf9b4d1d
SRC=/Users/jeryyu/Projects/shengji-wt/codex-s190-memory-trim-dec05
SRC_HEAD=45687861efd37a59cf5384a42c6e6b4e4d8ddefe
PY=/Users/jeryyu/Projects/shengji/server/.venv/bin/python
CKPT=/Users/jeryyu/fleet/codex-rt5-fit-smoke-dec01/A/best.pt
SHARDS="/Volumes/Extreme SSD/rt5-post-fit-full/A"
GPU_LOCK=/Users/jeryyu/fleet/.claude-gpu.lock
DB_HELPER=/Users/jeryyu/fleet/claude-ut-all/gpu/db.r2.sh
DB_HELPER_SHA=cf35eeba85523ef485102df157adffed8f69238a58e627635180ac1bce6a17f0
HOLDS="$LANE/HOLD /Users/jeryyu/fleet/claude_screen.HOLD /Users/jeryyu/claude_screen.HOLD"
DEADLINE=1796587200        # 2026-12-06T20:00:00Z: no profile run starts after this
WAIT_STEP_S=60
RUN_CAP_S=420
STATUS=$LANE/gap.status
CHAIN_PID=${1:?chain pid}

log () { echo "$(date -u +%FT%TZ) $*" >> "$STATUS"; }
die () { log "GAP ABORT $*"; exit 3; }
SELF_SHA=$(shasum -a 256 "$0" | cut -d' ' -f1)
log "GAP START self=$SELF_SHA pid=$$ chain=$CHAIN_PID"
[ "$(cat "$LANE/gap.RELEASE" 2>/dev/null)" = "$SELF_SHA" ] || die "RELEASE missing or not this file's sha"
[[ "$CHAIN_PID" =~ ^[0-9]+$ ]] || die "chain pid is not numeric"
[ "$(shasum -a 256 "$PROFILER" | cut -d' ' -f1)" = "$PROFILER_SHA" ] || die "profiler differs from its pin"
[ "$(shasum -a 256 "$DB_HELPER" | cut -d' ' -f1)" = "$DB_HELPER_SHA" ] || die "Darkbloom helper differs from its pin"
[ "$(git -C "$SRC" rev-parse HEAD)" = "$SRC_HEAD" ] && [ -z "$(git -C "$SRC" status --porcelain --untracked-files=no)" ] \
  || die "source tree is not the clean pinned head"
[ -e "$OUT" ] && die "$OUT already exists"

while kill -0 "$CHAIN_PID" 2>/dev/null || [ -e "$GPU_LOCK" ]; do
  [ "$(date +%s)" -lt $DEADLINE ] || die "deadline passed while waiting for the chain and GPU lock"
  sleep $WAIT_STEP_S
done
for h in $HOLDS; do [ -e "$h" ] && die "HOLD present: $h"; done
mkdir "$GPU_LOCK" 2>/dev/null || die "GPU lock busy: $(cat "$GPU_LOCK/owner" 2>/dev/null)"
echo "$$ s190-profile $SELF_SHA" > "$GPU_LOCK/owner"
. "$DB_HELPER"
DB_PAUSED=0; SAMPLER=; CHILD=
cleanup () {
  [ -n "$CHILD" ] && kill -0 "$CHILD" 2>/dev/null && kill "$CHILD"
  [ -n "$SAMPLER" ] && kill -0 "$SAMPLER" 2>/dev/null && kill "$SAMPLER"
  if [ "$DB_PAUSED" = 1 ]; then
    if db_resume; then log "Darkbloom RESUMED: $(db_state)"; else log "Darkbloom RESUME FAILED: $(db_state)"; fi
  fi
  rm -f "$GPU_LOCK/owner"; rmdir "$GPU_LOCK"
  log "GAP END"; }
trap cleanup EXIT
trap 'exit 4' INT TERM HUP
DB_PAUSED=1
db_pause || die "Darkbloom could not be paused"
log "Darkbloom PAUSED: $(db_state)"
mkdir -p "$OUT"

COMMON=(--src "$SRC" --ckpt "$CKPT" --shards-dir "$SHARDS" --device mps --threads 1)
# profile NAME ARGS...: one capped profiler run plus a 2 s GPU utilization sampler
profile () {
  local name=$1; shift
  [ "$(date +%s)" -lt $DEADLINE ] || die "deadline passed before $name"
  for h in $HOLDS; do [ -e "$h" ] && die "HOLD present: $h"; done
  (while :; do echo "$(date -u +%T) $(db_gpu)"; sleep 2; done) > "$OUT/$name.gpu" 2>&1 &
  SAMPLER=$!
  (cd "$SRC" && exec nice -n 5 "$PY" -B "$PROFILER" "${COMMON[@]}" --out "$OUT/$name" "$@") > "$OUT/$name.log" 2>&1 &
  CHILD=$!
  local t0; t0=$(date +%s)
  while kill -0 "$CHILD" 2>/dev/null; do
    [ $(( $(date +%s) - t0 )) -lt $RUN_CAP_S ] || { kill "$CHILD"; log "RUN CAP $name"; break; }
    sleep 2
  done
  wait "$CHILD"; log "run $name rc=$? load=$(sysctl -n vm.loadavg)"
  CHILD=
  kill "$SAMPLER"; wait "$SAMPLER" 2>/dev/null; SAMPLER=; }

ARM=(--trim --observe)
# Per-stage device timing (synchronized), the plain loop as the arms run it, then each throughput option.
profile stages-b4096 --mode stages "${ARM[@]}" --shards 80 --warmup 5 --shard-seed 101
profile stages-b16384 --mode stages "${ARM[@]}" --batch 16384 --shards 40 --warmup 3 --shard-seed 102
profile stages-bf16 --mode stages "${ARM[@]}" --bf16 --shards 40 --warmup 3 --shard-seed 103
profile e2e-arm --mode e2e "${ARM[@]}" --shards 150 --warmup 5 --shard-seed 104
profile e2e-pf --mode e2e "${ARM[@]}" --prefetch 2 --shards 150 --warmup 5 --shard-seed 105
profile e2e-pf-defer --mode e2e "${ARM[@]}" --prefetch 2 --defer-stats --shards 150 --warmup 5 --shard-seed 106
profile e2e-pf-defer-res --mode e2e "${ARM[@]}" --prefetch 2 --defer-stats --resident-shard --shards 150 --warmup 5 \
  --shard-seed 107
profile e2e-pf-defer-res-notrim --mode e2e --observe --prefetch 2 --defer-stats --resident-shard --shards 150 \
  --warmup 5 --shard-seed 108

# Two plain arms at once: what a shared cache lock would buy.
(cd "$SRC" && exec nice -n 5 "$PY" -B "$PROFILER" "${COMMON[@]}" --out "$OUT/conc-a" --mode e2e "${ARM[@]}" \
  --shards 100 --warmup 5 --shard-seed 109) > "$OUT/conc-a.log" 2>&1 &
CONC_A=$!
profile conc-b --mode e2e "${ARM[@]}" --shards 100 --warmup 5 --shard-seed 110
t0=$(date +%s)
while kill -0 "$CONC_A" 2>/dev/null; do
  [ $(( $(date +%s) - t0 )) -lt $RUN_CAP_S ] || { kill "$CONC_A"; log "RUN CAP conc-a"; break; }
  sleep 2
done
wait "$CONC_A"; log "run conc-a rc=$?"

# Identity on MPS: the same 20 shards with and without the throughput options.
profile id-plain --mode e2e "${ARM[@]}" --shards 20 --warmup 0 --shard-seed 7
profile id-fast --mode e2e "${ARM[@]}" --prefetch 2 --defer-stats --resident-shard --shards 20 --warmup 0 --shard-seed 7
profile id-fast-notrim --mode e2e --observe --prefetch 2 --defer-stats --resident-shard --shards 20 --warmup 0 \
  --shard-seed 7

"$PY" -I -c '
import json, pathlib, re, sys
out = pathlib.Path(sys.argv[1])
for run in sorted(p for p in out.iterdir() if (p / "profile.json").is_file()):
    s = json.loads((run / "profile.json").read_text())["summary"]
    stages = {k: round(v["mean"], 4) for k, v in s.items() if isinstance(v, dict)}
    trace = out / (run.name + ".gpu")
    gpu = [int(m) for m in re.findall(r"Utilization %\"=([0-9]+)", trace.read_text())] if trace.exists() else []
    print(run.name, json.dumps(stages), "gpu_util_mean=%s" % (round(sum(gpu) / len(gpu), 1) if gpu else None),
          s.get("readout_sha256"), s.get("timed_shards"))
' "$OUT" > "$OUT/summary.txt" 2>&1
log "GAP DONE summary=$OUT/summary.txt"
