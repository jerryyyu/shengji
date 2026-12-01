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

`measure_root(side, root, seed)` accepts additional legal third-seat roots in
a serial diagnostic process. To estimate frequency over a population, sample
roots independently of this rule and count every eligible root, including
those with a zero numerator. Track exact-stage skips and incomplete or
uncovered decisions explicitly. Clone counts within a deal share worlds and
root candidates, so uncertainty belongs at the deal level.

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
