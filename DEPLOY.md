# Deploying Sheng Ji

The operator runbook: what is serving now, how to roll it back, and how to ship the next release.
Policy evidence lives in `AI_POLICIES.md` (the ladder table); measurement rules live in `RL_PLAN.md`.
Release records through release 46 in full: [docs_archive/deploy-through-2026-10-16.md](docs_archive/deploy-through-2026-10-16.md); 45-54: [docs_archive/deploy-rollback-records-r45-r54.md](docs_archive/deploy-rollback-records-r45-r54.md).

## Terms

| term | meaning |
|---|---|
| release | the number `SHENGJI_RELEASE` names in `fly.toml`. `server/releases/recipes/r<N>.json` is the whole bot and `server/releases/r<N>.json` its name and packages; the server refuses to start when the recipe, a model file's sha256 or the name does not hold, or when a `SHENGJI_BOT`, `SHENGJI_PV_*` or `SHENGJI_CWV_*` setting stands beside it |
| served name | the release file's `bot_name`, checked against its recipe; `/healthz` reports it as `bot` |
| play package | the NumPy value net (the evaluator at every stage): G3 Stage A's `g3a-e04-f4f4127e.npz` in release 50; `smv3out-491ee4bf.npz` in releases 36–49, where it was also the card-play policy head |
| card-play prior | the policy net that admits the card-play candidates, under `SHENGJI_PV_PRIOR_*`: FT1's `p0-ft1-1fa201b2.npz` in releases 50–56; releases 36–49 and 57 bind none and use the play package's own head |
| unified package | the all-data unified model's readout, under `SHENGJI_PV_UNIFIED_*` (releases 53 and 54: `ut-all-97c07be8.npz`): the root prior, the own-trick leaf values and the greedy-finish reply ranking, from the trunk forward the belief package's proposal runs |
| prior (`/healthz` `prior`) | the `SHENGJI_CWV_PRIOR_*` package, which the `pv-search` bot never consults; release 57 binds none and `/healthz` reports `null` (releases up to 56 carried JS-M1's `js-m1-0d17fd03.npz` there) |
| belief package | the hidden-hand model: the unified model's `ut-all-belief-1b1fd2de.npz` in releases 53 and 54; B1a's `b1a-028131a0.npz` in releases 50–52; S58's `s58-e6-42444515.npz` in releases 48 and 49; S17's `s17long-e2-763b5e05.npz` in release 46 |
| volume | the Fly volume mounted at `/data`; packages in `/data/models`, room logs in `/data/logs`, support-form messages appended to `/data/support_messages.jsonl` (one JSON line each; nothing is emailed), Nearby device-test logs appended to `/data/nearby_logs/<device>/<UTC date>.txt` (`SHENGJI_NEARBY_LOG_ROOT`; write-only `POST /api/nearby-log`, read over `flyctl ssh`; day files kept 14 days, 500 MB cap) |
| image | `registry.fly.io/shengji:<image>`; Fly numbers each deploy `vNN` |
| smoke | a run of the served bot through the server path (`_paced_bot_step` / `_commit_bot_turn`) |
| first-room reader | the Python snippet in step 9 of the Release checklist, run once on the first live room's log |

Every deploy so far ran on machine `48e7e35a9597e8`, app `shengji`.

Google sign-in is on when `GOOGLE_CLIENT_ID` (the web client) is set; the optional comma-separated `GOOGLE_IOS_CLIENT_IDS` adds native-app client ids that the login endpoint also accepts as a token audience. Set it as a Fly secret, since a `fly.toml` `[env]` line would need a `NON_BOT_KEYS` entry in `server/shengji/releases.py` first.

Sign in with Apple (`POST /api/auth/apple`, iOS app only) needs no configuration to sign people in: the identity token is checked against Apple's public keys with the bundle id `com.jerryyu.shengji` as audience. Revoking the Apple grant on account deletion, which App Review requires, needs three Fly secrets: `APPLE_SIGNIN_KEY` (the PEM text of the Sign in with Apple `.p8` key; literal `\n` escapes are accepted), `APPLE_KEY_ID` and `APPLE_TEAM_ID`. Without them sign-in still works, the authorization code is not exchanged and deletion revokes nothing, each counted in `apple_auth.COUNTERS` and logged as a warning. The App ID needs the Sign in with Apple capability enabled in the developer portal for the `App.entitlements` entry to sign.

## Changing the release

Set `SHENGJI_RELEASE` in `fly.toml` to another release with a file in `server/releases/recipes/` (55, 56 and 57), check that its model
files are on the volume, and deploy at 0 rooms. To roll back, name the earlier release the same way, or redeploy the
earlier image with the `fly.toml` it was deployed with: an image older than `SHENGJI_RELEASE` does not read that line and
needs its own settings. `SHENGJI_MODEL_DIR` says where the model files are (default `/data/models`).

## Advanced's own bot

`SHENGJI_ADVANCED_BOT` (unset in production) gives Advanced seats a compiled bot of their own; the release still plays Standard,
Beginner and the ladder's house bots. The value is the sha256 of the package's `package.json`. The package is a folder,
`/data/models/native-<first 8 digits>`, with `package.json`, the library built for the server's processor (x86-64-v3) and the
networks; neither is in this repository. The server refuses to start when a file is missing or its sha256 differs.

1. Put the folder on the volume, then set the line in `fly.toml` and deploy at 0 rooms.
2. Check that `/healthz` reports `advanced` as `native-<first 8 digits>`; `bot` stays the release's name.
3. The same line moves Advanced's rating (`ratings.ADVANCED_BOT_RATING`, 1100 with a package and 1059 without). A package of another
   strength needs its own number there. The ladder's `h_r56` stays at 1059.

Roll back by removing the line and deploying; the rating returns with it.

## Current production

**Release 56**: release 55 with the RT5 A unified model and the unified bury scorer (`ubv`, K=64). The unified
readout and belief packages become RT5 A's, `SHENGJI_PV_UNIFIED_BURY_VALUE='1'` is added, and every other
bot line is release 55's (`server/releases/r56.json`; `test_release56_candidate_changes_only_the_tested_model_pair_and_bury_scorer`).
Declaration stays on G3 A's value rule; neither the unified declare (`udv`) nor async deal declares ship. Jerry's
word, in session 2026-12-05: "Let's ship the new model as is without unified declare".

| field | value |
|---|---|
| deployed | 2026-12-05 13:01 EST (18:01Z) |
| Fly version | v200 (rollback: v199 for release 55) |
| image | `registry.fly.io/shengji:deployment-01M93NT8G3531GRDCYRAWJEHDK` |
| source | deploy tree `3889d644`: the release PR's merge `7158d2c5` (#2400), `web/` from main (= v199's `132b02b0`), and the roll-forward `fly.toml` (sha256 `b2770ba647ef59f98d7816c53b9e54628180412a4199c2035d1338d980ca6cad`); not main (Source, below) |
| evidence | the A+ubv confirmation (release 56 vs the prior release, as served); the Fly performance-1x timing; the pre-deploy smoke and wiring witness (below) |
| deploy record | `fly releases -a shengji --image`: v200 complete with the image above. `/healthz` after the deploy: ok, fast, rooms 0, `bot` the release-56 name below, value `f4f4127e…`, prior `0d17fd03…`, `budget_seconds "3"`, `bury_budget_seconds "3"`, `bury_arm hybrid`. Step 8 printed `True compiled 1885595c`. The image's `server/shengji` Python digest equals `7158d2c5`'s. Deploy working files: `~/shengji-archive/2026-12-05-r56-deploy/` |
| comparator | release 56 as served for new duels and screens from the deploy |

Served name:

```
pv-search-f4f4127e-prior-1fa201b2-w64-k8-div-rc-rcec-whl-whd-wht-bw-tb-ele-elt-elm-la-dtr-dtrx-vd-vdef-lgf-lgfx-lgfd2000-ed7-els1600-xf7-xfcompactlevel-rd983ae66-bury-hybrid-bwv-bbw-c66a3d463079-sc8-ushared87eed7e-uvalued87eed7e-ureplyd87eed7e-ufast-ubv
```

**Packages.** Put on the volume 2026-12-05 from `~/model-vault/rt5-r56/` and sha-checked in the machine; release
55's pair stays on the volume for the rollback. They are not yet `serving-packages` assets.

| package | path on the volume | sha256 |
|---|---|---|
| unified readout (RT5 A) | `/data/models/ut-rt5-a-d87eed7e.npz` | `d87eed7e92acc9b17ed1743a47ef282218bd10cd86e19f44c186a2e38ed8456f` |
| belief (RT5 A) | `/data/models/ut-rt5-a-belief-1885595c.npz` | `1885595cebbb370409bbec7484e8f2690b769b26b8e9041693e72267aa89fb41` |
| unified readout (release 55, kept for the rollback) | `/data/models/ut-rt4-e2951d35.npz` | `e2951d35eeabd167347c3b5608a8065dffb9bd304b51aa4759eabbba1ce05883` |
| belief (release 55, kept for the rollback) | `/data/models/ut-rt4-belief-35e225cf.npz` | `35e225cf3afd460d231a44192e60be8595a5d7fce81c860f0bfe3153506f66e3` |

**Evidence.** The A+ubv confirmation gained +0.04745 levels/round against served release 55 (95% CI [+0.03737,
+0.05727], 7,840 fresh paired deals, zero faults). The 100-deal Fly performance-1x reproduction passed all five
timing gates: declare p50/p90 1.009×/1.015× release 55, bury p99 1.159 s, play p90/p99 +0.009/−0.050 s.
[Confirmation](https://github.com/jerryyyu/shengji/pull/2179#issuecomment-7404586624) ·
[Fly timing](https://github.com/jerryyyu/shengji/issues/2202#issuecomment-7411177959) ·
[release PR review](https://github.com/jerryyyu/shengji/pull/2400#issuecomment-7412296354).
Strength on Fly and with human partners is not measured; two or more concurrent games on Fly are not timed.

**Pre-deploy gates (deploy tree, Mac mini, compiled engine, sha-verified local packages).**
- Wiring witness (`python -m shengji.releases wiring releases/r56.json`): rc 0; stage tables equal the release
  packet's `wiring-r56.json`. Bury on `ut-rt5-a-d87eed7e` (2,048 unified value rows) over belief `1885595c`;
  declare on G3 A `f4f4127e`; lead, follow and endgame on `d87eed7e`; no fallbacks.
- Server-path smoke (`smoke_release45_bury.py --fly-toml ../fly.toml --rounds 10 --full-round --expect-k 64`):
  validator PASS; 10 buries committed exactly once at K=64, 676 plays, all belief-drawn, 0 belief and 0 budget
  fallbacks, every play record's `unified` entry on `d87eed7e` with no off-slot record; one exact abandon in 160
  eligible decisions (the 1.6 s cap); one bury-belief fallback, on the first round's cold preparation (290 ms on
  a loaded host). M4 timings, not Fly's.
- Package-gate and identity tests (`SHENGJI_REQUIRE_PV_PACKAGE=1`, compiled; `test_encoder_round_compat`,
  `test_release_manifests`, `test_unified_serving`, `test_release55_fly_config`, `test_release53_fly_config`,
  `test_served_config`, `test_bury_fly_config`, `test_production_package_gate`): on the same server tree with
  release 55's `fly.toml`, 212 passed. With the roll-forward `fly.toml`, the 31 failures are each a test pinning
  `fly.toml` to release 55; the identity and release-56 manifest tests pass.

**Source.** `main` after `7158d2c5` carries served-path changes not reviewed for this release (#2408 async deal
declares in `api/server.py`, the unified declare work in `train/value_declare.py`, `train/unified_*`,
`ai/belief_numpy.py`, `train/pv_search_policy.py` and `rl/encode.py`), so release 56 deploys the release PR's
merge with only `web/` and `fly.toml` replaced. Between v199's server tree `6e0e6752` and `7158d2c5` the served
code differs in `ai/unified_numpy.py` (a zero-dimension guard), `train/bury_wide_value.py` (`WIDE_K_MAX` 128 → 256)
and `releases.py` (the witness), all reviewed on #2400.

**Main's `fly.toml` holds release 57 (next section), not the served release 56.** A full deploy from main ships
release 57 and every server change on main since the served tree. Web-only deploys take the served tree, so use
`deploy_web_only.sh --served-sha` with the served commit.

**Watch list.** Release 55's rows, plus: every first-room `unified` entry names package `d87eed7e`; every bury
`bot_timing` record shows the wide-value chooser at K=64 with bury-belief fallbacks 0 after the first; belief
fallbacks on `1885595c`.

**Release note: what a player will notice.** The bots play their cards and choose their buried cards with a
stronger model: head to head on the M5 Ultra it gained +0.047 levels per round [+0.037, +0.057] against release 55.
Pace and the table are unchanged.

## Release 57 (merged, not deployed)

**Release 57** is release 56 without the two packages no decision consults: JS-M1 (`js-m1-0d17fd03`, the seven
`SHENGJI_CWV_SHORTLIST_CKPT`, `SHENGJI_CWV_PRIOR_*` and `SHENGJI_CWV_BURY_*` lines) and FT1 (`p0-ft1-1fa201b2`,
`SHENGJI_PV_PRIOR_CKPT` and `_SHA256`). Every other bot line is release 56's (`server/releases/r57.json`;
`test_release57_is_release56_without_the_unconsulted_packages`). With no separate prior the bot's `predict` is G3 A's
own policy head (same encoder version), which ranks only a greedy-finish reply the unified readout does not cover;
no traced decision reaches it. Jerry approved the cleanup, and losing the release-28 rollback with it, in session
2026-12-20 ("C1 ok").

| field | value |
|---|---|
| decisions | observed replay parity with release 56: the release-56 decision replay holds row for row on both engines with the name mapped (`decision_replay.py`, `RENAMED`). Not proven on one path: an uncovered greedy-finish batch goes to `greedy_reply_ply`, whose non-forced reply calls `bot.predict`, now G3 A's head instead of FT1's; the trace saw no such call, so parity there is unproven |
| served name | loses `-prior-1fa201b2`; the bury digest moves `c66a3d463079` → `a6b2b21dc5d2` (the bury identity drops `prior_sha256`) |
| `/healthz` | `bot` the name below, `prior: null`, `pv_search` unchanged; `deploy_web_only.sh` accepts a null `prior` and still checks the bot |
| packages | none to upload. FT1 and JS-M1 stay on the volume while release 56 is the rollback target |
| app | the iOS payload bundles only what `fly.toml` names, so the next build drops both files (about 4.6 MB) |
| ladder | the `r56` house seat binds this name (`ladder/config.py`) and keeps its ratings, on the observed replay parity (same limit as above) |
| comparator | deploying release 57 moves the comparator to release 57 as served (observed replay parity with 56) |

Served name:

```
pv-search-f4f4127e-w64-k8-div-rc-rcec-whl-whd-wht-bw-tb-ele-elt-elm-la-dtr-dtrx-vd-vdef-lgf-lgfx-lgfd2000-ed7-els1600-xf7-xfcompactlevel-rd983ae66-bury-hybrid-bwv-bbw-a6b2b21dc5d2-sc8-ushared87eed7e-uvalued87eed7e-ureplyd87eed7e-ufast-ubv
```

Deploying it is Jerry's call, at 0 rooms; its rollback is the release-56 image with release 56's `fly.toml`.

## Rollback

### To release 55 (the rollback target)

Release 55 as served before release 56: Fly v199, image
`registry.fly.io/shengji:deployment-01M92KF1Q539V75RNSBVM8H353` (server tree `6e0e6752`, web `132b02b0`), with
`6e0e6752`'s `fly.toml` (sha256 `2c7f86d2a677789244e781ffdbf71434dca15f3880757b6edf65f21b15e10d05`, saved as
`~/shengji-archive/2026-12-05-r56-deploy/rollback.v199.fly.toml`). Only on Jerry's rollback decision and at 0 rooms:

```bash
rollback_dir=$(mktemp -d "$HOME/shengji-archive/r55-rollback.XXXXXX")
git show 6e0e6752:fly.toml > "$rollback_dir/fly.toml"
shasum -a 256 "$rollback_dir/fly.toml"   # must print 2c7f86d2…5e10d05
flyctl deploy --app shengji --ha=false --config "$rollback_dir/fly.toml" \
  --image registry.fly.io/shengji:deployment-01M92KF1Q539V75RNSBVM8H353
```

Release 55's pair (`ut-rt4-e2951d35.npz`, `ut-rt4-belief-35e225cf.npz`) stays on the volume. Afterward `/healthz`
must show the release-55 name (`-reac0a771-`, `-e191a6461fa8-`, `-usharee2951d35-`, no `-ubv`).

### Release 55's record

Release 55, served from v132 (2026-11-22) to v199 (2026-12-05): release 54 with the RT4 unified model. The unified readout package and the belief package become
RT4's, and every other `fly.toml` line is release 54's (`server/releases/r55.json`;
`test_release55_is_release54_with_the_rt4_pairs`, `test_release55_fly_config.py`). The registry derives the name
from the two pairs: the play digest (`r09a10415` → `reac0a771`), the bury digest (`3a676f3c01ea` → `e191a6461fa8`)
and the three unified tokens (`97c07be8` → `e2951d35`) move. Jerry's word: in session 2026-11-22, "Yup let's ship
the better model", conditional on the winner's confirmation against release 54 and the release gates. Release 54's
record is in `docs_archive/deploy-rollback-records-r45-r54.md`.

| field | value |
|---|---|
| deployed | 2026-11-22 21:08 EST |
| Fly version | v132 (rollback: v131 for release 54) |
| image | `registry.fly.io/shengji:deployment-01M832J41Z89AQ5ZHXDP5M9F2D` |
| source | the S159 tree `9e49366a` (release 54's served server) with #1731's `fly.toml`; not main's merge commit (Source, below) |
| evidence | S159 (read 2026-11-23), a fresh-seed confirmation against release 54 as served; the R4H and R4F DEV duels; the offline gates; the Fly timing gate; the pre-deploy smoke (below) |
| deploy record | `fly releases -a shengji --image`: v132 complete with the image above. `/healthz` after the deploy: ok, rooms 0, `bot` the release-55 name below, `budget_seconds "3"`, `bury_budget_seconds "3"`, value `f4f4127e…`, prior `0d17fd03…`. Deploy working files: `~/shengji-archive/2026-11-23-r55-deploy/` |
| comparator | release 55 as served for new duels and screens from the deploy[^cmp]; S159 and the RT3-FT screen keep release 54 |

Served name (byte for byte the RT4 name S159 duelled):

```
pv-search-f4f4127e-prior-1fa201b2-w64-k8-div-rc-rcec-whl-whd-wht-bw-tb-ele-elt-elm-la-dtr-dtrx-vd-vdef-lgf-lgfx-lgfd2000-ed7-els1600-xf7-xfcompactlevel-reac0a771-bury-hybrid-bwv-bbw-e191a6461fa8-sc8-usharee2951d35-uvaluee2951d35-ureplye2951d35-ufast
```

**The model.** RT4 is the 500k-round point of the UT-GEN2 scaling curve (RL_PLAN S150): warm-started from release
53's unified model (`97c07be8`), one joint pass over RT2's 39.76M-row mix plus every UT-GEN2 row of the 500k-round
cut, run on MPS to buffer 2365 and finished on CPU from that checkpoint, then the head polish (best epoch 8) on a
seeded sample of at most 50M rows. Offline gates against the served models: value −0.032 (PASS), reply recall +0.021
(PASS).

**Packages.** Two new `serving-packages` assets (uploaded 2026-11-23, re-downloaded and sha-checked), put on the
volume under these names; release 54's pair stays on the volume for the rollback.

| package | path on the volume | sha256 |
|---|---|---|
| unified readout (RT4) | `/data/models/ut-rt4-e2951d35.npz` | `e2951d35eeabd167347c3b5608a8065dffb9bd304b51aa4759eabbba1ce05883` |
| belief (RT4's trunk and belief head) | `/data/models/ut-rt4-belief-35e225cf.npz` | `35e225cf3afd460d231a44192e60be8595a5d7fce81c860f0bfe3153506f66e3` |
| unified readout (release 54, kept for the rollback) | `/data/models/ut-all-97c07be8.npz` | `97c07be8614ed5c42e47882ff2ad4e68ffb6f174d071f14469f1d0a96f5490af` |
| belief (release 54, kept for the rollback) | `/data/models/ut-all-belief-1b1fd2de.npz` | `1b1fd2deb43b109bd4577af6ffdb98977ad90525de8914c6cbae20e0d5ac77f4` |

Local copies: `~/model-vault/rt4-r55/`.

**Evidence.** Paired seat-swapped duels on the M5 Ultra, each judged alone:

- **S159** (confirmation, read 2026-11-23), RT4 against release 54 as served on 7,840 fresh deals (seeds [2664000000, 2664007840),
  served tree `9e49366a`): **+0.0612 [+0.0510, +0.0712]**, one-sided 95% lower bound +0.0527, 80% lower bound
  +0.0570 (bar: mean ≥ +0.005 and 95% lower bound > 0, met: STAGE2 PASS); reader VALID; duel-host latency ratio
  RT4 / release 54 1.012. Terminal `S159 DONE claude-s159-confirm 2026-11-23T01:08:50Z … stage2=PASS`; read sha
  `fd01adf3…`, gate sha `9555078d…`, seal sums `31d8b85c…`; lane `ultra:/Users/jeryyu/fleet/claude-s159-rt4/`
  ([#1525 issuecomment-7088914757](https://github.com/jerryyyu/shengji/issues/1525#issuecomment-7088914757)).
- **R4H** (DEV, the shared scaling block), RT4 against release 53's unified model on the plain readout with the 2 s
  bury, not a served release: +0.0689 [+0.0546, +0.0834] over 3,920 deals; on deals 0–999 +0.0585, one-sided 80%
  lower bound +0.047, CANDIDATE (archive `readouts/rt4/`).
- **R4F** (DEV), RT4 against FT-200k (RT3-FT), not a release: +0.0355 [+0.008, +0.064] over 1,000 deals, BEATS
  (archive `readouts/rt4/`).

No 3,920-deal screen against release 54 ran: RT4 went from the two DEV duels to the confirmation. The online
construction check on `9e49366a` built an Advanced room with this name
([#1525 issuecomment-7087872391](https://github.com/jerryyyu/shengji/issues/1525#issuecomment-7087872391)).
**Strength on Fly and with human partners is not measured.**

**Latency (Fly timing gate).** UT-fly-fast's method (`docs_archive/deploy-rollback-records-r45-r54.md`, Release 53 record, Latency) on the production machine
(performance-1x, 2 GB) at 0 rooms, one game (k = 1): release 54 as served (A) against the release tree with the RT4
pair (B), on identical states, 364 play decisions over 6 rounds. Mean decision ratio B/A **0.993** (CI 0.977–1.010),
p95 0.576 vs 0.567 s; 0 fallbacks on either side; projected server RSS 151 MB (452 MB on the conservative
projection) against the 1,536 MB bar. Bar mean ratio ≤ 1.10, B fallbacks ≤ A's, RSS ≤ 1,536 MB and validity: PASS.
Archive `~/shengji-archive/2026-11-23-r55-fly-timing/`. Two or more concurrent games on Fly are not measured.

**Pre-deploy smoke (release tree, Mac mini, compiled engine).** `smoke_release45_bury.py --fly-toml ../fly.toml
--rounds 10 --full-round` with the sha-verified local packages: validator PASS; 672 plays, all belief-drawn, 0 belief
and 0 budget fallbacks; every play record's `unified` entry names package `e2951d35` (672 of 672); 10 buries on
belief worlds, 0 bury-belief fallbacks. M4 timings, not Fly's. Archive `~/shengji-archive/2026-11-23-r55-smoke/`.

**Source.** `main` after `9e49366a` (the S159 tree) adds #1707 (vp2, off by default, decision-identical when off:
`test_flag_off_release54_decides_as_main`) and the device-accounts server parts #1714 and #1719, behind
`SHENGJI_DEVICE_ACCOUNTS` (off), whose accounts migration to schema v10 runs at boot whatever the switch. Release 55
deploys the S159 tree with #1731's `fly.toml`, so it does not carry that migration.

**Watch list.** Release 53's rows (`docs_archive/deploy-rollback-records-r45-r54.md`, Release 53 record, Watch list) and release 54's bury seconds against the
3 s budget; every first-room `unified` entry names package `e2951d35` with `shared` 1 and `missed`, `value_left` and
`reply_left` 0; belief fallbacks on `35e225cf`.

**Release note: what a player will notice.** The bots play their cards with a stronger model: head to head on the
M5 Ultra it gained +0.0612 levels per round [+0.0510, +0.0712] against release 54. Pace and the table are unchanged.


### To release 54

Release 54 as served before release 55: Fly v131, image
`registry.fly.io/shengji:deployment-01M81SQ0G1ZH3EAFWFRQA305R0`, with release 54's `fly.toml` from main `26b14c91` (sha256
`d25d6775b70878445fda6bf0d7be10d3c418768cb403d7b7f39d2bd4ad9320ce`, the file S159 pinned). Release 55's `fly.toml`
comment gives the config-only rollback: the four release-54 lines (the unified and belief paths and hashes) and the
release-54 name. For the image and configuration as served, only on Jerry's rollback decision and at 0 rooms:

```bash
rollback_dir=$(mktemp -d "$HOME/shengji-archive/r54-rollback.XXXXXX")
git show 26b14c91:fly.toml > "$rollback_dir/fly.toml"
shasum -a 256 "$rollback_dir/fly.toml"   # must print d25d6775…4ad9320ce
flyctl deploy --app shengji --ha=false --config "$rollback_dir/fly.toml" \
  --image registry.fly.io/shengji:deployment-01M81SQ0G1ZH3EAFWFRQA305R0
```

Release 54's pair (`ut-all-97c07be8.npz`, `ut-all-belief-1b1fd2de.npz`) stays on the volume. Afterward `/healthz`
must show the release-54 name (play digest `r09a10415`, bury suffix `3a676f3c01ea`, `-ushare97c07be8`).

Release records 45-54 (packages, evidence, latency, smoke, watch lists) and the rollbacks to each:
[docs_archive/deploy-rollback-records-r45-r54.md](docs_archive/deploy-rollback-records-r45-r54.md).

## Release checklist

The gate every release passes (called "serving qualification" in `AI_POLICIES.md`); it held for releases 29–38
and 42–48. Release 49 completed the pre-deploy and deploy gates; its first-live-room checks (steps 9 and 10) are pending.
Commands below are release 50's; substitute the new release's package names and receipt. Release 51 changes one
`fly.toml` value and no package: step 2's upload is skipped (its in-machine sha check still holds), its smoke
receipt is `smoke51.jsonl`, and its records carry no `lcc` statuses. Release 52 adds five `fly.toml` lines and no
package: step 2's upload is skipped, its smoke receipt is `smoke52.jsonl`, step 1 adds
`test_release52_fly_config.py`, and in step 3 an exact-lead abandon with reason `soft_budget` at the 1.6 s cap is
the designed stop (it plays the searched lead), not a failure; any other abandon reason fails the smoke.

Release 53 adds two packages and five `fly.toml` lines; its commands, in step order:

- Step 1 adds `test_release53_fly_config.py`, the release-53 wiring witness in `test_release_manifests.py` and
  the screened-pair cases of `test_unified_serving.py`, all on the two new `serving-packages` assets (the
  package-gate fetch steps). Upload the assets before that CI run:
  `gh release upload serving-packages -R jerryyyu/shengji <dir>/ut-all-97c07be8.npz <dir>/ut-all-belief-1b1fd2de.npz`,
  where `<dir>` holds `~/model-vault/unified-winner/base.npz` and `base-belief.npz` copied under those names and
  `shasum -a 256` matches `docs_archive/deploy-rollback-records-r45-r54.md`, Release 53 record, Packages; then
  `gh release view serving-packages -R jerryyyu/shengji --json assets -q '.assets[] | "\(.name) \(.digest)"'`
  must list both with those sha256s.
- Step 2 puts both files on the volume:
  `put <dir>/ut-all-97c07be8.npz /data/models/ut-all-97c07be8.npz` and
  `put <dir>/ut-all-belief-1b1fd2de.npz /data/models/ut-all-belief-1b1fd2de.npz` in `fly ssh sftp shell -a shengji`,
  then `fly ssh console -a shengji -C "sha256sum /data/models/ut-all-97c07be8.npz /data/models/ut-all-belief-1b1fd2de.npz /data/models/b1a-028131a0.npz"`
  must print the three hashes (B1a stays for the rollback).
- Step 3 maps the two new volume paths with `--map` beside G3 A, FT1 and JS-M1 (no B1a map) and writes
  `smoke53.jsonl`; besides step 3's bar, every play record's `unified` entry must show `shared` 1, `missed` 0,
  `value_left` 0 and `reply_left` 0.
- Step 6 deploys from main's merge commit of the release PR, from a clean worktree at that commit (the unified
  serving code is on main only). Prepare the release-52 rollback pair first (`docs_archive/deploy-rollback-records-r45-r54.md`, To release 52).
- Step 7: `bot` is the release-53 name; value `f4f4127e…` and prior `0d17fd03…` as before.
- Step 8 reads the new belief package: replace the path and sha with `/data/models/ut-all-belief-1b1fd2de.npz`
  and `1b1fd2deb43b109bd4577af6ffdb98977ad90525de8914c6cbae20e0d5ac77f4`; it must print `True compiled 1b1fd2de`.
- Step 9 adds the unified slots' line (Watch list).

Release 54 changes one `fly.toml` value and the name, and no package: step 2's upload is skipped, step 1 runs
`test_release_manifests.py` with `r54.json` (release 53 with exactly the budget and name lines changed), and in step 7
`bury_budget_seconds` is `"3"`.

Release 55 changes four `fly.toml` lines and the name, and adds two packages (Rollback, Release 55's record):

- Step 1 adds `test_release55_fly_config.py` and release 55's manifest and wiring witness in
  `test_release_manifests.py`, on the two new `serving-packages` assets (fetched as
  `SHENGJI_PV_RT4_UNIFIED_PACKAGE_PATH` and `SHENGJI_PV_RT4_BELIEF_PACKAGE_PATH`).
- Step 2 puts both files on the volume:
  `put ~/model-vault/rt4-r55/ut-rt4-e2951d35.npz /data/models/ut-rt4-e2951d35.npz` and
  `put ~/model-vault/rt4-r55/ut-rt4-belief-35e225cf.npz /data/models/ut-rt4-belief-35e225cf.npz` in
  `fly ssh sftp shell -a shengji`, then
  `fly ssh console -a shengji -C "sha256sum /data/models/ut-rt4-e2951d35.npz /data/models/ut-rt4-belief-35e225cf.npz /data/models/ut-all-97c07be8.npz /data/models/ut-all-belief-1b1fd2de.npz"`
  must print the four hashes (release 54's pair stays for the rollback).
- Step 3 maps the two RT4 volume paths with `--map` beside G3 A, FT1 and JS-M1 and writes `smoke55.jsonl`; every
  play record's `unified` entry must name package `e2951d35` with `shared` 1, `missed` 0, `value_left` 0 and
  `reply_left` 0.
- Step 7: `bot` is the release-55 name; value `f4f4127e…`, prior `0d17fd03…`, `bury_budget_seconds "3"`.
- Step 8 reads `/data/models/ut-rt4-belief-35e225cf.npz` with
  `35e225cf3afd460d231a44192e60be8595a5d7fce81c860f0bfe3153506f66e3`; it must print `True compiled 35e225cf`.

**Before the deploy**

1. **Review and CI.** A non-author PASS on the release PR at its exact head, and all CI checks green. The
   package-gate step fetches the pinned packages from the `serving-packages` release, sha256-verifies them, and
   runs `server/tests/test_release_manifests.py`: `fly.toml` against the served release's manifest, the served
   name checked against its recipe, the served bot built through the server path on the pinned packages (one lead
   committed with no fallback), the rollback release's bot, and both releases' wiring witnesses. A release PR
   moves that module's served and rollback numbers forward.
2. **Package upload, before the `fly.toml` switch.** The policy registers at server import and refuses a missing
   or mismatched package, so a deploy without it does not boot the served bot. The running machine does not read
   the new file. Release 50 uploads three packages, each an asset of the `serving-packages` release:

   | file | sha256 |
   |---|---|
   | `g3a-e04-f4f4127e.npz` | `f4f4127ec0c8821b4aa07f7d651a4258c696f97a874707da2c78ad26c0c9b9fd` |
   | `p0-ft1-1fa201b2.npz` | `1fa201b288e78b3072979f55030aae44711ee214b50a14e155d0bbe11b6bb1bf` |
   | `b1a-028131a0.npz` | `028131a03de0c69b5164cdd0f65369950340f58fe226f75d6d877aeda2ca8fc8` |

   1. Verify each local copy with `shasum -a 256 g3a-e04-f4f4127e.npz p0-ft1-1fa201b2.npz b1a-028131a0.npz` against
      the table (or fetch them from the release assets of the same names, e.g.
      `gh release download serving-packages -R jerryyyu/shengji -p 'g3a-e04-f4f4127e.npz' -p 'p0-ft1-1fa201b2.npz' -p 'b1a-028131a0.npz'`).
   2. Upload: `fly ssh sftp shell -a shengji`, then
      `put <local>/g3a-e04-f4f4127e.npz /data/models/g3a-e04-f4f4127e.npz`,
      `put <local>/p0-ft1-1fa201b2.npz /data/models/p0-ft1-1fa201b2.npz` and
      `put <local>/b1a-028131a0.npz /data/models/b1a-028131a0.npz`.
   3. Verify in the machine:
      `fly ssh console -a shengji -C "sha256sum /data/models/g3a-e04-f4f4127e.npz /data/models/p0-ft1-1fa201b2.npz /data/models/b1a-028131a0.npz"`
      must print the three hashes of the table.
   Keep the previous release's packages on the volume (`smv3out-491ee4bf.npz`, `s58-e6-42444515.npz`); its rollback
   reads them.
3. **Merged-tree full-round smoke**, against the sha-verified packages, from `server/`:
   ```
   SHENGJI_FAST=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1 python scripts/smoke_release45_bury.py --fly-toml ../fly.toml --map /data/models/g3a-e04-f4f4127e.npz=<local> --map /data/models/p0-ft1-1fa201b2.npz=<local> --map /data/models/b1a-028131a0.npz=<local> --rounds 10 --full-round --receipt smoke50.jsonl
   ```
   Pass: validator PASS; the receipt's `bot.files` lists each package at its sha; the first-room reader (step 9)
   over `smoke50.jsonl.logs/*.jsonl` shows belief fallbacks 0, exact-eligible decisions > 0, abandons 0,
   fallbacks 0, with p95 and max recorded; `lcc` statuses with `applied` > 0 and `sc8` applied > 0 (both rules
   ran; release 51: `sc8` applied > 0 and no `lcc` status); for release 50 also every bury on belief worlds with `bury_belief_fallbacks` 0. The smoke must take the server path: release 25 passed the
   decision-identity gate yet stalled every live bot turn[^smoke].
4. **Evidence.** For a strength change, the served-bot screen against the current production release, read out
   (the ladder table in `AI_POLICIES.md`), plus any confirmation and latency packet the change requires.
5. **Jerry's word, in session.**

**Deploy**

6. From a clean worktree at the merge commit, when the room count is 0 (or on Jerry's word to drop idle rooms):
   `fly deploy --ha=false`. Release 52 deployed from the release PR's reviewed head instead: its base was release
   51's `1490b72b`, so main's merge commit would also have carried main's later, unscreened bot-path commits.
   Releases 53 and 54 deployed from main's merge commits (`docs_archive/deploy-rollback-records-r45-r54.md`, Release 53 record, Source).

Web-only deploys: `server/scripts/deploy_web_only.sh`.

**After the deploy**

7. **`/healthz`.** `bot` is the new served name, `fast: true`, `pv_search.sha256` `f4f4127e…`, `prior`
   as the release binds it (`null` from release 57; a bound card-play prior shows in the name), `budget_seconds "3"`, `bury_arm hybrid`, `bury_budget_seconds "2"`, and `latency_switches`
   `{"single_candidate_fast": false}`. `/healthz` does not report the belief package; the bot registering at all
   shows its sha matched.
8. **In-machine compiled/belief check** (read-only, same image and interpreter as the server):
   ```
   fly ssh console -a shengji -C "sh -c 'cd /app/server && SHENGJI_FAST=1 .venv/bin/python -c \"import sys; from shengji.ai.endgame_compact import HAVE_FAST, default_backend; from shengji.ai.belief_numpy import load_belief_numpy; m = load_belief_numpy(sys.argv[1], sys.argv[2]); print(HAVE_FAST, default_backend(), m.package_sha256[:8])\" /data/models/b1a-028131a0.npz 028131a03de0c69b5164cdd0f65369950340f58fe226f75d6d877aeda2ca8fc8'"
   ```
   Must print `True compiled 028131a0`. `False python` means `_endgame_fast` did not ship or does not import:
   roll back (the latency gate did not qualify the pure twin).
9. **First-room reader.** Fetch the log cache with `server/scripts/fetch_fly_logs.sh`, then read
   `logs/<CODE>.jsonl` once (read-only), over its `play` events that carry a `decision`:
   ```
   python3 - logs/<CODE>.jsonl <<'EOF'
   import collections, json, sys
   rows = [json.loads(l) for p in sys.argv[1:] for l in open(p) if l.strip()]
   d = [r["decision"] for r in rows if r.get("e") == "play" and r.get("decision")]
   bw = [x for x in d if "belief_fallback" in x]
   bfb = [x for x in bw if x.get("belief_fallback_any", 0) or x["belief_fallback"]]
   leads = [x for x in d if x.get("exact_lead_status", "ineligible") != "ineligible"]
   follows = [x for x in d if x.get("exact_follow_attempted")]
   ab = [x for x in leads if x["exact_lead_status"] in ("abandoned", "skipped_budget")] + \
        [x for x in follows if x.get("exact_follow_abandoned")]
   fb = [x for x in d if x.get("schema") == "pv-search-fallback-v1" or not x.get("work_complete", True)]
   q = lambda xs, p: sorted(xs)[min(len(xs) - 1, int(round(p * (len(xs) - 1))))] if xs else None
   secs = [x["seconds"] for x in d if "seconds" in x]
   endg = [x["seconds"] for x in leads + follows if "seconds" in x]
   bms = [x["belief_ms"] for x in bw if "belief_ms" in x]
   print(f"plays {len(d)} belief-drawn {len(bw)} belief fallbacks {len(bfb)} {sorted({x['belief_error'] for x in bfb if x.get('belief_error')})}")
   coverage = sum("belief_fallback_any" in x for x in bw)
   print(f"belief all-draw coverage {coverage}/{len(bw)}; legacy base-only {len(bw) - coverage}")
   # Count worlds across all draws separately from belief preparation errors.
   for field in ("history_unchecked_worlds_all_draws", "history_fill_worlds_all_draws"):
       counts = [x[field] for x in d if type(x.get(field)) is int and x[field] >= 0]
       total = sum(counts) if counts else "unknown"
       print(f"{field} {total} across {len(counts)}/{len(d)} plays")
   print(f"exact-eligible leads {len(leads)} follows {len(follows)} abandons {len(ab)} fallbacks {len(fb)}")
   print(f"decision s all p50 {q(secs,.5)} p95 {q(secs,.95)} max {max(secs) if secs else None}; endgame p50 {q(endg,.5)} p95 {q(endg,.95)} max {max(endg) if endg else None}; belief_ms p50 {q(bms,.5)} p95 {q(bms,.95)}")
   # release 49: the lead confirmation (lcc32) and the singleton challenger (sc8)
   lcc = [x for x in d if "lead_confirm_status" in x]
   st = collections.Counter(x["lead_confirm_status"] for x in lcc)
   why = collections.Counter(x.get("lead_confirm_abandon_reason") for x in lcc if x["lead_confirm_status"] == "abandoned")
   sc = [x for x in d if "singleton_challenger_applied" in x]
   lead_s = [x["seconds"] for x in lcc if "seconds" in x]
   rest_s = [x["seconds"] for x in d if "lead_confirm_status" not in x and "seconds" in x]
   print(f"lcc leads {len(lcc)} {dict(st)} abandon reasons {dict(why)}; sc8 probed {sum('singleton_probe_margin' in x for x in sc)} applied {sum(bool(x['singleton_challenger_applied']) for x in sc)}")
   print(f"lead s p50 {q(lead_s,.5)} p95 {q(lead_s,.95)} max {max(lead_s) if lead_s else None}; other s p50 {q(rest_s,.5)} p95 {q(rest_s,.95)} max {max(rest_s) if rest_s else None}; at >= 3 s {sum(s >= 3 for s in secs)}")
   # release 50: the bury's belief worlds (bbw), from the bury bot_timing events
   bt = [r for r in rows if r.get("e") == "bot_timing" and r.get("phase") == "bury"]
   print(f"buries {len(bt)} bbw {sum('bury_belief_fallbacks' in r for r in bt)} bury-belief fallbacks {sum(r.get('bury_belief_fallbacks') or 0 for r in bt)} bury fallbacks {sum(r.get('bury_search_status') == 'fallback' for r in bt)}")
   # release 53: the unified slots, one entry per play record
   u = [x.get("unified") for x in d]
   off = [x for x in u if not x or x.get("shared") != 1 or x.get("missed") or x.get("value_left") or x.get("reply_left")]
   print(f"unified records {sum(1 for x in u if x)}/{len(d)} off-slot {len(off)} packages {sorted({x['package'] for x in u if x})}")
   EOF
   ```
   Belief fallbacks count decisions with any failed draw, including lead-confirmation and adaptive draws,
   once per decision. Legacy records without `belief_fallback_any` expose only the base draw; zero
   fallbacks in those records cannot establish that later draws succeeded.
   Record the lines under "Current production" with the room code. Server-side wall per decision is in the
   `bot_timing` events with `phase == "play"` (`compute_seconds`; `pacing_seconds` is the 0.7 s floor, not
   search); `model_search` events give queue/run stages; `declare_decision` records show `gate`.

   | rollback trigger | threshold |
   |---|---|
   | budget fallback | any `pv-search-fallback-v1` record |
   | belief fallbacks | above 1% of belief-drawn decisions |
   | exact abandons | above 2% of eligible decisions |
   | decision p95, other than `lcc` leads | above 1.5 s (release 48 and earlier: every decision) |
   | decision p95, `lcc` leads (releases 49–50) | above 2.5 s |
   | `lcc` abandons with a reason other than `leaf_deadline` (releases 49–50) | any (examine each) |
| any `lead_confirm_status` record (release 51) | any (the stage is off; examine) |
   | bury-belief fallbacks (release 50) | any (examine each; the bury then used the split sampler's worlds) |
   | unified slots off (release 53): a play record without the `unified` entry, or with `shared` ≠ 1, `missed`, `value_left` or `reply_left` > 0 | any (examine each) |
   | decisions at the 3 s budget | two or more in the first room (examine any one) |
   | bury budget fallbacks | `cwv-bury-fallback-v1` above a few percent |

   Release 49 splits the old whole-decision p95 trigger (above 1.5 s) because `lcc32` spends up to its 2 s
   finish deadline on early leads by design: in the production machine, unthrottled, lcc32's leads ran p50 1.97 /
   p95 2.01 / max 2.02 s and every decision p95 2.01 s, against release 48's 0.75 s (s71fly), so the old trigger
   would fire on a healthy room. Follows are unchanged by release 49 (duel-host ratio 0.97–1.00), so the 1.5 s
   threshold stays for them. 2.5 s for `lcc` leads is the measured 2.02 s maximum plus 0.5 s, below the 3 s
   budget; the stage itself stops at 80% of it (2.4 s) and, past 2 s, any greedy-finished leaf it needs cuts the
   stage. A `leaf_deadline` abandon is that designed cut and plays the base lead; any other reason is a defect. On a
   throttled machine both release 48 and release 49 run near the 3 s budget (s71fly), so the budget-fallback and
   3 s rows, unchanged, are the throttle's triggers for both.

   One belief fallback on the first decision after a boot (a cold preparation over 0.25 s) is recorded, not a
   trigger by itself.
10. **Room-log write check.** The first real game must create `/data/logs/<CODE>.jsonl` at its `round_start`
    (read-only: `fly ssh console -a shengji -C "ls -lt /data/logs" | head -3`) and move the `/healthz` `activity`
    counters: `rooms_created`, `games_started`, `rounds_recorded` and `records_written` all at least 1,
    `record_write_failures` 0, `last_record_write` at the game's time[^activity].
11. **Records.** Add the row to the Releases table and rewrite "Current production" and "Rollback".

**Completion criterion:** `/healthz` reports the expected `bot`, `pv_search.sha256` and `prior`, and the first
live room completes a game with no rollback trigger.

The older generic smoke is `server/scripts/cwv_serving_smoke.py`.

### Layout and menus: the iOS Simulator smoke

Before a web or app release that touches layout, the header or any pop-up, run
`node web/scripts/ios_sim_smoke.mjs` on a Mac with Xcode (no signing team; it builds nothing, so run
`npm run build` in `web/` first). It serves `web/dist` with a scripted table and watch feed, opens it in the
`shengji-smoke` iPhone simulator's Mobile Safari, visits Play, Collection, Me, the watch screen and a table
against bots, opens each ⋯ menu, and screenshots every state into `web/e2e/out/ios-sim/`. It exits 1 and
prints `INVISIBLE` for a menu whose screen region did not change when it opened, the paint failure Chromium and
Playwright's WebKit do not show. It passes only when each orientation asked for was the page's own and both ⋯
menus were judged drawn in it. `simctl` cannot turn a simulator, so landscape (`--orient left,right`) needs a
turning command in `SIM_ROTATE`; asked for without one, nothing runs and it exits 2. The default portrait run
draws the table turned in the same phone layout and header.

## Releases

Every deploy was `fly deploy --ha=false` on machine `48e7e35a9597e8`. Full per-release notes (served names,
evidence, smoke numbers, what else shipped from main): [docs_archive/deploy-through-2026-10-16.md](docs_archive/deploy-through-2026-10-16.md)
for releases 39–46, [docs_archive/deploy-releases-28-38.md](docs_archive/deploy-releases-28-38.md) for 28–38.

| release | deployed (ET) | what changed | bot or package | PR | image (Fly) |
|---:|---|---|---|---|---|
| 56 | 2026-12-05 13:01 EST | the RT5 A unified model with the unified bury scorer (`ubv`, K=64) in release 55's slots, declaration unchanged (no `udv`, no async declares); A+ubv vs release 55 as served +0.04745 [+0.03737, +0.05727] (7,840 fresh deals); Fly performance-1x timing PASS | new unified `d87eed7e…`, belief `1885595c…` | #2400 | v200, `deployment-01M93NT8G3531GRDCYRAWJEHDK`, tree `7158d2c5` + web `132b02b0` + r56 `fly.toml` |
| 55 | 2026-11-22 21:08 EST | the RT4 unified model (the 500k-round UT-GEN2 point, warm from release 53's) in release 54's four unified slots, every other line release 54's; S159 vs release 54 as served on the M5 Ultra +0.0612 [+0.0510, +0.0712] (7,840 fresh deals, one-sided 95% lower bound +0.0527); Fly timing 0.993× release 54, one game | new unified `e2951d35…`, belief `35e225cf…` | #1731 | v132, `deployment-01M832J41Z89AQ5ZHXDP5M9F2D`, tree `9e49366a` + #1731's `fly.toml` |
| 54 | 2026-11-19 18:14 EST | release 53 with the bury budget at 3 s (bury digest `1b1a47f5dd8b` → `3a676f3c01ea`); no strength measurement (#1605: 0 of 240 Mac buries reached 2 s); shipped with #1599 (ranked continue, accounts schema v9) and #1607 (leaner fast readout, decision-identical) | flag | #1605 | v118, `deployment-01M7V1C3XTFQR123SFKPJX02XM`, main `7c0fc4da` |
| 53 | 2026-11-19 11:52 EST | the all-data unified model on release 52: one trunk forward for the belief proposal and root prior (`ushare`), the readout for own-trick leaf values (`uvalue`) and greedy-finish replies (`ureply`), fast path on (`ufast`); duels vs release 52 on the M5 Ultra: UT-alldata-screen +0.0573 [+0.0422, +0.0728], UT-alldata-confirm +0.0521 [+0.0410, +0.0633] (7,840 fresh deals); Fly: UT-fly-fast 0.992× release 52, one game | new unified `97c07be8…`, belief `1b1fd2de…` | #1596 (+ #1598) | v117, `deployment-01M7TBGQMBT3DMWE58QDXEMRS7`, main `31163ba8` |
| 52 | 2026-11-09 17:25 EST | combo51 on release 51: exact lead keeps the baseline on ties (`elt`), minimax first trick (`elm`), 1.6 s cap (`els1600`), history-legal throws in the play worlds (`wht`), event-complete refusals (`rcec`); duels vs release 51 on the M5 Ultra: combo51 +0.0418 [+0.0332, +0.0506] SCREEN_PASS, combo51C +0.0438 [+0.0381, +0.0497] CONFIRMED (7,840 fresh deals); Fly: single-game timing only, strength not measured | flags | #1347 | v64, `deployment-01M716JX8M23QWSN0RTM7T20HR`, head `99338c7e` |
| 51 | 2026-11-06 (Fly v61) | release 50 with the held-out lead confirmation off (`SHENGJI_PV_LEAD_CONFIRM = '0'`); lccC (off − on) −0.0133 [−0.0232, −0.0033] on cloud, loo +0.0079 [−0.0069, +0.0221]; S91: CPU per play ×0.55 on Fly | flag | #1312 | `deployment-01M6QW43KBFT3ZDDZWM298WPM3` (v61) |
| 50 | 2026-11-04 15:24 EST | the cbaC stack: G3 Stage A value + FT1 card-play prior + B1a belief + belief bury worlds (`bbw`) on release 49; evidence [cbaC](https://github.com/jerryyyu/shengji/pull/1171#issuecomment-6629156672) (audit [6629239690](https://github.com/jerryyyu/shengji/pull/1171#issuecomment-6629239690)), [cbaf](https://github.com/jerryyyu/shengji/pull/1171#issuecomment-6637319197), rtF; latency: the R50 speed profile, Fly timing pending | new value `f4f4127e…`, prior `1fa201b2…`, belief `028131a0…` | #1260 | v57, `deployment-01M6M3PX2A43CPZ65RBQPRY8AB` |
| 49 | 2026-11-01 01:39 EST | board combo3 arm Y: singleton challenger (`sc8`) + held-out lead confirmation (`lcc32`) on release 48; evidence [combo3y](https://github.com/jerryyyu/shengji/issues/1075#issuecomment-6475680068), [combo3yc](https://github.com/jerryyyu/shengji/issues/1075#issuecomment-6479431994), latency s71fly + v107sc8lat | flags | #1194 | `deployment-01M6AX9WCDG3YMGWZPDE9PSM12` (v56), main `d2a6346a` |
| 48 | 2026-10-24 10:18 | S58 belief package + `dtrx` + guarded greedy finish (`lgf lgfx lgfd2000`) + latency switches; evidence [r48cloud](https://github.com/jerryyyu/shengji/issues/1075#issuecomment-6383298163), [r48confirm](https://github.com/jerryyyu/shengji/issues/1075#issuecomment-6384251320), [v105lat](https://github.com/jerryyyu/shengji/issues/1075#issuecomment-6384912469) | new belief package `42444515…` | #1147 | `deployment-01M5Q4ACYEJ901SQB3BNMPC55A` (v47), main `f14ace15` |
| 46 | 2026-10-16 14:49 | v92 combo: belief worlds, exact endgame at 7, `vdef` | new belief package `763b5e05…` | #1072 | `deployment-01M530R14ARM0669QNJBW2RGTG` (v46), main `ab6fd1b2` |
| 45 | 2026-10-13 05:27 | wide value-only bury (`bwv`, K 64) | flag | #983 | `deployment-01M4T9AVEVK51WP2GG8J34NRC9` (v45), main `1ca97051` |
| 44 | 2026-10-11 17:05 | value-guided trump declaration (`vd`) | flag | #963 | `deployment-01M4PC7724HSXC27PCEEREZWY4` (v44), main `8ac9543e` |
| 43 | 2026-10-09 15:46 | doomed-throw re-select replaces the swap (`dtr`); correctness fix | flag | #953 | `deployment-01M4H37RYNM42YHH6ZPEC6GKCK` (v43), main `6b385b55` |
| 42 | 2026-10-06 19:08 | doomed-throw swap (`dts`); backend from main again | flag | #918 | `deployment-01M49QGK2ZP18P143S8BXVW28X` (v42), main `e3aa1724` |
| 41 | 2026-10-05 21:40 | web performance; frontend overlay[^overlay] | none | #845 | digest `sha256:4d1e796f7f2dd2c2ff337c05b09b2ebdf672c43ecf7232d2f5954b796c7b52ee` (v41) |
| 40 | 2026-10-05 11:34 | mobile landscape layout; frontend overlay | none | #829 | digest `sha256:2b24572af11b7098c32f4033956f5dde4ce39eeb6e2f95bba0b7f25d24fb6736` |
| 39 | 2026-10-05 01:47 | mobile UI, touch, accessibility; frontend overlay | none | #778 | `deployment-01M459KDH29EQFN9SDRH7P4GQ2` |
| 38 | 2026-10-03 09:41 | four search rules (`div rc tb la`) | flags | #698 | `deployment-01M40ZWSAHNX4782CGKJ615YF7` |
| 37 | 2026-10-01 01:1x | phone top bar one strip | none | #671 | `deployment-01M3TXZ85YHJM108TBPWKN8BB2` |
| 36 | 2026-09-30 11:53 | gen-5 SMV3 outcome head | play package `491ee4bf…` | #666 | `deployment-01M3SG9NVC1AC3PNPEH5Y34N0D` |
| 35 | 2026-09-28 01:49 | phone overflow menu, points bar | none | #653 | `deployment-01M3K8WQX7EXB3CYDMNGJ8MQHN` |
| 34 | 2026-09-27 20:22 | quieter phone table | none | #652 | `deployment-01M3JP62AR34FH5929FQC9GK7P` |
| 33 | 2026-09-26 11:50 | starting level in the room screen | none | #646 | `deployment-01M3F6FPRBXCK5Q4BDA0CET5A8` |
| 32 | 2026-09-26 10:2x | play on past Ace[^ace] | none | #644 | `deployment-01M3F1Q968BKYT8CD9GGE7XYMX` |
| 31 | 2026-09-25 12:51 | `create_room` accepts `start_level` | none | #638 | `deployment-01M3CQK3KMH55NDZRED6PDJ6XW` |
| 30 | 2026-09-22 09:13 | hybrid-bury duplicate fix | none | #607 | `deployment-01M34KWRW4XWJWC6DCCYENFXTF` |
| 29 | 2026-09-22 00:29 | `pv-search` W64/K8, soft head | package `ccade130…` | #588 | `deployment-01M33NZERJS18A0G2NNG7S5FJ8` |
| 28 | 2026-09-16 00:5x | JS-M1 joint net in the MC shortlist | package `0d17fd03…` | #425 / #435 | `deployment-01M2M90VYR34R7CWKTTEA4C57V` |
| 22–27 | — | W32 and shortlist era | see archive | — | [w32-fly-serving-through-2026-09-22.md](docs_archive/w32-fly-serving-through-2026-09-22.md)[^r22] |

## Infrastructure

### Ground rules (any host)

The server is a **single stateful process**: rooms and games live in memory, and clients hold WebSockets to it.

| rule | why |
|---|---|
| exactly one instance: no replicas, autoscaling or serverless | two instances would each hold half the rooms |
| deploy when quiet (0 rooms) | a restart drops games ("That game has ended.") |
| with the ladder on, pause it first (`POST /api/ladder/admin/pause`, Bearer `SHENGJI_LADDER_ADMIN_TOKEN`) | require a successful response with `paused=true` and zero running tables. The pause survives restart. Only an authorized `POST /api/ladder/admin/resume` reopens matchmaking and restores active games from their logs with fresh deadlines. Preserve any prior operator hold |
| ban a remote ladder bot only on Jerry’s explicit instruction in session, after verifying the bot ID | Send `POST /api/ladder/admin/bots/{bot_id}/ban` with Bearer `SHENGJI_LADDER_ADMIN_TOKEN` and JSON such as `{"reason":"collusion"}`. Allowed codes are `collusion`, `feeding`, `farming`, `automation` and `abuse`. A ban removes the bot from the queue, stops its tables, revokes its keys, voids its games for all seats and triggers a rating refit. There is no unban. The API cannot reverse the voids, key revocation or refit. Check `banned=true` and record the bot ID, reason code, authorizer, UTC time and `voided` count on #2650. A repeat returns the original count. Verify the public bot page returns 404 and check `GET /api/ladder/leaderboard`. For a refused ban, check credentials (401), reason (400) or remote bot ID (404). |
| take our own test bot off the ladder board, or put it back | Send `POST /api/ladder/admin/bots/{bot_id}/hidden` with the same Bearer token and `{"hidden": true}` or `{"hidden": false}`. It is not a ban: the bot can play, and its page, replays and effect on other ratings stay. |
| the ladder's house seats are the Fly secret `SHENGJI_LADDER_HOUSE` (comma-separated policies; a table under the model cap seats only its models unless a bot there still needs partners, and past the cap only the listed policies without a model are seated, or Random when there is none) | production is `heuristic,r56`, with `SHENGJI_LADDER_MAX_MODEL_TABLES` = 2: Random sits in no new game, and a table past the cap gets Heuristic. `heuristic` is `SmartBot`: no model, outside `SHENGJI_LADDER_MAX_MODEL_TABLES`. Change the list only on Jerry's word and with the ladder paused, then check `house` in `GET /api/ladder/info` |
| House R56's replays of rated rounds are the Fly secret `SHENGJI_LADDER_REPLAYS` (`1` is on; unset is off) | On, each rated round is dealt again to four House R56 seats in the house bots' own process, only while no game or room wants that bot and for at most half the time while people have a room open, and the results narrow the ratings' error ranges once nine in ten rounds have one. `replays` in the `/healthz` ladder block counts what this process has done and failed. Unset, new rounds go without, and once more than one in ten do, the ratings return to the plain fit. Turn it on or off only on Jerry's word |
| Jerry's own research bots are the Fly secret `SHENGJI_LADDER_RESEARCH` (comma-separated bot ids) | the listed bots may meet each other in rated games although they share a network, and the limit of live bots per network leaves them out: it neither stops them nor counts them for an unlisted bot. `GET /api/ladder/info` names them under `research`. Unset, there is no exception. Change the list only on Jerry's word |
| TLS at the platform or proxy | the frontend picks `wss://` on https pages itself |
| bot chosen by `SHENGJI_BOT` | source fallback is `mc` (N=10); Fly sets the served name |

`smart` and `heuristic` are cheaper difficulty choices, not strength-equivalent replacements;
`mc-s0-report-lcb` (MC-LCB, the pre-release-22 production policy) is the deep play-policy rollback; the W32
shortlist packages (releases 22–28) are the registered rollbacks between it and pv-search
(`docs_archive/w32-fly-serving-through-2026-09-22.md`).

**Health check `GET /healthz`.** Reports `bot`, `fast`, `pv_search` (sha256, budgets, bury arm) and `prior`. Its
`activity` block counts, since the process started: rooms created, games started, rounds recorded (a
`round_start` record reached disk), records written, write failures, the last successful write (ISO UTC) and the
last failure's exception class and errno. `games_started` ahead of `rounds_recorded` is a room-log write failure;
all zeros for days is inactivity. The counters never gate the room path and carry no room code, path or payload,
so the endpoint stays unauthenticated.

**The `pv-search` mode** (production since release 29) is `train/pv_search_policy.py`, registered when
`SHENGJI_PV_CKPT` is set and refusing a package without its `SHENGJI_PV_SHA256` pin. Per play: a heuristic anchor,
W belief-proposed worlds, K candidates admitted by the card-play prior, each scored by the value package, then
the rule stages the env turns on (exact endgame, the greedy-finished leaf, sc8, lcc32, and the rest).
`AI_POLICIES.md` "Production contract" lists each stage. On budget
expiry or error the anchor plays with a `pv-search-fallback-v1` record; otherwise the record is
`pv-search-decision-v1`.

### Option A: Fly.io (recommended)

```bash
brew install flyctl && fly auth login
fly launch --copy-config --no-deploy   # uses fly.toml; pick an app name
fly volumes create shengji_data --size 1   # ONE volume (see below)
fly deploy --ha=false                      # ONE machine (see below)
```

`fly.toml` pins an always-on 512MiB machine with `auto_stop_machines = "off"` so idle games are not killed.
Custom domain: `fly certs add yourdomain.com` + a CNAME.

Two Fly defaults to override:
- **`--ha=false` is required.** Plain `fly deploy` creates TWO machines; the proxy would split players between
  them and rooms would appear missing. If you end up with two, `fly machine destroy <id> --force` one.
- **Ignore the volume redundancy warning** (`-n 2`). Extra volumes get claimed by phantom machines and wedge
  deploys ("volume already claimed" / "needs an unattached volume"); destroy extras with
  `fly volumes destroy <vol_id>`.

### Companions and the Collection: on and off

Two secrets decide who is shown the Collection tab and the table companions (`accounts.collection_for`):
`COLLECTION_ENABLED=1` shows them to everyone, guests included, and `COLLECTION_ACCOUNTS` (comma-separated
account ids) to those accounts only. Changing either is a deploy decision (Jerry's), made at `/healthz` rooms 0,
because setting or unsetting a secret restarts the machine:

```bash
fly secrets set COLLECTION_ENABLED=1 -a shengji      # on for everyone
fly secrets unset COLLECTION_ENABLED -a shengji      # off for everyone (listed accounts keep it)
fly secrets unset COLLECTION_ACCOUNTS -a shengji     # off for the listed accounts too
```

What players see: every open page and every app in the background reconnects after the restart, and the
socket's first frame (`heartbeat_ready`'s `collection`, PROTOCOL.md) turns companions and the Collection tab off
or on within that reconnect, with no reload: a page on the Collection tab goes to Play, the table draws no
figures, and every avatar is as it was before companions. A page offline or in a Nearby game keeps what it had until it is
online again. The looks people chose stay on their accounts for the next time it is on.

### Store: test accounts and gifts

`STORE_ACCOUNTS` (comma-separated account ids) turns the Shop on for those accounts before `STORE_ENABLED=1`.
`STORE_COMP_ACCOUNTS` (comma-separated account ids, digits only: `<id>,<id>`) gives those accounts every
sold companion as a gift. Every ownership read counts it (the Collection's Yours, Use, the seat look, invite
cards, spectate, the leaderboard), the Collection's line says Gift, and no Buy is shown. It writes no entitlement
row, so purchases, refunds and restores are unaffected. Taking an id out takes the gift away, and a gifted look
in use then shows the default look. The ids stay in the secret, never in the repo. Setting either secret
restarts the machine, so it is a deploy decision (Jerry's), made at `/healthz` rooms 0:

```bash
fly secrets set STORE_COMP_ACCOUNTS=<id>,<id> -a shengji   # gift every sold companion to these accounts
fly secrets unset STORE_COMP_ACCOUNTS -a shengji           # take every gift away
```

### The app's update prompt

`APP_UPDATE=<version>:<oldest iOS>`, as in `1.0.8:15.0`, shows older iOS apps a row on Play with a link to the App Store
(`server/shengji/api/app_update.py`). Unset, nobody. Set it only when this prints the setting and exits 0, the day after
the release:

```bash
python3 server/scripts/check_app_update.py 1.0.8
```

`APP_LEAST=<version>` beside it stops every older app with a card that has no way past. Use it only for a version that no
longer works. Setting either restarts the machine, so it is a deploy decision (Jerry's).

### The app's own account in the Collection: one switch

`DEVICE_STORE` (`server/shengji/api/device_store.py`), unset, says nothing and every client's answers are what they were.
`use` lets someone in the iOS app who has not played yet put a free companion in use without signing in: that tap makes
the app's own account, as the first online Play does. It needs `SHENGJI_DEVICE_ACCOUNTS=1` and an app with the Keychain
(1.0.2 and up); older apps and the website ignore it.
`buy` is that, and lets the app's own account buy and restore with no Apple or Google sign-in, in an app with the store
plugin (1.0.4 and up). Restore, and a Buy of something bought already, then move a purchase off an old phone's own account
(`server/shengji/api/claims.py`), with its Winter Pines gift: at most once a day each, never off an account with a sign-in. The accounts file goes to
schema v18 (one empty column) at boot whatever the switch says. After the first move, an older image keeps every purchase where it is, but
refuses the new holder's own transaction as another account's when the App Store hands it over again. An open app follows at its next launch. Unset again, accounts
already made stay, and keep what they bought. Setting it restarts the machine, so it is a deploy decision (Jerry's).

### Table boards: one switch

`BOARDS_ACCESS` decides who is shown the illustrated table boards (`server/shengji/api/boards.py`). Unset, nobody: no
payload, page or App Store request names a board. `<id>,<id>` turns them on for those accounts, `all` for everyone
the Collection is on for. `app:1.0.7` turns them on in the iOS app from that version up and nowhere else: its guests,
and each account that opens it, on any device until the next restart. It lets App Review see what a version brings
while the version on sale and the website stay as they are; entries combine, as in `<id>,classic,app:1.0.7`. `soon:all` shows the boards to everyone the Collection is on
for, guests and every app version included, with each sold one they do not own as Coming soon; whoever the other entries cover is
answered as without it, so App Review sees no change. An
account also needs the store on to buy one. A table still being made (`"soon"` in `boards.BOARDS`) is told to nobody, `all`
included; `inkwash:<id>` beside the rest gives it to that one account, to look at and use, never to buy. Turning it off puts every table back on Classic Felt; the board each account
chose, and what it bought, stay stored. An open page follows at its next account read (opening the Collection, or a reload). Setting it restarts the machine, so it is a deploy decision (Jerry's).

`BOARD_SOUNDS` decides whose taps on a board, whose rounds won at any table, and whose opening of Winter Pines' gift, are heard, apart from who is shown one: unset, nobody's; `<id>,<id>`, those
accounts'; `all`, everyone's, guests too. It shows nobody a board. Off, no sound file is fetched; an app that was never online since it had these sounds (build 16) is heard all the same, until it is told otherwise. New audio:
`node web/scripts/board_sounds.mjs <folder of WAVs>` (macOS), then `npx vitest run src/boards/sounds` in `web/`.
While it is set, `STORE_COMP_ACCOUNTS` gifts the sold boards too.

**Winter Pines' gift.** `WINTER_GIFT_AT` is a UTC time in exactly this form, `2026-12-31T05:00:00Z`; unset, or in any
other form (logged as a warning), nothing is given and the board is not on sale. From that time every account made before
it, the app's own device accounts included, owns Winter Pines (`server/shengji/api/gifts.py`). A guest has no account and
gets none. Each account's gift is written the first time the server reads what it owns after that time, and is then its
own for good, whatever becomes of the setting. It is no purchase: no sale or refund counts it. It is written whatever
`BOARDS_ACCESS` says, and shown only to accounts that covers.

The board goes on sale at that same time, with no deploy, to accounts made since. Until then an account shown the boards
sees it as Soon; one `BOARDS_ACCESS` lists by id can buy it at any time. A purchase Apple has charged for is granted
whenever it arrives. `WINTER_GIFT_FROM`, a time in the same form, opens the gift
earlier and moves nothing else: from then on every account made before `WINTER_GIFT_AT`, one made meanwhile included, is given it,
and the board still goes on sale at `WINTER_GIFT_AT`. The first gift given counts as the time having passed, for the rollback rule below.
**Keep the setting in place afterwards**: unset, moved later or moved earlier, it no longer reaches
older accounts that have not been back yet, and unset or moved later it takes the board off sale again. Setting it
restarts the machine, so it is a deploy decision (Jerry's).

```bash
fly secrets set WINTER_GIFT_AT=2026-12-31T05:00:00Z -a shengji
```

`WINTER_REVIEW=1` offers Winter Pines before that time, for App Review: in the apps `BOARDS_ACCESS`'s `app:` entry covers,
to guests and accounts alike. The website and older apps are answered as if it were unset, and so is everyone once the
gift's time has passed. It gives nobody the board. Only Apple then keeps players from buying it early: until Winter Pines is
approved and released, StoreKit prices it in the sandbox (App Review and TestFlight) and nowhere else, and the app shows a
board with no price as Coming soon. So set App Store Connect's availability to "Remove from sale" first, and unset this
before making it available, or wait for the gift's time. Setting it restarts the machine (Jerry's decision). A sandbox
purchase counts as Winter Pines having sold, for the rollback rule below.

**Once that time has passed, or Winter Pines has sold, whichever is first, do not roll back to an image from before #2822
(v228 and older).** An older image opens the newer database, but it does not know the gift: a device account linked into
another while it runs loses its gift, or the record that it was shown, and Apple's refund notice for Winter Pines is
dropped. While the setting is unset or still to come and nobody has bought Winter Pines, rolling back loses nothing.

**After the first board sale, do not roll back to an image from before #2755.** An older server opens the newer database
safely, and every board choice and purchase is kept. But it does not know the board products: it acknowledges Apple's
refund notice for one and drops it, Apple does not send it again, and the refunded board stays owned. To take boards
away in a hurry, unset `BOARDS_ACCESS` instead. If such a rollback was unavoidable, check App Store Connect for board
refunds from that time before going forward again.

### Usage events: our own accounts

`SHENGJI_TEAM_ACCOUNTS` is `<id>,<id>`, our own accounts. A connection signed in to one writes `team: true` on its usage
events (`server/shengji/api/telemetry.py`), so counts can leave us out; the event never says which account, and the
Collection's daily totals (`ui-store-*.jsonl`) leave it out. Unset, with one account, or with anything but plain ids
(`071` is not one), nothing is marked. Set it as a secret, never in `fly.toml`: this repo is public. List only our own accounts: the
privacy page says so. Setting it restarts the machine, so it is a deploy decision (Jerry's), and only later events are marked.

### Option B: any VPS with Docker

```bash
docker build -t shengji .
docker run -d --restart unless-stopped -p 127.0.0.1:8000:8000 shengji
```

Put Caddy in front for TLS (Caddyfile: `yourdomain.com { reverse_proxy
localhost:8000 }`); Caddy proxies WebSockets automatically.

### Option C: zero-deploy for friends

Tailscale (invite friends to your tailnet, run the server locally) or a Cloudflare Tunnel. No changes needed.

### Capacity

Policy cost, not the rules engine, sets CPU capacity.

| policy (measured on the Mini) | decision p50 / p95 |
|---|---|
| SmartBot | 0.05 ms / 0.13 ms |
| direct v11pair (NumPy) | 0.25 ms / 0.52 ms |
| `mc` (N=10) | 77 ms / 150 ms |
| production report-LCB vs `mc-strong` (earlier matched benchmark) | 0.390 s vs 0.127 s |
| release 50 play, one pinned cloud core (R50 speed profile) | p95 1.054 s, p99 1.262 s, max 1.671 s; release 49 on the same profile p95 1.031 s, p99 1.208 s, max 2.400 s; leads are 72% of bot compute and lcc32 alone 43% of release 49's play compute |
| release 48 play, one pinned cloud core (v105lat) | p95 0.566 s, p99 0.746 s, max 2.408 s; peak RSS +26,792 kB over release 46 |
| release 46 combo play, one perf core (v93lat) | p95 0.187 s, p99 0.400 s, max 2.404 s; peak RSS +48 MiB over release 45 |

- Fly's shared-cpu-1x is slower and shared: about ×2 a cloud core unthrottled (v104fly), and about 8% of a core
  once throttled (s71fly). Release 50 at half budget on a cloud core (hb50) had 0 budget fallbacks, but lcc32
  abandoned 23% of its leads at the cut. Throttled, releases 48 and 49 ran near the 3 s budget (s71fly), and the
  R50 speed profile projects the same for release 50. The first-room reader (Release checklist, step 9) checks
  that on Fly.
- The 512MiB machine fits bounded serving probes; that is not a concurrency or worst-case memory guarantee.
- Off-loop execution hides event-loop blocking and overlaps the 0.7 s pacing floor; it does not make search free.
  Each turn snapshots after the latest play, computes, then revalidates before commit.
- Load-test the chosen policy and room mix before advertising capacity. Memory per room is small; more than one
  process would need external state and room-affinity routing.

[^cmp]: Duels and screens move to release 55 as served at its deploy (2026-11-22 21:08 EST). Before that release 54
    as served from its deploy (2026-11-19 23:14Z); release 53, served from
    16:52Z that day, differs from it only in the bury budget. Before that release 52 as served from its deploy (2026-11-09), as release 52's reviewed record set out; before that release 51 (2026-11-06, lcc off on both sides, per Jerry's 2026-11-06 word). Jerry, in
    session 2026-11-04 ("Yes move comparator"): release 50 as served. Before that, release 49 (Y; Jerry, in session 2026-11-01), release 48
    (Jerry, in session 2026-10-24: "Yes screens should compare vs our prod policy of r48"), release 46
    (Jerry 2026-10-16, #707 issuecomment-6223485189), and before that release 45 (Jerry 2026-10-13, #988 issuecomment-6142666693). Confirmations keep their parent's comparator.
[^belief]: Registration refuses a missing or mismatched belief file, so a served bot at all means the sha matched;
    the in-machine line (Release checklist, step 8) prints its first eight hex digits.
[^pvprior]: `/healthz` `prior` reports `SHENGJI_CWV_PRIOR_*`, not the card-play prior; release 57 binds neither.
    Where a release binds a card-play prior, registration refuses a `SHENGJI_PV_PRIOR_CKPT` file whose hash is not
    `SHENGJI_PV_PRIOR_SHA256`, and the served name carries its first eight hex digits (`-prior-1fa201b2` in releases
    50–56), so the name on `/healthz` shows the sha matched.
[^fast]: Its `ls` fails the build if a `.so` is missing; `.dockerignore` keeps a local Darwin `_endgame_fast*.so`
    out of the build context. The pure-Python twin returns identical results, only slower: a `python` backend in
    production is a latency regression, not a wrong play.
[^smoke]: `server/scripts/cwv_serving_smoke.py` builds the `pv-search` bot when `SHENGJI_PV_CKPT` is set; the
    full-round smoke runs the 7-card endgames and the belief proposal through the server path.
[^activity]: Production wrote no room log between 2026-10-09 19:04Z and at least 10-15, and nothing could tell
    inactivity from a silent write failure; release 46 is the first deploy with the counters. `games_started`
    moving while `rounds_recorded` stays 0 is a write failure, named by `last_record_failure` and the warning line
    `room <CODE> event logging failed (<class> errno=<name>)`. Whether to play that game deliberately is Jerry's call.
[^overlay]: Releases 39–41 were frontend-only overlays on the immutable release-38 image; the recipe is in the
    [#778 release record](https://github.com/jerryyyu/shengji/pull/778#issuecomment-5988860620). Do not replace
    main's normal Dockerfile with it. Release 42 superseded the recipe.
[^ace]: Rolling back past release 32 reverts the Ace rule (restores one-game-and-stop).
[^r22]: Heading "Moved from DEPLOY.md on 2026-10-01": the release-28 plan as approved, release 27
    (`deployment-01M2M1B48P44H5HJXEP6ETYQXE`), the release-26 image rollback, release 25, and the release-22
    boundary. Release 24's image is `deployment-01M2BGBXE7JXWYBEVWNMG2YM5A`.
