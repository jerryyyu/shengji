# S176 trajectory truth audit

Use the original trajectory stores listed in the approved R55 corpus inventory.
The data-loop paths are `codex-r55-trancheN-legNN-v1/store`, or the archived
copies bound to the same sealed manifests. Each cluster shard holds two full
mirrors. The records carry the original shuffled deck, declarations, burial,
ply numbers, submitted actions and engine-committed cards for refused throws.
The audit reuses the belief-label replay to reconstruct each mirror once. The
`rt4-extract` label and history arrays are downstream inputs for training.

From the reviewed checkout, audit one completed leg using the trajectory
manifest hash from its accepted leg seal.

```sh
PYTHONPATH="$PWD/server:$PWD" SHENGJI_FAST=1 \
  python -m dev.s176.accepted_throw_truth "$STORE" --manifest-sha256 "$MANIFEST_SHA256" \
  --producer-head "$PRODUCER_HEAD" \
  --check-refusals --check-banker-declarations --check-follow-bounds --check-pair-witnesses
```

The command verifies each shard against the manifest as it is read and holds
one cluster's records at a time. It requires both mirrors to end
through normal play and all play decisions to match the manifest denominator.
Archive each leg's JSON report once and tally only the intended distinct
manifests. Use the same reviewed full commit as `PRODUCER_HEAD` for each leg.
The producer checks it against the clean checkout that supplied the replay code.

Combine the primary cohort's saved reports with the checked-in metadata inventory
in `dev/s176/primary_inventory.json`. The inventory is a JSON object keyed by the reserved
`codex-r55-trancheN-legNN-v1` names. Each value contains `manifest_sha256`
from the successful generation terminal and `run_id`, `policy`, `rounds`,
and `play_decisions` from that manifest (`config.policy` and
`counts.decisions`). For tranche 1 leg 09 use the successful resumed terminal.
The inventory was verified against the successful terminal for every leg.

```sh
python -m dev.s176.audit_reports --producer-head "$PRODUCER_HEAD" "$REPORT_DIR"/*.json
```

The aggregate requires all checks in the per-leg command above and exactly
the 34 primary legs, totaling 340,000 rounds and 21,708,688 play decisions.
It checks the inventory bytes against the fixed primary digest and every
report against the provided producer commit. For saved reports which predate
producer tagging, omit `--producer-head` to combine only untagged reports.
Its exit codes are 0 for PASS, 1 for a truth or engine violation and 2 for
an invalid or incomplete input. Preserve exit-1 per-leg JSON as evidence.
The aggregate keeps failures and legacy diagnostics by check and retains a
sample source reference for each kind of failure. Sampler fallback and duel
faults require separate evidence.

The accepted-throw report counts rounds, play decisions, decisions with nonempty
exclusions, violating decisions and distinct forbidden card-code/seat assignments
found in the true hands. A truth violation names its first decision reference and
exits 1. A source integrity or replay error exits 2 without a result.

Add `--check-refusals` to check refused throws in the same replay. At every
decision the public refusal ledger must match all earlier attempts reduced to
a different committed play in that mirror. For each outstanding refusal the
sampler's engine checker reconstructs the throw-time hands from the true
current hands and replays the attempt. The nested report counts refused throws,
decisions with refusals, engine checks and failed checks. A missing notice
refuses the audit even if the remaining checks all pass. This checks the
engine predicate and its event inputs. Proposal pins and solver fallback
rates need separate evidence.

Add `--check-banker-declarations` to audit the banker hand and burial bound during
the same replay. The `banker_declaration` report counts decisions by other seats
with an outstanding final banker declaration and counts the bound card codes at
those decisions. The expected bound subtracts only the banker's earlier committed
plays from the cards shown, including committed cards in the current trick. A
mismatch with the research producer refuses the audit. The report counts false
legacy hand-only pins and the decisions they affect, and separately counts any
violations of the research predicate on the true hand and burial. A hand and
burial violation yields a report and exits 1. Legacy hand-only violations are
diagnostic. Other feasibility rules, sampler fallback frequency and controlled
duel faults each require their own evidence.

Add `--check-follow-bounds` to compare public voids against an incremental
ledger of earlier committed off-suit follows, including the open trick.
For each observer, the audit checks the sampler's public void, pair-count
and tractor-length bounds against the remaining true hands of the other
three seats. The report counts checks and violations separately for each
kind of bound. A missing or spurious void refuses the replay.

Add `--check-pair-witnesses` to exercise the research proposal's unique
refused-pair pins on the same replay. This option also checks the refusal
ledger. The audit builds the public receiver mask for the faithful draw with
history-valid fill and accepted-throw conditioning, applies the shared pair
pin logic, and compares newly removed edges with the true residual hand
and burial copies. The `pair_witness` report includes the full play decision
denominator, decisions with pair refusals, individual pair refusal checks,
pins, removed card/receiver edges, and true copies excluded. A violation
records its first decision and exits 1. The report also counts upstream
errors separately on decisions with pair refusals. A false public pin or
a true copy excluded by the mask before the pair proposal also exits 1
and records the first affected decision. This check measures truth support
on the replay inventory. Fallback frequency and playing strength require
their own measurements.
