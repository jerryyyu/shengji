// Runs inside the Steep page. window.film(t) places everything for time t; the driver steps it.
(() => {
  const W = steep.W,
    THREE_V = W.cam.position.constructor,
    Q = W.cam.quaternion.constructor;
  const V = window.VO,
    D = {};
  let T = 0.12;
  const GAP = { hook: 0.12, title: 0.1, level: 0.35, app: 1.5 };
  for (const l of V) {
    D[l.id] = { t: T, d: l.dur, end: T + l.dur, w: l.words, say: l.say };
    T += l.dur + (GAP[l.id] ?? 0.17);
  }
  window.TOTAL = T;
  window.LINES = D;
  const at = (id, n) => D[id].t + D[id].w[n][0];
  const ui = document.createElement('div');
  ui.id = 'film';
  document.body.append(ui);
  document.querySelector('#ui').style.display = 'none';
  const st = document.createElement('style');
  st.textContent = window.FILM_CSS;
  document.head.append(st);
  steep.hold = true;
  W.mode = 'play';
  W.camK = 1;
  W.look.tx = W.look.ty = 0;
  const cl = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x)),
    ease = (k) => 1 - (1 - cl(k)) ** 3,
    io = (k) => ((k = cl(k)), k * k * (3 - 2 * k)),
    back = (k) => ((k = cl(k)), 1 + 2.7 * (k - 1) ** 3 + 1.7 * (k - 1) ** 2);
  // ---- events
  const ev = [];
  const on = (t, f) => ev.push({ t, f });
  window.SFX = [];
  W.sfx = (n, a) => window.SFX.push([W.filmT, n, a]);
  const sfx = (t, n, a) => on(t, () => W.sfx(n, a));
  // ---- card stage
  let free = 0;
  const clear = () => {
    free = 0;
    W.hand = null;
    W.hm = null;
    W.piles = [0, 0, 0, 0];
    for (const c of W.cards) {
      c.where = 'off';
      c.space = 'world';
      c.fly = null;
      c.sel = c.hover = false;
      c.fresh = 0;
      c.tdim = c.dim = c.tglow = c.glow = c.flush = 0;
      c.shade = -1;
      c.hand = 0;
      c.bend = 0;
      c.s = c.ts = 1;
      c.next = null;
      c.code = 'back';
      c.tp.set(0, -4, 0);
      c.p.copy(c.tp);
    }
  };
  const eul = (x, y, z) => new Q().setFromEuler(W.cam.rotation.clone().set(x, y, z, 'XYZ'));
  const flat = (r, up) => eul(0, r, 0).multiply(eul(up ? -Math.PI / 2 : Math.PI / 2, 0, 0));
  const pose = (c, x, z, o = {}) => {
    c.tp.set(x, o.y ?? 0.06, z);
    c.tq.copy(flat(o.r || 0, o.up !== false));
    c.ts = o.s || 1;
    return c;
  };
  const next = (code, where = 'tab') => {
    const c = W.cards[free++];
    c.code = code || 'back';
    c.real = c.code;
    c.where = where;
    return c;
  };
  const snap = (c) => {
    c.p.copy(c.tp);
    c.q.copy(c.tq);
    c.s = c.ts;
    return c;
  };
  const slam = (c, o = {}) => W.fly(c, { dur: o.dur || 0.34, arc: o.arc ?? 0.5, bend: 0.9, ease: 'slam', snd: o.snd || 'slap', delay: o.delay || 0 });
  const fans = (n) => {
    for (const s of [1, 2, 3]) for (let i = 0; i < n; i++) next('back', 'hand' + s);
    W.layoutFans();
    for (const c of W.cards) if (/^hand[123]/.test(c.where)) snap(c);
  };
  const hand = (codes, trump) => {
    const h = codes.map((k) => {
      const c = next(k, 'hand0');
      c.grp = (k.endsWith('J') && k.length === 2 && 'LB'.includes(k[0])) || k.slice(1) === '2' || k[0] === trump ? 'T' : k[0];
      c.space = 'hand';
      c.hand = 1;
      return c;
    });
    W.hand = h;
    placeHand(true);
    return h;
  };
  const placeHand = (now) => {
    if (!W.hand || !W.hand.length) return;
    W.layoutHand();
    if (now)
      for (const c of W.hand) {
        c.cx = c.lx;
        c.cy = c.ly;
        c.cz = c.lz;
        c.cr = c.lr;
        c.s = c.ls;
      }
  };
  const fromSeat = (s, code, o = {}) => {
    const [x, z] = s ? W.petPos(s) : [0, 1.9],
      c = next(code);
    const [ax, az] = o.to || SPOT[s];
    c.p.set(x * 0.82, 0.5, s === 2 ? z + 0.55 : z + 0.1);
    c.q.copy(flat(0, false));
    c.s = 0.7;
    c.owner = s;
    pose(c, ax, az, { r: o.r ?? ((s * 1.7) % 0.13) - 0.06, s: o.s || 1.36, y: o.y });
    slam(c, o);
    if (s) W.hop(W.pets[s], 1);
    return c;
  };
  const SPOT = { 0: [0, 0.2], 1: [0.62, -0.28], 2: [0, -0.92], 3: [-0.62, -0.28] };
  const win = (s) => {
    for (const c of W.cards)
      if (c.where === 'tab') {
        c.tdim = c.owner === s ? 0 : 0.6;
        c.tglow = c.owner === s ? 1 : 0;
      }
  };
  const sweep = (s) => {
    for (const c of W.cards) if (c.where === 'tab') c.where = 'play';
    W.sweep(s);
  };
  // ---- camera: shots are [time, p, l, fov, focus, cut]
  const shots = [],
    shot = (t, p, l, f, foc, move = 0) => shots.push({ t, p, l, f, foc, move });
  const orig = W.updateCam.bind(W);
  W.updateCam = (dt, now) => {
    const sh = W.shake > 0.001 ? W.shake : 0;
    orig(dt, now);
    const t = W.filmT;
    let i = 0;
    while (i < shots.length - 1 && shots[i + 1].t <= t) i++;
    const a = shots[Math.max(0, i - 1)],
      b = shots[i],
      k = b.move ? io((t - b.t) / b.move) : 1,
      L = (x, y) => x + (y - x) * k,
      m = (n) => b[n].map((v, j) => L(a[n][j], v));
    const p = m('p'),
      l = m('l'),
      dr = t - b.t;
    W.cam.position.set(p[0] + Math.sin(t * 0.7) * 0.02, p[1] + Math.sin(t * 71) * sh * 2.2, p[2] - dr * 0.018);
    W.cam.fov = L(a.f, b.f);
    W.cam.lookAt(l[0], l[1], l[2]);
    W.cam.updateProjectionMatrix();
    W.cam.updateMatrixWorld();
    W.foc.x = L(a.foc, b.foc);
    W.foc.y = W.foc.x + 3.6;
    W.safeB = Math.tan((W.cam.fov * Math.PI) / 360) * 2.35 * 2 * 0.155;
    if (W.hand) placeHand(false);
  };
  // ---- overlay
  const els = [],
    add = (cls, html, t0, t1, o = {}) => {
      const e = document.createElement('div');
      e.className = cls;
      e.innerHTML = html;
      Object.assign(e.style, o.css || {});
      ui.append(e);
      els.push({ e, t0, t1, ...o });
      return e;
    };
  const TABLE = [[0, 5.0, 3.75], [0, -0.1, -0.52], 56, 9];
  const PIP = { h: '<i class="r">♥</i>' };
  // 1 hook
  on(0, () => {
    clear();
    fans(12);
    W.points = W.shown = 0;
    for (let i = 0; i < 14; i++) W.setNight(0, i === 0);
    const a = next('SA');
    a.p.set(-0.9, 1.6, 1.2);
    a.q.copy(flat(1.4, true));
    a.s = 1.7;
    pose(a, -0.1, -0.44, { r: 0.12, s: 1.75 });
    W.fly(a, { dur: 0.3, arc: 0.1, bend: 0.9, ease: 'slam', snd: 'slap' });
    W.gaze(0);
  });
  on(at('hook', 5) - 0.26, () => {
    const c = next('H2');
    c.p.set(1.0, 1.9, 1.5);
    c.q.copy(flat(-1.6, true));
    c.s = 1.8;
    pose(c, 0.12, -0.14, { r: -0.14, s: 1.75, y: 0.075 });
    W.fly(c, { dur: 0.32, arc: 0.35, bend: 1, ease: 'slam', snd: 'slap' });
    W.cards[free - 2].tdim = 0;
  });
  on(at('hook', 6), () => {
    W.shake = 0.012;
    W.cards[free - 2].tdim = 0.62;
    W.cards[free - 1].tglow = 1;
    for (const s of [1, 2, 3]) {
      W.hop(W.pets[s], 1.3);
      W.pets[s].blink = 0;
    }
  });
  shot(0, [0, 2.1, 2.05], [0, 0.42, -0.85], 52, 5.4);
  add('big', 'A <b>2</b> beats<br>an <b class="s">ACE?</b>', -1, D.title.t - 0.02, { k: 'none', css: { top: '70px' } });
  // 2 title
  shot(D.title.t - 0.05, [0, 1.95, 4.9], [0, 0.72, -2.2], 52, 7.5, 0.55);
  add('logo', '<small>How to play</small><div><h1>Shengji</h1><b lang="zh">升级</b></div>', D.title.t + 0.05, D.teams.t - 0.05, { k: 'pop' });
  // 3 teams
  shot(D.teams.t - 0.05, ...TABLE, 0.6);
  on(D.teams.t - 0.05, () => {
    clear();
    fans(12);
  });
  [1, 2, 3].forEach((s, i) =>
    on(at('teams', 0) + i * 0.13, () => {
      W.hop(W.pets[s], 1.1);
      W.sfx('dealfar');
    }),
  );
  const TG = [at('teams', 2), D.deal.t - 0.05];
  const tag = (s, cls, txt, t0, t1) =>
    add('tag ' + cls, txt, t0, t1, {
      k: 'pop',
      pos: () => {
        if (!s) return [270, 690];
        const [x, z] = W.petPos(s),
          [a, b] = W.project(x, W.pets[s].top * 0.86 + 0.2, z);
        return [cl(a, 62, 478), b - 8];
      },
    });
  tag(2, 'us', 'Partner', at('teams', 4), TG[1]);
  tag(0, 'us', 'You', TG[0], TG[1]);
  tag(1, 'them', 'Rival', TG[0] + 0.12, TG[1]);
  tag(3, 'them', 'Rival', TG[0] + 0.12, TG[1]);
  const line = (s1, s2, col, t0, t1) => {
    const e = add(
      'svg',
      '<svg width="540" height="960"><path fill="none" stroke-width="5" stroke-linecap="round" stroke-dasharray="1 13"/></svg>',
      t0,
      t1,
      {
        k: 'fade',
        fn: (e, t) => {
          const P = (s) => {
              if (!s) return [270, 664];
              const [x, z] = W.petPos(s);
              return W.project(x * (s === 2 ? 1 : 0.62), 0.1, z + (s === 2 ? 0.85 : 0.15));
            },
            a = P(s1),
            b = P(s2),
            k = ease((t - t0) / 0.45),
            p = e.querySelector('path');
          p.setAttribute('d', `M${a}L${a[0] + (b[0] - a[0]) * k} ${a[1] + (b[1] - a[1]) * k}`);
          p.setAttribute('stroke', col);
        },
      },
    );
  };
  line(0, 2, '#ff8a72', at('teams', 4), TG[1]);
  line(3, 1, '#8fb4ff', TG[0] + 0.1, TG[1]);
  on(at('teams', 4), () => {
    W.hop(W.pets[2], 1.3);
    W.sfx('clink', 1);
  });
  // 4 deal
  const FULL = 'BJ LJ H2 S2 HA HK H9 H7 H5 H3 SA SK SJ S8 S6 S4 DQ DJ D8 D6 D4 CA C10 C7 C3'.split(' ');
  shot(D.deal.t - 0.05, [0, 4.7, 3.6], [0, 0, -0.32], 56, 9, 0.5);
  let HC = [];
  on(D.deal.t - 0.05, () => {
    clear();
    W.deck = [];
    for (let i = 0; i < 100; i++) {
      const c = next('back');
      c.where = 'deckx';
      const off = i < 50 ? -0.34 : 0.34;
      pose(c, off + Math.sin(i * 9.1) * 0.02, -0.45, { y: 0.06 + (i % 50) * 0.0046, up: false, s: 1.15 });
      snap(c);
      W.deck.push(c);
    }
  });
  on(D.deal.t + 0.45, () => {
    W.deck.forEach((c, i) => {
      const n = i < 50 ? (i % 50) * 2 : (i % 50) * 2 + 1;
      pose(c, 0, -0.45, { y: 0.06 + n * 0.0046, up: false, s: 1.15 });
      W.fly(c, { dur: 0.42, delay: (i % 50) * 0.007, arc: 0.12, bend: 0.8, snd: i % 6 ? null : 'dealfar' });
    });
    W.deck.sort((a, b) => b.tp.y - a.tp.y);
  });
  const D0 = at('deal', 4) - 0.1,
    DN = (D.deal.end - D0 - 0.05) / 100;
  for (let i = 0; i < 100; i++)
    on(D0 + i * DN, () => {
      const c = W.deck[i],
        s = [0, 1, 2, 3][i % 4],
        j = Math.floor(i / 4);
      c.where = 'hand' + s;
      if (s) {
        W.layoutFans();
        W.fly(c, { dur: 0.3, arc: 0.25, snd: i % 6 === 1 ? 'dealfar' : null });
      } else {
        c.code = c.real = FULL[(j * 7) % 25];
        c.ord = (j * 7) % 25;
        c.grp = j;
        c.grp = c.ord < 10 ? 'T' : c.real[0];
        W.hand = [...(W.hand || []), c].sort((a, b) => a.ord - b.ord);
        placeHand(false);
        W.fly(c, { dur: 0.3, arc: 0.2, toHand: true, snd: 'deal' });
      }
    });
  add('count', '', D0, D.bid.t - 0.05, {
    k: 'fade',
    fn: (e, t) => {
      e.textContent = `${Math.min(25, Math.floor((t - D0) / DN / 4) + 1)} cards`;
    },
  });
  // 5 bid
  const setHand = (list) => {
    hand(list, 'H');
  };
  on(D.bid.t - 0.05, () => {
    clear();
    fans(25);
    setHand(FULL);
  });
  shot(D.bid.t - 0.05, [0, 4.0, 3.2], [0, 0.0, -0.25], 54, 9, 0.6);
  add('lvl', 'Level <b>2</b>', at('bid', 0), at('bid', 4) - 0.02, { k: 'pop' });
  on(at('bid', 4) - 0.05, () => {
    W.hand.find((c) => c.code === 'H2').sel = true;
    W.sfx('lift');
  });
  on(at('bid', 6) - 0.22, () => {
    const c = W.hand.find((c) => c.code === 'H2');
    W.handWorld(c, c.p, c.q);
    W.hand = W.hand.filter((x) => x !== c);
    c.where = 'tab';
    c.space = 'world';
    c.sel = false;
    c.shade = -1;
    pose(c, 0, -0.42, { r: 0.05, s: 1.75 });
    c.tglow = 1;
    W.fly(c, { dur: 0.36, arc: 0.4, bend: 0.9, ease: 'slam', snd: 'slap' });
  });
  on(at('bid', 9), () => {
    W.sfx('bid');
    for (const c of W.hand)
      if (/^H|J$/.test(c.code) && (c.code[0] === 'H' || (c.code.length === 2 && 'LB'.includes(c.code[0])))) c.sel = true;
      else c.tdim = 0.5;
  });
  add('trump', `<small>Trump</small><span>${PIP.h}</span>`, at('bid', 9), D.points.t - 0.1, { k: 'pop' });
  // 6 trump ladder
  on(D.trump.t - 0.05, () => {
    clear();
  });
  shot(D.trump.t - 0.05, [0, 3.75, 2.35], [0, 0, -0.5], 53, 9);
  let demo = [];
  on(D.trump.t - 0.04, () => {
    const a = next('SA');
    pose(a, -0.12, -0.36, { r: 0.1, s: 1.75 });
    snap(a);
    demo = [a];
  });
  on(at('trump', 1) - 0.26, () => {
    const c = next('H3');
    c.p.set(0.9, 1.7, 1.8);
    c.q.copy(flat(-1.4, true));
    c.s = 1.7;
    pose(c, 0.14, -0.14, { r: -0.12, s: 1.75, y: 0.075 });
    W.fly(c, { dur: 0.32, arc: 0.3, bend: 1, ease: 'slam', snd: 'slap' });
    demo.push(c);
  });
  on(at('trump', 1) + 0.08, () => {
    demo[0].tdim = 0.62;
    demo[1].tglow = 1;
    W.shake = 0.01;
  });
  on(at('trump', 3) - 0.34, () => {
    demo.forEach((c, i) => {
      c.tglow = 0;
      pose(c, i ? 3.4 : -3.4, -0.2, { r: i ? -1.2 : 1.2, s: 1.6, y: 0.2 });
      W.fly(c, { dur: 0.32, arc: 0.1, bend: 0.4 });
    });
    W.sfx('sweep');
  });
  const row = (codes, z, sp, s, t, step = 0.05) =>
    codes.forEach((k, i) =>
      on(t + i * step, () => {
        const c = next(k);
        const n = codes.length;
        c.p.set(0, 0.8, 2.6);
        c.q.copy(flat(0.5, true));
        c.s = 1.2;
        pose(c, 0.1 + (i - (n - 1) / 2) * sp, z, { s, y: 0.06 + i * 0.007 });
        c.rowt = t;
        slam(c, { dur: 0.3, arc: 0.3, snd: i ? 'slapsoft' : 'slap' });
      }),
    );
  row(['BJ', 'LJ'], -1.02, 0.58, 1.12, at('trump', 3) - 0.24, 0.1);
  row(['H2', 'S2', 'C2', 'D2'], -0.27, 0.4, 1.12, at('trump', 7) - 0.24, 0.05);
  row(['HA', 'HK', 'HQ', 'HJ', 'H10', 'H9', 'H8'], 0.47, 0.2, 1.12, at('trump', 9) - 0.24, 0.03);
  [
    [1, -1.02, 3],
    [2, -0.27, 7],
    [3, 0.47, 9],
  ].forEach(([n, z, w]) =>
    add('rank', String(n), at('trump', w), D.kitty.t - 0.05, {
      k: 'pop',
      pos: () => {
        const [, y] = W.project(0, 0.06, z);
        return [44, y];
      },
    }),
  );
  // 7 kitty
  add('trump bank', '<small>Banker</small><span>You</span>', at('kitty', 5), D.follow.t - 0.05, { k: 'pop' });
  const K8 = 'S5 D3 C9 C8 D7 S3 CQ D9'.split(' ');
  let kit = [];
  on(D.kitty.t - 0.05, () => {
    clear();
    fans(25);
    setHand(FULL.slice(0, 25));
    kit = K8.map((k, i) => {
      const c = next('back');
      c.kc = k;
      pose(c, (i - 3.5) * 0.2, -0.3, { up: false, y: 0.06 + i * 0.005, s: 1.3, r: 0.03 });
      return snap(c);
    });
  });
  shot(D.kitty.t - 0.05, [0, 4.0, 3.2], [0, 0, -0.22], 54, 9);
  on(at('kitty', 7), () => {
    kit.forEach((c, i) => {
      c.code = c.real = c.kc;
      c.where = 'hand0';
      c.grp = c.code[0];
      c.fresh = 1;
      W.fly(c, { dur: 0.42, delay: i * 0.035, arc: 0.3, toHand: true, snd: 'deal' });
    });
    const all = [...W.hand, ...kit],
      o = (c) => 'TSDC'.indexOf(c.grp) * 100 - 'A K Q J 10 9 8 7 6 5 4 3'.split(' ').indexOf(c.code.slice(1)) * -1;
    W.hand = all
      .map((c, i) => [c, o(c), i])
      .sort((a, b) => (a[0].grp === 'T' && b[0].grp === 'T' ? a[2] - b[2] : a[1] - b[1]))
      .map((x) => x[0]);
    placeHand(false);
  });
  const BUR = 'D3 C9 C8 S3 D4 C3 D6 S4'.split(' ');
  on(at('kitty', 11) - 0.1, () => {
    W.sfx('lift');
    for (const c of W.hand) {
      c.fresh = 0;
      if (BUR.includes(c.code)) c.sel = true;
    }
  });
  on(at('kitty', 14) - 0.1, () => {
    const out = W.hand.filter((c) => c.sel);
    W.hand = W.hand.filter((c) => !c.sel);
    out.forEach((c, i) => {
      W.handWorld(c, c.p, c.q);
      c.space = 'world';
      c.where = 'tab';
      c.sel = false;
      c.shade = -1;
      pose(c, 0.02 * i - 0.07, -0.3, { up: false, y: 0.06 + i * 0.005, s: 1.3, r: 0.1 });
      W.fly(c, { dur: 0.42, delay: i * 0.03, arc: 0.35, snd: 'dealfar' });
    });
  });
  // 8 follow
  const SMALL = 'BJ H9 H7 H3 S9 SJ DQ D8 CA C7'.split(' '),
    TRICK = [[0, 3.75, 2.7], [0, 0, -0.42], 52, 9];
  on(D.follow.t - 0.05, () => {
    clear();
    fans(14);
    setHand(['BJ', 'H9', 'H7', 'H3', 'SJ', 'S8', 'DQ', 'D8', 'CA']);
  });
  shot(D.follow.t - 0.05, ...TRICK);
  const mine = (code, to = SPOT[0], o = {}) => {
    const c = W.hand.find((c) => c.code === code);
    W.handWorld(c, c.p, c.q);
    W.hand = W.hand.filter((x) => x !== c);
    c.space = 'world';
    c.where = 'tab';
    c.owner = 0;
    c.sel = false;
    c.shade = -1;
    pose(c, to[0], to[1], { r: 0.04, s: 1.45, ...o });
    slam(c, { arc: 0.25 });
    return c;
  };
  on(at('follow', 0) + 0.05, () => fromSeat(3, 'S6', { s: 1.45 }));
  on(at('follow', 3) + 0.05, () => {
    for (const c of W.hand) {
      if (c.code[0] === 'S') c.sel = true;
      else c.tdim = 0.5;
    }
    W.sfx('lift');
  });
  on(at('follow', 5), () => {
    for (const c of W.hand) {
      c.sel = false;
      c.tdim = 0;
    }
    mine('SJ');
  });
  on(at('follow', 6) + 0.18, () => fromSeat(1, 'S9', { s: 1.45 }));
  on(at('follow', 8) - 0.3, () => fromSeat(2, 'SA', { s: 1.45 }));
  on(at('follow', 10), () => {
    win(2);
    W.sfx('clink', 2);
    W.hop(W.pets[2], 1.3);
  });
  // 9 ruff
  on(D.ruff.t - 0.05, () => {
    clear();
    fans(13);
    setHand(['BJ', 'H9', 'H7', 'H3', 'S8', 'DQ', 'D8']);
    [
      [3, 'CA'],
      [2, 'CJ'],
    ].forEach(([s, k]) => {
      const c = next(k);
      c.owner = s;
      pose(c, ...SPOT[s], { s: 1.45, r: 0.05 });
      if (s === 3) snap(c);
      else {
        c.where = 'later';
        c.p.set(0, -4, 0);
        c.tp.set(0, -4, 0);
      }
    });
  });
  shot(D.ruff.t - 0.05, ...TRICK);
  add('chip', 'No ♣ left', at('ruff', 0), at('ruff', 2) - 0.05, { k: 'pop' });
  on(at('ruff', 2) - 0.12, () => {
    mine('H3', [0, 0.16], { s: 1.7 });
  });
  on(at('ruff', 3) + 0.1, () => {
    W.shake = 0.01;
    win(0);
    W.sfx('bid');
  });
  on(at('ruff', 5) - 0.05, () => fromSeat(1, 'C8', { s: 1.45 }));
  on(at('ruff', 5), () => {
    win(0);
  });
  on(at('ruff', 7), () => {
    const c = fromSeat(2, 'CJ', { s: 1.45 });
    c.tdim = 0.6;
    W.sfx('clink', 1);
  });
  // 10 pairs / tractor
  on(D.pairs.t - 0.05, () => {
    clear();
  });
  shot(D.pairs.t - 0.05, [0, 2.35, 2.2], [0, 0.2, -0.8], 50, 5.6);
  const PX = [-0.52, -0.22, 0.22, 0.52];
  let pr = [];
  const drop = (k, x, z, s) => {
    const c = next(k);
    c.p.set(x * 2.4, 1.2, 2.2);
    c.q.copy(flat(0.6, true));
    c.s = 1.3;
    pose(c, x, z, { s, y: 0.06 + free * 0.006 });
    pr.push(c);
    slam(c, { dur: 0.32, arc: 0.3 });
    return c;
  };
  on(at('pairs', 4) - 0.28, () => {
    pr = [];
    drop('S7', -0.15, -0.22, 1.6);
  });
  on(at('pairs', 4) - 0.14, () => drop('S7', 0.15, -0.22, 1.6));
  on(at('pairs', 6) - 0.1, () =>
    pr.forEach((c, i) => {
      c.tp.x = [-0.42, -0.2][i];
      c.tp.z = -0.22;
      c.ts = 1.4;
    }),
  );
  on(at('pairs', 7) - 0.1, () => drop('S8', 0.14, -0.22, 1.4));
  on(at('pairs', 7) + 0.06, () => drop('S8', 0.36, -0.22, 1.4));
  on(at('pairs', 11) - 0.05, () => {
    pr.forEach((c) => (c.tglow = 1));
    W.sfx('bid');
  });
  add('tractor', window.TRACTOR, at('pairs', 9) - 0.05, D.points.t - 0.02, {
    k: 'none',
    fn: (e, t) => {
      const k = ease((t - at('pairs', 9)) / 0.5);
      e.style.transform = `translate(${-190 + 360 * k}px,${Math.sin(t * 34) * 1.6}px) rotate(${Math.sin(t * 27) * 0.8}deg)`;
    },
  });
  // 11 points
  on(D.points.t - 0.05, () => {
    clear();
  });
  shot(D.points.t - 0.05, [0, 2.35, 2.2], [0, 0.2, -0.8], 50, 5.6);
  const PC = [
    ['S5', -0.52, 0],
    ['D10', 0, 0.16],
    ['CK', 0.52, 0.32],
  ];
  let pc = [];
  PC.forEach(([k, x, d], i) =>
    on(at('points', 1) - 0.2 + d, () => {
      if (!i) pc = [];
      const c = next(k);
      c.p.set(x, 1.3, 2.2);
      c.q.copy(flat(0.5, true));
      c.s = 1.3;
      pose(c, x, -0.24, { s: 1.08, r: (1 - i) * 0.05 });
      pc.push(c);
      slam(c, { dur: 0.32, arc: 0.3 });
    }),
  );
  [
    [0, 7, '+5'],
    [1, 8, '+10'],
    [2, 10, '+10'],
  ].forEach(([i, w, s]) => {
    on(at('points', w) - 0.03, () => {
      pc[i].tglow = 1;
      W.sfx('clink', i + 1);
    });
    add('plus', s, at('points', w) - 0.03, D.eighty.t - 0.05, {
      k: 'pop',
      pos: () => {
        const [a, b] = W.project(PC[i][1], 0.06, -0.76);
        return [a, b];
      },
    });
  });
  // 12 eighty: the jug
  on(D.eighty.t - 0.05, () => {
    clear();
    W.points = W.shown = 0;
  });
  shot(D.eighty.t - 0.05, [0.62, 1.05, 0.5], [0.94, 0.42, -2.2], 40, 5);
  const E0 = at('eighty', 4) - 0.1,
    E1 = at('eighty', 7) + 0.35;
  on(E0 - 0.5, () => {
    W.setPoints(80);
    if (W.pour) W.pour.dur = (E1 - E0 + 0.5) / 1.02;
  });
  add('jug', '', D.eighty.t, D.level.t - 0.05, {
    k: 'fade',
    fn: (e, t) => {
      const n = Math.round(cl(W.shown / 80) * 16) * 5;
      if (e.n !== n) {
        e.n = n;
        e.innerHTML = `<b>${n}</b> / 80`;
      }
      e.classList.toggle('full', n >= 80);
    },
  });
  on(E1 + 0.05, () => W.sfx('win'));
  // 13 level up
  on(D.level.t - 0.05, () => {
    clear();
    fans(6);
    W.points = W.shown = 35;
    W.pour = null;
  });
  shot(D.level.t - 0.05, [0, 1.5, 2.0], [0, 0.55, -2.1], 50, 6.2);
  const RK = '2 3 4 5 6 7 8 9 10 J Q K A'.split(' '),
    R1 = at('level', 7),
    R2 = at('level', 14),
    R3 = D.level.end;
  add('ranks', RK.map((r) => `<i>${r}</i>`).join(''), D.level.t + 0.1, D.app.t - 0.25, {
    k: 'fade',
    fn: (e, t) => {
      const n = t < R1 ? 0 : t < R1 + 0.6 ? 1 : 1 + Math.floor(cl((t - R1 - 0.6) / (R2 - R1 - 0.6)) * 11);
      [...e.children].forEach((c, i) => {
        c.className = i < n ? 'was' : i === n ? 'on' : '';
      });
    },
  });
  on(R1, () => {
    W.sfx('clink', 2);
    W.hop(W.pets[2], 1.4);
  });
  for (let i = 1; i < 11; i++) sfx(R1 + 0.6 + ((R2 - R1 - 0.6) * i) / 11, 'tap');
  on(R2, () => {
    W.sfx('win');
    W.hop(W.pets[2], 1.5);
    W.mood(2, 1);
  });
  on(R1 + 0.5, () => {
    W.bathe(2);
    if (W.pour) W.pour.dur = 2.3;
  });
  // 14 app
  on(D.app.t - 0.25, () => {
    clear();
    fans(8);
  });
  shot(D.app.t - 0.25, [0, 1.95, 5.2], [0, 0.72, -2.2], 52, 7.5);
  add('app', window.APP_HTML, D.app.t - 0.25, 999, {
    k: 'none',
    fn: (e, t) => {
      const a = D.app.t,
        S = (q, k, dy = 40) => {
          const x = e.querySelector(q);
          x.style.opacity = cl(k * 1.6);
          x.style.transform = `translateY(${(1 - back(k)) * dy}px)`;
        };
      e.querySelector('.veil').style.opacity = ease((t - a + 0.25) / 0.3);
      S('.q', (t - a + 0.15) / 0.35);
      S('.phone', (t - a - 0.05) / 0.5, 90);
      S('.row', (t - at('app', 3) + 0.1) / 0.4, 60);
      [
        ['.c1', 8],
        ['.c2', 10],
        ['.c3', 13],
      ].forEach(([q, w]) => S(q, (t - at('app', w)) / 0.3, 16));
      const f = Math.max(0, Math.round((t - a + 0.25) * 30)),
        im = e.querySelector('.phone img');
      const src = window.CAST[Math.min(window.CAST.length - 1, f)];
      if (im.dataset.s !== src) {
        im.dataset.s = src;
        im.src = src;
        window.WAIT = im.decode().catch(() => {});
      }
    },
  });
  // ---- captions
  const cap = document.createElement('div');
  cap.id = 'cap';
  ui.append(cap);
  const chunks = [];
  for (const l of V) {
    let cur = null;
    l.say.forEach((w, i) => {
      const s = D[l.id].t + l.words[i][0],
        e = D[l.id].t + l.words[i][1];
      if (!cur) chunks.push((cur = { id: l.id, w: [] }));
      cur.w.push([w, s, e]);
      const n = cur.w.reduce((a, x) => a + x[0].length + 1, 0),
        nx = l.say[i + 1];
      if (/[.,?!]$/.test(w) || (nx && n + nx.length > 17)) cur = null;
    });
  }
  chunks.forEach((c, i) => {
    c.t0 = c.w[0][1] - 0.05;
    c.t1 = chunks[i + 1] ? Math.min(chunks[i + 1].w[0][1] - 0.05, D[c.id].end + 0.12) : D[c.id].end;
  });
  let lastCap = '';
  ev.sort((a, b) => a.t - b.t);
  let ei = 0;
  const nightAt = (t) =>
      t < D.trump.t ? 0 : t < D.level.t ? 0.5 * cl((t - D.trump.t) / (D.level.t - D.trump.t)) : 0.5 + 0.5 * io((t - D.level.t - 0.6) / 3),
    aN = W.applyNight.bind(W);
  window.film = (t, dt, draw) => {
    W.filmT = t;
    while (ei < ev.length && ev[ei].t <= t) {
      try {
        ev[ei].f();
      } catch (e) {
        console.error('event ' + ev[ei].t.toFixed(2) + ' ' + e.stack);
      }
      ei++;
    }
    W.night = W.nightTo = nightAt(t);
    aN(false);
    W.fade = 1;
    W.update(dt);
    for (const o of els) {
      const live = t >= o.t0 && t < o.t1;
      o.e.style.display = live ? '' : 'none';
      if (!live) continue;
      o.fn?.(o.e, t);
      let tr = '';
      if (o.pos) {
        const [x, y] = o.pos();
        tr = `translate(${x}px,${y}px) translate(-50%,-50%) `;
      }
      if (o.k === 'pop') {
        const k = (t - o.t0) / 0.28;
        o.e.style.opacity = cl(k * 3);
        o.e.style.transform = `${tr}scale(${0.6 + 0.4 * back(k)})`;
      } else if (o.k === 'fade') {
        o.e.style.opacity = cl((t - o.t0) / 0.2);
        if (tr) o.e.style.transform = tr;
      }
    }
    const c = chunks.find((c) => t >= c.t0 && t < c.t1),
      h = c
        ? c.w.map(([w, s], i) => `<span class="${t >= s - 0.03 && !(c.w[i + 1] && t >= c.w[i + 1][1] - 0.03) ? 'on' : ''}">${w}</span>`).join(' ')
        : '';
    if (h !== lastCap) cap.innerHTML = lastCap = h;
    cap.className = c ? 'c-' + c.id : '';
    if (draw) W.render();
  };
})();
