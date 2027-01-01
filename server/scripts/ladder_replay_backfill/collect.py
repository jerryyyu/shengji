"""Check the finished job files against the deals and write replays.json, the rows for import.py. Every exported round must be there, once. Run it from the folder that holds models/."""
import json
from pathlib import Path
from inputs import fingerprints, need, publish, read_deals
B = Path(__file__).resolve().parent


def main():
    deals = {(d['game'], d['round']): d for d in read_deals(B / 'deals.jsonl.gz')}
    now, rows = [fingerprints(B, B.parent / 'r56.json', Path.cwd(), B / j) for j in ('job.py', 'first_job.py')], {}
    for f in sorted(B.glob('job-*.jsonl')):
        meta = f.with_suffix('.inputs.json')
        need(meta.exists() and json.loads(meta.read_text()) in now, f.name, 'was made from other inputs, or does not say')
        for r in map(json.loads, f.open()):
            gid, no = r['round'].rsplit('-', 1); key = gid, int(no)
            need(key in deals, 'not exported:', key); need(key not in rows, 'twice:', key)
            need(r['banker'] in range(4) and r['winner_team'] in (0, 1) and type(r['level_change']) is int and r['level_change'] >= 0, 'bad row', r)
            need(deals[key]['banker'] in (None, r['banker']), 'another banker', r)   # only a first round chooses its banker
            rows[key] = [*key, r['banker'], r['winner_team'], r['level_change']]
    need(rows.keys() == deals.keys(), len(deals.keys() - rows.keys()), 'rounds are missing')
    publish(B / 'replays.json', [rows[k] for k in sorted(rows)])
    print(len(rows), 'of', len(deals), 'rounds; largest level change', max(r[4] for r in rows.values()))


if __name__ == '__main__':
    main()
