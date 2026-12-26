// All sound is made here: no samples. Everything routes through small-room reverb.
export class Sound {
  constructor(set) {
    this.set = set;
    this.ready = false;
  }
  start(Ctx = globalThis.AudioContext || globalThis.webkitAudioContext, ctx) {
    if (this.ready || (!Ctx && !ctx)) return;
    const c = (this.c = ctx || new Ctx());
    this.ready = true;
    const G = (v) => {
        const g = c.createGain();
        g.gain.value = v;
        return g;
      },
      cmp = c.createDynamicsCompressor();
    cmp.threshold.value = -16;
    cmp.ratio.value = 4;
    this.out = G(0.9);
    this.out.connect(cmp);
    cmp.connect(c.destination);
    this.sfx = G(1);
    this.amb = G(1);
    this.mus = G(1);
    const ir = c.createBuffer(2, c.sampleRate * 1.1, c.sampleRate);
    for (let k = 0; k < 2; k++) {
      const d = ir.getChannelData(k);
      let lp = 0;
      for (let i = 0; i < d.length; i++) {
        const t = i / d.length;
        lp += (Math.random() * 2 - 1 - lp) * (0.65 - 0.5 * t);
        d[i] = lp * Math.exp(-6.2 * t);
      }
    }
    const rv = (this.rv = c.createConvolver());
    rv.buffer = ir;
    const wet = G(0.2),
      mw = G(0.55);
    this.sfx.connect(this.out);
    this.sfx.connect(wet);
    wet.connect(rv);
    this.mus.connect(this.out);
    this.mus.connect(mw);
    mw.connect(rv);
    rv.connect(this.out);
    this.amb.connect(this.out);
    const n = (this.noise = c.createBuffer(1, c.sampleRate * 3, c.sampleRate)),
      d = n.getChannelData(0);
    for (let i = 0; i < d.length; i++) d[i] = Math.random() * 2 - 1;
    // rain: a broad hiss, a lower roof patter, both drifting slowly
    this.rain = G(0);
    this.rain.connect(this.amb);
    for (const [t, f, q, v] of [
      ['bandpass', 3600, 0.35, 0.02],
      ['bandpass', 1050, 0.45, 0.075],
      ['lowpass', 300, 0.4, 0.07],
    ]) {
      const s = this.loop(),
        b = this.filt(t, f, q),
        g = G(v),
        l = c.createOscillator(),
        a = G(v * 0.3);
      s.playbackRate.value = 0.8 + Math.random() * 0.4;
      l.frequency.value = 0.07 + Math.random() * 0.1;
      l.connect(a);
      a.connect(g.gain);
      l.start();
      s.connect(b);
      b.connect(g);
      g.connect(this.rain);
    }
    this.strings = {};
    this.apply();
    this.next = c.currentTime + 2.5;
    this.step = 4;
    this.dripAt = c.currentTime + 1;
    this.critAt = c.currentTime + 1;
    this.birdAt = c.currentTime + 1;
    this.night = { rain: 1, clear: 0, dawn: 0 };
  }
  apply() {
    if (!this.ready) return;
    const t = this.c.currentTime,
      s = this.set;
    this.sfx.gain.setTargetAtTime((s.sound / 100) * 1.1, t, 0.05);
    this.amb.gain.setTargetAtTime(s.weather / 100, t, 0.1);
    this.mus.gain.setTargetAtTime((s.music / 100) * 0.8, t, 0.1);
  }
  loop() {
    const s = this.c.createBufferSource();
    s.buffer = this.noise;
    s.loop = true;
    s.start(0, Math.random() * 2);
    return s;
  }
  filt(t, f, q = 1) {
    const b = this.c.createBiquadFilter();
    b.type = t;
    b.frequency.value = f;
    b.Q.value = q;
    return b;
  }
  pan(x, to) {
    const p = this.c.createStereoPanner();
    p.pan.value = Math.max(-0.8, Math.min(0.8, x / 3));
    p.connect(to || this.sfx);
    return p;
  }
  burst(type, f, q, v, dur, o = {}) {
    const c = this.c,
      t = (o.at || c.currentTime) + (o.d || 0),
      s = c.createBufferSource(),
      b = this.filt(type, f, q),
      g = c.createGain();
    s.buffer = this.noise;
    s.playbackRate.value = o.rate || 1;
    if (o.f2) b.frequency.exponentialRampToValueAtTime(o.f2, t + dur);
    g.gain.setValueAtTime(0, t);
    g.gain.linearRampToValueAtTime(v, t + (o.a || 0.001));
    g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
    s.connect(b);
    b.connect(g);
    g.connect(o.to || this.pan(o.x || 0));
    s.start(t, Math.random() * 2.5, dur + 0.1);
  }
  tone(f, v, dur, o = {}) {
    const c = this.c,
      t = (o.at || c.currentTime) + (o.d || 0),
      s = c.createOscillator(),
      g = c.createGain();
    s.type = o.type || 'sine';
    s.frequency.setValueAtTime(f, t);
    if (o.f2) s.frequency.exponentialRampToValueAtTime(o.f2, t + (o.sweep || dur));
    g.gain.setValueAtTime(0, t);
    g.gain.linearRampToValueAtTime(v, t + (o.a || 0.002));
    g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
    s.connect(g);
    g.connect(o.to || this.pan(o.x || 0));
    s.start(t);
    s.stop(t + dur + 0.05);
  }
  // plucked silk string, Karplus-Strong with a soft finger and a wooden body
  string(m) {
    if (this.strings[m]) return this.strings[m];
    const sr = this.c.sampleRate,
      f = 440 * 2 ** ((m - 69) / 12),
      n = Math.floor(sr * 3.6),
      b = this.c.createBuffer(1, n, sr),
      d = b.getChannelData(0),
      N = sr / f,
      L = Math.floor(N),
      fr = N - L,
      line = new Float32Array(L + 1);
    let lp = 0,
      mx = 0;
    for (let i = 0; i <= L; i++) {
      lp += (Math.random() * 2 - 1 - lp) * 0.38;
      line[i] = lp;
    }
    const mean = line.reduce((a, x) => a + x, 0) / line.length;
    for (let i = 0; i <= L; i++) line[i] -= mean;
    for (let i = 0; i <= L; i++) line[i] *= Math.sin(Math.PI * Math.min(1, (i / L) * 1.0)) ** 0.3;
    const damp = 0.9966 - Math.max(0, m - 55) * 0.00004;
    let p = 0,
      z = 0,
      bp = 0,
      bl = 0;
    for (let i = 0; i < n; i++) {
      const a = line[p],
        q = line[(p + 1) % (L + 1)],
        y = a * (1 - fr) + q * fr,
        w = (y * 0.62 + z * 0.38) * damp;
      z = y;
      line[p] = w;
      p = (p + 1) % (L + 1);
      bl += (y - bl) * 0.03;
      bp = y * 0.8 + bl * 0.9;
      d[i] = bp * Math.min(1, i / 60) * Math.min(1, (n - i) / 4000);
      mx = Math.max(mx, Math.abs(d[i]));
    }
    for (let i = 0; i < n; i++) d[i] /= mx;
    return (this.strings[m] = b);
  }
  pluck(m, v, at, o = {}) {
    const c = this.c,
      s = c.createBufferSource(),
      g = c.createGain();
    s.buffer = this.string(m);
    g.gain.value = v;
    if (o.slide) {
      s.playbackRate.setValueAtTime(2 ** (o.slide / 12), at);
      s.playbackRate.setTargetAtTime(1, at + 0.06, 0.07);
    }
    if (o.vib) {
      const l = c.createOscillator(),
        a = c.createGain();
      l.frequency.value = 5.2;
      a.gain.setValueAtTime(0, at);
      a.gain.linearRampToValueAtTime(0.0075, at + 0.5);
      l.connect(a);
      a.connect(s.playbackRate);
      l.start(at);
      l.stop(at + 2.5);
    }
    s.connect(g);
    g.connect(o.to || this.mus);
    s.start(at);
  }
  play(n, a) {
    if (!this.ready || this.c.state === 'suspended') return;
    const t = this.c.currentTime,
      r = Math.random,
      x = typeof a === 'number' ? a : 0;
    switch (n) {
      case 'deal':
        this.burst('bandpass', 3400 + r() * 900, 1.1, 0.26, 0.07, { x });
        this.burst('highpass', 5000, 0.7, 0.06, 0.03, { d: 0.045, x });
        break;
      case 'dealfar':
        this.burst('bandpass', 2600 + r() * 900, 1.2, 0.055, 0.06, { x });
        break;
      case 'slap':
        this.burst('lowpass', 1500, 0.7, 0.55, 0.055, { x });
        this.burst('bandpass', 2900 + r() * 500, 0.8, 0.34, 0.035, { x });
        this.tone(150, 0.42, 0.1, { f2: 78, x });
        this.burst('highpass', 4200, 0.5, 0.07, 0.1, { d: 0.012, x });
        break;
      case 'slapsoft':
        this.burst('lowpass', 1700, 0.7, 0.34, 0.045, { x });
        this.burst('bandpass', 3000 + r() * 600, 0.9, 0.13, 0.03, { x });
        break;
      case 'sweep':
        this.burst('bandpass', 1500, 0.9, 0.16, 0.34, { a: 0.1, f2: 3600 });
        break;
      case 'pile':
        this.burst('lowpass', 1100, 0.7, 0.22, 0.06, { x });
        this.tone(120, 0.14, 0.07, { f2: 80, x });
        break;
      case 'lift':
        this.burst('bandpass', 3600 + r() * 700, 1.8, 0.16, 0.034);
        break;
      case 'drop':
        this.burst('bandpass', 2500, 1.8, 0.13, 0.036);
        break;
      case 'clink': {
        const f = { 1: 1240, 2: 860, 3: 610 }[a] * (1 + r() * 0.02),
          X = { 1: 2, 2: 0, 3: -2 }[a];
        [
          [1, 0.13, 0.16],
          [2.71, 0.075, 0.09],
          [4.9, 0.04, 0.05],
          [7.3, 0.02, 0.03],
        ].forEach(([k, v, d]) => this.tone(f * k, v, d, { x: X }));
        this.tone(170, 0.2, 0.06, { f2: 90, x: X });
        this.burst('lowpass', 900, 0.7, 0.12, 0.03, { x: X });
        break;
      }
      case 'pour':
      case 'pourpet': {
        const D = a || 1,
          pet = n === 'pourpet',
          s = this.loop(),
          b = this.filt('bandpass', pet ? 1500 : 900, 0.9),
          g = this.c.createGain();
        g.gain.setValueAtTime(0, t);
        g.gain.linearRampToValueAtTime(pet ? 0.055 : 0.045, t + 0.15);
        g.gain.setValueAtTime(pet ? 0.055 : 0.045, t + D);
        g.gain.linearRampToValueAtTime(0, t + D + 0.15);
        if (!pet) b.frequency.linearRampToValueAtTime(1700, t + D);
        s.connect(b);
        b.connect(g);
        g.connect(this.sfx);
        s.stop(t + D + 0.3);
        for (let i = 0; i < D * 34; i++) {
          const u = r() * D,
            f = (pet ? 700 : 520 + (700 * u) / D) * (1 + r() * 0.9);
          this.tone(f, 0.018 + r() * 0.032, 0.03 + r() * 0.05, { d: 0.08 + u, f2: f * (1.25 + r() * 0.5), x: 1 });
        }
        break;
      }
      case 'glass':
        [
          [1, 0.16, 0.9],
          [2.32, 0.07, 0.6],
          [4.25, 0.035, 0.35],
        ].forEach(([k, v, d]) => this.tone(1480 * k, v, d, { x: 1.3 }));
        break;
      case 'cup':
        [
          [1, 0.13, 0.3],
          [2.6, 0.06, 0.16],
          [5.1, 0.03, 0.08],
        ].forEach(([k, v, d]) => this.tone((960 + r() * 60) * k, v, d, { x }));
        break;
      case 'paper':
        this.burst('bandpass', 700, 0.8, 0.3, 0.09, { x: 2 });
        this.burst('bandpass', 2400, 0.9, 0.1, 0.16, { x: 2, a: 0.02 });
        break;
      case 'potdown':
        this.tone(520, 0.1, 0.12, { x: 1.6 });
        this.tone(1390, 0.05, 0.06, { x: 1.6 });
        this.tone(140, 0.22, 0.08, { f2: 85, x: 1.6 });
        break;
      case 'empty':
        for (let i = 0; i < 26; i++) {
          const u = r() * 0.8,
            f = 1100 - u * 700 + r() * 300;
          this.tone(f, 0.03, 0.05, { d: u, f2: f * 1.3, x: 1 });
        }
        this.burst('bandpass', 1000, 0.8, 0.05, 0.8, { a: 0.1 });
        break;
      case 'no':
        this.tone(196, 0.22, 0.09, { type: 'triangle', f2: 150 });
        this.tone(174, 0.2, 0.11, { type: 'triangle', f2: 130, d: 0.1 });
        break;
      case 'tap':
        this.tone(640, 0.1, 0.05, { f2: 480 });
        this.burst('bandpass', 1900, 2, 0.08, 0.02);
        break;
      case 'bid':
        [62, 69, 74].forEach((m, i) => this.pluck(m, 0.34, t + i * 0.07, { to: this.sfx }));
        break;
      case 'win':
        [62, 66, 69, 74, 78, 81].forEach((m, i) => this.pluck(m, 0.36, t + i * 0.11, { to: this.sfx }));
        break;
      case 'lose':
        [69, 64, 62, 57].forEach((m, i) => this.pluck(m, 0.32, t + i * 0.21, { to: this.sfx }));
        break;
      case 'thunder': {
        const s = this.loop(),
          b = this.filt('lowpass', 190, 0.4),
          g = this.c.createGain(),
          T = t + 0.9 + r() * 0.8;
        g.gain.setValueAtTime(0, t);
        g.gain.setValueAtTime(0, T);
        g.gain.linearRampToValueAtTime(0.55, T + 0.12);
        g.gain.exponentialRampToValueAtTime(0.18, T + 0.8);
        g.gain.linearRampToValueAtTime(0.3, T + 1.2);
        g.gain.exponentialRampToValueAtTime(0.001, T + 4.6);
        b.frequency.setValueAtTime(260, T);
        b.frequency.exponentialRampToValueAtTime(70, T + 4);
        s.connect(b);
        b.connect(g);
        g.connect(this.amb);
        s.stop(T + 5);
        break;
      }
    }
  }
  // Called every frame: weather and the slow tune.
  tick(night) {
    if (!this.ready || this.c.state === 'suspended') return;
    const c = this.c,
      t = c.currentTime,
      r = Math.random;
    this.night = night;
    this.rain.gain.setTargetAtTime(night.rain, t, 1.5);
    if (t > this.dripAt) {
      this.dripAt = t + (0.25 + r() * 1.1) / (0.35 + night.rain);
      if (night.rain + night.clear * 0.4 > 0.1) {
        const f = 900 + r() * 1500;
        this.tone(f, 0.018 + r() * 0.02, 0.06, { f2: f * 1.5, sweep: 0.05, x: r() * 5 - 2.5, to: this.pan(r() * 5 - 2.5, this.amb) });
      }
    }
    if (t > this.critAt && night.clear > 0.2) {
      this.critAt = t + 0.55 + r() * 1.3;
      const p = this.pan(r() * 4 - 2, this.amb),
        f = 4100 + r() * 300;
      for (let i = 0; i < 5; i++) this.tone(f, 0.017 * night.clear, 0.035, { d: i * 0.052, a: 0.008, to: p });
    }
    if (t > this.birdAt && night.dawn > 0.4) {
      this.birdAt = t + 1 + r() * 2.6;
      const p = this.pan(r() * 5 - 2.5, this.amb),
        f = 2600 + r() * 1400,
        k = (2 + r() * 4) | 0;
      for (let i = 0; i < k; i++)
        this.tone(f * (1 + r() * 0.2), 0.05 * night.dawn, 0.09, { d: i * 0.12, f2: f * (r() < 0.5 ? 1.35 : 0.8), a: 0.012, to: p });
    }
    while (t > this.next - 0.3) {
      // D pentatonic, wandering in short phrases with long breaths
      const S = [50, 52, 54, 57, 59, 62, 64, 66, 69, 71, 74],
        q = 0.62;
      if (this.left > 0) {
        this.left--;
        this.step += [-2, -1, -1, 1, 1, 2, 0][(r() * 7) | 0];
        if (this.step < 1) this.step = 2;
        if (this.step > 9) this.step = 7;
        const m = S[this.step];
        this.pluck(m, 0.2 + r() * 0.08, this.next, { slide: r() < 0.22 ? -2 : 0, vib: r() < 0.3 });
        if (r() < 0.16) this.pluck(m - 12, 0.13, this.next + 0.015);
        this.next += q * [1, 1, 1.5, 2, 0.5][(r() * 5) | 0];
      } else {
        const root = [38, 45, 43][(r() * 3) | 0];
        this.pluck(root, 0.2, this.next);
        this.left = (4 + r() * 5) | 0;
        this.next += q * (r() < 0.5 ? 2 : 4);
        if (r() < 0.5) this.next += q * 6;
      }
    }
  }
}
