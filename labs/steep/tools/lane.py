"""Render the rainy lane seen from the tea room. usage: lane.py <out dir> <sky|warm|depth|bamboo> <width> <samples>
Metres. Camera is the origin, 4.7 m above the lane, looking along +y."""
import bpy, bmesh, math, sys, numpy as np
from mathutils import Vector, noise, Matrix, Euler
OUT, WHAT, W, SPP = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4]); H = W // 2
bpy.ops.wm.read_factory_settings(use_empty=True); S = bpy.context.scene; rng = np.random.default_rng(11); G = -4.7
def mat(n, col, rough=.6, emit=None, bump=0, bs=8, dirt=0, spec=.5):
    m = bpy.data.materials.new(n); m.use_nodes = True; t = m.node_tree; b = t.nodes['Principled BSDF']; b.inputs['Base Color'].default_value = (*col, 1); b.inputs['Roughness'].default_value = rough
    if WHAT == 'depth':
        e = t.nodes.new('ShaderNodeEmission'); c = t.nodes.new('ShaderNodeCameraData'); t.links.new(c.outputs['View Distance'], e.inputs['Strength']); t.links.new(e.outputs[0], t.nodes['Material Output'].inputs[0]); return m
    if emit and WHAT == 'warm':
        b.inputs['Emission Color'].default_value = (*emit[:3], 1); b.inputs['Emission Strength'].default_value = emit[3]
        if n in ('paper', 'dimp'):   # lamps stand at different heights behind the paper
            x = t.nodes.new('ShaderNodeTexCoord'); mp = t.nodes.new('ShaderNodeMapping'); mp.inputs['Scale'].default_value = (.8, .8, 1.1); q = t.nodes.new('ShaderNodeTexNoise'); q.inputs['Scale'].default_value = 1.0; q.inputs['Detail'].default_value = 1; r = t.nodes.new('ShaderNodeMapRange'); r.inputs[1].default_value = .32; r.inputs[2].default_value = .68; r.inputs[3].default_value = emit[3] * .22; r.inputs[4].default_value = emit[3] * 1.25
            t.links.new(x.outputs['Object'], mp.inputs[0]); t.links.new(mp.outputs[0], q.inputs['Vector']); t.links.new(q.outputs[0], r.inputs[0]); t.links.new(r.outputs[0], b.inputs['Emission Strength'])
    if bump or dirt:
        x = t.nodes.new('ShaderNodeTexCoord'); n1 = t.nodes.new('ShaderNodeTexNoise'); n1.inputs['Scale'].default_value = bs; n1.inputs['Detail'].default_value = 7; t.links.new(x.outputs['Object'], n1.inputs['Vector'])
        if bump: q = t.nodes.new('ShaderNodeBump'); q.inputs['Strength'].default_value = bump; q.inputs['Distance'].default_value = .02; t.links.new(n1.outputs[0], q.inputs['Height']); t.links.new(q.outputs[0], b.inputs['Normal'])
        if dirt:
            r = t.nodes.new('ShaderNodeValToRGB'); r.color_ramp.elements[0].position = .35; r.color_ramp.elements[1].position = .68; r.color_ramp.elements[0].color = (*[c * (1 - dirt) for c in col], 1); r.color_ramp.elements[1].color = (*col, 1); n2 = t.nodes.new('ShaderNodeTexNoise'); n2.inputs['Scale'].default_value = 1.1; n2.inputs['Detail'].default_value = 9; mp = t.nodes.new('ShaderNodeMapping'); mp.inputs['Scale'].default_value = (1.6, 1.6, .45); t.links.new(x.outputs['Object'], mp.inputs[0]); t.links.new(mp.outputs[0], n2.inputs['Vector']); t.links.new(n2.outputs[0], r.inputs[0]); t.links.new(r.outputs[0], b.inputs['Base Color'])
    return m
tile = mat('tile', (.045, .050, .055), .33, bump=.25, bs=30); white = mat('white', (.56, .55, .50), .75, bump=.2, bs=14, dirt=.62); wood = mat('wood', (.075, .036, .022), .45); stone = mat('stone', (.10, .10, .095), .16, bump=.35, bs=7, dirt=.5); paper = mat('paper', (.5, .4, .25), .8, (1, .52, .19, 5.5)); dimp = mat('dimp', (.3, .24, .16), .8, (1, .50, .18, 1.3)); offp = mat('offp', (.10, .09, .08), .5); red = mat('red', (.5, .03, .02), .6, (1, .13, .035, 9)); amber = mat('amber', (.6, .4, .2), .6, (1, .50, .15, 14)); metal = mat('metal', (.02, .02, .02), .5)
def obj(n, bm, m, smooth=False):
    me = bpy.data.meshes.new(n); bm.to_mesh(me); bm.free(); me.materials.append(m); o = bpy.data.objects.new(n, me); S.collection.objects.link(o)
    if smooth: me.shade_smooth()
    return o
def box(x0, x1, y0, y1, z0, z1, m):
    bm = bmesh.new(); bmesh.ops.create_cube(bm, size=1)
    for v in bm.verts: v.co = Vector(((x0 + x1) / 2 + v.co.x * (x1 - x0), (y0 + y1) / 2 + v.co.y * (y1 - y0), (z0 + z1) / 2 + v.co.z * (z1 - z0)))
    return obj('b', bm, m)
# one roof slope: barrel tiles laid in overlapping courses. u runs along the eave, s up the slope
def slope(p0, udir, up, length, run, rise, m=tile):
    p0, udir, up = Vector(p0), Vector(udir), Vector(up); cw = .21; nu = int(length / cw) * 8; L = math.hypot(run, rise); ns = int(L / .2) * 4; n = (up * run + Vector((0, 0, rise))).normalized(); nrm = udir.cross(n); nrm = nrm if nrm.z > 0 else -nrm
    us = np.linspace(0, length, nu + 1); ss = np.linspace(0, L, ns + 1); bm = bmesh.new(); g = []
    for i, u in enumerate(us):
        ph = (u / cw) % 1; h = .075 * math.sqrt(max(0, 1 - ((ph - .5) / .31) ** 2)) if abs(ph - .5) < .31 else .012 * abs(ph - .5); row = []; j0 = noise.noise((round(u / cw - .5) * 3.1, p0.x, p0.y)) * .02
        for s in ss:
            f = (s / .2 + (0 if h > .02 else .5)) % 1; sag = -.10 * math.sin(math.pi * s / L); c = p0 + udir * u + n * (s + j0) + nrm * (h + (1 - f) * .022 + sag + noise.noise((u * .5, s * .5, p0.x)) * .05); row.append(bm.verts.new(c))
        g.append(row)
    for a, b in zip(g, g[1:]):
        for j in range(ns): bm.faces.new((a[j], b[j], b[j + 1], a[j + 1]))
    obj('roof', bm, m)
    bm = bmesh.new()       # round end tiles along the eave
    for i in range(int(length / cw)):
        c = p0 + udir * (i + .5) * cw + nrm * .02 - n * .01; q = (-n).to_track_quat('Z', 'Y').to_matrix().to_4x4(); q.translation = c; bmesh.ops.create_cone(bm, cap_ends=True, segments=12, radius1=.075, radius2=.075, depth=.04, matrix=q)
    obj('ends', bm, m); return n, nrm, L
def lattice(x0, x1, z0, z1, y, glow, axis='x', face=1):
    f = lambda a0, a1, d0, d1, b0, b1, m: box(a0, a1, y + d0, y + d1, b0, b1, m) if axis == 'x' else box(y + d0, y + d1, a0, a1, b0, b1, m)
    s = -1 if face > 0 else 1; f(x0, x1, *sorted((0, .02)), z0, z1, glow); d = sorted((s * .05, s * .01)); fr = sorted((s * .09, 0))
    for a, b in ((x0 - .05, x0 + .04), (x1 - .04, x1 + .05)): f(a, b, *fr, z0 - .05, z1 + .05, wood)
    for a, b in ((z0 - .05, z0 + .05), (z1 - .05, z1 + .05)): f(x0, x1, *fr, a, b, wood)
    n = max(3, round((x1 - x0) / .17)); k = max(3, round((z1 - z0) / .24))
    for i in range(1, n): a = x0 + (x1 - x0) * i / n; f(a - .011, a + .011, *d, z0, z1, wood)
    for i in range(1, k):
        a = z0 + (z1 - z0) * i / k; f(x0, x1, *d, a - .011, a + .011, wood)
def lantern(x, y, z, r=.19, m=red):
    bm = bmesh.new(); bmesh.ops.create_uvsphere(bm, u_segments=20, v_segments=12, radius=r)
    for v in bm.verts: v.co.z *= .82; v.co += Vector((x, y, z))
    obj('lan', bm, m, True); box(x - .09, x + .09, y - .09, y + .09, z + r * .76, z + r * .88, metal); box(x - .09, x + .09, y - .09, y + .09, z - r * .88, z - r * .76, metal); box(x - .004, x + .004, y - .004, y + .004, z + r * .8, z + r * .8 + .5, metal); box(x - .012, x + .012, y - .012, y + .012, z - r * .8 - .28, z - r * .8, m)
if WHAT != 'bamboo':
    # wet flagstones
    bm = bmesh.new(); y = 1.5; r = 0
    while y < 60:
        h = rng.uniform(.45, .75); x = -16 + rng.uniform(0, .6)
        while x < 16:
            w = rng.uniform(.6, 1.3); z = G + rng.uniform(-.012, .012); q = [bm.verts.new((x + a, y + b, z + rng.uniform(-.006, .006))) for a, b in ((.012, .012), (w - .012, .012), (w - .012, h - .012), (.012, h - .012))]; bm.faces.new(q); x += w
        y += h
    obj('flags', bm, stone); box(-40, 40, -3, 80, G - .3, G - .02, mat('gap', (.03, .03, .03), .1))
    AX0, AX1 = -.4, 2.5                                   # the alley leading away
    def house(x0, x1, y0, depth, eave, rise, lit, seedv, gable=True):
        z = G + eave; slope((x0 - .3, y0 - .75, z), (1, 0, 0), (0, 1, 0), x1 - x0 + .6, depth / 2 + .75, rise); slope((x1 + .3, y0 + depth + .75, z), (-1, 0, 0), (0, -1, 0), x1 - x0 + .6, depth / 2 + .75, rise)
        ry, rz = y0 + depth / 2, z + rise; box(x0 - .3, x1 + .3, ry - .09, ry + .09, rz - .05, rz + .22, tile); bm = bmesh.new(); bmesh.ops.create_cone(bm, cap_ends=True, segments=10, radius1=.11, radius2=.11, depth=x1 - x0 + .6, matrix=Matrix.Translation(((x0 + x1) / 2, ry, rz + .24)) @ Matrix.Rotation(math.pi / 2, 4, 'Y')); obj('ridge', bm, tile, True)
        box(x0, x1, y0, y0 + depth, G, z + .12, white); box(x0, x1, y0 - .72, y0 - .02, z - .10, z - .04, wood)
        for k in np.arange(x0 + .2, x1, .42): box(k, k + .07, y0 - .7, y0, z - .19, z - .08, wood)
        if gable:       # stepped fire walls, the signature of these towns
            for gx in (x0 - .42, x1 + .12):
                for a, b, hh in ((y0 - .85, y0 + depth * .22, .45), (y0 + depth * .22, y0 + depth * .78, rise + .55 - .35), (y0 + depth * .78, y0 + depth + .85, .45)):
                    box(gx, gx + .30, a, b, G, z + hh, white); box(gx - .12, gx + .42, a - .12, b + .12, z + hh, z + hh + .07, tile); box(gx - .05, gx + .35, a - .06, b + .06, z + hh + .07, z + hh + .15, tile); box(gx + .06, gx + .24, a - .16, b + .16, z + hh + .15, z + hh + .24, tile)
        n = int((x1 - x0) / 1.55); w = (x1 - x0) / n
        for i in range(n):
            a = x0 + i * w; g = {0: offp, 1: dimp, 2: paper}[lit[i % len(lit)]]; box(a - .07, a + .07, y0 - .1, y0 + .05, G, z - .1, wood)
            lattice(a + .16, a + w - .16, G + 1.0, z - .55, y0 - .04, g); box(a + .07, a + w - .07, y0 - .07, y0, G + .1, G + .9, wood); lattice(a + .16, a + w - .16, z - .47, z - .2, y0 - .04, g)
    house(-13.5, AX0 - .5, 6.6, 6.0, 3.05, 1.75, [0, 1, 0, 2, 2, 0, 1, 2], 1); house(AX1 + .5, 14, 6.9, 6.4, 3.25, 1.85, [0, 2, 1, 0, 2, 0, 0], 2)
    house(-14, AX0 - .5, 15.5, 6, 3.6, 2.0, [0, 2, 0, 0, 1, 0, 2, 0], 3); house(AX1 + .5, 13, 16.5, 6, 4.0, 1.9, [1, 0, 2, 0, 0], 4)
    house(-16, -1.4, 26, 7, 5.6, 2.2, [0, 0, 2, 0, 1, 0, 0, 0, 2], 5); house(3.6, 17, 27, 7, 5.0, 2.2, [0, 2, 0, 0, 1, 0], 6); house(-9, 12, 40, 8, 7.2, 2.6, [0, 0, 1, 0, 0, 2, 0], 7)
    # alley walls get their own side windows
    for y, s, g in ((9.0, -1, paper), (12, 1, dimp), (18, -1, dimp), (19.5, 1, paper), (29, -1, paper)):
        x = AX0 - .19 if s < 0 else AX1 + .19; lattice(y, y + 1.1, G + 1.2, G + 2.3, x, g, 'y', -1 if s < 0 else 1)
    for x, y, z, m in ((-1.9, 5.75, -1.95, red), (-3.75, 5.75, -1.95, red), (3.8, 6.05, -1.75, red), (5.6, 6.05, -1.75, red), (-.15, 10.5, -1.6, amber), (2.2, 14.5, -1.4, red), (.0, 19, -1.3, red), (2.2, 24, -1.1, amber), (1.0, 31, -.8, red), (-7.4, 5.75, -1.95, red), (-9.3, 5.75, -1.95, red), (9.3, 6.05, -1.75, red)): lantern(x, y, z, .19 if m == red else .14, m)
    box(-14, 14, 38, 38.2, G, G + 3, white)
    for y0 in (9.5, 21): bm = bmesh.new(); [bmesh.ops.create_cube(bm, size=.02, matrix=Matrix.Translation((AX0 + (AX1 - AX0) * t, y0 + t * .8, -.7 - .5 * math.sin(math.pi * t) + 1))) for t in np.linspace(0, 1, 140)]; obj('wire', bm, metal)
    for x, y, r in ((-2.4, 5.4, .26), (-2.95, 5.55, .19), (3.3, 5.6, .24), (4.6, 5.7, .3)):    # plant pots by the doors
        bm = bmesh.new(); bmesh.ops.create_cone(bm, cap_ends=True, segments=16, radius1=r * .7, radius2=r, depth=.42, matrix=Matrix.Translation((x, y, G + .21))); obj('pot', bm, mat('p', (.10, .05, .03), .4), True); bm = bmesh.new(); lf = mat('lf', (.03, .06, .02), .35)
        for i in range(170):
            a, e, l = rng.uniform(0, 6.28), rng.uniform(.2, 1.5), rng.uniform(.25, .6) * r * 3.6; d = Vector((math.cos(a) * math.cos(e), math.sin(a) * math.cos(e), math.sin(e))); c = Vector((x, y, G + .42)); sd = d.cross(Vector((0, 0, 1))).normalized() * .018; p = [c + d * l * .3, c + d * l * .65 + sd, c + d * l + Vector((0, 0, -.12 * l)), c + d * l * .65 - sd]; bm.faces.new([bm.verts.new(q) for q in p])
        obj('leaves', bm, lf)
else:
    culm = mat('culm', (.10, .15, .045), .3); leaf = mat('leafb', (.055, .115, .028), .38); bc, bl = bmesh.new(), bmesh.new()
    def leafat(c, d, l):
        up = Vector((0, 0, 1)); sd = d.cross(up).normalized(); sd = (sd * math.cos(k := rng.uniform(-.9, .9)) + up * math.sin(k)); w = l * .062; pts = [(0, 0), (.22, 1), (.5, .85), (.8, .38), (1, 0)]; L = []; R = []
        for t, ww in pts: q = c + d * l * t + Vector((0, 0, -.32 * l * t * t)); L.append(bl.verts.new(q + sd * w * ww)); R.append(bl.verts.new(q - sd * w * ww) if 0 < t < 1 else L[-1])
        for i in range(4): f = [L[i], L[i + 1], R[i + 1], R[i]]; f = list(dict.fromkeys(f)); bl.faces.new(f)
    for i in range(9):
        x = -1.35 + rng.normal() * .28 + i * .05; y = 2.2 + rng.uniform(-.25, .5); lean = rng.uniform(.02, .20); pts = [Vector((x + lean * t * t * 1.5, y, -3.2 + 5.4 * t)) for t in np.linspace(0, 1, 26)]; r = rng.uniform(.012, .022)
        for j, (a, b) in enumerate(zip(pts, pts[1:])):
            q = (b - a).to_track_quat('Z', 'Y').to_matrix().to_4x4(); q.translation = (a + b) / 2; bmesh.ops.create_cone(bc, cap_ends=False, segments=8, radius1=r * (1 - j / 34), radius2=r * (1 - j / 34) * .96, depth=(b - a).length, matrix=q)
            if j > 6:
                for _ in range(2):
                    an = rng.uniform(0, 6.28); d = Vector((math.cos(an), math.sin(an) * .6, rng.uniform(-.1, .5))).normalized(); bl0 = rng.uniform(.2, .55); e = a + d * bl0; q = d.to_track_quat('Z', 'Y').to_matrix().to_4x4(); q.translation = (a + e) / 2; bmesh.ops.create_cone(bc, cap_ends=False, segments=5, radius1=.004, radius2=.002, depth=bl0, matrix=q)
                    for t in np.linspace(.35, 1, 5):
                        for s in range(rng.integers(1, 4)): an2 = an + rng.uniform(-.9, .9); leafat(a + d * bl0 * t, Vector((math.cos(an2), math.sin(an2) * .7, rng.uniform(-.75, .15))).normalized(), rng.uniform(.10, .19))
    obj('culms', bc, culm, True); obj('bl', bl, leaf); S.render.film_transparent = True
S.world = bpy.data.worlds.new('w'); S.world.use_nodes = True; bg = S.world.node_tree.nodes['Background']; bg.inputs[0].default_value = (1, 1, 1, 1); bg.inputs[1].default_value = {'sky': .5, 'warm': 0, 'depth': 0, 'bamboo': .5}[WHAT]
if WHAT == 'warm':
    d = bpy.data.lights.new('room', 'AREA'); d.energy = 90; d.color = (1, .62, .3); d.size = 2.4; o = bpy.data.objects.new('room', d); S.collection.objects.link(o); o.location = (0, .7, .2); o.rotation_euler = (math.radians(70), 0, 0)
if WHAT == 'bamboo':     # sky in white, window glow in a second light read from the red-minus-blue difference
    d = bpy.data.lights.new('room', 'AREA'); d.energy = 26; d.color = (1, 0, 0); d.size = 2; o = bpy.data.objects.new('room', d); S.collection.objects.link(o); o.location = (.6, .2, -.6); o.rotation_euler = (math.radians(88), 0, .4); bg.inputs[0].default_value = (0, 1, 0, 1)
c = bpy.data.cameras.new('c'); co = bpy.data.objects.new('c', c); S.collection.objects.link(co); S.camera = co; co.rotation_euler = (math.radians(90), 0, 0); c.sensor_width = 36; c.lens = 18 / 1.30; c.shift_y = -.105; c.clip_end = 200
S.render.engine = 'CYCLES'; S.cycles.samples = 1 if WHAT == 'depth' else SPP; S.cycles.use_denoising = WHAT != 'depth'; S.cycles.max_bounces = 5; S.cycles.sample_clamp_indirect = 4; S.render.resolution_x = W if WHAT != 'bamboo' else H; S.render.resolution_y = H; S.render.image_settings.file_format = 'OPEN_EXR'; S.render.image_settings.color_depth = '16'; S.render.image_settings.color_mode = 'RGBA'; S.render.filepath = f'{OUT}/lane_{WHAT}.exr'
if WHAT == 'bamboo': co.location = (-1.3, 0, 0); c.lens = 18 / .62; c.shift_y = -.05
bpy.ops.render.render(write_still=True)
