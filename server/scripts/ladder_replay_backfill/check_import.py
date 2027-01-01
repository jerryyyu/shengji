"""Tries import.py on a made-up ladder: check_import.py, with the server's code on PYTHONPATH."""
import importlib.util, json, sqlite3, subprocess, sys, tempfile
from pathlib import Path
from shengji.ladder import schema
S = Path(__file__).resolve().parent / 'import.py'
T = Path(tempfile.mkdtemp()); DB = T / 'l.db'


def run(*a, ok=True, flags=()):
    p = subprocess.run([sys.executable, *flags, str(S), str(DB), *map(str, a)], capture_output=True, text=True)
    assert (p.returncode == 0) == ok, p.stdout + p.stderr
    return p.stdout + p.stderr


def table():
    return {tuple(r) for r in sqlite3.connect(DB).execute('SELECT * FROM ladder_replays')}


c = sqlite3.connect(DB, isolation_level=None)
c.execute('PRAGMA journal_mode=WAL')
for name in dir(schema):   # every step the schema lists, in order
    steps = getattr(schema, name)
    if isinstance(steps, list) and steps and all(isinstance(s, str) or callable(s) for s in steps):
        for step in steps: schema.apply_step(c, step)
cols = [r[1] for r in c.execute('PRAGMA table_info(ladder_games)')]


def put(name, values):
    info = list(c.execute(f'PRAGMA table_info({name})'))
    row = {r[1]: values.get(r[1], 0 if 'INT' in r[2] else b'' if 'BLOB' in r[2] else '') for r in info if r[1] in values or r[3] or r[5]}
    c.execute(f'INSERT INTO {name}({",".join(row)}) VALUES ({",".join("?" * len(row))})', list(row.values()))


for gid, status, ok in [('g1', 'finished', 1), ('g2', 'finished', 1), ('g3', 'finished', 0), ('g4', 'active', 1)]:
    put('ladder_games', {'id': gid, 'status': status, 'rated': ok, 'seats_json': '["a","b","c","d"]', 'config_json': '{}', 'result_json': '{}'})
    for no in (1, 2): put('ladder_rounds', {'game_id': gid, 'round_no': no})
server = ('g1', 1, 3, 1, 4); put('ladder_replays', dict(zip(('game_id', 'round_no', 'banker', 'winner_team', 'level_change'), server)))
ROWS = T / 'rows.json'; mine = [['g1', 1, 0, 0, 1], ['g1', 2, 0, 0, 20], ['g2', 1, 1, 1, 0], ['g2', 2, 1, 1, 2], ['g3', 1, 0, 0, 1], ['g4', 1, 0, 0, 1], ['gone', 1, 0, 0, 1]]
ROWS.write_text(json.dumps(mine))
run(ROWS); assert table() == {server}                                    # looking changes nothing
c.execute("UPDATE ladder_games SET rated = 0 WHERE id = 'g2'")           # voided after the look
run(ROWS, '--write', T / 'added.json')
assert table() == {server, ('g1', 2, 0, 0, 20)} and json.loads((T / 'added.json').read_text()) == {'committed': True, 'rows': [['g1', 2, 0, 0, 20]]}
run(ROWS, '--write', T / 'added.json', ok=False)                         # never over an earlier list
run(ROWS, '--write', T / 'again.json'); assert json.loads((T / 'again.json').read_text())['rows'] == []
run(T / 'added.json', '--undo'); assert table() == {server}              # the server's own row stays
for bad in ([['g1', 2, 4, 0, 1]], [['g1', 2, 0, 0, -1]], [['g1', 2, 0, 0, 1]] * 2, [['g1', 2, 0, 0, 1.5]]):
    (T / 'bad.json').write_text(json.dumps(bad)); run(T / 'bad.json', '--write', T / 'x.json', ok=False, flags=['-O'])
assert table() == {server}
# overlapping runs with one list: one adds the rows and keeps its list, the others stop before they touch anything
runs = [subprocess.Popen([sys.executable, str(S), str(DB), str(ROWS), '--write', str(T / 'race.json')], stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(6)]
assert sorted(p.wait() for p in runs) == [0, 1, 1, 1, 1, 1]
assert json.loads((T / 'race.json').read_text()) == {'committed': True, 'rows': [['g1', 2, 0, 0, 20]]}
run(T / 'race.json', '--undo'); assert table() == {server}
# a void that arrives while the import holds the lock has to wait, so the checks still hold at the commit
spec = importlib.util.spec_from_file_location('imp', S); imp = importlib.util.module_from_spec(spec); spec.loader.exec_module(imp)
c.execute("UPDATE ladder_games SET rated = 1 WHERE id = 'g2'")
a = sqlite3.connect(DB, isolation_level=None); a.row_factory = sqlite3.Row; a.execute('BEGIN IMMEDIATE')
late = sqlite3.connect(DB, isolation_level=None, timeout=.2); real = imp.rated


def rated_then_void(conn, games):
    got = real(conn, games)
    try: late.execute("UPDATE ladder_games SET rated = 0 WHERE id = 'g2'")
    except sqlite3.OperationalError as e: assert 'locked' in str(e); return got
    raise AssertionError('the void got in')


real_publish, sys.argv = imp.publish, ['import.py', str(DB), str(ROWS), '--write', str(T / 'failed.json')]


def fails(path, data):
    real_publish(path, data); raise OSError('disk')


a.execute('ROLLBACK'); imp.publish = fails   # the list reaches the disk, the commit never happens, then the server makes the same replay itself
try: imp.main(); raise AssertionError('no error')
except OSError: pass
assert table() == {server} and (T / 'failed.json').exists()
same = ('g1', 2, 0, 0, 20); c.execute('INSERT INTO ladder_replays VALUES (?, ?, ?, ?, ?)', same)
assert 'refused' in run(T / 'failed.json', '--undo', ok=False) and table() == {server, same}
c.execute('DELETE FROM ladder_replays WHERE round_no = 2'); a.execute('BEGIN IMMEDIATE')
imp.rated = rated_then_void
assert len(imp.add(a, [tuple(r) for r in mine], T)) == 3; a.execute('ROLLBACK'); assert table() == {server}
print('import.py: all cases pass')
