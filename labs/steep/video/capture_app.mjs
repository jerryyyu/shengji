import fs from 'fs';
import { act } from './drive.mjs';
import { state, open, sleep } from './lib.mjs';
import { createRequire } from 'module';
const { chromium } = createRequire('/tmp/')('playwright');
const O = process.argv[2],
  b = await chromium.launch(),
  p = await open(b, 'phone-land', { storage: { 'shengji.coach': 'off', 'shengji.name': 'You' }, base: 'http://localhost:8000/' });
await sleep(1200);
await p.getByRole('button', { name: 'Play', exact: true }).first().click();
await sleep(1000);
await p.locator('.tp-primary').click();
const T0 = Date.now();
let st;
while (Date.now() - T0 < 70000) {
  st = await state(p).catch(() => null);
  if (/play|trick/i.test(st?.phase || '')) break;
  await act(p).catch(() => {});
  await sleep(150);
}
console.log('play after', Date.now() - T0, st?.phase);
const s = await p.context().newCDPSession(p);
let n = 0;
const log = [];
s.on('Page.screencastFrame', async (f) => {
  fs.writeFileSync(`${O}/${String(n++).padStart(5, '0')}.jpg`, Buffer.from(f.data, 'base64'));
  log.push(f.metadata.timestamp);
  await s.send('Page.screencastFrameAck', { sessionId: f.sessionId }).catch(() => {});
});
await s.send('Page.startScreencast', { format: 'jpeg', quality: 92, maxWidth: 1688, maxHeight: 780 });
const E = Date.now() + 30000;
while (Date.now() < E) {
  await act(p).catch(() => {});
  await sleep(200);
}
fs.writeFileSync(O + '/log.json', JSON.stringify(log));
console.log('frames', n, log.at(-1) - log[0]);
await b.close();
