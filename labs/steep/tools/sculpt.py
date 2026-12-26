"""Sculpt the tea pets as signed distance fields and write positions, normals, occlusion and cavity per vertex.
usage: sculpt.py <outdir>"""
import sys, numpy as np
from skimage.measure import marching_cubes
import fast_simplification

V = lambda *a: np.array(a, float)
ln = lambda p: np.sqrt((p * p).sum(-1))
def rot(ax, deg):
    a = np.radians(deg); c, s = np.cos(a), np.sin(a)
    return {'x': np.array([[1, 0, 0], [0, c, -s], [0, s, c]]), 'y': np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]]), 'z': np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])}[ax]
def ell(p, c, r, R=None):
    q = p - V(*c)
    if R is not None: q = q @ R          # rows times R = inverse rotation
    r = V(*r); k0 = ln(q / r); k1 = ln(q / (r * r)); return k0 * (k0 - 1) / np.maximum(k1, 1e-9)
def cap(p, a, b, ra, rb):
    a, b = V(*a), V(*b); pa, ba = p - a, b - a; h = np.clip((pa @ ba) / (ba @ ba), 0, 1)
    return ln(pa - h[..., None] * ba) - (ra + (rb - ra) * h)
def path(p, pts, rs, k=.02):
    d = None
    for i in range(len(pts) - 1):
        e = cap(p, pts[i], pts[i + 1], rs[i], rs[i + 1]); d = e if d is None else su(d, e, k)
    return d
def su(a, b, k): h = np.clip(.5 + .5 * (b - a) / k, 0, 1); return b * (1 - h) + a * h - k * h * (1 - h)
def ss(a, b, k): h = np.clip(.5 - .5 * (a + b) / k, 0, 1); return a * (1 - h) - b * h + k * h * (1 - h)   # a minus b
def mir(p): q = p.copy(); q[..., 0] = np.abs(q[..., 0]); return q
def floor(d, p, y=0.0, k=.02): return ss(d, p[..., 1] - y, k) if False else -su(-d, p[..., 1] - y, k)

def toad(p):
    m = mir(p)
    d = ell(p, (0, .36, -.10), (.40, .34, .44), rot('x', -24))              # body, chest up
    d = su(d, ell(p, (0, .56, .16), (.37, .215, .335), rot('x', -8)), .10)  # broad head
    d = su(d, ell(p, (0, .40, .22), (.29, .16, .20)), .09)                  # throat
    d = su(d, ell(m, (.33, .20, -.20), (.16, .20, .27), rot('x', -14)), .045)   # haunch
    d = su(d, cap(m, (.38, .06, -.10), (.44, .045, .16), .07, .05), .04)     # hind foot
    for t in (-.07, 0, .07): d = su(d, cap(m, (.44, .045, .14), (.45 + t, .03, .27), .035, .026), .02)
    d = su(d, path(m, [(.25, .34, .16), (.30, .17, .24), (.26, .06, .34)], [.085, .065, .055]), .05)
    for t in (-.06, 0, .06): d = su(d, cap(m, (.26, .045, .33), (.27 + t, .028, .44), .032, .024), .018)
    d = su(d, ell(m, (.215, .755, .14), (.118, .118, .125)), .045)           # eye domes
    d = ss(d, ell(m, (.245, .775, .225), (.082, .080, .080)), .012)          # sockets
    # wide mouth: a thin curved cut around the head
    y = p[..., 1] - (.515 + .22 * np.clip(np.abs(p[..., 0]) - .02, 0, 1) ** 1.6 - .02)
    cut = np.maximum(np.abs(y) - .008, .20 - p[..., 2]); cut = np.maximum(cut, -(d + .035))
    d = ss(d, cut, .016)
    d = ss(d, ell(m, (.055, .655, .475), (.013, .010, .03)), .012)           # nostrils
    d = su(d, cap(m, (.27, .62, -.02), (.33, .45, -.30), .035, .02), .05)    # dorsal ridge
    rng = np.random.default_rng(4)                                          # warts across the back
    for i in range(46):
        a, b = rng.uniform(-1.15, 1.15), rng.uniform(-.2, 1.35); c = V(np.sin(a) * .40 * np.cos(b * .5), .36 + .37 * np.cos(a * .9) * (.72 + .28 * np.cos(b)), .10 - .50 * np.sin(b))
        r = rng.uniform(.013, .03); e = ln(p - c) - r; near = np.abs(d) < .06
        d = np.where(near | (e < .05), su(d, np.maximum(e, d - r * .75), .022), d)
    return floor(d, p)
def pig(p):
    m = mir(p)
    d = ell(p, (0, .37, -.13), (.42, .37, .43))
    d = su(d, ell(p, (0, .57, .14), (.33, .30, .30)), .08)                   # head
    d = su(d, ell(m, (.17, .47, .27), (.15, .13, .13)), .07)                 # jowls
    d = su(d, ell(p, (0, .53, .41), (.125, .098, .085)), .045)               # snout
    sn = np.maximum(ell(p, (0, .535, .475), (.128, .102, .05)), p[..., 2] - .497); d = su(d, sn, .018)
    d = ss(d, ell(m, (.043, .54, .503), (.020, .029, .03)), .010)
    E = rot('z', -38) @ rot('x', 74); q = (m - V(.265, .815, .165)) @ E     # leaf-shaped ears flop forward, tips out
    w = np.clip(1.05 - .62 * np.clip((q[..., 1] + .06) / .24, 0, 1) ** 1.3, .3, 1.2); q = np.stack([q[..., 0] / w, q[..., 1], q[..., 2] - .8 * q[..., 0] ** 2], -1)
    d = su(d, ell(q, (0, 0, 0), (.125, .185, .032)) * .8, .035)
    d = ss(d, ell(q, (0, -.005, .034), (.085, .135, .020)) * .8, .016)
    d = su(d, path(m, [(.20, .30, .19), (.205, .10, .27)], [.095, .078]), .05)     # front legs
    d = su(d, ell(m, (.205, .055, .285), (.085, .06, .09)), .02)
    d = ss(d, cap(m, (.205, .02, .40), (.205, .09, .375), .010, .008), .012)
    d = su(d, ell(m, (.31, .17, -.05), (.17, .19, .23)), .06); d = su(d, ell(m, (.36, .05, .14), (.085, .055, .10)), .03)
    d = ss(d, ell(m, (.135, .630, .398), (.057, .060, .06)), .014)            # sockets
    d = su(d, cap(m, (.10, .712, .372), (.185, .690, .335), .012, .010), .03) # brow, raised toward the middle
    y = p[..., 1] - (.425 + 1.4 * p[..., 0] ** 2); cut = np.maximum(np.abs(y) - .006, np.maximum(np.abs(p[..., 0]) - .115, .2 - p[..., 2])); d = ss(d, np.maximum(cut, -(d + .025)), .012)
    t = np.linspace(0, 1, 14); d = su(d, path(p, [(.05 * np.sin(9 * a) * (1 - .2 * a), .42 + .05 * np.cos(9 * a), -.55 - .06 * a) for a in t], [.026] * 14), .015)
    return floor(d, p)
def rabbit(p):
    m = mir(p)
    d = ell(p, (0, .31, -.16), (.335, .31, .43))
    d = su(d, ell(p, (0, .30, .10), (.24, .26, .22)), .08)                   # chest
    d = su(d, ell(p, (0, .565, .16), (.225, .205, .235), rot('x', 10)), .06) # head
    d = su(d, ell(m, (.085, .50, .315), (.092, .075, .085)), .035)           # cheeks
    d = su(d, ell(p, (0, .555, .375), (.045, .032, .035)), .02)              # nose
    d = ss(d, cap(p, (0, .535, .43), (0, .485, .425), .006, .006), .01)
    d = ss(d, path(m, [(0, .485, .425), (.05, .462, .405), (.085, .478, .39)], [.006] * 3), .01)
    E = rot('z', -9) @ rot('x', -16)
    d = su(d, ell(m, (.105, .93, .01), (.075, .27, .045), E), .035)          # upright ears
    d = ss(d, ell(m, (.107, .945, .052), (.045, .205, .028), E), .018)
    d = su(d, ell(m, (.235, .22, -.20), (.155, .215, .25), rot('x', -10)), .035)    # haunch
    d = su(d, ell(m, (.235, .055, .05), (.080, .055, .17)), .03)
    d = su(d, cap(m, (.115, .22, .24), (.115, .055, .31), .07, .055), .04); d = su(d, ell(m, (.115, .045, .345), (.058, .045, .075)), .02)
    for t in (-.02, .02): d = ss(d, cap(m, (.115 + t, .06, .43), (.115 + t, .035, .425), .006, .006), .008)
    d = su(d, ell(p, (0, .24, -.60), (.115, .115, .10)), .03)                # tail
    d = ss(d, ell(m, (.168, .605, .278), (.050, .054, .052)), .014)
    return floor(d, p)
def teapot(p):  # spout to +x, handle to -x, after the pot in the reference photo
    q = p - V(0, .30, 0); r = np.hypot(q[..., 0], q[..., 2]); rad = lambda R, y, h, rr: np.hypot(np.maximum(np.abs(r - R) - 0, 0), q[..., 1] - y) - rr
    d = ell(p, (0, .30, 0), (.47, .295, .47)); d = su(d, np.maximum(r - .25, np.abs(q[..., 1] + .275) - .03), .05)       # body and foot
    d = su(d, np.maximum(r - .265, np.abs(q[..., 1] - .255) - .035) - .008, .03)                                        # gallery
    lid = np.maximum(ell(p, (0, .545, 0), (.236, .112, .236)), .570 - p[..., 1]); d = su(d, lid, .010)                   # lid sits inside the rim
    d = np.minimum(d, 9)
    d = su(d, ell(p, (0, .685, 0), (.045, .05, .045)), .03); d = su(d, ell(p, (0, .728, 0), (.066, .058, .066)), .014)  # knob
    d = su(d, path(p, [(.38, .22, 0), (.52, .27, 0), (.63, .38, 0), (.70, .50, 0), (.745, .545, 0)], [.115, .088, .062, .048, .043], .03), .07); d = ss(d, cap(p, (.70, .49, 0), (.80, .62, 0), .022, .034), .008)
    d = su(d, path(p, [(-.27, .505, 0), (-.40, .555, 0), (-.53, .545, 0), (-.635, .475, 0), (-.68, .365, 0), (-.655, .255, 0), (-.57, .165, 0), (-.46, .125, 0), (-.34, .150, 0)], [.050, .046, .042, .038, .036, .036, .038, .044, .052], .02), .030)
    return floor(d, p)
# eyes: centre (mirrored in x), radius
EYES = {'toad': ((.235, .768, .188), .088), 'pig': ((.132, .628, .372), .053), 'rabbit': ((.158, .604, .262), .047), 'teapot': ((0, 0, 0), 0)}
H = {'toad': .92, 'pig': 1.05, 'rabbit': 1.25, 'teapot': .84}

def noise(p):  # slow hand-pressed unevenness
    return sum(a * np.sin(p[..., 0] * f + 1.3 * k) * np.sin(p[..., 1] * f * 1.1 + 2.1 * k) * np.sin(p[..., 2] * f * .9 + .7 * k) for k, (f, a) in enumerate([(9, .0035), (17, .0022), (31, .0012)]))
def build(name, f, out, tris):
    n = 300 if name == 'teapot' else 250; lo, hi = (V(-.82, -.03, -.52), V(.82, H[name], .52)) if name == 'teapot' else (V(-.62, -.03, -.78), V(.62, H[name], .56)); st = (hi - lo).max() / n
    ax = [np.arange(lo[i], hi[i], st) for i in range(3)]; g = np.stack(np.meshgrid(*ax, indexing='ij'), -1)
    F = lambda q: f(q) + noise(q)
    d = np.concatenate([F(s) for s in np.array_split(g, 24)], 0)
    v, t, *_ = marching_cubes(d, 0, spacing=(st,) * 3); v += lo
    v, t = fast_simplification.simplify(v.astype('f4'), t.astype('i4'), target_count=tris)
    v = v.astype(float); e = .004
    for _ in range(3):  # pull simplified vertices back to the surface
        gr = np.stack([F(v + e * np.eye(3)[i]) - F(v - e * np.eye(3)[i]) for i in range(3)], -1) / (2 * e); L = np.maximum(ln(gr)[:, None], .3); v -= F(v)[:, None] * gr / L ** 2 * .8
    nr = gr / np.maximum(ln(gr)[:, None], 1e-6)
    ao = np.ones(len(v))
    for i, h in enumerate((.02, .05, .10, .18, .28)): ao -= (h - np.clip(F(v + nr * h), 0, h)) / h * [.16, .2, .2, .16, .12][i]
    ground = np.clip((v[:, 1] + .06) / .3 + np.clip(nr[:, 1] + .6, 0, 1) * .6, .35, 1); ao = np.clip(ao, .06, 1) * ground
    cav = np.clip((F(v + nr * .015) - .015) * -60 + .5, 0, 1)      # 0 ridge, .5 flat, 1 crease
    a, b, c = v[t[:, 0]], v[t[:, 1]], v[t[:, 2]]
    if (np.einsum('ij,ij->i', np.cross(b - a, c - a), nr[t[:, 0]]) > 0).mean() < .5: t = t[:, ::-1]
    np.savez(f'{out}/{name}.npz', v=v, n=nr, ao=ao, cav=cav, t=t, eye=np.array(EYES[name][0]), er=EYES[name][1]); print(name, len(v), len(t), v.min(0).round(2), v.max(0).round(2))
if __name__ == '__main__':
    for k, f in (('toad', toad), ('pig', pig), ('rabbit', rabbit), ('teapot', teapot)):
        if len(sys.argv) < 3 or k in sys.argv[2:]: build(k, f, sys.argv[1], 22000)
