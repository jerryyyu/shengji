# fly.toml release history through release 56

The comments `fly.toml` carried from release 24 to release 56: each release's authorization, evidence,
rollback lines and the release each `[env]` line arrived in. They left `fly.toml` when the served
release became its manifest (`server/releases/r56.json`); `DEPLOY.md` keeps the current rollback and
release records. The file below is `fly.toml` at `main` 7431aa13, verbatim.

```toml
# fly.toml app configuration file generated for shengji on 2026-07-31T18:11:15-04:00
#
# See https://fly.io/docs/reference/configuration/ for information about how to use this file.
#

app = 'shengji'
primary_region = 'ewr'
# SIGINT to SIGKILL: room for the server's shutdown flush of queued rating
# and saved-game writes (SHUTDOWN_FLUSH_SECONDS twice, in server.py).
kill_timeout = '15s'

[build]
  dockerfile = 'Dockerfile'

[env]
  # Jerry authorized shipping JS-M1 on 2026-09-15 23:4x ET (#425/#435): ONE package,
  # js-m1-0d17fd03.npz, is the reviewed NumPy export (schema v2 with the policy head,
  # PR #455) of the from-scratch joint net a5248cc5. It is both the value net and,
  # above 1,000 legal actions (top 256 per world), its own policy head is the prior
  # (kind joint-numpy). Hybrid bury unchanged (JS-M1 scores bury candidates too).
  # Prior-only rollback: remove the four SHENGJI_CWV_PRIOR_* lines and set
  # SHENGJI_BOT to the prior-less JS-M1 name the registry prints. Full rollback:
  # release 27 (M1 + prior v2; fly.toml of main 55f0029c..d31bd428) or release 24.
  # RELEASE 29 (Jerry 2026-09-21 ~17:4x ET: "I'm good to launch soft with w64 to prod"): the
  # policy/value search (#585) with the soft-action head 8ecd4fea exported as ONE NumPy package
  # soft-8ecd4fea.npz (schema v2 with the policy head): 64 sampled worlds, 8 admitted candidates,
  # value head in place of playouts; heuristic declare, value-guided hybrid bury. Evidence: +0.086 [+0.042, +0.131] vs
  # the release-28 package in card play on 800 matched deals (#553; atlas row 45); the four-model
  # family (#583) showed no head superior, soft has the largest point estimate. Rollback: set
  # SHENGJI_BOT back to the release-28 name below (its env keys are kept for exactly that).
  # RELEASE 36 (Jerry 2026-09-30 11:4x ET: "Let's deploy"): the SAME search, bury and budgets on the
  # gen-5 SMV3 OUTCOME head (run 3e89e86f: arm F's recipe with ONE change, the search-mean sidecar v3,
  # #658) exported as ONE NumPy package smv3out-491ee4bf.npz. Evidence (#663): as served vs release 30
  # as served, each vs the common MC-LCB control, five windows +0.0361 [+0.0015, +0.0707] (v36a) and the
  # predeclared fresh confirmation +0.0393 [+0.0033, +0.0752] (v36a2, 5/5 windows positive). The
  # value function is still the game-outcome head; the search-mean head served as the value function
  # read NEGATIVE (v36b) and is not shipped. Rollback: the release-30 line below (its package stays on
  # the volume) or the release-35 image.
  # RELEASE 30 name: pv-search-ccade130-w64-k8-r8bc573be-bury-hybrid-4f003f41e23e
  #   SHENGJI_PV_CKPT = '/data/models/soft-8ecd4fea.npz'
  #   SHENGJI_PV_SHA256 = 'ccade130f34ae61def540441ef997e8d41cef9df96f9683406bbba59ae4ccc75'
  # RELEASE 38 (Jerry 2026-10-03: "lets promote combo + lead anchor"): release 36's package, search,
  # bury and budgets UNCHANGED, with four search rules on: admission diversity, refusal constraints,
  # point tie-break (combo, #676 combo2: +0.0461 [+0.0242, +0.0681] vs release 36, fresh ten windows)
  # and the lead anchor (#694; v43cla: combo+la minus combo +0.0106 [+0.0006, +0.0205]). Rollback:
  # delete the four SHENGJI_PV_* rule lines below and restore the release-36 name:
  # RELEASE 36 name: pv-search-491ee4bf-w64-k8-r4a09aef5-bury-hybrid-355958b4db25
  # RELEASE 42 (Jerry 2026-10-06: "OK let's ship it"): release 38 plus the doomed-throw swap (#830,
  # -dts): on a lead whose throw the engine refuses in every sampled world with the same forced
  # component, play that component instead (same value, no public failed-throw notice). Evidence
  # v57dts (ten fresh windows vs release 38): -0.0002 [-0.0102, +0.0099], DEPLOY-ELIGIBLE (not
  # noninferiority); failed throws 12,239 -> 4,402 (-64%). Rollback: delete the
  # SHENGJI_PV_DOOMED_THROW_SWAP line and restore the release-38 name:
  # RELEASE 38 name: pv-search-491ee4bf-w64-k8-div-rc-tb-la-r7092480e-bury-hybrid-5517ddbd7457
  # RELEASE 43 (Jerry 2026-10-09: deploy "as a functional correctness fix" if the no-harm check
  # passes): the doomed-throw re-select (#946, -dtr) REPLACES the swap. When the selected lead is a
  # throw the swap would replace and re-selection completes with an eligible alternative, the
  # doomed throw and its forced component are excluded and the bot re-selects among its remaining
  # admitted leads with its own selection rules; on budget abandonment it keeps the first selection,
  # and when every alternative is excluded it plays the forced component (the reviewed fallbacks).
  # A correctness fix for leading a doomed throw's weakest component (YJQJ round 1), NOT a strength
  # claim. Evidence v67dtrg (ten fresh windows vs release 42 as served): -0.0004 [-0.0122, +0.0114],
  # DEPLOY-ELIGIBLE (not noninferiority; harm down to -0.0122 stays compatible); a doomed throw on
  # 2.27% of decisions, re-selected on 99.05% of those, forced-component fallback 0.95%, abandoned 0;
  # zero budget or search-error fallbacks (#707 issuecomment-6080113005). Rollback: replace the
  # SHENGJI_PV_DOOMED_THROW_RESELECT line with SHENGJI_PV_DOOMED_THROW_SWAP = '1' and restore the
  # release-42 name:
  # RELEASE 42 name: pv-search-491ee4bf-w64-k8-div-rc-tb-la-dts-r0f40c8b5-bury-hybrid-273fed4cd40d
  # RELEASE 44 (Jerry 2026-10-11: "I'm ok to ship"): release 43 plus the value-guided trump
  # declaration (#952, -vd): at each declare chance where the heuristic would declare, or in the
  # grace window, every option and PASS is scored by the value head over 64 sampled completed
  # deals and the heuristic's choice is replaced only when beaten; served off the event loop with
  # stale guards and the heuristic as fallback (#959). Evidence: v70vd43 (ten fresh windows vs
  # release 43 as served) +0.0497 [+0.0379, +0.0615] POSITIVE, all ten windows positive (#707
  # issuecomment-6103734355); on release 42, v68vd42 +0.0475 POSITIVE and v69vd42c +0.0590
  # CONFIRMED. Rollback: delete the SHENGJI_PV_VALUE_DECLARE line and restore the release-43 name:
  # RELEASE 43 name: pv-search-491ee4bf-w64-k8-div-rc-tb-la-dtr-r91979586-bury-hybrid-28570365d86b
  # RELEASE 45 (Jerry 2026-10-13: "Wide bury", "Smoke test, then ship"): release 44 plus the wide
  # value-only bury (#974, -bwv, K=64): the bury candidates widen to 64 and the bot buries by the
  # value head alone, with no MC stage; same 2 s bury budget with heuristic fallback. Play,
  # declaration and package are release 44's (the play digest is unchanged; only the bury digest
  # moves). Evidence: v76bwv44 (ten fresh first-round windows vs release 44 as served) +0.0488
  # [+0.0286, +0.0690] POSITIVE, 10/10 windows positive; points +1.309 [+0.877, +1.741]
  # (#707 issuecomment-6136852119). Rollback: delete the SHENGJI_PV_BURY_WIDE_VALUE and
  # SHENGJI_PV_BURY_WIDE_K lines and restore the release-44 name:
  # RELEASE 44 name: pv-search-491ee4bf-w64-k8-div-rc-tb-la-dtr-vd-radd86676-bury-hybrid-6c1fb26b80e6
  # RELEASE 46 (Jerry 2026-10-16: "Ok I want to ship v92 as next release"; gated on the v92c
  # confirmation, the latency packet and the Fly check; deploy on his word): release 45 plus the
  # combo screened as v92combo45 (-whl -whd -bw -ele -vdef -ed7 -xf7 -xfcompactlevel).
  # PLAY WORLDS: every sampled world must be history-legal (an earlier follow by another seat
  # must have been legal for the hand that world gives it), the draw itself honours the pair
  # obligation, and the hidden hands are proposed by the S17 belief model (a NumPy package,
  # sha-pinned, on the volume) from the round's public history; any belief error falls back to
  # the history-legal draw for that decision. EXACT ENDGAME: a LEAD where every hand holds <= 7
  # cards and more than one candidate is admitted is re-scored by exact level-mode minimax in
  # each sampled world after the first-trick leaf; a FOLLOW at <= 7 cards with more than one
  # admitted candidate is re-ranked by exact play on the compiled compact-level solver (50M
  # nodes). DECLARATION: in the first round (no fixed banker) the value-guided declaration is
  # consulted at every declare chance with an option. Play, bury and declaration budgets,
  # package, worlds and candidates are release 45's (the bury recipe is unchanged; the play
  # digest moves and the bury suffix digests the play identity with it). Evidence: v92combo45
  # (ten fresh first-round windows vs release 45 as served) +0.2167 [+0.1923, +0.2412] POSITIVE
  # (#707 issuecomment-6216352632); belief fallbacks 0 of 356,238 records, history-fallback
  # worlds 0.1%; components alone v86bw45 +0.1165, v89 D7+X7 +0.0439, v85c vdef +0.0421 (not
  # pooled); banker share 71.4% vs 51.9% (vdef), so the points margin is role-confounded. The
  # fresh-seed confirmation v92c and the whole-decision latency packet are recorded in
  # DEPLOY.md. Rollback: delete the twelve release-46 lines below (three WORLD_HISTORY/BELIEF
  # flags, the two BELIEF package lines, the six SHENGJI_PV_EXACT_* lines and
  # SHENGJI_PV_VALUE_DECLARE_EVERY_FIRST) and restore the release-45 name:
  # RELEASE 45 name: pv-search-491ee4bf-w64-k8-div-rc-tb-la-dtr-vd-radd86676-bury-hybrid-bwv-7a73e8fbf1a8
  # RELEASE 48 (deployed 2026-10-24, Fly v47, on Jerry's in-session word): release 46
  # with three changes screened together as the guarded R48 cloud screen. BELIEF: the hidden
  # hands are proposed by the S58 belief package s58-e6-42444515 (served at its stored
  # temperature) in place of S17's s17long-e2-763b5e05; same runtime, same fallback to the
  # history-legal draw. DTRX (#1120): the doomed-throw re-select never overrides a complete
  # exact lead stage. LGF (S33, #1135-#1137): the value leaf is the afterstate with the current
  # trick finished greedily (-lgf), except on decisions an exact stage is eligible for (-lgfx),
  # and once a decision passes 2 s the finish stops and every leaf is the plain heuristic one
  # (-lgfd2000). Three latency switches (no name, payload or digest; on completed decisions the
  # cards played are the switch-off ones) cut lgf's encoding and memory cost. Play, bury and
  # declaration budgets, package, worlds and candidates are release 46's. Evidence (vs
  # release 46 as served, ten common-control windows): r48cloud +0.0765 [+0.0571, +0.0958],
  # fresh-seed confirmation r48confirm +0.0843 [+0.0575, +0.1111] (DEPLOY.md, Release 48).
  # Rollback: delete the seven SHENGJI_PV_* lines marked "Release 48" below, restore the two
  # release-46 belief lines and the release-46 name:
  #   SHENGJI_PV_BELIEF_CKPT = '/data/models/s17long-e2-763b5e05.npz'
  #   SHENGJI_PV_BELIEF_SHA256 = '763b5e0536549404b9b5c3449e2379f7af48a4b59c163928296ee904d4da4343'
  # RELEASE 46 name: pv-search-491ee4bf-w64-k8-div-rc-whl-whd-bw-tb-ele-la-dtr-vd-vdef-ed7-xf7-xfcompactlevel-r73993d62-bury-hybrid-bwv-cf77a93949b0
  # RELEASE 49 (Jerry 2026-10-31: "Yea ship Y"): release 48 plus board combo3 arm Y, two lead
  # rules. SINGLETON CHALLENGER (sc8): on a lead with more than 7 cards in some hand, the
  # singletons the policy left off the 8-candidate ballot are priced on 8 of the sampled
  # worlds with heuristic-finished leaves, and the best one replaces the ballot's last slot
  # only when it beats every admitted candidate; the full search still chooses the move.
  # LEAD CONFIRMATION (lcc32): on a lead with no exact stage, the policy's next actions up to
  # 32 are priced on 32 of the base worlds; at most 2 that beat the served lead are priced
  # again on 2 fresh 64-world draws, and one replaces the served lead only when its paired
  # margin there exceeds one standard error. The stage starts only before 40% of the 3 s
  # budget and stops at 80%; an abandoned stage plays the base lead. Evidence (vs release 48 as served, paired, 3,920 deals each): combo3y DEV_PASS
  # +0.0270 [+0.0135, +0.0408], fresh-seed confirmation combo3yc CONFIRMED +0.0306 [+0.0167,
  # +0.0441] (DEPLOY.md, Release 49). Rollback: delete the two "Release 49" lines below and
  # restore the release-48 name:
  # RELEASE 48 name: pv-search-491ee4bf-w64-k8-div-rc-whl-whd-bw-tb-ele-la-dtr-dtrx-vd-vdef-lgf-lgfx-lgfd2000-ed7-xf7-xfcompactlevel-rc252e656-bury-hybrid-bwv-cd6dd3d2b02a
  # RELEASE 50 (Jerry 2026-11-04: "I'm good to ship and we can manage what to do with lcc
  # after"): release 49 with new packages and belief bury worlds, every rule and budget
  # unchanged. VALUE: the G3 Stage A package g3a-e04-f4f4127e (EMA export of epoch 4) is
  # the evaluator at every stage. PRIOR: the card-play policy head is the FT1 package
  # p0-ft1-1fa201b2 (SHENGJI_PV_PRIOR_*; the name gains -prior-1fa201b2). BELIEF: the
  # hidden hands are proposed by B1a's b1a-028131a0 in place of S58's. BURY WORLDS (bbw):
  # the wide value-only bury scores its candidates on worlds drawn by the belief package
  # on the bury state's trick-1 twin instead of the split sampler; a failed draw falls
  # back to the split sampler for that decision. lcc32 and sc8 stay on. Evidence (vs
  # release 49 as served, paired duels): cbaC CONFIRMED +0.0618 [+0.0507, +0.0729] on
  # 7,840 fresh deals (DEPLOY.md, Release 50). Rollback: delete the three "Release 50"
  # lines below (the two SHENGJI_PV_PRIOR_* lines and SHENGJI_PV_BURY_BELIEF_WORLDS),
  # restore the release-49 value and belief pairs and the release-49 name:
  #   SHENGJI_PV_CKPT = '/data/models/smv3out-491ee4bf.npz'
  #   SHENGJI_PV_SHA256 = '491ee4bf81abe783d14f1e004d31ceda1ff2679bd2e14b60a5a9fa96b57c2670'
  #   SHENGJI_PV_BELIEF_CKPT = '/data/models/s58-e6-42444515.npz'
  #   SHENGJI_PV_BELIEF_SHA256 = '424445158f3392b57e40bb23e13a923009d734530d5253958d5c541a0d2a259e'
  # RELEASE 49 name: pv-search-491ee4bf-w64-k8-div-rc-whl-whd-bw-tb-ele-la-dtr-dtrx-vd-vdef-lgf-lgfx-lgfd2000-ed7-xf7-xfcompactlevel-lcc32-r9f8f5c05-bury-hybrid-bwv-d12d7acfc860-sc8
  # RELEASE 51 (Jerry 2026-11-06, in session, knowing lccC's cost: "im good to turn off lcc,
  # bc for new data gens, etc it will be cheaper"): release 50 with the held-out lead
  # confirmation off (SHENGJI_PV_LEAD_CONFIRM = '0'; the name loses -lcc32 and both digests
  # move). Same packages, every other rule, budget and switch unchanged. Evidence (paired
  # duels, lcc32 off - on inside release 50): lccC -0.0133 [-0.0232, -0.0033] on 7,840 cloud
  # deals (KEEP_LCC: a measured cost on cloud); loo +0.0079 [-0.0069, +0.0221] on 3,920 M5
  # Ultra deals (DROP_SAFE). On Fly (S91) lcc32 applied on 1-2% of non-exact leads against
  # 19.8% on cloud, and turning it off cut CPU per play to 0.55x; the strength effect on Fly
  # is not measured (DEPLOY.md, Release 51). Rollback: set SHENGJI_PV_LEAD_CONFIRM back to
  # '32' and restore the release-50 name:
  # RELEASE 50 name: pv-search-f4f4127e-prior-1fa201b2-w64-k8-div-rc-whl-whd-bw-tb-ele-la-dtr-dtrx-vd-vdef-lgf-lgfx-lgfd2000-ed7-xf7-xfcompactlevel-lcc32-rb3477266-bury-hybrid-bwv-bbw-b6262940978b-sc8
  # RELEASE 52 (Jerry 2026-11-09, in session: "I'm good to release it"): release 51 with the
  # combo51 search rules: the exact-lead tie baseline, full minimax and 1.6 s cap (elt, elm,
  # els1600), history-legal throws in the play worlds (wht) and event-complete refusals
  # (rcec). Same packages, every other rule, budget and switch unchanged. Evidence (paired,
  # seat-swapped duels against release 51 as served, M5 Ultra): combo51 SCREEN_PASS +0.0418
  # [+0.0332, +0.0506] on 3,920 deals; combo51C CONFIRMED +0.0438 [+0.0381, +0.0497] on 7,840
  # fresh deals (DEPLOY.md, Release 52). Rollback: delete the five "Release 52" lines below
  # and restore the release-51 name:
  # RELEASE 51 name: pv-search-f4f4127e-prior-1fa201b2-w64-k8-div-rc-whl-whd-bw-tb-ele-la-dtr-dtrx-vd-vdef-lgf-lgfx-lgfd2000-ed7-xf7-xfcompactlevel-r30ff6f0f-bury-hybrid-bwv-bbw-73a716a9bf72-sc8
  # RELEASE 53: release 52 with the all-data unified model. One package (ut-all-97c07be8) serves
  # the belief proposal and the root prior from one shared trunk forward per decision (ushare),
  # the value of the decision's own-trick leaves (uvalue) and the greedy finish's reply prior
  # (ureply); the belief package ut-all-belief-1b1fd2de carries the same trunk and replaces B1a.
  # SHENGJI_PV_UNIFIED_FAST = '1' reads the readout through its fused stem and per-decision row
  # memo (ufast). The search, its rules and budgets, bury, declaration and the G3 A value and FT1
  # prior bindings are release 52's; in play the unified slots fill every value, root-prior and
  # reply row, and G3 A still scores the bury and the declaration. Evidence (paired, seat-swapped duels against release 52 as served, M5 Ultra):
  # UT-alldata-screen +0.0573 [+0.0422, +0.0728] on 3,920 deals; UT-alldata-confirm +0.0521
  # [+0.0410, +0.0633] on 7,840 fresh deals (DEPLOY.md, Release 53). Rollback: delete the three
  # "Release 53" lines below, restore the two release-52 belief lines and the release-52 name:
  #   SHENGJI_PV_BELIEF_CKPT = '/data/models/b1a-028131a0.npz'
  #   SHENGJI_PV_BELIEF_SHA256 = '028131a03de0c69b5164cdd0f65369950340f58fe226f75d6d877aeda2ca8fc8'
  # RELEASE 52 name: pv-search-f4f4127e-prior-1fa201b2-w64-k8-div-rc-rcec-whl-whd-wht-bw-tb-ele-elt-elm-la-dtr-dtrx-vd-vdef-lgf-lgfx-lgfd2000-ed7-els1600-xf7-xfcompactlevel-r12e81e0c-bury-hybrid-bwv-bbw-7a9a430fe690-sc8
  # BURY 3 S (Jerry 2026-11-19: "Bury can be 3s"): release 53 with the bury budget at 3 s
  # instead of 2 s. The budget is in the bury identity, so only the bury digest of the name
  # moves (1b1a47f5dd8b -> 3a676f3c01ea). Rollback: SHENGJI_PV_BURY_SERVING_BUDGET_SECONDS = '2' and
  # RELEASE 53 name: pv-search-f4f4127e-prior-1fa201b2-w64-k8-div-rc-rcec-whl-whd-wht-bw-tb-ele-elt-elm-la-dtr-dtrx-vd-vdef-lgf-lgfx-lgfd2000-ed7-els1600-xf7-xfcompactlevel-r09a10415-bury-hybrid-bwv-bbw-1b1a47f5dd8b-sc8-ushare97c07be8-uvalue97c07be8-ureply97c07be8-ufast
  # RELEASE 55 (Jerry 2026-11-22: "let's ship the better model", on its confirmation and the release
  # gates): release 54 with the RT4 unified model. Four lines change, the unified pair and the belief
  # pair (ut-rt4-e2951d35, ut-rt4-belief-35e225cf), and the registry derives the name from them:
  # play digest r09a10415 -> reac0a771, bury digest 3a676f3c01ea -> e191a6461fa8, unified tokens
  # 97c07be8 -> e2951d35. Every other line is release 54's. Evidence: S159, RT4 vs release 54 as
  # served, +0.0612 [+0.0510, +0.0712] on 7,840 fresh deals (DEPLOY.md, Release 55). Rollback:
  # restore the four release-54 lines below and the release-54 name:
  #   SHENGJI_PV_BELIEF_CKPT = '/data/models/ut-all-belief-1b1fd2de.npz'
  #   SHENGJI_PV_BELIEF_SHA256 = '1b1fd2deb43b109bd4577af6ffdb98977ad90525de8914c6cbae20e0d5ac77f4'
  #   SHENGJI_PV_UNIFIED_CKPT = '/data/models/ut-all-97c07be8.npz'
  #   SHENGJI_PV_UNIFIED_SHA256 = '97c07be8614ed5c42e47882ff2ad4e68ffb6f174d071f14469f1d0a96f5490af'
  # RELEASE 54 name: pv-search-f4f4127e-prior-1fa201b2-w64-k8-div-rc-rcec-whl-whd-wht-bw-tb-ele-elt-elm-la-dtr-dtrx-vd-vdef-lgf-lgfx-lgfd2000-ed7-els1600-xf7-xfcompactlevel-r09a10415-bury-hybrid-bwv-bbw-3a676f3c01ea-sc8-ushare97c07be8-uvalue97c07be8-ureply97c07be8-ufast
  SHENGJI_BOT = 'pv-search-f4f4127e-prior-1fa201b2-w64-k8-div-rc-rcec-whl-whd-wht-bw-tb-ele-elt-elm-la-dtr-dtrx-vd-vdef-lgf-lgfx-lgfd2000-ed7-els1600-xf7-xfcompactlevel-rd983ae66-bury-hybrid-bwv-bbw-c66a3d463079-sc8-ushared87eed7e-uvalued87eed7e-ureplyd87eed7e-ufast-ubv'
  SHENGJI_PV_ADMISSION_DIVERSITY = '1'
  SHENGJI_PV_REFUSAL_CONSTRAINTS = '1'
  SHENGJI_PV_TIEBREAK_POINTS = '1'
  SHENGJI_PV_LEAD_ANCHOR = '1'
  SHENGJI_PV_DOOMED_THROW_RESELECT = '1'
  # Release 48: the re-select's exact-stage guard (dtrx).
  SHENGJI_PV_DOOMED_THROW_RESELECT_EXACT_GUARD = '1'
  SHENGJI_PV_VALUE_DECLARE = '1'
  # Release 48: the greedy-finished value leaf, its exact-stage yield and its 2 s deadline
  # (lgf, lgfx, lgfd2000).
  SHENGJI_PV_LEAF_GREEDY_FINISH = '1'
  SHENGJI_PV_LEAF_GREEDY_FINISH_EXACT_SKIP = '1'
  SHENGJI_PV_LEAF_GREEDY_DEADLINE = '2'
  # Release 49: the singleton challenger (sc8; registers the served name with the -sc8 suffix)
  # and the held-out lead confirmation (lcc32 in releases 49 and 50; release 51: '0', off).
  SHENGJI_PV_SINGLETON_CHALLENGER = '1'
  SHENGJI_PV_LEAD_CONFIRM = '0'
  # Release 48: latency switches, read where the bot is built; /healthz reports them under
  # pv_search.latency_switches.
  SHENGJI_PV_ENCODE_PREFIX_CACHE = '1'
  SHENGJI_PV_LEAF_GREEDY_STREAM = '1'
  SHENGJI_PV_ENCODE_BATCH_FAST = '1'
  # Native hot paths (#1164): six more latency switches with the same contract (no name,
  # payload or digest; decisions identical to switch-off). Each falls back to the Python
  # reference whenever the code it stands for has been replaced. Rollback: delete these six.
  SHENGJI_PV_ENCODE_NATIVE = '1'
  SHENGJI_PV_LEGAL_NATIVE = '1'
  SHENGJI_PV_LEAF_CACHE_RELEASE = '1'
  SHENGJI_PV_LEAF_CLONE_FAST = '1'
  SHENGJI_PV_LEAF_TRICK_CACHE = '1'
  SHENGJI_PV_WORLD_FAST = '1'
  # Release 46: the combo (see the RELEASE 46 note above). History-legal, belief-proposed
  # play worlds; the belief package must be on the volume at this path with this sha256
  # (release 55: RT4's; releases 53 and 54: the all-data unified model's; releases 50-52: B1a;
  # releases 48 and 49: S58).
  SHENGJI_PV_WORLD_HISTORY_LEGAL = '1'
  SHENGJI_PV_WORLD_HISTORY_DRAW = '1'
  SHENGJI_PV_BELIEF_WORLDS = '1'
  # Release 53: the unified model's belief package (its trunk is the unified package's);
  # release 55: RT4's.
  SHENGJI_PV_BELIEF_CKPT = '/data/models/ut-rt5-a-belief-1885595c.npz'
  SHENGJI_PV_BELIEF_SHA256 = '1885595cebbb370409bbec7484e8f2690b769b26b8e9041693e72267aa89fb41'
  # The exact endgame search at 7 cards. The compact-level solver is the compiled
  # _endgame_fast extension when SHENGJI_FAST=1 activated the engine (its pure-Python twin
  # otherwise, identical results, slower).
  SHENGJI_PV_EXACT_LEAD_ENDGAME = '1'
  SHENGJI_PV_EXACT_DEEP_CARDS = '7'
  SHENGJI_PV_EXACT_FOLLOW = '1'
  SHENGJI_PV_EXACT_FOLLOW_SOLVER = 'compact-level'
  SHENGJI_PV_EXACT_FOLLOW_MAX_CARDS = '7'
  SHENGJI_PV_EXACT_FOLLOW_MAX_NODES = '50000000'
  # Release 52: the exact-lead tie baseline, full minimax and 1.6 s cap (elt, elm, els1600),
  # history-legal throws in the play worlds (wht) and event-complete refusals (rcec).
  SHENGJI_PV_EXACT_LEAD_TIE_BASELINE = '1'
  SHENGJI_PV_EXACT_LEAD_FULL_MINIMAX = '1'
  SHENGJI_PV_EXACT_LEAD_MAX_SECONDS = '1.6'
  SHENGJI_PV_WORLD_HISTORY_THROWS = '1'
  SHENGJI_PV_REFUSAL_EVENT_COMPLETE = '1'
  # The value-guided declaration at every first-round declare chance.
  SHENGJI_PV_VALUE_DECLARE_EVERY_FIRST = '1'
  # Release 50: the value package (G3 Stage A) and, as the card-play prior, the FT1 policy
  # package; both must be on the volume at these paths with these sha256s.
  SHENGJI_PV_CKPT = '/data/models/g3a-e04-f4f4127e.npz'
  SHENGJI_PV_SHA256 = 'f4f4127ec0c8821b4aa07f7d651a4258c696f97a874707da2c78ad26c0c9b9fd'
  SHENGJI_PV_PRIOR_CKPT = '/data/models/p0-ft1-1fa201b2.npz'
  SHENGJI_PV_PRIOR_SHA256 = '1fa201b288e78b3072979f55030aae44711ee214b50a14e155d0bbe11b6bb1bf'
  # Release 53: the unified readout package (ushare, uvalue, ureply) and its fast path (ufast);
  # the package must be on the volume at this path with this sha256.
  SHENGJI_PV_UNIFIED_CKPT = '/data/models/ut-rt5-a-d87eed7e.npz'
  SHENGJI_PV_UNIFIED_SHA256 = 'd87eed7e92acc9b17ed1743a47ef282218bd10cd86e19f44c186a2e38ed8456f'
  SHENGJI_PV_UNIFIED_FAST = '1'
  SHENGJI_PV_UNIFIED_BURY_VALUE = '1'
  SHENGJI_PV_WORLDS = '64'
  SHENGJI_PV_CANDIDATES = '8'
  SHENGJI_PV_CAP = '4000'
  SHENGJI_PV_BATCH_SIZE = '128'
  # Cooperative play budget (heuristic anchor on expiry). Release 50 on one pinned cloud core:
  # play p95 1.054 s, p99 1.262 s, max 1.671 s (R50 speed profile); unthrottled Fly runs about
  # x2 a cloud core and a throttled one far slower (DEPLOY.md, Release 50 Latency and Capacity).
  SHENGJI_PV_SERVING_BUDGET_SECONDS = '3'
  # Value-guided hybrid bury (release 27/28's arm, on this package's value head; Jerry: "we
  # should use value guided hybrid"): 32 candidates, 32 model worlds, 32 selection worlds,
  # 4 alternatives, 3 s cooperative budget with heuristic fallback (2 s through release 53).
  SHENGJI_PV_BURY_ARM = 'hybrid'
  SHENGJI_PV_BURY_SERVING_BUDGET_SECONDS = '3'
  # Release 45: the wide value-only bury (#974) at K=64 (see the RELEASE 45 note above).
  SHENGJI_PV_BURY_WIDE_VALUE = '1'
  SHENGJI_PV_BURY_WIDE_K = '64'
  # Release 50: the bury's candidates are scored on belief-drawn worlds (bbw).
  SHENGJI_PV_BURY_BELIEF_WORLDS = '1'
  # Release-28 keys retained for the one-line rollback (they register the shortlist name; unused otherwise).
  # RELEASE 28 name: mc-shortlist-0d17fd03-w32-r0d610b62-prior-0d17fd03-bury-hybrid-003c2abe49ff
  SHENGJI_CWV_SHORTLIST_CKPT = '/data/models/js-m1-0d17fd03.npz'
  SHENGJI_CWV_PRIOR_CKPT = '/data/models/js-m1-0d17fd03.npz'
  SHENGJI_CWV_PRIOR_SHA256 = '0d17fd03aee759cc8de50083c062e8b11a85bdd8cf2bdda95213b73f431fd747'
  SHENGJI_CWV_PRIOR_THRESHOLD = '1000'
  SHENGJI_CWV_PRIOR_TOP = '256'
  SHENGJI_CWV_BURY_ARM = 'hybrid'
  # Cooperative search time, not a bound on queue wait or in-flight operations.
  SHENGJI_CWV_BURY_SERVING_BUDGET_SECONDS = '2'
  OPENBLAS_NUM_THREADS = '1'
  OMP_NUM_THREADS = '1'
  SHENGJI_MODEL_SEARCH_CONCURRENCY = '1'
  # Compiled engine, built in the fastbuild stage. fast.py falls back to pure
  # Python if the .so is missing, so this is safe to set unconditionally.
  SHENGJI_FAST = '1'
  SHENGJI_LOG_DIR = '/data/logs'
  # UI telemetry (api/telemetry.py): anonymous client events, a separate sink that
  # refuses to sit inside the game logs. Unset = telemetry off.
  SHENGJI_TELEMETRY_DIR = '/data/telemetry'
  # Accounts database (optional Google sign-in, docs/accounts.md) lives on the volume.
  SHENGJI_DATA_DIR = '/data'
  # Device accounts (api/accounts.py DEVICE_FLAG): POST /api/auth/device for the iOS app only,
  # unique names on PATCH /api/me, and the purge of unused device accounts. Unset = off (404).
  SHENGJI_DEVICE_ACCOUNTS = '1'
  # Optional Google sign-in: the public OAuth client id (type Web) from the Google
  # Cloud console. Unset = the feature is off (no button, /api/auth/google is 404).
  # No client secret is used anywhere.
  GOOGLE_CLIENT_ID = '804081879262-h9te26ulofdij1nqrr7urbjec6vsbfes.apps.googleusercontent.com'

[mounts]
  source = 'shengji_data'
  destination = '/data'

[http_service]
  internal_port = 8000
  force_https = true
  auto_stop_machines = 'off'
  auto_start_machines = true
  min_machines_running = 1

  [[http_service.checks]]
    interval = '30s'
    timeout = '5s'
    grace_period = '10s'
    method = 'GET'
    path = '/healthz'

[[vm]]
  # one dedicated CPU: the bots' search is CPU-bound, and a shared CPU's
  # credit throttle slowed them with one or two bot rooms
  size = 'performance-1x'
  memory = '2048mb'
  cpus = 1
  memory_mb = 2048
```
