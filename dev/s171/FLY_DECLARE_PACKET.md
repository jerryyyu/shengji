# S171 Fly declaration timing

The paired measurement compares BD and A on the first ten S171 rehearsal seeds, with both mirrors and R55 as the opposing side. Every room uses the server's actual deal and bot scheduler through one committed first play. The board sets the admitted declaration p99 limit at 0.600 seconds. The paired A-minus-BD p99 from the first published card to declaration close must be at most 1.0 second. Each arm's p99 of the longest inter-card gap per round must be at most 0.8 seconds, the 0.2-second deal pace plus the 0.6-second declaration limit. The report includes time from the first card to first committed play and each arm's declaration-close excess over the nominal 99 deal intervals. It also includes the inter-card gap distribution, each arm's cumulative declaration time per round, declaration faults and the process's peak RSS. Declarations and first play use the served pace in an in-process all-bot room without a WebSocket transport or human responses. Pairing starts each arm with matching deals and seat seeds. This measures cadence under the isolated single-room load.

Jerry's handoff is on [board #1263](https://github.com/jerryyyu/shengji/issues/1263#issuecomment-7285453537). Claude owns review, release, execution and teardown. Before dispatch, publish the reviewed source head, archive SHA-256 and resolved image digest. Publish the admission file digest and machine ID before opening the outcome. Scope the machine and result to this dispatch. The data files and models travel in the bundle. The timed Python policies and server are imported from the image.

The 16-world successor changes only the candidates’ ordinary declaration budget. R55 still uses 64 worlds. Select the budget at freeze time with CANDIDATE_WORLDS=16. The runner reads the selection from the sealed bundle. The ten-deal Ultra proxy, separate run authorization and Claude’s review and RELEASE are prerequisites for a new Fly run. The original 64-world measurement is already complete.

For BD alone, set `CANDIDATE_WORLDS=16 BD_ONLY=1` when freezing. The bundle manifest includes the selected arm. Each of the ten rehearsal seeds runs two mirrored rooms with BD-16 and served R55. The BD admitted-call p99 must be at most 0.600 seconds and the longest per-round card-gap p99 at most 0.8 seconds. Declaration-close timing is reported in seconds from the first card and relative to the nominal deal duration. The A-minus-BD gate applies only to paired packets. Dispatch BD alone only after the BD-16 strength screen against R55 passes, Jerry authorizes the isolated Fly confirmation, and Claude completes review, admission and RELEASE.

## Prepare on Mini

Use the exact, reviewed topic checkout and set STAGE to a fresh absolute staging path outside the production checkout. The trusted local R55 package directory must contain all five files named by the release manifest. This command verifies the packages before constructing the bundle. Set REVIEWED to the full reviewed topic head and INPUTS to the R55 package directory.

```sh
set -eu
: "${STAGE:?}" "${REVIEWED:?}" "${INPUTS:?}"
case "$STAGE" in /*) ;; *) exit 1 ;; esac
umask 077
source_head=4114352167339e599b767b180f4787421668b382
project=/Users/jerryyu/Projects/shengji
py="$project/server/.venv/bin/python"
test "$(git rev-parse HEAD)" = "$REVIEWED"
mkdir "$STAGE"
git show "$REVIEWED:dev/s171/pack_fly_declare_timing.py" > "$STAGE/pack_fly_declare_timing.py"
set --
case "${BD_ONLY:-0}" in
    0) ;;
    1) set -- --bd-only ;;
    *) exit 1 ;;
esac
"$py" -B "$STAGE/pack_fly_declare_timing.py" "$INPUTS" "$STAGE/bundle.tgz" "$REVIEWED" \
    --candidate-worlds "${CANDIDATE_WORLDS:-64}" "$@" > "$STAGE/bundle.sha"
mkdir "$STAGE/image"
git archive "$source_head" -- .dockerignore Dockerfile server web > "$STAGE/image-context.tar"
tar -xf "$STAGE/image-context.tar" -C "$STAGE/image"
printf 'app = "shengji-s171-timing"\nprimary_region = "ewr"\n' > "$STAGE/image/fly-isolated.toml"
```

Build the pinned main Dockerfile and push the build to the dedicated app's registry. The build context contains no production Fly config. Run from STAGE so Fly does not inherit the checkout's config. Before creating the isolated app, capture the production machine inventory using the read-only command below. Reconcile any prior app or ambiguous creation result before proceeding.

```sh
set -eu
: "${STAGE:?}"
cd "$STAGE"
flyctl machines list --app shengji --json > production-before.json
flyctl apps create shengji-s171-timing --org personal
flyctl deploy "$STAGE/image" --app shengji-s171-timing --config "$STAGE/image/fly-isolated.toml" \
    --build-only --push --remote-only --image-label s171-4114352 > fly-build.log 2>&1
```

Resolve the pushed registry tag to a digest and use the full immutable image reference from `image.ref` as IMAGE in the remaining Mini steps. Publish the label, digest and builder output before machine dispatch. The guest refuses any difference in the Python tree or lockfile copied from the pinned Docker build context. The proof of native extension activation runs inside the guest.

```sh
set -eu
: "${STAGE:?}"
cd "$STAGE"
flyctl auth docker
docker buildx imagetools inspect registry.fly.io/shengji-s171-timing:s171-4114352 > fly-image-inspect.txt
image_digest=$(awk '/^Digest:[[:space:]]/ {print $2}' fly-image-inspect.txt)
test "${#image_digest}" -eq 71
printf '%s\n' "$image_digest" | LC_ALL=C grep -qxE 'sha256:[0-9a-f]{64}'
printf 'registry.fly.io/shengji-s171-timing@%s\n' "$image_digest" > image.ref
```

## Dispatch after review

The guest uses one performance CPU and 2 GiB in EWR, the live geometry. One benchmark process runs at a time with native and BLAS thread limits of one, a 45-second per-room ceiling and a 30-minute process ceiling. Machine expiry is one hour from creation. Begin the benchmark within 15 minutes of creation to allow time to retrieve evidence. The card pace accounts for about 13⅓ minutes across 40 paired rooms, or 6⅔ minutes across 20 BD-only rooms. The admission check requires automatic machine destruction at expiry and refuses serving sockets, mounts, other machine configuration and image drift.

```sh
set -eu
: "${STAGE:?}" "${IMAGE:?}"
cd "$STAGE"
test "$IMAGE" = "$(cat image.ref)"
flyctl machine run "$IMAGE" /bin/sleep 3600 --app shengji-s171-timing --region ewr --vm-size performance-1x --vm-memory 2048 --name s171-declare --rm --restart no --skip-dns-registration --detach
```

Record the returned machine ID as MID. Use the recorded ID for every subsequent step. If machine creation is ambiguous, reconcile the named machine in the dedicated app. Every failure after app creation follows the evidence and teardown procedure. Set TOPIC to the absolute path of the reviewed topic checkout for the admission step.

```sh
set -eu
: "${STAGE:?}" "${MID:?}" "${IMAGE:?}" "${TOPIC:?}" "${REVIEWED:?}"
cd "$STAGE"
test "$IMAGE" = "$(cat image.ref)"
flyctl machines list --app shengji-s171-timing --json > inventory.json
git -C "$TOPIC" show "$REVIEWED:dev/s171/fly_declare_admission.py" > fly_declare_admission.py
/Users/jerryyu/Projects/shengji/server/.venv/bin/python -B fly_declare_admission.py \
    inventory.json "$MID" "${IMAGE##*@}" > admission.json
flyctl ssh sftp put bundle.tgz /tmp/s171-fly-bundle.tgz --app shengji-s171-timing --machine "$MID"
```

In the verified machine console, set MID and SHA from the saved admission and published bundle record. Confirm no current HOLD, then Claude writes the release with noclobber and starts the process.

```sh
set -eu
: "${MID:?}" "${SHA:?}"
test "$FLY_APP_NAME" = shengji-s171-timing
test "$FLY_MACHINE_ID" = "$MID"
test "$(sha256sum /tmp/s171-fly-bundle.tgz | cut -d ' ' -f 1)" = "$SHA"
mkdir /tmp/s171-fly-timing
cd /tmp/s171-fly-timing
mv /tmp/s171-fly-bundle.tgz bundle.tgz
tar -xzf bundle.tgz
sha256sum --quiet --strict --check SHA256SUMS
test ! -e launcher.HOLD
(set -C; printf '%s %s\n' "$SHA" "$MID" > launcher.RELEASE)
nohup setsid /bin/sh dev/s171/run_fly_declare_timing.sh "$SHA" > supervisor.log 2>&1 </dev/null &
```

## Evidence and teardown

Observe the same machine for the completion marker and progress log. A lost connection calls for reconnecting to that ID. The wrapper writes `producer.done` only on a completed valid PASS (rc 0), valid latency FAIL (rc 3) or invalid measurement report (rc 4). Refusals, HOLD or timeout preserve the available log and partial report. Retrieve the marker, summary and logs before teardown, including on prelaunch failure. A successful summary is an already validated aggregate, produced in the same process as the measurements. Verify its digest against the marker on Mini before reading it. An invalid measurement carries declaration fault counts and no timing verdict.

```sh
# On the verified guest, after terminal or prelaunch failure.
set -eu
: "${MID:?}"
test "$FLY_APP_NAME" = shengji-s171-timing
test "$FLY_MACHINE_ID" = "$MID"
if test -d /tmp/s171-fly-timing; then
    cd /tmp/s171-fly-timing
    set --
    for entry in producer.done result.json report.tmp started launcher.RELEASE launcher.HOLD supervisor.log; do
        if test -e "$entry"; then set -- "$@" "$entry"; fi
    done
    if test "$#" -gt 0; then tar -czf /tmp/s171-fly-evidence.tgz "$@"; fi
fi
```

```sh
# On Mini, when the evidence archive exists.
set -eu
: "${STAGE:?}" "${MID:?}"
cd "$STAGE"
flyctl ssh sftp get /tmp/s171-fly-evidence.tgz evidence.tgz --app shengji-s171-timing --machine "$MID"
mkdir evidence
tar -xzf evidence.tgz -C evidence
```

Verify ownership from the saved creation and admission records. Once evidence is retrieved, destroy the exact machine and then the dedicated app. The first inventory check allows only the recorded machine or an empty app. If creation failed before any machine existed, set MID to the literal `none` after reconciling creation. If inventory shows an unexpected machine, reconcile it before destroying the app. Preserve admission, RELEASE, terminal record and any available result. Report a failed transfer or cleanup on the owning handoff before closing.

```sh
set -eu
: "${STAGE:?}" "${MID:?}"
cd "$STAGE"
flyctl machines list --app shengji-s171-timing --json > isolated-before-teardown.json
jq -e --arg mid "$MID" 'type == "array" and length <= 1 and all(.[]; .id == $mid)' isolated-before-teardown.json
if jq -e 'length == 1' isolated-before-teardown.json >/dev/null; then
    flyctl machine destroy "$MID" --app shengji-s171-timing --force
fi
flyctl machines list --app shengji-s171-timing --json > isolated-after-machine-teardown.json
jq -e 'type == "array" and length == 0' isolated-after-machine-teardown.json
flyctl apps destroy shengji-s171-timing --yes
```

If reconciliation shows the dedicated app is already absent, proceed directly to the closing proof. Confirm the dedicated app is absent and the production machine IDs, image digests and states match the snapshot. Publish both results with any timing readout. The organization-level Fly builder persists after app teardown.

```sh
set -eu
: "${STAGE:?}"
cd "$STAGE"
flyctl apps list --json > apps-after.json
jq -e '
  type == "array" and length > 0
  and all(.[]; ((.Name // .name) | type) == "string")
  and all(.[]; (.Name // .name) != "shengji-s171-timing")
' apps-after.json
flyctl machines list --app shengji --json > production-after.json
for phase in before after; do
    jq -ec '
      if type == "array" and length > 0
         and all(.[]; ([.id, .image_ref.digest, .state] | all(type == "string" and length > 0)))
      then map({id, digest: .image_ref.digest, state}) | sort_by(.id)
      else error("unexpected production machine inventory")
      end
    ' "production-$phase.json" > "production-$phase-summary.json"
done
diff -u production-before-summary.json production-after-summary.json
```
