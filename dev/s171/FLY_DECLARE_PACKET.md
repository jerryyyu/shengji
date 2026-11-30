# S171 Fly declaration timing

The measurement compares BD and A on the first ten S171 rehearsal seeds, with both mirrors and R55 as the opposing side. Every room uses the server's actual deal and bot scheduler through one committed first play. The board sets the admitted declaration p99 limit at 0.600 seconds. This packet proposes a p99 limit of 1.0 second on the paired A-minus-BD time from first published card to first committed play. Both declarations and first play use the served pace. The report also includes the inter-card gap distribution, each arm's cumulative declaration time per round, declaration faults and the process's peak RSS. It uses an in-process all-bot room without a WebSocket transport or human responses. Pairing starts each arm with matching deals and seat seeds. This measures cadence under the isolated single-room load.

Jerry's handoff is on [board #1263](https://github.com/jerryyyu/shengji/issues/1263#issuecomment-7285453537). Claude owns review, release, execution and teardown. Before dispatch, publish the reviewed source head, archive SHA-256 and resolved image digest. Publish the admission file digest and machine ID before opening the outcome. Scope the machine and result to this dispatch. The data files and models travel in the bundle. The timed Python policies and server are imported from the image.

## Prepare on Mini

Use the exact, reviewed topic checkout and a fresh absolute staging directory outside the production checkout. The trusted local R55 package directory must contain all five files named by the release manifest. This command verifies the packages before constructing the bundle. Set REVIEWED to the full reviewed topic head and INPUTS to the R55 package directory.

```sh
set -eu
source_head=4114352167339e599b767b180f4787421668b382
project=/Users/jerryyu/Projects/shengji
py="$project/server/.venv/bin/python"
app=shengji-s171-timing
src="$PWD/dev/s171"
test "$(git rev-parse HEAD)" = "$REVIEWED"
mkdir "$STAGE"
"$py" -B "$src/pack_fly_declare_timing.py" "$INPUTS" "$STAGE/bundle.tgz" "$REVIEWED" > "$STAGE/bundle.sha"
mkdir "$STAGE/image"
git archive "$source_head" -- .dockerignore Dockerfile server web | tar -xf - -C "$STAGE/image"
printf 'app = "%s"\nprimary_region = "ewr"\n' "$app" > "$STAGE/image/fly-isolated.toml"
```

Build the pinned main Dockerfile and push the build to the dedicated app's registry. The build context contains no production Fly config. Start from an empty operator directory so Fly cannot inherit a project config. Reconcile any prior app or ambiguous creation result before proceeding.

```sh
cd "$STAGE"
flyctl apps create "$app" --org personal
flyctl deploy "$STAGE/image" --app "$app" --config "$STAGE/image/fly-isolated.toml" --build-only --push --remote-only
```

Record the resulting full digest in IMAGE as `registry.fly.io/shengji-s171-timing@sha256:...`. Tie that image to the reviewed source and publish it before machine dispatch. The guest refuses any difference in the Python tree or lockfile copied from the pinned Docker build context. The proof of native extension activation runs inside the guest.

## Dispatch after review

The guest uses one performance CPU and 2 GiB in EWR, the live geometry. One benchmark process runs at a time with native and BLAS thread limits of one, a 45-second per-room ceiling and a 30-minute process ceiling. Machine expiry is one hour from creation. Begin the benchmark within 15 minutes of creation to allow time to retrieve evidence. The paces alone take about 13⅓ minutes across 40 rooms. The admission check refuses serving sockets, mounts, other machine configuration and image drift.

```sh
cd "$STAGE"
flyctl machine run "$IMAGE" /bin/sleep 3600 --app "$app" --region ewr --vm-size performance-1x --vm-memory 2048 --name s171-declare --rm --restart no --skip-dns-registration --detach
```

Record the returned machine ID as MID. Use the recorded ID for every subsequent step. If machine creation is ambiguous, reconcile the named machine in the dedicated app. From this point, every terminal or prelaunch failure follows the evidence and teardown procedure.

```sh
flyctl machines list --app "$app" --json > inventory.json
"$py" -B "$src/fly_declare_admission.py" inventory.json "$MID" "${IMAGE##*@}" > admission.json
flyctl ssh sftp shell --app "$app" --machine "$MID" -C "put $STAGE/bundle.tgz /tmp/s171-fly-bundle.tgz"
```

In the verified machine console, set MID and SHA from the saved admission and published bundle record. Confirm no current HOLD, then Claude writes the release with noclobber and starts the process.

```sh
set -eu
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
flyctl ssh sftp shell --app "$app" --machine "$MID" -C "get /tmp/s171-fly-evidence.tgz $STAGE/evidence.tgz"
cd "$STAGE"
mkdir evidence
tar -xzf evidence.tgz -C evidence
```

Verify ownership from the saved creation and admission records. Once evidence is retrieved, destroy the exact machine and then the dedicated app. If the machine auto-destroyed, verify it is absent before app teardown. If inventory shows an unexpected machine, reconcile it before destroying the app. Preserve admission, RELEASE, terminal record and any available result. Report a failed transfer or cleanup on the owning handoff before closing.

```sh
flyctl machine destroy "$MID" --app shengji-s171-timing --force
flyctl apps destroy shengji-s171-timing --yes
```
