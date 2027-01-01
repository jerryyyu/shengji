# One-time backfill of House R56's ladder replays

Jerry approved replaying past rated rounds on a Mac and adding the results to the live `ladder_replays` table. Not part of the app.

- `deals.jsonl.gz` (not here): 6,022 rated rounds without a replay, exported read-only from the live server on Dec 31. Deals, levels and bankers only.
- `tree/` (not here): the live code, `2ab42ead6`, with compiled modules. `inputs.py` fingerprints the deals, that code, R56's settings and its three model files.
- `job.py`: runs `Replayer.play` on each deal. Its random choices come from a fixed local secret, so results are equal in kind to the server's, not identical.
  It goes on only if its stored fingerprints match. `same` compares its set-up with the server's own, and `check` plays finished rounds again.
- `collect.py`: writes `replays.json` only if every exported round is there once and every part has today's fingerprints.
- `import.py`: checks and adds the rows in one transaction that holds the writer lock, and lists the rows it really added.
- `check_import.py`: tries `import.py` on a made-up ladder.

The first parts were started by `first_job.py`, before fingerprints existed. `attest.py` gave them theirs while they were still running: each file was born
with its program, which is its only writer, and no input has changed since before that. `job.py check 40` also found 40 of 40 random rounds the same.

Steps: online backup of `/data/ladder.db` beside it, a rehearsal on a copy while another program writes to it, a look at the live file, then `--write`.
The next refit uses the rows. Undo: `import.py DB ADDED.json --undo`, which removes only rows this import added, and refuses a list whose import isn't known to have committed. Turning replays off doesn't remove rows.

Replays don't always repeat exactly. R56 cuts a search short after 2 seconds (`SHENGJI_PV_LEAF_GREEDY_DEADLINE`), so a busy computer can change a decision.
Of 210 random rounds played again, 3 came out differently, 2 of them with another winner. So did 5 of the 90 slowest. All 8 had taken over 12 s, against a median of 4.7 s.
They are imported as they are: it is the same R56 with the same deadline as the server's own replays, and other random choices change far more. The server and the Mac
have both replayed 482 rounds with different choices: the winner is the same in 77%, and the signed results correlate at 0.70.
