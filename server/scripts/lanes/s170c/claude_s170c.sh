#!/bin/bash
# lane-lib: required
# S170 BD confirmation on the M5 Ultra: the confirmation of the S170 BD screen pass.  Arm BD (release 55 + ubv + udv) vs
# release 55 as served: a 20-deal validity pilot (kind confirmation_pilot), then 7,840 fresh paired seat-swapped rank-mixed
# deals (kind confirmation), both under the 300 s per-mirror play cap, under the dev/s170 kit on the tree $T.  The launcher
# holds the shared host lock from the pilot through the read.
#
# usage: claude_s170c.sh MODE      MODE = identity | check | run ID | rehearse DEALS
#   identity      prints the launcher identity (lane_identity of LANE_FILES = the RELEASE token); runs nothing
#   check         every arming check except the RELEASE and the lock (hostname, HOLD, pins, tree, seeds, handoff,
#                 predecessor, queue, saved output); writes check.status only
#   run ID        ID must equal the launcher identity, and S170C_RELEASE's first field must too (checked at arming and before
#                 every step).  Direct admission: a held host lock refuses (ABORT rc=5).  Before and again under the lock
#                 (dev/s170/admission.py): the R55 data-loop chain sealed CHAIN_SEALED_LEG and stopped on the HOLD of
#                 CHAIN_HELD_LEG, its next manifest leg (no other STOP); the S158 screen packet PRED_PACKET finished with its
#                 exact LANE DONE line (identity PRED_ID, a terminal of its reservation) after that stop; and the fresh
#                 fleet queue snapshot releases this lane's one explicit entry (id QUEUE_ID, state released, kind QUEUE_KIND,
#                 sha = the identity, no blocked_on) as its first non-filler Ultra entry; an empty queue refuses.  The
#                 accepted snapshot digest, the predecessor terminal digest, the dispatch and the pin digest go to the
#                 status log and to out/admission-*.txt before any read, and to the DONE line.
#   rehearse N    off the Ultra only, with S170C_REHEARSE_CFG (sourced after the cfg; it sets S, T, PY, INPUTS, LANE_*):
#                 the first N seeds of the confirmation pilot reservation through the same step and reader, marked as a
#                 rehearsal; no RELEASE, no lock, no seed registry, no handoff, predecessor or queue check.
# Steps: confirmation_pilot -> its terminal -> the sealed reader once (PILOT_VALID or ABORT) -> confirmation -> its
# terminal -> the sealed reader once (PASS or FAIL; DEV_INVALID is ABORT).  A verdict is always derived from the sealed
# result through its receipt (sealed_reader --saved-only: reservation, dispatch, terminal, play cap, rehearsal marker and
# the reader and analysis code digests); a step whose root verifies that way is reused without re-reading; any other
# existing root stops the lane (ABORT rc=7) with its slots kept.  The reader rechecks every HOLD through the read.
# Status ($S/<mode>.status): S170C START|ARMED|LOCKED|CHECKED|PRODUCER|STEP|NOTE ...; one terminal line:
#   S170C DONE claude-s170c-run <utc> BD=<PASS|FAIL> sums_sha256=<sha> queue_snapshot_sha256=<sha> pins_sha256=<sha>
#              predecessor_terminal_sha256=<sha> identity=<id> mode=run rc=0
#   S170C PAUSED <lane> <utc> reason=...   (HOLD, wall ceiling, disk floor, signal)
#   S170C ABORT <lane> <utc> rc=<n> reason=...
set -u
export PATH="/usr/bin:/bin:/usr/sbin:/sbin:$PATH"
# BEGIN SANITIZE: no inherited lane_lib control (LANE_USE_LOCK, LANE_GATE_PROCEED, LANE_ARMED_ID, ...) reaches this launcher
for v in $(compgen -e); do case $v in LANE_*) unset "$v" ;; esac; done
# END SANITIZE
MODE=${1:?usage: claude_s170c.sh identity|check|run ID|rehearse DEALS}
W=$(cd "$(dirname "$0")" && pwd) && [ -n "$W" ] || { echo "REFUSING: cannot resolve the launcher directory" >&2; exit 6; }
. "$W/lanes/lane_lib.sh"
. "$W/s170c.cfg"
case $MODE in
  run)      LANE_NAME=claude-s170c-run;      LANE_RELEASE=$S170C_RELEASE ;;
  check)    LANE_NAME=claude-s170c-check;    LANE_RELEASE="" ;;
  rehearse) LANE_NAME=claude-s170c-rehearse; LANE_RELEASE="" ;;
  identity) ;;
  *) echo "MODE must be identity, check, run or rehearse" >&2; exit 2 ;;
esac
LANE_FILES=("$W/claude_s170c.sh" "$W/lanes/lane_lib.sh" "$W/s170c.cfg")
if [ "$MODE" = identity ]; then lane_identity "${LANE_FILES[@]}"; exit $?; fi
if [ "$MODE" = rehearse ]; then
  REH_DEALS=${2:?rehearse needs DEALS}
  case $REH_DEALS in ''|*[!0-9]*) echo "DEALS must be a positive integer" >&2; exit 2;; esac
  [ "$(hostname)" != "$LANE_HOSTNAME" ] || { echo "REFUSING: rehearse never runs on $LANE_HOSTNAME" >&2; exit 6; }
  [ -f "${S170C_REHEARSE_CFG:-}" ] || { echo "REFUSING: rehearse needs S170C_REHEARSE_CFG" >&2; exit 6; }
  . "$S170C_REHEARSE_CFG"
  LANE_HOSTNAME=$(hostname)
else
  [ "$W" = "$S" ] || { echo "REFUSING: launcher directory $W is not the lane $S" >&2; exit 6; }
fi
LANE_STATUS=$S/$MODE.status
LANE_PINS="$(echo "$S170C_PINS" | awk 'NF {print $2"  "$1}')"
s170c_pin_hook() {   # the kit tree clean, every pinned path at its object id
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
LANE_PIN_HOOK=s170c_pin_hook
last=$(lane_last_state "$LANE_STATUS")
if [ "$MODE" = run ]; then   # a finished run is never run again
  case "$last" in "S170C DONE "*) echo "refusing: $LANE_STATUS already ends DONE: $last" >&2; exit 2;; esac
fi
export PYTHONPATH="$T/server:$T/dev/s170" SHENGJI_FAST=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 \
  VECLIB_MAXIMUM_THREADS=1 NUMEXPR_NUM_THREADS=1
SUP=$T/dev/s170/supervisor.py; RD=$T/dev/s170/sealed_reader.py
HOLD_ARGS=(); for h in $LANE_HOLDS; do HOLD_ARGS+=(--hold "$h"); done   # the reader rechecks these through the read
PINS_SHA=$(printf '%s\n%s\n' "$LANE_PINS" "$TREE_PINS" | shasum -a 256 | cut -c1-64)
QUEUE_SHA=""; PRED_SHA=""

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
  [ "$MODE" = run ] || return 0
  lane_admit "pre-$1"; g=$?; [ "$g" = 3 ] && lane_pause "$LANE_MSG"; [ "$g" = 0 ] || lane_abort 6 "$LANE_MSG"
}
VERDICT=""
run_step() {   # ARM KIND [DEALS]: one reservation, then its reader once; sets VERDICT
  local arm=$1 kind=$2 deals=${3:-} root=$S/out/$2-$1 r rc tsha extra=()
  [ -n "$deals" ] && extra=(--deals "$deals" --rehearsal)
  step_state "$root" "$arm" "$kind" "$deals"; r=$?
  [ "$r" = 2 ] && lane_abort 7 "$LANE_MSG; kept for a decision, never re-dealt"
  if [ "$r" = 0 ]; then
    readmit "$kind-$arm"
    LANE_LOG=$S/logs/$kind-$arm.log; LANE_PAUSE_NOTE="step $kind $arm"
    if [ "$kind" = confirmation_pilot ]; then LANE_MAX_SECONDS=$PILOT_MAX; else LANE_MAX_SECONDS=$ARM_MAX; fi
    lane_supervise nice -n 10 "$PY" -B "$SUP" --root "$root" --arm "$arm" --kind "$kind" --package-dir "$INPUTS" \
      --dispatch-sha256 "$DISPATCH" --workers "$WORKERS" ${extra[@]+"${extra[@]}"}; rc=$?
    [ "$rc" = 0 ] || lane_abort 4 "$kind $arm supervisor rc=$rc ($(head -c 300 "$root/terminal.json" 2>/dev/null))"
    grep -q '"status": "LANE DONE"' "$root/terminal.json" 2>/dev/null || lane_abort 4 "$kind $arm: no LANE DONE terminal"
    tsha=$(lane_sha "$root/terminal.json")
    lane_say STEP "$kind $arm sealed terminal=$tsha slots=$(lane_count_files "$root/slots" result.json)"
    readmit "read-$kind-$arm"
    LANE_LOG=$S/logs/read-$kind-$arm.log; LANE_MAX_SECONDS=$READ_MAX; LANE_PAUSE_NOTE="step read $kind $arm"
    lane_supervise /bin/bash -c 'exec "$1" -B "$2" "$3" --arm "$4" --kind "$5" --dispatch-sha256 "$6" --terminal-sha256 "$7" "${@:9}" > "$8"' \
      read "$PY" "$RD" "$root" "$arm" "$kind" "$DISPATCH" "$tsha" "$root.read.out" ${extra[@]+"${extra[@]}"} \
      ${HOLD_ARGS[@]+"${HOLD_ARGS[@]}"}; rc=$?
    echo "$rc" > "$root.read.rc" || lane_abort 4 "cannot record the reader rc"
    [ "$rc" = 0 ] || lane_abort 4 "$kind $arm reader rc=$rc: $(tail -1 "$root.read.out" 2>/dev/null | cut -c1-300)"
  fi
  verify_saved "$root" "$arm" "$kind" "$deals" || lane_abort 4 "$kind $arm: $LANE_MSG"
  case "$MODE:$kind:$VERDICT" in
    *:confirmation_pilot:PILOT_VALID|run:confirmation:PASS|run:confirmation:FAIL) ;;
    *) lane_abort 4 "$kind $arm verdict $VERDICT ($(tail -1 "$root.read.out" | cut -c1-300))" ;;
  esac
  lane_say STEP "$kind $arm read verdict=$VERDICT receipt=$(lane_sha "$root/readout/receipt.json")"
}
admission() {   # MOMENT: the intended data-loop handoff and the canonical Ultra queue, both fail closed
  local o
  o=$("$PY" -I -B "$T/dev/s170/admission.py" chain "$CHAIN_STATUS" "$CHAIN_SEALED_LEG" "$CHAIN_HELD_LEG" "$CHAIN_HOLD" "$CHAIN_MANIFEST" 2>&1) \
    || { LANE_MSG="$1: $(echo "$o" | tail -1 | cut -c1-250)"; return 1; }
  lane_say CHECKED "$1: $o"
  o=$("$PY" -I -B "$T/dev/s170/admission.py" predecessor "$PRED_PACKET" "$PRED_ID" "$CHAIN_STATUS" "$PRED_SEED0" \
      "$PRED_DEALS" "$PRED_WORKERS" 2>&1) || { LANE_MSG="$1: $(echo "$o" | tail -1 | cut -c1-250)"; return 1; }
  PRED_SHA=${o##*terminal_sha256=}
  lane_say CHECKED "$1: $o"
  o=$("$PY" -I -B "$T/dev/s170/admission.py" queue "$QUEUE_SNAPSHOT" "$QUEUE_SOURCE" "$QUEUE_ID" "$S/claude_s170c.sh" \
      "$DISPATCH" "$QUEUE_KIND" 2>&1) || { LANE_MSG="$1: $(echo "$o" | tail -1 | cut -c1-250)"; return 1; }
  QUEUE_SHA=${o##*snapshot_sha256=}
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
  DISPATCH=$id
  admission check || lane_say NOTE "not admissible now: $LANE_MSG"
  [ -e "$LANE_LOCK" ] && lane_say NOTE "host lock held now by: $(head -1 "$LANE_LOCK/owner" 2>/dev/null)"
  for arm in $ARMS; do for kind in confirmation_pilot confirmation; do
    step_state "$S/out/$kind-$arm" "$arm" "$kind" ""; r=$?
    [ "$r" = 1 ] && lane_say CHECKED "$kind $arm: verified saved result $VERDICT; reused"
    [ "$r" = 2 ] && lane_say NOTE "$kind $arm: $LANE_MSG"
  done; done
  lane_done "identity=$id mode=check"
  exit 0
fi

mkdir -p "$S/out" "$S/logs" || { echo "REFUSING: cannot create $S/out" >&2; exit 6; }
if [ "$MODE" = rehearse ]; then
  lane_init "mode=rehearse deals=$REH_DEALS arms=$ARMS"
  if lane_hold_present; then lane_pause "$LANE_MSG"; fi
  DISPATCH=$(lane_identity "${LANE_FILES[@]}") || lane_abort 6 "identity"
  lane_check_pins || lane_abort 6 "$LANE_MSG"
  lane_say CHECKED "identity=$DISPATCH pins and tree ok (rehearsal: no RELEASE, lock, seed registry or chain gate)"
  out=""
  for arm in $ARMS; do run_step "$arm" confirmation_pilot "$REH_DEALS"; out="$out $arm=$VERDICT"; done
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
( set -C; printf 'dispatch=%s\nqueue_snapshot_sha256=%s\npins_sha256=%s\npredecessor_terminal_sha256=%s\nchain=%s %s\n' \
    "$DISPATCH" "$QUEUE_SHA" "$PINS_SHA" "$PRED_SHA" "$CHAIN_SEALED_LEG" "$CHAIN_HELD_LEG" > "$ADM" ) || lane_abort 6 "cannot publish the admission record $ADM"
lane_say CHECKED "admission record $ADM sha256=$(lane_sha "$ADM") queue_snapshot_sha256=$QUEUE_SHA"
summary=""
for arm in $ARMS; do
  run_step "$arm" confirmation_pilot
  run_step "$arm" confirmation
  summary="$summary $arm=$VERDICT"
done
(cd "$S/out" || exit 1; set --; for f in *.read.out *.read.rc */readout/receipt.json */readout/result.json */terminal.json */slot-seals.json; do
   [ -e "$f" ] && set -- "$@" "$f"; done; shasum -a 256 "$@" > SHA256SUMS) || lane_abort 4 "readout seal failed"
lane_done "${summary# } sums_sha256=$(lane_sha "$S/out/SHA256SUMS") queue_snapshot_sha256=$QUEUE_SHA pins_sha256=$PINS_SHA predecessor_terminal_sha256=$PRED_SHA identity=$LANE_ARMED_ID mode=run"
