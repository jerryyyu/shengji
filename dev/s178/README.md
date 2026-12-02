# R55 greedy reply inventory

R55 evaluates RT4's top four simulated replies and appends the heuristic follow
when it is missing. The diagnostic prices a conditional replacement. On a
clone with the extra slot, use RT4 rank five. Keep the served order, shortlist
width, reply value head and selection rule. Rank five can name the same move
as the heuristic, so the report counts additions and distinct swaps separately.

Run the fixture from the repository root with the compiled engine and a
directory containing the R55 manifest's package files.

```sh
SHENGJI_FAST=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
  python -m dev.s178.reply_inventory --inputs /path/to/r55/packages
```

The fixture plays seed 8 legally to an eight-card third-seat decision. Every
sampled world and admitted root move produces one last-seat reply clone.
The probe checks that both arms see identical clones and that tracing preserves
the uninstrumented R55 root move and values. It checks the reply denominator
and evaluation count against the live R55 decision record. The root double
dummy regret uses the actual remaining hands and the full legal root ballot.
The RT4 reply value delta uses the responding seat's team and includes
additions where both sources supply the same move.

The fixture was chosen to exercise the swap path. Its counts describe this
root only. The wall-clock figures include tracing and the current rank-five
implementation's dense ranking. R55's package and search settings come from
the S171 census with the existing `teacher-unbudgeted` override. Timing from
this diagnostic cannot estimate serving budget fallbacks or host capacity.

The same entry point can capture one complete deal using the served R55
configuration and the S171 first/fixed-banker schedule.

```sh
SHENGJI_FAST=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
  python -m dev.s178.reply_inventory --inputs /path/to/r55/packages --deal-seed 8 --seed0 8
```

Each play appears in `roots` in decision order. Only third-seat roots can
reach `measured`; the other seats are `outside_scope`. Third-seat rows can
also be `skipped_exact`, `skipped_single_candidate`, or `invalid`. A
`measured` row keeps the comparison even when it has zero additions or
changes. The comparison uses pre-decision snapshots after the served deal
ends and checks the traced control against the recorded live move, values,
and ballot. Its trace timings are diagnostic. Clone counts within a deal
share worlds and root candidates, so uncertainty belongs at the deal level.

Every v3 deal records the clean capture checkout's HEAD, the full unified
package SHA used by the served environment and the wall seconds spent in the
deal and its replay. The reader verifies source equality across all deals.
Use `--source-head` to bind the cohort to an admitted revision. It also checks
the recorded skip flags and admitted count against each measured or skipped
root. An exact skip requires multiple candidates and replayed hands within
the R55 exact-follow limit. Double-dummy unavailability records whether the
hand cap, incomplete legal enumeration or solver prevented the read. Only a
hand above the DD cap can use the hand-size reason. A historical v2 capture
can still be read as a fixture. Population summaries require v3 throughout.
For a population capture, fix worker count and host contention at admission.
Count each failed or interrupted seed in the denominator and preserve its
attempt. Replaying it under a different wall-clock load can change the deal.

A capture can publish a new file with `--output /path/to/8.json`. Pass the
completed files in ascending seed order to the summary entry point.

```sh
python -m dev.s178.reply_summary --seed0 8 --deals 1 /path/to/8.json
```

The summary replays the recorded moves to verify the banker schedule, outcome
and root coverage. Any invalid root returns `INVALID` and emits coverage and
failure locations only. Valid input below 200 deals returns `FIXTURE`. The
summary preserves zero-addition and unchanged roots. Double-dummy reporting
includes paired swap-minus-served regret and availability by kind per deal
and overall. Population pricing requires zero solver or legal-listing
failures among in-scope measured roots. If any occur, the summary returns
`INVALID` with coverage and availability counts only. Roots over the DD
hand-size cap remain valid exclusions. Traced timings include instrumentation
and are diagnostic.

## Next-trick lead

The next-trick heuristic lead belongs to the optional PV tree continuation
`trick-next-heuristic`. Its dispatch requires a tree configuration, which
R55 leaves unset. In R55, the greedy value leaf's stop target is the first
trick boundary after the decision. The ordinary heuristic finish used when
the greedy finish yields likewise stops at the end of that trick. Heuristic
replies within that trick belong to the current-trick inventory above.

The pinned R55 fixture checks that the served greedy call finishes 320 clones
with the next trick open and unled. R55's next-trick lead contributes zero
calls by configuration. Count only reachable heuristic sites in the R55
inventory.
