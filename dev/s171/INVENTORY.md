# S171: hand-coded rules in release 55's served decision path

Scope: every place where a rule, threshold or non-learned scorer makes or shapes a decision of
release 55 as served (`fly.toml [env]`, built by `eval/served_config.build_served_bot`). The RT4
unified slots (belief, root prior, own-trick value, reply prior) and the exact solver are not
counted. Paths are under `server/shengji/`. "On" means the flag is on in `fly.toml`.

Binding rates come from the pilot census (`census.py`, see the PR table) where it measured them,
from `DEPLOY.md` where cited, and are otherwise marked "guess". Cost: S = a flag or small change,
M = a new stage or a retune with a screen, L = a new model or head.

## Correction to the board row

The anchor, declare and bury heuristic is `ai/heuristic.HeuristicBot`, SmartBot's base class, not
SmartBot itself. The class chain is `PVSearchBot -> PolicyValueBot -> PolicyWorldBot(HeuristicBot)`,
and the anchor is `HeuristicBot.decide_play(self, rnd, seat)` (`train/pv_search_policy.py:4889`).
SmartBot's own rules reach a served choice only through the bury ballot generator (`ai/smart.py:114-134`,
via the `mc-s0-report-lcb` source bot). The four board sites otherwise match the code.

## Inventory, ranked by expected strength per unit cost

| rank | id | site (file:line) | what it decides | how often it binds | replacement | cost |
|---|---|---|---|---|---|---|
| 1 | D1 | `train/pv_search_policy.py:3085-3093` (`_declare_gate_name`); `ai/heuristic.py:34-35,41-64` (`DECLARE_MIN=9`, `DECLARE_FINAL=7`) | Mid-deal declaration timing. In a first round `vdef` admits every chance with an option. In every later round (fixed banker; the declaration only names trump) the value stage runs only where the heuristic would declare now, or in the grace window, so the heuristic's trump-count bars decide whether a mid-deal declaration is ever considered. | pilot: the "unexamined" declare share | value declaration at every chance with an option (extend `vdef`'s gate to all rounds) | S (latency: value pass per admitted chance) |
| 2 | D3 | `train/value_declare.py:135-160,195-209` | The declaration's world model: a uniform shuffle of unseen cards (no belief); the banker buries with the heuristic; the first trick is played by the heuristic; scored by G3 (`f4f4127e`). | every value-declare evaluation | `udv` (S170, confirmed); `lpft` (policy first trick, off, ready); belief-drawn declare worlds (M) | S-M |
| 3 | B3 | `train/bury_wide_value.py:371-381`; `ai/mcbot.py:240` (`rollout_policy = HeuristicBot()`) | The bury leaf: the first trick after the bury is played by the heuristic, then G3 scores it. | every bury, every candidate x world | `ubv` (S170, confirmed); `lpft` | S |
| 4 | P1/P2 | `train/pv_search_policy.py:4063,4073-4083,4889`; `train/policy_value_search.py:1067-1081,1129-1162` (`la`, on) | Slot 0 of every play ballot is the heuristic move, or on a low-single lead the `la` replacement (a pair, else the policy's top). It holds one of 8 slots and wins exact value ties (`policy_value_search.py:741`). | pilot: picked share, and a raw-policy-rank proxy (picked while ranked beyond K in the raw policy scores; not a causal count, since the production admission is not replayed) | slot 0 = unified policy argmax (that is, K pure-policy candidates) | S to try, M to screen |
| 5 | P4 | `train/pv_search_policy.py:4903-4922` | Fallback: any search exception or the 3 s budget plays the heuristic anchor. | 0 at idle (`DEPLOY.md:93`); 30 of 170 plays on a CPU-throttled shared Fly machine (S91, `DEPLOY.md:723`, release-51 era); pilot count | the unified policy-head argmax (one trunk forward, already computed before most failures) | M |
| 6 | B1/B2 | `ai/heuristic.py:68-89` via `train/cwv_bury_policy.py:136,176`; `ai/bury.py:24` (`DEFAULT_MAX_CANDIDATES=32`); `train/bury_wide_value.py:145-150,235-280` (`BURY_WIDE_K=64`) | The bury incumbent (slot 0, the swap anchor, the fallback) and the hand-ordered candidate set: five discard priorities and forced voids, capped at 32, then single-card swaps of the incumbent ordered by `_swap_key`, cut to 64. | every bury | two-card swaps (`bwv2`, off, ready); a learned bury proposer (none found) | M-L |
| 6b | W2 | `train/pv_search_policy.py:3693-3741`; `ai/belief_numpy.py:417` (`PREP_SECONDS=0.25`) | A belief error, or prep over 0.25 s, falls back to the hand-coded void-respecting sampler for that decision. | 0 of 672 (`DEPLOY.md:100`); 40 of 170 throttled (S91) | a relative prep budget | S |
| 7 | A2 | `train/policy_value_search.py:1175-1201` (`div`, on, `max_per_structure=2`) | Admission diversity: at most 2 candidates per (suit, size, shape), near-duplicates skipped, then back-filled. | every multi-candidate decision (guess: often on leads) | a wider K priced by value | M |
| 7b | L1 | `train/policy_value_search.py:583`; `train/pv_tree_search.py:708-759`; `LEAF_GREEDY_REPLIES=4` (`policy_value_search.py:348`) | The value leaf: each later seat in the trick takes the best of the policy's top 4 replies plus the heuristic follow; the rest of the trick is finished by the heuristic before valuation. | every non-exact decision | a wider R, or policy-finished children | M |
| 8 | A1 | `fly.toml`: `CANDIDATES=8`, `WORLDS=64`, `CAP=4000`, `SERVING_BUDGET_SECONDS=3` | Shortlist width, world count, legal cap, budget. | every decision | screens (S172 is the follow-K row) | M |
| 9 | D2 | `train/pv_search_policy.py:3233,3239-3240` (`value_declare_margin=0.0`, `:1131`) | The heuristic's outcome is the incumbent and wins ties. | pilot: kept share; ties rare (guess) | none needed | S |
| 9b | L2 | `train/pv_search_policy.py:4099-4103` (`lgfx`); `LEAF_GREEDY_DEADLINE=2` (`lgfd2000`) | On exact-eligible decisions, and after 2 s, leaves revert to the plain heuristic-finished afterstate, which is the baseline exact ties keep. | all <= 7-card multi-candidate decisions; deadline rare at idle (guess) | greedy leaves there too | S |
| 10 | A3 | `train/unified_slots.py:46-60,165-180` | The root prior scores an action as the mean of its cards' policy logits, a fixed rule for combos and throws. | every admission | an action-level head | L |
| 11 | A4 | `eval/singleton_challenger.py:25-81` (`sc8`, on) | Leads with more than 7 cards: omitted singletons are priced on 8 worlds with heuristic-finished leaves; the best can replace the last slot. | pilot: rule count | greedy leaves in the probe, or a wider K | S-M |
| 12 | S1 | `train/policy_value_search.py:737-750,976-1014` (`tb`, on, `tiebreak_epsilon=0.02`) | Near-ties (within 0.02 level) go to the most signed trick points. | pilot: rule count | value alone | S |
| 12b | E2 | `train/pv_search_policy.py:4613-4617` (`elt`); `train/pv_exact_follow.py:97-100` | Exact lead or follow replaces the baseline only on a strictly higher exact mean. | exact ties (guess: common, level means are coarse) | none needed | S |
| 13 | B4 | `train/cwv_bury_policy.py:164-212` | The bury budget or an error returns the heuristic incumbent. | 0 in the pilot and the smoke (`DEPLOY.md:100`) | latency work | S |
| 14 | D4 | `train/pv_search_policy.py:3248-3249` | An abandoned declare stage keeps the heuristic's choice. | pilot: declare fallback count | latency work | S |
| 15 | P5 | `train/pv_search_policy.py:3650-3659` | A world breaking a public void raises, so the decision falls back (P4). | rare (guess) | none needed | S |
| 16 | S2 | `train/policy_value_search.py:860-955` (`dtr`, `dtrx`, on) | Doomed-throw re-select: a throw the engine refuses in every world is excluded and selection re-runs. | 2.27% of decisions (`fly.toml` comment, v67dtrg) | already engine-exact on sampled worlds; keep | none |
| 17 | E1 | `train/pv_search_policy.py:4534-4573`; `EXACT_DEEP_CARDS=7`, `EXACT_LEAD_MAX_SECONDS=1.6` | Exact-lead admission at <= 7 cards, before 50% of the budget, solving only the admitted K. | the last ~7 leads; 2-3 abandons per ~2.9k (`DEPLOY.md:1092`) | raise the cap (S158/S174 family) | M |
| 18 | E3 | `train/pv_search_policy.py:4202-4269,4527-4532`; `EXACT_FOLLOW_MAX_CARDS=7` | Exact-follow admission at <= 7 cards; soft deadline 0.8 x budget. | <= 7-card follows | S158 / S174 | M |
| 19 | W1 | `ai/history_legality.py:83,340-398`; `ai/mcbot.py:186` (`SAMPLE_ATTEMPT_FACTOR=40`) | History-legal draws checked for the first 8 x W attempts only, then unchecked; a shortfall is filled by the plain sampler. | 0.1% unchecked or filled (release-46 era, `fly.toml` comment) | `hvf`, `pcaps` (off, ready) | S |
| 20 | R1 | `train/unified_slots.py:1032-1035` | Greedy-finish replies go to FT1 (`1fa201b2`) when the readout cannot frame every clone of a ply. | expected 0 (`DEPLOY.md:107-109`); pilot: `reply_left` | the unified reply prior (already) | none |
| = | V1 | `train/unified_slots.py:499-530` | Value positions the readout does not cover go to G3: every bury and declare leaf, and any uncovered play leaf (`value_left`). | bury and declare: always | `ubv` / `udv` (S170) | S |

Off flags that are ready replacements: `udv`, `ubv` (S170), `lpft`, `vdsb`, `vdw`, `vdpw`, `bwv2`,
`hvf`, `pcaps`, `bury_two_stage`, `bury_kitty_charge`.

## Recommendation

1. Ship S170's `ubv` + `udv` (done as a candidate). Then screen `lpft`, the policy-played first trick
   inside the declare and bury leaves (D3, B3). It is a ready flag and the last heuristic inside
   every declare and bury value.
2. D1: run the value declaration at every chance with an option, in every round. It is a gate change.
   The census measures how often the heuristic's pass stands unexamined.
3. P1/P2: put the unified policy's argmax in slot 0. The census gives only a raw-rank proxy for how
   often the anchor carries a move the ballot would otherwise lack; a causal frequency needs the
   actual ballots compared through the production admission path.
4. P4: fall back to the unified policy argmax instead of the heuristic. It is cheap insurance that
   matters only under CPU throttling.
5. Bury candidate generation (B1/B2), then the diversity caps and reply width (A2, L1) as screens
   once the above settle.
6. Leave the rest: they are exact-checked rules (S2, E1-E3, W1), already learned (R1), or bind
   rarely.

## Not verified

- Whether RT4 has a bury or declare policy head that could replace B2 or D1 directly.
- The internals of `structured_bury_ballot` beyond the docstring and the cap.
- The exact solver's internals, read only at their call sites.
- The refusal ledger and memory void inference, treated as engine-exact rules.
