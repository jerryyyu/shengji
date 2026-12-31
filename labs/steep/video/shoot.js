// Draws the film frame by frame.  node shoot.js still out res t1,t2,...   |  node shoot.js part dir res k n [t0 t1]   | node shoot.js log
const { open } = require('./page.js'),
  fs = require('fs'),
  X = __dirname + '/';
(async () => {
  const [, , mode, out, res, ...r] = process.argv,
    FPS = 30;
  const x = await open({ w: 540, h: 960, dpr: +(process.env.DPR || 2), res: +res || 0.3, store: { 'steep.set': { quality: 1 } } }),
    p = x.p;
  await p.route('**/_x/**', (q) => {
    const f = X + new URL(q.request().url()).pathname.replace('/_x/', '');
    fs.existsSync(f) ? q.fulfill({ body: fs.readFileSync(f), contentType: 'image/jpeg' }) : q.abort();
  });
  const svg = fs.readFileSync(X + '../../../web/ios/icon/tractor-icon.svg', 'utf8').replace(/id="(bg|m)"/g, 'id="$1"');
  const glyph = svg
    .replace(/id="m"/, 'id="tm"')
    .replace('url(#m)', 'url(#tm)')
    .replace(/id="bg"/, 'id="tbg"')
    .replace(/<rect width="1024" height="1024" fill="url\(#bg\)"\/>/, '');
  const cast = fs.existsSync(X + 'cast.json') ? JSON.parse(fs.readFileSync(X + 'cast.json')) : [];
  await p.evaluate(
    (o) => {
      let a = 7;
      Math.random = () => {
        a |= 0;
        a = (a + 0x6d2b79f5) | 0;
        let t = Math.imul(a ^ (a >>> 15), 1 | a);
        t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
        return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
      };
      Object.assign(window, o);
    },
    {
      VO: JSON.parse(fs.readFileSync(X + 'a.json')),
      FILM_CSS: fs.readFileSync(X + 'film.css', 'utf8'),
      TRACTOR: glyph,
      CAST: cast,
      APP_HTML: `<div class="veil"></div><div class="q">No table tonight?</div><div class="phone"><img></div><div class="row">${svg}<div><b>Sheng Ji – Play Tractor</b><span>App Store · search <em>“Sheng Ji”</em></span></div></div><div class="cs"><div class="c1">It deals</div><div class="c2">Keeps score</div><div class="c3">Bots fill seats</div></div>`,
    },
  );
  await p.addScriptTag({ content: fs.readFileSync(X + 'film.js', 'utf8') });
  await p.evaluate(() => document.fonts.ready);
  const total = await p.evaluate(() => TOTAL),
    N = Math.ceil(total * FPS);
  const step = (i, d) =>
    p.evaluate(
      async ([t, d]) => {
        film(t, 1 / 30, d);
        await window.WAIT;
      },
      [i / FPS, d],
    );
  if (mode === 'log') {
    await p.evaluate((N) => {
      for (let i = 0; i < N; i++) film(i / 30, 1 / 30, false);
    }, N);
    fs.writeFileSync(X + 'sfx.json', JSON.stringify(await p.evaluate(() => ({ TOTAL, LINES, SFX }))));
    console.log('total', total, 'frames', N, 'sfx', await p.evaluate(() => SFX.length));
  } else {
    let want;
    if (mode === 'still') want = r[0].split(',').map((s) => (/^[a-z]/.test(s) ? s : +s));
    if (want) {
      want = await p.evaluate(
        (w) => w.map((s) => (typeof s === 'number' ? s : (([a, b]) => LINES[a].t + (+b || 0) * LINES[a].d)(s.split(':')))),
        want,
      );
      want = want.map((t) => Math.round(t * FPS)).sort((a, b) => a - b);
    }
    const k = +r[0],
      n = +r[1],
      f0 = r[2] ? Math.round(r[2] * FPS) : 0,
      f1 = r[3] ? Math.round(r[3] * FPS) : N;
    if (!want) fs.mkdirSync(out, { recursive: true });
    let j = 0,
      skip = 0;
    for (let i = 0; i < N; i++) {
      const file = want ? `${out}_${String(j).padStart(2, '0')}.png` : `${out}/${String(i).padStart(5, '0')}.jpg`,
        d = want ? want.includes(i) : i >= f0 && i < f1 && i % n === k && !fs.existsSync(file);
      if (!d) {
        skip++;
      }
      if (d) {
        await step(i, true);
        want ? await p.screenshot({ path: file }) : await p.screenshot({ path: file, type: 'jpeg', quality: 96 });
        j++;
        if (want && j === want.length) break;
      } else if (i % 60 === 59 || i === N - 1 || (want ? want.includes(i + 1) : true)) await step(i, false);
      else await step(i, false);
    }
    if (want) console.log(want.map((i) => (i / FPS).toFixed(2)).join(' '));
  }
  console.log('errs', p.errs.slice(0, 6));
  await x.close();
})();
