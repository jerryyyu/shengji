// Screenshots of the screens a design-token change touches, and a per-pixel
// colour diff of two such sets. A token PR that claims to change nothing
// visible shows it here: every pixel of every screen within ΔE2000 2.
//
//   [ONLY=<regex>] node scripts/token_shots.mjs capture <dist dir> <out dir>
//   node scripts/token_shots.mjs diff <before dir>[,<dir>…] <after dir>[,<dir>…] [--max 2] [--marks <dir>]
//
// `capture` serves the built app (vite preview of <dist dir>) and drives it
// with the e2e suite's scripted socket and API routes, so no game server is
// needed. Each screen is taken at 375×667, 667×375 and 1440×900 under Reduce
// Motion, with the page clock paused and every running animation finished (or, if
// it loops, held at its start), so two captures of the same build match.
// `diff` compares same-named PNGs in a real browser (canvas pixels averaged
// over 3×3 so gradient dithering is not read as change, sRGB to CIELAB) and exits 1 when any pixel's ΔE2000 exceeds --max. Given two or more
// captures a side, a pixel's ΔE is the least over every before × after pair,
// so a pixel the page itself draws unsteadily does not count; --marks writes
// each failing screen with its failing pixels painted magenta.
import { spawn } from "node:child_process";
import fs from "node:fs";
import net from "node:net";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { launch, sleep } from "../e2e/lib.mjs";
import { base, fakeSocketScript, push } from "../e2e/fake.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const WEB = path.dirname(HERE);
const [mode, a, b] = process.argv.slice(2);
const only = process.env.ONLY ? new RegExp(process.env.ONLY) : null;
const opt = (name, dflt) => { const i = process.argv.indexOf(`--${name}`); return i > 0 ? process.argv[i + 1] : dflt; };

const SIZES = { port: { w: 375, h: 667, touch: true }, land: { w: 667, h: 375, touch: true }, desk: { w: 1440, h: 900, touch: false } };
const T0 = Date.UTC(2026, 11, 1, 12, 0, 0);
const YOU = "Swift Crane";
const presence = { type: "presence", tables: 3, playing: 7, waiting: 0, ranked: 2, casual: 1 };
const result = { attacker_points: 50, kitty_points: 15, kitty_cards: ["S5", "H10", "D3", "D4", "C6", "C7", "S8", "H9"], winner_team: 1,
  level_change: 1, next_banker: 3, new_levels: ["2", "3"], games_won: [0, 0], point_scored: false, game_over: false };
const plays3 = { leader: 1, plays: [{ seat: 1, cards: ["HA"] }, { seat: 2, cards: ["H5"] }, { seat: 3, cards: ["H9"] }] };
const ranked = (over = {}) => {
  const s = base({ matched: true, ranked: true, trick: plays3, turn: 0, ...over }, { banker: 0 });
  s.players[0].turn_deadline = over.deadline ?? 30;
  return s;
};

/** A signed-in iOS device account, so Me shows its account rows; the Collection is on. */
async function signedIn(page) {
  await page.addInitScript(`window.Capacitor = { isNativePlatform: () => true, getPlatform: () => "ios", isPluginAvailable: () => true,
    registerPlugin: (n) => new Proxy({}, { get: (_, m) => () => Promise.resolve(n === "ShengjiKeychain" && m === "get" ? { value: "e2e-token" } : undefined) }) };`);
  const user = { name: YOU, email: "", picture: null, display_name: YOU, name_shown: YOU, rounds_played: 14, linked: false };
  const stats = { name: YOU, rating: 1012, rank: null, rounds: 14, provisional: true, levels_per_round: 0.2, won_pct: 50,
    history: [1000, 1012], recent_games: [], visible: true };
  const json = (body, status = 200) => (r) => r.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
  await page.route("**/api/**", json({ detail: "none" }, 404));
  await page.route("**/api/auth/config", json({ google_client_id: null, device_accounts: true, collection: true }));
  await page.route("**/api/me", json({ detail: "no" }, 401));
  await page.route("**/api/auth/device", json({ user }));
  await page.route("**/api/me/stats", json(stats));
}

/** name → how to reach it: [frames the socket sends first, url, steps on the page]. */
const SCREENS = {
  home: { first: [presence], url: "", go: async (p) => { await p.waitForSelector(".play-main"); } },
  table: { first: [presence], url: "", go: async (p) => {
    await p.waitForSelector(".play-main");
    await p.click(".play-main");
    await sleep(300);
    const frames = JSON.parse(fs.readFileSync(path.join(WEB, "src/queue/fixtures/table_frames.json"), "utf8"));
    const f = frames.find((x) => x.queue_state.table === null && !x.queue_state.duo && !x.party);
    const t0 = T0 / 1000;
    const fix = (o) => JSON.parse(JSON.stringify(o).replaceAll("<code0>", "4N5Z").replace(/"P\d"/g, `"${YOU}"`)
      .replaceAll("10060.0", String(t0 + 55)).replaceAll("10030.0", String(t0 + 25)).replaceAll("10000.0", String(t0 - 5)));
    for (const frame of [fix(f.queue_state), fix(f.table)]) await push(p, frame);
    await p.waitForSelector(".tp-primary");
  } },
  sheet: { first: [ranked()], url: "", go: async (p) => {
    await p.waitForSelector(".table-screen .hud-more-btn");
    await p.click(".hud-more-btn");
    await p.waitForSelector(".hud-menu-row.leave");
    await p.click(".hud-menu-row.leave");
    await p.waitForSelector(".leave-sheet-leave");
  } },
  store: { first: [presence], url: "#/collection", go: async (p) => { await p.waitForSelector(".coll-page"); } },
  menu: { first: [ranked()], url: "", go: async (p) => {
    await p.waitForSelector(".table-screen .hud-more-btn");
    await p.click(".hud-more-btn");
    await p.waitForSelector(".hud-menu-row.leave");
  } },
  me: { first: [presence], url: "#/me", go: async (p) => {
    const row = p.locator("text=Delete account");
    await row.waitFor();
    await row.scrollIntoViewIfNeeded();
  } },
  timer: { first: [ranked({ deadline: 4 })], url: "", go: async (p) => { await p.waitForSelector(".timer-ring.low"); } },
  buttons: { first: [base({ phase: "round_end", turn: null, trick: null, attacker_points: 50, hand: [], round_result: result }, { banker: 1 })],
    url: "", go: async (p) => { await p.waitForSelector(".round-end .btn"); } },
};

const freePort = () => new Promise((res) => { const s = net.createServer(); s.listen(0, "127.0.0.1", () => { const p = s.address().port; s.close(() => res(p)); }); });

/** Holds the page still: finite animations end, loops wait at their start, the caret hides. */
const still = (p) => p.evaluate(() => {
  for (const an of document.getAnimations()) {
    const t = an.effect?.getComputedTiming?.();
    if (t && Number.isFinite(t.endTime)) an.finish(); else { an.pause(); an.currentTime = 0; }
  }
  document.documentElement.style.caretColor = "transparent";
});

async function capture(dist, out) {
  fs.mkdirSync(out, { recursive: true });
  const port = await freePort();
  const srv = spawn(path.join(WEB, "node_modules/.bin/vite"), ["preview", "--outDir", path.resolve(dist), "--port", String(port), "--strictPort", "--host", "127.0.0.1"],
    { cwd: WEB, stdio: "ignore", detached: true });
  const url = `http://127.0.0.1:${port}/`;
  try {
    for (let i = 0; i < 100; i++) { try { if ((await fetch(url)).ok) break; } catch { /* not yet */ } await sleep(200); }
    const browser = await launch();
    let bad = 0;
    for (const [name, s] of Object.entries(SCREENS)) {
      for (const [size, d] of Object.entries(SIZES)) {
        if (only && !only.test(`${name}-${size}`)) continue;
        const ctx = await browser.newContext({ viewport: { width: d.w, height: d.h }, deviceScaleFactor: 2, colorScheme: "dark",
          hasTouch: d.touch, isMobile: d.touch, reducedMotion: "reduce" });
        const page = await ctx.newPage();
        page.setDefaultTimeout(10000);
        await page.clock.install({ time: T0 });
        await page.addInitScript(`for (const [k, v] of Object.entries(${JSON.stringify({ "shengji.coach": "off", "shengji.muted": "1",
          "shengji.name": YOU, "shengji.nameChosen": "1", "shengji.automated": "1" })})) { try { localStorage.setItem(k, v); } catch {} }`);
        await signedIn(page);
        await page.addInitScript(fakeSocketScript(s.first));
        try {
          await page.goto(url + s.url);
          await s.go(page);
          await sleep(1200);
          await page.clock.pauseAt(T0 + 60_000);
          await still(page);
          await sleep(200);
          await page.screenshot({ path: path.join(out, `${name}-${size}.png`) });
        } catch (e) {
          bad++;
          console.error(`${name}-${size}: ${String(e.message).split("\n")[0]}`);
        }
        await ctx.close();
      }
    }
    await browser.close();
    console.log(`captured ${Object.keys(SCREENS).length * Object.keys(SIZES).length - bad} screens into ${out}`);
    return bad ? 1 : 0;
  } finally {
    try { process.kill(-srv.pid, "SIGTERM"); } catch { /* gone */ }
  }
}

/** Runs in the page: ΔE2000 of two same-sized PNGs (data URLs); counts pixels over `max`. */
function deltaE(srcsA, srcsB, max) {
  const load = (src) => new Promise((res, rej) => { const im = new Image(); im.onload = () => res(im); im.onerror = rej; im.src = src; });
  const px = (im) => { const c = new OffscreenCanvas(im.width, im.height); const g = c.getContext("2d"); g.drawImage(im, 0, 0);
    return g.getImageData(0, 0, im.width, im.height); };
  const lin = (c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
  const f = (t) => (t > 0.008856 ? Math.cbrt(t) : 7.787 * t + 16 / 116);
  const lab = (r, g, b) => {
    r = lin(r / 255); g = lin(g / 255); b = lin(b / 255);
    const X = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047, Y = 0.2126 * r + 0.7152 * g + 0.0722 * b, Z = (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883;
    const fx = f(X), fy = f(Y), fz = f(Z);
    return [116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)];
  };
  const rad = Math.PI / 180;
  const de = ([L1, a1, b1], [L2, a2, b2]) => {
    const C1 = Math.hypot(a1, b1), C2 = Math.hypot(a2, b2), Cm = (C1 + C2) / 2;
    const G = 0.5 * (1 - Math.sqrt(Cm ** 7 / (Cm ** 7 + 25 ** 7)));
    const a1p = (1 + G) * a1, a2p = (1 + G) * a2;
    const C1p = Math.hypot(a1p, b1), C2p = Math.hypot(a2p, b2);
    const h1p = (Math.atan2(b1, a1p) / rad + 360) % 360, h2p = (Math.atan2(b2, a2p) / rad + 360) % 360;
    const dLp = L2 - L1, dCp = C2p - C1p;
    let dh = h2p - h1p;
    if (C1p * C2p === 0) dh = 0; else if (dh > 180) dh -= 360; else if (dh < -180) dh += 360;
    const dHp = 2 * Math.sqrt(C1p * C2p) * Math.sin((dh / 2) * rad);
    const Lm = (L1 + L2) / 2, Cmp = (C1p + C2p) / 2;
    let hm;
    if (C1p * C2p === 0) hm = h1p + h2p; else if (Math.abs(h1p - h2p) <= 180) hm = (h1p + h2p) / 2;
    else hm = h1p + h2p < 360 ? (h1p + h2p + 360) / 2 : (h1p + h2p - 360) / 2;
    const T = 1 - 0.17 * Math.cos((hm - 30) * rad) + 0.24 * Math.cos(2 * hm * rad) + 0.32 * Math.cos((3 * hm + 6) * rad) - 0.2 * Math.cos((4 * hm - 63) * rad);
    const dth = 30 * Math.exp(-(((hm - 275) / 25) ** 2)), RC = 2 * Math.sqrt(Cmp ** 7 / (Cmp ** 7 + 25 ** 7));
    const SL = 1 + (0.015 * (Lm - 50) ** 2) / Math.sqrt(20 + (Lm - 50) ** 2), SC = 1 + 0.045 * Cmp, SH = 1 + 0.015 * Cmp * T;
    const RT = -Math.sin(2 * dth * rad) * RC;
    return Math.sqrt((dLp / SL) ** 2 + (dCp / SC) ** 2 + (dHp / SH) ** 2 + RT * (dCp / SC) * (dHp / SH));
  };
  return Promise.all([...srcsA, ...srcsB].map(load)).then((ims) => {
    const ia = ims.slice(0, srcsA.length), ib = ims.slice(srcsA.length);
    const [w, h] = [ia[0].width, ia[0].height];
    const odd = ims.find((im) => im.width !== w || im.height !== h);
    if (odd) return { size: `${w}x${h} vs ${odd.width}x${odd.height}` };
    // each image is box-averaged over 3×3 before comparing (as S-CIELAB filters before ΔE):
    // a gradient's dithering moves single pixels by a level or two, which is noise, not colour
    const smooth = (img) => {
      const { width: W, height: H, data: d } = img;
      const out = new Uint8ClampedArray(d.length);
      for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) {
        let r = 0, g = 0, b = 0, n = 0;
        for (let dy = -1; dy <= 1; dy++) { const yy = y + dy; if (yy < 0 || yy >= H) continue;
          for (let dx = -1; dx <= 1; dx++) { const xx = x + dx; if (xx < 0 || xx >= W) continue;
            const j = (yy * W + xx) * 4; r += d[j]; g += d[j + 1]; b += d[j + 2]; n++; } }
        const i = (y * W + x) * 4; out[i] = r / n; out[i + 1] = g / n; out[i + 2] = b / n; out[i + 3] = 255;
      }
      return { width: W, height: H, data: out };
    };
    const As = ia.map(px).map(smooth), Bs = ib.map(px).map(smooth), A = As[0];
    const cache = new Map();
    const labOf = (d, i) => { const k = (d[i] << 16) | (d[i + 1] << 8) | d[i + 2]; let v = cache.get(k); if (!v) { v = lab(d[i], d[i + 1], d[i + 2]); cache.set(k, v); } return v; };
    const same = (x, y, i) => x[i] === y[i] && x[i + 1] === y[i + 1] && x[i + 2] === y[i + 2];
    let over = 0, worst = 0, changed = 0, box = null;
    const mark = new Uint8ClampedArray(A.data);
    for (let i = 0; i < A.data.length; i += 4) {
      // a pixel's difference is the least over every before × after pair: a pixel the
      // page draws differently from one capture to the next (an SVG figure's
      // antialiasing, a blur) counts only when no pair of captures agrees
      let e = Infinity;
      for (const P of As) for (const Q of Bs) {
        if (e === 0) break;
        e = same(P.data, Q.data, i) ? 0 : Math.min(e, de(labOf(P.data, i), labOf(Q.data, i)));
      }
      if (e === 0) continue;
      changed++;
      if (e > worst) worst = e;
      if (e > max) {
        over++;
        const x = (i / 4) % A.width, y = Math.floor(i / 4 / A.width);
        box = box ? [Math.min(box[0], x), Math.min(box[1], y), Math.max(box[2], x), Math.max(box[3], y)] : [x, y, x, y];
        mark[i] = 255; mark[i + 1] = 0; mark[i + 2] = 255; mark[i + 3] = 255;
      }
    }
    let marks = null;
    if (over) {
      const c = new OffscreenCanvas(A.width, A.height);
      c.getContext("2d").putImageData(new ImageData(mark, A.width, A.height), 0, 0);
      return c.convertToBlob().then((bl) => bl.arrayBuffer()).then((buf) => {
        let s = ""; const u = new Uint8Array(buf); for (let j = 0; j < u.length; j += 0x8000) s += String.fromCharCode(...u.subarray(j, j + 0x8000));
        marks = btoa(s);
        return { over, worst, changed, box, marks };
      });
    }
    return { over, worst, changed, box, marks };
  });
}

async function diff(listA, listB) {
  const dirsA = listA.split(","), dirsB = listB.split(",");
  const dirA = dirsA[0];
  const max = Number(opt("max", "2"));
  const marks = opt("marks", null);
  if (marks) fs.mkdirSync(marks, { recursive: true });
  const names = fs.readdirSync(dirA).filter((n) => n.endsWith(".png")).sort();
  const browser = await launch();
  const page = await (await browser.newContext()).newPage();
  await page.setContent("<!doctype html><title>diff</title>");
  await page.addScriptTag({ content: `window.deltaEInPage = ${deltaE.toString()};` });
  let fail = 0;
  const rows = [];
  for (const n of names) {
    const missing = [...dirsA, ...dirsB].filter((d) => !fs.existsSync(path.join(d, n)));
    if (missing.length) { rows.push(`${n}: missing in ${missing.join(", ")}`); fail++; continue; }
    const uri = (p) => `data:image/png;base64,${fs.readFileSync(p).toString("base64")}`;
    const r = await page.evaluate(([x, y, m]) => window.deltaEInPage(x, y, m),
      [dirsA.map((d) => uri(path.join(d, n))), dirsB.map((d) => uri(path.join(d, n))), max]);
    if (r.size) { rows.push(`${n}: size ${r.size}`); fail++; continue; }
    if (r.over) fail++;
    rows.push(`${n}: ${r.over ? "FAIL" : "ok"}  changed px ${r.changed}, over ΔE ${max}: ${r.over}, worst ΔE ${r.worst.toFixed(2)}${r.box ? `, box ${r.box.join(",")}` : ""}`);
    if (r.marks && marks) fs.writeFileSync(path.join(marks, n), Buffer.from(r.marks, "base64"));
  }
  await browser.close();
  console.log(rows.join("\n"));
  console.log(fail ? `${fail} of ${names.length} screens differ by more than ΔE ${max}` : `all ${names.length} screens within ΔE ${max}`);
  return fail ? 1 : 0;
}

if (mode === "capture" && a && b) process.exit(await capture(a, b));
else if (mode === "diff" && a && b) process.exit(await diff(a, b));
else { console.error("usage: token_shots.mjs capture <dist> <out> | diff <before> <after> [--max 2] [--marks dir]"); process.exit(2); }
