# AI policy ledger

Last reconciled: **2026-12-05**.

**Production is release 56** (live 2026-12-05 13:01 EST, Fly v200; ladder row 25; Jerry, in session
2026-12-05: "Let's ship the new model as is without unified declare"): release 55 with the RT5 A unified model,
retrained on the 500k-round release-55 self-play corpus, in the four unified slots of the play search, plus the
unified model's value scoring the bury (`ubv`, K=64); the declaration stays on G3 A's value rule. The rt5c
confirmation measured +0.04745 [+0.03737, +0.05727] against release 55 as served on 7,840 fresh paired deals on the
M5 Ultra. Release 55 (row 24; live 2026-11-22 21:08 EST, Fly v132, served as v199 before the deploy: release 54 with
the RT4 unified model) is its rollback, and release 54 (row 23: release 53 with the bury budget at 3 s) is the one
below (`DEPLOY.md`). **New duels and screens compare against release 56 as served** (from its deploy, 2026-12-05;
before that release 55, 2026-11-22, release 54, 2026-11-19, release 52, 2026-11-09,
release 51, 2026-11-06, lcc off on both sides, release 50, 2026-11-04, release 49, 2026-11-01, release 48,
2026-10-24, release 46, 2026-10-16, and release 45, 2026-10-13). Confirmations keep their parent's comparator;
screens already read keep their declared comparator.

This file holds the callable-policy contract and the scientific conclusions that constrain policy work; it is not a
run log or a copy of the registry. History lives in Git and `docs_archive/`; do not append dated status blocks. The
long-form text this file carried until 2026-10-16 is verbatim in
[docs_archive/ai-policies-detail-through-r46-2026-10-16.md](docs_archive/ai-policies-detail-through-r46-2026-10-16.md)
("the detail archive" below).

## Production contract

Release 49 is the `pv-search` policy/value search, W64/K8, no playouts; the two rows marked 49 are what it adds to release 48, and the entries marked 50 are release 50's changes on deploy. Release 51 turns the lead-confirmation row off. Release 52 changes the ≤ 7-card lead (it keeps the baseline unless the exact pass is strictly better, `elt`; solves its own first trick by minimax, `elm`; stops at 1.6 s, `els1600`), keeps every earlier accepted throw legal in the play worlds (`wht`) and records refusals after every committed play (`rcec`). Release 53 fills four learned slots of card play from the all-data unified model (`ushare`, `uvalue`, `ureply`, fast path `ufast`; marked 53 below) with the search and its rules unchanged, release 54 raises the bury budget to 3 s, release 55 swaps both unified packages for RT4's with every rule and budget unchanged, and release 56 swaps them for RT5 A's and scores the bury with the unified value (`ubv`, 56); `DEPLOY.md` "Current production" and its Release 53 record have the detail. Rule tokens (and the release that added
each) are in parentheses; rules are off by default in source and on in production (#676).

| phase | stage | budget and fallback |
|---|---|---|
| declare | The heuristic proposes. At every first-round chance with an option (`vdef`, 46), else where the heuristic would declare or in the grace window, the value head scores each legal declaration plus PASS over 64 sampled completions (heuristic bury and first trick inside) and replaces the heuristic only when beaten (`vd`, 44; #952, #959, #958, #965). | Off the event loop on copies, applied only if the round is unchanged; heuristic on expiry or error; a human's declaration wins any race. |
| bury | 64 candidates (the hybrid ballot plus the incumbent's single-card swaps), chosen by the value head's mean over the arm's model worlds; no MC stage (`bwv` K=64, 45; #974). Release 50: the 32 model worlds are drawn by the belief package on the bury state's trick-1 twin (`bbw`, 50). | 3 s since release 54 (2 s through release 53); heuristic fallback. A failed belief draw (`bbw`) falls back for that decision to the split sampler's worlds and is recorded. Release 53: the 32 worlds come from the unified belief package; the value is still G3 Stage A. Release 56: the unified readout scores the K=64 ballot from the banker's first-lead frame (`ubv`, 56). |
| play: worlds | 64 worlds, history-legal (`whl`), drawn under the pair obligation (`whd`), hidden hands proposed by the belief model (`bw`, 46; S58 since 48; B1a in 50; the unified model's belief head in 53, from the trunk forward the root prior shares, `ushare`); this round's refused throws stay refusable with the same forced component (`rc`, 38; #689). | A belief error, including preparation over 0.25 s, falls back for that decision to the history-legal draw and is recorded. |
| play: admit | Policy head admits 8 (release 53: the unified model's policy head on the bot's own information, each play's mean card log-odds, from the shared forward, `ushare`): at most 2 per structural key, near-duplicates skipped, back-fill (`div`, 38; #680); on a lead whose heuristic anchor is a non-trump single that is not the top live card, slot 0 is the highest plain pair/tractor, else the policy's top action (`la`, 38; #694). | 3 s per play; on expiry, the heuristic anchor. |
| play: price | Value head prices each afterstate in each world (release 53: the unified readout on the shared forward's card states, `uvalue`; replies inside the finish ranked by its reply output, `ureply`), after finishing the trick with greedy replies (`lgf`, 48), except on decisions an exact stage is eligible for (`lgfx`, 48); within 0.02 level of the best mean, most root-team points from the current trick wins (`tb`, 38; #682). | Past 2 s into a decision the greedy finish stops and the remaining leaves are plain (`lgfd2000`, 48). |
| play: singleton challenger | On a lead where some hand holds more than 7 cards, the singles left off the ballot are priced on 8 worlds with heuristic-finished leaves; the best replaces the ballot's last slot only when it beats every admitted candidate (`sc8`, 49). | Inside the 3 s; the 64-world search still chooses. |
| play: lead confirmation (releases 49–50; off in 51) | On a lead with no exact stage, the policy's next actions up to 32 are screened on 32 base worlds; at most 2 that beat the served lead are re-priced on two fresh 64-world draws and one replaces it only when its paired margin exceeds one standard error (`lcc32`, 49). | Starts only before 40% of the 3 s budget, stops at 80%; a finish cut by its 2 s deadline abandons; any abandon plays the base lead. |
| play: doomed throw | A lead the engine refuses in every world with the same forced component is excluded with that component; the bot re-selects (`dtr`, 43; #946, replacing 42's swap `dts`, #830); the re-select never overrides a complete exact lead stage (`dtrx`, 48; #1120). | Abandonment keeps the first selection; all excluded plays the forced component. |
| play: ≤ 7 cards | Lead with > 1 candidate: exact level-mode minimax per world after the first-trick leaf (`ele`, `ed7`). Follow: exact re-rank on the compiled compact-level solver, 50M nodes (`xf7`, `xfcompactlevel`) (46; #1066). | Inside the 3 s; expiry or error keeps the baseline choice. |

**Packages:** play/value `smv3out-491ee4bf` (gen-5 SMV3 outcome head, since release 36); prior keys JS-M1 `0d17fd03`
(since 28); belief NumPy `s58-e6-42444515` (since 48, at its stored temperature 1.0129; release 46 served `s17long-e2-763b5e05`), sha-pinned, loaded once per process.
Release 50: value `g3a-e04-f4f4127e` (G3 Stage A, EMA export of epoch 4) at every stage, a separate card-play prior
`p0-ft1-1fa201b2` (FT1, `SHENGJI_PV_PRIOR_*`), belief `b1a-028131a0` (stored temperature 1.0190); the stage table is
`server/releases/r50.json`. Release 53: the unified readout `ut-all-97c07be8` (`SHENGJI_PV_UNIFIED_*`, read through the
fast path `SHENGJI_PV_UNIFIED_FAST`) and its belief package `ut-all-belief-1b1fd2de` (stored temperature 1.019) in
place of B1a; G3 Stage A still scores the declaration, the bury and terminal leaves, and FT1 stays bound for any reply
the readout leaves (`server/releases/r53.json`; release 54 `r54.json`). Release 55: the unified readout
`ut-rt4-e2951d35` and its belief package `ut-rt4-belief-35e225cf` in place of release 53's pair, nothing else
changed (`server/releases/r55.json`). Release 56: the unified readout `ut-rt5-a-d87eed7e` and its belief package
`ut-rt5-a-belief-1885595c` in place of release 55's pair, and the bury scored by that readout (`ubv`); G3 Stage A
still scores the declaration (`server/releases/r56.json`). **Latency switches** (48): prefix-cached and batched encoding and a streamed greedy finish, no name token; on completed decisions the cards played are the switch-off ones. **Logging:** the belief log is on
by default (#1068): each play record carries `belief_seed` and a marginal snapshot; no decision depends on it.

Served name, package SHA256s, `fly.toml`, deploy record and rollback: `DEPLOY.md` "Current production" and the
Releases table; the registry derives the name from that environment, never by hand. Changing the package, world
count, admitted-candidate count, cap, sampler, belief package, exact-stage limits, rules or bury arm makes a new
policy and needs fresh evidence. Every deploy passes `DEPLOY.md` "Release checklist". The release-38 contract and its
release-era subsections are in
[docs_archive/ai-policies-release-sections-through-r38.md](docs_archive/ai-policies-release-sections-through-r38.md)
("the release-era archive").

## Before the ladder

The baselines every result is read against (names from `server/shengji/ai/registry.py`):

- **SmartBot** (`smart`): the public-memory heuristic. Its pick is the incumbent, candidate zero, in every search.
  The stateless `heuristic` is the rollout policy inside Monte Carlo.
- **MC strong** (`mc-strong`): determinized Monte Carlo, N=30 worlds, heuristic rollouts, argmax that overrides
  SmartBot's pick only by a 5-point margin. Production before MC-LCB. Siblings differ in world count: `mc-lite` 5,
  `mc` 10 (the source fallback), `mc-vstrong` 60 (no further gain).
- **MC-SmartRoll** (`mc-smartroll`): `mc` with SmartBot rollouts, ~5× slower. Never screened as a production
  candidate; a 4-world variant opposed the first policy/value pilot and proved weaker than MC-LCB.
- **MC-LCB** (`mc-s0-report-lcb`): `mc-strong`'s 30 worlds nominate one challenger; challenger and incumbent replay
  on R=300 fresh shared worlds, and the challenger plays only if its one-sided paired lower confidence bound is ≥ 0.
  Production until 2026-09-08; now the rollback/reference policy. It was the common control of every ten-window
  screen through 2026-10-25; the duels that replaced those screens play the served release directly.
- **The W32 shortlist** (`mc-shortlist-*`, releases 22–28): the value net ranks every legal action over 32 worlds and
  4 alternatives plus the incumbent go to MC-LCB's search; release 27 added a policy prior, release 28 merged both
  into one package, **JS-M1**.

**Reading the ladder.** From release 29 through release 48 each row is one screen: the candidate and the release it
replaced each play the same fixed MC-LCB control on the same deals (ten 520-cluster mirrored windows unless noted),
and the result is the difference in signed levels per round. From release 49 rows are paired seat-swapped
head-to-head duels against the served release (`RL_PLAN.md` "Duel bar"), a different instrument. Rows are separate
contrasts from different eras: **not one calibrated scale, not additive.** Rows before 29 used other instruments. Fresh-seed confirmation ran only where Jerry or the
packet required it.

## The ladder: every production change and what it measured

Newest first; rows 7–24 (releases 29–55) are the README's "Served results by release" plot plus the correctness
fixes; row 25 is not yet on the plot. Row numbers are stable; other documents cite them.

| row | rel. | change (token) | vs | result [95% CI] | status | reading | External benchmarks | pointer |
|---:|---:|---|---|---|---|---|---|---|
| 25 | 56 | the RT5 A unified model in the four unified slots (readout `d87eed7e`, belief `1885595c`; tokens `ushare`/`uvalue`/`ureply` `d87eed7e`, `ufast`) plus the unified value for the bury (`ubv`, K=64); declaration unchanged (G3 A's value rule; no `udv`, no async declares) | 55 | rt5c **+0.04745 [+0.03737, +0.05727]** (one-sided 80% lower bound +0.04311) | CONFIRMED (two-stage PASS) | Paired seat-swapped duels of RT5 A + `ubv` in release 55's served search against release 55 as served, on the M5 Ultra, 7,840 fresh deals [2941130000, 2941137840), under Jerry's symmetric fault allowance (at most 0.01% per fault type per side); reader VALID: 0 belief, play and bury fallbacks and 0 declare abandons on either side; the candidate's bot name is release 56's served name. Duel-host wall time: play p90 85.3 vs 85.2 ms, declare p90 35.4 vs 35.2 ms, bury p99 192 vs 136 ms. Screens (Mac mini, 3,920 deals from 2941100000): A + `ubv` +0.0531 [+0.0388, +0.0673] (80% lower bound +0.0469), PASS; plain A on the same deals +0.0455 [+0.0312, +0.0596], PASS under the fault allowance (the zero-fault reader returned DEV_INVALID on 3 play and 7 belief fallbacks across both sides; read before its reader review and accepted as the single read). The two screens are not a paired A vs A + `ubv` test, so `ubv`'s share of the gain is not isolated; S170's DEV of `ubv` alone on release 55's models read +0.017 [−0.0085, +0.0425] over 1,000 deals. RT5 A is the small FP32 joint unified + belief fit, warm from release 55's model, on the sealed 500k-round release-55 self-play corpus, polished and selected at epoch 7; held-out losses against its initialization over 10,000 deals: policy −0.052, value −0.022, belief −0.005 (offline PASS). The medium arm B screened +0.0355 [+0.0216, +0.0491] on the same 3,920 deals and does not ship. Strength not measured on Fly or with human partners. Latency: Fly timing on 17 dedicated performance-1x 2 GB guests (not the production machine), 100 paired deals at a 6 s human pace, A + `ubv` vs release 55: declare p50/p90 1.009×/1.015×, bury p99 1.159 s (release 55 0.557 s; bar 3 s), play p90 +0.009 s and p99 −0.050 s, PASS on all five bars; 2 or more concurrent games on Fly not measured. Pre-deploy smoke: 10 rounds, 676 plays, 0 belief and 0 budget fallbacks, 1 exact abandon in 160 eligible decisions, 1 bury-belief fallback on the first round's cold preparation. First live room (7XJF, round 1): 17 play records, the 6 Advanced pv-search ones all on `d87eed7e` (the other 11 from the Standard relaxed bot), 0 fallback records, decision p95 0.57 s over all 17 plays, no rollback trigger. | none run on release 56's models | rt5c [#2179 issuecomment-7404586624](https://github.com/jerryyyu/shengji/issues/2179#issuecomment-7404586624); screens [A + `ubv` 7398414198](https://github.com/jerryyyu/shengji/issues/2179#issuecomment-7398414198), [A 7398329884](https://github.com/jerryyyu/shengji/issues/2179#issuecomment-7398329884); Fly timing [#2202 issuecomment-7411177959](https://github.com/jerryyyu/shengji/issues/2202#issuecomment-7411177959); release PR #2400; archives `readouts/{rt5-aubv-confirm,s175-rt5-a-ubv-mini-dec03,s175-rt5-a-mini-dec03,rt5-aubv-fly,s170}/`, `2026-12-05-r56-deploy/`; `DEPLOY.md` "Current production" |
| 24 | 55 | the RT4 unified model in the four unified slots (readout `e2951d35`, belief `35e225cf`; tokens `ushare`/`uvalue`/`ureply` `e2951d35`, `ufast`) | 54 | S159 **+0.0612 [+0.0510, +0.0712]** (one-sided 95% lower bound +0.0527, 80% +0.0570) | CONFIRMED (STAGE2 PASS) | Paired seat-swapped duels of RT4 in release 54's exact served configuration against release 54 as served, on the M5 Ultra, 7,840 fresh deals [2664000000, 2664007840), served tree `9e49366a`; reader VALID; duel-host latency ratio 1.012. RT4 is the 500k-round point of the UT-GEN2 curve: warm from release 53's unified model, one joint pass over RT2's 39.76M-row mix plus every UT-GEN2 row of the 500k-round cut (on MPS to buffer 2365, finished on CPU), then the head polish. No 3,920-deal screen against release 54 ran; RT4 reached the confirmation through two DEV duels with other comparators: R4H against release 53's unified model on the plain readout, +0.0689 [+0.0546, +0.0834] over 3,920 deals (deals 0–999 +0.0585, one-sided 80% lower bound +0.047, CANDIDATE), and R4F against FT-200k (RT3-FT), +0.0355 [+0.008, +0.064] over 1,000 deals (BEATS). Offline gates against the served models: value −0.032 and reply recall +0.021, both PASS. Strength not measured on Fly or with human partners. Latency: Fly timing on the production machine (performance-1x, 2 GB), one game, RT4 vs release 54: mean decision ratio 0.993 (CI 0.977–1.010), 0 fallbacks on either side, projected server RSS 151 MB against the 1,536 MB bar, PASS; 2 or more concurrent games on Fly not measured. Pre-deploy smoke: 10 rounds, 672 plays, 0 fallbacks. | shengji.org (RT4 with adapter safeguards that changed during the runs; pooled, no safeguard effect isolated): full games to A 11–0 in completed games (5 unfinished games not counted), +0.50 [+0.35, +0.66] by round (203 rounds), +0.65 [+0.35, +0.95] by game (11 games), 11-23 to 11-24 (S106); 5-round games pooled +0.18 [−0.15, +0.50] by round (45 rounds, 9 games, one before the lead safeguard; the 8-game lead-safeguard subset +0.23 [−0.13, +0.58] over 40 rounds), 11-22 to 11-23 ([S106](https://github.com/jerryyyu/shengji/issues/1263#issuecomment-7093521135)) | S159 [#1525 issuecomment-7088914757](https://github.com/jerryyyu/shengji/issues/1525#issuecomment-7088914757), lane `ultra:/Users/jeryyu/fleet/claude-s159-rt4/`; archives `readouts/rt4/`, `2026-11-23-r55-fly-timing/`, `2026-11-23-r55-smoke/`; #1731; `DEPLOY.md` "Current production" |
| 23 | 54 | bury budget 3 s (`SHENGJI_PV_BURY_SERVING_BUDGET_SECONDS` 2 → 3; bury digest `3a676f3c01ea`) | 53 | not measured | configuration change; no strength claim | The budget is part of the bury identity, so the served name changes; the packages, the play search and the stage table are release 53's. On a Mac mini (#1605), release 52's bury never reached the 2 s deadline (0 of 240 positions, max 1.27 s with 16 extra CPU spinners) and 0 of 240 decisions changed between 2 s and 3 s; release 53's bury and Fly bury time were not timed. The 3 s budget is headroom for a slower or throttled CPU. | — | #1605; `DEPLOY.md` "Current production" |
| 22 | 53 | the all-data unified model in four play slots (`ushare`, `uvalue`, `ureply`, `ufast`; belief `1b1fd2de`, readout `97c07be8`) | 52 | UT-alldata-screen **+0.0573 [+0.0422, +0.0728]** (one-sided 80% lower bound +0.0508); UT-alldata-confirm **+0.0521 [+0.0410, +0.0633]** (one-sided 95% lower bound +0.0429) | SCREEN_PASS, CONFIRMED | Paired seat-swapped duels of the unified bot (without the fast path) against release 52 as served, at the 3 s play and 2 s bury budgets, on the M5 Ultra, each judged alone: 3,920 and 7,840 fresh deals. 0 play and bury fallbacks, 0 declare abandons. One model, a 4.9M-parameter transformer trained in one joint pass over 22.1M rows, replaces B1a, FT1 at the root and G3 A on own-trick leaves; the declaration and the bury keep G3 A. Launch checks (UT-launch, descriptive, 1,000 deals each): full-round registry parity PASS; VR (value and reply readouts only, B1a and FT1 kept) +0.0475 [+0.018, +0.0775]; MIX (one unified bot with a release-52 partner) +0.030 [−0.0005, +0.059]; OOD margin difference vs SmartBot +0.0325 [−0.0005, +0.066]. Red-team open risks: failed throws 5.3% vs 4.1% of leads, rank-2 rounds gaining about half as much. Strength not measured on Fly or with human partners. Latency: UT-fly-fast on the production machine, one game, the fast path vs release 52: mean ratio 0.992× [0.981, 1.004], p95 0.829 vs 0.849 s, 0 fallbacks; without the fast path 1.126×. 2 or more concurrent games on Fly not measured. | — | archives `readouts/{UT-alldata-screen,UT-alldata-confirm,UT-launch,UT-fly-fast,UT-redteam}/`; #1596 |
| 21 | 52 | combo51: exact lead keeps the baseline on ties (`elt`), minimax first trick (`elm`), 1.6 s cap (`els1600`); history-legal throws in the play worlds (`wht`); event-complete refusals (`rcec`) | 51 | combo51 **+0.0418 [+0.0332, +0.0506]** (one-sided 80% lower bound +0.0381); combo51C **+0.0438 [+0.0381, +0.0497]** | SCREEN_PASS, CONFIRMED | Paired seat-swapped duels of release 51 + the five lines against release 51 as served (lcc off on both sides), at the 3 s play and 2 s bury budgets, on the M5 Ultra, each judged alone: combo51 3,920 fresh deals, combo51C 7,840 fresh deals. 0 play, belief and bury fallbacks, 0 declare abandons. Strength not measured on Fly. Latency: on the duel host the exact-lead stage abandons 1.6% of starts, all at the 1.6 s cap (lead decision p99 0.858 vs 0.367 s); on Fly one game at a time (run 2, k=1) decision p95 0.855 vs 0.835 s, 0 fallbacks, 16 exact leads started and 0 abandoned; 2- and 4-concurrent-game Fly latency not measured (the run's k=2 cell ended on the harness memory floor). | shengji.org: 8–3 in games, +0.20 [+0.05, +0.35] by round (233 rounds), [−0.09, +0.50] by game (11 games), 11-13 to 11-16 ([S106 pilot](https://github.com/jerryyyu/shengji/issues/1263#issuecomment-6869869578), [pooled](https://github.com/jerryyyu/shengji/issues/1263#issuecomment-7093521135)) | combo51 #1313 issuecomment-6683910756; combo51C #1315 issuecomment-6687062999; archives `readouts/{combo51,combo51C}/`, `2026-11-09-combo51-fly-run2/` |
| 20 | 51 | lead confirmation off (`lcc32` removed; `SHENGJI_PV_LEAD_CONFIRM = '0'`) | 50 | lccC **−0.0133 [−0.0232, −0.0033]**; loo +0.0079 [−0.0069, +0.0221] | KEEP_LCC (lccC), DROP_SAFE (loo); shipped for cost on Jerry's word | Paired seat-swapped duels of release 50 with lcc32 off against release 50 with it on, each judged alone: lccC 7,840 fresh deals on cloud (the stage applied on 14.7% of searched leads there), loo 3,920 deals on the M5 Ultra. The reads disagree; on cloud turning lcc32 off costs strength. Not measured on Fly, where the stage applied on 1–2% of non-exact leads (S91) and so is expected to cost less; no zero-cost claim. Latency: S91 on Fly, unthrottled CPU per play ×0.552 (0.2592 vs 0.4692 s), single-room decision p95 0.84–0.91 s vs 2.01–2.02 s; both arms throttle at the same minute of a two-room drain (Codex audit: lcc off cuts CPU, does not fix throttled serving). | — | archives `readouts/{lccC,loo,S91-fly-lccoff}/`; audit #1263 issuecomment-6673552894 |
| 19 | 50 | G3 Stage A value (`f4f4127e`) + FT1 card-play prior (`1fa201b2`) + B1a belief (`028131a0`) + belief bury worlds (`bbw`) | 49 | cbaf arm a **+0.0695** (one-sided 80% lower bound +0.0631); cbaC **+0.0618 [+0.0507, +0.0729]** | SCREEN_PASS, CONFIRMED | Paired seat-swapped duels against release 49 as served: cbaf 3,920 deals on the M5 Ultra, cbaC 7,840 fresh deals on cloud, each judged alone. Four changes at once; the only within-run attribution is cbaf's a − s, B1a over S58 on this stack, +0.0228 (97.5% CI [+0.0010, +0.0448]); FT2X4 in place of FT1 is UNRESOLVED (+0.0047) and not shipped. lcc32 stays on: loo (lcc32 off − on) +0.0079 [−0.0069, +0.0221], DROP_SAFE, the lcc decision deferred. Red team rtF (expert-budget Y vs this stack) −0.0433 [−0.0842, −0.0042], DEFENDER_AHEAD. 0 play, belief, bury and bury-belief fallbacks. Latency: +1.4% compute over release 49 on a cloud core (R50 speed profile); not timed on Fly; the half-budget duel hb50 (both sides at half the served budgets on cloud, a cloud-core proxy for Fly, not a Fly measurement): HALF_BUDGET_PASS +0.0520 [+0.0362, +0.0679] vs release 49 at half budget, 0 budget fallbacks on either side (#1171 issuecomment-6641693008, audit issuecomment-6641811291). | shengji.org: 2–1 in games, +0.057 [−0.203, +0.317] by round (70 rounds); by game about [−1.00, +1.08] (3 games), 11-06 (S106 pilot106) | cbaC #1171 issuecomment-6629156672; Codex audit 6629239690; cbaf 6637319197; archives `readouts/{cbaC,cbaf,rtF,loo}/`, `2026-11-04-r50-speed-profile/` |
| 18 | 49 | singleton challenger (`sc8`) + held-out lead confirmation at 32 (`lcc32`) | 48 | **+0.0270 [+0.0135, +0.0408]** combo3y; combo3yc **+0.0306 [+0.0167, +0.0441]** | DEV_PASS, CONFIRMED | Different instrument: paired seat-swapped head-to-head duels against release 48 as served, 3,920 fresh deals each, not the MC-LCB screen scale. Two rules at once; the increment over `lcc32` alone is +0.0102 [−0.0086, +0.0291] (independent runs), so sc8's share is unresolved. 0 play, belief and bury fallbacks. Latency: sc8 v107sc8lat QUALIFIED on perf; lcc32 on Fly (s71fly) leads p95 2.01 s unthrottled and self-limiting under throttle; the pair is not timed on Fly. | — | combo3y #1075 issuecomment-6475680068; combo3yc 6479431994; Codex audit 6480355443; s71fly 6469399580; v107sc8lat archive `readouts/v107sc8lat/` |
| 17 | 48 | S58 belief package (`42444515`, stored T) + `dtrx` + guarded greedy finish (`lgf lgfx lgfd2000`) + latency switches | 46 | **+0.0765 [+0.0571, +0.0958]**; r48confirm **+0.0843 [+0.0575, +0.1111]** | POSITIVE, CONFIRMED | Four changes screened as one recipe (no per-change attribution); 0 play and 0 belief fallbacks on both reads; v105lat QUALIFIED (play p95 0.566 s). | — | r48cloud #1075 issuecomment-6383298163; r48confirm 6384251320; v105lat 6384912469 |
| 15 | 46 | belief worlds (`whl whd bw`) + exact endgame D7/X7 (`ele ed7 xf7 xfcompactlevel`) + `vdef` | 45 | **+0.2167 [+0.1923, +0.2412]**; v92c **+0.2284 [+0.2046, +0.2521]** | POSITIVE, CONFIRMED | Three changes at once; the largest served gain. | Sol (actor-only) **+0.55 [+0.25, +0.90]** S47 | v92combo45 #707 issuecomment-6216352632; v92c 6221702452 |
| 14 | 45 | wide value-only bury, K=64 (`bwv`) | 44 | **+0.0488 [+0.0286, +0.0690]** | POSITIVE | One screen; width and chooser changed together. | — | v76bwv44 #707 issuecomment-6136852119 |
| 13 | 44 | value-guided declaration (`vd`) | 43 | **+0.0497 [+0.0379, +0.0615]** first-round; **+0.0352 [+0.0233, +0.0471]** later-round | POSITIVE | First decision owned beyond card play; 20/20 windows positive. | — | v70vd43, v71vd43lr |
| 12 | 43 | doomed-throw re-select (`dtr`) | 42 | −0.0004 [−0.0122, +0.0114] | spans zero: correctness fix | Re-selects the best remaining lead instead of the forced component. | — | v67dtrg #707 issuecomment-6080113005 |
| 11 | 42 | doomed-throw swap (`dts`) | 38 | −0.0002 [−0.0102, +0.0099] | spans zero: correctness fix | Failed bot throws −64%; replaced in 43. | — | v57dts #707 issuecomment-6026001554 |
| 10 | 38 | search rules `div` + `rc` + `tb` | 36 | **+0.0461 [+0.0242, +0.0681]** | CONFIRMED | Only in combination; each alone unconfirmed or inconclusive. | — | combo2 #676 issuecomment-5962364713 |
| 10 | 38 | + lead anchor `la` | div+rc+tb | +0.0106 [+0.0006, +0.0205] | POSITIVE (incremental) | Lower bound near zero; not a second confirmation. | — | v43cla #676 issuecomment-5965252288 |
| 9 | 36 | SMV3 outcome head (`491ee4bf`) | 30 | **+0.0393 [+0.0033, +0.0752]** | CONFIRMED | Gen-5 head, search unchanged; five windows, predeclared second read. | Sol (actor-only) +0.45 [0.00, +0.80] #355; 0.00 [−0.40, +0.35] S47<br>PT-Sol +0.30 [−0.20, +0.80] | v36a2 (first read v36a), #663 |
| 8 | 30 | hybrid-bury fix | 29 | not measured | correctness fix | Ended silent heuristic fallback on ~6% of banker burys. | — | #607 (#606) |
| 7 | 29 | policy/value search, soft head (`pv-search` W64/K8) | 28 | **+0.049 [+0.003, +0.095]**; card play **+0.086 [+0.042, +0.131]** | POSITIVE | Policy admits, value prices, no playouts; five windows. | Sol (actor-only) **+0.50 [+0.15, +0.90]**<br>PT-Sol +0.45 [−0.10, +0.95] | v34pv; #553, #588 |
| 6 | 28 | JS-M1 as one package | 27 | +0.006 [−0.016, +0.028] | spans zero: cost | One file is both prior and value net. | Sol (actor-only) +0.40 [0.00, +0.80]<br>PT-Sol −0.25 [−0.70, +0.15] | release-era archive |
| 5 | 27 | policy prior v2 | M1, paired | −0.0003 [−0.0017, +0.0012] | spans zero: cost | Bounds the tail above 1,000 legal actions. | Sol (actor-only) +0.30 [0.00, +0.65]<br>PT-Sol **−0.50 [−0.80, −0.20]** | release-era archive |
| 4 | 25/27 | M1 value net | release-24 package | **+0.021 [+0.004, +0.039]** | CONFIRMED | The one confirmed model gain of the shortlist era. | — | release-era archive |
| 3 | 22 | hybrid bury | heuristic bury | **+0.036 [+0.012, +0.060]** utility | POSITIVE | Research recipe; the served 2 s budget and fallback were not measured. | — | [bury report](docs_archive/value-guided-bury-dev-2026-09-08.md) |
| 2 | 22 | W32/K4 shortlist | MC-LCB | **+0.139 [+0.065, +0.217]** | POSITIVE | First learned win: model picks what to search, MC decides. | Sol (actor-only) **+0.65 [+0.35, +0.90]**<br>PT-Sol **−0.45 [−0.80, −0.10]** | release-era archive |
| 1 | pre-22 | MC-LCB report rule | `mc-strong` | **+0.338 ± 0.068** | CONFIRMED | The rule, not extra search: matched null −0.019 ± 0.068. | Sol (actor-only) **+0.60 [+0.30, +0.90]**<br>PT-Sol −0.30 [−0.60, 0.00]<br>shengji.org (`mc-s0-report-lcb`, today's code for that registry name): 0–1 in games, −0.400 [−0.761, −0.039] by round (25 rounds, one complete game), 11-06 (S107 pilot107) | release-era archive |

**Notes** (everything else is in the detail archive, `DEPLOY.md` and Atlas v2):

- **External benchmarks.** Reads from instruments outside the result column, each entry labelled by its
  instrument. None is on the MC-LCB screen scale or the duel scale, none is a ranking, and the instruments are not
  comparable with each other.

- **Sol (actor-only) and PT-Sol entries.** The frozen release recipe plays card play only,
  on common pre-buried roots, against the GPT-5.6 Sol LLM opponent (feedback ON), 10 deals × 2 mirrored roles = 20
  rounds per cell; bot-minus-Sol signed levels per round, deal-cluster bootstrap 95% CI. Actor-only Sol sees one
  seat's information; PT-Sol sees every hand. Not on the MC-LCB screen scale, not a ranking, and no claim about
  declaration or bury. Sol entries without a pointer are the #355 nine-policy panel (stage 1 SMV3 and M1-prior, issuecomment-6035429935;
  stage 2 the rest, issuecomment-6108337271; paired contrasts issuecomment-6117387014). Its frozen recipes: row 7 is
  the soft-head package `ccade130` served in releases 29–35, row 5 the M1 W32 + prior v2 shortlist, row 2 the original
  `fd6bb411` W32/K4 shortlist. Its baselines on the same deals: SmartBot −0.10 [−0.50, +0.20] / −0.70 [−0.95, −0.45],
  `mc-strong` +0.30 [−0.15, +0.70] / −0.60 [−0.90, −0.30], `mc` +0.20 [0.00, +0.55] / −0.35 [−0.80, +0.10].
  **S47** (#1085, readout #1087 issuecomment-6239589478) is a fresh 10-deal actor-only panel: release 46 +0.55
  [+0.25, +0.90], the frozen release-36 recipe 0.00 [−0.40, +0.35] on the same deals, paired release 46 − 36 +0.55
  [+0.10, +1.15]. The two row-9 reads use different deals and are not pooled; the 09-27 release-30 pilot and the
  feedback-OFF attempts are separate cohorts, kept on #355.

- **shengji.org entries** (S106, S107; Jerry's 11-05 authorization). Our bot holds seats 0 and 2 of a private
  shengji.org room, each seat in its own session, against two of the site's own 高级 (`dds`) bots in seats 1 and 3.
  The bot runs under the opt-in shengji.org rules profile (S105, #1310: kitty bonus 2 × the largest component of the
  last lead, a no-bid round plays no-trump). Each seat sees only its own hand, its own kitty as banker and the public
  play; the adapter strips the site's hidden-card fields before the bot sees a state, and a grep of every log for
  them found 0 hits. Pacing is human: at least 2 s per play and burial, 0.5 s per bid, one game at a time, no hint
  button. Each entry is our team's level change minus theirs per round (signed levels per round) over completed
  games, with a t-interval 95% CI (approximate t critical values) over rounds and, where computed, over games; rounds within a game are correlated,
  so the by-game interval is the more honest one. Samples are small, the opponent is one bot type and the deals are
  unpaired, so these are descriptive reads, not strength claims and not on the screen scale.
  - Row 24: RT4 (release 55's models in release 54's served configuration) with the adapter's pair+singles
    safeguards, which replace such a play by the bot's next-best legal play when an alternative exists (two site
    outages followed our pair+singles plays, 11-15 and 11-22); a forced pair+singles follow could still be played,
    and the follow safeguard changed during the full-game run. So not release 55 exactly as served, and the
    pooled numbers isolate no safeguard effect and compare no two releases head to head. Full games to A, 11-23 to 11-24: 11–0
    in completed games, 203 rounds, by round +0.50 [+0.35, +0.66], by game +0.65 [+0.35, +0.95]; as banker +0.96
    (133 rounds), as defender −0.37 (70 rounds). Five games that did not finish (adapter or site stops) are not
    counted; at their stop our team led in three and trailed in two. Source
    `~/shengji-archive/2026-09-13/readouts/shengji-org/rt4-full-1123/results_final.txt` and `results.json`.
    5-round games, 11-22 to 11-23: 9 games pooled, 45 rounds, by round +0.18 [−0.15, +0.50], by game [−0.25, +0.60];
    one game predates the lead safeguard, and the 8-game lead-safeguard subset is +0.23 [−0.13, +0.58] over 40 rounds
    ([#1263 issuecomment-7093521135](https://github.com/jerryyyu/shengji/issues/1263#issuecomment-7093521135);
    archive `~/shengji-archive/2026-11-23-sjorg-rt4/`).
  - Row 21: release 52 as served (bot name matched `/healthz`), 11-13 to 11-16: 8–3 in games, 233 rounds, by round
    +0.20 [+0.05, +0.35], by game [−0.09, +0.50]. The first three games are the pilot
    ([#1263 issuecomment-6869869578](https://github.com/jerryyyu/shengji/issues/1263#issuecomment-6869869578), 2–1,
    +0.110 [−0.154, +0.373] over 73 rounds); the pooled 11 are `~/shengji-archive/2026-09-13/readouts/shengji-org/r52-pooled/pooled11.json`.
  - Row 19: release 50 as served, 11-06: 2–1 in games, 70 rounds, +0.057 [−0.203, +0.317] by round, by game about
    [−1.00, +1.08] (`~/shengji-archive/2026-09-13/readouts/shengji-org/pilot106-r50/REPORT.md`).
  - Row 1: `mc-s0-report-lcb` (today's code for that registry name, not the August server byte for byte), 11-06:
    one completed game, lost, 25 rounds, −0.400 [−0.761, −0.039] by round, no by-game interval
    (`~/shengji-archive/2026-09-13/readouts/shengji-org/pilot107-mclcb/REPORT.md`).

- **46.** Components alone, never pooled: belief v86bw45 +0.1165 [+0.0914, +0.1416]; D7 + X7 v89dx7 +0.0439
  [+0.0307, +0.0570]; `vdef` v85vdef45 +0.0220, confirmed by v85c +0.0421 [+0.0252, +0.0590]. Banker share 71.4% vs
  51.9%, so the points margin is role-confounded. Belief fallbacks 0 of 356,238 records. Latency v93lat QUALIFIED:
  play p95 0.187 / p99 0.400 / max 2.404 s vs 0.154 / 0.177 / 0.348 s, peak RSS +48 MiB (#707
  issuecomment-6221489445). First-round deals only. Deployed via #1072 (main `ab6fd1b2`).
- **45.** Not confirmed on fresh seeds (Jerry shipped on the screen). Banker share identical (52.3%); the gain is in
  defending the bank (+1.309 points/round [+0.877, +1.741]). First-round deals only.
- **44.** First-round and later-round deals are separate populations, never pooled. On release 42: v68vd42 +0.0475,
  v69vd42c +0.0590 CONFIRMED.
- **42, 43.** DEPLOY-ELIGIBLE means not demonstrated negative, NOT noninferiority; harm of about −0.01 stays
  compatible.
- **38.** `la` alone +0.0138 [+0.0013, +0.0262] (five windows, exploratory).
- **36.** First read v36a +0.0361 [+0.0015, +0.0707]. The policy head alone beats the production head by +0.21 in
  paired duels while served head swaps sit within ±0.02: decoupling, not a ceiling (#663).
- **29.** Vs MC-LCB the search wins at W16–W64 (W64/K8 +0.187 [+0.144, +0.231]); W4 loses. The served read is a
  common-opponent summary-level estimate, not paired inference.
- **27–28.** JS-M1's owed fresh-seed read was −0.0159 [−0.0383, +0.0065] vs release 27, so 28 has no strength claim.
  M1 on fresh deals: +0.0212 [+0.0036, +0.0387].
- **22.** W32/K4 cost 3.53× wall, engineered to 2.849× bit-identically.

## Tried and not taken

Newest first; ten-window screens vs the named release as served unless noted, each read once and archived under
`~/shengji-archive/2026-09-13/readouts/`, with an Atlas v2 row. Inconclusive is not equivalence.

| change (vs) | read [95% CI] | why not taken | pointer |
|---|---|---|---|
| D6 + X6 exact endgame alone (45) | v87dx45 +0.0384 [+0.0278, +0.0491]; v87c +0.0345 | Superseded by D7 + X7 in the release-46 combo. | #707 issuecomment-6203794263; #1065 |
| declaration wait option `vdw` (45) | v82vdw45 −0.0003 [−0.0017, +0.0011] | Inconclusive. | Atlas v2 |
| two-stage bury scorer `bts` (45) | v81bts45 +0.0044 [−0.0035, +0.0123] | Inconclusive. | Atlas v2 |
| declare-ASAP instead of `vd` (45) | v80decl45 −0.0056 [−0.0236, +0.0124] | Inconclusive; `vdef` taken instead. | Atlas v2 |
| served bury inside the value declaration (45) | v79vdsb45 −0.0045 [−0.0084, −0.0007] | Resolved negative. | Atlas v2 |
| two-card bury swaps, K=128 (45) | v77bwv2r45 −0.0036 [−0.0088, +0.0016] | No gain over K=64; bury cost doubled. | Atlas v2 |
| policy-head first trick in the value leaf `lpft` (44) | v75lpft44 −0.0061 [−0.0145, +0.0022] | Inconclusive; not pursued. | #972 |
| model-free declare-ASAP `asap` (43) | v73asap43 +0.0507 [+0.0320, +0.0695] | `vdef` shipped instead; causal reading corrected. | #707 issuecomment-6117945099 |
| C12: rank-regret e8; + wide lead admission; val_ce e16 (42, five windows) | −0.0130 [−0.0458, +0.0198]; −0.0107 [−0.0480, +0.0266]; −0.0131 [−0.0437, +0.0174] | No demonstrated gain; C12 closed. | v63c12r/rwla/v; #663 issuecomment-6119248471 |
| adaptive worlds (42) | v61aw42 +0.0217 [−0.0048, +0.0482]; v62aw42c +0.0029 [−0.0257, +0.0315] | Not confirmed on fresh seeds. | #707 issuecomment-6057209540 |
| SMV3-SL4, rollout value labels (36) | v40a −0.0162 [−0.0600, +0.0275] | Inconclusive. | #663 |
| adaptive K16 on multi-card leads (36) | −0.0061 [−0.0303, +0.0181] | Inconclusive. | v41ak #676 issuecomment-5963808991 |
| PUCT on the SMV3 package (36, five windows) | package prior −0.417 [−0.463, −0.371]; uniform −0.894 [−0.928, −0.861] | Unpaired one-world-per-visit noise; closed. | #436 issuecomment-5962752743 |
| root-allocation pilot A6 (24 DEV roots) | — | Closed. | #436 issuecomment-5962069171 |
| search-mean head as the value function (30) | v36b −0.0523 [−0.0905, −0.0140] | Resolved negative. | #663 step 4 |
| more worlds beyond 64 | W128−W64 +0.024 [−0.034, +0.083]; W256−W64 +0.024 [−0.033, +0.081] | No gain resolved. | Atlas v2 |
| K16, bounded PUCT, learned continuations, adaptive allocation | each failed to clear zero vs its parent | No gain at large cost. | scaling page |
| warm-started generations as shortlist packages | v33 −0.007 [−0.038, +0.024] | Instrument ties 54–62% of deals. | release-era archive |

**Gen 5 retrains (2026-09-24 to 09-27).** Five one-variable retrains of the production head vs release 30, five
windows each (MDE80 ≈ 0.05): dropping the MC-LCB corpora was resolved negative (arm A −0.061 [−0.096, −0.025]);
restoring them, all corpora (496k deals), a warm start and the #649 policy-target units fix spanned zero (B +0.012,
C −0.003, D −0.018, F +0.010). Corpus volume, composition, warm start and policy targets are not levers at this MDE:
the served search uses the policy head only to admit, and the value head decides (#649, #650, #658).

**Exploitability, not established (#625, closed 2026-09-28).** Reweighting the search's 64 worlds by an opponent
model's likelihood of the observed plays is harmful: −0.249 [−0.273, −0.225] vs SmartBot. The opponent model was
right; the posterior collapsed to ~2 of 64 worlds and variance swamped candidate margins. A best response needs the
opponent inside the rollout continuation.

## Callable policy families

If this summary and `server/shengji/ai/registry.py` differ, the registry is authoritative.

| family | intended use | status |
|---|---|---|
| `heuristic` | Stateless legal baseline and stable Elo anchor. | Supported baseline, not production. |
| `smart`, `smart-v1`, `smart-v2` | Public-memory heuristics: card counting, boss/void inference, point flow, safe throws, ruff risk, bury and endgame rules. | Supported baselines and rollout policies; lineage stays source-bound. |
| `mc`, `mc-lite`, `mc-strong`, `mc-vstrong` | Determinized Monte Carlo at named work levels; `mc` is the source fallback, `mc-strong` (N=30) a historical rollback. | Supported. A legal sampler is not a calibrated belief model. |
| `mc-s0-*`, nulls, prefix policies | Frozen search/report experiments and matched controls. | Experiment/reproduction only unless `fly.toml` names one. |
| structured-bury, exact-endgame, point-banking, pair/throw and ballot variants | Mechanism-specific constructors; some stay outside the global registry to preserve evidence identity. | No production authority. |
| learned checkpoint policies (`rl`, V11, teacher, Direct-Q and successors) | Offline diagnostics, bounded proposals/rankers, or reviewed experiments. | Lazy/opt-in only; production serves only the `pv-search` package. |
| `mc-cwv-<ckpt8>-w<W>`, `mc-cwv-prior-<ckpt8>-w<W>` | One-ply search whose ENTIRE evaluator is the complete-world value net (`ai/cwv_policy.py`): production's ballot and sampler, every (candidate, world) afterstate over W worlds scored in one batch, argmax of the mean. The `prior` twin is the no-learning control (the training receipt's stratified prior as the value, in its own utility scale: PT0 integer levels for the `baselines` prior, exact terminals converted to match). Registered by `register_cwv_policies` or `SHENGJI_CWV_CKPT`; the checkpoint id is in the name, and a checkpoint whose encoder identity differs from `value_afterstate`'s is refused. | Dev screen only (`scripts/cwv_duel.py`, budget ladder 1x/3x/10x of production's wall). No strength claim; no production authority. |
| `mc-s0-report-lcb-x3`, `-x10` | MC-LCB with selection and report doses scaled together (N=90/R=900, N=300/R=3000): its own compute curve, the bar a learned arm must beat at each budget. | Reference arms only. |
| `mc-shortlist-<ckpt8>-w<W>` (`CWVShortlistBot`) | Every legal action ranked by the complete-world model over W worlds; K4 or K8 alternatives plus the incumbent go to full N30/R300 MC, so unlike `mc-cwv-*` the model does not replace the final evaluator. Registered by `register_cwv_shortlist_policies` or `SHENGJI_CWV_SHORTLIST_CKPT` so `make_bot` and `harvest/trajectory.py --policy` reach it; the entry point refuses anything that is not a `CWVShortlistBot` (`mc-cwv-<ckpt8>-w32` is the one-ply bot). | Production 22–28 (W32 play, hybrid bury, bounded heuristic fallback); since 29 a registered rollback (its keys stay in `fly.toml`). |
| `pv-search-<ckpt8>-w<W>-k<K>[-<rule tokens>]-r<recipe8>[-bury-hybrid-<id>]` (`PVSearchBot`, `PVSearchBuryBot`; `train/pv_search_policy.py`) | The policy/value search and its bury on the same package; registered by `register_pv_search_policies` when `SHENGJI_PV_CKPT` and `SHENGJI_PV_SHA256` are set, name derived from the environment. | PRODUCTION since 29; release 56 is the [production contract](#production-contract). Since release 53 a unified package (`SHENGJI_PV_UNIFIED_*`, `train/unified_serving.py`) adds `-ushare…-uvalue…-ureply…` and `-ufast` to the name; release 56's unified bury adds `-ubv`. |

Local: `SHENGJI_BOT=smart uv run shengji-server`. In code, always pass a deterministic seed:
`make_bot("mc-strong", seed=1234)` (from `shengji.ai.registry`).

## Search and heuristic behavior that survives

Governing conclusions only; old toggle grids are in Git history and their head-to-head rates are screening evidence.

- N=30 Monte Carlo clearly improved on the smaller base search; uniform N=60 did not. The conservative disjoint R=300
  report fold is the confirmed improvement; other confidence and allocation recipes added no winner.
- The heuristic incumbent remains candidate zero. Tractor-lock, point-shy near-tie handling, deterministic ballot
  order and exact work counters are policy identity.
- Public memory may use declarations, plays, voids, remaining-pair/run bounds, the actor-private hand, and the
  banker-private burial where applicable; never other hidden hands or a non-banker burial.
- Heuristics (safe-shuai, boss/pair/tractor, point flow, ruff risk, void building, endgame) are parents and
  diagnostics, not proof that every fallback is strong. Before patching a production quality gap, replay it and
  attribute it to legality, ballot, world sampling, continuation or value.

## Scaling and search insights

As of 2026-11-04; runs are on the scaling page (`docs/scaling_log/`), the search atlas and Atlas v2.

- **Offline loss does not order play.** The best CE played like the leader; the last shortlist data doubling bought
  −0.0036 CE and nothing in play; width and depth alone, DEEP8 and TOWER1 did not confirm. Encoder v2 was the one
  real encoder gain (v3–v5 nothing); warm-started generations were null as packages.
- **A better head alone is not a better served bot.** The head alone went from SmartBot-level (soft +0.052 [+0.039,
  +0.067]; JS-M1 −0.0137 [−0.0269, −0.0004]) to +0.24 vs SmartBot after the #649 fix, and SMV3's head beats the
  release-30 head by +0.21 in a head-only duel that sees the true hands; the served gain was +0.0393.
- **The soft target** (the search's own values) is the training ingredient with the largest point estimate.
- **The value head replaces playouts**; a T1 value cutoff beats terminal-level MC.
- **World count beyond 64, as tested, showed no resolved benefit** (offline 512 vs 64 worlds −0.0007 [−0.0022,
  +0.0008] per decision, board S2); changing how worlds are drawn did: belief worlds +0.1165 [+0.0914, +0.1416] vs
  release 45 (v86bw45). History legality alone was not an independently confirmed gain.
- **The tested K16 recipe showed no resolved gain over K8**, and the tested learned continuations and bounded PUCT
  lost or added nothing resolved at large cost. These rule out those recipes, not ranking or horizon work; any tree
  search keeps candidates on paired worlds (RL_PLAN "Search and teacher strategy" item 4).
- **Exact minimax pays in small endgames**: D7 + X7 +0.0439 [+0.0307, +0.0570] alone (≤ 7 cards). It is a different
  mechanism from a learned finite-horizon continuation; it motivates S35 but is no evidence that a learned boundary
  value works.
- **The first post-SMV3 retrains with confirmed served gains anchor on expert search or use all the data.** FT1,
  the expert-anchored prior, read m30yc +0.0162 [+0.0024, +0.0306] and G3 Stage A value + FT1 read g3dsc +0.0349
  [+0.0203, +0.0492], both fresh-seed confirmations vs release 49 as served. Fine-tunes of release 45's model on
  release-46 slices (C16 Stage 1, M21, M22, M24, M25) moved calibration, not picks, and are parked (board M24,
  M25). The belief retrains B1a and B1kc confirmed only inside the combo (cbaC, b1kcC); their increments over the
  combo alone are unresolved.
- **One model trained on all the data replaced three in play.** The all-data unified transformer (4.9M parameters,
  one joint pass over 22.1M rows of Y, x1a-teacher and release-50 self-play) in release 52's search confirmed
  +0.0521 [+0.0410, +0.0633] vs release 52 as served (release 53). Its offline gates (reply
  recall@4 +0.0130 over FT1, value mixture NLL −0.0285 against the served value net) passed while its belief
  calibration log-loss was worse than B1a's (0.9985 vs 0.9878); the duel decided, not the offline numbers.
- **The 500k-round retrain of the unified model confirmed against the served release.** RT4 (warm from the
  all-data model, one pass over RT2's mix plus every UT-GEN2 self-play row of the 500k-round cut) confirmed +0.0612
  [+0.0510, +0.0712] vs release 54 as served (S159; release 55). The step bundles more rows, newer generators and a
  second warm-start pass, so it does not isolate the data amount. Using the same 500k-round UT-GEN2 cut, with
  different initialization and replay, two separate duels against FT-200k read: RT4 (warm from the all-data model,
  replaying RT2's 39.76M rows) +0.0355 [+0.008, +0.064]; FT-500k (RT2 fine-tuned on the 28.77M cut rows alone) +0.008
  [−0.0185, +0.0345].
- Release 29's served read (+0.049) is below its card-play read (+0.086) with no measured cause; the deploy gate is
  the served design. Corpus seeds are decks and are excluded from screens per model.

Superseded since the 2026-09-22 version: "no head in the W64 family is shown superior" (contradicted by v36a2 and
by C11 epoch 9 over epoch 6, v54ep9c +0.0455 [+0.0079, +0.0831]); "worlds were the lever through 64" (it is world
quality); "learned continuations lose" is now scoped to the tested learned recipes (exact minimax at ≤ 7 cards is a
separate, positive result).

## Current scientific conclusions

- **Belief worlds are the largest single served gain so far** (v86bw45 +0.1165 [+0.0914, +0.1416] vs release 45,
  read alone). This does not show belief is the only bottleneck. S35 (hybrid) and S38 (horizon) are parked on their
  bars and ranking-aware training (M22) failed its gate; deeper lookahead (M31) stays open.
- **Components are not additive; the combo read is the decision.** Belief, D7 + X7 and `vdef` (+0.0421) were read
  alone, and `vdef` changes who banks (71.4% vs 51.9%), so release 46 was screened and confirmed as one policy.
- **DEV reads and screens measure different things.** Observed: the `vdef` head-to-head DEV duel read +0.115
  [+0.060, +0.175] (200 deals) where its screens read +0.0220 and +0.0421; separately, double-dummy probes (true hands,
  a different estimand) read D6 + X6 +0.256 [+0.170, +0.352] and S18 +0.064, where their screens read +0.0384 and
  +0.0071 (board S26, S29). No fixed conversion from either kind of DEV read to a common-control screen effect is
  established; DEV bars rank lanes and the screen decides.
- **The tested noise reductions did not confirm**: adaptive worlds (more worlds on close decisions) read +0.022 then
  +0.003, and 512 vs 64 worlds showed no resolved per-decision gain; a better world draw (belief) did. These test
  those recipes only.
- **Model-owned decisions move the result** where heuristics decided: declaration (44, `vdef` in 46) and bury (45).
  Successors: RL_PLAN "Planned work".

**Retired lanes** (full entries in the detail archive). None cleared a registered whole-game bar; reopen only on a
materially different axis, never as an unchanged or larger retry: global learned rankers, V11, Direct-Q and teacher
direct play (label fit did not transport); S4 point banking, S6 shuai sourcing, pair-aware continuations; T4 model
proposal (its widening control used 14.8% more worlds and 80.9% more searches, so it needs a three-arm attribution
test); BELIEF R4/R5 (the 21.40% Brier gain also appeared under permuted labels; `NO_PRIMARY_POLICY_SIGNAL`;
unrelated to the S17 belief served in 46) and the BELIEF V1/R3 resource failures (no learning verdict); privileged
teachers PT0 (small edge), PT1 (`1/208` mean C−B, with a governance caveat) and PT-Full (preserve posterior
ensembles); C0; the shortlist K8 (+0.08203 vs production, −0.05664 vs K4); Value-Afterstate V0
(`REFUSE_MECHANICS_OR_NEGATIVE_CONTROL`) and V1 P1 (`SELECT_NONE_NO_ACTION_ADVANTAGE`); the PT-Sol0/PT-Luna
planners (open-DEV mechanism evidence; batch4−compact1 −0.1058 [−0.2885, +0.0769],
[readout](docs_archive/runs-2026-08-01-to-09-14/luna_quality_gameplay_tranche1_result_20260906.md)); Value V2 D64 (`D64_DEV_SEALED`: shape
improved, scalar and action value worsened).

## Evaluation and identity rules

Every decision-bearing policy comparison binds:

1. exact source, policy names/classes, engine/native mode, and runtime;
2. ballot and incumbent identity;
3. sampler, continuation, objective, perspective, and deterministic seeds;
4. selection/report budgets and exact accepted-work counters;
5. mirrored roles/deals and the round/deal cluster as the uncertainty unit;
6. immutable population, split, artifact schemas, and terminal rule; and
7. a behavior/work-matched null that differs only on the proposed mechanism.

Elo pools, human agreement, individual decisions, offline loss, state regret and open-DEV screens prioritize
hypotheses. Strength requires a fresh mirrored whole-game comparison against the exact live champion. Confirmation is
Jerry's call per change (2026-10-13, in-session; recorded on
[#663 issuecomment-6142998363](https://github.com/jerryyyu/shengji/issues/663#issuecomment-6142998363)): a
positive screen can ship on his word, and a fresh-seed confirmation runs when he asks or when the effect is small
or borderline.

## Entry criteria for new scientific lanes

Moved from `BACKLOG.md` on 2026-10-03. A proposed lane enters the review queue only when it names:

1. the exact decision or prediction it changes;
2. the natural dose and the smallest effect worth detecting;
3. the candidate, the literal parent, and a behavior/work-matched null;
4. one frozen population/split and one terminal rule;
5. source, runtime and artifact identities, plus recoverability behavior;
6. one consolidated review surface; and
7. for any projected multi-hour run, one pre-launch DAG audit that proves there is no duplicate full-data
   integrity work, names worker/core utilization for every expensive stage, demonstrates checkpoint/recovery
   behavior, and identifies the cheapest learning-bearing result before fleet scale.

Run a cheap score-free census or rehearsal first when dose, runtime or candidate geometry is unknown. A rehearsal
proves mechanics, not efficacy; the rule that nothing scientific (seeds, thresholds, populations, terminal rules)
may be chosen from one is under [Change and deployment rules](#change-and-deployment-rules).

## Correctness and runtime boundaries

- Tied effective cards retain physical identity. Throws may be ruffed. Failed throws force the engine-selected
  component. Pair and follow obligations are engine facts, not heuristic preferences.
- The current sampler consumes public declarations, voids, remaining-pair/run bounds, hand sizes and actor-known
  burial once. Strict validity/support on named reservoirs does not prove posterior calibration or globally complete
  constructive dealing.
- Banker declaration pins must allow a declared card to be in the hidden burial when the rules permit it. Public
  failed-throw content is limited to what the engine actually broadcasts.
- `SHENGJI_FAST=1` routes through reviewed native kernels. Pure/compiled parity and bit identity are correctness
  gates; a speedup is not strength evidence.
- Production does not enable experimental posterior-changing sampler flags. Release 46's history-legal,
  belief-proposed worlds are the one posterior-changing sampler in production, admitted by its screen, confirmation
  and latency gate (ladder row 15).
- Factory seeds must reach every stochastic component. Caches use canonical keys and defensive copies. Inside
  scientific packets, short/zero-work evaluations refuse rather than silently fall back.
- Encoder identity includes semantics and transitive source bytes. Assets with private-kitty or other
  actor-visibility drift remain quarantined even when their tensor dimensions match.

## Operating constraints

Moved from `BACKLOG.md` on 2026-10-03.

- No test opening before a durable pre-test readiness artifact proves that training, calibration, curves and exact
  identities independently reopen.
- Expiry yields a sealed, explicitly truncated result at the best complete common epoch when the design permits it.
  It must not erase healthy learning or masquerade as convergence.
- Preserve reusable capture, reference, index, cache, checkpoint and calibration artifacts when their contracts
  permit exact reuse.
- Progress must expose completed/total units, percent, elapsed time, ETA, stage, worker identity and deadline
  headroom without exposing outcomes.
- Use diverse trump ranks and player/deal-disjoint human data. Human moves are behavior/proposal evidence, not
  strength labels.
- Keep facts, actor-private observations, probabilistic beliefs and privileged labels typed and separate.
  Actor-visible runtime bytes must be invariant to hidden-world twins.
- Negative and refused results remain evidence. Never delete them, retry a spent namespace, or convert a mechanism
  PASS into deployment authority.
- `HANDOFF_REVIEW.md` is closed: it has taken no markers since 2026-09-03 (#674). Grep it for a marker name rather
  than reading it whole. Verdicts live in PR review comments; chronology and current review asks on GitHub issues.

## Change and deployment rules

- Name the literal parent; “current,” “MC,” and “champion” are not identities.
- Review scientific source/freeze once, as one packet. Add another review only when the first finds a load-bearing
  defect or reviewed bytes materially change.
- Never use a rehearsal outcome to tune a frozen population, threshold, seed or terminal rule. Rehearsal proves the
  mechanics path only.
- Correctness fixes, throughput gains, larger corpora or better training loss enable a policy experiment; none
  counts as an AI win.
- No result may implicitly authorize merge, promotion, deployment, retry, test opening or a different policy. Those
  authorities are explicit and separate.

## Durable pointers

| topic | source |
|---|---|
| current queue and priority | GitHub: the board issue #1263, open issues and PRs (`BACKLOG.md` was deprecated 2026-10-03 and is a pointer stub) |
| active fleet, open investigations and exact review asks | `server/scripts/fleet_status.sh`, the board issue #1263 (its predecessors #1075, #707 and #679 are closed and hold the earlier history) and its topic issues (#663 model, #700 gameplay audit and search diagnostics, #676 search screens, #436 PUCT/allocation, #681 lead audit; the Sol benchmark #355 is closed), and the owning GitHub issue or PR (`HANDOFF_ACTIVE.md` was deleted, #674) |
| callable code | `server/shengji/ai/registry.py` |
| production config | `fly.toml` |
| model/belief/teacher design; research architecture and model lineage | `RL_PLAN.md` |
| immutable evidence and review corrections | `HANDOFF_REVIEW.md` authority markers (frozen to its markers, #674; verdicts and reviewer corrections are PR review comments; prose lives on GitHub issues; archived text in `docs_archive/handoff-review-*.md`) |
| engine/sampler contract | `server/tests/`, `incidents/` (ledger archived at `docs_archive/correctness-through-2026-09-22.md`) |
| performance and deployment | `DEPLOY.md`, issue #208 (the speed record is archived at `docs_archive/perf-through-2026-09-22.md`) |
| what each production change bought | [the ladder](#the-ladder-every-production-change-and-what-it-measured) |
| screen results since release 29 | `docs/atlas_v2/registry.json` (Atlas v2) |
| agent execution discipline | `AGENTS.md` (the daily routine is archived at `docs_archive/maintenance-through-2026-09-22.md`) |
| old policy/toggle ledger and long-form detail | Git history, `docs_archive/`, and [the 2026-10-16 detail archive](docs_archive/ai-policies-detail-through-r46-2026-10-16.md) |
