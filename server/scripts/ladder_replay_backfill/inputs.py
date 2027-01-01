"""What a set of replays was made from: the deals, the code and House R56, as fingerprints. job.py stores them and collect.py compares them."""
import gzip, hashlib, json, os
from pathlib import Path


def need(ok, *why):
    """An explicit check, because ``python -O`` drops assertions."""
    if not ok:
        raise SystemExit(f'refused: {" ".join(map(str, why))}')


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_deals(path):
    deals = [json.loads(line) for line in gzip.open(path, 'rt')]
    need(len({(d['game'], d['round']) for d in deals}) == len(deals), 'the same round twice in', path)
    return deals


def fingerprints(folder, spec, models, job):
    """spec is R56's policy and settings; its model files are under models; job is the program that sets up the rounds and holds the decision seed."""
    code = hashlib.sha256()
    files = sorted(p for p in (folder / 'tree/shengji').rglob('*') if p.suffix in ('.py', '.so', '.json') and '__pycache__' not in p.parts)
    for p in files:
        code.update(f'{p.relative_to(folder)} {sha(p)}\n'.encode())
    config = json.loads(Path(spec).read_text())
    weights = {v: sha(models / v) for v in config['env'].values() if v.endswith('.npz')}
    need(files and len(weights) == 3, 'code or model files are missing')
    return {'job': sha(job), 'deals': sha(folder / 'deals.jsonl.gz'), 'code': code.hexdigest(), 'policy': sha(spec), 'models': weights}


def publish(path, data):
    """All of the file or none of it."""
    new = Path(f'{path}.new')
    with new.open('w') as f:
        f.write(json.dumps(data)); f.flush(); os.fsync(f.fileno())
    os.replace(new, path)
