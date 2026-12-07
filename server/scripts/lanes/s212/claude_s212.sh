#!/bin/bash
# lane-lib: required
# S212 generality check, tests 1 and 2, on the Mac mini: one run of dev/s212/generality.py over every pairing of the cfg
# (test 1 R56 vs R52, 2,000 deals; test 2 R50/R52/R55/R56 vs SmartBot and vs mc-strong on one 1,000-deal cohort), then
# dev/s212/reader.py once.  The launcher holds the shared Mini host lock from the producer through the read.
#
# usage: claude_s212.sh MODE      MODE = identity | check | run ID | rehearse ID
#   identity     prints the launcher identity (lane_identity of LANE_FILES = the RELEASE token); runs nothing
#   check        every arming check except the RELEASE and the lock; writes check.status only
#   run ID       ID must equal the identity and S212_RELEASE's first field.  Direct admission only: a held host lock
#                refuses (ABORT rc=5).  Before and under the lock: the RT6 handoff (every started
#                Mini leg sealed, exactly one unstarted leg HOLD-ed, that HOLD naming S212, no trajectory producer alive) and
#                LANE_GATES.
#                The admission record (identity, pins digest, RT6 handoff digests) is published before any outcome
#                exists.  A run root that already holds a terminal is never re-dealt (ABORT rc=7).
#   rehearse ID  the same admission and path on the rehearsal window (REHEARSAL_DEALS per pairing), RELEASE
#                S212_RELEASE.rehearse; the reader must refuse the rehearsal root (no verdict is ever produced).
# Status ($S/<mode>.status): S212 START|ARMED|LOCKED|CHECKED|PRODUCER|STEP|NOTE ...; one terminal line:
#   S212 DONE claude-s212-run <utc> T1=<v> T2=<v> verdict_sha256=<sha> terminal_sha256=<sha> admission_sha256=<sha>
#             identity=<id> mode=run rc=0
#   S212 PAUSED <lane> <utc> reason=...   (HOLD, wall ceiling, disk floor, signal; the producer resumes sealed slots)
#   S212 ABORT <lane> <utc> rc=<n> reason=...
set -u
export PATH="/usr/bin:/bin:/usr/sbin:/sbin:$PATH"
# BEGIN SANITIZE: no inherited lane_lib control (LANE_USE_LOCK, LANE_GATE_PROCEED, LANE_ARMED_ID, ...) reaches this launcher
for v in $(compgen -e); do case $v in LANE_*) unset "$v" ;; esac; done
# END SANITIZE
MODE=${1:?usage: claude_s212.sh identity|check|run ID|rehearse ID}
W=$(cd "$(dirname "$0")" && pwd) && [ -n "$W" ] || { echo "REFUSING: cannot resolve the launcher directory" >&2; exit 6; }
. "$W/lanes/lane_lib.sh"
. "$W/s212.cfg"
case $MODE in
  run)      LANE_NAME=claude-s212-run;      LANE_RELEASE=$S212_RELEASE ;;
  rehearse) LANE_NAME=claude-s212-rehearse; LANE_RELEASE=$S212_RELEASE.rehearse ;;
  check)    LANE_NAME=claude-s212-check;    LANE_RELEASE="" ;;
  identity) ;;
  *) echo "MODE must be identity, check, run or rehearse" >&2; exit 2 ;;
esac
LANE_FILES=("$W/claude_s212.sh" "$W/lanes/lane_lib.sh" "$W/s212.cfg")
if [ "$MODE" = identity ]; then lane_identity "${LANE_FILES[@]}"; exit $?; fi
[ "$W" = "$S" ] || { echo "REFUSING: launcher directory $W is not the lane $S" >&2; exit 6; }
case "$TREE_HEAD$LANE_GATES" in *@@*) echo "REFUSING: unfilled cfg placeholder" >&2; exit 6;; esac
LANE_STATUS=$S/$MODE.status
LANE_PINS="$(echo "$S212_PINS" | awk 'NF {print $2"  "$1}')"
s212_pin_hook() {   # the kit tree clean at TREE_HEAD
  [ "$(git -C "$T" rev-parse HEAD 2>/dev/null)" = "$TREE_HEAD" ] || { echo "tree $T is not at $TREE_HEAD"; return 1; }
  [ -z "$(git -C "$T" status --porcelain --untracked-files=no 2>&1)" ] || { echo "tree $T is dirty"; return 1; }
}
LANE_PIN_HOOK=s212_pin_hook
last=$(lane_last_state "$LANE_STATUS")
case "$MODE:$last" in run:"S212 DONE "*|rehearse:"S212 DONE "*)
  echo "refusing: $LANE_STATUS already ends DONE: $last" >&2; exit 2;; esac
export PYTHONPATH="$T/server" SHENGJI_FAST=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 \
  VECLIB_MAXIMUM_THREADS=1 NUMEXPR_NUM_THREADS=1
PINS_SHA=$(printf '%s\n%s\n' "$LANE_PINS" "$TREE_HEAD" | shasum -a 256 | cut -c1-64)
RT6_DIGEST=""; RT6_HELD=""

rt6_handoff() {   # MOMENT: the Mini data loop is parked at a leg boundary for this lane; RT6_DIGEST names the evidence.
                  # Every started leg (a launcher.out) is sealed (a store terminal); exactly one leg is held by its
                  # owner (launcher.HOLD) and has not started; no trajectory producer is alive.
  local d held="" nheld=0 nsealed=0 open="" live ev=""
  for d in $RT6_LEGS; do
    [ -d "$d" ] || continue
    if [ -e "$d/launcher.out" ] || [ -e "$d/launch.log" ] || [ -e "$d/store.log.0" ]; then
      ls "$d"/store.terminal.*.json >/dev/null 2>&1 || open="$open $(basename "$d")"
      nsealed=$((nsealed + 1)); ev="$ev $(cat "$d"/store.terminal.*.json 2>/dev/null | shasum -a 256 | cut -c1-16)"
    elif [ -f "$d/launcher.HOLD" ]; then
      held=$d; nheld=$((nheld + 1))
    fi
  done
  [ -z "$open" ] || { LANE_MSG="$1: RT6 leg(s) started without a store terminal:$open"; return 1; }
  [ "$nheld" = 1 ] || { LANE_MSG="$1: $nheld unstarted RT6 legs carry a launcher.HOLD (need exactly 1)"; return 1; }
  # the HOLD must be S212's own (placed at the boundary after the S190 combo duel released its HOLD); another
  # lane's HOLD on the same leg means the Mini is not ours yet
  grep -q 'S212' "$held/launcher.HOLD" || { LANE_MSG="$1: the HOLD on $(basename "$held") is not S212's"; return 1; }
  live=$(pgrep -f 'shengji[.]harvest[.]trajectory' | tr '\n' ' ')
  [ -z "$live" ] || { LANE_MSG="$1: trajectory producer alive: $live"; return 1; }
  RT6_DIGEST=$(printf '%s\n' "$held" "$ev" | cat - "$held/launcher.HOLD" | shasum -a 256 | cut -c1-64)
  RT6_HELD=$held
  lane_say CHECKED "$1: RT6 parked: $nsealed started legs sealed, $(basename "$held") HOLD-ed and unstarted, no producer; digest=$RT6_DIGEST"
}
blocks_registered() {
  local b
  for b in $BLOCKS; do
    lane_require_registered_seeds "${b%%:*}" "${b##*:}" || return 1
    lane_say CHECKED "$LANE_MSG"
  done
}
readmit() {   # before the read: hostname, HOLD, identity, RELEASE and pins again (the read needs no quiet host)
  lane_admit "pre-$1"; g=$?; [ "$g" = 3 ] && lane_pause "$LANE_MSG"; [ "$g" = 0 ] || lane_abort 6 "$LANE_MSG"
}

if [ "$MODE" = check ]; then
  lane_init "mode=check"
  id=$(lane_identity "${LANE_FILES[@]}") || lane_abort 6 "identity"
  [ "$(hostname)" = "$LANE_HOSTNAME" ] || lane_abort 6 "hostname $(hostname)"
  if lane_hold_present; then lane_pause "$LANE_MSG"; fi
  lane_check_pins || lane_abort 6 "$LANE_MSG"
  lane_say CHECKED "identity=$id pins and tree ok pins_sha256=$PINS_SHA"
  blocks_registered || lane_abort 6 "$LANE_MSG"
  rt6_handoff check || lane_say NOTE "not admissible now: $LANE_MSG"
  lane_gate; g=$?; [ "$g" = 0 ] || lane_say NOTE "gates not open now (rc $g)"
  [ -e "$LANE_LOCK" ] && lane_say NOTE "host lock held now by: $(head -1 "$LANE_LOCK/owner" 2>/dev/null)"
  [ -e "$S/out/run/terminal.json" ] && lane_say NOTE "run root already sealed"
  lane_done "identity=$id mode=check"
  exit 0
fi

[ "${2:-}" = "$(lane_identity "${LANE_FILES[@]}" 2>/dev/null)" ] || { echo "REFUSING: $MODE needs the launcher identity as its argument" >&2; exit 6; }
mkdir -p "$S/out" "$S/logs" || { echo "REFUSING: cannot create $S/out" >&2; exit 6; }
if [ "$MODE" = rehearse ]; then ROOT=$S/out/rehearsal; EXTRA=(--rehearsal); else ROOT=$S/out/run; EXTRA=(); fi
lane_init "mode=$MODE pairings=$PAIRINGS workers=$WORKERS"
lane_arm; g=$?; [ "$g" = 3 ] && lane_pause "$LANE_MSG"; [ "$g" = 0 ] || lane_abort 6 "$LANE_MSG"
lane_say ARMED "identity=$LANE_ARMED_ID"
[ -e "$ROOT/terminal.json" ] && lane_abort 7 "$ROOT already sealed; never re-dealt, never re-read by the lane"
[ -e "$LANE_LOCK" ] && lane_abort 5 "host lock held by: $(head -1 "$LANE_LOCK/owner" 2>/dev/null); direct admission only, no wait"
rt6_handoff before-lock || lane_abort 5 "$LANE_MSG; direct admission only"
blocks_registered || lane_abort 6 "$LANE_MSG"
lane_lock_acquire; g=$?; case $g in 0) ;; 3) lane_pause "$LANE_MSG" ;; 5) lane_abort 5 "$LANE_MSG" ;; *) lane_abort 6 "$LANE_MSG" ;; esac
[ "$(lane_owner_pid)" = "$$" ] && [ -d "$LANE_LOCK" ] || lane_abort 6 "the host lock is not held by this launcher"
rt6_handoff under-lock || lane_abort 5 "$LANE_MSG"
lane_admit after-wait; g=$?; [ "$g" = 3 ] && lane_pause "$LANE_MSG"; [ "$g" = 0 ] || lane_abort 6 "$LANE_MSG"
lane_say CHECKED "$LANE_MSG"
# the accepted admission, published before any outcome exists
ADM=$S/out/admission-$MODE-$(date -u +%Y%m%dT%H%M%SZ)-$$.txt
( set -C; printf 'mode=%s\ndispatch=%s\npins_sha256=%s\ntree_head=%s\nrt6_held=%s\nrt6_digest=%s\nworkers=%s\npairings=%s\n' \
    "$MODE" "$LANE_ARMED_ID" "$PINS_SHA" "$TREE_HEAD" "$RT6_HELD" "$RT6_DIGEST" "$WORKERS" "$PAIRINGS" > "$ADM" ) \
  || lane_abort 6 "cannot publish the admission record $ADM"
ADM_SHA=$(lane_sha "$ADM")
lane_say CHECKED "admission record $ADM sha256=$ADM_SHA"

PAIR_ARGS=(); for p in $PAIRINGS; do PAIR_ARGS+=(--pairing "$p"); done
DIR_ARGS=(); for d in $PACKAGE_DIRS; do DIR_ARGS+=(--package-dir "$d"); done
LANE_LOG=$S/logs/$MODE-producer.log; LANE_MAX_SECONDS=$RUN_MAX; LANE_PAUSE_NOTE="producer (sealed slots resume)"
cd "$T" || lane_abort 6 "cannot enter $T"
lane_supervise nice -n 5 "$PY" -B -m dev.s212.generality run --root "$ROOT" "${PAIR_ARGS[@]}" "${DIR_ARGS[@]}" \
  --workers "$WORKERS" ${EXTRA[@]+"${EXTRA[@]}"}; rc=$?
[ "$rc" = 0 ] || lane_abort 4 "producer rc=$rc"
[ -f "$ROOT/terminal.json" ] || lane_abort 4 "producer rc 0 without a terminal"
TSHA=$(lane_sha "$ROOT/terminal.json")
faults=$(grep -l '"status": "fault"' -r "$ROOT/slots" 2>/dev/null | wc -l | tr -d ' ')
lane_say STEP "sealed terminal=$TSHA slots=$(lane_count_files "$ROOT/slots" '*.json') faulted_slots=$faults"

readmit read
LANE_LOG=$S/logs/$MODE-reader.log; LANE_MAX_SECONDS=$READ_MAX; LANE_PAUSE_NOTE="reader"
OUT=$S/out/$MODE-verdict.json
lane_supervise "$PY" -B -m dev.s212.reader --root "$ROOT" --out "$OUT" --terminal-sha256 "$TSHA"; rc=$?
echo "$rc" > "$S/out/$MODE-reader.rc" || lane_abort 4 "cannot record the reader rc"
if [ "$MODE" = rehearse ]; then
  [ "$rc" != 0 ] && grep -q "rehearsal root carries no verdict" "$LANE_LOG" && [ ! -e "$OUT" ] \
    || lane_abort 4 "the reader did not refuse the rehearsal root (rc=$rc)"
  lane_done "rehearsal reader refused as required terminal_sha256=$TSHA admission_sha256=$ADM_SHA identity=$LANE_ARMED_ID mode=rehearse"
  exit 0
fi
[ "$rc" = 0 ] && [ -f "$OUT" ] || lane_abort 4 "reader rc=$rc: $(tail -1 "$LANE_LOG" | cut -c1-300)"
V=$("$PY" -I -c 'import json,sys; v=json.load(open(sys.argv[1]))["verdicts"]; print(" ".join(f"{k}={v[k][\"verdict\"]}" for k in sorted(v)))' "$OUT") \
  || lane_abort 4 "unreadable verdict"
(cd "$S/out" || exit 1; shasum -a 256 run/terminal.json run-verdict.json run-reader.rc "$(basename "$ADM")" > SHA256SUMS) \
  || lane_abort 4 "readout seal failed"
lane_done "$V verdict_sha256=$(lane_sha "$OUT") terminal_sha256=$TSHA admission_sha256=$ADM_SHA sums_sha256=$(lane_sha "$S/out/SHA256SUMS") identity=$LANE_ARMED_ID mode=run"
