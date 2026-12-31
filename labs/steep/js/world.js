// The tea room: scene, light, pets, cards and tea. Game flow lives in main.js.
import * as THREE from '../lib/three.module.min.js';
import { NOISE, GLASS_V, GLASS_F, POST_V, DOWN0_F, DOWN1_F, BLUR_F, BOKEH_F, FINAL_F } from './shaders.js';
import { paintDeck, cellOf, COLS, ROWS, RATIO } from './art.js';
const { Vector3: V3, Quaternion: Q4, Matrix4: M4, Euler: E3, Color } = THREE;
export const CW = 0.45,
  CH = CW * RATIO,
  TH = 0.0042,
  PET = 0.86,
  FAN = 0.64;
const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x)),
  lerp = (a, b, k) => a + (b - a) * k,
  ss = (a, b, x) => {
    x = clamp((x - a) / (b - a));
    return x * x * (3 - 2 * x);
  };
const eul = (x, y, z, o = 'XYZ') => new Q4().setFromEuler(new E3(x, y, z, o));
const FLAT_UP = eul(-Math.PI / 2, 0, 0),
  FLAT_DOWN = eul(Math.PI / 2, 0, 0),
  tmpM = new M4(),
  tmpV = new V3(),
  tmpQ = new Q4(),
  tmpS = new V3();
const hash = (n) => {
  const x = Math.sin(n * 127.1) * 43758.5453;
  return x - Math.floor(x);
};

// One night, keyed by how far the leading team has climbed (0 = Twos, 1 = Aces).
const NIGHT = [
  { t: 0, sky: [0.2, 0.29, 0.46], rain: 1, clear: 0, warm: 1, room: [0.3, 0.42, 0.66], lamp: 1, wind: 1 },
  { t: 0.32, sky: [0.075, 0.115, 0.2], rain: 0.85, clear: 0, warm: 1.05, room: [0.15, 0.23, 0.42], lamp: 1, wind: 1 },
  { t: 0.58, sky: [0.075, 0.11, 0.2], rain: 0.18, clear: 0.5, warm: 0.95, room: [0.17, 0.26, 0.46], lamp: 1, wind: 0.7 },
  { t: 0.75, sky: [0.1, 0.145, 0.25], rain: 0, clear: 1, warm: 0.8, room: [0.24, 0.34, 0.56], lamp: 1, wind: 0.5 },
  { t: 0.92, sky: [0.56, 0.46, 0.58], rain: 0, clear: 0.1, warm: 0.2, room: [1.7, 1.12, 0.98], lamp: 0.7, wind: 0.45 },
  { t: 1, sky: [0.62, 0.54, 0.6], rain: 0, clear: 0, warm: 0.3, room: [2.5, 1.55, 0.92], lamp: 0.6, wind: 0.4 },
];
const LAMP = new Color(1, 0.7, 0.42),
  LANT = new Color(1, 0.55, 0.22);

export class World {
  constructor(canvas, sfx, opts) {
    this.canvas = canvas;
    this.sfx = sfx;
    this.opts = opts;
    this.t = 0;
    this.night = 0;
    this.nightTo = 0;
    this.flash = 0;
    this.shake = 0;
    this.speed = 1;
    const r = (this.renderer = new THREE.WebGLRenderer({ canvas, antialias: false, powerPreference: 'high-performance', stencil: false }));
    r.toneMapping = THREE.NoToneMapping;
    r.outputColorSpace = THREE.LinearSRGBColorSpace;
    r.shadowMap.enabled = true;
    r.shadowMap.type = THREE.PCFSoftShadowMap;
    r.info.autoReset = false;
    this.scene = new THREE.Scene();
    this.cam = new THREE.PerspectiveCamera(42, 1.6, 0.1, 60);
    this.mode = 'title';
    this.camK = 0;
    this.look = { x: 0, y: 0, tx: 0, ty: 0 };
    this.u = {
      uT: { value: 0 },
      uLamp: { value: new Color() },
      uSkyL: { value: new Color() },
      uLan: { value: new Color() },
      uOcc: { value: Array.from({ length: 6 }, () => new THREE.Vector4(0, -9, 0, 0.01)) },
      uWetSpot: { value: Array.from({ length: 4 }, () => new THREE.Vector4(0, 0, 0.1, 0)) },
      uHandL: { value: new Color(1, 0.96, 0.88) },
    };
    this.anims = [];
    this.shadowSize = 0;
    this.scaleDyn = 1;
    this.frames = [];
  }
  async load(base, progress) {
    const files = [
      ['models.js', 3e6],
      ...['wood', 'wood_n', 'cloth', 'cloth_n', 'mat', 'mat_n', 'lantern', 'light', 'lane_sky', 'lane_warm'].map((n) => [n + '.jpg', 3e5]),
      ['bamboo.png', 7e5],
    ];
    const total = files.reduce((s, f) => s + f[1], 0);
    let got = 0;
    const data = {};
    await Promise.all(
      files.map(async ([f, size]) => {
        if (f === 'models.js') {
          const m = await import(new URL('../assets/models.js', import.meta.url));
          this.idx = m.index;
          this.bin = Uint8Array.from(atob(m.data), (c) => c.charCodeAt(0)).buffer;
          got += size;
          progress(got / total);
          return;
        }
        const r = await fetch(base + f);
        if (!r.ok) throw new Error(f + ' ' + r.status);
        const rd = r.body.getReader(),
          parts = [];
        let n = 0;
        for (;;) {
          const { done, value } = await rd.read();
          if (done) break;
          parts.push(value);
          const c = Math.min(value.length, Math.max(0, size - n));
          n += value.length;
          got += c;
          progress(got / total);
        }
        const b = new Blob(parts);
        data[f] = await createImageBitmap(b, { imageOrientation: 'flipY', premultiplyAlpha: 'none', colorSpaceConversion: 'none' });
      }),
    );
    const aniso = Math.min(8, this.renderer.capabilities.getMaxAnisotropy());
    this.tex = {};
    for (const [f] of files)
      if (/jpg|png/.test(f)) {
        const n = f.split('.')[0],
          t = new THREE.Texture(data[f]);
        t.flipY = false;
        t.needsUpdate = true;
        t.anisotropy = aniso;
        if (/^(wood|cloth|mat)/.test(n)) t.wrapS = t.wrapT = THREE.RepeatWrapping;
        if (/^(wood|cloth|mat|lantern)$/.test(n)) t.colorSpace = THREE.SRGBColorSpace;
        this.tex[n] = t;
      }
    this.buildLights();
    this.buildRoom();
    this.buildWindow();
    this.buildPets();
    this.buildTea();
    this.buildLantern();
    this.buildSteam();
    this.buildMoth();
    await this.buildCards();
    this.buildPost();
    this.applyNight(true);
    this.resize();
    this.tableau();
  }
  geo(name) {
    const m = this.idx[name],
      T = { uint16: Uint16Array, int8: Int8Array, uint8: Uint8Array, uint32: Uint32Array },
      a = (d, n) => new THREE.BufferAttribute(new T[d.t](this.bin, d.o, d.n), n, d.norm),
      g = new THREE.BufferGeometry();
    const raw = a(m.pos, 3),
      p = new Float32Array(raw.count * 3);
    for (let i = 0; i < p.length; i++) p[i] = (raw.array[i] / 65535) * m.s + m.lo[i % 3];
    g.setAttribute('position', new THREE.BufferAttribute(p, 3));
    g.setAttribute('normal', a(m.nor, 3));
    g.setIndex(a(m.idx, 1));
    if (m.fx) g.setAttribute('aFx', a(m.fx, 2));
    if (m.uv) {
      const u = a(m.uv, 2),
        q = new Float32Array(u.count * 2);
      for (let i = 0; i < q.length; i++) q[i] = (u.array[i] / 65535) * m.uvs + m.uvlo[i % 2];
      g.setAttribute('uv', new THREE.BufferAttribute(q, 2));
      g.setAttribute('aLm', a(m.lm, 2));
    }
    return g;
  }
  buildLights() {
    const l = (this.lamp = new THREE.SpotLight(LAMP, 1, 0, 0.98, 0.8, 2));
    l.position.set(0, 5.2, -0.35);
    l.target.position.set(0, 0, -0.55);
    l.castShadow = true;
    l.shadow.bias = -0.0006;
    l.shadow.normalBias = 0.012;
    l.shadow.camera.near = 1.5;
    l.shadow.camera.far = 7;
    l.shadow.radius = 5;
    this.scene.add(l, l.target);
    const w = (this.moonL = new THREE.DirectionalLight(0x88aaff, 0.5));
    w.position.set(-1.2, 3.2, -6);
    w.target.position.set(0, 0, 0);
    this.scene.add(w, w.target);
    const p = (this.lanL = new THREE.PointLight(LANT, 0.6, 0, 2));
    p.position.set(2.95, 0.55, -2.45);
    this.scene.add(p);
  }
  // Shared by baked surfaces: three light layers, contact shade under moving things, wet patches.
  baked(mat, spec = 1) {
    mat.onBeforeCompile = (s) => {
      Object.assign(s.uniforms, this.u, { tLight: { value: this.tex.light } });
      s.vertexShader = s.vertexShader
        .replace('#include <common>', '#include <common>\nattribute vec2 aLm;varying vec2 vLm;varying vec3 vWp;')
        .replace('#include <begin_vertex>', '#include <begin_vertex>\nvLm=vec2(aLm.x,aLm.y);vWp=(modelMatrix*vec4(position,1.)).xyz;');
      s.fragmentShader = s.fragmentShader
        .replace(
          '#include <common>',
          `#include <common>\nuniform sampler2D tLight;uniform vec3 uLamp,uSkyL,uLan;uniform vec4 uOcc[6];uniform vec4 uWetSpot[4];varying vec2 vLm;varying vec3 vWp;${NOISE}`,
        )
        .replace(
          '#include <roughnessmap_fragment>',
          `#include <roughnessmap_fragment>
 float wet=0.;if(vWp.y>-.1){for(int i=0;i<4;i++){vec2 d=vWp.xz-uWetSpot[i].xy;float r=length(d)*(1.+.35*(vn2(vWp.xz*7.+float(i)*9.)-.5));wet=max(wet,uWetSpot[i].w*smoothstep(uWetSpot[i].z,uWetSpot[i].z*.55,r));}}
 diffuseColor.rgb*=1.-.45*wet;roughnessFactor=mix(roughnessFactor,.42,wet*.8);`,
        )
        .replace(
          '#include <lights_fragment_maps>',
          `
 vec3 lm=texture2D(tLight,vLm).rgb;lm*=lm;float occ=1.;vec3 wn=inverseTransformDirection(normal,viewMatrix);for(int i=0;i<6;i++){vec3 d=uOcc[i].xyz-vWp;float q=dot(d,d),r=uOcc[i].w;occ*=1.-.92*clamp(max(0.,dot(wn,d)/sqrt(q))*r*r/q,0.,1.);}
 irradiance+=(lm.r*uLamp+lm.g*uSkyL+lm.b*uLan)*occ;
 radiance+=getIBLRadiance(geometryViewDir,geometryNormal,material.roughness)*clamp(lm.r*1.6+lm.g*1.2+.12,0.,1.)*occ*float(${spec});`,
        );
    };
    return mat;
  }
  buildRoom() {
    const t = this.tex,
      S = (o) => new THREE.MeshStandardMaterial(o),
      ns = (k) => new THREE.Vector2(k, k);
    const defs = {
      wood: { map: t.wood, normalMap: t.wood_n, normalScale: ns(0.7), roughness: 0.4 },
      lacquer: { color: 0x241009, map: t.wood, roughness: 0.52 },
      rush: { map: t.mat, normalMap: t.mat_n, normalScale: ns(0.8), roughness: 0.74 },
      cloth: { map: t.cloth, normalMap: t.cloth_n, normalScale: ns(1), roughness: 0.95 },
      plaster: { color: 0x9c9080, roughness: 0.95 },
      celadon: { color: 0xa9c4ae, roughness: 0.12 },
      seed: { color: 0x2c2723, roughness: 0.5 },
      nut: { color: 0xb98a55, roughness: 0.8 },
      floor: { color: 0x2a211b, roughness: 0.5 },
      tea: { color: 0x9a4a12, roughness: 0.03 },
      cord: { color: 0xa98c5c, roughness: 0.9 },
    };
    defs.lacquer.color = 0x6a4636;
    for (const k of Object.keys(this.idx))
      if (k.startsWith('room:')) {
        const n = k.slice(5),
          m = new THREE.Mesh(this.geo(k), this.baked(S(defs[n]), n === 'cloth' ? 0.15 : n === 'rush' ? 0.5 : n === 'lacquer' ? 0.45 : 1));
        m.receiveShadow = true;
        m.castShadow = !/wood|cloth|rush|plaster|floor|lacquer/.test(n);
        this.scene.add(m);
      }
  }
  buildWindow() {
    const g = (this.glassU = {
      tSky: { value: this.tex.lane_sky },
      tWarm: { value: this.tex.lane_warm },
      tBamboo: { value: this.tex.bamboo },
      uT: this.u.uT,
      uRain: { value: 1 },
      uClear: { value: 0 },
      uDawn: { value: 0 },
      uWarm: { value: 1 },
      uWind: { value: 1 },
      uFlash: { value: 0 },
      uSky: { value: new Color() },
      uPlate: { value: new V3(1.8, 0.0, 0.02) },
      uGust: { value: new THREE.Vector4() },
    });
    const m = new THREE.Mesh(
      new THREE.PlaneGeometry(11.9, 5.4),
      new THREE.ShaderMaterial({ uniforms: g, vertexShader: GLASS_V, fragmentShader: GLASS_F }),
    );
    m.position.set(0, 2.85, -5.235);
    this.scene.add(m);
  }
  clay(o) {
    // fired clay that darkens and shines where tea has run over it
    const m = new THREE.MeshStandardMaterial({ color: o.color, roughness: o.rough || 0.56 }),
      u = { uWet: { value: 0 }, uTop: { value: o.top || 1 }, uSpeck: { value: o.speck ?? 1 }, uPatina: { value: 0 } };
    m.userData.u = u;
    m.onBeforeCompile = (s) => {
      Object.assign(s.uniforms, u, this.u);
      s.vertexShader = s.vertexShader
        .replace('#include <common>', '#include <common>\nattribute vec2 aFx;varying vec2 vF;varying vec3 vO;varying vec3 vOn;')
        .replace('#include <begin_vertex>', '#include <begin_vertex>\nvF=aFx;vO=position;vOn=normal;');
      s.fragmentShader = s.fragmentShader
        .replace(
          '#include <common>',
          `#include <common>\nuniform mat3 normalMatrix;uniform float uWet,uTop,uSpeck,uPatina,uT;uniform vec3 uSkyL;varying vec2 vF;varying vec3 vO,vOn;float gWet;${NOISE}
 float bump(vec3 p){return vn3(p*24.)*.34+vn3(p*72.)*.30+vn3(p*130.)*.10;}`,
        )
        .replace(
          '#include <color_fragment>',
          `#include <color_fragment>
 float ang=atan(vO.x,vO.z);float front=mix(uTop*1.25,-.25,clamp(uWet,0.,1.));float run=(vn2(vec2(ang*5.,1.))-.3)*.42+(vn2(vec2(ang*13.,7.))-.5)*.16;gWet=smoothstep(front-.05+run*(1.-uWet),front+.06+run*(1.-uWet),vO.y)*step(.001,uWet);
 float g1=vn3(vO*95.),g2=vn3(vO*170.+9.),big=vn3(vO*4.5);diffuseColor.rgb*=.86+.26*big;
 diffuseColor.rgb*=1.+uSpeck*(.26*smoothstep(.70,.86,g1)-.22*smoothstep(.72,.88,g2));
 diffuseColor.rgb*=mix(1.12,.52,smoothstep(.45,1.,vF.y))*mix(vec3(1.),vec3(1.30,1.32,1.34),smoothstep(.44,.08,vF.y));
 diffuseColor.rgb=mix(diffuseColor.rgb,diffuseColor.rgb*diffuseColor.rgb*.75+diffuseColor.rgb*.34,max(gWet,uPatina*.4));`,
        )
        .replace(
          '#include <roughnessmap_fragment>',
          `#include <roughnessmap_fragment>
 roughnessFactor*=.88+.3*vn3(vO*30.);roughnessFactor=mix(mix(roughnessFactor,.36,uPatina),.085,gWet);`,
        )
        .replace(
          '#include <normal_fragment_maps>',
          `#include <normal_fragment_maps>
 {float e=.004;float amp=mix(.0034,.0008,gWet);vec3 gr=vec3(bump(vO+vec3(e,0,0)),bump(vO+vec3(0,e,0)),bump(vO+vec3(0,0,e)))-bump(vO);
 float rv=vn2(vec2(ang*9.,vO.y*2.2+uT*.16*step(.01,uWet)*step(uWet,.995)));vec3 wv=vec3(cos(ang),0.,-sin(ang))*(vn2(vec2(ang*9.+.08,vO.y*2.2))-vn2(vec2(ang*9.-.08,vO.y*2.2)))*gWet*.9;
 vec3 on=normalize(vOn-(gr-dot(gr,vOn)*vOn)*amp/e-wv*.35);normal=normalize(normalMatrix*on);}`,
        )
        .replace(
          '#include <aomap_fragment>',
          `float ao=vF.x;reflectedLight.indirectDiffuse*=ao;reflectedLight.directDiffuse*=mix(1.,ao,.35);reflectedLight.indirectSpecular*=clamp(ao*1.25-.1,0.,1.);`,
        );
    };
    return m;
  }
  buildPets() {
    this.pets = [];
    const eyeM = new THREE.MeshStandardMaterial({ color: 0x0a0605, roughness: 0.04, metalness: 0 }),
      gold = (this.gold = new THREE.MeshStandardMaterial({ color: 0xd9a441, metalness: 1, roughness: 0.28 }));
    for (const [seat, name, color, top, rough] of [
      [1, 'rabbit', 0xb58f66, 1.19, 0.7],
      [2, 'pig', 0x9d4d34, 0.92, 0.66],
      [3, 'toad', 0x6f4a40, 0.88, 0.64],
    ]) {
      const g = new THREE.Group(),
        body = new THREE.Group(),
        m = this.clay({ color, top, rough, speck: name === 'rabbit' ? 0.8 : 1 }),
        mesh = new THREE.Mesh(this.geo(name), m),
        I = this.idx[name];
      mesh.castShadow = mesh.receiveShadow = true;
      body.add(mesh);
      g.add(body);
      const lids = [];
      for (const s of [-1, 1]) {
        const e = new THREE.Mesh(new THREE.SphereGeometry(I.er, 28, 20), eyeM);
        e.position.set(I.eye[0] * s, I.eye[1], I.eye[2]);
        body.add(e);
        const lg = new THREE.SphereGeometry(I.er * 1.07, 24, 14, 0, Math.PI * 2, 0, Math.PI * 0.5);
        const n = lg.attributes.position.count;
        lg.setAttribute(
          'aFx',
          new THREE.BufferAttribute(
            new Float32Array(n * 2).map((_, i) => (i % 2 ? 0.4 : 0.8)),
            2,
          ),
        );
        const lid = new THREE.Mesh(lg, m);
        lid.position.copy(e.position);
        lid.rotation.y = s * 0.35;
        body.add(lid);
        lids.push(lid);
      }
      if (name === 'toad') {
        const sh = new THREE.Shape().absarc(0, 0, 0.125, 0, Math.PI * 2);
        const h = new THREE.Path();
        h.moveTo(-0.034, -0.034);
        h.lineTo(-0.034, 0.034);
        h.lineTo(0.034, 0.034);
        h.lineTo(0.034, -0.034);
        h.closePath();
        sh.holes.push(h);
        const c = new THREE.Mesh(
          new THREE.ExtrudeGeometry(sh, {
            depth: 0.012,
            bevelEnabled: true,
            bevelThickness: 0.005,
            bevelSize: 0.006,
            bevelSegments: 2,
            curveSegments: 40,
          }),
          gold,
        );
        c.position.set(0, 0.468, 0.585);
        c.rotation.set(-1.02, 0, 0.35);
        c.scale.setScalar(1.15);
        body.add(c);
      }
      g.scale.setScalar(PET);
      this.scene.add(g);
      this.pets[seat] = {
        seat,
        name,
        g,
        body,
        m,
        lids,
        u: m.userData.u,
        blink: 1 + hash(seat) * 3,
        yaw: 0,
        yawTo: 0,
        hop: null,
        mood: 0,
        wet: 0,
        top,
      };
    }
  }
  buildTea() {
    const pot = (this.pot = new THREE.Group());
    const pm = this.clay({ color: 0x5a2f2a, top: 0.8, rough: 0.5 }),
      mesh = new THREE.Mesh(this.geo('teapot'), pm);
    mesh.castShadow = mesh.receiveShadow = true;
    mesh.rotation.y = Math.PI;
    pot.add(mesh);
    pot.scale.setScalar(0.66);
    this.scene.add(pot);
    pm.userData.u.uPatina.value = 0.55;
    // fair cup: thin glass wall, amber tea, etched lines at 40, 80 and 120
    const cup = (this.cup = new THREE.Group());
    this.scene.add(cup);
    // round belly, drawn-in neck, flared lip pinched into a spout, looped handle
    const wall = (y) => 0.142 + 0.072 * Math.exp(-(((y - 0.18) / 0.15) ** 2)) + 0.052 * ss(0.38, 0.6, y),
      P = [
        [0, 0.01],
        [0.1, 0.01],
        [0.15, 0.016],
      ];
    for (let i = 1; i <= 26; i++) {
      const y = 0.016 + (0.584 * i) / 26;
      P.push([wall(y), y]);
    }
    P.push([0.196, 0.606], [0.186, 0.6]);
    for (let i = 25; i >= 2; i--) {
      const y = 0.016 + (0.584 * i) / 26;
      P.push([wall(y) - 0.011, y + 0.004]);
    }
    P.push([0.1, 0.042], [0, 0.04]);
    const gg = new THREE.LatheGeometry(
      P.map(([x, y]) => new THREE.Vector2(x, y)),
      64,
    );
    {
      const a = gg.attributes.position;
      for (let i = 0; i < a.count; i++) {
        const y = a.getY(i),
          x = a.getX(i),
          z = a.getZ(i);
        if (y > 0.46) {
          const an = Math.atan2(z, x),
            k = Math.exp(-((an / 0.36) ** 2)) * ss(0.46, 0.6, y);
          a.setX(i, x + k * 0.075);
          a.setY(i, y + k * 0.02);
          a.setZ(i, z * (1 - k * 0.25));
        }
      }
      gg.computeVertexNormals();
    }
    const hc = new THREE.CatmullRomCurve3(
        [
          [-0.15, 0.475],
          [-0.235, 0.505],
          [-0.33, 0.455],
          [-0.345, 0.335],
          [-0.29, 0.215],
          [-0.205, 0.165],
        ].map(([x, y]) => new V3(x, y, 0)),
      ),
      hg = new THREE.TubeGeometry(hc, 40, 0.025, 14);
    const glass = new THREE.ShaderMaterial({
      transparent: true,
      depthWrite: false,
      side: THREE.DoubleSide,
      uniforms: { uThick: { value: 0 }, uLampP: { value: this.lamp.position }, ...this.u },
      vertexShader: `varying vec3 vN,vW;void main(){vec4 w=modelMatrix*vec4(position,1.);vW=w.xyz;vN=normalize(mat3(modelMatrix)*normal);gl_Position=projectionMatrix*viewMatrix*w;}`,
      fragmentShader: `varying vec3 vN,vW;uniform vec3 uLampP,uSkyL,uLamp,uLan;uniform float uThick;void main(){vec3 V=normalize(cameraPosition-vW),n=normalize(vN);if(dot(n,V)<0.)n=-n;float f=.04+.96*pow(1.-max(dot(n,V),0.),4.);vec3 R=reflect(-V,n),L=normalize(uLampP-vW);float sp=pow(max(dot(R,L),0.),420.)*9.+pow(max(dot(R,L),0.),30.)*.12;
 float win=smoothstep(.55,.62,-R.z)*smoothstep(-.05,.1,R.y)*smoothstep(.75,.5,R.y)*step(.06,abs(fract(R.x*2.6)-.5));vec3 lp=normalize(vec3(2.95,.6,-2.5)-vW);float ln=smoothstep(.93,.985,dot(R,lp));vec3 c=vec3(1.,.78,.52)*sp+uSkyL*win*.55+vec3(1.,.55,.2)*ln*.8;float rim=pow(1.-abs(dot(n,V)),mix(2.5,1.1,uThick));c=c*(f+.10)*1.4+vec3(.75,.70,.60)*rim*.16;float a=clamp(rim*.42+.035+.13*uThick+sp*.5,0.,.95);gl_FragColor=vec4(c+vec3(.05,.045,.035)*a,a);}`,
      blending: THREE.CustomBlending,
      blendSrc: THREE.OneFactor,
      blendDst: THREE.OneMinusSrcAlphaFactor,
    });
    const gm = new THREE.Mesh(gg, glass),
      solid = glass.clone(),
      hm = new THREE.Mesh(hg, solid);
    solid.uniforms = { ...glass.uniforms, uThick: { value: 1 } };
    gm.renderOrder = 5;
    hm.renderOrder = 4;
    cup.add(gm, hm);
    const tea = (this.tea = new THREE.ShaderMaterial({
      transparent: true,
      depthWrite: true,
      uniforms: { uH: { value: 0.0 }, uSlosh: { value: 0 }, uRip: { value: 0 }, ...this.u },
      vertexShader: `uniform float uH,uSlosh,uT;varying vec3 vN,vW,vL;varying float vTop,vR;void main(){vec3 p=position;vTop=step(.5,normal.y)*step(.9,position.y);float h=uH;float yy=.046+p.y*h;float r=.128+.072*exp(-pow((yy-.18)/.15,2.))+.052*smoothstep(.38,.60,yy);p.xz*=r*(p.y<.01?.86:1.);p.y=yy+(vTop>.5||position.y>.95?(p.x*sin(uT*9.)+p.z*cos(uT*7.3))*uSlosh*.35:0.);vR=r;vL=p;vec4 w=modelMatrix*vec4(p,1.);vW=w.xyz;vN=normalize(mat3(modelMatrix)*normal);gl_Position=projectionMatrix*viewMatrix*w;}`,
      fragmentShader: `uniform float uH,uT,uRip;uniform vec3 uSkyL;varying vec3 vN,vW,vL;varying float vTop,vR;void main(){vec3 V=normalize(cameraPosition-vW),n=normalize(vN);float r=length(vL.xz)/vR;if(vTop>.5){float w=sin(r*42.-uT*22.)*uRip*(1.-r)*.35;n=normalize(vec3(vL.x/vR*(smoothstep(.8,1.,r)*-.5+w),1.,vL.z/vR*(smoothstep(.8,1.,r)*-.5+w)));}
 float path=vTop>.5?min(uH/max(V.y,.25),.42):.34*max(dot(n,V),.12);vec3 c=exp(-vec3(1.1,4.6,15.)*path*1.35);c*=vec3(1.,.82,.55)*(vTop>.5?.80:.62+.35*smoothstep(-.2,1.,n.z));if(vTop<.5)c*=.75+.45*smoothstep(0.,1.,(vL.y-.05)/max(uH,.01));
 vec3 R=reflect(-V,n);float f=.03+.97*pow(1.-max(dot(n,V),0.),5.);float win=smoothstep(.45,.55,-R.z)*smoothstep(0.,.1,R.y)*smoothstep(.8,.55,R.y);c=mix(c,vec3(.10,.045,.02)+uSkyL*vec3(.30,.26,.20)*win,f*.55*vTop)+(1.-vTop)*uSkyL*win*f*.7+vec3(1.,.72,.45)*pow(max(dot(R,normalize(vec3(-.2,5.2,1.)-vW)),0.),500.)*5.;c+=smoothstep(.93,1.,r)*vTop*vec3(.35,.17,.05);gl_FragColor=vec4(c,.97);}`,
    }));
    const tg = new THREE.CylinderGeometry(1, 1, 1, 56, 20);
    tg.translate(0, 0.5, 0);
    this.teaMesh = new THREE.Mesh(tg, tea);
    this.teaMesh.renderOrder = 3;
    this.teaMesh.visible = false;
    cup.add(this.teaMesh);
    // The 80 line is a painted red ring.
    const ring = (p, r, half, mat) => {
      const y = 0.046 + this.level(p),
        n = half ? 24 : 64,
        g = new THREE.CylinderGeometry(
          wall(y + r) + 0.0022,
          wall(y - r) + 0.0022,
          r * 2,
          n,
          1,
          true,
          half ? -half : 0,
          half ? half * 2 : Math.PI * 2,
        ),
        m = new THREE.Mesh(g, mat);
      m.position.y = y;
      m.renderOrder = 6;
      cup.add(m);
    };
    const red = new THREE.MeshStandardMaterial({
      color: 0xc02a1a,
      roughness: 0.3,
      side: THREE.DoubleSide,
      emissive: 0x7a1408,
      emissiveIntensity: 0.55,
    });
    ring(80, 0.0075, 0, red);
    // pouring stream
    const n = 18,
      sg = new THREE.BufferGeometry(),
      sp = new Float32Array((n + 1) * 8 * 3),
      si = [];
    for (let i = 0; i < n; i++)
      for (let j = 0; j < 8; j++) {
        const a = i * 8 + j,
          b = i * 8 + ((j + 1) % 8);
        si.push(a, b, a + 8, b, b + 8, a + 8);
      }
    sg.setAttribute('position', new THREE.BufferAttribute(sp, 3));
    sg.setIndex(si);
    sg.setAttribute('normal', new THREE.BufferAttribute(new Float32Array(sp.length), 3));
    this.stream = new THREE.Mesh(
      sg,
      new THREE.MeshStandardMaterial({
        color: 0xd87a24,
        roughness: 0.05,
        emissive: 0xb04e0c,
        emissiveIntensity: 0.9,
        transparent: true,
        opacity: 0.82,
      }),
    );
    this.stream.visible = false;
    this.stream.frustumCulled = false;
    this.stream.castShadow = true;
    this.scene.add(this.stream);
    this.points = 0;
    this.shown = 0;
    this.pour = null;
    this.drops = new THREE.InstancedMesh(new THREE.SphereGeometry(0.013, 8, 6), this.stream.material, 22);
    this.drops.frustumCulled = false;
    this.scene.add(this.drops);
    this.dropS = Array.from({ length: 22 }, (_, i) => ({ t: 9, i, p: new V3(), v: new V3() }));
  }
  // The visible surface stays clearly under the red line until the 80th point, then jumps to it.
  level(p) {
    return p <= 0 ? 0 : p < 75 ? 0.02 + (p / 75) * 0.165 : p < 80 ? lerp(0.185, 0.374, (p - 75) / 5) : lerp(0.374, 0.5, Math.min(1, (p - 80) / 120));
  }
  buildLantern() {
    const g = (this.lantern = new THREE.Group()),
      prof = [
        [0.16, 0],
        [0.205, 0.05],
        [0.33, 0.14],
        [0.38, 0.3],
        [0.385, 0.52],
        [0.36, 0.72],
        [0.28, 0.88],
        [0.19, 0.95],
      ],
      c = new THREE.CatmullRomCurve3(prof.map((p) => new V3(p[0], p[1], 0))).getPoints(88);
    const lg = new THREE.LatheGeometry(
      c.map((p, i) => new THREE.Vector2(p.x - (i % 4 === 0 ? 0 : 0.007), p.y)),
      64,
    );
    this.lanM = new THREE.MeshStandardMaterial({
      color: 0x3a2c1c,
      roughness: 0.8,
      emissiveMap: this.tex.lantern,
      emissive: 0xffffff,
      emissiveIntensity: 2.6,
    });
    g.add(new THREE.Mesh(lg, this.lanM));
    const dk = new THREE.MeshStandardMaterial({ color: 0x1c0d08, roughness: 0.35 });
    for (const [y, r, h] of [
      [-0.012, 0.19, 0.05],
      [0.965, 0.205, 0.05],
    ]) {
      const m = new THREE.Mesh(new THREE.CylinderGeometry(r, r, h, 40), dk);
      m.position.y = y;
      g.add(m);
    }
    const hd = new THREE.Mesh(new THREE.TorusGeometry(0.17, 0.01, 8, 32, Math.PI), dk);
    hd.position.y = 0.985;
    g.add(hd);
    g.position.set(2.95, 0.062, -2.55);
    g.rotation.y = -0.5 - Math.PI / 2 + 0.1;
    this.scene.add(g);
  }
  buildSteam() {
    const mk = (x, y, z, w, h, a) => {
      const m = new THREE.Mesh(
        new THREE.PlaneGeometry(w, h).translate(0, h / 2, 0),
        new THREE.ShaderMaterial({
          transparent: true,
          depthWrite: false,
          blending: THREE.AdditiveBlending,
          uniforms: { uT: this.u.uT, uA: { value: a }, uS: { value: x * 7.1 + z }, uLampK: { value: 1 } },
          vertexShader: `varying vec2 v;void main(){v=uv;vec4 c=modelMatrix*vec4(0.,position.y,0.,1.);vec3 r=normalize(vec3(viewMatrix[0][0],0.,viewMatrix[2][0]));gl_Position=projectionMatrix*viewMatrix*vec4(c.xyz+r*position.x,1.);}`,
          fragmentShader: `varying vec2 v;uniform float uT,uA,uS;${NOISE} void main(){vec2 p=v-vec2(.5,0.);p.x+=(vn2(vec2(p.y*2.3-uT*.42,uS))-.5)*.62*p.y;float w=mix(.05,.30,p.y);float n=fbm(vec2(p.x*5.5+uS,p.y*3.2-uT*.62))*fbm(vec2(p.x*11.-uS,p.y*5.-uT*.95));float a=exp(-p.x*p.x/(w*w))*smoothstep(0.,.10,p.y)*smoothstep(1.,.25,p.y)*smoothstep(.10,.42,n);gl_FragColor=vec4(vec3(1.,.84,.66)*a*uA,1.);}`,
        }),
      );
      m.position.set(x, y, z);
      m.renderOrder = 8;
      this.scene.add(m);
      return m;
    };
    this.steam = [mk(-2.95, 0.24, -1.35, 0.8, 1.15, 0.12), mk(2.78, 0.24, -1.25, 0.8, 1.15, 0.11), mk(-0.86, 0.28, -2.42, 0.8, 1.2, 0.1)];
    this.potSteam = mk(1.7, 0.4, -2, 0.55, 0.9, 0.13);
    this.cupSteam = mk(1.3, 0.5, -2, 0.75, 1.2, 0);
    this.petSteam = mk(0, 0, 0, 1.6, 1.5, 0);
  }
  buildMoth() {
    const g = new THREE.Group(),
      m = new THREE.MeshStandardMaterial({ color: 0xd8c6a2, roughness: 0.9, side: THREE.DoubleSide }),
      s = new THREE.Shape();
    s.moveTo(0, 0.012);
    s.bezierCurveTo(0.03, 0.045, 0.07, 0.045, 0.066, 0.012);
    s.bezierCurveTo(0.06, -0.01, 0.05, -0.012, 0.045, -0.014);
    s.bezierCurveTo(0.045, -0.045, 0.012, -0.045, 0, -0.016);
    const w = new THREE.ShapeGeometry(s, 6);
    w.rotateX(-Math.PI / 2);
    const a = new THREE.Mesh(w, m),
      b = new THREE.Mesh(w, m);
    b.scale.x = -1;
    a.castShadow = b.castShadow = true;
    const bd = new THREE.Mesh(new THREE.SphereGeometry(0.009, 8, 6), m);
    bd.scale.z = 3;
    g.add(a, b, bd);
    this.moth = { g, a, b, v: new V3() };
    this.scene.add(g);
  }

  async buildCards() {
    const cv = await paintDeck(Math.min(this.renderer.capabilities.maxTextureSize, this.opts.small ? 2560 : 4090), this.opts.four),
      t = (this.atlas = new THREE.CanvasTexture(cv));
    t.colorSpace = THREE.SRGBColorSpace;
    t.anisotropy = Math.min(8, this.renderer.capabilities.getMaxAnisotropy());
    t.generateMipmaps = true;
    const r = 0.03,
      w = CW / 2,
      h = CH / 2,
      ca = 5;
    const L = Array.from({ length: ca + 1 }, (_, i) => {
      const a = ((i / ca) * Math.PI) / 2;
      return [-w + r - r * Math.cos(a), h - r + r * Math.sin(a)];
    });
    for (let i = 1; i < 8; i++) L.push([-w + r + ((CW - 2 * r) * i) / 8, h]);
    const cols = [
      ...L,
      ...L.slice(0, ca + 1)
        .reverse()
        .map(([x, y]) => [-x, y]),
    ];
    const p = [],
      n = [],
      uv = [],
      ix = [];
    for (const s of [1, -1]) {
      const b = p.length / 3;
      for (const [x, y] of cols)
        for (const q of [-1, 1]) {
          p.push(x, y * q, (s * TH) / 2);
          n.push(0, 0, s);
          uv.push(x / CW + 0.5, (y * q) / CH + 0.5);
        }
      for (let i = 0; i < cols.length - 1; i++) {
        const a = b + i * 2;
        s > 0 ? ix.push(a, a + 2, a + 1, a + 1, a + 2, a + 3) : ix.push(a, a + 1, a + 2, a + 1, a + 3, a + 2);
      }
    }
    const ring = [
      ...cols.map(([x, y]) => [x, y]),
      ...cols
        .slice()
        .reverse()
        .map(([x, y]) => [x, -y]),
    ];
    for (let i = 0; i < ring.length; i++) {
      const a = ring[i],
        c = ring[(i + 1) % ring.length],
        d = Math.hypot(c[0] - a[0], c[1] - a[1]) || 1,
        b = p.length / 3;
      for (const [q, z] of [
        [a, 1],
        [c, 1],
        [a, -1],
        [c, -1],
      ]) {
        p.push(q[0], q[1], (z * TH) / 2);
        n.push(-(c[1] - a[1]) / d, (c[0] - a[0]) / d, 0);
        uv.push(0.5, 0.5);
      }
      ix.push(b, b + 1, b + 2, b + 1, b + 3, b + 2);
    }
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.Float32BufferAttribute(p, 3));
    g.setAttribute('normal', new THREE.Float32BufferAttribute(n, 3));
    g.setAttribute('uv', new THREE.Float32BufferAttribute(uv, 2));
    g.setIndex(ix);
    const N = 108;
    this.aCell = new THREE.InstancedBufferAttribute(new Float32Array(N), 1);
    this.aA = new THREE.InstancedBufferAttribute(new Float32Array(N * 4), 4);
    this.aB = new THREE.InstancedBufferAttribute(new Float32Array(N * 4), 4);
    for (const a of [this.aCell, this.aA, this.aB]) a.setUsage(THREE.DynamicDrawUsage);
    g.setAttribute('aCell', this.aCell);
    g.setAttribute('aA', this.aA);
    g.setAttribute('aB', this.aB);
    const m = new THREE.MeshStandardMaterial({ map: t, roughness: 0.55, side: THREE.DoubleSide });
    m.onBeforeCompile = (s) => {
      Object.assign(s.uniforms, this.u);
      s.vertexShader = s.vertexShader
        .replace(
          '#include <common>',
          '#include <common>\nattribute float aCell;attribute vec4 aA,aB;varying vec4 vA,vB;varying vec2 vC;varying float vK,vCell;varying vec3 vWp;',
        )
        .replace('#include <uv_vertex>', '#include <uv_vertex>\nvC=uv;vA=aA;vB=aB;vCell=aCell;vK=normal.z;')
        .replace(
          '#include <begin_vertex>',
          `#include <begin_vertex>\ntransformed.z+=aA.w*(position.x*position.x*3.2+position.y*position.y*.5);vWp=(modelMatrix*instanceMatrix*vec4(transformed,1.)).xyz;`,
        );
      s.fragmentShader = s.fragmentShader
        .replace(
          '#include <common>',
          `#include <common>\nvarying vec4 vA,vB;varying vec2 vC;varying float vK,vCell;varying vec3 vWp;uniform vec3 uLamp,uSkyL,uHandL;uniform vec4 uOcc[6];`,
        )
        .replace(
          '#include <map_fragment>',
          `float cell=vK>.5?vCell:54.;vec2 q=vC;if(vK<-.5)q.x=1.-q.x;q=mix(vec2(.004),vec2(.996),q);float cx=mod(cell+.5,${COLS}.)-.5,cy=floor((cell+.5)/${COLS}.);vec2 au=vec2((floor(cx+.5)+q.x)/${COLS}.,1.-(cy+1.-q.y)/${ROWS}.);vec4 tx=textureGrad(map,au,dFdx(vC)/vec2(${COLS}.,${ROWS}.),dFdy(vC)/vec2(${COLS}.,${ROWS}.));if(abs(vK)<.5)tx=vec4(.80,.76,.68,1.);diffuseColor*=tx;vec3 pure=diffuseColor.rgb;`,
        )
        .replace('#include <aomap_fragment>', 'reflectedLight.directSpecular*=.22;reflectedLight.indirectSpecular*=.5;')
        .replace(
          '#include <opaque_fragment>',
          `
 float oc=1.;vec3 wn=vec3(0.,1.,0.);for(int i=0;i<6;i++){vec3 d=uOcc[i].xyz-vWp;float qq=dot(d,d),r=uOcc[i].w;oc*=1.-.9*clamp(max(0.,d.y/sqrt(qq))*r*r/qq,0.,1.);}if(abs(vK)<.5)outgoingLight=vec3(.80,.72,.58)*(uLamp*1.5+uSkyL*.12)*(.62+.38*fract(vCell*.37+floor(vWp.y*238.)*.618));outgoingLight*=mix(oc,1.,vA.x);outgoingLight=max(outgoingLight,pure*uHandL*.34*vB.z);
 // cards in hand: even reading light, shade from the neighbour lying on top, a little sheen
 float nb=vB.x>0.?1.-smoothstep(vB.x-.085,vB.x-.002,vC.x):1.;float gr=.80+.20*smoothstep(.05,.95,vC.y);vec3 hl=pure*uHandL*gr*mix(.70,1.,nb);if(abs(vK)<.5)hl=vec3(.30,.27,.22);
 outgoingLight=mix(outgoingLight,hl,vA.x);outgoingLight*=mix(1.,.36,vA.y);
 vec2 ed=(.5-abs(vC-.5))*vec2(${CW.toFixed(3)},${CH.toFixed(3)});float ew=mix(.020,.010,vA.x),eg=1.-smoothstep(ew,ew*1.45,min(ed.x,ed.y));outgoingLight=mix(outgoingLight,vec3(1.5,.92,.28),eg*vA.z*step(.5,vK));outgoingLight=mix(outgoingLight,vec3(.05,.13,.42),vB.y*step(.5,vK)*smoothstep(.962,.968,vC.y));
#include <opaque_fragment>`,
        );
    };
    const im = (this.cardMesh = new THREE.InstancedMesh(g, m, N));
    im.castShadow = im.receiveShadow = true;
    im.frustumCulled = false;
    im.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
    this.scene.add(im);
    this.cards = Array.from({ length: N }, (_, i) => ({
      i,
      code: 'back',
      space: 'world',
      where: 'deck',
      p: new V3(),
      q: new Q4(),
      s: 1,
      tp: new V3(),
      tq: new Q4(),
      ts: 1,
      hand: 0,
      dim: 0,
      tdim: 0,
      glow: 0,
      tglow: 0,
      flush: 0,
      bend: 0,
      shade: -1,
      fly: null,
    }));
    this.resetDeck(true);
  }
  async repaint() {
    const cv = await paintDeck(this.atlas.image.width, this.opts.four);
    this.atlas.image = cv;
    this.atlas.needsUpdate = true;
  }

  // ---- layout ----
  get k() {
    return clamp((this.aspect - 0.55) / 0.95);
  }
  petPos(s) {
    const k = this.k;
    return s === 2
      ? [0, -2.05 + 0.05 * (1 - k), 0]
      : [(s === 1 ? 1 : -1) * lerp(1.42, 2.3, k), lerp(-1.02, -0.78, k), (s === 1 ? -1 : 1) * lerp(0.8, 1.02, k)];
  }
  anchor(s) {
    const k = this.k;
    return s === 0
      ? [0, lerp(0.42, 0.24, k)]
      : s === 2
        ? [0, lerp(-0.92, -0.98, k)]
        : [(s === 1 ? 1 : -1) * lerp(0.7, 1.02, k), lerp(-0.22, -0.4, k)];
  }
  deckPose(i, c) {
    c.tp.set(-0.02 + hash(i) * 0.005, 0.06 + i * TH, -0.62 + hash(i + 50) * 0.005);
    c.tq.copy(FLAT_DOWN).premultiply(eul(0, (hash(i + 9) - 0.5) * 0.012, 0));
    c.ts = 1;
  }
  resetDeck(now) {
    this.order = this.cards.slice();
    this.deckN = 108;
    this.piles = [0, 0, 0, 0];
    this.sel = new Set();
    for (const c of this.cards) {
      const hidden = c.where === 'gone';
      c.where = 'deck';
      c.code = 'back';
      c.tdim = c.tglow = 0;
      c.shade = -1;
      c.space = 'world';
      this.deckPose(c.i, c);
      if (now) {
        c.fly = null;
        c.p.copy(c.tp);
        c.q.copy(c.tq);
        c.s = 1;
        c.hand = 0;
      } else this.fly(c, { dur: 0.5 + 0.2 * hash(c.i), delay: hash(c.i + 3) * 0.35, arc: 0.3, spin: 0 });
    }
  }
  // A hand in progress, so the title shows the game being played.
  tableau() {
    this.resetDeck(true);
    const lay = (n, f) => {
        for (let i = 0; i < n; i++) f(this.cards[--this.deckN], i, n);
      },
      snap = (c) => {
        c.p.copy(c.tp);
        c.q.copy(c.tq);
        c.s = c.ts;
      };
    for (const s of [1, 2, 3])
      lay(11, (c) => {
        c.where = 'hand' + s;
      });
    this.layoutFans();
    [
      [3, 'S9'],
      [3, 'S9'],
      [2, 'SK'],
      [2, 'SK'],
      [1, 'S5'],
      [1, 'S7'],
    ].forEach(([s, code], j) =>
      lay(1, (c) => {
        const q = this.playSpots(s, 2)[j % 2];
        c.where = 'tab';
        c.code = code;
        c.tp.set(q.x, q.y, q.z);
        c.tq.copy(eul(0, q.r, 0)).multiply(FLAT_UP);
      }),
    );
    for (const s of [1, 2, 3])
      lay(s === 2 ? 20 : 8, (c, i) => {
        const [x, z] = this.pileSpot(s);
        c.where = 'tab';
        c.tp.set(x + (hash(i + s) - 0.5) * 0.05, 0.052 + i * TH * 1.05, z + (hash(i * 3 + s) - 0.5) * 0.05);
        c.tq.copy(eul(0, (hash(i * 7 + s) - 0.5) * 0.5, 0)).multiply(FLAT_DOWN);
        c.ts = 0.8;
      });
    lay(this.deckN, (c, i) => {
      c.where = 'tab';
      c.tp.set(0.9 + hash(i) * 0.01, 0.052 + i * TH, 0.75 + hash(i + 4) * 0.01);
      c.tq.copy(eul(0, 0.3, 0)).multiply(FLAT_DOWN);
    });
    this.cards.forEach(snap);
    this.points = this.shown = 45;
  }
  fly(c, o) {
    // start from wherever it is now
    if (c.space === 'hand') {
      this.handWorld(c, c.p, c.q);
    }
    c.space = 'world';
    c.fly = {
      p: c.p.clone(),
      q: c.q.clone(),
      s: c.s,
      h: c.hand,
      t: -(o.delay || 0) / this.speed,
      dur: (o.dur || 0.4) / this.speed,
      arc: o.arc ?? 0.35,
      toHand: !!o.toHand,
      snd: o.snd,
      done: o.done,
      bend: o.bend ?? 0.5,
      ease: o.ease,
    };
  }
  seatCards(s) {
    return this.cards.filter((c) => c.where === 'hand' + s);
  }
  // Deal the top card of the deck to a seat.
  give(s, code) {
    const c = this.cards[--this.deckN];
    c.where = 'hand' + s;
    c.code = s === 0 ? code : 'back';
    c.real = code;
    c.born = this.t;
    this.fly(c, { dur: 0.34, arc: 0.28, toHand: s === 0, snd: s === 0 ? 'deal' : 'dealfar' });
    return c;
  }
  kittyTo(s, codes) {
    for (const code of codes) {
      const c = this.give(s, code);
      if (s === 0) c.fresh = 1;
    }
  }
  fanPose(s, i, n, c) {
    const [px, pz, yaw] = this.petPos(s),
      sp = Math.min(0.052, 0.85 / Math.max(n, 1)),
      a = (i - (n - 1) / 2) * sp,
      f = s === 2 ? 0 : yaw * 0.62,
      d = 0.56 * PET + 0.02;
    const base = new V3(px, 0.098, pz).add(tmpV.set(Math.sin(yaw) * d, 0, Math.cos(yaw) * d));
    const h = (CH * FAN) / 2;
    c.tq
      .copy(eul(0, f + Math.PI, 0))
      .multiply(eul(0.42, 0, 0))
      .multiply(eul(0, 0, a * 1.05));
    const up = new V3(Math.sin(a * 1.05) * -0.42, h - 0.012 + 0.3 * (Math.cos(a * 1.05) - 1), i * 0.003).applyQuaternion(
      eul(0, f + Math.PI, 0).multiply(eul(0.42, 0, 0)),
    );
    c.tp.copy(base).add(up);
    c.ts = FAN;
  }
  layoutFans() {
    for (const s of [1, 2, 3]) {
      const h = this.seatCards(s).sort((a, b) => a.i - b.i);
      h.forEach((c, i) => this.fanPose(s, i, h.length, c));
    }
  }
  handMetrics(n, ng = 0) {
    const D = 2.35,
      hh = Math.tan((this.cam.fov * Math.PI) / 360) * D,
      hw = hh * this.aspect,
      two = this.aspect < 0.95 && n > 11;
    let w, rows, sp;
    const wide = Math.min(hw * 2 * 0.945, hh * 2 * 1.68);
    if (two) {
      w = Math.min(hw * 2 * 0.222, (hh * 2 * 0.19) / RATIO);
      rows = 2;
      const per = Math.ceil(n / 2);
      sp = Math.min(w * 0.62, (hw * 2 * 0.97 - w) / Math.max(per - 1 + 0.6, 1));
    } else {
      const h = Math.min(hh * 2 * (this.aspect < 0.95 ? 0.22 : 0.315), wide * 0.28);
      w = h / RATIO;
      rows = 1;
      sp = Math.min(w * 0.56, (wide - w) / Math.max(n - 1 + ng * 0.42, 1));
    }
    return { D, hh, hw, w, h: w * RATIO, rows, sp, s: w / CW };
  }
  // Order is an array of card objects for seat 0; gaps marks indices that start a new suit.
  layoutHand(order) {
    if (order) {
      this.hand = order;
    }
    const H = this.hand || [],
      n = H.length;
    if (!n) return;
    const gaps = (this.gaps = new Set());
    H.forEach((c, i) => {
      if (i && c.grp !== H[i - 1].grp) gaps.add(i);
    });
    const m = (this.hm = this.handMetrics(n, this.gaps?.size || 0)),
      per =
        m.rows > 1
          ? [...gaps].filter((i) => Math.abs(i - n / 2) <= 3).sort((a, b) => Math.abs(a - n / 2) - Math.abs(b - n / 2))[0] || Math.ceil(n / 2)
          : n;
    for (let r = 0; r < m.rows; r++) {
      const row = r ? H.slice(per) : H.slice(0, per),
        b = r * per,
        ng = row.filter((_, i) => i && this.gaps.has(b + i)).length,
        gp = m.sp * 0.42,
        sp = Math.min(m.w * 0.6, m.rows > 1 ? (m.hw * 2 * 0.925 - m.w - ng * gp) / Math.max(row.length - 1, 1) : m.sp),
        W = (row.length - 1) * sp + ng * gp;
      let x = -W / 2;
      row.forEach((c, i) => {
        if (i && this.gaps.has(b + i)) x += gp;
        const nx = i + 1 < row.length ? sp + (this.gaps.has(b + i + 1) ? gp : 0) : 9,
          up = c.sel ? 0.2 : c.hover ? 0.075 : 0,
          bow = m.rows > 1 ? 0.012 : 0.035,
          t = x / m.hw;
        const y0 = m.rows > 1 ? -m.hh + m.h * (r ? 0.31 : 0.97) + (this.safeB || 0) : -m.hh + m.h * 0.32 + (this.safeB || 0);
        c.lx = x;
        c.ly = y0 - bow * t * t + m.h * up + 0;
        c.lz = -m.D + (r * per + i) * 0.0052 * m.s + (r ? 0.05 : 0);
        c.lr = -t * bow * 1.7;
        c.ls = m.s;
        c.shade = nx > m.w ? -1 : nx / m.w;
        x += sp;
        c.next = row[i + 1];
      });
    }
  }
  handWorld(c, p, q) {
    p.set(c.cx, c.cy, c.cz).applyMatrix4(this.cam.matrixWorld);
    q.copy(this.cam.quaternion).multiply(tmpQ.setFromEuler(new E3(-0.1, 0, c.cr)));
  }
  pick(nx, ny) {
    // topmost hand card under a point in clip space
    const H = this.hand || [],
      m = this.hm;
    if (!m) return null;
    for (let i = H.length - 1; i >= 0; i--) {
      const c = H[i];
      if (c.space !== 'hand') continue;
      const k = c.cz / -m.D,
        x = nx * m.hw * k - c.cx,
        y = ny * m.hh * k - c.cy,
        a = -c.cr,
        X = x * Math.cos(a) - y * Math.sin(a),
        Y = x * Math.sin(a) + y * Math.cos(a);
      if (Math.abs(X) < m.w / 2 && Y < m.h / 2 && Y > -m.h / 2 - (c.sel ? m.h * 0.3 : 0)) return c;
    }
    return null;
  }
  playSpots(s, n) {
    const [ax, az] = this.anchor(s),
      max = s % 2 ? lerp(0.62, 0.92, this.k) : lerp(1.7, 2.3, this.k),
      sp = n > 1 ? Math.min(0.225, (max - CW * 1.25) / (n - 1)) : 0,
      tilt = (hash(this.t * 3.3 + s) - 0.5) * 0.09;
    return Array.from({ length: n }, (_, i) => ({
      x: ax + (i - (n - 1) / 2) * sp * 1,
      z: az + (i - (n - 1) / 2) * -tilt * sp,
      y: 0.06 + i * TH * 1.7 + (s === 0 ? 0.002 : 0),
      r: tilt + (hash(i + s * 7 + this.t) - 0.5) * 0.035,
    }));
  }
  // Move these cards from a seat to the middle. Resolves when the last one lands.
  play(s, codes, how = 'play') {
    const pool = this.seatCards(s),
      out = [];
    for (const code of codes) {
      let i = pool.findIndex((c) => c.real === code && c.sel);
      if (i < 0) i = pool.findIndex((c) => c.real === code);
      const c = pool.splice(i, 1)[0];
      c.code = code;
      c.where = how;
      c.owner = s;
      c.sel = c.hover = false;
      c.fresh = 0;
      c.tdim = c.tglow = 0;
      c.shade = -1;
      out.push(c);
    }
    if (s === 0 && this.hand) this.hand = this.hand.filter((c) => c.where === 'hand0');
    const spots = this.playSpots(s, out.length),
      P = this.pets[s];
    if (P) this.hop(P, codes.length > 1 ? 1.25 : 1);
    return new Promise((res) =>
      out.forEach((c, i) => {
        const q = spots[i];
        c.tp.set(q.x, q.y + (this.stackY || 0), q.z);
        c.tq.copy(eul(0, q.r, 0)).multiply(FLAT_UP);
        c.ts = how === 'play' ? lerp(1.36, 1.26, this.k) : 1;
        this.fly(c, {
          dur: 0.42,
          delay: (P ? 0.13 : 0) + i * 0.045,
          arc: P ? 0.5 : 0.22,
          snd: i === out.length - 1 ? 'slap' : 'slapsoft',
          bend: 0.9,
          ease: 'slam',
          done: i === out.length - 1 ? res : null,
        });
      }),
    );
  }
  takeBack(s) {
    for (const c of this.cards)
      if (c.where === 'bid' && c.owner === s) {
        c.where = 'hand' + s;
        c.code = s === 0 ? c.real : 'back';
        this.fly(c, { dur: 0.4, toHand: s === 0 });
      }
    this.layoutFans();
  }
  mark(s) {
    for (const c of this.cards)
      if (c.where === 'play') {
        c.tdim = c.owner === s ? 0 : 0.58;
        c.tglow = c.owner === s ? 1 : 0;
      }
  }
  pileSpot(s) {
    const k = this.k;
    return s === 0
      ? [lerp(1.02, 1.55, k), lerp(0.7, 0.62, k)]
      : s === 1
        ? [lerp(1.42, 2.55, k), lerp(-0.18, 0.12, k)]
        : s === 3
          ? [lerp(-1.42, -2.55, k), lerp(-0.18, 0.12, k)]
          : [lerp(-0.84, -1.06, k), lerp(-1.72, -1.6, k)];
  }
  sweep(s) {
    // gather the trick, turn it over, add it to the winner's pile
    const cs = this.cards.filter((c) => c.where === 'play'),
      [x, z] = this.pileSpot(s);
    this.sfx('sweep');
    return new Promise((res) =>
      cs.forEach((c, i) => {
        c.where = 'pile';
        c.tdim = c.tglow = 0;
        const n = this.piles[s]++;
        c.tp.set(x + (hash(n + s) - 0.5) * 0.05, 0.052 + n * TH * 1.05, z + (hash(n * 3 + s) - 0.5) * 0.05);
        c.tq.copy(eul(0, (hash(n * 7 + s) - 0.5) * 0.5, 0)).multiply(FLAT_DOWN);
        c.ts = 0.8;
        this.fly(c, {
          dur: 0.5,
          delay: i * 0.025,
          arc: 0.3,
          bend: 0.6,
          snd: i === cs.length - 1 ? 'pile' : null,
          done: i === cs.length - 1 ? res : null,
        });
      }),
    );
  }
  bury(s, codes) {
    const pool = this.seatCards(s),
      [x, z] = [lerp(-0.55, -0.62, this.k), -2.62 + 0.42];
    let out = [];
    for (const code of codes) {
      let i = pool.findIndex((c) => c.real === code && c.sel);
      if (i < 0) i = pool.findIndex((c) => c.real === code);
      out.push(pool.splice(i, 1)[0]);
    }
    if (s === 0) this.hand = this.hand.filter((c) => !out.includes(c));
    return new Promise((res) =>
      out.forEach((c, i) => {
        c.where = 'kitty';
        c.sel = c.hover = false;
        c.fresh = 0;
        c.shade = -1;
        c.tdim = 0;
        const q = this.kittySpot();
        c.tp.set(q[0] + i * 0.012, 0.058 + i * TH * 1.05, q[1]);
        c.tq.copy(eul(0, 0.22 + (hash(i) - 0.5) * 0.06, 0)).multiply(FLAT_DOWN);
        c.ts = 0.8;
        this.fly(c, { dur: 0.55, delay: i * 0.06, arc: 0.4, snd: 'dealfar', done: i === 7 ? res : null });
      }),
    );
  }
  kittySpot() {
    return [lerp(0.8, 0.98, this.k), lerp(-1.62, -1.52, this.k)];
  }
  revealKitty(codes) {
    const cs = this.cards.filter((c) => c.where === 'kitty');
    return new Promise((res) =>
      cs.forEach((c, i) => {
        c.code = c.real = codes[i];
        c.where = 'shown';
        const n = cs.length,
          w = lerp(1.9, 2.5, this.k);
        c.tp.set((i - (n - 1) / 2) * Math.min(0.34, (w - CW) / (n - 1)), 0.09 + i * TH * 1.6, -0.62);
        c.tq.copy(FLAT_UP);
        c.ts = 1;
        this.fly(c, { dur: 0.5, delay: i * 0.07, arc: 0.35, snd: 'slapsoft', done: i === n - 1 ? res : null });
      }),
    );
  }
  showCards(where, on) {
    for (const c of this.cards) if (c.where === where) c.tglow = on ? 1 : 0;
  }

  // ---- pets, tea, night ----
  // Tap something on the table and it answers. Returns true if anything was under the point.
  poke(nx, ny) {
    const things = [1, 2, 3].map((s) => ({
      s,
      p: [this.pets[s].g.position.x, this.pets[s].top * 0.46, this.pets[s].g.position.z],
      r: this.pets[s].top * 0.46,
    }));
    const add = (n, x, y, z, r) => things.push({ n, p: [x, y, z], r });
    const c = this.cup.position,
      l = this.lantern.position;
    add('glass', c.x, 0.33, c.z, 0.28);
    if (!this.pour) add('pot', this.pot.position.x, 0.28, this.pot.position.z, 0.34);
    add('lantern', l.x, l.y + 0.5, l.z, 0.48);
    for (const [x, z] of [
      [-2.95, -1.35],
      [2.78, -1.25],
      [-0.86, -2.42],
    ])
      add('cup', x, 0.15, z, 0.24);
    let hit = null,
      near = 1e9;
    for (const o of things) {
      const v = new V3(...o.p),
        d = v.distanceTo(this.cam.position);
      v.project(this.cam);
      const R = o.r / d / Math.tan((this.cam.fov * Math.PI) / 360),
        q = Math.hypot((v.x - nx) * this.aspect, v.y - ny);
      if (q < R && d < near) {
        near = d;
        hit = o;
      }
    }
    if (!hit) return false;
    if (hit.s) {
      const P = this.pets[hit.s];
      if (!P.hop) {
        this.hop(P, 1.15);
        P.blink = 0.12;
      }
    } else if (hit.n === 'glass') {
      this.sfx('glass');
      this.nudge = 1;
    } else if (hit.n === 'pot') {
      this.potHop = 1;
      this.sfx('potdown');
    } else if (hit.n === 'lantern') {
      this.swing = 1;
      this.sfx('paper');
    } else this.sfx('cup', hit.p[0]);
    return true;
  }
  hop(P, k = 1) {
    P.hop = { t: 0, k };
  }
  gaze(seat) {
    for (const s of [1, 2, 3]) {
      const P = this.pets[s];
      if (seat === null || seat === s) {
        P.yawTo = 0;
        continue;
      }
      const [x, z, y] = this.petPos(s),
        t = seat === 0 ? [0, 2.4] : this.petPos(seat);
      let d = Math.atan2(t[0] - x, t[1] - z) - y;
      d = Math.atan2(Math.sin(d), Math.cos(d));
      P.yawTo = clamp(d, -0.55, 0.55) * 0.6;
    }
  }
  mood(s, m) {
    if (this.pets[s]) this.pets[s].mood = m;
  }
  setPoints(p) {
    // fill the fair cup to p, pouring if it rises
    if (p <= this.points) {
      this.points = p;
      return Promise.resolve();
    }
    const from = this.points;
    this.points = p;
    return this.pourTo({ kind: 'cup', from, to: p, dur: clamp(0.7 + (p - from) * 0.03, 0.9, 2.4) });
  }
  emptyCup() {
    const a = this.shown;
    if (a > 0) this.sfx('empty');
    this.points = 0;
    return this.tween(0.9, (k) => {
      this.shown = a * (1 - k);
    });
  }
  bathe(s) {
    return this.pourTo({ kind: 'pet', seat: s, dur: 2.1 });
  }
  pourTo(o) {
    return new Promise((res) => {
      this.pour = { ...o, t: 0, res, prev: this.pour };
      if (o.prev?.res) o.prev.res();
    });
  }
  tween(d, f) {
    return new Promise((r) => this.anims.push({ t: 0, d: d / this.speed, f, r }));
  }
  setNight(t, now) {
    this.nightTo = t;
    if (now) {
      this.night = t;
      this.applyNight(true);
    }
  }
  applyNight(env) {
    let i = 0;
    while (i < NIGHT.length - 2 && NIGHT[i + 1].t < this.night) i++;
    const a = NIGHT[i],
      b = NIGHT[i + 1],
      k = clamp((this.night - a.t) / (b.t - a.t)),
      L = (f) => lerp(a[f], b[f], k),
      C = (f) => [0, 1, 2].map((j) => lerp(a[f][j], b[f][j], k));
    const g = this.glassU,
      lp = L('lamp'),
      rm = C('room');
    g.uSky.value.setRGB(...C('sky'));
    g.uRain.value = this.rain = L('rain');
    g.uClear.value = L('clear');
    g.uDawn.value = ss(0.86, 1, this.night);
    g.uWarm.value = L('warm');
    this.wind = L('wind');
    this.lampK = lp;
    this.lamp.intensity = 62 * lp;
    this.u.uLamp.value.copy(LAMP).multiplyScalar(0.36 * lp);
    this.u.uSkyL.value.setRGB(...rm).multiplyScalar(1.05);
    this.baseSky = this.u.uSkyL.value.clone();
    this.moonL.color.setRGB(...rm);
    this.moonL.intensity = 1.1;
    const hl = ss(0.9, 1, this.night);
    this.u.uHandL.value.setRGB(lerp(1.0, 1.08, hl), lerp(0.93, 1.0, hl), lerp(0.82, 0.92, hl));
    if (env || Math.abs(this.night - (this.envAt ?? -9)) > 0.06) this.buildEnv(rm, lp);
  }
  buildEnv(rm, lp) {
    // what glazes and wet clay reflect
    this.envAt = this.night;
    const s = new THREE.Scene(),
      box = (x, y, z, sx, sy, sz, c) => {
        const m = new THREE.Mesh(new THREE.BoxGeometry(sx, sy, sz), new THREE.MeshBasicMaterial({ color: new Color(...c), side: THREE.DoubleSide }));
        m.position.set(x, y, z);
        s.add(m);
        return m;
      };
    s.add(
      new THREE.Mesh(
        new THREE.SphereGeometry(30, 16, 12),
        new THREE.MeshBasicMaterial({ color: new Color(0.022, 0.015, 0.011), side: THREE.BackSide }),
      ),
    );
    box(0, -1.2, 0, 16, 0.1, 12, [0.13 * lp, 0.075 * lp, 0.04 * lp]);
    box(0, -1.12, 0, 4, 0.1, 7, [0.035 * lp, 0.05 * lp, 0.09 * lp]);
    for (let i = 0; i < 4; i++) {
      box(
        -4.5 + i * 3,
        2.3,
        -6,
        2.6,
        4,
        0.1,
        rm.map((x) => x * 0.85),
      );
      box(-4.5 + i * 3 + 0.5, 0.7, -5.9, 0.5, 0.7, 0.1, [1.3, 0.62, 0.22]);
    }
    box(0, 6, 0.3, 1.5, 0.1, 1.5, [26 * lp, 17 * lp, 9.5 * lp]);
    box(3.6, 0.4, -3, 0.7, 1, 0.7, [3.6, 1.7, 0.55]);
    box(-6, 2, 3, 0.1, 4, 5, [0.05, 0.034, 0.022]);
    box(6, 2, 3, 0.1, 4, 5, [0.05, 0.034, 0.022]);
    const pm = new THREE.PMREMGenerator(this.renderer),
      old = this.envRT;
    this.envRT = pm.fromScene(s, 0.02, 0.1, 60);
    this.scene.environment = this.envRT.texture;
    this.scene.environmentIntensity = 1;
    old?.dispose();
    pm.dispose();
    s.traverse((o) => {
      o.geometry?.dispose();
      o.material?.dispose();
    });
  }
  buildPost() {
    const q = new THREE.BufferGeometry();
    q.setAttribute('position', new THREE.Float32BufferAttribute([-1, -1, 0, 3, -1, 0, -1, 3, 0], 3));
    q.setAttribute('uv', new THREE.Float32BufferAttribute([0, 0, 2, 0, 0, 2], 2));
    this.quad = new THREE.Mesh(q, null);
    this.quad.frustumCulled = false;
    this.pcam = new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 1);
    this.ps = new THREE.Scene();
    this.ps.add(this.quad);
    const U = (o) => Object.fromEntries(Object.entries(o).map(([k, v]) => [k, { value: v }])),
      foc = (this.foc = new THREE.Vector4(6.6, 11, 0.1, 60)),
      M = (f, u) => new THREE.ShaderMaterial({ vertexShader: POST_V, fragmentShader: f, uniforms: U(u), depthTest: false, depthWrite: false });
    this.pp = {
      d0: M(DOWN0_F, { t: null, d: null, px: new THREE.Vector2(), foc }),
      d1: M(DOWN1_F, { t: null, px: new THREE.Vector2() }),
      bl: M(BLUR_F, { t: null, dir: new THREE.Vector2() }),
      bk: M(BOKEH_F, { t: null, px: new THREE.Vector2(), rad: 6 }),
      fin: M(FINAL_F, {
        t: null,
        d: null,
        far: null,
        b1: null,
        b2: null,
        foc,
        uT: 0,
        dof: 1,
        vig: 0.5,
        expo: 1,
        fade: 0,
        grade: new V3(0.97, 0.99, 1.1),
      }),
    };
  }
  resize() {
    const w = this.canvas.clientWidth || innerWidth,
      h = this.canvas.clientHeight || innerHeight;
    this.aspect = w / h;
    const hi = this.opts.quality === 'high' || (this.opts.quality === 'auto' && !this.opts.small),
      dpr = Math.min(devicePixelRatio || 1, this.opts.maxDpr || (hi ? 2 : 1.5)) * this.scaleDyn,
      W = Math.max(2, Math.round(w * dpr)),
      H = Math.max(2, Math.round(h * dpr));
    this.renderer.setPixelRatio(1);
    this.renderer.setSize(W, H, false);
    for (const r of Object.values(this.rt || {})) {
      r.depthTexture?.dispose();
      r.dispose();
    }
    const F = {
        type: THREE.HalfFloatType,
        format: THREE.RGBAFormat,
        minFilter: THREE.LinearFilter,
        magFilter: THREE.LinearFilter,
        depthBuffer: false,
      },
      R = (d, o) => new THREE.WebGLRenderTarget(Math.max(1, Math.ceil(W / d)), Math.max(1, Math.ceil(H / d)), { ...F, ...o });
    this.rt = {
      main: R(1, {
        depthBuffer: true,
        samples: this.opts.quality === 'low' ? 0 : hi ? 4 : 2,
        depthTexture: new THREE.DepthTexture(W, H, THREE.UnsignedIntType),
      }),
      h0: R(2),
      h1: R(2),
      q0: R(8),
      q1: R(8),
      e0: R(24),
      e1: R(24),
    };
    const ssz = hi ? 2048 : 1024;
    if (ssz !== this.shadowSize) {
      this.shadowSize = ssz;
      this.lamp.shadow.mapSize.set(ssz, ssz);
      this.lamp.shadow.map?.dispose();
      this.lamp.shadow.map = null;
    }
    this.placeAll();
    this.updateCam(0, true);
    this.layoutHand();
    this.layoutFans();
  }
  placeAll() {
    for (const s of [1, 2, 3]) {
      const [x, z, y] = this.petPos(s),
        P = this.pets[s];
      P.g.position.set(x, 0.062, z);
      P.base = y;
    }
    const k = this.k;
    this.cupHome = [lerp(0.92, 1.42, k), lerp(-2.2, -1.92, k)];
    this.potHome = [lerp(1.52, 2.06, k), lerp(-2.42, -2.12, k)];
    this.cup.position.set(this.cupHome[0], 0.055, this.cupHome[1]);
    this.cup.rotation.y = -this.cupHome[0] * 0.12;
    this.cupSteam.position.set(this.cupHome[0], 0.5, this.cupHome[1]);
  }
  updateCam(dt, now) {
    const k = this.k,
      f = this.mode === 'play' ? 1 : 0;
    this.camK = now ? f : this.camK + clamp(f - this.camK, -dt / 2.4, dt / 2.4);
    const e = this.camK * this.camK * (3 - 2 * this.camK),
      T = { p: [lerp(0, -0.3, k), lerp(1.95, 1.5, k), lerp(6.6, 4.15, k)], l: [lerp(0, 0.12, k), lerp(0.95, 0.92, k), -2.4], f: lerp(57, 38, k) },
      G = { p: [0, lerp(5.0, 2.92, k), lerp(3.55, 4.02, k)], l: [0, lerp(-0.05, 0.16, k), lerp(-0.38, -0.72, k)], f: lerp(56, 40, k) };
    const n = this.look;
    n.x += (n.tx - n.x) * Math.min(1, dt * 3);
    n.y += (n.ty - n.y) * Math.min(1, dt * 3);
    const still = this.opts.still,
      dr = still ? 0 : 1,
      mix = (a, b) => a.map((v, i) => lerp(v, b[i], e)),
      p = mix(T.p, G.p),
      l = mix(T.l, G.l);
    const sh = this.shake > 0.001 && !still ? this.shake : 0;
    this.shake *= Math.exp(-dt * 9);
    this.cam.position.set(
      p[0] + dr * (n.x * lerp(0.3, 0.1, e) + Math.sin(this.t * 0.23) * 0.035 * (1 - e * 0.6)),
      p[1] + dr * (-n.y * lerp(0.1, 0.05, e) + Math.sin(this.t * 0.31) * 0.018 * (1 - e * 0.6)) + Math.sin(this.t * 71) * sh,
      p[2],
    );
    this.cam.fov = lerp(T.f, G.f, e);
    this.cam.aspect = this.aspect;
    this.cam.lookAt(l[0] + dr * n.x * 0.03, l[1], l[2]);
    this.cam.updateProjectionMatrix();
    const P = this.cam.projectionMatrix;
    P.elements[9] = (1 - e) * lerp(-0.02, 0.1, k);
    this.cam.projectionMatrixInverse.copy(P).invert();
    this.cam.updateMatrixWorld();
    this.foc.x = lerp(5.6, 6.7, e) + (1 - k) * lerp(3.4, 2.4, e);
    this.foc.y = this.foc.x + 4.6;
    this.blur = lerp(2.6, 3.4, e);
    this.glassU.uPlate.value.z = lerp(0.02, 0.2, e);
  }
  streamTo(ax, ay, az, bx, by, bz, w, k0, k1) {
    // a falling ribbon of tea between two points
    const p = this.stream.geometry.attributes.position,
      nn = this.stream.geometry.attributes.normal,
      n = 18;
    for (let i = 0; i <= n; i++) {
      const u = lerp(k0, k1, i / n),
        x = lerp(ax, bx, 1 - (1 - u) ** 1.7),
        z = lerp(az, bz, 1 - (1 - u) ** 1.7),
        y = lerp(ay, by, u ** 1.55),
        r = w * lerp(1.15, 0.62, u) * (1 + 0.05 * Math.sin(u * 23 - this.t * 38));
      for (let j = 0; j < 8; j++) {
        const a = (j / 8) * 6.283;
        p.setXYZ(i * 8 + j, x + Math.cos(a) * r, y, z + Math.sin(a) * r);
        nn.setXYZ(i * 8 + j, Math.cos(a), 0.1, Math.sin(a));
      }
    }
    p.needsUpdate = nn.needsUpdate = true;
  }
  updateTea(dt) {
    const [hx, hz] = this.potHome,
      pot = this.pot,
      P = this.pour;
    let x = hx,
      y = 0.05,
      z = hz,
      tilt = 0,
      yaw = 0.1;
    this.stream.visible = false;
    let rip = 0;
    if (P) {
      P.t += dt * this.speed;
      const lift = 0.5,
        set = 0.55,
        T = lift + P.dur + set,
        a = ss(0, lift, P.t),
        b = ss(lift + P.dur, T, P.t),
        up = a * (1 - b),
        tp = ss(lift * 0.55, lift + 0.12, P.t) * (1 - ss(lift + P.dur - 0.12, lift + P.dur + 0.2, P.t));
      let tx, ty, tz, gx, gy, gz;
      if (P.kind === 'cup') {
        const c = this.cupHome;
        tx = c[0] + 0.62;
        ty = 0.94;
        tz = c[1] - 0.02;
        gx = c[0] + 0.02;
        gz = c[1];
        gy = 0.115 + this.level(this.shown);
      } else {
        const [px, pz] = this.petPos(P.seat),
          Q = this.pets[P.seat];
        tx = px + 0.58;
        tz = pz + 0.03;
        ty = Q.top * PET + 0.38;
        gx = px;
        gz = pz + 0.06;
        gy = 0.06 + Q.top * PET * 0.82;
      }
      const arc = Math.sin(Math.PI * up) * 0.25 * (P.kind === 'pet' ? 1 : 0.1);
      x = lerp(hx, tx, up);
      y = lerp(0.05, ty, up) + arc;
      z = lerp(hz, tz, up);
      tilt = tp * 0.92;
      yaw = lerp(0.1, 0, up);
      if (tp > 0.6) {
        if (!P.on) {
          P.on = 1;
          this.sfx(P.kind === 'cup' ? 'pour' : 'pourpet', P.dur);
        }
        const q = P.t - lift,
          k1 = clamp(q / 0.16),
          k0 = clamp((q - P.dur + 0.02) / 0.18);
        if (k0 < 1) {
          const c = Math.cos(tilt),
            s = Math.sin(tilt),
            lx = -0.735 * 0.66,
            ly = 0.585 * 0.66;
          this.stream.visible = true;
          this.streamTo(x + lx * c - ly * s, y + lx * s + ly * c, z, gx, gy, gz, P.kind === 'cup' ? 0.017 : 0.024, k0, k1);
          rip = k1 * (1 - k0);
          if (P.kind === 'pet' && k1 >= 1 && k0 <= 0) this.splash = [gx, gy + 0.03, gz];
        }
      }
      if (P.kind === 'cup') this.shown = lerp(P.from, P.to, ss(lift + 0.1, lift + P.dur, P.t));
      else {
        const Q = this.pets[P.seat];
        Q.wet = Math.max(Q.wet, clamp((P.t - lift - 0.1) / P.dur));
        Q.steam = 1;
      }
      if (P.t >= T) {
        this.pour = null;
        P.res();
        this.sfx('potdown');
      }
    }
    const at = this.splash;
    this.splash = null;
    for (const d of this.dropS) {
      d.t += dt;
      if (d.t > 0.42 && at && Math.random() < 0.35) {
        d.t = 0;
        const a = Math.random() * 6.283,
          s = 0.35 + Math.random() * 0.55;
        d.p.set(...at);
        d.v.set(Math.cos(a) * s, 0.7 + Math.random() * 0.9, Math.sin(a) * s);
      }
      d.v.y -= 6 * dt;
      d.p.addScaledVector(d.v, dt);
      const k = d.t < 0.42 ? 1 - (d.t / 0.42) * 0.6 : 0;
      tmpM.makeScale(k, k * 1.3, k).setPosition(d.p);
      this.drops.setMatrixAt(d.i, tmpM);
    }
    this.drops.instanceMatrix.needsUpdate = true;
    this.potHop = (this.potHop || 0) * Math.exp(-dt * 7);
    pot.position.set(x, y, z);
    pot.rotation.set(0, yaw, tilt + Math.sin(this.t * 38) * 0.035 * this.potHop);
    pot.children[0].castShadow = true;
    this.potSteam.position.set(x - 0.02, y + 0.53, z);
    this.potSteam.material.uniforms.uA.value = 0.1;
    const lv = this.level(this.shown);
    this.teaMesh.visible = lv > 0.004;
    this.tea.uniforms.uH.value = Math.max(lv, 0.004);
    const U = this.tea.uniforms;
    U.uRip.value += (rip - U.uRip.value) * Math.min(1, dt * 5);
    this.nudge = (this.nudge || 0) * Math.exp(-dt * 2.2);
    U.uSlosh.value = U.uRip.value * 0.1 + this.nudge * 0.16 + Math.min(this.shake * 2, 0.1);
    this.cupSteam.position.y = 0.1 + lv;
    this.cupSteam.material.uniforms.uA.value = 0.12 * ss(5, 60, this.shown);
  }
  updatePets(dt) {
    const O = this.u.uOcc.value,
      W = this.u.uWetSpot.value;
    let steamed = 0;
    for (const s of [1, 2, 3]) {
      const P = this.pets[s],
        b = P.body;
      let sy = 1 + Math.sin(this.t * 1.7 + s * 2) * 0.006,
        y = 0,
        rz = Math.sin(this.t * 0.6 + s) * 0.008,
        rx = P.mood < 0 ? 0.1 : 0;
      P.rx = (P.rx || 0) + (rx - (P.rx || 0)) * Math.min(1, dt * 3);
      if (P.hop) {
        const h = P.hop;
        h.t += dt * this.speed;
        const t = h.t,
          k = h.k;
        if (t < 0.11) sy *= 1 - 0.13 * k * ss(0, 0.11, t);
        else if (t < 0.36) {
          const u = (t - 0.11) / 0.25;
          y = 4 * u * (1 - u) * 0.17 * k;
          sy *= 1 + 0.08 * k * (1 - Math.abs(2 * u - 1));
          rz += 0.05 * Math.sin(u * 3.1) * (s === 1 ? -1 : 1);
        } else {
          if (!h.l) {
            h.l = 1;
            this.sfx('clink', s);
            this.shake = Math.max(this.shake, 0.004 * k);
          }
          const u = t - 0.36;
          sy *= 1 - 0.12 * k * Math.exp(-u * 13) * Math.cos(u * 34);
          if (u > 0.5) P.hop = null;
        }
      }
      P.yaw += (P.yawTo - P.yaw) * Math.min(1, dt * 5);
      P.g.rotation.y = P.base + P.yaw;
      b.position.y = y;
      b.rotation.set(P.rx, 0, rz);
      const sx = 1 / Math.sqrt(sy);
      b.scale.set(sx, sy, sx);
      P.blink -= dt;
      if (P.blink < -0.16) P.blink = 1.6 + Math.random() * 4.2;
      const c = P.blink < 0 ? 1 - Math.abs(P.blink + 0.08) / 0.08 : 0,
        rest = P.mood < 0 ? 0.42 : P.wet > 0.1 && P.steam > 0.3 ? 0.56 : 0.0,
        cl = Math.max(c, (P.lidK = (P.lidK || 0) + (rest - (P.lidK || 0)) * Math.min(1, dt * 4)));
      for (const l of P.lids) l.rotation.x = lerp(-1.25, 0.72, cl);
      if (!(this.pour && this.pour.seat === s)) {
        P.wet = Math.max(0, P.wet - dt / 55);
      }
      P.steam = Math.max(0, (P.steam || 0) - dt / (this.pour && this.pour.seat === s ? 99 : 5));
      P.u.uWet.value = P.wet;
      if (P.steam > steamed) {
        steamed = P.steam;
        this.petSteam.position.set(P.g.position.x, 0.45, P.g.position.z);
      }
      O[s - 1].set(P.g.position.x, 0.36 + y * PET, P.g.position.z, 0.36);
      W[s - 1].set(P.g.position.x, P.g.position.z, 0.52 * PET + 0.22 * P.wet, clamp(P.wet * 1.6));
    }
    this.petSteam.material.uniforms.uA.value = steamed * 0.22;
    O[3].set(this.pot.position.x, this.pot.position.y + 0.2, this.pot.position.z, 0.25);
    O[4].set(this.cup.position.x, 0.22, this.cup.position.z, 0.14);
    O[5].set(this.lantern.position.x, 0.3, this.lantern.position.z, 0.22);
  }
  updateCards(dt) {
    const im = this.cardMesh,
      A = this.aA.array,
      B = this.aB.array,
      sm = 1 - Math.exp(-dt * 17),
      fast = 1 - Math.exp(-dt * 22);
    for (const c of this.cards) {
      let spin = 0;
      const f = c.fly;
      if (f) {
        f.t += dt;
        const u = clamp(f.t / f.dur),
          k = f.ease === 'slam' ? u * u * (2.2 - 1.2 * u) * 0.5 + (1 - (1 - u) ** 2) * 0.5 : 1 - (1 - u) ** 3;
        let tp = c.tp,
          tq = c.tq,
          ts = c.ts;
        if (f.toHand) {
          c.cx = c.lx ?? 0;
          c.cy = c.ly ?? -1;
          c.cz = c.lz ?? -2.3;
          c.cr = c.lr ?? 0;
          tp = new V3();
          tq = new Q4();
          this.handWorld(c, tp, tq);
          ts = c.ls || 1;
        }
        c.p.lerpVectors(f.p, tp, k);
        c.p.y += f.arc * 4 * k * (1 - k);
        c.q.slerpQuaternions(f.q, tq, clamp(k * 1.15));
        c.s = lerp(f.s, ts, k);
        c.hand = lerp(f.h, f.toHand ? 1 : 0, f.toHand ? ss(0.05, 0.55, u) : ss(0, 0.6, u));
        c.bend = Math.sin(Math.PI * clamp(k)) * f.bend * 0.55;
        if (f.t >= 0 && !f.heard && f.ease !== 'slam') {
          f.heard = true;
          if (f.snd) this.sfx(f.snd, c.p.x);
        }
        if (u >= 1) {
          if (f.snd && f.ease === 'slam') {
            this.sfx(f.snd, c.p.x);
            if (f.snd === 'slap') this.shake = Math.max(this.shake, 0.0035);
          }
          c.fly = null;
          c.bend = 0;
          if (f.toHand) {
            c.space = 'hand';
            c.hand = 1;
          }
          f.done?.();
        }
      } else if (c.space === 'hand') {
        c.cx += (c.lx - c.cx) * sm;
        c.cy += (c.ly - c.cy) * fast;
        c.cz += (c.lz - c.cz) * sm;
        c.cr += (c.lr - c.cr) * sm;
        c.s += (c.ls - c.s) * sm;
        this.handWorld(c, c.p, c.q);
      } else {
        c.p.lerp(c.tp, sm);
        c.q.slerp(c.tq, sm);
        c.s += (c.ts - c.s) * sm;
      }
      c.dim += (c.tdim - c.dim) * sm;
      c.glow += ((c.space === 'hand' && c.sel ? 1 : c.tglow) - c.glow) * sm;
      c.flush += ((c.space === 'hand' && c.fresh ? 1 : 0) - c.flush) * sm;
      tmpM.compose(c.p, c.q, tmpS.setScalar(c.s));
      im.setMatrixAt(c.i, tmpM);
      this.aCell.array[c.i] = cellOf(c.code);
      const j = c.i * 4;
      A[j] = c.hand;
      A[j + 1] = c.dim;
      A[j + 2] = c.glow;
      A[j + 3] = c.bend;
      B[j] = c.space === 'hand' && c.next && c.next.space === 'hand' && !c.sel === !c.next.sel ? (c.next.cx - c.cx) / this.hm.w : -1;
      B[j + 1] = c.flush;
      B[j + 2] = c.fly && c.fly.t > 0 ? Math.min(1, Math.sin(Math.PI * clamp(c.fly.t / c.fly.dur)) * 1.6) : 0;
    }
    im.instanceMatrix.needsUpdate = this.aCell.needsUpdate = this.aA.needsUpdate = this.aB.needsUpdate = true;
  }
  strike() {
    this.bolt = 0;
    this.sfx('thunder');
  }
  update(dt) {
    this.t += dt;
    this.u.uT.value = this.t;
    for (const a of this.anims.slice()) {
      a.t += dt;
      const k = clamp(a.t / a.d);
      a.f(k * k * (3 - 2 * k));
      if (k >= 1) {
        this.anims.splice(this.anims.indexOf(a), 1);
        a.r();
      }
    }
    if (Math.abs(this.night - this.nightTo) > 0.0005) {
      this.night += clamp(this.nightTo - this.night, -dt * 0.05, dt * 0.05);
      this.applyNight(false);
    }
    if (this.bolt !== undefined && !this.opts.still) {
      this.bolt += dt;
      const b = this.bolt;
      this.flash = b < 0.05 ? 1 : b < 0.12 ? 0.15 : b < 0.2 ? 0.75 : Math.exp(-(b - 0.2) * 6) * 0.75;
      if (b > 1.4) {
        this.bolt = undefined;
        this.flash = 0;
      }
    }
    this.glassU.uFlash.value = this.flash;
    this.u.uSkyL.value.copy(this.baseSky).multiplyScalar(1 + this.flash * 4);
    const g = this.glassU.uGust.value;
    g.x = Math.max(0, Math.sin(this.t * 0.21) * Math.sin(this.t * 0.13 + 1) * 1.4);
    this.glassU.uWind.value = this.wind;
    const fl = 1 + 0.07 * Math.sin(this.t * 11.3) * Math.sin(this.t * 6.1) + 0.04 * Math.sin(this.t * 23.7) * Math.sin(this.t * 2.3);
    this.swing = (this.swing || 0) * Math.exp(-dt * 1.5);
    this.lantern.rotation.z = Math.sin(this.t * 7) * 0.06 * this.swing;
    this.lanM.emissiveIntensity = 2.3 * fl;
    this.lanL.intensity = 0.75 * fl;
    this.u.uLan.value.copy(LANT).multiplyScalar(0.85 * fl);
    {
      const m = this.moth,
        t = this.t * 0.8,
        near = ss(-0.2, 0.3, Math.sin(this.t * 0.11));
      m.g.position.set(
        2.95 + Math.cos(t * 2.1) * (0.52 + 0.2 * Math.sin(t * 3.7)) * lerp(2.2, 1, near),
        0.75 + 0.35 * Math.sin(t * 2.9) + (1 - near) * 1.6,
        -2.4 + Math.sin(t * 2.6) * 0.5,
      );
      m.g.rotation.y = -t * 2.1;
      const w = Math.sin(this.t * 46) * 0.95;
      m.a.rotation.z = w;
      m.b.rotation.z = -w;
      m.g.visible = this.night < 0.97;
    }
    this.updatePets(dt);
    this.updateTea(dt);
    this.updateCam(dt);
    this.updateCards(dt);
    this.fade = Math.min(1, (this.fade || 0) + dt * 0.8);
  }
  render() {
    const r = this.renderer,
      t = this.rt,
      p = this.pp,
      pass = (m, to) => {
        this.quad.material = m;
        r.setRenderTarget(to);
        r.render(this.ps, this.pcam);
      },
      px = (m, s) => m.uniforms.px.value.set(1 / s.width, 1 / s.height);
    r.info.reset();
    r.setRenderTarget(t.main);
    r.clear();
    r.render(this.scene, this.cam);
    p.d0.uniforms.t.value = t.main.texture;
    p.d0.uniforms.d.value = t.main.depthTexture;
    px(p.d0, t.main);
    pass(p.d0, t.h0);
    p.bk.uniforms.t.value = t.h0.texture;
    px(p.bk, t.h0);
    p.bk.uniforms.rad.value = (t.h0.height / 540) * this.blur;
    pass(p.bk, t.h1);
    p.d1.uniforms.t.value = t.main.texture;
    px(p.d1, t.h0);
    pass(p.d1, t.q0);
    const blur = (a, b) => {
      p.bl.uniforms.t.value = a.texture;
      p.bl.uniforms.dir.value.set(1 / a.width, 0);
      pass(p.bl, b);
      p.bl.uniforms.t.value = b.texture;
      p.bl.uniforms.dir.value.set(0, 1 / a.height);
      pass(p.bl, a);
    };
    blur(t.q0, t.q1);
    p.d1.uniforms.t.value = t.q0.texture;
    px(p.d1, t.q0);
    pass(p.d1, t.e0);
    blur(t.e0, t.e1);
    blur(t.e0, t.e1);
    const f = p.fin.uniforms;
    f.t.value = t.main.texture;
    f.d.value = t.main.depthTexture;
    f.far.value = t.h1.texture;
    f.b1.value = t.q0.texture;
    f.b2.value = t.e0.texture;
    f.uT.value = this.t;
    f.fade.value = this.fade;
    pass(p.fin, null);
  }
  project(x, y, z) {
    const v = new V3(x, y, z).project(this.cam);
    return [(v.x * 0.5 + 0.5) * this.canvas.clientWidth, (-v.y * 0.5 + 0.5) * this.canvas.clientHeight];
  }
}
