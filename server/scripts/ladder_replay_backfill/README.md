# One-time backfill of House R56's ladder replays

Jerry approved replaying past rated rounds on this Mac and adding the results to the live `ladder_replays` table.

- `deals.jsonl.gz`: 6,022 rated rounds without a replay, exported read-only from the live server on Dec 31. Deals, levels and bankers only.
- `tree/`: the live code (branch `claude/deploy-ladder-r56-1229`, `2ab42ead6`), with compiled modules. R56 is the served policy, checked by name and model fingerprints.
- `job.py`: runs `Replayer.play` on each deal. Its random choices come from a fixed local secret, not the game's, so results are equal in kind to the server's, not identical.
- `collect.py`: checks the results against the deals and writes `replays.json`.
- `import.py`: checks rows against the database, and with `--write` adds them in one transaction. `INSERT OR IGNORE` keeps every replay the server already made.

Steps: online backup of `/data/ladder.db` beside it, a rehearsal with `--write` on a copy, a check on the live file, then `--write`. The next hourly refit uses them.
Undo: turn replays off, or delete the added rows, which `replays.json` lists.
