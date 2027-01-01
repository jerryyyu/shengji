"""For the parts that first_job.py was already making before inputs were fingerprinted: attest.py PID... (one per part, while they still run, from the folder that holds models/).

A part gets its fingerprints only if all its rows must come from those inputs: its file was born in the second its program started, so it held
no earlier row; that program is the only one that has it open; no input file has changed since before the start; and the program and the worker it
started with both have the compiled code of tree/ loaded, tree/ as their import path, and the three model files as their settings. Writes attest.json too."""
import json, subprocess, sys, time
from pathlib import Path
from inputs import fingerprints, need, publish
B = Path(__file__).resolve().parent; MODELS = Path.cwd(); SPEC = B.parent / 'r56.json'


def say(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True, check=True).stdout.strip()


def setting(pid, name):
    return next((w.split('=', 1)[1] for w in say('ps', 'eww', '-o', 'command=', '-p', pid).split() if w.startswith(f'{name}=')), None)


def loaded(pid):
    """Its working folder, and every compiled module it has in memory."""
    names = [l[1:] for l in say('lsof', '-a', '-d', 'cwd,txt,mem', '-Fn', '-p', pid).splitlines() if l.startswith('n')]
    return [n for n in names if Path(n).is_dir()], sorted({n for n in names if n.endswith('.so')})


def app_modules(modules, tree):
    """Those of any copy of the app, installed ones too: a folder named shengji is in their path. All must be from tree."""
    app = [m for m in modules if 'shengji' in Path(m).parts]
    need(app, 'no compiled app code is loaded')
    strange = [m for m in app if not Path(m).is_relative_to(tree / 'shengji')]
    need(not strange, 'code from elsewhere is loaded:', strange)
    return app


def start(pid):
    return time.mktime(time.strptime(say('ps', '-o', 'lstart=', '-p', pid)))


def same_code(part, pid, began):
    """The program, and its model worker, which a restart would have given a later start."""
    env = json.loads(SPEC.read_text())['env']
    worker, = [p for p in say('pgrep', '-P', pid).split() if 'spawn_main' in say('ps', '-o', 'command=', '-p', p)]
    need(0 <= start(worker) - began < 5, part, 'has had another worker')
    found = {}
    for who, p in ('program', pid), ('worker', worker):
        need(setting(p, 'PYTHONPATH') == str(B / 'tree'), part, who, 'has another import path')
        cwd, modules = loaded(p)
        need(cwd == [str(MODELS)], part, who, 'has another working folder', cwd)
        found[who] = {'app': [str(Path(m).relative_to(B)) for m in app_modules(modules, B / 'tree')], 'other': [Path(m).name for m in modules if 'shengji' not in Path(m).parts]}
    models = {k: v for k, v in env.items() if v.endswith('.npz')}
    need(len(models) == 3 and all(setting(worker, k) == v for k, v in models.items()), part, 'has other models')
    need(setting(worker, 'SHENGJI_BOT') == json.loads(SPEC.read_text())['policy'], part, 'plays another policy')
    return {'worker': int(worker), 'loaded': found, 'models': models}


def main():
    proof = []
    code = [p for p in (B / 'tree/shengji').rglob('*') if p.suffix in ('.py', '.so', '.json') and '__pycache__' not in p.parts]
    # the time of the last change to the content or the metadata; the deals got a second hard link later, so for them the content's
    newest = max([p.stat().st_ctime for p in (*code, *MODELS.glob('models/*.npz'), SPEC, B / 'job.py')] + [(B / 'deals.jsonl.gz').stat().st_mtime])
    for part, pid in enumerate(sys.argv[1:]):
        out = B / f'job-{part}.jsonl'
        began = start(pid); born = out.stat().st_birthtime
        need(say('ps', '-o', 'command=', '-p', pid).endswith(f'{B}/job.py {part} {len(sys.argv) - 1}'), pid, 'is another program')
        need(0 <= born - began < 5, out.name, 'was not born with its program')
        need(say('lsof', '-t', str(out)) == pid, out.name, 'is open elsewhere')
        need(newest < began, 'an input changed after the start')
        proof.append({'part': part, 'pid': int(pid), 'began': began, 'born': born, 'newest_input': newest, 'rows_then': sum(1 for _ in out.open()), **same_code(part, pid, began)})
    now = fingerprints(B, SPEC, MODELS, B / 'job.py')
    for part in range(len(proof)): publish(B / f'job-{part}.inputs.json', now)
    publish(B / 'attest.json', proof); print(json.dumps(proof, indent=1))


if __name__ == '__main__':
    main()
