# Sheng Ji (升级 / Tractor)

**Play it now: https://shengji.fly.dev** — solo vs bots or share a room code
with friends (phones: landscape).

The classic Chinese partnership trick-taking game: Python rules engine, Monte
Carlo AI guided by a learned model, FastAPI multiplayer server, and React web UI
with Mandarin voice announcements.

## The production bot

**Live: release 56** (since 2026-12-05, Fly v200; [DEPLOY.md](DEPLOY.md#current-production) has the record
and rollback). It is release 55 with the RT5 A unified model, retrained on the 500k-round release-55 self-play
corpus, plus the unified model's value scoring the bury (`ubv`); the declaration is unchanged. It measured
+0.04745 levels/round [+0.03737, +0.05727] against release 55 as served over 7,840 fresh paired deals (rt5c,
M5 Ultra). New duels and screens compare against release 56 as served.

How the bot plays: one unified transformer reads the public history once per decision; that forward gives the
belief that draws 64 hidden-hand worlds and the prior that admits 8 candidate plays; its readout scores the
leaves it covers (same-trick, nonterminal) in every world, the served evaluator scores the other positions, and
the readout ranks the replies that finish the trick; at 7 cards or fewer an exact endgame search
takes over. The model owns declaration, bury and card play (its readout scores the bury since release 56; the
declaration still uses the G3 value model); the heuristic is the anchor and the fallback.

Earlier releases, newest first (full history in [DEPLOY.md](DEPLOY.md) and [AI_POLICIES.md](AI_POLICIES.md)):

- **55**: release 54 with the RT4 unified model, retrained on RT2's data mix plus 500k rounds of UT-GEN2 self-play; the rollback target.
- **54**: release 53 with the bury budget at 3 s.
- **53**: the all-data unified model in four slots of release 52's search (belief, root prior, leaf values, replies), on a fast readout path.
- **52**: release 51 plus the combo51 search rules (elt, elm, els1600, wht, rcec).
- **51**: release 50 with the lead confirmation (lcc32) off, cheaper to serve at a small measured cost.
- **50**: G3 value, FT1 card-play prior, B1a belief and belief-drawn bury worlds (bbw).
- **49**: two lead rules, the singleton challenger (sc8) and the lead confirmation (lcc32).
- **48**: the S58 belief package, dtrx and the greedy-finished value leaf (lgf).
- **46**: belief-model worlds, the exact endgame at 7 cards and value-guided first-round declaration.
- **45**: the SMV3 outcome-head package in the policy/value search, with the div, rc, tb, la and dtr search rules and the wide value-only bury.

<img src="docs/visuals/decision-steps.svg" alt="One decision, four steps, with one recorded decision from the release 53 smoke as the example: a bot leading with 7 cards left. The numbers are real; the shades, tiles and tree shape are illustrative. Step 1, belief: one forward of the unified transformer on the public history returns each card&#39;s odds of being in each of the 4 hands, drawn as a small heatmap; 64 deals are sampled from it, drawn as tiles, all consistent with earlier play. Step 2, prior: no new forward; the same trunk&#39;s policy head scores every card; the 24 legal plays are drawn as bars and the top 8 are admitted, the ace of hearts and the pair of aces of hearts first at log-odds −0.43. Step 3, value: the unified readout scores each of the 8 plays in each of the 64 deals, 512 rows, 192 of them from the decision&#39;s memo, drawn as an 8 by 64 heatmap with a row-mean column; the best average was the three of diamonds at 1.350. Step 4, endgame: with 7 cards or fewer, no model is called and each deal is solved exactly by a game tree with all hands face up and pruned branches, and the per-deal results are averaged; it switched to the pair of aces of hearts, 1.469 against 1.422 for the three of diamonds. The bot played the pair of aces of hearts in 0.17 seconds. One unified transformer gives the belief, the prior, the leaf values and the reply ranking; all models run in NumPy on the server CPU, with a 3 second budget per play; the trump call and the bury use the G3 value model." width="100%">

### How the search works

<img src="docs/visuals/search-pipeline.svg" alt="How the search works, release 56, as five stages left to right. 1, belief sampling: the unified model&#39;s belief head (bw) turns the public history into each hidden card's holder probabilities, masked to the holders the public facts allow; 64 worlds are kept; drawn worlds are rejected by the history tests whl, whd, wht, rc and rcec, applied to the first 512 draws; the plain sampler fills any shortfall after 2,560; belief preparation over 0.25 s or an error falls back to the Monte Carlo sampler. 2, candidates: up to 4,000 legal plays, ranked by the mean card log-odds of the prior head, read from the belief&#39;s trunk forward; 8 are admitted, the heuristic's play first, at most 2 per shape (div), la on a weak single lead, sc8 probing singles on 8 worlds when a hand has more than 7 cards. 3, value pass: the trick is finished by greedy replies, each the best of the unified readout&#39;s top 4 follows and the heuristic&#39;s (lgf, lgfx, lgfd2000); the unified readout scores the covered same-trick nonterminal leaves of the 512 and the served evaluator the other positions, as expected signed levels; plays within 0.02 are separated by trick points (tb); dtr and dtrx handle refused lead throws. 4, exact endgame at 7 cards or fewer a hand: partnership minimax with alpha-beta and a transposition table in each world, averaged (ele, ed7, xf7); the lead solves its own first trick (elm), replaces the value pass's lead only on a strictly higher mean (elt) and stops by 1.6 s (els1600). 5, choose: the best mean wins; past the budget or on any error the bot plays the heuristic's choice. A 3 second budget timeline: the heuristic decides first, belief preparation up to 0.25 s, the exact lead stage starts only in the first half, lgf stops at 2 s, both exact stages stop by 80 percent (2.4 s). Side lanes: declaration scores each option and passing on 64 deals, each with the heuristic's bury and first trick, and replaces the heuristic only if strictly higher (vd, vdef); the bury scores up to 64 candidate kitties on 32 belief-drawn worlds within 3 s, with the unified readout from the banker's first lead (bwv, bbw, ubv)." width="100%">

One card-play decision left to right, with the 3 s budget beneath and the declaration and bury lanes beside it; the
rule codes are listed below.

### The models

<img src="docs/visuals/models.svg" alt="The models. Unified, the RT4 unified model e2951d35, a transformer with 4.9M parameters: history tokens through a causal 4-layer encoder (width 192, 4 heads); 54 card queries cross-attend through 4 layers, then one card self-attention layer; a public-feature MLP (256) over 1,111 features is added, giving 54 card states from one trunk forward per decision; a 3-block readout reads them with each leaf&#39;s 9 count planes and 12 trick scalars; four outputs: belief 54 by 4 holder odds, root prior 54 card log-odds, leaf value over 204 outcome classes and reply ranking 54 log-odds; warm-started from the all-data unified model 97c07be8, one joint pass over RT2&#39;s 39.8M-row mix plus 500k rounds of UT-GEN2 self-play, then a polish; used for the play and bury worlds, the candidates, the leaf values and the greedy-finish replies. Value, G3 Stage A f4f4127e, a residual MLP with 620k parameters: 833 inputs (561 public, 5 by 54 deal counts, 2 perspective), stem to 165, 4 residual blocks (LayerNorm, 330-wide ReLU, back to 165), LayerNorm and ReLU, 204 outcome classes giving the expected signed level; cross-entropy on 200k Y self-play rounds, warm from SMV3; used for the declaration, the bury, terminal leaves and fallbacks. Prior, FT1 1fa201b2, the same residual MLP with a 54-card policy head, fine-tuned toward about 37.8k expert-search labels; the play prior through release 52, now bound for any reply the readout leaves. All trained in PyTorch, exported to .npz and run in NumPy on the server CPU; the fast path uses a fused stem and a per-decision row memo; on Fly a release 53 play took p95 0.829 s with one game running." width="100%">

The networks behind the search, each with its shape, training and callers, as of release 55: the unified model plays the
cards, G3 Stage A and FT1 stay for the declaration, the bury and fallbacks. Release 56 swaps RT4 for RT5 A and moves
the bury's scoring to the unified readout (`ubv`); the figure is not yet redrawn for it. Fly decision latency:
[docs_archive/deploy-rollback-records-r45-r54.md](docs_archive/deploy-rollback-records-r45-r54.md#latency).

Rule tokens used in the figures and tables:

- **div**: diversify candidates (at most 2 of the same shape)
- **rc**: keep only worlds where this round's refused throws stay refusable
- **rcec**: record each refused throw after every committed play, not only on the bot's own turns (release 52)
- **la**: lead anchor: on a weak-single lead, admit the strongest pair/tractor as candidate zero
- **tb**: tie-break near-equal moves by points won this trick
- **dtr**: drop a lead throw the engine would refuse in every world
- **vd**: value-guided trump declaration
- **vdef**: in round 1, consult the value head at every declare chance
- **whl / whd**: sampled worlds must be consistent with every earlier follow (history-legal)
- **wht**: sampled worlds must also leave every earlier accepted throw unrefusable (release 52)
- **bw**: hidden hands proposed by the belief model (the unified model's belief head since release 53; B1a in releases 50–52, S58 in 48 and 49, S17 in 46)
- **ele / ed7 / xf7**: exact endgame search for leads and follows at ≤7 cards
- **elt / elm / els1600**: the exact lead keeps the baseline lead unless strictly better, solves its own first trick by minimax, and stops at 1.6 s (release 52)
- **bwv**: wide value-only bury (64 candidate kitties)
- **dtrx**: dtr never overrides a complete exact lead stage (release 48)
- **lgf / lgfx / lgfd2000**: finish the trick with greedy replies before the value pass; skip it where an exact stage is eligible; stop it past 2 s (release 48)
- **bbw**: the wide bury scores its candidate kitties on belief-drawn worlds (release 50)
- **ubv**: the unified readout scores the wide bury's candidate kitties from the banker's first-lead frame (release 56)
- **sc8**: singleton challenger: a single the policy left off the ballot can take its last slot (release 49)
- **ushare / uvalue / ureply / ufast**: the unified model's slots: one trunk forward for the belief and the root prior, its readout for the leaf values and the greedy-finish replies, read through the fast path (a fused stem and a per-decision row memo) (release 53)
- **lcc32**: lead confirmation: screen extra leads up to a 32-action total budget on the base worlds, then confirm at most two challengers on fresh worlds before replacing the served lead (releases 49 and 50); off since release 51

<img src="docs/visuals/release-ladder.svg" alt="Step chart, release by release, of each served change's measured step against its own comparator, in signed levels per round, with a 95% confidence-interval whisker on each step; the line adds the steps up as an arithmetic index, which is not a measured or calibrated strength gap. Line style marks the instrument: dotted before release 29 (other instruments), solid for MC-LCB common-control screens from release 29 to 48, dashed for paired head-to-head duels from release 49. Callouts: release 22, +0.14, policy shortlist; release 25/27, +0.02, value model; release 29, +0.05, policy plus value search; release 30, not measured (hybrid-bury fix), a hollow zero-height marker; release 36, +0.04, measured against release 30; release 44, +0.05, value-guided declare on first-round deals; release 46, +0.23, belief plus exact endgame; release 50, +0.06, new value, prior and belief (trained on 200k rounds); release 51, −0.01 on cloud, where the Ultra read, +0.008, disagrees; release 52, +0.04, search rules; release 53, +0.05, the unified model; release 54, not measured (bury 3 s), a hollow zero-height marker; release 55, +0.06, the 500k-round retrain; release 56, +0.05, RT5 retrain plus unified bury, measured against release 55." width="100%"> <!-- claim-ok: historical ladder alt text; each step names its own comparator -->

**Served results** (signed levels per round, 95% CI; each row names its method: indirect contrasts through a common MC-LCB control unless the row says paired duels):

| change | against | result | reading | External benchmarks |
|---|---|---|---|---|
| the RT5 A unified model plus the unified bury, ubv (release 56; paired head-to-head duels) | release 55 | confirmation +0.04745 [+0.03737, +0.05727] (rt5c, 7,840 fresh deals); screen +0.0531 [+0.0388, +0.0673] (3,920 deals, Mac mini) | CONFIRMED, M5 Ultra; Fly timing PASS on all five bars (performance-1x guests, one game); Fly strength not measured | none run on release 56's models |
| the RT4 unified model, the 500k-round retrain (release 55; paired head-to-head duels) | release 54 | confirmation +0.0612 [+0.0510, +0.0712] (S159, 7,840 fresh deals); no screen vs release 54 (DEV: R4H +0.0689 [+0.0546, +0.0834] vs release 53's unified model) | CONFIRMED, M5 Ultra; Fly timing 0.993× release 54 with one game; Fly strength not measured | shengji.org (RT4 with adapter safeguards that changed during the runs; pooled, no safeguard effect isolated): full games to A 11–0 in completed games (5 unfinished games not counted), +0.50 [+0.35, +0.66] by round (203 rounds), +0.65 [+0.35, +0.95] by game (11 games), 11-23 to 11-24 (S106); 5-round games pooled +0.18 [−0.15, +0.50] by round (45 rounds, 9 games, one before the lead safeguard; the 8-game lead-safeguard subset +0.23 [−0.13, +0.58] over 40 rounds), 11-22 to 11-23 ([S106](https://github.com/jerryyyu/shengji/issues/1263#issuecomment-7093521135)) |
| bury budget 3 s (release 54) | release 53 | not measured | configuration change, no strength claim; on a Mac mini no bury reached the old 2 s deadline (#1605) | — |
| the all-data unified model in four play slots (release 53; paired head-to-head duels) | release 52 | screen +0.0573 [+0.0422, +0.0728]; confirmation +0.0521 [+0.0410, +0.0633] (7,840 fresh deals) | SCREEN_PASS and CONFIRMED (UT-alldata-screen, UT-alldata-confirm), M5 Ultra; Fly timing 0.992× release 52 with one game; Fly strength not measured | — |
| combo51: elt + elm + els1600 + wht + rcec (release 52; paired head-to-head duels) | release 51 | screen +0.0418 [+0.0332, +0.0506]; confirmation +0.0438 [+0.0381, +0.0497] (7,840 fresh deals) | SCREEN_PASS and CONFIRMED (combo51, combo51C), M5 Ultra; Fly strength not measured | shengji.org: 8–3 in games, +0.20 [+0.05, +0.35] by round (233 rounds), [−0.09, +0.50] by game (11 games), 11-13 to 11-16 ([S106 pilot](https://github.com/jerryyyu/shengji/issues/1263#issuecomment-6869869578), [pooled](https://github.com/jerryyyu/shengji/issues/1263#issuecomment-7093521135)) |
| lead confirmation off (release 51; paired head-to-head duels, lcc off − on inside release 50) | release 50 | lccC −0.0133 [−0.0232, −0.0033] (confirmation, cloud); loo +0.0079 [−0.0069, +0.0221] (M5 Ultra) | KEEP_LCC (lccC) and DROP_SAFE (loo): the reads disagree; shipped for CPU (Fly ×0.552 per play, S91) on Jerry's word; Fly strength not measured | — |
| G3 Stage A value + FT1 prior + B1a belief + bbw (release 50; paired head-to-head duels) | release 49 | screen +0.0695 (one-sided 80% lower bound +0.0631); confirmation +0.0618 [+0.0507, +0.0729] | SCREEN_PASS and CONFIRMED (cbaf arm a, cbaC); four changes at once; AI_POLICIES ladder row 19 has the one within-run attribution | shengji.org: 2–1 in games, +0.057 [−0.203, +0.317] by round (70 rounds); by game about [−1.00, +1.08] (3 games), 11-06 (S106 pilot106) |
| sc8 + lcc32 (release 49; paired head-to-head duels, not the MC-LCB scale) | release 48 | +0.0270 [+0.0135, +0.0408]; confirmation +0.0306 [+0.0167, +0.0441] | DEV_PASS and CONFIRMED (combo3y, combo3yc) | — |
| S58 belief + dtrx + guarded greedy finish (release 48) | release 46 | +0.0765 [+0.0571, +0.0958]; confirmation +0.0843 [+0.0575, +0.1111] | POSITIVE and CONFIRMED (r48cloud, r48confirm) | — |
| the combo (belief worlds + D7/X7 exact endgame + vdef) | release 45 | +0.2167 [+0.1923, +0.2412]; confirmation +0.2284 [+0.2046, +0.2521] | POSITIVE and CONFIRMED (v92combo45, v92c) | Sol (actor-only) +0.55 [+0.25, +0.90] (S47)<br>PT-Sol pending (S47-PT) |
| wide value-only bury K=64 (release 45) | release 44 | +0.0488 [+0.0286, +0.0690] | POSITIVE, one ten-window screen on first-round deals, not confirmed (v76bwv44) | — |
| value-guided declaration (release 44) | release 43 | +0.0497 [+0.0379, +0.0615] first-round; +0.0352 [+0.0233, +0.0471] later-round | POSITIVE in both populations, ten windows each (v70vd43, v71vd43lr) | — |
| doomed-throw swap / re-select (releases 42, 43) | release 38 / 42 | interval spans zero | correctness fixes, no strength claim | — |
| div + rc + tb | release 36 | +0.0461 [+0.0242, +0.0681] | CONFIRMED, ten fresh windows (#676) | — |
| + la | div + rc + tb | +0.0106 [+0.0006, +0.0205] | POSITIVE incremental (not a confirmation): small, ten windows, lower bound near zero (#676) | — |
| SMV3 outcome head (release 36) | release 30 | +0.0393 [+0.0033, +0.0752] | predeclared confirmation (#663) | Sol (actor-only) +0.45 [0.00, +0.80] (#355); 0.00 [−0.40, +0.35] (S47)<br>PT-Sol +0.30 [−0.20, +0.80] (#355) |
| policy/value search (release 29) | release 28 | +0.049 [+0.003, +0.095] | five windows; card play +0.086 [+0.042, +0.131] | Sol (actor-only) +0.50 [+0.15, +0.90] (#355)<br>PT-Sol +0.45 [−0.10, +0.95] (#355) |

The External benchmarks column collects reads from instruments outside the screen, each labelled in its cell.
None of them is on the screen scale, and none of them ranks the releases
([details](AI_POLICIES.md#the-ladder-every-production-change-and-what-it-measured)).

- **Sol (actor-only) and PT-Sol.** The release's recipe plays card play only against the GPT-5.6 Sol LLM opponent,
  on 10 deals × 2 mirrored roles. Actor-only Sol sees one seat's hand; PT-Sol sees every hand. Each entry is bot
  minus Sol in signed levels per round, with a deal-cluster 95% CI.
- **shengji.org.** Our bot holds seats 0 and 2 of a private room on shengji.org against two of the site's own 高级
  bots, under the shengji.org rules profile (kitty bonus 2 × the largest component of the last lead, a no-bid round
  plays no-trump). Each of our seats sees only its own hand and the public play, never the site's hidden-card
  fields; plays and burials wait at least 2 s. Entries are our levels gained minus theirs per round, with a
  t-interval 95% CI over rounds, using approximate t critical values; rounds within a game are correlated, so the by-game interval is the more honest
  one. Samples are small (3 to 11 games), the opponent is one bot type, and the deals are not paired, so the
  entries are descriptive. The RT4 games ran with adapter safeguards that replace a pair+singles play by the
  bot's next-best legal play when an alternative exists (the site went down twice after such plays) and changed
  during the runs, so they do not measure release 55 exactly as served and isolate no safeguard effect. MC-LCB's single game, −0.400 [−0.761, −0.039] over 25 rounds, is on the ladder's row 1.

The exact contract, the caveats on these reads, what was tried and not taken, and every earlier release:
[AI_POLICIES.md](AI_POLICIES.md#production-contract) and its
[ladder](AI_POLICIES.md#the-ladder-every-production-change-and-what-it-measured).
Rollback and gates: [DEPLOY.md](DEPLOY.md). Every screen: [Atlas v2](docs/atlas_v2/registry.json).
Open work: the board issue (see AGENTS.md) and [RL_PLAN.md](RL_PLAN.md#planned-work).

## How a strength change ships (current workflow)

<img src="docs/visuals/how-a-change-ships.svg" alt="How a change ships: idea, DEV test with a predeclared bar, screen duel of 3,920 seat-swapped deals, confirmation duel of 7,840 fresh deals, latency gate on one core, reviewed release PR with green CI, deploy on Jerry&#39;s word, Fly check. Inside one duel, the candidate plays the served release head to head, each deal twice with the seats swapped; example cbaC, a confirmation of the release-50 candidate: +0.0618 [+0.0507, +0.0729] levels per round vs release 49 as served, CONFIRMED because the mean is at least +0.005 and the 95% lower bound is above zero." width="100%">

Screens and confirmations are paired, seat-swapped head-to-head duels against the served release (release 56):
each deal is played twice with the seats swapped, and the read is signed levels per round with a deal bootstrap.
A screen of 3,920 deals passes when the mean is at least +0.005 and the one-sided 80% lower bound is above zero; a
screen pass earns a 7,840-deal fresh-seed confirmation (mean at least +0.005, 95% lower bound above zero) or a
place in a combination. Release still needs the confirmed duel, Fly timing and Jerry's word. The rules and their pass rates:
[RL_PLAN.md](RL_PLAN.md#operating-modes-rigor-tiers) ("Duel bar"). The ten-window screens through 2026-10-25 used the
older instrument: candidate and release each played the same fixed MC-LCB control over ten 520-cluster windows,
and the result was the difference. Rows of the ladder come from different eras and instruments, so read each alone.

## Quick start

```bash
# 1. Build the frontend (once, or after UI changes)
cd web && npm install && npm run build && cd ..

# 2. Run the server (serves the built UI at http://localhost:8000)
cd server && uv sync && uv run shengji-server
```

Open http://localhost:8000, create a room, add 3 bots (or share the room code
with friends on your network), and start. For frontend development, run
`npm run dev` in `web/` (Vite on :5173, talks to the server on :8000).

Tests: `cd server && uv run python scripts/test_checkout.py --engine pure -- -q`.
The entrypoint anchors imports to its own checkout, prints the source and engine,
and checks both before pytest starts. It also works with a shared environment's
Python from another working directory; pass the absolute script path. Use
`--engine compiled` after building that checkout's extension; missing native
code fails instead of silently counting pure coverage. Pure mode unsets
`SHENGJI_FAST` (setting it to `0` is not sufficient).

For a small, model-free producer-to-consumer diagnostic rehearsal:
`uv run python scripts/test_checkout.py --engine pure -- -q tests/test_m9_readout_persistence_roundtrip.py`.
This exercises synthetic collection, persisted panels and final summarization;
it is not a real-model qualification or scientific run. Frontend checks:
`cd web && npm ci && npm run lint && npm test && npm run build` (from repo root).
Headless bot-vs-bot evaluation: `uv run python -m shengji.ai.env`.

## Rules implemented (standard 4-player, 2 decks)

- Teams 0+2 vs 1+3 climb levels 2 to A; the banker team's level is the trump rank.
- Live dealing: anyone may declare mid-deal by revealing trump-rank card(s).
  A pair beats a single; a joker pair declares no-trump and beats both.
  A short grace window allows over-declarations. With no declaration, trump
  is flipped from the kitty. The first round's first declarer becomes banker.
- Banker takes the 8-card kitty and buries 8.
- Pairs, tractors (consecutive pairs, trump-aware adjacency incl. rank cards
  and jokers) and throws (甩牌); an invalid throw is forced down to its lowest
  component.
- Follow suit with matching count; pairs must cover pair leads; a tractor lead
  obliges an in-suit tractor of that length if you hold one; a void hand may
  trump with a shape-matching play.
- Points: 5s=5, 10s/Ks=10 (200 total). Attackers win at 80; taking the last
  trick multiplies kitty points by 2 × the size of the winning play.
- Scoring: attackers at 0 give the banker +3, under 40 +2, under 80 +1;
  attackers at 80+ take the deal and gain (points−80)/40 levels. A game is
  won by **defending** at level A. A room then plays on: the winning team
  scores a game and both teams restart at the room's starting level, which the
  host picks before the first deal.

House rules (v1): throws are checked against all three other hands with no
10-point penalty; pair obligations for multi-component throws use the
pair-count rule.

## Layout

```
server/shengji/engine/   cards, combos (tractor decomposition), legality, round, game
server/shengji/ai/       policies: heuristic.py, smart.py + memory.py (card-counting
                         heuristic), mcbot.py (the Monte Carlo search), cwv_numpy.py
                         (the Torch-free package runtime), refusal.py (refusal-aware
                         world sampling), registry.py (SHENGJI_BOT names are derived
                         from the fly.toml env, never hand-written)
server/shengji/train/    pv_search_policy.py + policy_value_search.py (the served play
                         search, value declare and wide bury), cwv_bury_policy.py (hybrid
                         bury), the shortlist-era bots, screens
server/shengji/rl/       encoders, action enumeration, the value/policy model, trainer
server/shengji/harvest/  self-play trajectory corpora (the training data)
server/shengji/eval/     diagnostic panels, readers and the tactical fixture runner
server/shengji/api/      FastAPI WebSocket server (rooms, bots, per-seat state)
server/scripts/          export_cwv_numpy.py, cwv_serving_gate.py, cwv_serving_smoke.py,
                         replay.py, xray.py
server/tests/            unit tests + randomized self-play soak tests
web/                     React + TypeScript UI (Vite)
PROTOCOL.md              WebSocket protocol contract
```

The engine is authoritative and UI-free; the server maps card instance ids to
codes per seat so hidden information never leaves the server.

## Other policies in the registry

- `mc-s0-report-lcb`: the bare MC-LCB search; the common control of the ten-window screens through
  2026-10-25 (duels have no common control) and the deep rollback.
- The shortlist-era packages (releases 22–28): registered rollbacks (order in [DEPLOY.md](DEPLOY.md)).
- `smart` and `heuristic`: the hand-written baselines.

Closed lanes (PUCT with the heads, root allocation, the BELIEF and privileged-teacher
teachers, direct-Q, Suphx O0) are lessons in [AI_POLICIES.md](AI_POLICIES.md) and
[RL_PLAN.md](RL_PLAN.md), not policies. The G1 grid trunk, a served null in gen 4, came back as the
C14 training run, which closed inconclusive (v96c14e11); the open rows are on the board (RL_PLAN "Planned work").

## Debugging & analysis tools

- `scripts/replay.py` — render any room log (`logs/<ROOM>.jsonl`) as a full
  transcript with all hands.
- `scripts/xray.py` / the in-game X-ray (press `x`; the server must start
  with `SHENGJI_DEBUG_XRAY=1` and `SHENGJI_DEBUG_TOKEN`, so it is off in
  production) — what the bot sees and would play from any position,
  on an isolated snapshot (the live bot's RNG is untouched). It decodes
  shortlist-era records (W32 nominations, MC selection estimates, the report-gap
  decision). For the pv-search bot it shows the pick and the bot's memory, not
  the admitted candidates' value means.
- `scripts/fetch_fly_logs.sh` — stage, validate, refresh and hash prod logs.
- `python -m shengji.rl.human_shards` — build a replay-audited human play/bury
  corpus (raw human choices are proposal data until counterfactually validated).

## Project docs

| file | what it holds |
|---|---|
| `AI_POLICIES.md` | production contract, measured policies, evidence and lane rules |
| `RL_PLAN.md` | research plan, key learnings, measurement rules |
| `DEPLOY.md` | release records, rollbacks, gates |
| GitHub issue #1263 + topic issues | the live investigation board and work queue (predecessors #1075, #707, #679, closed) |
| `docs/atlas_v2/` | every screen since release 29 and the era's models (`registry.json`) |
| `docs/scaling_log/` | models with their offline metrics through 2026-10-02; engine and search speed (with issue #208). Later models (C15, S58, FT1, G3 Stage A, B1a, the unified models) are in Atlas v2's models table |
| `docs/EXTERNAL_SSD.md` | what lives on the external SSD (corpora, backups) and its rules |
| `incidents/` / `server/tests/` | postmortems; the validation suite |
| `AGENTS.md` | execution discipline and agent orchestration |
| `HANDOFF_REVIEW.md` | frozen authority markers (#674) |
| `PROTOCOL.md` / `web/README.md` | wire protocol; client architecture |
| `BACKLOG.md` | deprecated; see #1263 |
| `docs_archive/` | compacted history: closed lanes, old designs, rotated ledgers |

Top-level documents hold only current project, operational or durable contract
surfaces. Completed one-off specs are summarized in their owner and moved to
`docs_archive/`.
