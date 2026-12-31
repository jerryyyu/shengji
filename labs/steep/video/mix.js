const { open } = require('./page.js'),
  fs = require('fs');
(async () => {
  const S = JSON.parse(fs.readFileSync(__dirname + '/sfx.json')),
    x = await open({ w: 300, h: 300, res: 0.2 }),
    p = x.p;
  await p.evaluate(() => {
    steep.hold = true;
  });
  const seen = {};
  fs.mkdirSync(__dirname + '/ev', { recursive: true });
  for (const [t, n, a] of S.SFX) {
    const arg = typeof a === 'number' && !Number.isInteger(a) && !/pour/.test(n) ? Math.round(a * 2) / 2 : a,
      key = n + '_' + arg;
    const q = seen[key] || 0;
    if (q > 2) continue;
    seen[key] = q + 1;
    const d = await p.evaluate(
      async ([n, a]) => {
        const { Sound } = await import('/js/sound.js');
        const c = new OfflineAudioContext(2, 48000 * 5, 48000);
        Object.defineProperty(c, 'state', { value: 'running' });
        const s = new Sound({ sound: 80, weather: 0, music: 0 });
        s.start(null, c);
        s.play(n, a);
        const b = await c.startRendering(),
          L = b.getChannelData(0),
          R = b.getChannelData(1),
          o = new Int16Array(L.length * 2);
        for (let i = 0; i < L.length; i++) {
          o[2 * i] = Math.max(-1, Math.min(1, L[i])) * 32767;
          o[2 * i + 1] = Math.max(-1, Math.min(1, R[i])) * 32767;
        }
        const u = new Uint8Array(o.buffer);
        let z = '';
        for (let j = 0; j < u.length; j += 8192) z += String.fromCharCode(...u.subarray(j, j + 8192));
        return btoa(z);
      },
      [n, arg ?? undefined],
    );
    fs.writeFileSync(`${__dirname}/ev/${key}_${q}.raw`, Buffer.from(d, 'base64'));
  }
  for (const kind of ['amb'])
    await (async () => {
      const n = await p.evaluate(
        async ([S, kind]) => {
          const { Sound } = await import('/js/sound.js');
          const D = S.TOTAL + 0.2,
            c = new OfflineAudioContext(2, Math.ceil(48000 * D), 48000);
          let T = 0;
          Object.defineProperty(c, 'state', { value: 'running' });
          Object.defineProperty(c, 'currentTime', { get: () => T });
          const s = new Sound({ sound: kind === 'sfx' ? 80 : 0, weather: kind === 'amb' ? 30 : 0, music: kind === 'amb' ? 60 : 0 });
          s.start(null, c);
          if (kind === 'sfx')
            for (const [t, n, a] of S.SFX) {
              T = Math.max(0, t);
              s.play(n, a);
            }
          else {
            const L = S.LINES;
            for (T = 0; T < D; T += 0.05) s.tick({ rain: T < L.level.t ? 1 : 0.1, clear: 0, dawn: T > L.level.end - 1 ? 0.6 : 0 });
          }
          const b = await c.startRendering(),
            L = b.getChannelData(0),
            R = b.getChannelData(1),
            o = new Int16Array(L.length * 2);
          for (let i = 0; i < L.length; i++) {
            o[2 * i] = Math.max(-1, Math.min(1, L[i])) * 32767;
            o[2 * i + 1] = Math.max(-1, Math.min(1, R[i])) * 32767;
          }
          window.PCM = new Uint8Array(o.buffer);
          return PCM.length;
        },
        [S, kind],
      );
      const parts = [];
      for (let i = 0; i < n; i += 3e6)
        parts.push(
          Buffer.from(
            await p.evaluate((i) => {
              const u = PCM.subarray(i, i + 3e6);
              let s = '';
              for (let j = 0; j < u.length; j += 8192) s += String.fromCharCode(...u.subarray(j, j + 8192));
              return btoa(s);
            }, i),
            'base64',
          ),
        );
      fs.writeFileSync(`${__dirname}/${kind}.raw`, Buffer.concat(parts));
    })();
  console.log(p.errs);
  await x.close();
})();
