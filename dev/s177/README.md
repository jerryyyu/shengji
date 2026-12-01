# R55 disabled-fallback identity

The identity check runs the complete R55 consumer twice from separate clean
checkouts. The control uses the source before the fallback change and its
canonical configuration. The second checkout includes the change and sets
`SHENGJI_PV_POLICY_FALLBACK=0` explicitly. Both build four served bots per
deal from the same hash-verified R55 packages. The census driver plays legal
rounds with the same deal and bot seeds under the original serving budgets.

For an admitted cohort, set `CONTROL` and `OFF` to the two exact checkouts,
`CONTROL_HEAD` and `OFF_HEAD` to their full reviewed heads, `MODELS` to
the R55 packages, and `SEED0` to the reviewed window start. Build the compiled
engine from source in both checkouts before recording. Run each arm in a
separate Python process using the same interpreter and host settings.

```sh
export SHENGJI_FAST=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
python dev/s177/off_identity.py record --source "$CONTROL" --head "$CONTROL_HEAD" \
  --arm control --seed0 "$SEED0" --inputs "$MODELS" --out control.jsonl
python dev/s177/off_identity.py record --source "$OFF" --head "$OFF_HEAD" \
  --arm off --seed0 "$SEED0" --inputs "$MODELS" --out off.jsonl
python dev/s177/off_identity.py compare --control control.jsonl --off off.jsonl \
  --control-head "$CONTROL_HEAD" --off-head "$OFF_HEAD"
```

The comparison requires at least 150 distinct deals, full declare, bury and
play traces, and completed competitive 64-world search on each deal. It
compares requested moves, committed cards, census decision receipts and round
results after removing elapsed play times. A refused throw consumes only the
cards that the engine commits. Matched budget fallbacks count in the report. A different
budget decision can cause an identity failure, even with the same code and
actions before the timeout. Investigate the reported seed and differing
fields. Preserve partial tapes and all scheduled deals.
