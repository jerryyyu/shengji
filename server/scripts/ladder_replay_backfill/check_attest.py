"""Tries attest.py's rule for loaded code: check_attest.py."""
from pathlib import Path
from attest import app_modules
T = Path('/b/tree'); OURS = '/b/tree/shengji/engine/_fast.so'
assert app_modules([OURS, '/v/site-packages/numpy/x.so', '/home/shengji-wt/v/site-packages/y.so'], T) == [OURS]
for bad in ([OURS, '/opt/venv/lib/python3.12/site-packages/shengji/train/_pv_fast.so'], [OURS, '/home/Projects/shengji/server/shengji/ai/_x.so'],
            [OURS, '/b/tree2/shengji/engine/_fast.so'], ['/v/site-packages/numpy/x.so'], []):
    try: app_modules(bad, T)
    except SystemExit: continue
    raise AssertionError(bad)
print('attest.py: all cases pass')
