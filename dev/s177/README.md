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

The proposed Mini cohort uses control
`9475cf2b828d71a2696f40c59fd8319aa2bdec83`, disabled
`58d7846855c69fe5ac7820acacd43cafc3145133` and seed interval
`[2917700000, 2917700150)`. Set `CONTROL` and `OFF` to clean checkouts
of those revisions and build the compiled engine from source in both.
The lane supervisor supplies the existing reserved directory `OUT`,
the R55 package directory `MODELS` and the selected Python interpreter.

Under the admitted lane, the capture worker runs four serial recorders with
math libraries limited to one thread. After a separately admitted resume, add
`--resume` to continue after the validated prefix of each tape. A torn row,
a foreign header, or a changed recorder refuses while preserving the tape.

```sh
python dev/s177/capture_off_identity.py --control "$CONTROL" --off "$OFF" \
  --inputs "$MODELS" --out-dir "$OUT"
```

After sealing, the named reader uses the combined comparator.

```sh
python dev/s177/off_identity.py compare-clocks --seed0 2917700000 --deals 150 \
  --control-head 9475cf2b828d71a2696f40c59fd8319aa2bdec83 \
  --off-head 58d7846855c69fe5ac7820acacd43cafc3145133 \
  --normal-control "$OUT/control-normal.jsonl" --normal-off "$OUT/off-normal.jsonl" \
  --short-control "$OUT/control-short.jsonl" --short-off "$OUT/off-short.jsonl"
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
