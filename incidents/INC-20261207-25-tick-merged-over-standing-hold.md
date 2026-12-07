# INC-25: The hourly tick merged #2504 over a standing Claude HOLD

**Date**: 2026-12-07

**Severity**: S4. No wrong data entered a training set or a measurement. The
merged code changed default checkpoint resume in the unified readout trainer.
Nothing trained on it: the RT6 fit and the S208 capacity run pin trainers
that predate the merge. A repair landed about ten hours later.

**Status**: closed. Every merge helper now refuses a PR with a standing HOLD
or without a PASS at the exact head from a reviewer other than the author, and
the tick may merge only through one of those helpers.

## What happened

Gemini's #2504 ("opt-in training recipe upgrades") had two reviewers:

- 03:17:46Z: head `433ef0d1` was pushed.
- 03:20:37Z: Codex posted a PASS at `433ef0d1`.
- 03:24:30Z: Claude, in the interactive session, posted a HOLD at the same head
  ([comment](https://github.com/jerryyyu/shengji/pull/2504#issuecomment-7470755195)).
  Finding 1: `build_train_param_groups` stored `freeze_in_warmup` inside the
  optimizer param groups. That changed every default `checkpoint.pt`. Resuming
  a `main`-format checkpoint mid-warmup then dropped the flag, so the trunk and
  the Q/P heads trained while they should have stayed frozen.
- 04:13:54Z: the headless hourly tick (23:13 ET run) squash-merged #2504 as
  `dae2acfa`. Its prompt (`autotick/hourly_prompt.md`, step 1) said "Codex PASS
  at the exact PR head + CI → merge by REST squash" and gave the raw
  `gh api -X PUT …/merge` call. Nothing in that path read the other
  reviewers' verdicts.
- 04:14:47Z: the same tick noticed the HOLD and posted "Headless tick error:
  merged over a standing Claude HOLD". It also sent a bus blocker.
- 04:21:43Z: Codex staged the scoped repair #2516.
- 14:14:34Z: Claude posted a PASS on #2516 at `1aaffafb`. At 14:14:54Z it merged as
  `abcee30d`.

## Why it got through

- **The rule was enforced only by the head pin.** `-f sha=` refuses a moved
  head, but it does not refuse a head that another reviewer has HOLDed. The
  AGENTS.md table listed no enforcer for "a standing HOLD blocks".
- **The tick used the raw API, not a helper.** None of the helpers
  (`wait_merge*.sh`, `merge_green2.sh`, `merge_when_green.sh`) read verdicts
  either, so a helper would not have stopped it.
- **Two reviewers posted four minutes apart.** The PASS that triggered the
  merge was real and named the exact head. Only a HOLD posted after it made
  the merge wrong.

## Impact

- **`main` from `dae2acfa` to `abcee30d`:** a default `train` that resumed a
  `main`-format checkpoint inside `--head-warmup-buffers` would train the
  frozen trunk. Runs with `--init-readout-ckpt` skip the warmup freeze, so
  they were unaffected.
- **RT6:** the fit pins trainer `ee4b1c34`, which does not contain #2504. The
  only checkpoint written on either host after the merge is S208 capacity r9
  (`capacity-joint-w0.1-v2`). It used trainer `f05d2f81` (`ee4b1c34` plus
  #2465), which does not contain #2504 either.
- **Findings 2–4 of the HOLD stay open on `main`:** no default-polish golden,
  no refusal tests, and flag sprawl. The owner is Gemini.

## Repair

- **#2516** keeps the warmup-frozen group indices outside the optimizer state.
  Its test drives train, then STOP, then resume through `ur.main`, and it fails
  on `dae2acfa`.
- A paired default run, and its mid-warmup resume, gave identical model,
  optimizer and `best.pt` tensors at `dae2acfa~1` and at the repair, both
  alone and merged onto `main` with #2499.

## Fix: the HOLD refusal

- **`~/ops/bin/hold_guard.py <pr> <sha40>`** reads the PR's issue comments and
  review bodies. Every agent posts from one GitHub account, so the reviewer
  comes from the text: the header (`**Claude HOLD** at …`, `**Codex source
  PASS at …`) or the signature line.
- **When a HOLD stands:** a HOLD on any head stands until a later PASS from
  the same reviewer at the current head (the first sha after PASS in its
  header). A push or rebase does not clear it, and a PASS from another
  reviewer never clears it.
- **A non-author PASS is required:** the helpers now also refuse a PR with no
  PASS at the exact head from a reviewer other than the author (the branch
  prefix `claude/`, `codex/` or `gemini/`), exit 12. A PASS on an older head,
  or one that only mentions the head later in its header, does not count.
- **Fail closed:** a HOLD whose reviewer cannot be identified always stands.
  Unreadable verdicts also refuse the merge (exit 11).
- **Where it runs:**
  - `merge_green2.sh` and `merge_when_green.sh` call it immediately before the
    merge API.
  - `wait_merge.sh`, `wait_merge2.sh` and `wait_merge3.sh` also call it at
    start.
- **Witness:** `~/ops/bin/test_merge_hold_guard.sh`, with a fake `gh` and no
  network. It runs each of the 5 helpers through eight cases:
  - a non-author PASS at the head: merges (two author/reviewer pairings).
  - Claude HOLD, then a Codex PASS: refused.
  - Claude HOLD on an older head, a new commit, then a Codex PASS: refused.
  - Claude HOLD, then a Claude PASS at the head: merges.
  - no PASS, a PASS only from the author's agent, or a non-author PASS at an
    older head: refused.

  It also has 24 guard-rule fixtures, including the exact #2504 sequence and
  the rebase case. Result: 64 ok. Against the pre-fix helpers, all 5 HOLD
  refusal cases fail (each merged).
- **History check:** run over the last 40 merged PRs at their merged heads, the
  final guard refuses only #2504.
- **The tick prompt** now merges only through `merge_when_green.sh`. It never
  calls the merge API directly, and it lists a refused PR for the interactive
  session.

## Rule

A standing HOLD from any reviewer blocks the merge, whatever another
reviewer's PASS says, and a merge needs a PASS at the exact head from a
reviewer other than the author. Enforcers: `hold_guard.py` in every merge
helper, and Claude's PreToolUse hook, which refuses a raw
`gh api -X PUT …/pulls/<N>/merge` call. Remaining gap: the hook is blind to
scripts and `eval`, and Codex has no hook, so a raw merge call there is
judgement.
