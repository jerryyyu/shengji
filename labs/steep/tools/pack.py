"""Pack sculpts and the baked room into one quantised module. usage: pack.py <pets dir> <room.glb> <lm.npy> <out dir>"""
import sys, json, struct, numpy as np
from PIL import Image
pets, glb, lm, out = sys.argv[1:5]; blob = bytearray(); idx = {}
def put(a, norm):
    while len(blob) % 4: blob.append(0)
    o = len(blob); blob.extend(a.tobytes()); return dict(o=o, n=int(a.size), t=a.dtype.name, norm=norm)
def mesh(name, v, n, t, extra=None, uv=None, lmuv=None, **meta):
    lo, hi = v.min(0), v.max(0); s = (hi - lo).max() or 1; m = dict(lo=lo.tolist(), s=float(s), pos=put(np.round((v - lo) / s * 65535).astype('u2'), True), nor=put(np.round(np.clip(n, -1, 1) * 127).astype('i1'), True), idx=put(t.astype('u2' if len(v) < 65536 else 'u4').ravel(), False), **meta)
    if extra is not None: m['fx'] = put(np.round(np.clip(extra, 0, 1) * 255).astype('u1'), True)
    if uv is not None: a, b = uv.min(0), uv.max(0); u = float((b - a).max() or 1); m.update(uvlo=a.tolist(), uvs=u, uv=put(np.round((uv - a) / u * 65535).astype('u2'), True), lm=put(np.round(np.clip(lmuv, 0, 1) * 65535).astype('u2'), True))
    idx[name] = m
for k in ('toad', 'pig', 'rabbit', 'teapot'):
    z = np.load(f'{pets}/{k}.npz'); mesh(k, z['v'], z['n'], z['t'], np.stack([z['ao'], z['cav']], -1), eye=z['eye'].tolist(), er=float(z['er']))
d = open(glb, 'rb').read(); L = struct.unpack('<I', d[12:16])[0]; J = json.loads(d[20:20 + L]); B = d[28 + L:]
def acc(i):
    a = J['accessors'][i]; bv = J['bufferViews'][a['bufferView']]; c = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3}[a['type']]; dt = {5126: 'f4', 5123: 'u2', 5125: 'u4'}[a['componentType']]
    return np.frombuffer(B, dt, a['count'] * c, bv.get('byteOffset', 0) + a.get('byteOffset', 0)).reshape(-1, c)
tris = 0
for p in J['meshes'][0]['primitives']:
    a = p['attributes']; t = acc(p['indices']); tris += len(t) // 3; u = acc(a['TEXCOORD_0']).copy(); w = acc(a['TEXCOORD_1']).copy(); mesh('room:' + J['materials'][p['material']]['name'], acc(a['POSITION']), acc(a['NORMAL']), t, uv=u, lmuv=w)
import base64  # a module, because hosts that only serve web types refuse a bare binary
open(f'{out}/models.js', 'w').write('export const index = ' + json.dumps(idx, separators=(',', ':')) + ';\nexport const data = "' + base64.b64encode(blob).decode() + '";\n')
from scipy.ndimage import gaussian_filter
m = np.load(lm); m = m[::-1]; print('light max', m.reshape(-1, 3).max(0), 'p99.5', np.percentile(m.reshape(-1, 3), 99.5, 0)); sc = np.array([.0329, .990, .0705])  # fixed white point, so a sharper bake keeps the same brightness
im = np.clip(m / sc, 0, 1) ** .5; Image.fromarray((im * 255 + .5).astype('u1')).save(f'{out}/light.png' if len(sys.argv) > 5 else f'{out}/light.jpg', **({} if len(sys.argv) > 5 else dict(quality=93, subsampling=0)))
print('room tris', tris, 'bytes', len(blob), 'scale', sc.tolist())
