# Retired code

Code that left `main` because nothing live imports it. Git keeps the bytes: check out the commit in
"last held at" to read or rerun it. A sealed packet that pins a commit still resolves; a receipt listed
here names the path, so its reader knows where the file went.

| family | paths | last held at | why | receipts that name them |
|---|---|---|---|---|
| September harvest adapters | `server/shengji/harvest/{pt1,pt0_compat,highn,luna_rpc,luna_quality,ballot_gap}.py`; the `harvest` CLI's `luna-rpc`, `pt1`, `highn`, `luna-quality`, `ballot-gap` commands | `20f5ad0ba2760828f631ba570511f100c48aaf7e` | sources and reports of closed lanes; the CLI keeps `room-log`, `human`, `ballot-capture`, `manifest` | `~/shengji-archive/2026-10-31-*/source-pins.json`, `2026-11-01-*/source-pins.json`, `2026-11-02-g3-stageB-packet-draft/source-pins.json`, `2026-11-03-ft2-packet/source-pins.json`, `2026-11-06-codex-s90-*/pins.json`, `2026-09-13/readouts/{cfv-663-step3,s10-rank-repair-20261005}/SHA256SUMS` |
| CWV bury panel and readout | `server/shengji/train/{cwv_bury_panel,cwv_bury_readout}.py` | `20f5ad0ba2760828f631ba570511f100c48aaf7e` | no importer outside each other | the same source pins |
| double-shortlist cost probe | `server/scripts/cwv_double_shortlist_cost.py` | `20f5ad0ba2760828f631ba570511f100c48aaf7e` | a one-off probe; no reader | the same source pins |
