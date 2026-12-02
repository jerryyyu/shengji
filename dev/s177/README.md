# R55 disabled-fallback identity

The identity check runs the complete R55 consumer from separate clean
checkouts, with the same seeds and hash-verified packages in both. The
control checkout predates the change. The candidate sets
`SHENGJI_PV_POLICY_FALLBACK=0` explicitly.

Each deal starts a deterministic clock at zero, advancing `2^-20` seconds
per clock read. Both modes keep the real budget-aware search path. The normal
mode keeps the R55 three-second play budget and requires zero play fallbacks.
The short mode allows 512 clock steps per play decision.
It requires at least one matched play-budget fallback across the cohort and
completed competitive search on every deal. Declare and bury keep their served
budgets in both modes, and any recorded fallback there fails the comparison.
These clock steps are a test input. They carry no wall-time or strength claim.

For an admitted cohort, set `CONTROL` and `OFF` to the two exact checkouts,
`CONTROL_HEAD` and `OFF_HEAD` to their full reviewed heads, `MODELS` to
the R55 packages, and `SEED0` to the reviewed window start. Build the compiled
engine from source in both checkouts before recording. Run each arm in a
separate Python process using the same interpreter and host settings.

```sh
set -e
export SHENGJI_FAST=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
for mode in normal short; do
  python dev/s177/off_identity.py record --source "$CONTROL" --head "$CONTROL_HEAD" \
    --arm control --clock-mode "$mode" --seed0 "$SEED0" --inputs "$MODELS" --out "control-$mode.jsonl"
  python dev/s177/off_identity.py record --source "$OFF" --head "$OFF_HEAD" \
    --arm off --clock-mode "$mode" --seed0 "$SEED0" --inputs "$MODELS" --out "off-$mode.jsonl"
done
python dev/s177/off_identity.py compare-clocks --seed0 "$SEED0" --deals 150 \
  --control-head "$CONTROL_HEAD" --off-head "$OFF_HEAD" \
  --normal-control control-normal.jsonl --normal-off off-normal.jsonl \
  --short-control control-short.jsonl --short-off off-short.jsonl
```

The combined reader checks the reserved interval and the ordered deck identities across clocks.
Both comparisons must pass for the disabled-flag gate. Each checks at least
150 distinct complete deals and compares the requested moves, committed cards,
decision receipts, and round results after removing elapsed play times.
A refused throw consumes only the cards that the engine commits. Each verdict
includes the SHA-256 of every canonical tape by seed and a cohort SHA-256 that
binds both headers and the digest map. The digests use compact sorted-key
JSON encoded in UTF-8, without a trailing newline. Preserve partial tapes on
failure.
