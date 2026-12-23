# Offline bot release check

Build the payload from the checkout used for the app. Use the weights named by
`fly.toml` plus the Standard package pinned in `MANIFEST.sha256`. Rebuild the
native extensions when their inputs change. The Xcode phase checks both
`INPUTS.sha256` lists. Keep `PYBOT_PRECOMPILE` unset for the shipping build.

## Compare with a server room

For a host check, use a fresh temporary directory. The host Python and the
five compiled extensions under `server/shengji` must match each other. Build
those extensions from the same checkout. Never ship the host binaries.

From the repository root, after staging the payload and building the host extensions:

```bash
set -eu
stage=$(mktemp -d)
pybot=web/ios/pybot
"$pybot/inputs.sh" check payload "$pybot/payload"
cp -R "$pybot/payload" "$stage/app"
for mod in engine/_fast ai/_cwv_math ai/_endgame_fast train/_pv_fast train/_reply_fast; do
  cp server/shengji/"$mod".*.so "$stage/app/shengji/${mod%/*}/"
done
export SHENGJI_OFFLINE_NATIVE_PAYLOAD="$stage/app"
export SHENGJI_OFFLINE_BOT_PAYLOAD="$stage/app"
cd server
.venv/bin/python scripts/test_checkout.py --engine compiled -- -q -s \
  tests/test_offline_bot.py tests/test_pybot_inputs.py tests/test_pybot_ballot.py \
  -k 'packaged_decisions or boot_bytecode or manifest_pins'
```

The room records the actual decisions, including value methods installed on
individual bots. A fresh interpreter calls the staged app through the Python bridge. Each
request carries the previous verdict and checks that the session adopted
the exact bot that searched. The last decision stays pending until exit.
Both levels must declare, bury and play. Require the full
release name, all native modules, the Standard scorer and exact cards.
A different decision with a deadline flag still fails this check. Inspect
both clocks before attributing a mismatch to the policy.

## What the phone runs

- Advanced uses the served builder. Standard uses the same declaration and
  bury policy and the server's S136 casual scorer for play. A missing scorer
  can fall back to Advanced at runtime, so check the Standard identity.
- The app maps model and writable paths locally. It restores the pinned belief
  archive from the shared weights and a reference file during initialization.
  The configured budgets, world count, search switches and thread settings
  come from the bundled Fly environment. The phone serializes calls on its
  own queue and seeds once per launch. The server seeds per room.
- The WebView imposes a separate 6 s declaration, 6 s bury and 4 s play limit
  and can substitute SmartBot. Three consecutive failures stop further calls.
  The Python comparison cannot establish device latency or fallback rates.
- Even in a bytecode trial, Swift checks for `offline_bot.py` before it starts
  Python. Keep that file and the MC ballot's source dependencies as source.
  Require matching embedded CPython patch version and bytecode magic, identical
  ballots and decisions, and device cold-start, footprint and size measurements
  before considering activation.
