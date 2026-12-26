"""Fog, encode and preview the lane layers. usage: lane_pack.py <work dir> <out dir> [preview.png]"""
import sys, numpy as np, OpenEXR
from PIL import Image
from scipy.ndimage import gaussian_filter as G
w, o = sys.argv[1:3]
def rd(n):
    c = OpenEXR.File(f'{w}/lane_{n}.exr').channels(); k = 'RGBA' if 'RGBA' in c else 'RGB'; return np.asarray(c[k].pixels, 'f4')
sky, warm, d = rd('sky')[..., :3], rd('warm')[..., :3], rd('depth')[..., 0]
s = sky.shape[1] / 1000; d = np.where((d <= 0) | (d > 150), 150, d); fog = 1 - np.exp(-np.maximum(d - 5, 0) / 42); fog = G(fog, 1.2 * s)[..., None]
yy = np.linspace(1, 0, sky.shape[0])[:, None, None]; air = .30 + .25 * yy
A = sky * (1 - fog) + air * fog * np.array([1, 1.0, 1.0]); halo = sum(G(np.minimum(warm, 6), (k * s, k * s, 0)) * a for k, a in ((4, .10), (14, .09), (45, .10)))
B = warm * (1 - fog * .72) + halo * (.35 + .9 * fog)
enc = lambda x, m: Image.fromarray((np.clip(x / m, 0, 1) ** .5 * 255 + .5).astype('u1'))
enc(A, 1).save(f'{o}/lane_sky.jpg', quality=86); enc(B, 3).save(f'{o}/lane_warm.jpg', quality=88)
b = rd('bamboo'); a = b[..., 3:4]; Image.fromarray((np.clip(np.concatenate([b[..., 1:2] * 1.8, b[..., :1] * 2.2, 0 * a, a], -1), 0, 1) ** np.array([.5, .5, 1, 1]) * 255).astype('u1')).save(f'{o}/bamboo.png')
if len(sys.argv) > 3:
    f = lambda t: (np.clip(1 - np.exp(-t * 1.6), 0, 1) ** (1 / 2.2) * 255).astype('u1')
    Image.fromarray(np.concatenate([f(A * [.05, .085, .14] + B), f(A * [.95, .72, .62] + B * .25)], 0)).save(sys.argv[3])
