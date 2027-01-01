"""Add locally made replays to a ladder database: import.py DB ROWS.json [--write].

Run on the server with the app's Python. Without --write it only checks. A row counts only if its round is rated and the
ladder would replay it itself. A round that already has a replay keeps it. One transaction: all rows or none."""
import json, os, sqlite3, sys
sys.path.insert(0, '/app/server')
from shengji.ladder import exposure

def main():
    os.nice(19)
    db, rows, write = sys.argv[1], [tuple(r) for r in json.load(open(sys.argv[2]))], '--write' in sys.argv[3:]
    conn = sqlite3.connect(f'file:{db}?mode={"rw" if write else "ro"}', uri=True, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys=ON')
    assert len({r[:2] for r in rows}) == len(rows), 'the same round twice'
    for gid, no, banker, team, change in rows:
        assert isinstance(gid, str) and type(no) is int and banker in range(4) and team in (0, 1) and type(change) is int and 0 <= change <= 13, (gid, no)
    rated = set()
    for gid, _seats, stop in exposure.rated_games(conn):
        rated |= {(gid, r[0]) for r in conn.execute('SELECT round_no FROM ladder_rounds WHERE game_id = ? AND (? IS NULL OR round_no < ?)', (gid, stop, stop))}
    known = {(r[0], r[1]) for r in conn.execute('SELECT game_id, round_no FROM ladder_replays')}
    good = [r for r in rows if r[:2] in rated]
    print(len(rows), 'rows;', len(rows) - len(good), 'not rated now;', sum(r[:2] in known for r in good), 'already replayed;', len(known), 'replays before;', len(rated), 'rated rounds')
    if write:
        conn.execute('BEGIN IMMEDIATE')
        try:
            conn.executemany('INSERT OR IGNORE INTO ladder_replays(game_id, round_no, banker, winner_team, level_change) VALUES (?, ?, ?, ?, ?)', good)
        except BaseException:
            conn.execute('ROLLBACK'); raise
        conn.execute('COMMIT')
        after = {(r[0], r[1]) for r in conn.execute('SELECT game_id, round_no FROM ladder_replays')}
        assert {r[:2] for r in good} <= after and known <= after
        print(len(after), 'replays after;', f'{len(after & rated) / len(rated):.1%} of rated rounds')
    conn.close()

if __name__ == '__main__':
    main()
