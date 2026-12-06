# Retired code

Code that left `main` because nothing live imports it. Git keeps the bytes: check out the commit in
"last held at" to read or rerun it. A sealed packet that pins a commit still resolves; a receipt listed
here names the path, so its reader knows where the file went.

| family | paths | last held at | why | receipts that name them |
|---|---|---|---|---|
| September harvest adapters | `server/shengji/harvest/{pt1,pt0_compat,highn,luna_rpc,luna_quality,ballot_gap}.py`; the `harvest` CLI's `luna-rpc`, `pt1`, `highn`, `luna-quality`, `ballot-gap` commands | `20f5ad0ba2760828f631ba570511f100c48aaf7e` | sources and reports of closed lanes; the CLI keeps `room-log`, `human`, `ballot-capture`, `manifest` | `~/shengji-archive/2026-10-31-*/source-pins.json`, `2026-11-01-*/source-pins.json`, `2026-11-02-g3-stageB-packet-draft/source-pins.json`, `2026-11-03-ft2-packet/source-pins.json`, `2026-11-06-codex-s90-*/pins.json`, `2026-09-13/readouts/{cfv-663-step3,s10-rank-repair-20261005}/SHA256SUMS` |
| CWV bury panel and readout | `server/shengji/train/{cwv_bury_panel,cwv_bury_readout}.py` | `20f5ad0ba2760828f631ba570511f100c48aaf7e` | no importer outside each other | the same source pins |
| double-shortlist cost probe | `server/scripts/cwv_double_shortlist_cost.py` | `20f5ad0ba2760828f631ba570511f100c48aaf7e` | a one-off probe; no reader | the same source pins |
| finished `dev/` lanes, part 1 | `dev/s151` (S151, parked 12-04), `dev/s168` (S168, closed), `dev/s174` (S174, parked 11-30), `dev/s179` (S179, done 12-05), `dev/gumbel_puct` (S205, parked 12-03), `dev/overruff` | `c243e584b3e0f89ff6c7070425968432bf8c0972` | each lane's row is parked, closed or done, and unparking needs a new mechanism; no live code imports them | `~/fleet/{codex-s151-r55-tail-v1,v2; codex-s168-fit-v1; codex-s168-full-fit-v1; codex-s174-stage-a-v1,v2,capacity-v1; claude-s179-mini-dec05; claude-dev-s205-dec03; claude-dev-s205b-dec03; codex-s205-mini-first-chunk-dec03; codex-1847-*; codex-1875-screen-v1}`, `~/shengji-archive/2026-09-13/readouts/{s174-stage-a,s205}` |
