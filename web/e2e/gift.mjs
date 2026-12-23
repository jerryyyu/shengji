// Winter Pines' gift in a real browser: that the letter, the picture and the
// button fit each screen and stand clear of each other, with the longest names
// the server lets through, before it opens and after; that nothing moves once
// it is at rest; and that Reduce Motion fades. SHOTS=1 keeps a picture of each.
//   node e2e/gift.mjs [device-regex]
import { base, fakeSocketScript, push } from "./fake.mjs";
import { Report, launch, onShow, open, rotate, scenario, shot, sleep, until } from "./lib.mjs";

const only = process.argv[2] ? new RegExp(process.argv[2]) : null;
const rep = new Report("gift", { partial: !!only });
const DEVICES = ["phone-port", "phone-port-se", "phone-port-max", "phone-land-app", "phone-land-se", "ipad11-port", "ipad11-land", "desktop"].filter((d) => !only || only.test(d));
const NAMES = { en: ["Mei", "WWWWWWWWWWWWWWWWWWWW"], "zh-Hans": ["江南第一拖拉机手小王爱打升级到天亮啊啊"], "zh-Hant": ["江南第一拖拉機手小王愛打升級到天亮啊啊啊"] };

const account = (name) => ({
  name: "Ann", email: "ann@x", picture: null, display_name: name, name_shown: name, linked: true, look: "bun/plain", companions: "individual",
  products: [], board: "classic", gift_preview: "parlour", features: { collection: true, boards: true } });
const signedIn = (user) => async (page) => {
  await page.route("**/api/**", (r) => r.fulfill({ status: 404, json: { detail: "none" } }));
  await page.route("**/api/auth/config", (r) => r.fulfill({ json: { google_client_id: "cid", collection: true } }));
  await page.route("**/api/me", (r) => r.fulfill({ json: user }));
};

/** The gift open to be read, by the early look's three taps. */
async function shown(browser, { device, lang = "en", name = "Mei", still = false }) {
  const page = await open(browser, device, { url: "#/collection/parlour", still, storage: { "shengji.language": lang }, setup: signedIn(account(name)), fakeSocket: fakeSocketScript([]) });
  const tile = page.locator(".coll-tile[aria-pressed='true']");
  await tile.waitFor();
  await tile.scrollIntoViewIfNeeded();
  await sleep(300);
  await tile.evaluate((e) => { for (let n = 0; n < 3; n++) e.click(); });
  await page.locator(".gift").waitFor();
  await until(page, () => [...document.querySelectorAll(".gift img")].every((i) => i.complete && i.naturalWidth > 0));
  return page;
}
/** Where the parts stand, in viewport px, but for the letter's own tilt. */
const stands = (page) => page.evaluate(() => {
  const box = (e) => { const b = e.getBoundingClientRect(); return { x: b.left, y: b.top, r: b.right, b: b.bottom }; };
  const at = (sel) => box(document.querySelector(sel));
  /** The highest row of the ribbon's canvas with anything on it. */
  const bowTop = () => {
    const c = document.querySelector('.gift [data-canvas="cloth"]');
    const { data } = c.getContext("2d").getImageData(0, 0, c.width, c.height);
    const row = data.findIndex((v, n) => n % 4 === 3 && v > 40) / 4 / c.width;
    const b = c.getBoundingClientRect();
    return row < 0 ? NaN : b.top + (Math.floor(row) / c.height) * b.height;
  };
  const words = (sel) => { const r = document.createRange(); r.selectNodeContents(document.querySelector(sel)); return box(r); };
  const loose = [...document.querySelectorAll(".gift-card p, .gift-title, .gift-act")].filter((e) => e.scrollWidth > e.clientWidth + 1).map((e) => e.className || e.textContent);
  return { card: at(".gift-card"), bow: { y: bowTop() }, box: at(".gift-box"), title: words(".gift-title"), board: at('.gift [data-part="board"]'), gift: at(".gift"), loose,
    scroll: document.querySelector(".gift-backdrop").scrollHeight - innerHeight };
});
const outside = (d, parts) => Object.entries(parts).filter(([, b]) => b.x < 0 || b.y < 0 || b.r > d.w || b.b > d.h).map(([n, b]) => `${n} is off the screen ${JSON.stringify(b)}`);
const beside = (d) => d.h <= 500;
const moving = (page) => page.evaluate(() => document.getAnimations().filter((a) => a.playState === "running" && a.effect.target.closest(".gift")).length);

/** What is wrong with the closed gift. */
async function closed(page) {
  const s = await stands(page);
  const bad = [await onShow(page, ".gift-act"), await onShow(page, ".gift-x"), ...outside(page.qa.d, { gift: s.gift, card: s.card })];
  // the letter may lie over the sky, never on the bow
  if (Number.isNaN(s.bow.y)) bad.push("no ribbon is drawn");
  if (!beside(page.qa.d) && s.card.b > s.bow.y + 2) bad.push(`the letter reaches ${Math.round(s.card.b - s.bow.y)}px over the bow`);
  if (s.card.x < s.gift.x || s.card.r > s.gift.r) bad.push("the letter is wider than its card");
  if (s.loose.length || s.scroll > 0) bad.push(JSON.stringify([s.loose, s.scroll]));
  return bad;
}
/** And with the open one. */
async function opened(page) {
  const { title, board } = await stands(page);
  const over = beside(page.qa.d) ? 0 : title.b - board.y - 14;
  return [await onShow(page, ".gift-act"), ...outside(page.qa.d, { title, board }), over > 0 ? `the title reaches ${Math.round(over)}px over the board` : null];
}

async function gift(browser, { device, lang, name }) {
  const page = await shown(browser, { device, lang, name });
  const what = `${device} ${lang} ${name.length > 5 ? "the longest name" : name}`;
  const keep = (as) => (process.env.SHOTS ? shot(page, `gift-${device}-${lang}-${name.length}-${as}`) : null);
  await scenario(rep, what, page, async () => {
    await rep.check(`${what}: the letter, the box and Open fit and stand clear`, await closed(page), page);
    await keep("closed");
    await page.locator(".gift-act").click();
    await sleep(3500);
    await rep.check(`${what}: open, its title and the way to the Collection fit`, await opened(page), page);
    await keep("open");
  });
  await page.context().close();
}

/** How many frames the page asks for in 300 ms, and how wide each canvas of the gift is. */
const working = (page) => page.evaluate(async () => {
  const ask = window.requestAnimationFrame;
  let asked = 0;
  window.requestAnimationFrame = (f) => { asked++; return ask.call(window, f); };
  await new Promise((r) => setTimeout(r, 300));
  window.requestAnimationFrame = ask;
  return { asked, widths: [...document.querySelectorAll(".gift canvas")].map((c) => c.width) };
});
/** What the open gift's canvases and parts show, and where its scene lies in its box, as one string. */
const picture = (page) => page.evaluate(() => JSON.stringify([
  (([s, b]) => [s.left - b.left, s.top - b.top, s.width, s.height].map((v) => v.toFixed(1)))([".gift-scene", ".gift-box"].map((q) => document.querySelector(q).getBoundingClientRect())),
  ...[...document.querySelectorAll(".gift canvas")].map((c) => (c.width ? c.toDataURL() : "")),
  ...[...document.querySelectorAll(".gift [data-part]")].map((e) => { const s = getComputedStyle(e); return [e.dataset.part, s.transform, s.opacity]; })]));

/** The gift closed and asked for again. */
async function again(page) {
  await page.locator(".gift-x").click();
  await page.locator(".gift").waitFor({ state: "detached" });
  await page.locator(".coll-tile[aria-pressed='true']").evaluate((e) => { for (let n = 0; n < 3; n++) e.click(); });
  await page.locator(".gift-act").waitFor();
  await sleep(150);
}
/** Left or turned on the way, it stands open as one that opened by itself there. */
async function interrupted(browser, device, turned) {
  const page = await shown(browser, { device });
  await scenario(rep, `${device} interrupted`, page, async () => {
    const whole = async () => { await page.locator(".gift-act").click(); await sleep(3500); return picture(page); };
    const upright = await whole();
    await again(page);
    await page.locator(".gift-act").click();
    await sleep(600);
    await page.evaluate(() => window.__qa.setHidden(true));
    await sleep(100);
    await page.evaluate(() => window.__qa.setHidden(false));
    await sleep(100);
    await rep.check(`${device}: left as it opens, it is open on return`, await picture(page) === upright ? null : "another picture", page);
    await again(page);
    await page.locator(".gift-act").click();
    await sleep(600);
    await rotate(page, turned);
    const after = await picture(page);
    await again(page);
    await rep.check(`${device}: turned as it opens, it is open as ${turned} has it`, after === await whole() ? null : "another picture", page);
    await rotate(page, device);
    await rep.check(`${device}: turned back once open, it is as it was there`, await picture(page) === upright ? null : "another picture", page);
  });
  await page.context().close();
}

/** Stood open by a tap at any moment, it is the gift that opened by itself. */
async function anyMoment(browser, device) {
  const page = await shown(browser, { device });
  await scenario(rep, `${device} stood open`, page, async () => {
    await page.locator(".gift-act").click();
    await sleep(3500);
    const whole = await picture(page);
    const bad = [];
    for (const ms of [0, 120, 400, 800, 950, 1000, 1300, 1900, 2500, 3100]) {
      await again(page);
      await page.evaluate(async (at) => {
        const tap = () => document.querySelector(".gift-act").click();
        tap();
        await new Promise((r) => setTimeout(r, at));
        tap();
        await new Promise((r) => requestAnimationFrame(() => setTimeout(r, 60)));
      }, ms);
      if (await picture(page) !== whole) bad.push(ms);
    }
    await rep.check(`${device}: stood open at any moment it is the same open gift`, bad.length ? `not at ${bad} ms` : null, page);
    const { asked, widths } = await working(page);
    await rep.check(`${device}: open, it draws no more frames and holds two canvases`, asked === 0 && widths.filter(Boolean).length === 2 ? null : JSON.stringify([asked, widths]), page);
  });
  await page.context().close();
}

/** A tap partway stands it open; then the snow stops, and the button leads on. */
async function hurried(browser, device) {
  const page = await shown(browser, { device });
  await scenario(rep, `${device} at rest`, page, async () => {
    await page.locator(".gift-act").click();
    await sleep(500);
    await page.locator(".gift-act").click({ force: true });
    await sleep(400);
    const title = await page.locator(".gift-title").evaluate((e) => getComputedStyle(e).opacity);
    await rep.check(`${device}: a tap while it opens stands it open`, title === "1" ? null : title, page);
    await sleep(10_500);
    const left = await moving(page);
    await rep.check(`${device}: once the snow has fallen nothing moves`, left === 0 ? null : String(left), page);
    await page.locator(".gift-act").click();
    await rep.check(`${device}: the way to the Collection closes it`, (await page.locator(".gift").count()) === 0 ? null : "still there", page);
  });
  await page.context().close();
}

async function still(browser, device) {
  const page = await shown(browser, { device, still: true });
  await scenario(rep, `${device} Reduce Motion`, page, async () => {
    const before = await moving(page);
    await page.locator(".gift-act").click();
    await sleep(900);
    const seen = await page.evaluate(() => ["gift-title", "gift-scene"].map((c) => getComputedStyle(document.querySelector(`.${c}`)).opacity).join());
    const now = [before, seen, await moving(page)];
    await rep.check(`${device}: Reduce Motion fades it open, with no snow`, now.join() === "0,1,1,0" ? null : JSON.stringify(now), page);
  });
  await page.context().close();
}

const RESULT = { attacker_points: 50, kitty_points: 15, kitty_cards: ["S5", "H10", "D3", "D4", "C6", "C7", "S8", "H9"], winner_team: 0,
  ranks_gained: 1, new_levels: ["3", "2"], next_banker: 2, banker_team_won: false, point_scored: false, game_over: false };
/** The gift's own moment: a round played to its end, then Leave, and Play is calm again. Told once, it is not shown twice. */
async function moment(browser, device) {
  let me = { ...account("Mei"), gift_waiting: "parlour", gift_id: "one", products: ["com.jerryyu.shengji.board.winter"], gift_preview: undefined };
  let told = 0;
  const page = await open(browser, device, { storage: { "shengji.language": "en", "shengji.coach": "off", "shengji.heard": "1" }, fakeSocket: fakeSocketScript([]), setup: async (p) => {
    await signedIn(me)(p);
    await p.route("**/api/me", (r) => r.fulfill({ json: me }));
    await p.route("**/api/store/gift-seen", (r) => { told++; me = { ...me, gift_waiting: undefined, gift_id: undefined }; return r.fulfill({ json: me }); });
  } });
  const play = async () => {
    await push(page, base({}));
    await page.locator(".table-screen").waitFor();
    await push(page, base({ phase: "round_end", turn: null, trick: null, attacker_points: 50, hand: [], round_result: RESULT }));
    await page.getByRole("button", { name: "Leave game" }).click();
    await sleep(200);
    await push(page, { type: "left" });
    await sleep(3500);
    return page.locator(".gift").count();
  };
  await scenario(rep, `${device} after a round`, page, async () => {
    await sleep(3000);
    const before = await page.locator(".gift").count();
    const first = await play();
    if (process.env.SHOTS) await shot(page, `gift-${device}-moment`);
    if (first) await page.locator(".gift-x").click();
    const seen = [before, first, await play(), told];
    await rep.check(`${device}: it shows once a round was played and Play is calm, and once only`, seen.join() === "0,1,0,1" ? null : JSON.stringify(seen), page);
  });
  await page.context().close();
}

const LETTERS = Object.entries(NAMES).flatMap(([lang, names]) => names.map((name) => ({ lang, name })));
const browser = await launch();
try {
  for (const device of DEVICES) for (const letter of LETTERS) await gift(browser, { device, ...letter });
  for (const device of DEVICES.slice(0, 1)) { await moment(browser, device); await hurried(browser, device); await anyMoment(browser, device); await interrupted(browser, device, "phone-land-app"); await still(browser, device); }
} finally {
  await browser.close();
}
process.exit(rep.done());
