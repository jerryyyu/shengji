#!/bin/bash
# lane-lib: required
# S167 DEV duel on the Mac mini: arm F (release 55 + bwf + hvf) vs release 55 as served.  A 20-deal validity pilot (kind
# pilot), then 1,000 paired seat-swapped rank-mixed deals (kind duel) on s167-dev-2916700000, under the dev/s167 kit on
# the tree $T, 4 workers at nice 10.  The launcher holds the Mini host lock from the pilot through the read.
#
# usage: claude_s167d.sh MODE      MODE = identity | check | run ID | rehearse DEALS
#   identity      prints the launcher identity (lane_identity of LANE_FILES = the RELEASE token); runs nothing
#   check         every arming check except the RELEASE and the lock (hostname, HOLD, pins, tree, seeds, queue, load,
#                 saved output); writes check.status only
#   run ID        ID must equal the launcher identity, and S167D_RELEASE's first field must too (checked at arming and
#                 before every step).  Direct admission: a held host lock refuses (ABORT rc=5).  Before and again under
#                 the lock (dev/s167/s167_admission.py): the 5-minute load average is at most LOAD_ADMIT_MAX, and the live
#                 fleet queue (QUEUE_FILE, hosts.QUEUE_HOST) releases this lane's one explicit entry (id QUEUE_ID, state
#                 released, kind screen, sha = the identity, no blocked_on) as its first non-filler entry; an empty
#                 queue refuses.  The accepted queue digest, the dispatch and the pin digest go to the status log and to
#                 out/admission-*.txt before any read, and to the DONE line.
#   rehearse N    on this host, with the host lock (no wait) and the same load admission, but no RELEASE, seed registry
#                 or queue: the first N seeds of the pilot reservation through the same step and reader, into
#                 $S/rehearse/ (never $S/out).
# Inside each step the supervisor pauses between deals while the 5-minute load is above LOAD_PAUSE_ABOVE (8.0) and
# resumes below LOAD_RESUME_BELOW (6.0) (<root>/load.log, and the counts in the terminal).  A serving-budget fallback under load fails the arm.
# Steps: pilot (supervisor --kind pilot) -> its terminal -> the sealed reader once (PILOT_VALID or ABORT) -> duel
# (supervisor --kind duel) -> its terminal -> the sealed reader once (PASS or FAIL; DEV_INVALID is ABORT).
# A verdict is always derived from the sealed result through its receipt (s167_reader --saved-only: reservation,
# dispatch, terminal and the reader and analysis code digests); a step whose root verifies that way is reused without
# re-reading; any other existing root stops the lane (ABORT rc=7) with its slots kept.
# Status ($S/<mode>.status): S167D START|ARMED|LOCKED|CHECKED|PRODUCER|STEP|NOTE ...; one terminal line:
#   S167D DONE claude-s167d-run <utc> F=<PASS|FAIL> sums_sha256=<sha> queue_sha256=<sha> pins_sha256=<sha>
#              identity=<id> mode=run rc=0
#   S167D PAUSED <lane> <utc> reason=...   (HOLD, wall ceiling, disk floor, signal)
#   S167D ABORT <lane> <utc> rc=<n> reason=...
set -u
export PATH="/usr/bin:/bin:/usr/sbin:/sbin:$PATH"
# BEGIN SANITIZE: no inherited lane_lib control (LANE_USE_LOCK, LANE_GATE_PROCEED, LANE_ARMED_ID, ...) reaches this launcher
for v in $(compgen -e); do case $v in LANE_*) unset "$v" ;; esac; done
# END SANITIZE
MODE=${1:?usage: claude_s167d.sh identity|check|run ID|rehearse DEALS}
W=$(cd "$(dirname "$0")" && pwd) && [ -n "$W" ] || { echo "REFUSING: cannot resolve the launcher directory" >&2; exit 6; }
. "$W/lanes/lane_lib.sh"
. "$W/s167d.cfg"
case $MODE in
  run)      LANE_NAME=claude-s167d-run;      LANE_RELEASE=$S167D_RELEASE ;;
  check)    LANE_NAME=claude-s167d-check;    LANE_RELEASE="" ;;
  rehearse) LANE_NAME=claude-s167d-rehearse; LANE_RELEASE="" ;;
  identity) ;;
  *) echo "MODE must be identity, check, run or rehearse" >&2; exit 2 ;;
esac
LANE_FILES=("$W/claude_s167d.sh" "$W/lanes/lane_lib.sh" "$W/s167d.cfg")
if [ "$MODE" = identity ]; then lane_identity "${LANE_FILES[@]}"; exit $?; fi
[ "$W" = "$S" ] || { echo "REFUSING: launcher directory $W is not the lane $S" >&2; exit 6; }
OUT=$S/out
if [ "$MODE" = rehearse ]; then
  REH_DEALS=${2:?rehearse needs DEALS}
  case $REH_DEALS in ''|*[!0-9]*) echo "DEALS must be a positive integer" >&2; exit 2;; esac
  OUT=$S/rehearse
fi
LANE_STATUS=$S/$MODE.status
LANE_PINS="$(echo "$S167D_PINS" | awk 'NF {print $2"  "$1}')"
s167d_pin_hook() {   # the kit tree clean, every pinned path at its object id
  local line path want got
  [ -z "$(git -C "$T" status --porcelain --untracked-files=no 2>&1)" ] || { echo "tree $T is dirty"; return 1; }
  while IFS= read -r line; do
    [ -n "$line" ] || continue
    path=${line%% *}; want=${line#* }
    got=$(git -C "$T" rev-parse "HEAD:$path" 2>/dev/null)
    [ "$got" = "$want" ] || { echo "tree $T: $path is ${got:-missing}, pinned $want"; return 1; }
  done <<EOF
$TREE_PINS
EOF
}
LANE_PIN_HOOK=s167d_pin_hook
last=$(lane_last_state "$LANE_STATUS")
if [ "$MODE" = run ]; then   # a finished run is never run again
  case "$last" in "S167D DONE "*) echo "refusing: $LANE_STATUS already ends DONE: $last" >&2; exit 2;; esac
fi
export PYTHONPATH="$T/server:$T/dev/s167:$T/dev/s170" SHENGJI_FAST=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 \
  MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 NUMEXPR_NUM_THREADS=1
SUP=$T/dev/s167/s167_supervisor.py; RD=$T/dev/s167/s167_reader.py; ADMIT=$T/dev/s167/s167_admission.py
HOLD_ARGS=(); for h in $LANE_HOLDS; do HOLD_ARGS+=(--hold "$h"); done   # the reader rechecks these through the read
PINS_SHA=$(printf '%s\n%s\n' "$LANE_PINS" "$TREE_PINS" | shasum -a 256 | cut -c1-64)
QUEUE_SHA=""

verify_saved() {   # ROOT ARM KIND DEALS: the sealed result through its receipt (reservation, dispatch, terminal, code
                   # digests); its verdict in VERDICT.  Never reads a slot, never analyses.
  local root=$1 tsha extra=() o
  [ -n "$4" ] && extra=(--deals "$4" --rehearsal)
  tsha=$(lane_sha "$root/terminal.json") || { LANE_MSG="$root: no terminal"; return 1; }
  o=$("$PY" -B "$RD" "$root" --arm "$2" --kind "$3" --dispatch-sha256 "$DISPATCH" --terminal-sha256 "$tsha" \
      --saved-only ${extra[@]+"${extra[@]}"} ${HOLD_ARGS[@]+"${HOLD_ARGS[@]}"} 2>&1) || { LANE_MSG="$root: saved result refused: $(echo "$o" | tail -1 | cut -c1-200)"; return 1; }
  VERDICT=$(echo "$o" | head -1 | "$PY" -I -c 'import json,sys; print(json.loads(sys.stdin.readline())["verdict"])') \
    || { LANE_MSG="$root: unreadable verdict"; return 1; }
}
step_state() {   # ROOT ARM KIND DEALS: 0 = no attempt; 1 = a verified saved result (VERDICT set); 2 = anything else
  local root=$1
  [ -e "$root" ] || [ -L "$root" ] || return 0
  verify_saved "$@" && return 1
  LANE_MSG="$root exists without a verified sealed result ($LANE_MSG)"; return 2
}
readmit() {
  [ "$MODE" = run ] || { lane_hold_present && lane_pause "$LANE_MSG"; return 0; }
  lane_admit "pre-$1"; g=$?; [ "$g" = 3 ] && lane_pause "$LANE_MSG"; [ "$g" = 0 ] || lane_abort 6 "$LANE_MSG"
}
VERDICT=""
run_step() {   # ARM KIND [DEALS]: one reservation, then its reader once; sets VERDICT
  local arm=$1 kind=$2 deals=${3:-} root=$OUT/$2-$1 r rc tsha extra=()
  [ -n "$deals" ] && extra=(--deals "$deals" --rehearsal)
  step_state "$root" "$arm" "$kind" "$deals"; r=$?
  [ "$r" = 2 ] && lane_abort 7 "$LANE_MSG; kept for a decision, never re-dealt"
  if [ "$r" = 0 ]; then
    readmit "$kind-$arm"
    LANE_LOG=$S/logs/$MODE-$kind-$arm.log; LANE_PAUSE_NOTE="step $kind $arm"
    if [ "$kind" = pilot ]; then LANE_MAX_SECONDS=$PILOT_MAX; else LANE_MAX_SECONDS=$ARM_MAX; fi
    lane_supervise nice -n 10 "$PY" -B "$SUP" --root "$root" --arm "$arm" --kind "$kind" --package-dir "$INPUTS" \
      --dispatch-sha256 "$DISPATCH" --workers "$WORKERS" --pause-above "$LOAD_PAUSE_ABOVE" \
      --resume-below "$LOAD_RESUME_BELOW" ${extra[@]+"${extra[@]}"}; rc=$?
    [ "$rc" = 0 ] || lane_abort 4 "$kind $arm supervisor rc=$rc ($(head -c 300 "$root/terminal.json" 2>/dev/null))"
    grep -q '"status": "LANE DONE"' "$root/terminal.json" 2>/dev/null || lane_abort 4 "$kind $arm: no LANE DONE terminal"
    tsha=$(lane_sha "$root/terminal.json")
    lane_say STEP "$kind $arm sealed terminal=$tsha slots=$(lane_count_files "$root/slots" result.json) load_log_lines=$(wc -l < "$root/load.log" 2>/dev/null | tr -d ' ')"
    readmit "read-$kind-$arm"
    LANE_LOG=$S/logs/$MODE-read-$kind-$arm.log; LANE_MAX_SECONDS=$READ_MAX; LANE_PAUSE_NOTE="step read $kind $arm"
    lane_supervise /bin/bash -c 'exec "$1" -B "$2" "$3" --arm "$4" --kind "$5" --dispatch-sha256 "$6" --terminal-sha256 "$7" "${@:9}" > "$8"' \
      read "$PY" "$RD" "$root" "$arm" "$kind" "$DISPATCH" "$tsha" "$root.read.out" ${extra[@]+"${extra[@]}"} \
      ${HOLD_ARGS[@]+"${HOLD_ARGS[@]}"}; rc=$?
    echo "$rc" > "$root.read.rc" || lane_abort 4 "cannot record the reader rc"
    [ "$rc" = 0 ] || lane_abort 4 "$kind $arm reader rc=$rc: $(tail -1 "$root.read.out" 2>/dev/null | cut -c1-300)"
  fi
  verify_saved "$root" "$arm" "$kind" "$deals" || lane_abort 4 "$kind $arm: $LANE_MSG"
  case "$MODE:$kind:$VERDICT" in
    *:pilot:PILOT_VALID|run:duel:PASS|run:duel:FAIL) ;;
    *) lane_abort 4 "$kind $arm verdict $VERDICT ($(tail -1 "$root.read.out" | cut -c1-300))" ;;
  esac
  lane_say STEP "$kind $arm read verdict=$VERDICT receipt=$(lane_sha "$root/readout/receipt.json")"
}
load_admission() {   # MOMENT: the 5-minute load at most LOAD_ADMIT_MAX, fail closed
  local o
  o=$("$PY" -I -B "$ADMIT" load "$LOAD_ADMIT_MAX" 2>&1) || { LANE_MSG="$1: $(echo "$o" | tail -1 | cut -c1-250)"; return 1; }
  lane_say CHECKED "$1: load ok $o (max $LOAD_ADMIT_MAX)"
}
admission() {   # MOMENT: the load and the canonical Mini queue, both fail closed
  local o
  load_admission "$1" || return 1
  o=$("$PY" -I -B "$ADMIT" queue "$QUEUE_FILE" "$QUEUE_HOST" "$QUEUE_ID" "$S/claude_s167d.sh" "$DISPATCH" 2>&1) \
    || { LANE_MSG="$1: $(echo "$o" | tail -1 | cut -c1-250)"; return 1; }
  QUEUE_SHA=${o##*queue_sha256=}
  lane_say CHECKED "$1: $o dispatch=$DISPATCH pins_sha256=$PINS_SHA"
}

if [ "$MODE" = check ]; then
  lane_init "mode=check arms=$ARMS"
  id=$(lane_identity "${LANE_FILES[@]}") || lane_abort 6 "identity"
  [ "$(hostname)" = "$LANE_HOSTNAME" ] || lane_abort 6 "hostname $(hostname)"
  if lane_hold_present; then lane_pause "$LANE_MSG"; fi
  lane_check_pins || lane_abort 6 "$LANE_MSG"
  lane_say CHECKED "identity=$id pins and tree ok"
  if lane_require_registered_seeds "$BLOCK_SEED0" "$BLOCK_CLUSTERS"; then lane_say CHECKED "block: $LANE_MSG"
  else lane_say NOTE "not yet admissible for run: $LANE_MSG"; fi
  lane_disk_check && lane_say CHECKED "disk: $(lane_free_gib "$LANE_DISK_DIR") GiB free, floor $LANE_MIN_FREE_GIB" \
    || lane_say NOTE "not admissible now: $LANE_MSG"
  DISPATCH=$id
  admission check || lane_say NOTE "not admissible now: $LANE_MSG"
  [ -e "$LANE_LOCK" ] && lane_say NOTE "host lock held now by: $(head -1 "$LANE_LOCK/owner" 2>/dev/null)"
  for arm in $ARMS; do for kind in pilot duel; do
    step_state "$S/out/$kind-$arm" "$arm" "$kind" ""; r=$?
    [ "$r" = 1 ] && lane_say CHECKED "$kind $arm: verified saved result $VERDICT; reused"
    [ "$r" = 2 ] && lane_say NOTE "$kind $arm: $LANE_MSG"
  done; done
  lane_done "identity=$id mode=check"
  exit 0
fi

mkdir -p "$OUT" "$S/logs" || { echo "REFUSING: cannot create $OUT" >&2; exit 6; }
if [ "$MODE" = rehearse ]; then
  lane_init "mode=rehearse deals=$REH_DEALS arms=$ARMS"
  [ "$(hostname)" = "$LANE_HOSTNAME" ] || lane_abort 6 "hostname $(hostname)"
  if lane_hold_present; then lane_pause "$LANE_MSG"; fi
  DISPATCH=$(lane_identity "${LANE_FILES[@]}") || lane_abort 6 "identity"
  lane_check_pins || lane_abort 6 "$LANE_MSG"
  lane_say CHECKED "identity=$DISPATCH pins and tree ok (rehearsal: no RELEASE, seed registry or queue)"
  [ -e "$LANE_LOCK" ] && lane_abort 5 "host lock held by: $(head -1 "$LANE_LOCK/owner" 2>/dev/null); no wait"
  load_admission before-lock || lane_abort 5 "$LANE_MSG"
  lane_lock_acquire; g=$?; case $g in 0) ;; 3) lane_pause "$LANE_MSG" ;; *) lane_abort 5 "$LANE_MSG" ;; esac
  [ "$(lane_owner_pid)" = "$$" ] && [ -d "$LANE_LOCK" ] || lane_abort 6 "the host lock is not held by this launcher"
  out=""
  for arm in $ARMS; do run_step "$arm" pilot "$REH_DEALS"; out="$out $arm=$VERDICT"; done
  lane_done "rehearsal$out identity=$DISPATCH mode=rehearse"
  exit 0
fi

[ "${2:-}" = "$(lane_identity "${LANE_FILES[@]}" 2>/dev/null)" ] || { echo "REFUSING: run needs the launcher identity as its argument" >&2; exit 6; }
lane_init "mode=run arms=$ARMS"
lane_arm; g=$?; [ "$g" = 3 ] && lane_pause "$LANE_MSG"; [ "$g" = 0 ] || lane_abort 6 "$LANE_MSG"
DISPATCH=$LANE_ARMED_ID
lane_say ARMED "identity=$LANE_ARMED_ID"
[ -e "$LANE_LOCK" ] && lane_abort 5 "host lock held by: $(head -1 "$LANE_LOCK/owner" 2>/dev/null); direct admission only, no wait"
admission before-lock || lane_abort 5 "$LANE_MSG; direct admission only"
lane_require_registered_seeds "$BLOCK_SEED0" "$BLOCK_CLUSTERS" || lane_abort 6 "$LANE_MSG"
lane_say CHECKED "$LANE_MSG"
lane_lock_acquire; g=$?; case $g in 0) ;; 3) lane_pause "$LANE_MSG" ;; 5) lane_abort 5 "$LANE_MSG" ;; *) lane_abort 6 "$LANE_MSG" ;; esac
[ "$(lane_owner_pid)" = "$$" ] && [ -d "$LANE_LOCK" ] || lane_abort 6 "the host lock is not held by this launcher"
admission under-lock || lane_abort 5 "$LANE_MSG"
lane_admit after-wait; g=$?; [ "$g" = 3 ] && lane_pause "$LANE_MSG"; [ "$g" = 0 ] || lane_abort 6 "$LANE_MSG"
lane_say CHECKED "$LANE_MSG"
# the accepted admission, published before any outcome is read
ADM=$S/out/admission-$(date -u +%Y%m%dT%H%M%SZ)-$$.txt
( set -C; printf 'dispatch=%s\nqueue_sha256=%s\npins_sha256=%s\nhost=%s\n' "$DISPATCH" "$QUEUE_SHA" "$PINS_SHA" \
    "$(hostname)" > "$ADM" ) || lane_abort 6 "cannot publish the admission record $ADM"
lane_say CHECKED "admission record $ADM sha256=$(lane_sha "$ADM") queue_sha256=$QUEUE_SHA"
summary=""
for arm in $ARMS; do
  run_step "$arm" pilot
  run_step "$arm" duel
  summary="$summary $arm=$VERDICT"
done
(cd "$S/out" || exit 1; set --; for f in *.read.out *.read.rc */readout/receipt.json */readout/result.json */terminal.json */slot-seals.json */load.log admission-*.txt; do
   [ -e "$f" ] && set -- "$@" "$f"; done; shasum -a 256 "$@" > SHA256SUMS) || lane_abort 4 "readout seal failed"
lane_done "${summary# } sums_sha256=$(lane_sha "$S/out/SHA256SUMS") queue_sha256=$QUEUE_SHA pins_sha256=$PINS_SHA identity=$LANE_ARMED_ID mode=run"
