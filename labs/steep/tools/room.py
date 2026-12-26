"""Model the tea room, bake its light and export it. usage: room.py <assets dir> <samples> <size>
Light map channels: R lamp bounce (direct lamp light is drawn live), G window light, B paper lantern.
Three.js axes in comments; Blender is (x, -z, y)."""
import bpy, bmesh, math, sys, numpy as np
from mathutils import Vector, noise
A, SPP, SIZE = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
bpy.ops.wm.read_factory_settings(use_empty=True); S = bpy.context.scene
P = lambda x, y, z: Vector((x, -z, y))
mats = {}
def mat(n, col, img=None):
    if n in mats: return mats[n]
    m = bpy.data.materials.new(n); m.use_nodes = True; b = m.node_tree.nodes['Principled BSDF']; b.inputs['Base Color'].default_value = (*col, 1); b.inputs['Roughness'].default_value = .7
    if img:
        t = m.node_tree.nodes.new('ShaderNodeTexImage'); t.image = bpy.data.images.load(f'{A}/{img}'); m.node_tree.links.new(t.outputs[0], b.inputs['Base Color'])
    mats[n] = m; return m
objs = []
def add(name, bm, m, uv, bevel=0, smooth=False):
    me = bpy.data.meshes.new(name); bm.to_mesh(me); bm.free(); o = bpy.data.objects.new(name, me); S.collection.objects.link(o); me.materials.append(m)
    if bevel:
        q = o.modifiers.new('b', 'BEVEL'); q.width = bevel; q.segments = 2; q.limit_method = 'ANGLE'
        bpy.context.view_layer.objects.active = o; o.select_set(True); bpy.ops.object.modifier_apply(modifier='b'); o.select_set(False)
    me = o.data; l = me.uv_layers.new(name='UVMap')
    for p in me.polygons:
        p.use_smooth = smooth
        for i in p.loop_indices: l.data[i].uv = uv(me.vertices[me.loops[i].vertex_index].co, p.normal)
    objs.append(o); return o
def boxuv(s, along='x', off=(0, 0)):
    def f(c, n):
        a = max(range(3), key=lambda i: abs(n[i])); q = [c[i] for i in range(3) if i != a]
        g = {'x': 0, 'y': 1, 'z': 2}[along]
        u = c[g] if g != a else q[0]; v = [c[i] for i in range(3) if i != a and (g == a and i != [j for j in range(3) if j != a][0] or i != g)][-1]
        return (u / s + off[0], v / s + off[1])
    return f
def box(name, x0, x1, y0, y1, z0, z1, m, uv, bevel=.02):
    bm = bmesh.new(); bmesh.ops.create_cube(bm, size=1)
    for v in bm.verts: v.co = P((x0 + x1) / 2 + v.co.x * (x1 - x0), (y0 + y1) / 2 + v.co.z * (y1 - y0), (z0 + z1) / 2 - v.co.y * (z1 - z0))
    return add(name, bm, m, uv, bevel)
def lathe(name, prof, at, m, seg=48, s=1.0):
    bm = bmesh.new(); rings = []
    for r, y in prof: rings.append([bm.verts.new(P(at[0] + r * math.cos(a), at[1] + y, at[2] + r * math.sin(a))) for a in [2 * math.pi * i / seg for i in range(seg)]])
    for a, b in zip(rings, rings[1:]):
        for i in range(seg): bm.faces.new((a[i], b[i], b[(i + 1) % seg], a[(i + 1) % seg]))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces); return add(name, bm, m, lambda c, n: (math.atan2(-c.y - at[2], c.x - at[0]) / math.pi * s, c.z * s), smooth=True)
wood = mat('wood', (.2, .1, .05), 'wood.jpg'); dark = mat('lacquer', (.055, .024, .014)); rush = mat('rush', (.6, .45, .25), 'mat.jpg'); cloth = mat('cloth', (.05, .08, .16), 'cloth.jpg')
plaster = mat('plaster', (.34, .29, .23)); celadon = mat('celadon', (.55, .68, .58)); seed = mat('seed', (.06, .05, .045)); nut = mat('nut', (.52, .33, .16)); floorm = mat('floor', (.05, .04, .035)); tea = mat('tea', (.30, .13, .03))
# table: mitred frame around floating planks, as in the photo
TX, Z0, Z1 = 5.6, -3.65, 2.9; FW = .62
def quad(name, pts, m, uv, h=.34, bev=.022):
    bm = bmesh.new(); t = [bm.verts.new(P(x, 0, z)) for x, z in pts]; b = [bm.verts.new(P(x, -h, z)) for x, z in pts]; bm.faces.new(t); bm.faces.new(b[::-1])
    for i in range(4): bm.faces.new((t[i], b[i], b[(i + 1) % 4], t[(i + 1) % 4]))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces); return add(name, bm, m, uv, bev)
ux = lambda o: lambda c, n: (c.x / 2.6 + o, c.y / 2.6 + c.z / 2.6 + o * .7); uz = lambda o: lambda c, n: (c.y / 2.6 + o, c.x / 2.6 + c.z / 2.6 + o * .7); g = .012
quad('fr_f', [(-TX, Z1), (TX, Z1), (TX - FW - g, Z1 - FW), (-TX + FW + g, Z1 - FW)], wood, ux(.1)); quad('fr_b', [(-TX, Z0), (TX, Z0), (TX - FW - g, Z0 + FW), (-TX + FW + g, Z0 + FW)], wood, ux(.47))
quad('fr_l', [(-TX, Z0 + g), (-TX, Z1 - g), (-TX + FW, Z1 - FW - g), (-TX + FW, Z0 + FW + g)], wood, uz(.3)); quad('fr_r', [(TX, Z0 + g), (TX, Z1 - g), (TX - FW, Z1 - FW - g), (TX - FW, Z0 + FW + g)], wood, uz(.8))
zs = np.linspace(Z0 + FW, Z1 - FW, 5)
for i in range(4): quad(f'plank{i}', [(-TX + FW + g, zs[i] + g), (TX - FW - g, zs[i] + g), (TX - FW - g, zs[i + 1] - g), (-TX + FW + g, zs[i + 1] - g)], wood, ux(.23 * i + .05), bev=.014)
box('apron', -TX + .3, TX - .3, -.9, -.34, Z0 + .25, Z0 + .4, wood, ux(.6)); box('apron2', -TX + .3, TX - .3, -.9, -.34, Z1 - .4, Z1 - .25, wood, ux(.2))
# mat with a slightly wavy lie and cord loops at both ends
def sheet(name, x0, x1, z0, z1, nx, nz, y, m, s, wob, drape=None):
    bm = bmesh.new(); V = {}
    for i in range(nx + 1):
        for j in range(nz + 1):
            x, z = x0 + (x1 - x0) * i / nx, z0 + (z1 - z0) * j / nz; h = y + wob * (noise.noise((x * .9, z * .9, 3)) * .6 + noise.noise((x * 2.3, z * 2.3, 9)) * .3 + .4) * min(1, 4 * min(i / nx, 1 - i / nx) + .15)
            ex, ez = noise.noise((0, z * 3, 5)) * .012, noise.noise((x * 3, 0, 7)) * .012; X, Yy, Z = x + ex, h, z + ez
            if drape and z > drape: k = z - drape; r = .05; Z, Yy = (drape + r * math.sin(min(k / r, math.pi / 2)), h - r * (1 - math.cos(min(k / r, math.pi / 2))) - max(0, k - r * math.pi / 2))
            V[i, j] = (bm.verts.new(P(X, Yy, Z)), (x / s, -z / s))
    uvm = {v: uv for v, uv in V.values()}
    for i in range(nx):
        for j in range(nz): bm.faces.new([V[a][0] for a in ((i, j), (i, j + 1), (i + 1, j + 1), (i + 1, j))])
    bm.verts.index_update(); lut = {v.index: uv for v, uv in uvm.items()}; me = bpy.data.meshes.new(name); bm.to_mesh(me); bm.free(); o = bpy.data.objects.new(name, me); S.collection.objects.link(o); me.materials.append(m); l = me.uv_layers.new(name='UVMap')
    for p in me.polygons:
        p.use_smooth = True
        for i in p.loop_indices: l.data[i].uv = lut[me.loops[i].vertex_index]
    q = o.modifiers.new('s', 'SOLIDIFY'); q.thickness = .022; q.offset = -1; bpy.context.view_layer.objects.active = o; o.select_set(True); bpy.ops.object.modifier_apply(modifier='s'); o.select_set(False); objs.append(o)
sheet('mat', -3.35, 3.35, -2.75, 1.75, 40, 28, .024, rush, 1.05, .006)
sheet('runner', -1.72, 1.72, -3.0, 3.6, 34, 60, .047, cloth, 1.5, .009, drape=2.93)
# cord fringe on the mat's short ends
bm = bmesh.new()
for sx in (-1, 1):
    for k in range(38):
        z0 = -2.68 + k * .1185; 
        for t in range(2):
            pts = [(3.35 + d, z0 + math.sin(d * 14 + t * 3 + k) * .012 + t * .03) for d in np.linspace(-.02, .15 + .04 * noise.noise((k * 1.7, sx, t)), 5)]
            pv = None
            for x, z in pts:
                q = [bm.verts.new(P(sx * x, .010 + .007 * math.sin(a), z + .007 * math.cos(a))) for a in (0, 2.1, 4.2)]
                if pv: [bm.faces.new((pv[i], q[i], q[(i + 1) % 3], pv[(i + 1) % 3])) for i in range(3)]
                pv = q
bmesh.ops.recalc_face_normals(bm, faces=bm.faces); add('fringe', bm, mat('cord', (.55, .45, .30)), lambda c, n: (c.x, c.y))
# window wall
ZW = -5.2; X = 6.2; box('sill', -X, X, .02, .20, ZW - .3, ZW + .75, dark, boxuv(2.6), .03); box('below', -X, X, -4, .02, ZW - .1, ZW + .4, plaster, boxuv(3), .01)
box('head', -X, X, 5.5, 5.9, ZW - .25, ZW + .25, dark, boxuv(2.6)); 
for x in (-X, X): box(f'post{x}', x - .28, x + .28, -4, 7.5, ZW - .3, ZW + .3, dark, boxuv(2.6, 'z'), .04)
for sx in (-1, 1): box(f'wall{sx}', *sorted((sx * (X + .28), sx * 12)), -4, 7.5, ZW - .1, ZW + .1, plaster, boxuv(3), 0)
box('floor', -12, 12, -4.2, -4, -6, 8, floorm, boxuv(3), 0); box('ceil', -12, 12, 7.5, 7.7, -6, 8, plaster, boxuv(3), 0); box('backwall', -12, 12, -4, 7.5, 7.9, 8, plaster, boxuv(3), 0)
for sx in (-1, 1): box(f'side{sx}', *sorted((sx * 11.9, sx * 12)), -4, 7.5, -6, 8, plaster, boxuv(3), 0)
# sash frames with stepped lattice (bubujin pattern) around open centres
def bar(x0, x1, y0, y1, d=.07): box('bar', x0, x1, y0, y1, ZW - d / 2, ZW + d / 2, dark, boxuv(2.6), .008)
n = 4; w = 2 * (X - .28) / n; t = .042
for k in range(n):
    a = -X + .28 + k * w + .02; b = a + w - .04; f = .13
    bar(a, a + f, .2, 5.5, .15); bar(b - f, b, .2, 5.5, .15); bar(a + f, b - f, .2, .2 + f, .15); bar(a + f, b - f, 5.5 - f, 5.5, .15)
    L, R, B, U = a + f, b - f, .2 + f, 5.5 - f; i1, i2 = .30, .62
    bar(L, R, B + i1, B + i1 + t); bar(L, R, U - i1 - t, U - i1); bar(L + i1, L + i1 + t, B, U); bar(R - i1 - t, R - i1, B, U)
    m = (B + U) / 2; c = (L + R) / 2
    for y in (m - 1.0, m + 1.0): bar(L, L + i1, y, y + t); bar(R - i1, R, y, y + t)
    bar(c - .4, c - .4 + t, B, B + i1); bar(c + .4, c + .4 + t, B, B + i1); bar(c - .4, c - .4 + t, U - i1, U); bar(c + .4, c + .4 + t, U - i1, U)
# cups, seed dish, caddy
cup = [(.001, .035), (.10, .035), (.125, .0), (.135, .0), (.137, .03), (.19, .09), (.235, .19), (.262, .30), (.254, .302), (.225, .195), (.18, .105), (.10, .062), (.001, .055)]
for i, (x, z) in enumerate([(-2.95, -1.35), (2.78, -1.25), (-.86, -2.42)]):
    lathe(f'cup{i}', cup, (x, .024 if abs(x) > 1.7 else .05, z), celadon); lathe(f'cuptea{i}', [(.001, .215), (.236, .215)], (x, .024 if abs(x) > 1.7 else .05, z), tea)
lathe('dish', [(.001, .03), (.30, .03), (.32, .0), (.36, .0), (.37, .03), (.52, .075), (.60, .13), (.592, .142), (.50, .092), (.35, .055), (.001, .05)], (-3.25, .024, -2.25), celadon)
rng = np.random.default_rng(2)
def ell(bm, c, r, R, seg=7):
    for v in bmesh.ops.create_uvsphere(bm, u_segments=seg, v_segments=5, radius=1)['verts']: q = R @ Vector((v.co.x * r[0], v.co.y * r[1], v.co.z * r[2])); v.co = q + c
from mathutils import Euler
bs, bn = bmesh.new(), bmesh.new()
for i in range(130):
    a, r = rng.uniform(0, 6.28), .44 * math.sqrt(rng.uniform()); ell(bs, P(-3.25 + r * math.cos(a), .105 + (.15 * (1 - (r / .46) ** 2)) * rng.uniform(.3, 1), -2.25 + r * math.sin(a)), (.052, .026, .012), Euler((rng.uniform(-.5, .5), rng.uniform(-.5, .5), rng.uniform(0, 6.28))).to_matrix())
for i in range(26): ell(bs, P(-2.55 + rng.normal() * .28, .037, -1.95 + rng.normal() * .22), (.052, .026, .012), Euler((0, 0, rng.uniform(0, 6.28))).to_matrix())
PN = [(3.18, -.92, .4), (3.42, -.78, 1.9), (3.06, -.66, 2.7), (3.30, -.55, 1.1), (3.66, -.95, .1), (3.55, -.44, 2.2), (3.02, -.40, .8), (3.35, -.76, 1.3)]
for i, (x, z, th) in enumerate(PN):
    R = Euler((rng.uniform(0, 6), 0, th), 'XYZ').to_matrix(); c = P(x, .072 if i < 7 else .145, z)
    N, K = 22, 14; w = rng.uniform(.82, 1.05); rg = []
    for a in range(N + 1):
        u = a / N; q = -.135 + .27 * u; r = .050 * w * (1 - abs(2 * u - 1) ** 5.0) ** .5 * (1 - .30 * math.exp(-((u - .52) / .13) ** 2)) * (1 + .10 * math.sin(u * 40) * (.5 + .5 * math.cos(i)))
        rg.append([bn.verts.new(c + R @ Vector((q, r * (1 + .05 * math.cos(5 * b)) * math.cos(b) + .012 * math.sin(u * 3.1), r * (1 + .05 * math.cos(5 * b)) * math.sin(b)))) for b in [2 * math.pi * j / K for j in range(K)]])
    for a, b in zip(rg, rg[1:]):
        for j in range(K): bn.faces.new((a[j], a[(j + 1) % K], b[(j + 1) % K], b[j]))
bmesh.ops.recalc_face_normals(bn, faces=bn.faces); add('seeds', bs, seed, lambda c, n: (c.x, c.y), smooth=True); add('nuts', bn, nut, lambda c, n: (c.x * 3, c.y * 3), smooth=True)
# tea jars, a stack of bowls and a scroll box along the window sill
for x, z, h, r, mt in [(-4.75, -4.72, .62, .25, celadon), (-4.18, -4.78, .44, .21, plaster), (4.55, -4.74, .54, .24, plaster), (5.12, -4.76, .72, .26, celadon)]:
    lathe('jar', [(.001, 0), (r * .78, 0), (r * .86, .02), (r, h * .30), (r * .98, h * .58), (r * .66, h * .86), (r * .60, h * .90), (r * .74, h * .92), (r * .76, h * .99), (r * .30, h * 1.05), (r * .16, h * 1.08), (r * .18, h * 1.16), (.001, h * 1.18)], (x, .20, z), mt, 40)
for i in range(4): lathe('bowl', [(.001, .03), (.09, .03), (.10, 0), (.12, 0), (.125, .03), (.20, .10), (.235, .17), (.225, .172), (.19, .11), (.10, .05), (.001, .045)], (-3.52, .20 + i * .062, -4.74), celadon, 40)
box('scroll', 3.55, 4.18, .20, .36, -4.95, -4.62, wood, boxuv(2.6), .02)
# lantern body and a stand-in teapot cast shadows but are not in the map
lathe('lbody', [(.16, 0), (.20, .05), (.33, .14), (.38, .30), (.385, .52), (.36, .72), (.28, .88), (.19, .95)], (2.95, .05, -2.55), dark); objs.pop().name = 'LB'
# join, second UV, bake
bpy.ops.object.select_all(action='DESELECT')
for o in objs: o.select_set(True)
bpy.context.view_layer.objects.active = objs[0]; bpy.ops.object.join(); R = bpy.context.object; R.name = 'room'
R.data.uv_layers.new(name='LM'); R.data.uv_layers.active = R.data.uv_layers['LM']
bpy.ops.object.mode_set(mode='EDIT'); bpy.ops.mesh.select_all(action='SELECT'); bpy.ops.uv.smart_project(angle_limit=1.1, island_margin=.0016, area_weight=.2); bpy.ops.uv.pack_islands(margin=.0014, rotate=True); bpy.ops.object.mode_set(mode='OBJECT')
print('tris', sum(len(p.vertices) - 2 for p in R.data.polygons))
img = bpy.data.images.new('lm', SIZE, SIZE, float_buffer=True, alpha=False)
for m in mats.values(): t = m.node_tree.nodes.new('ShaderNodeTexImage'); t.image = img; m.node_tree.nodes.active = t
S.render.engine = 'CYCLES'; S.cycles.samples = SPP; S.cycles.max_bounces = 6; S.world = bpy.data.worlds.new('w'); S.world.use_nodes = True; S.world.node_tree.nodes['Background'].inputs[1].default_value = 0; S.render.bake.margin = 6; S.render.bake.use_clear = True
def light(kind, loc, to, e, **k):
    d = bpy.data.lights.new('l', kind); d.energy = e
    for a, b in k.items(): setattr(d, a, b)
    o = bpy.data.objects.new('l', d); S.collection.objects.link(o); o.location = P(*loc); o.rotation_euler = (P(*to) - P(*loc)).to_track_quat('-Z', 'Y').to_euler(); return o
out = []
def bake(lights, flt):
    for l in lights: l.hide_render = False
    S.render.bake.use_pass_direct = 'DIRECT' in flt; S.render.bake.use_pass_indirect = True; S.render.bake.use_pass_color = False
    bpy.ops.object.bake(type='DIFFUSE', pass_filter=flt, uv_layer='LM'); a = np.array(img.pixels[:]).reshape(SIZE, SIZE, -1)[..., :3].mean(-1); out.append(a)
    for l in lights: l.hide_render = True
lamp = light('SPOT', (0, 5.2, -.6), (0, 0, -.6), 300, spot_size=1.75, spot_blend=.6, shadow_soft_size=.35); win = light('AREA', (0, 3.6, ZW - .9), (0, 1.0, 1), 260, shape='RECTANGLE', size=11, size_y=5.5); lan = light('POINT', (2.95, .55, -2.55), (0, 0, 0), 12, shadow_soft_size=.3)
for l in (lamp, win, lan): l.hide_render = True
bpy.ops.object.select_all(action='DESELECT'); R.select_set(True); bpy.context.view_layer.objects.active = R
bake([lamp], {'INDIRECT'}); bake([win], {'DIRECT', 'INDIRECT'}); bpy.data.objects['LB'].hide_render = True; bake([lan], {'DIRECT', 'INDIRECT'})
np.save(f'{A}/../lm.npy', np.stack(out, -1).astype('f4')); 
for m in mats.values():
    for nd in [x for x in m.node_tree.nodes if x.type == 'TEX_IMAGE']: m.node_tree.nodes.remove(nd)
bpy.ops.object.select_all(action='DESELECT'); R.select_set(True)
bpy.ops.export_scene.gltf(filepath=f'{A}/room.glb', use_selection=True, export_apply=True, export_materials='EXPORT', export_tangents=False)
