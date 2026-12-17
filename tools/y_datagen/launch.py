#!/usr/bin/env python3
"""Admit a pinned capture or an explicitly released continuation of its partial store."""
from __future__ import annotations
import argparse
import hashlib
import json
import math
import os
import plistlib
import runpy
from pathlib import Path
from collections import Counter
from itertools import pairwise
import shutil
import signal
import socket
import subprocess
import sys
import time

class Refused(RuntimeError):
    pass

def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def _spec(path, expected):
    data = Path(path).read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise Refused('spec SHA256 mismatch')
    return json.loads(data)

def _release(path, launcher_sha, spec_sha):
    got = json.loads(Path(path).read_text())
    if got != {'launcher_sha256': launcher_sha, 'spec_sha256': spec_sha}:
        raise Refused('RELEASE pins mismatch')

def present(path):
    return os.path.lexists(path)

def _census(observer_argv=None, *, corun=None):
    # ucomm keeps the executable name when macOS truncates a long executable path.
    rows = subprocess.check_output(['ps', '-axww', '-o', 'pid=,ppid=,ucomm=,args='], text=True)
    parsed = [r.split(None, 3) for r in rows.splitlines() if r.strip()]
    if not parsed or any(len(r) != 4 for r in parsed):
        raise Refused('incomplete process census')
    parents = {int(r[0]): int(r[1]) for r in parsed}
    commands = {int(pid): (Path(comm).name.lower(), argv) for pid, _, comm, argv in parsed}
    ignored = set()
    pid = os.getpid()
    while pid and pid not in ignored:
        ignored.add(pid)
        pid = parents.get(pid, 0)
    matched_corun = False
    for raw_pid, raw_parent, comm, argv in parsed:
        if int(raw_pid) in ignored:
            continue
        exe = Path(comm).name.lower()
        if 'python' in exe and argv == observer_argv:
            continue
        if corun and 'python' in exe and not matched_corun:
            binding = corun.get((commands.get(int(raw_parent)), argv))
            if binding is not None:
                _check_corun_release(*binding)
                matched_corun = True
                continue
        if ('python' in exe and any(s in argv for s in ('shengji', 'trajectory', 'gen-hybrid', 'claude-'))
                or exe in ('bash', 'sh', 'zsh') and '--arm' in argv):
            raise Refused(f'competing process {raw_pid}: {argv[:180]}')

def _s190_census_binding(spec):
    child = spec['s190_baseline_argv']
    lane = Path.home() / 'fleet' / 'claude-s190-corun'
    words = child.split() if isinstance(child, str) else []
    baseline = ('--variant', 'baseline', '--device', 'mps', '--threads', '1')
    variant = words.index('--variant') if words.count('--variant') == 1 else len(words)
    if ('tranche_reservation' not in spec or 'declare_teacher' not in spec or child != ' '.join(words)
            or words[1:4] != ['-B', '-m', 'dev.s190.scratch_polish']
            or tuple(words[variant:variant + len(baseline)]) != baseline):
        raise Refused('S190 co-run requires a labeled tranche and exact MPS command')
    bindings = {}
    arm_sets = (
        ('arms.r2', ('baseline', 'end-only', 'wide')),
        ('arms.r3', ('end-only', 'wide')),
        ('arms.r4', ('wide',)),
    )
    for name, arms in arm_sets:
        wrapper = lane / f'{name}.sh'
        sha = spec['files'].get(str(wrapper))
        if not sha:
            continue
        if wrapper.resolve() != wrapper:
            raise Refused('S190 supervisor path is not canonical')
        parent = ('bash', f'bash {wrapper}')
        for arm in arms:
            argv = child.replace(' --variant baseline ', f' --variant {arm} ', 1)
            bindings[parent, argv] = lane / f'{name}.{arm}.RELEASE', sha
    if not bindings:
        raise Refused('S190 co-run requires a pinned supervisor')
    return bindings


def _smolgen_census_binding(spec: dict) -> dict[tuple[tuple[str, str], str], tuple[Path, str]]:
    binding = spec['smolgen_corun']
    if ('tranche_reservation' not in spec or 'declare_teacher' not in spec
            or not isinstance(binding, dict)
            or set(binding) != {'plan', 'supervisor', 'process_python', 'releases'}):
        raise Refused('Smolgen co-run requires a labeled tranche and a plan, supervisor and RELEASE paths')
    plan, supervisor, process_python = (Path(binding[key]) for key in ('plan', 'supervisor', 'process_python'))
    releases = binding['releases']
    arms = ('control', 'treatment')
    if not isinstance(releases, dict) or set(releases) != set(arms) or releases['control'] == releases['treatment']:
        raise Refused('Smolgen co-run requires two RELEASE paths')
    if (any(path.resolve() != path or str(path) not in spec['files']
            for path in (plan, supervisor, process_python))
            or any(char.isspace() for char in str(supervisor))):
        raise Refused('Smolgen co-run requires a pinned canonical plan, supervisor and Python executable')
    commands = _spec(plan, spec['files'][str(plan)]).get('argv')
    if not isinstance(commands, dict) or set(commands) != set(arms):
        raise Refused('Smolgen co-run requires exactly the control and treatment commands')

    bindings = {}
    for arm in arms:
        argv = commands[arm]
        release = Path(releases[arm])
        if (not isinstance(argv, list)
                or any(not isinstance(arg, str) or not arg or any(c.isspace() for c in arg) for arg in argv)
                or argv[1:5] != ['-B', '-m', 'shengji.train.unified_readout', 'train']
                or release.resolve() != release):
            raise Refused(f'invalid Smolgen {arm} census binding')
        device = [value for flag, value in pairwise(argv) if flag == '--device']
        dimensions = [value for flag, value in pairwise(argv) if flag == '--smolgen-dim']
        if device != ['mps'] or dimensions != ([] if arm == 'control' else ['16']) or argv[-1] in ('--device', '--smolgen-dim'):
            raise Refused(f'invalid Smolgen {arm} device or dimension')
        # macOS reports the framework executable after the venv shim has exec'd it.
        bindings[('bash', f'bash {supervisor} {arm}'), ' '.join((str(process_python), *argv[1:]))] = (
            release, spec['files'][str(supervisor)])
    return bindings


def _check_corun_release(release, sha):
    if (release.resolve() != release or not release.is_file() or release.stat().st_size != 65
            or release.read_text() != f'{sha}\n'):
        raise Refused('co-run arm RELEASE does not match the pinned supervisor')

def _volume(uuid, *, internal):
    info = plistlib.loads(subprocess.check_output(
        ['/usr/sbin/diskutil', 'info', '-plist', uuid], timeout=10))
    if (info.get('VolumeUUID') != uuid or info.get('Internal') is not internal
            or not info.get('MountPoint')):
        raise Refused('expected volume is unavailable or has the wrong storage type')
    mount = Path(info['MountPoint'])
    if mount.stat().st_dev != Path(info['DeviceNode']).stat().st_rdev:
        raise Refused('expected a mounted volume')
    return mount


def _tranche_volumes(spec, out):
    if 'tranche_volumes' not in spec:
        return None
    volumes = spec['tranche_volumes']
    internal = _volume(volumes['internal_uuid'], internal=True)
    archive = _volume(volumes['archive_uuid'], internal=False)
    device = internal.stat().st_dev
    if (out.is_symlink() or out.parent.stat().st_dev != device
            or (out.exists() and out.stat().st_dev != device) or archive.stat().st_dev == device):
        raise Refused('leg output must use the reviewed internal volume')
    if not (150 <= spec['stop_disk_gib'] <= spec['admit_disk_gib'] - 7):
        raise Refused('internal admission must cover the floor and a full leg')
    return internal, device, archive, archive.stat().st_dev


def _archive_headroom(volumes):
    if volumes is None:
        return True
    internal, internal_device, archive, archive_device = volumes
    try:
        return (internal.stat().st_dev == internal_device and archive.stat().st_dev == archive_device
                and shutil.disk_usage(archive).free >= 175 * 2**30)
    except OSError:
        return False


def _check_reservation(spec):
    tranche = 'tranche_reservation' in spec
    standalone = 'leg_reservation' in spec
    if tranche and standalone:
        raise Refused('choose one canonical reservation')
    if not tranche and not standalone:
        return
    if standalone and not spec.get('seal_policy'):
        raise Refused('a standalone reservation requires a named sealed policy')
    reservation = spec['tranche_reservation' if tranche else 'leg_reservation']
    ledger = Path(reservation['registry'])
    runtime = Path(spec['seed_registry'])
    if not ledger.is_file() or not runtime.is_file() or ledger.samefile(runtime):
        raise Refused('reserved leg needs separate canonical and runtime registries')
    api = runpy.run_path(str(Path(spec['source_dir'])/'server/shengji/seeds.py'))
    name = reservation['name']
    registry = api['load'](ledger)
    entry = api['find'](registry, name)
    clusters = spec['rounds'] // 2
    if entry is None or entry['purpose'] != 'trajectory' or entry['seed0'] != reservation['seed0']:
        raise Refused('missing canonical trajectory reservation')
    start, end = entry['span']
    seed = spec['seed']
    if tranche:
        if entry['clusters'] != 50_000 or clusters != 5_000 or not start <= seed < end or (seed - start) % clusters:
            raise Refused('leg must match one reserved 5,000-deal tranche window')
    elif (seed, seed + clusters) != (start, end):
        raise Refused('standalone leg must match its entire reserved window')
    hits = api['overlaps'](registry, seed, clusters)
    if len(hits) != 1 or hits[0]['name'] != name:
        raise Refused('another reservation overlaps the leg')
    local = api['load'](runtime)
    local_hits = api['overlaps'](local, seed, clusters)
    if spec.get('resume') and len(local_hits) == 1:
        saved = local_hits[0]
        if (saved['name'] == spec['run_id'] and saved['purpose'] == 'trajectory'
                and saved['span'] == [seed, seed + clusters]):
            return
    if local_hits:
        raise Refused('runtime registry already covers the leg')


def _admit(spec):
    if socket.gethostname() != spec['host']:
        raise Refused('host mismatch')
    for k in ('rounds', 'workers', 'max_seconds'):
        if type(spec[k]) is not int or spec[k] <= 0:
            raise Refused(f'invalid {k}')
    if spec['rounds'] % 2 or spec['workers'] > (os.cpu_count() or 1):
        raise Refused('invalid work size')
    if type(spec.get('split_tail_mirrors', False)) is not bool:
        raise Refused('split_tail_mirrors must be boolean')
    for path in spec['holds'] + spec['foreign_locks']:
        if present(path):
            raise Refused(f'HOLD/foreign lock: {path}')
    out = Path(spec['output'])
    resume = spec.get('resume', False)
    if type(resume) is not bool:
        raise Refused('resume must be boolean')
    if resume:
        expected = spec.get('run_id')
        if not isinstance(expected, str) or not expected:
            raise Refused('resume requires expected run_id')
        if present(out/'manifest.json'):
            raise Refused('completed store cannot resume')
        run = out/'run.json'
        if not run.is_file() or run.stat().st_size > 1_000_000:
            raise Refused('resume requires bounded run.json')
        if json.loads(run.read_text()).get('run_id') != expected:
            raise Refused('resume run_id mismatch')
    else:
        logs = [p for p in out.parent.iterdir()
                if p.name.startswith((out.name+'.log.', out.name+'.terminal.'))]
        for path in (out, Path(str(out)+'.log'), Path(str(out)+'.terminal.json'), *logs):
            if present(path):
                raise Refused(f'existing output: {path}')
    if shutil.disk_usage(out.parent).free < spec['admit_disk_gib'] * 2**30:
        raise Refused('insufficient disk at admission')
    source = spec['source_dir']
    head = subprocess.check_output(['git', '-C', source, 'rev-parse', 'HEAD'], text=True).strip()
    dirty = subprocess.check_output(['git', '-C', source, 'status', '--porcelain', '--untracked-files=no'], text=True)
    if head != spec['source_git_head'] or dirty:
        raise Refused('source head or tracked tree drift')
    if 'declare_teacher' in spec:
        teacher = spec['declare_teacher']
        if (not isinstance(teacher, dict) or set(teacher) != {'pair', 'pair_sha', 'models', 'model_sha'}
                or any(not isinstance(value, str) or not value for value in teacher.values())
                or spec['files'].get(teacher['pair']) != teacher['pair_sha']
                or any(str(Path(teacher[key]).resolve()) != teacher[key] for key in ('pair', 'models'))
                or not Path(teacher['models']).is_dir()
                or any(len(teacher[key]) != 64 or any(c not in '0123456789abcdef' for c in teacher[key])
                       for key in ('pair_sha', 'model_sha'))):
            raise Refused('declare teacher requires canonical paths and pinned pair and model digests')
    smolgen = 'smolgen_corun' in spec
    observer = spec.get('observer_argv')
    s190 = 's190_baseline_argv' in spec
    if sum((observer is not None, s190, smolgen)) > 1:
        raise Refused('choose one census exception')
    corun = _smolgen_census_binding(spec) if smolgen else None
    for path, expected in spec['files'].items():
        if smolgen and path == spec['smolgen_corun']['plan']:
            continue
        if sha256(path) != expected:
            raise Refused(f'file drift: {path}')
    _native_check(spec)
    if 'tranche_reservation' in spec or 'leg_reservation' in spec:
        quality_path = Path(__file__).resolve().with_name('shard_quality.py')
        if str(quality_path) not in spec['files']:
            raise Refused('reserved leg must pin the live shard quality checker')
    _check_reservation(spec)
    if smolgen:
        _census(corun=corun)
    elif s190:
        _census(corun=_s190_census_binding(spec))
    elif observer is None:
        _census()
    else:
        dashboard = Path.home() / 'shengji-ops/app/serve.py'
        argv = observer.split()
        if ('leg_reservation' not in spec or len(argv) < 2 or argv[1] != str(dashboard)
                or not {str(dashboard), str(dashboard.with_name('collector.py'))} <= spec['files'].keys()):
            raise Refused('only a pinned ops dashboard may be excluded from a standalone leg census')
        _census(observer)
    volumes = _tranche_volumes(spec, out)
    if not _archive_headroom(volumes):
        raise Refused('archive volume missing or below 175 GiB')
    return volumes

#: the compiled extensions setup.py builds and the Dockerfile copies
NATIVE_MODULES = ('shengji.engine._fast', 'shengji.ai._cwv_math', 'shengji.ai._endgame_fast',
                  'shengji.train._pv_fast', 'shengji.train._reply_fast')
#: the probe prints, as its last stdout line, the file each extension was loaded from
NATIVE_CHECK = ('import json, sys\n'
                'from shengji.native_check import require_all_native\n'
                'require_all_native("y_datagen admission")\n'
                f'print(json.dumps({{name: sys.modules[name].__file__ for name in {NATIVE_MODULES!r}}}))\n')


def _native_check(spec: dict) -> None:
    """Refuse a leg unless the source tree's own compiled extensions load and the
    spec pins the exact file each one loaded from (the file-drift loop has already
    checked those digests).  The runner sets SHENGJI_FAST=1 from fly.toml and
    clears every other SHENGJI_ key, so the probe runs the same way, with no test
    opt-out."""
    env = {k: v for k, v in os.environ.items() if not k.startswith('SHENGJI_')}
    env['SHENGJI_FAST'] = '1'
    run = subprocess.run([spec['python'], '-B', '-c', NATIVE_CHECK], cwd=Path(spec['source_dir'])/'server',
                         env=env, capture_output=True, text=True, timeout=120, check=False)
    if run.returncode:
        detail = run.stderr.strip().rpartition('\n')[2]
        raise Refused(f'native extensions: {detail[:600]}')
    try:
        loaded = json.loads(run.stdout.strip().rpartition('\n')[2])
    except ValueError as exc:
        raise Refused('native extensions: the probe reported no loaded files') from exc
    if not isinstance(loaded, dict) or set(loaded) != set(NATIVE_MODULES):
        raise Refused('native extensions: the probe reported the wrong modules')
    root = (Path(spec['source_dir'])/'server/shengji').resolve()
    pinned = {Path(path).resolve() for path in spec['files']}
    for name in NATIVE_MODULES:
        path = Path(str(loaded[name])).resolve()
        if not path.is_relative_to(root):
            raise Refused(f'native extensions: {name} loaded from outside the checkout: {path}')
        if path not in pinned:
            raise Refused(f'native extensions: spec files must pin {name} as loaded: {path}')


def group_alive(pid):
    try:
        os.killpg(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True

def command(spec):
    args = [spec['python'], '-B', str(Path(spec['source_dir'])/'server/scripts/y_trajectory.py'),
            '--fly', spec['fly_path'], '--models', spec['models_path'],
            '--seed-registry', spec['seed_registry'], '--rounds', str(spec['rounds']),
            '--seed', str(spec['seed']), '--workers', str(spec['workers']),
            '--out', spec['output'], '--cap', '256']
    if 'declare_teacher' in spec:
        teacher = spec['declare_teacher']
        args.extend(['--declare-teacher-pair', teacher['pair'], teacher['pair_sha'], teacher['models']])
    if spec.get('split_tail_mirrors', False):
        args.append('--split-tail-mirrors')
    if spec.get('resume', False):
        args.append('--resume')
    return args


def _inspect_declare_teacher(spec):
    teacher = spec.get('declare_teacher')
    if teacher is None:
        return
    run = subprocess.run(command(spec) + ['--inspect'], cwd=spec['source_dir'],
                         capture_output=True, text=True, timeout=60)
    if run.returncode:
        detail = run.stderr.strip().rpartition('\n')[2]
        raise Refused(f'declare teacher inspection failed (rc={run.returncode}): {detail[:300]}')
    try:
        receipt = json.loads(run.stdout)
    except ValueError as exc:
        raise Refused('invalid declare teacher inspection receipt') from exc
    if not isinstance(receipt, dict) or receipt.get('declare_teacher') != teacher:
        raise Refused('inspected declare teacher differs from the spec')

def attempt_paths(out):
    used = [-1]
    for path in out.parent.iterdir():
        for prefix in (out.name+'.log.', out.name+'.terminal.'):
            if path.name.startswith(prefix):
                suffix = path.name[len(prefix):].removesuffix('.json')
                if suffix.isdigit():
                    used.append(int(suffix))
    if present(Path(str(out)+'.log')) or present(Path(str(out)+'.terminal.json')):
        used.append(0)
    attempt = max(used) + 1
    return attempt, Path(f'{out}.log.{attempt}'), Path(f'{out}.terminal.{attempt}.json')

def progress(spec, pid, elapsed):
    shards = Path(spec['output']) / 'shards'
    completed = sum(1 for p in shards.glob('cluster-*.jsonl')
                    if p.with_suffix('.json').is_file()) * 2
    workers = None
    try:
        rows = subprocess.check_output(['ps', '-axo', 'ppid=,args='], text=True)
        workers = sum(1 for row in rows.splitlines()
                      if row.strip() and row.strip().split(None, 1)[0] == str(pid)
                      and 'spawn_main' in row)
    except (OSError, subprocess.CalledProcessError):
        pass
    return {'event': 'progress', 'stage': 'generation', 'completed_rounds': completed,
            'total_rounds': spec['rounds'], 'percent': 100 * completed / spec['rounds'],
            'elapsed_seconds': elapsed,
            'eta_seconds': elapsed * (spec['rounds'] - completed) / completed if completed else None,
            'worker_limit': spec['workers'], 'live_worker_processes': workers,
            'deadline_headroom_seconds': max(0, spec['max_seconds'] - elapsed)}


def seal_leg(spec, out):
    """Bind the reviewed leg to its published mirrored shards before reporting completion."""
    def metadata(path):
        if path.is_symlink() or not path.is_file():
            raise Refused(f'missing or linked metadata: {path.name}')
        raw = path.read_bytes()
        return json.loads(raw), hashlib.sha256(raw).hexdigest()

    if out.is_symlink() or (out/'shards').is_symlink():
        raise Refused('linked store or shard directory')
    manifest, manifest_sha = metadata(out/'manifest.json')
    run, run_sha = metadata(out/'run.json')
    runtime, runtime_sha = metadata(out/'runtime.json')
    config = run['config']
    seed, rounds = spec['seed'], spec['rounds']
    clusters = rounds // 2
    window = manifest['seed_window']
    if (manifest['schema'] != 'shengji-trajectory-manifest-v1'
            or run['config'] != manifest['config'] or run['identity'] != manifest['identity']
            or run['identity']['git_sha'] != spec['source_git_head']
            or config['run_id'] != run['run_id'] or run['run_id'] != manifest['run_id']
            or ('run_id' in spec and run['run_id'] != spec['run_id'])
            or config.get('declare_teacher') != spec.get('declare_teacher')
            or config['cap'] != 256 or run['identity']['fast_engine'] is not True
            or config['policy'] != spec['seal_policy'] or config['capture_served_budget'] is not True
            or config['seed0'] != seed or config['round_mix'] != 'sampled'
            or manifest['seed0'] != seed or manifest['rounds'] != rounds
            or manifest['clusters'] != clusters or len(manifest['shards']) != clusters
            or window['name'] != run['run_id'] or window['purpose'] != 'trajectory'
            or window['conflicts'] or window['allow_seed_overlap'] is not False
            or window['span'] != [seed, seed + clusters]):
        raise Refused('leg identity or seed reservation differs')
    work = runtime['clusters']
    if (runtime['resume'] != spec.get('resume', False)
            or runtime.get('split_tail_mirrors', False) != spec.get('split_tail_mirrors', False)
            or Path(runtime['seed_window']['registry']).resolve() != Path(spec['seed_registry']).resolve()
            or runtime['workers'] != spec['workers'] or work['requested'] != clusters or work['failed']
            or sorted(work['generated'] + work['reused']) != list(range(clusters))):
        raise Refused('incomplete worker coverage')
    counts = Counter()
    total_bytes = 0
    sidecar_bytes = 0
    label_rows = 0
    label_seconds = 0.0
    for i, shard in enumerate(manifest['shards']):
        prefix = f'shards/cluster-{i:06d}'
        if shard['path'] != prefix + '.jsonl' or shard['sidecar'] != prefix + '.json':
            raise Refused(f'wrong shard paths at cluster {i}')
        side_path = out/shard['sidecar']
        side, digest = metadata(side_path)
        sidecar_bytes += side_path.stat().st_size
        if (digest != shard['sidecar_sha256'] or side['run_id'] != run['run_id']
                or shard['cluster'] != i or shard['seed'] != seed + i
                or any(side[k] != shard[k] for k in ('path', 'cluster', 'seed', 'records', 'bytes', 'sha256'))
                or side['counts']['rounds'] != 2 or side['records'] != side['counts']['records']
                or [(r['mirror'], r['seed']) for r in side['rounds']] != [(0, seed+i), (1, seed+i)]):
            raise Refused(f'invalid mirror pair at cluster {i}')
        if 'declare_teacher' in spec:
            labels = side.get('declare_teacher')
            if (not isinstance(labels, dict) or labels.get('model_sha') != spec['declare_teacher']['model_sha']
                    or not isinstance(labels.get('rounds'), list)
                    or any(not isinstance(row, dict) or not isinstance(row.get('rows'), list)
                           or type(row.get('seconds')) not in (int, float)
                           or not math.isfinite(row['seconds']) or row['seconds'] < 0
                           for row in labels['rounds'])
                    or [(row.get('mirror'), row.get('seed')) for row in labels['rounds']]
                    != [(0, seed + i), (1, seed + i)]):
                raise Refused(f'invalid declare teacher coverage at cluster {i}')
            label_rows += sum(len(row['rows']) for row in labels['rounds'])
            label_seconds += sum(row['seconds'] for row in labels['rounds'])
        path = out/shard['path']
        if path.is_symlink() or not path.is_file() or path.stat().st_size != shard['bytes']:
            raise Refused(f'invalid trajectory file at cluster {i}')
        with path.open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != shard['sha256']:
                raise Refused(f'trajectory digest differs at cluster {i}')
        total_bytes += shard['bytes']
        counts.update(side['counts'])
    if counts != Counter(manifest['counts']) or counts['rounds'] != rounds:
        raise Refused('leg totals differ from published shards')
    seal = dict(manifest_sha256=manifest_sha, run_sha256=run_sha, runtime_sha256=runtime_sha,
                run_id=run['run_id'], seed0=seed, rounds=rounds, trajectory_bytes=total_bytes,
                sidecar_bytes=sidecar_bytes)
    if 'declare_teacher' in spec:
        seal['declare_teacher'] = dict(rows=label_rows, worker_seconds=label_seconds)
    if 'tranche_volumes' in spec:
        seal['archive_uuid'] = spec['tranche_volumes']['archive_uuid']
    return seal


def tranche_fault(out, checked, check_shard):
    """A sidecar is published last; shards can finish out of order."""
    directory = out / 'shards'
    name = directory.name
    try:
        try:
            entries = os.scandir(directory)
        except FileNotFoundError:
            return None  # A fresh producer has not published a pair yet.
        with entries:
            for entry in entries:
                name = entry.name
                if not name.startswith('cluster-') or not name.endswith('.json'):
                    continue
                # The producer replaces the sidecar atomically, once per generated pair.
                inode = entry.inode()
                if checked.get(name) == inode:
                    continue
                sidecar = Path(entry.path)
                side = json.loads(sidecar.read_bytes())
                check_shard(sidecar.with_suffix('.jsonl'), side, side['sha256'])
                checked[name] = inode
    except Exception as exc:
        # A checker failure must reach the same child-containment path as a row fault.
        return {'shard': name, 'reason': str(exc)}
    return None


def execute(spec, spec_sha, launcher):
    own_sha = sha256(launcher)
    _release(spec['release'], own_sha, spec_sha)
    _admit(spec)
    lock = Path(spec['lock'])
    lock.mkdir()
    owner = f'{os.getpid()} y-datagen {spec_sha}\n'
    (lock/'owner').write_text(owner)
    proc = None
    safe = True
    requested = []
    def stop(signum, frame):
        requested.append(f'signal-{signum}')
    old = {s: signal.signal(s, stop) for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)}
    status = 'refused'
    try:
        volumes = _admit(spec)
        _release(spec['release'], own_sha, spec_sha)
        if sha256(launcher) != own_sha:
            raise Refused('launcher changed')
        if requested:
            raise Refused('stop requested before dispatch')
        out = Path(spec['output'])
        attempt, log_path, terminal_path = attempt_paths(out)
        check_shard = None
        checked = {}
        fault = None
        if 'tranche_reservation' in spec or 'leg_reservation' in spec:
            quality_path = Path(__file__).resolve().with_name('shard_quality.py')
            check_shard = runpy.run_path(str(quality_path))['check_shard']
            if spec.get('resume'):
                fault = tranche_fault(out, checked, check_shard)
                if fault:
                    raise Refused(f"existing shard {fault['shard']}: {fault['reason']}")
        if requested or any(present(path) for path in spec['holds']):
            raise Refused('stop requested before dispatch')
        with log_path.open('x') as log:
            proc = subprocess.Popen(command(spec), cwd=spec['source_dir'], stdout=log,
                                    stderr=subprocess.STDOUT, start_new_session=True)
        safe = False
        started = time.monotonic()
        print(json.dumps({'event': 'started', 'pid': proc.pid, 'spec_sha256': spec_sha, 'attempt': attempt}), flush=True)
        status = 'running'
        next_quality = next_progress = started
        while proc.poll() is None:
            if requested:
                status = requested[0]
            elif any(present(p) for p in spec['holds']):
                status = 'held'
            elif not _archive_headroom(volumes) or shutil.disk_usage(out.parent).free < spec['stop_disk_gib'] * 2**30:
                status = 'disk'
            elif time.monotonic()-started >= spec['max_seconds']:
                status = 'time-cap'
            now = time.monotonic()
            if status == 'running' and check_shard and now >= next_quality:
                fault = tranche_fault(out, checked, check_shard)
                next_quality = now + 5
                if fault:
                    status = 'invalid-store'
            if status != 'running':
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                break
            now = time.monotonic()
            if now >= next_progress:
                print(json.dumps(progress(spec, proc.pid, now - started)), flush=True)
                next_progress = now + 60
            time.sleep(1)
        until = time.monotonic()+30
        while time.monotonic() < until:
            proc.poll()
            if not group_alive(proc.pid):
                safe = True
                break
            time.sleep(.2)
        rc = proc.poll()
        if status == 'running':
            status = 'completed' if rc == 0 and (out/'manifest.json').is_file() else 'failed'
        if not safe:
            status = 'containment-unresolved'
        if status == 'completed' and check_shard:
            fault = tranche_fault(out, checked, check_shard)
            if fault:
                status = 'invalid-store'
        seal_fields = {'shard_fault': fault} if fault else {}
        if status == 'completed' and 'seal_policy' in spec:
            try:
                seal_fields['leg_seal'] = seal_leg(spec, out)
            except (Refused, OSError, ValueError, KeyError, TypeError) as exc:
                seal_fields['seal_error'] = str(exc)
                status = 'invalid-store'
            if requested or any(present(p) for p in spec['holds']):
                status = requested[0] if requested else 'held'
                seal_fields.pop('leg_seal', None)
        with terminal_path.open('x') as stream:
            json.dump({'attempt': attempt, 'resume': spec.get('resume', False), 'status': status, 'returncode': rc, 'pid': proc.pid,
                       'spec_sha256': spec_sha, 'elapsed': time.monotonic()-started,
                       'lock_retained': not safe, **seal_fields}, stream)
        print(status, flush=True)
        return 0 if status == 'completed' else 1
    finally:
        for s, handler in old.items():
            signal.signal(s, handler)
        if safe and (lock/'owner').read_text() == owner:
            (lock/'owner').unlink()
            lock.rmdir()

def main(argv=None):
    p = argparse.ArgumentParser(allow_abbrev=False)
    p.add_argument('--spec', required=True, type=Path)
    p.add_argument('--spec-sha256', required=True)
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument('--check', action='store_true')
    group.add_argument('--run', action='store_true')
    args = p.parse_args(argv)
    spec = _spec(args.spec, args.spec_sha256)
    if args.check:
        _admit(spec)
        if present(spec['lock']):
            raise Refused('host lock exists')
        _inspect_declare_teacher(spec)
        print('ADMISSION CHECK PASS; RELEASE not consumed')
        return 0
    return execute(spec, args.spec_sha256, Path(__file__).resolve())

if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (Refused, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print(f'REFUSED: {exc}', file=sys.stderr)
        raise SystemExit(2)
