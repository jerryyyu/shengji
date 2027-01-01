"""Check the finished job files against the deals and write replays.json, the rows for import.py."""
import glob, gzip, json
from pathlib import Path
B = Path(__file__).resolve().parent
deals = {(d['game'], d['round']): d for d in map(json.loads, gzip.open(B / 'deals.jsonl.gz', 'rt'))}
rows = {}
for f in sorted(glob.glob(str(B / 'job-?.jsonl'))):
    for r in map(json.loads, open(f)):
        gid, no = r['round'].rsplit('-', 1); key = gid, int(no); d = deals[key]
        assert key not in rows, key
        assert r['banker'] in range(4) and r['winner_team'] in (0, 1) and 0 <= r['level_change'] <= 13, r
        assert d['banker'] is None or d['banker'] == r['banker'], r   # only a first round chooses its banker
        rows[key] = [gid, int(no), r['banker'], r['winner_team'], r['level_change']]
(B / 'replays.json').write_text(json.dumps([rows[k] for k in sorted(rows)]))
print(len(rows), 'of', len(deals), 'rounds; largest level change', max(r[4] for r in rows.values()))
