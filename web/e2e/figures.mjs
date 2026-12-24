// A companion at the table is the figure the Collection shows, measured in a
// real browser on the real app: for every look, the account wears it, the
// Collection's stage draws it, and a table seats it (a scripted socket); the
// table's figure has the stage's shapes, paints and textures, every one and
// no other (no figure wears a team's colour), and drawn at one size the two
// are the same picture. Reduce Motion holds both still in idle. On the home
// felt your own figure walks toward a tap at each corner, side and the
// middle, under the cards; it never covers a hand and never stands where a
// card lies or the win tag shows, through the loop, its walks and resizes,
// and it walks back to its spot, on three phones, an iPad and a desktop, in
// Chromium and WebKit.
//   node e2e/figures.mjs [look-regex]   ("home" runs the home felt alone)
import { webkit } from "playwright-core";
import { DEVICES, Report, launch, open, scenario, sleep, until } from "./lib.mjs";
import { base, fakeSocketScript, pl } from "./fake.mjs";

const only = process.argv[2] ? new RegExp(process.argv[2]) : null;
const rep = new Report("figures", { partial: !!only });
const LAMB = "com.jerryyu.shengji.companion.lamb", PANDA = "com.jerryyu.shengji.companion.panda";
const LOOKS = {
  tractor: ["red", "green", "blue", "yellow", "orange", "jade", "porcelain", "ink"],
  bun: ["plain", "custard", "taro", "peach"], chick: ["yellow", "cream", "cocoa", "ink"],
  sparrow: ["tree", "java", "snow", "oriole"], lamb: ["newyear", "jade", "ink", "lacquer"],
  panda: ["classic", "russet", "ink", "gilded"],
};
const home = !only || only.test("home");
const all = Object.entries(LOOKS).flatMap(([k, cs]) => cs.map((c) => `${k}/${c}`)).filter((l) => !only || only.test(l));
const product = (look) => ({ lamb: LAMB, panda: PANDA })[look.split("/")[0]] ?? null;
const user = (look) => ({
  name: "Jerry Yu", email: "j@x", picture: null, display_name: null, name_shown: "Jerry", rounds_played: 40,
  ranked_wins: 2000, ranked_games: 300, look, companions: "individual", products: [LAMB, PANDA], features: { collection: true },
  looks: all.concat(Object.entries(LOOKS).flatMap(([k, cs]) => cs.map((c) => `${k}/${c}`))).filter((v, i, a) => a.indexOf(v) === i)
    .map((id) => ({ id, unlocked: true, needs: null, product: product(id) })),
});
let wearing = all[0];
async function setup(page) {
  await page.route("**/api/**", (r) => r.fulfill({ status: 404, json: { detail: "none" } }));
  await page.route("**/api/auth/config", (r) => r.fulfill({ json: { google_client_id: "test.apps", device_accounts: false, collection: true } }));
  await page.route("**/api/me", (r) => r.fulfill({ json: user(wearing) }));
}

/** In the page: the figure `sel`'s shapes, its id taken out, whether anything of a team is on it, and its
 *  picture drawn at 176 px, as RGBA bytes in base64. */
const read = (page, sel) => page.evaluate(async ([sel]) => {
  const live = document.querySelector(sel);
  const team = /cmp-(us|them)/.test(live.getAttribute("class") ?? "") || live.querySelector('[class*="cmp-team"]') !== null;
  const svg = live.cloneNode(true);
  // the table keeps the shadow on the felt, outside the drawing (Shade.tsx); the stage's is in it
  for (const el of svg.querySelectorAll(".cmp-shadow, [id^='shadow-'], [id^='contact-']")) el.remove();
  const id = /url\(#[a-z]+-([A-Za-z0-9]+)\)/.exec(svg.innerHTML)?.[1] ?? "";
  const norm = svg.innerHTML.split(id).join("ID");
  const doc = new DOMParser().parseFromString(`<svg xmlns="http://www.w3.org/2000/svg">${norm}</svg>`, "image/svg+xml");
  const shapes = [...doc.documentElement.querySelectorAll("*")].map((el) =>
    `${el.tagName} ${[...el.attributes].map((a) => `${a.name}=${a.value}`).sort().join(" ")}`);
  svg.setAttribute("width", "176"); svg.setAttribute("height", "176");
  svg.removeAttribute("class"); svg.removeAttribute("style");
  svg.setAttribute("xmlns", "http://www.w3.org/2000/svg");
  const img = new Image();
  img.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(svg.outerHTML);
  await img.decode();
  const c = document.createElement("canvas"); c.width = 176; c.height = 176;
  const g = c.getContext("2d"); g.drawImage(img, 0, 0, 176, 176);
  const px = g.getImageData(0, 0, 176, 176).data;
  let s = ""; for (let i = 0; i < px.length; i += 8192) s += String.fromCharCode(...px.subarray(i, i + 8192));
  return { shapes, px: btoa(s), n: svg.querySelectorAll("*").length, team };
}, [sel]);

/** In the page, the home felt now, in px from the felt's corner: the figure's box (its drawing), whether it is
 *  walking, the hands' cards, the played cards lying still and the win tag as shown (both only while a trick is
 *  won, when every card of it lies at its play), and the felt's size. */
const homeNow = (page) => page.evaluate(() => {
  const felt = document.querySelector(".lobby-preview"), fig = document.querySelector(".home-cmp svg.cmp");
  const walk = document.querySelector(".home-cmp .char-walk");
  if (!felt) return { missing: true };
  const f = felt.getBoundingClientRect();
  const rel = (el) => { const r = el.getBoundingClientRect(); return [r.left - f.left, r.top - f.top, r.right - f.left, r.bottom - f.top]; };
  const shown = (el) => { for (let e = el; e && e !== felt; e = e.parentElement) if (Number(getComputedStyle(e).opacity) < 0.02) return false; return true; };
  const won = felt.querySelector(".lp-stage")?.getAttribute("data-phase") === "won";
  // a trick's cards lie still once every flight and lift has ended
  const still = won && [...felt.querySelectorAll(".lp-trick *")].every((el) => !el.getAnimations().some((x) => x.playState === "running"));
  return {
    missing: !fig, w: f.width, h: f.height, fig: fig ? rel(fig) : null, size: fig ? Number(fig.getAttribute("width")) : 0,
    walking: !!walk && walk.getAnimations().some((x) => x.playState === "running"),
    hands: [...felt.querySelectorAll(".lp-fan .card")].map(rel),
    lying: still ? [...felt.querySelectorAll(".lp-flip .card")].filter(shown).map(rel) : [],
    tag: still ? [...felt.querySelectorAll(".win-tag.shown")].map(rel) : [],
  };
});
const meet = (a, b, slack = 0.5) => a[0] < b[2] - slack && b[0] < a[2] - slack && a[1] < b[3] - slack && b[1] < a[3] - slack;
const mid = (b) => ({ x: (b[0] + b[2]) / 2, y: (b[1] + b[3]) / 2 });
const fmt = (b) => b.map(Math.round).join(",");

/** The lying boxes seen on a felt laid out at `n`'s size (cards lie elsewhere once it is resized). */
const lyingAt = (lying, n) => {
  const k = `${Math.round(n.w)}x${Math.round(n.h)}`;
  if (!lying.has(k)) lying.set(k, []);
  return lying.get(k);
};
/** How many lying boxes have been seen, at every size. */
const lyingSeen = (lying) => [...lying.values()].reduce((t, l) => t + l.length, 0);

/** What a figure box `fig` covers that it never may (a hand, the felt's edge), and at rest, also what it may
 *  not stand on (a played card where it lies, the win tag), from the lying boxes seen at that size. */
function clashes(n, fig, rest, lying) {
  const bad = [];
  if (fig[0] < -0.5 || fig[1] < -0.5 || fig[2] > n.w + 0.5 || fig[3] > n.h + 0.5) bad.push(`outside the felt at ${fmt(fig)}`);
  for (const h of n.hands) if (meet(fig, h)) { bad.push(`a hand's card at ${fmt(fig)}`); break; }
  if (rest) for (const l of lyingAt(lying, n)) if (meet(fig, l)) { bad.push(`${rest} on a lying card or tag ${fmt(l)} at ${fmt(fig)}`); break; }
  return bad;
}

/** Sample the home felt every `every` ms, for `ms` or until `during` ends: what it covers (a hand at any time; where
 *  cards lie, each moment it stands still), the lying boxes `lying` gathered along, and how many samples drew it. */
async function sampleHome(page, ms, lying, during = null, every = 30) {
  const bad = new Set();
  const rests = [];
  let seen = 0, stop = false, last = null, size = "", sized = 0;
  const sampling = (async () => {
    const t0 = Date.now();
    while (!stop && Date.now() - t0 < ms) {
      const n = await homeNow(page);
      const here = n.w ? lyingAt(lying, n) : [];
      for (const b of (n.lying ?? []).concat(n.tag ?? [])) if (!here.some((l) => l.every((v, i) => Math.abs(v - b[i]) < 1))) here.push(b);
      // the felt laid out anew is measured on its next frames: a sample within 200 ms of a size change is skipped
      const now = `${n.w}x${n.h}`;
      if (now !== size) { size = now; sized = Date.now(); last = null; }
      if (!n.missing && Date.now() - sized > 200) {
        seen++;
        // a stand is two samples alike with no walk running
        const standing = !n.walking && last && n.fig.every((v, i) => Math.abs(v - last[i]) < 0.5);
        for (const x of clashes(n, n.fig, false, lying)) bad.add(x);
        if (standing) rests.push([n, n.fig]);
        last = n.fig;
      }
      await sleep(every);
    }
  })();
  if (during) { await during(); stop = true; }
  await sampling;
  // its stands checked against every place a card was seen lying, through the whole run
  for (const [n, fig] of rests) for (const x of clashes(n, fig, "stood", lying)) bad.add(x);
  return Object.assign([...bad], { seen, rests: rests.length });
}

/** Wait until the figure stands (no walk running, its box unmoved), up to `ms`; its box then. */
async function settle(page, ms = 4000) {
  const t0 = Date.now();
  let last = null;
  while (Date.now() - t0 < ms) {
    const n = await homeNow(page);
    if (!n.missing && !n.walking && last && n.fig.every((v, i) => Math.abs(v - last[i]) < 0.5)) return n;
    last = n.missing ? null : n.fig;
    await sleep(60);
  }
  return homeNow(page);
}

/** The felt's five places a finger taps (share across, share down), and what each must do to the figure's
 *  middle: come nearer the tap, and for the corners and sides, get there (rise toward a top corner; end on the
 *  tap's side of the felt). */
const TAPS = [["top-left", 0.06, 0.08], ["centre", 0.5, 0.5], ["top-right", 0.94, 0.08], ["middle-left", 0.06, 0.5], ["middle-right", 0.94, 0.5]];
function wentToward(where, n0, n1, tap) {
  const a = mid(n0.fig), b = mid(n1.fig);
  const d0 = Math.hypot(a.x - tap.x, a.y - tap.y), d1 = Math.hypot(b.x - tap.x, b.y - tap.y);
  const s = n1.size;
  const fails = [];
  // the middle may be under the cards, where it does not stand: there it need only come nearer
  if (d1 > d0 - (where === "centre" ? 2 : Math.min(8, d0 * 0.2)) && d0 > s) fails.push(`no nearer (${Math.round(d0)} -> ${Math.round(d1)} px)`);
  if (where.startsWith("top") && !(b.y < n1.h / 2)) fails.push(`middle at ${Math.round(b.y)} of ${Math.round(n1.h)}, not in the top half`);
  if (where !== "centre" && Math.sign(b.x - n1.w / 2) !== Math.sign(tap.x - n1.w / 2)) fails.push(`middle at ${Math.round(b.x)} of ${Math.round(n1.w)}, on the other side`);
  return fails.length ? `${where}: ${fails.join("; ")}` : null;
}

/** Touch taps on the felt, as a finger lands them, in Chromium and WebKit at three iPhones, an iPad and a
 *  desktop: each of the five places walks the figure toward it and leaves it standing clear (off the hands,
 *  never where a card lies), every sample of the loop and the walks keeps off the hands, it is back at its
 *  spot soon after, the felt (not a card) takes every tap, the figure is drawn beneath the cards, and a tap on
 *  it plays its special. */
async function homeTouch(opts, browsers) {
  for (const [engine, b] of browsers) {
    for (const device of ["phone-port-se", "phone-port", "phone-port-max", "ipad", "desktop"]) {
      const page = await open(b, device, { fakeSocket: fakeSocketScript([]), ...opts });
      await scenario(rep, `home felt: touch taps walk it (${engine} ${device})`, page, async () => {
        await until(page, () => document.querySelector(".home-cmp svg.cmp") !== null, { timeout: 8000 });
        const lying = new Map();
        // the loop whole first, idle (its strolls included), so every place a card lies has been seen
        const idle = await sampleHome(page, 12500, lying);
        await rep.check(`${engine} ${device}: home felt: through the loop idle it keeps off the hands and stands where no card lies`,
          idle.seen >= 100 && idle.rests > 10 && lyingSeen(lying) >= 8 && !idle.length ? null
            : `drawn ${idle.seen}, stood ${idle.rests}, lying boxes ${lyingSeen(lying)}; ${idle.slice(0, 3).join(" | ")}`, page);
        const z = await page.evaluate(() => {
          const cmp = document.querySelector(".home-cmp"), stage = document.querySelector(".lp-stage");
          const order = cmp.compareDocumentPosition(stage) & Node.DOCUMENT_POSITION_FOLLOWING;
          const zs = [...document.querySelectorAll(".lp-x, .lp-fan, .lp-chip")].map((e) => Number(getComputedStyle(e).zIndex) || 0);
          return { cmp: getComputedStyle(cmp).zIndex, before: !!order, least: Math.min(...zs), same: cmp.parentElement === stage.parentElement };
        });
        await rep.check(`${engine} ${device}: home felt: the figure is drawn beneath the cards and the tag`,
          z.cmp === "0" && z.before && z.same && z.least >= 0 ? null : JSON.stringify(z), page);
        const f = await page.locator(".lobby-preview").boundingBox();
        const bad = [];
        let back = null;
        // its spot, where it stands before the first tap
        await settle(page);
        const spot = await page.evaluate(() => document.querySelector(".home-cmp .char-walk").style.transform);
        // a finger where the device has one, else the mouse
        const touch = DEVICES[device].touch;
        const tapAt = (x, y) => (touch ? page.touchscreen.tap(x, y) : page.mouse.click(x, y));
        const walks = await sampleHome(page, 60000, lying, async () => {
          for (const [where, sx, sy] of TAPS) {
            const tap = { x: f.width * sx, y: f.height * sy };
            const x = f.x + tap.x, y = f.y + tap.y;
            const hit = await page.evaluate(([x, y]) => document.elementFromPoint(x, y)?.closest(".home-cmp") !== null, [x, y]);
            const n0 = await settle(page);
            await tapAt(x, y);
            await sleep(300);
            const n1 = await settle(page, 3500);
            if (!hit) bad.push(`${where}: the tap did not land on the felt`);
            const why = wentToward(where, n0, n1, tap);
            if (why) bad.push(why);
          }
          // its walk back: it stands, then is back at its spot soon after
          const away = await settle(page);
          const t0 = Date.now();
          await until(page, () => document.querySelector(".home-cmp .char-walk").getAnimations().some((x) => x.playState === "running"),
            { timeout: 9000, every: 50 }).catch(() => {});
          const leaves = Date.now() - t0;
          await until(page, (spot) => {
            const walk = document.querySelector(".home-cmp .char-walk");
            return walk.style.transform === spot && !walk.getAnimations().some((x) => x.playState === "running");
          }, { arg: spot, timeout: 9000, every: 50 }).catch(() => {});
          back = { leaves, ms: Date.now() - t0, at: await settle(page, 500), away };
        });
        await rep.check(`${engine} ${device}: home felt: a touch tap at each of five places walks the figure toward it and leaves it standing clear`,
          bad.length ? bad.join(" | ") : null, page);
        await rep.check(`${engine} ${device}: home felt: walking under the cards it never covers a hand, and every stand is where no card lies`,
          walks.length ? walks.slice(0, 3).join(" | ") : null, page);
        // three seconds standing (and the stage's 0.4 s clock), then its walk back, at most 3 s
        await rep.check(`${engine} ${device}: home felt: it sets off back to its spot within 4 s of standing (${back?.leaves} ms) and is there by 7 s (${back?.ms} ms)`,
          back && back.leaves <= 4000 && back.ms <= 7000 && back.at.fig ? null : `leaves after ${back?.leaves} ms, back after ${back?.ms} ms`, page);
        const fig = await page.locator(".home-cmp .coll-figure").boundingBox();
        await tapAt(fig.x + fig.width / 2, fig.y + fig.height / 2);
        await until(page, () => document.querySelector(".home-cmp svg.cmp")?.getAttribute("data-pose") === "react", { timeout: 3000 }).catch(() => {});
        const pose = await page.evaluate(() => document.querySelector(".home-cmp svg.cmp")?.getAttribute("data-pose"));
        await rep.check(`${engine} ${device}: home felt: a touch tap on the Lamb plays its special`, pose === "react" ? null : `pose ${pose}`, page);
        if (process.env.HOME_SHOTS) await page.locator(".lobby-preview").screenshot({ path: `${process.env.HOME_SHOTS}/home-${engine}-${device}.png` });
      });
      await page.context().close();
    }
  }
}

/** The home felt laid out anew mid-walk, at a size with no felt and back, and under Reduce Motion. */
async function homeFelt(opts) {
  wearing = "lamb/newyear";
  const rs = await open(browser, "phone-port", { fakeSocket: fakeSocketScript([]), ...opts });
  await scenario(rep, "home felt: resized", rs, async () => {
    await rs.setViewportSize({ width: 430, height: 940 });
    await until(rs, () => document.querySelector(".home-cmp svg.cmp") !== null, { timeout: 8000 });
    const lying = new Map();
    await sampleHome(rs, 12500, lying);
    let bad = await sampleHome(rs, 6000, lying, async () => {
      const f = await rs.locator(".lobby-preview").boundingBox();
      await rs.mouse.click(f.x + f.width * 0.06, f.y + f.height * 0.08);
      await sleep(450);
      await rs.setViewportSize({ width: 390, height: 844 });
      await sleep(2000);
      await rs.setViewportSize({ width: 375, height: 667 });
      await sleep(3000);
    });
    await rep.check("home felt: resized from 430x940 to 390x844 mid-walk and on to 375x667, it keeps off the hands and stands where no card lies",
      bad.seen >= 50 && bad.rests > 5 && !bad.length ? null : `drawn ${bad.seen}, stood ${bad.rests}; ${bad.slice(0, 3).join(" | ")}`, rs);
    await rs.setViewportSize({ width: 844, height: 390 });
    await sleep(600);
    const gone = await rs.evaluate(() => document.querySelector(".home-cmp svg.cmp") === null);
    bad = await sampleHome(rs, 3000, new Map(), async () => { await rs.setViewportSize({ width: 390, height: 844 }); await sleep(3000); });
    // back upright it must be drawn again: an absent figure is a failure, not a pass
    const back = await rs.evaluate(() => document.querySelector(".home-cmp svg.cmp") !== null);
    await rep.check("home felt: after a size with no felt and back, it is drawn again, off the hands",
      gone && back && bad.seen >= 20 && !bad.length ? null : `gone ${gone}; back ${back}; drawn in ${bad.seen} samples; ${bad.slice(0, 3).join(" | ")}`, rs);
  });
  await rs.context().close();
  // tapped as it crosses where cards lie, it walks off them at once and stands where it may: the Panda sent
  // diagonally toward the top right from its spot, tapped the moment its box is over a lying card
  wearing = "panda/classic";
  const cr = await open(browser, "phone-port", { fakeSocket: fakeSocketScript([]), ...opts });
  await scenario(rep, "home felt: tapped mid-crossing", cr, async () => {
    await until(cr, () => document.querySelector(".home-cmp svg.cmp-panda") !== null, { timeout: 8000 });
    const lying = new Map();
    await sampleHome(cr, 12500, lying);
    const f = await cr.locator(".lobby-preview").boundingBox();
    const tries = [];
    let left = null;
    for (let attempt = 0; attempt < 3 && !left; attempt++) {
      const n0 = await settle(cr);
      await cr.touchscreen.tap(f.x + f.width * 0.92, f.y + f.height * 0.15);
      // the moment it is over a lying card while it walks
      let over = null;
      const t0 = Date.now();
      while (!over && Date.now() - t0 < 3500) {
        const n = await homeNow(cr);
        const c = n.fig && mid(n.fig);
        // its middle well inside a lying card's box, so it is over the card as the tap lands
        if (n.walking && c && lyingAt(lying, n).some((l) => c.x > l[0] + 4 && c.x < l[2] - 4 && c.y > l[1] + 4 && c.y < l[3] - 4)) over = n;
        else await sleep(15);
      }
      if (!over) { tries.push(`attempt ${attempt}: never over a lying card (from ${fmt(n0.fig)})`); await sleep(4500); continue; }
      await cr.touchscreen.tap(f.x + (over.fig[0] + over.fig[2]) / 2, f.y + (over.fig[1] + over.fig[3]) / 2);
      const tapped = Date.now();
      // the tap is the figure's (its special plays); it sets off at once, is off every lying card within 1.5 s, and
      // where it next stands is clear
      let off = null, special = false, moves = null;
      while (Date.now() - tapped < 1500) {
        const n = await homeNow(cr);
        if (moves === null && n.walking) moves = Date.now() - tapped;
        special ||= (await cr.evaluate(() => document.querySelector(".home-cmp svg.cmp")?.getAttribute("data-pose"))) === "react";
        if (n.fig && !lyingAt(lying, n).some((l) => meet(n.fig, l))) { off = Date.now() - tapped; break; }
        await sleep(30);
      }
      const end = await settle(cr, 5000);
      const pose = await cr.evaluate(() => document.querySelector(".home-cmp svg.cmp")?.getAttribute("data-pose"));
      left = { off, end, pose, special, moves, at: fmt(over.fig) };
      console.log(`  crossing: tapped at ${left.at}, special ${special}, walking after ${moves} ms, off after ${off} ms`);
    }
    const stood = left?.end?.fig ? clashes(left.end, left.end.fig, "stood", lying) : ["not drawn"];
    await rep.check("home felt: the Panda tapped as it crosses a lying card plays its special, sets off within 0.3 s, is off the cards within 1.5 s and stands where it may",
      left && left.special && left.moves !== null && left.moves <= 300 && left.off !== null && !stood.length ? null
        : `${tries.join(" | ")} ${left ? `tapped at ${left.at}: special ${left.special}, walking after ${left.moves} ms, off after ${left.off} ms; ${stood.join(" | ")}` : ""}`, cr);
  });
  await cr.context().close();
  wearing = "lamb/newyear";
  // under Reduce Motion it stands still at its spot, and a tap walks it nowhere
  const still = await open(browser, "phone-port", { fakeSocket: fakeSocketScript([]), still: true, ...opts });
  await scenario(rep, "home felt: Reduce Motion", still, async () => {
    await until(still, () => document.querySelector(".home-cmp svg.cmp") !== null, { timeout: 8000 });
    const a = await homeNow(still);
    const f = await still.locator(".lobby-preview").boundingBox();
    await still.mouse.click(f.x + f.width * 0.06, f.y + f.height * 0.08);
    await sleep(1500);
    const b = await homeNow(still);
    await rep.check("home felt: under Reduce Motion a tap on the felt leaves it standing where it was",
      a.fig && b.fig && a.fig.every((v, i) => Math.abs(v - b.fig[i]) < 0.5) && !b.walking ? null : `${a.fig && fmt(a.fig)} -> ${b.fig && fmt(b.fig)}`, still);
  });
  await still.context().close();
}

const browser = await launch();
try {
  const opts = { setup, storage: { "shengji.coach": "off", "shengji.muted": "1", "shengji.companions": "individual" } };
  const coll = await open(browser, "phone-port", { url: "#/collection", fakeSocket: fakeSocketScript([]), ...opts });
  await coll.emulateMedia({ reducedMotion: "reduce" });
  const frame = (look) => base({ players: [0, 1, 2, 3].map((s) => pl(s, { look: s === 0 || s === 2 ? look : null, is_bot: s % 2 === 1,
    controller: s % 2 ? "bot" : "human" })) });
  for (const look of home && only ? [] : all) {
    wearing = look;
    await scenario(rep, `${look} at the table and on the stage`, coll, async () => {
      await coll.reload();
      await until(coll, (k) => document.querySelector(`.char-stage svg.cmp-${k}`) !== null, { arg: look.split("/")[0], timeout: 8000 });
      await sleep(300);
      const stage = await read(coll, ".char-stage svg.cmp");
      const table = await open(browser, "phone-land", { fakeSocket: fakeSocketScript([frame(look)]), ...opts });
      await table.emulateMedia({ reducedMotion: "reduce" });
      await until(table, (k) => document.querySelector(`.tc-move svg.cmp-${k}`) !== null, { arg: look.split("/")[0], timeout: 8000 });
      await sleep(300);
      const seat = await read(table, ".tc-move svg.cmp");
      const missing = stage.shapes.filter((s) => !seat.shapes.includes(s)), extra = seat.shapes.filter((s) => !stage.shapes.includes(s));
      await rep.check(`${look}: the table figure has the stage figure's shapes, paints and textures`,
        missing.length || extra.length ? `missing ${missing.length} (${missing.slice(0, 2).join(" | ")}), extra ${extra.length} (${extra.slice(0, 2).join(" | ")})` : null, table);
      const a = Buffer.from(stage.px, "base64"), b = Buffer.from(seat.px, "base64");
      let diff = 0; for (let i = 0; i < a.length; i++) diff += Math.abs(a[i] - b[i]);
      const mean = diff / a.length;
      await rep.check(`${look}: nothing of a team is drawn on the table's figure or the stage's`, !seat.team && !stage.team ? null : `team marks: table ${seat.team}, stage ${stage.team}`, table);
      await rep.check(`${look}: drawn at one size, the two are the same picture`, mean < 0.5 ? null : `mean channel difference ${mean.toFixed(2)}`, table);
      await table.context().close();
    });
  }
  if (home) {
    await homeFelt(opts);
    const wk = await webkit.launch();
    try { await homeTouch(opts, [["chromium", browser], ["webkit", wk]]); } finally { await wk.close(); }
  }
} finally {
  await browser.close();
}
process.exit(rep.done());
