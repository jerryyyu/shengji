const { chromium } = require('playwright');
const http = require('http'),
  fs = require('fs'),
  path = require('path');
const root = path.join(__dirname, '..');
const MT = {
  '.html': 'text/html',
  '.js': 'text/javascript',
  '.css': 'text/css',
  '.json': 'application/json',
  '.jpg': 'image/jpeg',
  '.png': 'image/png',
  '.bin': 'application/octet-stream',
};
exports.serve = () =>
  new Promise((r) => {
    const s = http
      .createServer((q, a) => {
        const f = path.join(root, decodeURIComponent(q.url.split('?')[0]).replace(/\/$/, '/index.html'));
        fs.readFile(f, (e, d) => {
          if (e) {
            a.writeHead(404);
            return a.end();
          }
          a.writeHead(200, { 'content-type': MT[path.extname(f)] || 'text/plain' });
          a.end(d);
        });
      })
      .listen(0, () => r(s));
  });
exports.open = async (o = {}) => {
  const s = await exports.serve();
  const b = await chromium.launch({ args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'] });
  const c = await b.newContext({
    viewport: { width: o.w || 1280, height: o.h || 720 },
    deviceScaleFactor: o.dpr || 1,
    hasTouch: !!o.touch,
    ignoreHTTPSErrors: true,
    locale: o.locale || 'en-US',
  });
  const p = await c.newPage();
  p.errs = [];
  p.on('console', (m) => {
    if (['error', 'warning'].includes(m.type()) && !/GPU stall|swiftshader/i.test(m.text())) p.errs.push(m.text().slice(0, 600));
  });
  p.on('pageerror', (e) => p.errs.push('PE ' + e.message));
  if (o.store)
    await p.addInitScript((s) => {
      for (const k in s) localStorage.setItem(k, JSON.stringify(s[k]));
    }, o.store);
  await p.goto(`http://localhost:${s.address().port}/?dpr=${o.res || 1}`);
  await p.waitForFunction(() => window.steep && (steep.ready || steep.error), null, { timeout: 60000 });
  return {
    b,
    p,
    s,
    close: async () => {
      await b.close();
      s.close();
    },
  };
};
