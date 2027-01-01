"""For the parts that first_job.py was already making before inputs were fingerprinted: attest.py PID... (one per part, while they still run, from the folder that holds models/).

A part gets its fingerprints only if all its rows must come from those inputs: its file was born in the second its program started, so it held
no earlier row; that program is the only one that has it open; and no input file has changed since before the start. Writes attest.json too."""
import json, subprocess, sys, time
from pathlib import Path
from inputs import fingerprints, need, publish
B = Path(__file__).resolve().parent; MODELS = Path.cwd(); SPEC = B.parent / 'r56.json'


def say(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True, check=True).stdout.strip()


def main():
    proof = []
    code = [p for p in (B / 'tree/shengji').rglob('*') if p.suffix in ('.py', '.so', '.json') and '__pycache__' not in p.parts]
    # the time of the last change to the content or the metadata; the deals got a second hard link later, so for them the content's
    newest = max([p.stat().st_ctime for p in (*code, *MODELS.glob('models/*.npz'), SPEC, B / 'job.py')] + [(B / 'deals.jsonl.gz').stat().st_mtime])
    for part, pid in enumerate(sys.argv[1:]):
        out = B / f'job-{part}.jsonl'
        began = time.mktime(time.strptime(say('ps', '-o', 'lstart=', '-p', pid))); born = out.stat().st_birthtime
        need(say('ps', '-o', 'command=', '-p', pid).endswith(f'{B}/job.py {part} {len(sys.argv) - 1}'), pid, 'is another program')
        need(0 <= born - began < 5, out.name, 'was not born with its program')
        need(say('lsof', '-t', str(out)) == pid, out.name, 'is open elsewhere')
        need(newest < began, 'an input changed after the start')
        proof.append({'part': part, 'pid': int(pid), 'began': began, 'born': born, 'newest_input': newest, 'rows_then': sum(1 for _ in out.open())})
    now = fingerprints(B, SPEC, MODELS, B / 'job.py')
    for part in range(len(proof)): publish(B / f'job-{part}.inputs.json', now)
    publish(B / 'attest.json', proof); print(json.dumps(proof, indent=1))


if __name__ == '__main__':
    main()
