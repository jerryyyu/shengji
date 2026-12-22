// A table board in a real browser, on the build that carries the stand-in
// board (VITE_BOARD_STAND_IN=1; run.mjs makes it apart from web/dist): where
// its art and widgets stand on each table, that a tap on one plays it and
// nothing else, that every card and control still wins its own tap, that a
// table at rest animates nothing of the board's, and the Collection's
// Boards. SHOTS=1 keeps a picture of each.
//   node e2e/boards.mjs [device-regex]
import { Report, launch, open, scenario, shot, sleep, until } from "./lib.mjs";
import { base, fakeSocketScript, plays, push } from "./fake.mjs";

const only = process.argv[2] ? new RegExp(process.argv[2]) : null;
const rep = new Report("boards", { partial: !!only });
const wanted = (d) => !only || only.test(d);
const TABLES = ["phone-land-app", "phone-land", "phone-land-se", "phone-port", "ipad11-land", "ipad-mini-port", "desktop"].filter(wanted);
const PAGES = ["phone-port", "phone-port-se", "ipad11-land"].filter(wanted);
const PRODUCT = "com.jerryyu.shengji.board.newyear";

const account = (board, boards = true) => ({
  name: "Ann", email: "ann@x", picture: null, display_name: null, name_shown: "Ann", linked: true, look: "bun/plain",
  companions: "individual", products: [PRODUCT], features: { collection: true, ...(boards ? { boards } : {}) }, ...(boards ? { board } : {}) });
const signedIn = (user) => async (page) => {
  let me = user;
  await page.route("**/api/**", (r) => r.fulfill({ status: 404, json: { detail: "none" } }));
  await page.route("**/api/auth/config", (r) => r.fulfill({ json: { google_client_id: "cid", collection: true } }));
  await page.route("**/api/me", (r) => r.fulfill({ json: me }));
  await page.route("**/api/me/look", (r) => { me = { ...me, ...r.request().postDataJSON() }; return r.fulfill({ json: me }); });
};
const me = { 0: { look: "bun/plain" }, 2: { look: "chick/yellow" } };
const frame = (over) => { const f = base(over, { banker: 1 }); return { ...f, players: f.players.map((p) => ({ ...p, ...(me[p.seat] ?? {}) })) }; };
const THEIRS = frame({ turn: 3, trick: { leader: 1, plays: plays(1, 2, 2) } });
const YOURS = frame({ turn: 0, trick: { leader: 1, plays: plays(1, 3, 2) } });
const OPTIONS = { storage: { "shengji.coach": "off", "shengji.muted": "1" } };

/** What the page draws of the board, in viewport px. */
const seen = (page) => page.evaluate(() => {
  const box = (e) => { const b = e.getBoundingClientRect(); return { x: b.left, y: b.top, w: b.width, h: b.height, cx: b.left + b.width / 2, cy: b.top + b.height / 2 }; };
  const opacity = (sel) => { const e = document.querySelector(sel); return e ? Number(getComputedStyle(e).opacity) : null; };
  const lamp = '.board-slot[data-slot="R"] .board-part';
  return {
    board: document.querySelector(".table-screen")?.dataset.board ?? null,
    centre: box(document.querySelector(".board-centre")),
    sides: [...document.querySelectorAll(".trick-play.pos-left .trick-cards, .trick-play.pos-right .trick-cards")].map(box),
    slots: Object.fromEntries([...document.querySelectorAll(".board-slot")].map((e) => [e.dataset.slot,
      { ...box(e), shown: getComputedStyle(e).visibility !== "hidden" }])),
    controls: [...document.querySelectorAll(".opponent, .hud-more, .chat-launch, .last-trick-btn, .trick-play, .hand .card, .action-bar .btn")]
      .map((e) => ({ name: e.className, ...box(e) })).filter((b) => b.w > 0),
    lit: opacity(lamp), moving: document.getAnimations().filter((a) => a.effect?.target?.closest?.(".board")).length,
    ground: getComputedStyle(document.body).backgroundColor,
    you: document.querySelector(".tc-walk.tc-mine")?.style.transform ?? "",
    wide: document.documentElement.scrollWidth - innerWidth,
  };
});
const meets = (a, b) => a.x < b.x + b.w - 1 && b.x < a.x + a.w - 1 && a.y < b.y + b.h - 1 && b.y < a.y + a.h - 1;

async function table(browser, device) {
  const page = await open(browser, device, { ...OPTIONS, setup: signedIn(account("newyear")), fakeSocket: fakeSocketScript([THEIRS]) });
  const tap = (x, y) => (page.qa.d.touch ? page.touchscreen.tap(x, y) : page.mouse.click(x, y));
  await scenario(rep, `${device} board`, page, async () => {
    await until(page, () => document.querySelectorAll(".board-slot").length === 2 && document.querySelector(".tc-walk.tc-mine"));
    await sleep(900);
    const at = await seen(page);
    if (process.env.SHOTS) await shot(page, `board-${device}`);
    await rep.check(`${device} the table wears the board and the page its ground`,
      at.board === "newyear" && at.ground === "rgb(71, 10, 17)" ? null : `${at.board} ${at.ground}`, page);
    await rep.check(`${device} no sideways scroll`, at.wide <= 0 ? null : `${at.wide}px`, page);
    const rotated = page.qa.d.w < page.qa.d.h && page.qa.d.w < 600;
    const cross = at.sides.length ? { x: at.sides.reduce((n, b) => n + b.cx, 0) / at.sides.length, y: at.sides.reduce((n, b) => n + b.cy, 0) / at.sides.length } : null;
    // upright, an iPad's side plays stand apart from the middle; elsewhere the art's middle is the side plays' line
    const off = !cross ? 0 : rotated ? Math.abs(at.centre.x - cross.x) : Math.abs(at.centre.y - cross.y);
    const middle = rotated ? Math.abs(at.centre.y - page.qa.d.h / 2) : Math.abs(at.centre.x - page.qa.d.w / 2);
    await rep.check(`${device} the centre art stands in the middle of the trick cross`,
      middle <= 1 && off <= (device === "ipad-mini-port" ? 90 : 16) ? null : `${middle.toFixed(1)} across, ${off.toFixed(1)} along`, page);
    const clash = Object.entries(at.slots).filter(([, s]) => s.shown)
      .flatMap(([n, s]) => at.controls.filter((c) => meets(s, c)).map((c) => `${n} on ${c.name}`));
    await rep.check(`${device} no widget is drawn on a card, a seat or a control`, clash.length ? clash.join(", ") : null, page);
    await rep.check(`${device} the corner widget has room`, at.slots.R.shown ? null : "hidden", page);
    await rep.check(`${device} nothing of the board moves at rest`, at.moving === 0 ? null : `${at.moving} animations`, page);

    const { cx, cy } = at.slots.R;
    await tap(cx, cy);
    await sleep(150);
    const mid = await seen(page);
    await sleep(900);
    const after = await seen(page);
    await rep.check(`${device} a tap plays the widget and it holds, still`,
      at.lit === 0 && mid.moving > 0 && after.lit === 1 && after.moving === 0 ? null : JSON.stringify([at.lit, mid.moving, after.lit, after.moving]), page);
    await rep.check(`${device} the tap does not walk your companion`, after.you === at.you ? null : `${at.you} to ${after.you}`, page);

    await push(page, YOURS);
    await sleep(700);
    await tap(cx, cy);
    await sleep(900);
    const yours = await seen(page);
    await rep.check(`${device} on your turn a widget takes no tap`, yours.lit === 1 ? null : "it answered", page);
    const card = await page.evaluate(() => { const b = document.querySelector(".hand .card").getBoundingClientRect(); return [b.left + 12, b.top + b.height / 2]; });
    await tap(...card);
    await sleep(300);
    await rep.check(`${device} a card still takes its tap`, (await page.evaluate(() => document.querySelectorAll(".hand .card.selected").length)) === 1 ? null : "not chosen", page);
  });
  await page.context().close();
}

/** The four window props against every play of 1, 2, 4 and 8 cards, led and won from each side, and the
 *  seats and tags round them; in the board's own px. A prop is a circle inside its square. */
async function windows(browser, device) {
  const page = await open(browser, device, { ...OPTIONS, still: true, setup: signedIn(account("newyear")), fakeSocket: fakeSocketScript([THEIRS]) });
  await scenario(rep, `${device} windows`, page, async () => {
    await until(page, () => document.querySelectorAll(".board-centre img").length >= 5);
    const run = ["H3", "H3", "H4", "H4", "H5", "H5", "H6", "H6"];
    const least = {};
    for (const n of [1, 2, 4, 8]) for (const leader of [1, 3]) {
      const trick = { leader, plays: [0, 1, 2, 3].map((k) => ({ seat: (leader + k) % 4, cards: run.slice(0, n) })) };
      await push(page, frame({ turn: null, tricks_done: 5, trick }));
      await sleep(250);
      await push(page, frame({ turn: null, tricks_done: 6, trick: { leader, plays: [] }, last_trick: { ...trick, winner: leader, points: 0 } }));
      await sleep(400);
      const got = await page.evaluate(() => {
        const box = (e) => { const b = e.getBoundingClientRect(); return [b.left, b.top, b.right, b.bottom]; };
        // the props are the 44 x 44 pictures round the cross
        const props = [...document.querySelectorAll(".board-centre img")].filter((i) => i.style.width === "44px").map(box);
        const things = [...document.querySelectorAll(".trick-cards, .trick-tag > *, .opponent, .you-tagline, .hud-group, .last-trick-btn")].map((e) => [e.classList[0], box(e)]).filter(([, b]) => b[2] > b[0]);
        return props.map(([x0, y0, x1, y1]) => {
          const [x, y, k] = [(x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 44];
          return things.map(([name, b]) => [Math.hypot(Math.max(b[0] - x, 0, x - b[2]), Math.max(b[1] - y, 0, y - b[3])) / k, name]).sort((p, q) => p[0] - q[0])[0];
        });
      });
      got.forEach(([d, name], i) => { if (!(least[i]?.[0] <= d)) least[i] = [d, `${name} n=${n}`]; });
    }
    const all = Object.values(least);
    console.log(`     ${device} least clearance ${all.map(([d, w]) => `${d.toFixed(1)} (${w})`).join(", ")}`);
    await rep.check(`${device} no play, tag or seat reaches a window prop`,
      all.length === 4 && all.every(([d]) => d >= 21.5) ? null : JSON.stringify(all), page);
  });
  await page.context().close();
}

async function plain(browser, device, user, name) {
  const page = await open(browser, device, { ...OPTIONS, setup: signedIn(user), fakeSocket: fakeSocketScript([THEIRS]) });
  await scenario(rep, `${device} ${name}`, page, async () => {
    await until(page, () => document.querySelector(".hand .card"));
    await sleep(500);
    const got = await page.evaluate(() => [document.querySelectorAll("[data-board], [class^=board]").length, document.querySelector(".table-screen").getAttribute("style")]);
    await rep.check(`${device} ${name}: nothing of a board on the table`, got[0] === 0 && !/--(felt|board|card)/.test(got[1] ?? "") ? null : JSON.stringify(got), page);
  });
  await page.context().close();
}

async function collection(browser, device) {
  const page = await open(browser, device, { ...OPTIONS, url: "#/collection", setup: signedIn(account("classic")), fakeSocket: fakeSocketScript([]) });
  const press = page.qa.d.touch ? "tap" : "click";
  await scenario(rep, `${device} Collection boards`, page, async () => {
    await page.locator(".coll-tabs .segmented-btn", { hasText: "Boards" })[press]();
    await until(page, () => document.querySelectorAll(".coll-yours .coll-tile").length === 2);
    await page.locator(".coll-yours .coll-tile", { hasText: "New Year Courtyard" })[press]();
    await sleep(900);
    if (process.env.SHOTS) await shot(page, `collection-boards-${device}`);
    await page.locator(".char-view .segmented-btn", { hasText: "Close-up" })[press]();
    await sleep(400);
    const taps = await page.evaluate(() => [...document.querySelectorAll(".board-tap")].map((b) => {
      const r = b.getBoundingClientRect(); return [b.getAttribute("aria-label"), Math.round(r.width), Math.round(r.height)]; }));
    await rep.check(`${device} each widget is a named button of 44px or more`,
      taps.length === 2 && taps.every(([n, w, h]) => n && w >= 44 && h >= 44) ? null : JSON.stringify(taps), page);
    await page.locator('.board-tap[aria-label="Lamp"]')[press]();
    await sleep(900);
    if (process.env.SHOTS) await shot(page, `collection-boards-${device}-close`);
    await rep.check(`${device} a tap on the stage plays the widget`,
      (await page.evaluate(() => getComputedStyle(document.querySelector('.board-stage .board-slot[data-slot="R"] .board-part')).opacity)) === "1" ? null : "unlit", page);
    await page.locator(".coll-use")[press]();
    await sleep(400);
    const used = await page.evaluate(() => [document.querySelector(".coll-use").textContent,
      document.querySelector(".coll-yours .coll-tile .coll-tick")?.closest(".coll-tile").querySelector(".coll-tile-name").textContent,
      document.documentElement.scrollWidth - innerWidth]);
    await rep.check(`${device} Use puts it in use`, JSON.stringify(used) === JSON.stringify(["In use", "New Year Courtyard", 0]) ? null : JSON.stringify(used), page);
  });
  await page.context().close();
}

const browser = await launch();
try {
  for (const d of TABLES) await table(browser, d);
  for (const d of [...TABLES, ...["phone-land-max", "ipad-mini-land", "ipad13-land", "ipad11-port", "desktop-1920", "desktop-1280x700"].filter(wanted)]) await windows(browser, d);
  for (const d of TABLES.slice(0, 1)) {
    await plain(browser, d, account("classic"), "Classic");
    await plain(browser, d, account("newyear", false), "the switch off");
    await plain(browser, d, account("a-later-board"), "a board this build does not know");
  }
  for (const d of PAGES) await collection(browser, d);
} finally {
  await browser.close();
}
process.exit(rep.done());
