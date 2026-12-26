"""Build the scanned and woven surface textures. usage: textures.py <mat dir> <font.ttf> <out dir>
Wood and indigo weave start from CC0 scans in the MatSynth set (ambientCG Wood049, ShareTextures fabric 67)."""
import sys, numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter
from scipy.ndimage import gaussian_filter as G
M, FONT, OUT = sys.argv[1:4]; rng = np.random.default_rng(3); W = dict(mode='wrap')
load = lambda n, m='RGB', s=1024: np.asarray(Image.open(f'{M}/{n}.png').convert(m).resize((s, s), Image.LANCZOS), float) / 255
save = lambda a, n, q=88: Image.fromarray((np.clip(a, 0, 1) * 255).astype('u1')).save(f'{OUT}/{n}', quality=q)
lum = lambda a: a @ np.array([.3, .59, .11])
def normal(h, k):
    dx = (np.roll(h, -1, 1) - np.roll(h, 1, 1)) * k; dy = (np.roll(h, -1, 0) - np.roll(h, 1, 0)) * k
    n = np.stack([-dx, dy, np.ones_like(h)], -1); return n / np.linalg.norm(n, axis=-1, keepdims=True) * .5 + .5
# table: warm rosewood. Scan detail drives a dark-to-amber ramp.
a = lum(load('acg_wood_049_basecolor')); d = a - G(a, 60, **W); d = np.clip(d / d.std() * .16 + .5, 0, 1); b = G(rng.normal(size=a.shape), (8, 90), **W); b = b / b.std() * .5 + .5
t = np.clip(d * .8 + b * .2, 0, 1)[..., None]; dark, mid, lite = np.array([.13, .052, .028]), np.array([.36, .165, .08]), np.array([.56, .30, .155])
save((np.where(t < .5, dark + (mid - dark) * t * 2, mid + (lite - mid) * (t * 2 - 1))) ** (1 / 1.35), 'wood.jpg')
n = load('acg_wood_049_normal'); n[..., :2] = .5 + (n[..., :2] - .5) * .55; save(n, 'wood_n.jpg', 90)
# indigo cloth: the scan, with the uneven dye of real cloth
c = load('st_fabric_067_006_basecolor'); f = G(rng.normal(size=a.shape), 40, **W); f = 1 + f / f.std() * .07; thr = 1 + (rng.normal(size=(1024, 1)) * .035 + rng.normal(size=(1, 1024)) * .035)
save((c / c.mean((0, 1)) * np.array([.105, .165, .285])) * (f * thr)[..., None] , 'cloth.jpg'); n = load('st_fabric_067_006_normal'); save(n, 'cloth_n.jpg', 90)
# rush mat: flat reeds running across, gathered by warp cords
S = 1024; y, x = np.mgrid[0:S, 0:S] / S; reeds, cords = 64, 32
row = np.floor(y * reeds).astype(int); col = np.floor(x * cords).astype(int); v = y * reeds % 1; u = x * cords % 1
over = (row + col) % 2; bulge = np.sin(np.pi * v) ** .6 * (.45 + .55 * np.where(over, np.sin(np.pi * u) ** .7, 1 - .75 * np.sin(np.pi * u) ** .7))
tone = rng.normal(size=(reeds, 1)) * .10 + G(rng.normal(size=(reeds, cords)), (0, 1.5), **W) * .16; tone = tone[row, col]
fib = G(rng.normal(size=(S, S)), (.6, 14), **W); fib = fib / fib.std() * .045
dark = (G(rng.normal(size=(S, S)), (2, 16), **W)); dark = np.clip(dark / dark.std() - 2.1, 0, 1) * .5
k = np.clip(.56 + tone + fib - dark + (bulge - .55) * .55, 0, 1)[..., None]
save(np.array([.30, .205, .10]) * (1 - k) + np.array([.80, .63, .38]) * k, 'mat.jpg'); save(normal(G(bulge, .8, **W) + fib * .5, 5), 'mat_n.jpg', 90)
# paper lantern: ribs, seams, a low hot spot and one brushed character
w, h = 1024, 512; im = Image.new('L', (w, h), 0); dr = ImageDraw.Draw(im); ft = ImageFont.truetype(FONT, 330)
for cx in (256, 768): dr.text((cx, 262), '茶', font=ft, fill=255, anchor='mm')
ink = np.asarray(im.filter(ImageFilter.GaussianBlur(1.2)), float) / 255; yy = np.linspace(0, 1, h)[:, None]; ribs = np.abs(np.sin(yy * np.pi * 22)) ** .35
fiber = G(rng.normal(size=(h, w)), (3, 9), mode='wrap'); fiber = 1 + fiber / fiber.std() * .05; hot = np.exp(-((yy - .66) / .30) ** 2) * .85 + .22
g = hot * (.72 + .28 * ribs) * fiber * (1 - ink * .93); g[:, ::128] *= .8
save(np.stack([np.clip(g * 1.0, 0, 1), np.clip(g ** 1.25 * .74, 0, 1), np.clip(g ** 1.9 * .36, 0, 1)], -1), 'lantern.jpg', 90)
