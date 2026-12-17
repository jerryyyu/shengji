import hashlib
import json
import re
from pathlib import Path
import subprocess
import sys

import pytest
import launch


def test_census_recognizes_live_python_workload(monkeypatch):
    # Select only the fixture process so other workloads on the test host cannot affect the result.
    real_ps = subprocess.check_output
    with subprocess.Popen([sys.executable, '-c', 'import sys; sys.stdin.read()', 'shengji'],
                          stdin=subprocess.PIPE) as child:
        def fixture_ps(args, **kwargs):
            return real_ps(['ps', '-ww', '-p', str(child.pid), *args[2:]], **kwargs)

        monkeypatch.setattr(launch.subprocess, 'check_output', fixture_ps)
        try:
            with pytest.raises(launch.Refused, match=f'competing process {child.pid}:'):
                launch._census()
        finally:
            child.stdin.close()


def test_census_excludes_only_the_exact_dashboard_command(monkeypatch):
    observer = '/bin/python /tmp/shengji-ops/app/serve.py --port 8787'
    workload = '3002 1 Python /bin/python /tmp/shengji/tools/y_datagen/launch.py'
    rows = [f'3001 1 Python {observer}', workload]
    monkeypatch.setattr(launch.subprocess, 'check_output', lambda *args, **kw: '\n'.join(rows))
    with pytest.raises(launch.Refused, match='competing process 3002'):
        launch._census(observer)
    rows[:] = [f'3001 1 Python {observer} --changed']
    with pytest.raises(launch.Refused, match='competing process 3001'):
        launch._census(observer)
    rows[:] = [f'3001 1 Python {observer}']
    launch._census(observer)


@pytest.fixture
def s190_spec(tmp_path, monkeypatch):
    monkeypatch.setattr(launch.Path, 'home', lambda: tmp_path)
    lane = tmp_path / 'fleet' / 'claude-s190-corun'
    lane.mkdir(parents=True)
    pins = {}
    for name in ('arms.r2', 'arms.r3', 'arms.r4'):
        wrapper = lane / f'{name}.sh'
        wrapper.write_text(f'#!/bin/bash\n# {name}\n')
        pins[str(wrapper)] = launch.sha256(wrapper)
    argv = '/bin/python -B -m dev.s190.scratch_polish --scratch /tmp/claude-s190 --variant baseline --device mps --threads 1'
    return lane, dict(tranche_reservation={}, declare_teacher={}, files=pins, s190_baseline_argv=argv)


@pytest.mark.parametrize(('name', 'arm'), [
    ('arms.r2', 'baseline'), ('arms.r2', 'end-only'), ('arms.r2', 'wide'),
    ('arms.r3', 'end-only'), ('arms.r3', 'wide'), ('arms.r4', 'wide'),
])
def test_s190_census_requires_exact_released_child(s190_spec, monkeypatch, name, arm):
    lane, spec = s190_spec
    wrapper = lane / f'{name}.sh'
    child = spec['s190_baseline_argv'].replace(' baseline ', f' {arm} ')
    parent = f'3001 1 bash bash {wrapper}'
    workload = f'3002 3001 Python {child}'
    marker = lane / f'{name}.{arm}.RELEASE'
    rows = [parent, workload]
    monkeypatch.setattr(launch.subprocess, 'check_output', lambda *a, **kw: '\n'.join(rows))
    bindings = launch._s190_census_binding(spec)
    with pytest.raises(launch.Refused, match='arm RELEASE'):
        launch._census(corun=bindings)
    marker.write_text(f'{spec["files"][str(wrapper)]}\n')
    launch._census(corun=bindings)
    for replacement in ([workload], [parent + ' --changed', workload],
                        [parent, workload + ' --changed'],
                        [parent, workload, f'3003 3001 Python {child}'],
                        [parent, workload, '3003 1 Python /bin/python shengji-gen.py']):
        rows[:] = replacement
        with pytest.raises(launch.Refused, match='competing process'):
            launch._census(corun=bindings)
    rows[:] = [parent, workload]
    other = 'arms.r3' if name == 'arms.r2' else 'arms.r2'
    marker.write_text(f'{spec["files"][str(lane / f"{other}.sh")]}\n')
    with pytest.raises(launch.Refused, match='arm RELEASE'):
        launch._census(corun=bindings)


def test_s190_binding_requires_pinned_labeled_tranche_and_canonical_argv(s190_spec):
    lane, spec = s190_spec
    argv = spec['s190_baseline_argv']
    bindings = launch._s190_census_binding(spec)
    assert (('bash', f'bash {lane / "arms.r3.sh"}'), argv) not in bindings
    r4_parent = ('bash', f'bash {lane / "arms.r4.sh"}')
    assert (r4_parent, argv) not in bindings
    assert (r4_parent, argv.replace(' baseline ', ' end-only ')) not in bindings
    assert len(bindings) == 6
    with pytest.raises(launch.Refused, match='pinned supervisor'):
        launch._s190_census_binding(dict(spec, files={}))
    for changed_argv in (argv.replace('baseline', 'wide'), argv.replace('dev.s190.scratch_polish', 'dev.other'),
                         argv.replace('--variant baseline', '--variant  baseline')):
        with pytest.raises(launch.Refused, match='exact MPS command'):
            launch._s190_census_binding(dict(spec, s190_baseline_argv=changed_argv))
    for required in ('tranche_reservation', 'declare_teacher'):
        incomplete = dict(spec)
        del incomplete[required]
        with pytest.raises(launch.Refused, match='labeled tranche'):
            launch._s190_census_binding(incomplete)



@pytest.fixture
def smolgen_spec(tmp_path):
    plan = tmp_path / 'plan.json'
    supervisor = tmp_path / 'fit.sh'
    supervisor.write_text('#!/bin/bash\n')
    process_python = tmp_path / 'Python'
    process_python.touch()
    control = ['/bin/python', '-B', '-m', 'shengji.train.unified_readout', 'train',
               '--device', 'mps', '--out', str(tmp_path / 'control')]
    treatment = [*control[:-1], str(tmp_path / 'treatment'), '--smolgen-dim', '16']
    plan.write_text(json.dumps({'argv': {'control': control, 'treatment': treatment}}))
    return {
        'tranche_reservation': {}, 'declare_teacher': {},
        'files': {str(p): launch.sha256(p) for p in (plan, supervisor, process_python)},
        'smolgen_corun': {
            'plan': str(plan), 'supervisor': str(supervisor), 'process_python': str(process_python),
            'releases': {arm: str(tmp_path / f'{arm}.RELEASE') for arm in ('control', 'treatment')},
        },
    }



@pytest.mark.parametrize('arm', ['control', 'treatment'])
def test_smolgen_census_binds_one_exact_released_child(smolgen_spec, monkeypatch, arm):
    spec = smolgen_spec
    config = spec['smolgen_corun']
    commands = json.loads(Path(config['plan']).read_text())['argv']
    child = ' '.join((config['process_python'], *commands[arm][1:]))
    parent = f"3001 1 bash bash {config['supervisor']} {arm}"
    workload = f'3002 3001 Python {child}'
    marker = Path(config['releases'][arm])
    binding = launch._smolgen_census_binding(spec)
    rows = [parent, workload]
    monkeypatch.setattr(launch.subprocess, 'check_output', lambda *a, **kw: '\n'.join(rows))
    with pytest.raises(launch.Refused, match='arm RELEASE'):
        launch._census(corun=binding)
    marker.write_text(f"{spec['files'][config['supervisor']]}\n")
    launch._census(corun=binding)

    other = 'treatment' if arm == 'control' else 'control'
    for changed in ([workload], [parent + ' unrelated', workload],
                    [parent, workload + ' --resume'],
                    [parent, f'3002 3001 Python {config["process_python"]} {" ".join(commands[other][1:])}'],
                    [parent, workload, f'3003 3001 Python {child}']):
        rows[:] = changed
        with pytest.raises(launch.Refused, match='competing process'):
            launch._census(corun=binding)


def test_smolgen_census_rejects_drift_and_unbounded_plan(smolgen_spec):
    spec = smolgen_spec
    config = spec['smolgen_corun']
    plan = Path(config['plan'])
    data = json.loads(plan.read_text())
    data['argv']['control'].append('--smolgen-dim')
    plan.write_text(json.dumps(data))
    with pytest.raises(launch.Refused, match='SHA256 mismatch'):
        launch._smolgen_census_binding(spec)
    spec['files'][str(plan)] = launch.sha256(plan)
    with pytest.raises(launch.Refused, match='invalid Smolgen control'):
        launch._smolgen_census_binding(spec)


def test_spec_sha_is_exact(tmp_path):
    path = tmp_path / 'spec.json'
    path.write_text('{"x": 1}\n')
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    assert launch._spec(path, digest)['x'] == 1
    with pytest.raises(launch.Refused, match='SHA256'):
        launch._spec(path, '0' * 64)


def test_release_requires_both_pins(tmp_path):
    release = tmp_path / 'RELEASE'
    release.write_text(json.dumps({'launcher_sha256': 'abc', 'spec_sha256': 'def'}))
    launch._release(release, 'abc', 'def')
    with pytest.raises(launch.Refused, match='RELEASE'):
        launch._release(release, 'abc', 'bad')


@pytest.mark.parametrize('mode', ['success', 'failure', 'hold', 'timeout', 'exit-race', 'archive-floor'])
def test_terminal_and_owned_lock_cleanup(tmp_path, monkeypatch, mode):
    source = tmp_path / 'src'
    source.mkdir()
    out = tmp_path / 'out'
    hold = tmp_path / 'HOLD'
    lock = tmp_path / 'lock'
    release = tmp_path / 'RELEASE'
    launcher = Path(launch.__file__)
    release.write_text(json.dumps({'launcher_sha256': launch.sha256(launcher), 'spec_sha256': 'abc'}))
    spec = dict(release=str(release), lock=str(lock), source_dir=str(source), output=str(out),
                rounds=2, workers=1, holds=[str(hold)], max_seconds=0 if mode in ('timeout', 'exit-race') else 10, stop_disk_gib=0)
    code = ('from pathlib import Path; import time,sys; '
            f'p=Path({str(out)!r}); p.mkdir(); (p/"partial").write_text("kept"); ')
    if mode == 'success':
        code += '(p/"manifest.json").write_text("{}");'
    elif mode == 'failure':
        code += 'sys.exit(3)'
    elif mode == 'hold':
        code += f'Path({str(hold)!r}).touch(); time.sleep(20)'
    else:
        code += 'time.sleep(20)'
    monkeypatch.setattr(launch, '_admit', lambda spec: None)
    monkeypatch.setattr(launch, 'command', lambda spec: [sys.executable, '-c', code])
    if mode == 'archive-floor':
        monkeypatch.setattr(launch, '_archive_headroom', lambda volumes: False)
    if mode == 'exit-race':
        real_killpg = launch.os.killpg
        def raced_kill(pid, sig):
            if sig == launch.signal.SIGTERM:
                real_killpg(pid, sig)
                raise ProcessLookupError
            return real_killpg(pid, sig)
        monkeypatch.setattr(launch.os, 'killpg', raced_kill)
        monkeypatch.setattr(launch, 'group_alive', lambda pid: False)
    rc = launch.execute(spec, 'abc', launcher)
    assert rc == (0 if mode == 'success' else 1)
    assert not lock.exists()
    terminal = json.loads(Path(str(out)+'.terminal.0.json').read_text())
    assert terminal['status'] == {'success':'completed','failure':'failed','hold':'held','timeout':'time-cap','exit-race':'time-cap','archive-floor':'disk'}[mode]
    if mode not in ('timeout', 'exit-race', 'archive-floor'):
        assert (out/'partial').read_text() == 'kept'


def test_missing_release_and_existing_lock_do_not_launch(tmp_path, monkeypatch):
    release = tmp_path / 'RELEASE'
    lock = tmp_path / 'lock'
    launcher = Path(launch.__file__)
    spec = dict(release=str(release), lock=str(lock))
    monkeypatch.setattr(launch, '_admit', lambda spec: None)
    with pytest.raises(FileNotFoundError):
        launch.execute(spec, 'abc', launcher)
    assert not lock.exists()
    release.write_text(json.dumps({'launcher_sha256': launch.sha256(launcher), 'spec_sha256': 'abc'}))
    lock.mkdir()
    (lock/'owner').write_text('foreign')
    with pytest.raises(FileExistsError):
        launch.execute(spec, 'abc', launcher)
    assert (lock/'owner').read_text() == 'foreign'


def test_progress_counts_only_published_pairs_and_reports_eta(tmp_path, monkeypatch):
    shards = tmp_path / 'shards'
    shards.mkdir()
    (shards / 'cluster-000000.jsonl').touch()
    (shards / 'cluster-000000.json').touch()
    (shards / 'cluster-000001.jsonl').touch()
    monkeypatch.setattr(launch.subprocess, 'check_output',
                        lambda *a, **k: ' 123 python spawn_main()\n 123 python resource_tracker\n 456 python spawn_main()\n')
    spec = dict(output=str(tmp_path), rounds=10, workers=4, max_seconds=600)
    got = launch.progress(spec, 123, 20)
    assert got['completed_rounds'] == 2
    assert got['percent'] == 20
    assert got['eta_seconds'] == 80
    assert got['live_worker_processes'] == 1
    assert got['deadline_headroom_seconds'] == 580


def admission_spec(tmp_path, monkeypatch):
    monkeypatch.setattr(launch, '_census', lambda: None)
    monkeypatch.setattr(launch, '_native_check', lambda spec: None)
    real = launch.subprocess.check_output
    def git_state(args, **kw):
        if args[:1] == ['git']:
            return 'head\n' if 'rev-parse' in args else ''
        return real(args, **kw)
    monkeypatch.setattr(launch.subprocess, 'check_output', git_state)
    return dict(host=launch.socket.gethostname(), source_dir=str(tmp_path), source_git_head='head',
                rounds=4, workers=1, max_seconds=90, holds=[], foreign_locks=[],
                output=str(tmp_path/'store'), admit_disk_gib=0, stop_disk_gib=0, files={})


def test_admit_refuses_combining_dashboard_and_s190_census_exceptions(tmp_path, monkeypatch):
    spec = admission_spec(tmp_path, monkeypatch)
    spec.update(observer_argv='/bin/python dashboard.py', s190_baseline_argv='/bin/python s190.py')
    monkeypatch.setattr(launch, '_s190_census_binding', lambda _: ('supervisor', 'child'))
    monkeypatch.setattr(launch, '_census', lambda **_: None)
    with pytest.raises(launch.Refused, match='choose one census exception'):
        launch._admit(spec)


@pytest.mark.parametrize('fault', ['missing', 'wrong_id', 'complete', 'hold', 'foreign_lock', 'not_bool'])
def test_resume_admission_refuses_wrong_or_unsafe_store(tmp_path, monkeypatch, fault):
    spec = admission_spec(tmp_path, monkeypatch)
    out = Path(spec['output'])
    out.mkdir()
    spec.update(resume=True, run_id='expected')
    if fault != 'missing':
        (out/'run.json').write_text(json.dumps({'run_id': 'wrong' if fault == 'wrong_id' else 'expected'}))
    if fault == 'complete':
        (out/'manifest.json').touch()
    if fault in ('hold', 'foreign_lock'):
        stop = tmp_path/'stop'
        stop.touch()
        spec['holds' if fault == 'hold' else 'foreign_locks'] = [str(stop)]
    if fault == 'not_bool':
        spec['resume'] = 'true'
    with pytest.raises(launch.Refused):
        launch._admit(spec)


def test_resume_preserves_attempts_and_passes_runner_flag(tmp_path, monkeypatch):
    spec = admission_spec(tmp_path, monkeypatch)
    out = Path(spec['output'])
    out.mkdir()
    (out/'run.json').write_text(json.dumps({'run_id': 'expected'}))
    spec.update(resume=True, run_id='expected', python=sys.executable,
                fly_path='fly', models_path='models', seed_registry='registry', seed=100)
    launch._admit(spec)
    assert launch.command(spec)[-1] == '--resume'
    Path(str(out)+'.log').write_text('legacy')
    Path(str(out)+'.terminal.3.json').write_text('old terminal')
    attempt, log, terminal = launch.attempt_paths(out)
    assert attempt == 4
    assert log.name == 'store.log.4' and terminal.name == 'store.terminal.4.json'
    spec['resume'] = False
    with pytest.raises(launch.Refused, match='existing output'):
        launch._admit(spec)


def test_split_tail_requires_an_explicit_boolean(tmp_path, monkeypatch):
    spec = admission_spec(tmp_path, monkeypatch)
    spec.update(python=sys.executable, fly_path='fly', models_path='models', seed_registry='registry', seed=100)
    assert '--split-tail-mirrors' not in launch.command(spec)
    for value in (False, True):
        spec['split_tail_mirrors'] = value
        launch._admit(spec)
        assert ('--split-tail-mirrors' in launch.command(spec)) == value
    spec['split_tail_mirrors'] = 'false'
    with pytest.raises(launch.Refused, match='split_tail_mirrors'):
        launch._admit(spec)


def test_tranche_requires_internal_output_and_archive_reserve(tmp_path, monkeypatch):
    from types import SimpleNamespace

    spec = admission_spec(tmp_path, monkeypatch)
    spec.update(tranche_volumes=dict(internal_uuid='internal', archive_uuid='archive'),
                stop_disk_gib=150, admit_disk_gib=157)
    archive = tmp_path/'archive'
    archive.mkdir()
    device = tmp_path.stat().st_dev
    real_stat = Path.stat
    monkeypatch.setattr(Path, 'stat', lambda path, **kw: SimpleNamespace(st_dev=device + 1)
                        if path == archive else real_stat(path, **kw))
    monkeypatch.setattr(launch, '_volume', lambda uuid, *, internal: tmp_path if internal else archive)
    free = {tmp_path: 157, archive: 175}
    monkeypatch.setattr(launch.shutil, 'disk_usage', lambda path: SimpleNamespace(free=free[path]*2**30))
    volumes = launch._admit(spec)
    free[archive] -= 1
    assert not launch._archive_headroom(volumes)
    with pytest.raises(launch.Refused, match='175 GiB'):
        launch._admit(spec)
    free[archive] += 1
    spec['admit_disk_gib'] -= 1
    with pytest.raises(launch.Refused, match='full leg'):
        launch._admit(spec)


def test_tranche_admission_uses_published_window_and_runtime_registry(tmp_path, monkeypatch):
    import runpy

    source = Path(__file__).resolve().parents[2]
    api = runpy.run_path(str(source/'server/shengji/seeds.py'))
    spec = admission_spec(tmp_path, monkeypatch)
    runtime = tmp_path/'runtime.json'
    runtime.write_text(json.dumps(dict(schema=api['SCHEMA'], windows=[])))
    registry = source/'server/runs/seed_windows.json'
    name = 'r55-loop-tranche1-2675000000'
    spec.update(source_dir=str(source), rounds=10_000, seed_registry=str(runtime),
                tranche_reservation=dict(registry=str(registry), name=name, seed0=2675000000))
    with pytest.raises(launch.Refused, match='must pin'):
        launch._admit(spec)
    quality = Path(launch.__file__).with_name('shard_quality.py').resolve()
    spec['files'][str(quality)] = launch.sha256(quality)
    for seed in range(2675000000, 2675050000, 5000):
        spec['seed'] = seed
        launch._admit(spec)
        api['check_and_register'](name=f'fixture-{seed}', purpose='trajectory', seed0=seed,
                                  clusters=5000, refuse=None, path=runtime)
    with pytest.raises(launch.Refused, match='already covers'):
        launch._admit(spec)
    spec.update(seed=2675000001)
    with pytest.raises(launch.Refused, match='reserved'):
        launch._admit(spec)
    spec.update(seed=2675050000)
    with pytest.raises(launch.Refused, match='reserved'):
        launch._admit(spec)
    spec.update(seed=seed, resume=True, run_id=f'fixture-{seed}')
    out = Path(spec['output'])
    out.mkdir()
    (out/'run.json').write_text(json.dumps({'run_id': spec['run_id']}))
    launch._admit(spec)
    shadow = tmp_path/'shadow.json'
    own = api['find'](api['load'](registry), name)
    conflict = dict(own, name='another-run', seed0=seed, clusters=1, span=[seed, seed+1])
    shadow.write_text(json.dumps(dict(schema=api['SCHEMA'], windows=[own, conflict])))
    spec['tranche_reservation']['registry'] = str(shadow)
    with pytest.raises(launch.Refused, match='another reservation'):
        launch._admit(spec)


def test_standalone_leg_needs_exact_reservation_and_live_quality_pin(tmp_path, monkeypatch):
    import runpy

    source = Path(__file__).resolve().parents[2]
    api = runpy.run_path(str(source / 'server/shengji/seeds.py'))
    spec = admission_spec(tmp_path, monkeypatch)
    runtime, registry = [tmp_path / name for name in ('runtime.json', 'canonical.json')]
    runtime.write_text(json.dumps(dict(schema=api['SCHEMA'], windows=[])))
    seed = 12345
    api['check_and_register'](name='standalone', purpose='trajectory', seed0=seed, clusters=6,
                              refuse=None, path=registry)
    spec.update(source_dir=str(source), rounds=12, seed=seed, seed_registry=str(runtime),
                leg_reservation=dict(registry=str(registry), name='standalone', seed0=seed))
    with pytest.raises(launch.Refused, match='must pin'):
        launch._admit(spec)
    quality = Path(launch.__file__).with_name('shard_quality.py').resolve()
    spec['files'][str(quality)] = launch.sha256(quality)
    with pytest.raises(launch.Refused, match='named sealed policy'):
        launch._admit(spec)
    spec['seal_policy'] = 'fixture'
    launch._admit(spec)
    with pytest.raises(launch.Refused, match='entire reserved window'):
        launch._admit(dict(spec, rounds=10))
    with pytest.raises(launch.Refused, match='choose one canonical reservation'):
        launch._admit(dict(spec, tranche_reservation=spec['leg_reservation']))
    api['check_and_register'](name='already-used', purpose='trajectory', seed0=seed, clusters=6,
                              refuse=None, path=runtime)
    with pytest.raises(launch.Refused, match='already covers'):
        launch._admit(spec)


@pytest.mark.parametrize('reservation', ['tranche_reservation', 'leg_reservation'])
@pytest.mark.parametrize(('exit_after_publish', 'checker_overflow'), [(False, False), (True, False), (False, True)])
def test_reserved_leg_stops_on_late_stage_fallback(tmp_path, monkeypatch, exit_after_publish, checker_overflow, reservation):
    out = tmp_path / 'store'
    release = tmp_path / 'RELEASE'
    lock = tmp_path / 'lock'
    launcher = Path(launch.__file__)
    release.write_text(json.dumps({'launcher_sha256': launch.sha256(launcher), 'spec_sha256': 'test'}))
    spec = dict(release=str(release), lock=str(lock), source_dir=str(tmp_path), output=str(out),
                rounds=4, workers=1, holds=[], max_seconds=30, stop_disk_gib=0, **{reservation: {}})
    row = {'decision_kind': 'play', 'allocation': {'serving_decision': {
        'schema': 'pv-search-decision-v1', 'belief_fallback': 0, 'belief_fallback_any': 0,
        'belief_fallback_all_draws': 0, 'belief_fallback_by_stage': {
            'base': 0, 'adaptive_worlds': 1, 'lead_confirm': 0}}}}
    if checker_overflow:
        decision = row['allocation']['serving_decision']
        decision['belief_fallback_by_stage']['adaptive_worlds'] = 0
        decision['unified'] = dict(shared=1, missed=0, trunk=0, value_left=0, reply_left=0, value_rows=2, reply_rows=1)
        decision['seconds'] = 10**400
    reason = 'int too large to convert to float' if checker_overflow else 'play belief fallback'
    payload = json.dumps(row) + '\n'
    side = json.dumps({'sha256': hashlib.sha256(payload.encode()).hexdigest(), 'counts': {}})
    code = f"""
from pathlib import Path
import time
out = Path({str(out)!r})
shards = out / 'shards'
shards.mkdir(parents=True)
(shards / 'cluster-000000.jsonl').touch()
(shards / 'cluster-000001.jsonl').write_text({payload!r})
(shards / 'cluster-000001.json').write_text({side!r})
if {exit_after_publish!r}:
    (out / 'manifest.json').write_text('{{}}')
else:
    time.sleep(30)
"""
    monkeypatch.setattr(launch, '_admit', lambda spec: None)
    monkeypatch.setattr(launch, 'command', lambda spec: [sys.executable, '-c', code])
    assert launch.execute(spec, 'test', launcher) == 1
    result = json.loads(Path(str(out) + '.terminal.0.json').read_bytes())
    assert result['status'] == 'invalid-store' and 'leg_seal' not in result
    assert result['shard_fault'] == {'shard': 'cluster-000001.json', 'reason': reason}
    assert (result['returncode'] == 0) == exit_after_publish
    assert (out/'shards/cluster-000001.jsonl').read_text() == payload
    assert not lock.exists()
    spec['resume'] = True
    with pytest.raises(launch.Refused, match='existing shard cluster-000001.json'):
        launch.execute(spec, 'test', launcher)
    assert not Path(str(out) + '.log.1').exists()

def test_republished_sidecar_is_checked_again(tmp_path):
    shards = tmp_path / 'shards'
    shards.mkdir()
    sidecar = shards / 'cluster-000002.json'
    sidecar.write_text('{"sha256": "first"}')
    seen = []
    checked = {}

    def check(path, side, digest):
        seen.append(digest)
        if digest == 'second':
            raise ValueError('replacement failed quality')

    assert launch.tranche_fault(tmp_path, checked, check) is None
    assert launch.tranche_fault(tmp_path, checked, check) is None
    replacement = sidecar.with_suffix('.tmp')
    replacement.write_text('{"sha256": "second"}')
    replacement.replace(sidecar)
    assert launch.tranche_fault(tmp_path, checked, check) == {
        'shard': sidecar.name, 'reason': 'replacement failed quality'}
    assert seen == ['first', 'second']


def test_command_only_passes_label_capture_when_the_spec_names_a_teacher():
    spec = dict(python="/python", source_dir="/repo", fly_path="/fly", models_path="/models",
                seed_registry="/seeds", rounds=2, seed=10, workers=1, output="/result")
    control = launch.command(spec)
    teacher = dict(pair="/pair.json", pair_sha="a" * 64, models="/teacher-models",
                   model_sha="b" * 64)
    command = launch.command(dict(spec, declare_teacher=teacher))
    assert "--declare-teacher-pair" not in control
    assert command == control + ["--declare-teacher-pair", teacher["pair"], teacher["pair_sha"],
                                 teacher["models"]]


@pytest.mark.parametrize('outcome', ['match', 'wrong_model', 'bad_receipt', 'missing_model'])
def test_label_inspection_must_confirm_the_spec_before_admission(monkeypatch, outcome):
    teacher = dict(pair='/pair.json', pair_sha='a' * 64, models='/teacher-models', model_sha='b' * 64)
    spec = dict(python='/python', source_dir='/repo', fly_path='/fly', models_path='/models',
                seed_registry='/seeds', rounds=2, seed=10, workers=1, output='/result',
                declare_teacher=teacher)

    def inspect(argv, *, cwd, capture_output, text, timeout):
        assert argv == launch.command(spec) + ['--inspect']
        assert cwd == '/repo' and capture_output and text and timeout == 60
        if outcome == 'missing_model':
            return subprocess.CompletedProcess(argv, 1, '', 'ValueError: package missing')
        if outcome == 'bad_receipt':
            return subprocess.CompletedProcess(argv, 0, 'unexpected stdout', '')
        observed = teacher if outcome == 'match' else dict(teacher, model_sha='c' * 64)
        return subprocess.CompletedProcess(argv, 0, json.dumps({'declare_teacher': observed}), '')

    monkeypatch.setattr(launch.subprocess, 'run', inspect)
    if outcome == 'match':
        launch._inspect_declare_teacher(spec)
    else:
        with pytest.raises(launch.Refused, match='package missing|inspection receipt|differs from the spec'):
            launch._inspect_declare_teacher(spec)


def test_price_declare_labels_consumes_sealed_metadata_without_opening_payloads(tmp_path):
    import price_declare_labels

    def write(path, value):
        path.write_text(json.dumps(value))
        return launch.sha256(path)

    def probe(name, *, labeled, elapsed, seed=100):
        out = tmp_path.resolve() / name
        (out / 'shards').mkdir(parents=True)
        identity = dict(git_sha='source', fast_engine=True, git_dirty=False)
        config = dict(run_id=name, seed0=seed, round_mix='sampled', cap=256,
                      policy='R56', capture_served_budget=True)
        rounds = [dict(mirror=i, seed=seed) for i in range(2)]
        counts = dict(rounds=2, records=2)
        trajectory = out / 'shards/cluster-000000.jsonl'
        trajectory.write_text('{}\n{}\n')
        entry = dict(cluster=0, seed=seed, path='shards/cluster-000000.jsonl', records=2,
                     bytes=trajectory.stat().st_size, sha256=launch.sha256(trajectory))
        side = dict(entry, run_id=name, counts=counts, rounds=rounds)
        spec = dict(seed=seed, rounds=2, source_git_head='source', seal_policy='R56', workers=1,
                    seed_registry=str(tmp_path / 'seed.json'))
        if labeled:
            teacher = dict(model_sha='a' * 64)
            config['declare_teacher'] = spec['declare_teacher'] = teacher
            side['declare_teacher'] = dict(teacher, rounds=[dict(r, seconds=0.5, rows=[{}]) for r in rounds])
        entry['sidecar'] = 'shards/cluster-000000.json'
        entry['sidecar_sha256'] = write(out / entry['sidecar'], side)
        write(out / 'run.json', dict(run_id=name, config=config, identity=identity))
        write(out / 'manifest.json', dict(schema='shengji-trajectory-manifest-v1', run_id=name, rounds=2,
                                         seed0=seed, clusters=1, shards=[entry], config=config, counts=counts,
                                         identity=identity, seed_window=dict(name=name, purpose='trajectory',
                                         span=[seed, seed+1], conflicts=[], allow_seed_overlap=False)))
        write(out / 'runtime.json', dict(workers=1, host='fixture', resume=False, fast_engine=True,
                                        wall_secs=elapsed-1, seed_window={'registry': spec['seed_registry']},
                                        clusters=dict(requested=1, generated=[0], reused=[], failed=[])))
        terminal = out / 'terminal.json'
        digest = write(terminal, dict(status='completed', returncode=0, lock_retained=False, resume=False,
                                      elapsed=elapsed, leg_seal=launch.seal_leg(spec, out)))
        trajectory.unlink()
        (out / entry['sidecar']).unlink()
        return out, terminal, digest

    base = probe('control', labeled=False, elapsed=3)
    labels = probe('labeled', labeled=True, elapsed=4)
    report = price_declare_labels.compare(base, labels, target_rounds=100, ceiling_seconds=199)
    assert report['generation_overhead_share'] == 0.5
    assert report['declare_teacher'] == dict(rows=2, worker_seconds=1.0)
    assert report['linear_projection_seconds'] == 200 and not report['projection_within_ceiling']
    assert report['sidecar_bytes']['labeled'] > report['sidecar_bytes']['control']
    mismatched = probe('different seed', labeled=True, elapsed=4, seed=101)
    with pytest.raises(ValueError, match='paired probes must match'):
        price_declare_labels.compare(base, mismatched, target_rounds=100, ceiling_seconds=199)
    (labels[0] / 'runtime.json').write_text('{}')
    with pytest.raises(ValueError, match='digest differs'):
        price_declare_labels.compare(base, labels, target_rounds=100, ceiling_seconds=199)


def native_probe_fixture(tmp_path):
    """A checkout whose stub native check loads the files named in ``plan.json``."""
    package = tmp_path/'checkout/server/shengji'
    package.mkdir(parents=True)
    (package/'__init__.py').write_text('')
    (package/'native_check.py').write_text(
        'import json, os, pathlib, sys, types\n'
        'def require_all_native(where):\n'
        '    assert os.environ["SHENGJI_FAST"] == "1" and "SHENGJI_ALLOW_PURE" not in os.environ\n'
        '    plan = json.loads(pathlib.Path(__file__).with_name("plan.json").read_text())\n'
        '    if "fail" in plan:\n'
        '        raise SystemExit(plan["fail"])\n'
        '    for name, path in plan["loaded"].items():\n'
        '        module = types.ModuleType(name)\n'
        '        module.__file__ = path\n'
        '        sys.modules[name] = module\n')
    loaded = {}
    for name in launch.NATIVE_MODULES:
        built = package.joinpath(*name.split('.')[1:]).with_suffix('.cpython-314-darwin.so')
        built.parent.mkdir(exist_ok=True)
        built.write_bytes(b'built')
        loaded[name] = str(built)
    spec = {'python': sys.executable, 'source_dir': str(tmp_path/'checkout'), 'files': dict.fromkeys(loaded.values(), 'pinned')}
    return package, loaded, spec


def test_admission_binds_each_loaded_extension_to_its_pinned_checkout_file(tmp_path, monkeypatch):
    package, loaded, spec = native_probe_fixture(tmp_path)
    plan = package/'plan.json'
    monkeypatch.setenv('SHENGJI_ALLOW_PURE', '1')
    plan.write_text(json.dumps({'loaded': loaded}))
    launch._native_check(spec)

    plan.write_text(json.dumps({'fail': 'missing compiled extensions: shengji.train._reply_fast'}))
    with pytest.raises(launch.Refused, match=re.escape('native extensions: missing compiled extensions: '
                                                       'shengji.train._reply_fast')):
        launch._native_check(spec)

    # the spec pins an existing older-ABI sibling while the interpreter loads the current one
    reply = loaded['shengji.train._reply_fast']
    older = reply.replace('cpython-314', 'cpython-312')
    Path(older).write_bytes(b'older')
    del spec['files'][reply]
    spec['files'][older] = 'pinned'
    plan.write_text(json.dumps({'loaded': loaded}))
    with pytest.raises(launch.Refused, match=re.escape('must pin shengji.train._reply_fast as loaded')):
        launch._native_check(spec)

    # an inherited search path loads the extension from another tree
    elsewhere = tmp_path/'other/_reply_fast.cpython-314-darwin.so'
    elsewhere.parent.mkdir()
    elsewhere.write_bytes(b'other')
    spec['files'][str(elsewhere)] = 'pinned'
    plan.write_text(json.dumps({'loaded': {**loaded, 'shengji.train._reply_fast': str(elsewhere)}}))
    with pytest.raises(launch.Refused, match='loaded from outside the checkout'):
        launch._native_check(spec)

    plan.write_text(json.dumps({'loaded': {k: v for k, v in loaded.items() if 'reply' not in k}}))
    with pytest.raises(launch.Refused):
        launch._native_check(spec)
