"""Add locally made replays to a ladder database, or take exactly those away again. Run on the server with the app's Python.

  import.py DB ROWS.json                    only looks
  import.py DB ROWS.json --write ADDED.json     adds them, and lists the rows it really added in ADDED.json
  import.py DB ADDED.json --undo                removes the rows in ADDED.json that still have the same values, if that import is known to have committed

A row is added only if its round is rated at that moment and has no replay. One transaction, which holds the writer lock throughout: all or none.
"""
import json, os, sqlite3, sys, time
from pathlib import Path
sys.path.insert(0, '/app/server')
from shengji.ladder import exposure

COLUMNS = 'game_id, round_no, banker, winner_team, level_change'
MINE = 'game_id = ? AND round_no = ? AND banker = ? AND winner_team = ? AND level_change = ?'


def need(ok, *why):
    """An explicit check, because ``python -O`` drops assertions."""
    if not ok:
        raise SystemExit(f'refused: {" ".join(map(str, why))}')


def publish(path, data):
    new = Path(f'{path}.new')
    with new.open('w') as f:
        f.write(json.dumps(data)); f.flush(); os.fsync(f.fileno())
    os.replace(new, path)


def read(path, undo):
    text = Path(path).read_text()
    need(text, path, 'is empty: its import never got that far')
    data = json.loads(text)
    if undo:
        need(isinstance(data, dict) and data.get('committed') is True, 'this list does not say its import committed; compare it with the backup by hand')
        data = data['rows']
    rows = [tuple(r) for r in data]
    need(len({r[:2] for r in rows}) == len(rows), 'the same round twice')
    for r in rows:
        gid, no, banker, team, change = r
        need(isinstance(gid, str) and all(type(x) is int for x in r[1:]) and no > 0 and banker in range(4) and team in (0, 1) and change >= 0, 'bad row', r)
    return rows


def saved(conn):
    return {tuple(r) for r in conn.execute(f'SELECT {COLUMNS} FROM ladder_replays')}


def rated(conn, games):
    return {(gid, r[0]) for gid, _seats, stop in exposure.rated_games(conn) if gid in games
            for r in conn.execute('SELECT round_no FROM ladder_rounds WHERE game_id = ? AND (? IS NULL OR round_no < ?)', (gid, stop, stop))}


def add(conn, rows, out):
    """Inside the transaction, so nobody can void a game or add a replay between the checks and the commit."""
    before, now = saved(conn), rated(conn, {r[0] for r in rows})
    good, have = [r for r in rows if r[:2] in now], {r[:2] for r in before}
    print(len(rows), 'rows;', len(rows) - len(good), 'not rated now;', sum(r[:2] in have for r in good), 'already replayed;', len(before), 'replays before')
    if out is None:
        return None
    added = [r for r in good if conn.execute(f'INSERT INTO ladder_replays({COLUMNS}) VALUES (?, ?, ?, ?, ?) ON CONFLICT(game_id, round_no) DO NOTHING', r).rowcount == 1]
    need({r[:2] for r in added} == {r[:2] for r in good} - have, 'not the rows expected')
    need(saved(conn) == before | set(added), 'the table is not the old rows plus the new ones')
    return added


def undo(conn, rows):
    before = saved(conn)
    gone = [r for r in rows if conn.execute(f'DELETE FROM ladder_replays WHERE {MINE}', r).rowcount == 1]
    need(saved(conn) == before - set(gone), 'not the rows expected')
    print(len(gone), 'of', len(rows), 'rows removed')


def main():
    os.nice(19)
    db, rows, todo = sys.argv[1], read(sys.argv[2], '--undo' in sys.argv), sys.argv[3:]
    need(todo in ([], ['--undo']) or len(todo) == 2 and todo[0] == '--write', 'usage: see the top of this file')
    out = Path(todo[1]) if todo[:1] == ['--write'] else None
    if out is not None:   # reserved before anything else, so an overlapping run can't replace this one's list
        try: out.open('x').close()
        except FileExistsError: need(False, out, 'exists')
    conn = sqlite3.connect(f'file:{db}?mode={"rw" if todo else "ro"}', uri=True, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys=ON')
    conn.execute('BEGIN IMMEDIATE' if todo else 'BEGIN')
    began = time.monotonic()
    try:
        added = undo(conn, rows) if todo == ['--undo'] else add(conn, rows, out)
        if out is not None:   # says committed only once it has; a failure in between leaves a list that --undo refuses
            publish(out, {'committed': False, 'rows': added})
        conn.execute('COMMIT')
    except BaseException:
        if conn.in_transaction: conn.execute('ROLLBACK')
        raise
    if out is not None:
        publish(out, {'committed': True, 'rows': added})
    if todo:
        print('held the writer lock for', round(time.monotonic() - began, 2), 's;', len(saved(conn)), 'replays now', *([f'; {len(added)} added'] if out else []))
    conn.close()


if __name__ == '__main__':
    main()
