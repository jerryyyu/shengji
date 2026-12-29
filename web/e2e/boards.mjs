// The table boards in a real browser: where each one's art and widgets stand on each table, that a tap on one plays it and
// nothing else, that every card and control still wins its own tap, that a
// table at rest animates nothing of the board's, and the Collection's
// Boards. SHOTS=1 keeps a picture of each.
//   [BOARD=moon] node e2e/boards.mjs [device-regex]   (BOARD: that board alone)
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { BASE, DEVICES, Report, launch, open, scenario, shot, sleep, until } from "./lib.mjs";
import { clearances } from "./clearance.mjs";
import { HAND25, LONG_NAMES, base, fakeSocketScript, hand, plays, push } from "./fake.mjs";
import { SEATS, faults } from "./readings.mjs";

const only = process.argv[2] ? new RegExp(process.argv[2]) : null;
const one = process.env.BOARD || undefined;
const rep = new Report("boards", { partial: !!only || !!one });
const wanted = (d) => rep.takes(only, d);
const TABLES = ["phone-land-app", "phone-land", "phone-land-se", "phone-port", "ipad11-land", "ipad-mini-port", "desktop"].filter(wanted);
const PAGES = ["phone-port", "phone-port-se", "ipad11-port", "ipad11-land", "desktop"].filter(wanted);
const PRODUCT = "com.jerryyu.shengji.board.newyear";
/** Each drawn board: the page's ground, how long its corner widget plays (Night Market's ripples outlast its cup), and whether that leaves it changed. */
const BOARDS = {
  parlour: { ground: "rgb(12, 22, 54)", ms: 3500, changes: true },
  newyear: { ground: "rgb(71, 10, 17)", ms: 2760, changes: true },
  market: { ground: "rgb(11, 32, 41)", ms: 2600, changes: true },
  koi: { ground: "rgb(6, 45, 72)", ms: 7200, changes: true, over: lilies },
  teahouse: { ground: "rgb(31, 10, 27)", ms: 5550, changes: true },
  moon: { ground: "rgb(27, 16, 52)", ms: 3060, changes: true },
  // the painting comes back as it was
  inkwash: { ground: "rgb(150, 142, 122)", ms: 5400, changes: false },
};
/** Those still being made, which only an account the server names is shown. */
const PREVIEWS = ["teahouse", "moon", "inkwash"];
/** And the table every player has, which nothing stands in the middle of. */
const ALL = ["classic", ...Object.keys(BOARDS)].filter((b) => !one || b === one);
const DRAWN = Object.keys(BOARDS).filter((b) => ALL.includes(b));

const account = (board, boards = true) => ({
  name: "Ann", email: "ann@x", picture: null, display_name: null, name_shown: "Ann", linked: true, look: "bun/plain",
  companions: "individual", products: [PRODUCT], features: { collection: true, ...(boards ? { boards } : {}) }, ...(boards ? { board, boards_preview: PREVIEWS } : {}) });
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
  const all = (sel) => [...document.querySelectorAll(sel)];
  const box = (e) => { const b = e.getBoundingClientRect(); return { x: b.left, y: b.top, w: b.width, h: b.height, cx: b.left + b.width / 2, cy: b.top + b.height / 2 }; };
  const slot = (e) => [e.dataset.slot, { ...box(e), shown: getComputedStyle(e).visibility !== "hidden" }];
  const yours = document.querySelector(".tc-walk.tc-mine");
  return {
    board: document.querySelector(".table-screen").dataset.board,
    centre: box(document.querySelector(".board-centre")),
    sides: all(".trick-play.pos-left .trick-cards, .trick-play.pos-right .trick-cards").map(box),
    slots: Object.fromEntries(all(".board-slot").map(slot)),
    controls: all(".opponent, .hud-more, .chat-launch, .last-trick-btn, .trick-play, .hand .card, .action-bar .btn")
      .map((e) => ({ name: e.className, ...box(e) })).filter((b) => b.w > 0),
    pose: all(".board-part").map((e) => `${e.style.transform}|${e.style.opacity}`).join(),
    sparks: all(".board-spark").filter((e) => e.getBoundingClientRect().width > 0).length,
    lifted: all(".board-press[data-pressed]").length,
    moving: document.getAnimations().filter((a) => a.effect.target.closest(".board")).length,
    ground: getComputedStyle(document.body).backgroundColor,
    you: yours.style.transform,
    wide: document.documentElement.scrollWidth - innerWidth,
  };
});
/** Watches the four lily pads for `ms`: how near the red koi's middle comes to each, in the board's px, and how many are open at the end. */
function lilies(page, ms) { return page.evaluate((ms) => new Promise((done) => {
  const mid = (e) => { const b = e.getBoundingClientRect(); return [b.left + b.width / 2, b.top + b.height / 2]; };
  const pads = [...document.querySelectorAll("[data-fixture]")].map((f) => f.querySelector(".board-part"));
  const red = [...document.querySelectorAll('.board-slot[data-slot="R"] .board-part:has(> .board-part)')].at(-1);
  const u = new DOMMatrix(getComputedStyle(document.querySelector(".board-centre")).transform).a;
  const near = pads.map(() => Infinity);
  const until = performance.now() + ms;
  const look = () => {
    const [x, y] = mid(red);
    for (const [n, pad] of pads.entries()) { const [px, py] = mid(pad); near[n] = Math.min(near[n], Math.round(Math.hypot(px - x, py - y) / u)); }
    if (performance.now() < until) requestAnimationFrame(look);
    else done({ near, open: pads.filter((p) => p.querySelector(".board-part").style.transform.startsWith("scale(1)")).length });
  };
  look();
}), ms).then((got) => ({ ...got, ok: got.near.length === 4 && got.open === 4 && got.near.every((d) => d <= 40) })); }
/** Any other board: only the wait. */
const idle = (_page, ms) => sleep(ms).then(() => ({ ok: true }));
const meets = (a, b) => a.x < b.x + b.w - 1 && b.x < a.x + a.w - 1 && a.y < b.y + b.h - 1 && b.y < a.y + a.h - 1;

/** How far the centre art is from the middle of the trick cross: across the screen, and along the side plays' line. */
function centring({ centre, sides }, { w, h }) {
  const mean = (k) => sides.reduce((n, b) => n + b[k], 0) / sides.length;
  const turned = w < h && w < 600;
  return turned ? { across: Math.abs(centre.cy - h / 2), along: Math.abs(centre.cx - mean("cx")) }
    : { across: Math.abs(centre.cx - w / 2), along: Math.abs(centre.cy - mean("cy")) };
}

async function table(browser, device, board) {
  const { ground, ms, changes, over = idle } = BOARDS[board];
  const page = await open(browser, device, { ...OPTIONS, setup: signedIn(account(board)), fakeSocket: fakeSocketScript([THEIRS]) });
  const tap = (x, y) => (page.qa.d.touch ? page.touchscreen.tap(x, y) : page.mouse.click(x, y));
  const expect = (what, ok, got) => rep.check(`${device} ${board}: ${what}`, ok ? null : JSON.stringify(got), page);
  await scenario(rep, `${device} ${board}`, page, async () => {
    await until(page, () => document.querySelectorAll(".board-slot").length === 2 && document.querySelector(".tc-walk.tc-mine"));
    await sleep(900);
    const at = await seen(page);
    if (process.env.SHOTS) await shot(page, `board-${board}-${device}`);
    await expect("the table wears the board and the page its ground", at.board === board && at.ground === ground, [at.board, at.ground]);
    await expect("no sideways scroll", at.wide <= 0, at.wide);
    // upright, an iPad's side plays stand apart from the middle; elsewhere the art's middle is the side plays' line
    const { across, along } = centring(at, page.qa.d);
    await expect("the centre art stands in the middle of the trick cross", across <= 1 && along <= (device === "ipad-mini-port" ? 90 : 16), { across, along });
    const drawn = Object.entries(at.slots).filter(([, s]) => s.shown);
    const clash = drawn.flatMap(([n, s]) => at.controls.filter((c) => meets(s, c)).map((c) => `${n} on ${c.name}`));
    await expect("no widget is drawn on a card, a seat or a control", clash.length === 0, clash);
    await expect("the two widgets stand apart", !meets(at.slots.R, at.slots.E), at.slots);
    await expect("the corner widget has room", at.slots.R.shown, "hidden");
    await expect("nothing of the board moves at rest", at.moving === 0, at.moving);
    await expect("each widget shows it can be tapped", at.sparks === 2, at.sparks);

    const { cx, cy } = at.slots.R;
    const finger = await page.context().newCDPSession(page);
    if (page.qa.d.touch) {
      await finger.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x: cx, y: cy }] });
      await sleep(150);
      const { lifted } = await seen(page);
      await finger.send("Input.dispatchTouchEvent", { type: "touchCancel", touchPoints: [] });
      await sleep(200);
      const { lifted: after, moving } = await seen(page);
      await expect("a widget lifts under a finger, and one taken away plays nothing", lifted === 1 && after === 0 && moving === 0, [lifted, after, moving]);
    }
    await tap(cx, cy);
    await sleep(150);
    const mid = await seen(page);
    await sleep(500);
    // at once, before your companion next takes a walk of its own
    const { you } = await seen(page);
    await expect("the tap does not walk your companion", you === at.you, [at.you, you]);
    const lap = await over(page, ms - 300);
    await expect("any koi reach all four of their lily pads, and each opens", lap.ok, lap);
    const after = await seen(page);
    const played = [mid.moving > 0, after.pose !== at.pose, after.moving];
    await expect("a tap plays the widget, then nothing moves", JSON.stringify(played) === JSON.stringify([true, changes, 0]), played);

    await push(page, YOURS);
    await sleep(700);
    await tap(cx, cy);
    await sleep(150);
    await expect("on your turn a widget takes its tap", (await seen(page)).moving > 0, "it did not answer");
    const card = await page.evaluate(() => { const b = document.querySelector(".hand .card").getBoundingClientRect(); return [b.left + 12, b.top + b.height / 2]; });
    await tap(...card);
    await sleep(300);
    const chosen = await page.evaluate(() => document.querySelectorAll(".hand .card.selected").length);
    await expect("a card still takes its tap", chosen === 1, chosen);
  });
  await page.context().close();
}

/** What a board draws that plays, on the page now: a point of each that no card or control covers, and what covers it where all are. */
const things = (page) => page.evaluate(() => {
  const OTHERS = "button, .card, .opponent, .hud-group, .trick-tag > *, .tc-walk, .hand";
  const mid = (e) => { const b = e.getBoundingClientRect(); return [b.left + b.width / 2, b.top + b.height / 2]; };
  const centre = document.querySelector(".board-centre");
  const [cx, cy] = mid(centre);
  const k = Math.hypot(...((m) => [m.a, m.b])(new DOMMatrix(getComputedStyle(centre).transform)));
  const at = (e, step = 9) => { const [x, y] = mid(e); return [[0, 0], [step, 0], [-step, 0], [0, step], [0, -step]].map(([a, b]) => [x + a, y + b]); };
  // round the medallion, inside its rim
  const ring = [30, 60, 85].flatMap((r) => Array.from({ length: 12 }, (_, n) => [cx + r * k * Math.cos((n * Math.PI) / 6), cy + r * k * Math.sin((n * Math.PI) / 6)]));
  const all = [...document.querySelectorAll(".board-slot")].map((e) => [`widget ${e.dataset.slot}`, at(e)]).concat([...document.querySelectorAll(".board-hop")].map((e) => [`prop ${e.parentElement.dataset.hop}`, at(e, 6)]), document.querySelector("[data-board]") ? [["middle", ring]] : []);
  // the trick area lets a touch through, so a card on it is known by where it is
  const cards = [...document.querySelectorAll(".trick-play .card, .trick-play .trick-tag > *")].map((e) => e.getBoundingClientRect());
  const under = (b, x, y) => x >= b.left && x <= b.right && y >= b.top && y <= b.bottom;
  const bare = ([x, y]) => { const e = document.elementFromPoint(x, y); return e?.closest(".felt") && !e.closest(OTHERS) && !cards.some((b) => under(b, x, y)); };
  return all.map(([name, points]) => { const free = points.find(bare); return { name, at: free ?? points[0], free: !!free }; });
});
/** Puts every widget at rest at once, as a page left for a moment does. */
const settle = (page) => page.evaluate(() => {
  for (const v of ["hidden", "visible"]) { Object.defineProperty(document, "visibilityState", { configurable: true, get: () => v }); document.dispatchEvent(new Event("visibilitychange")); }
  delete document.visibilityState;
});
/** Whether a tap at `at` set something of the board's going, and whether your companion moved for it, played or, tapped again, too soon to play. */
async function answered(page, [x, y]) {
  const tap = () => (page.qa.d.touch ? page.touchscreen.tap(x, y) : page.mouse.click(x, y));
  const look = () => page.evaluate(() => ({ board: document.getAnimations().filter((a) => a.effect.target.closest(".board")).length,
    // an open Last trick may leave it nowhere clear to stand: it is not drawn until that closes
    you: (document.querySelector(".tc-walk.tc-mine")?.style.transform ?? "not drawn") + document.getAnimations().filter((a) => a.effect.target.closest(".tc-walk.tc-mine")).length }));
  const before = await look();
  await tap();
  await sleep(110);
  const mid = await look();
  await tap();
  await sleep(160);
  const after = await look();
  return { played: mid.board > before.board, moved: mid.you !== before.you || after.you !== before.you };
}
/** The middle of each card on the page that is not dealt from the deck: played, declared, in your hand or in an open Last trick. */
const cardsShown = (page) => page.evaluate(() => {
  const at = (sel, what, where) => [...document.querySelectorAll(sel)].map((e) => ({ what, at: where(e.getBoundingClientRect()) }));
  const middle = (b) => [b.left + b.width / 2, b.top + b.height / 2];
  // in the hand a card's left end is what shows of it
  const end = (b) => [b.left + Math.min(12, b.width / 2), b.top + Math.min(12, b.height / 2)];
  return [...at(".trick-play .card", "played", middle), ...at(".last-trick-card", "last trick", middle), ...at(".hand .card", "hand", end)];
});
/** Every card keeps its own tap, whatever art lies under it: nothing of the board plays and your companion stays. */
async function cardsWin(browser, device, board) {
  const page = await open(browser, device, { ...OPTIONS, setup: signedIn(account(board)), fakeSocket: fakeSocketScript([phases(TABLES_OF.bots).deal]) });
  await scenario(rep, `${device} ${board} cards`, page, async () => {
    await until(page, () => document.querySelectorAll(".board-slot").length === 2 && document.querySelector(".tc-walk.tc-mine"));
    const { declare, theirs, yours, four } = phases(TABLES_OF.bots);
    const all = base({ turn: null, trick: { leader: 1, plays: plays(1, 4, 2) } }, { ...TABLES_OF.bots, banker: 3 });
    const wrong = [];
    let tapped = 0;
    const each = async (phase, wanted) => {
      for (const { what, at } of (await cardsShown(page)).filter(wanted)) {
        await settle(page);
        await sleep(1300);
        let got = await answered(page, at);
        if (got.moved) { await settle(page); await sleep(3500); got = await answered(page, at); }
        tapped++;
        if (got.played || got.moved) wrong.push([phase, what, at.map(Math.round), got]);
      }
    };
    for (const [phase, f] of Object.entries({ declare, yours, theirs, four, all })) {
      await push(page, f);
      await sleep(1300);
      await each(phase, (c) => c.what === "played");
    }
    // two of your own hand, then an open Last trick
    let n = 0;
    await each("all", (c) => c.what === "hand" && n++ < 2);
    await push(page, four);
    await sleep(900);
    await page.evaluate(() => document.querySelector(".last-trick-btn").click());
    await sleep(400);
    await each("four", (c) => c.what === "last trick");
    await rep.check(`${device} ${board}: a card played, declared, in your hand or in Last trick keeps its own tap`, wrong.length || tapped < 20 ? JSON.stringify([tapped, wrong]) : null, page);
  });
  await page.context().close();
}

/** Every thing a board draws that plays, tapped in every phase: it plays, and your companion stays as it is. */
async function anytime(browser, device, board) {
  const page = await open(browser, device, { ...OPTIONS, setup: signedIn(account(board)), fakeSocket: fakeSocketScript([phases(TABLES_OF.bots).deal]) });
  await scenario(rep, `${device} ${board} anytime`, page, async () => {
    await until(page, () => document.querySelectorAll(".board-slot").length === 2 && document.querySelector(".tc-walk.tc-mine"));
    const bury = (seat) => base({ phase: "bury", banker: seat, turn: seat, trick: null, attacker_points: 0 }, { ...TABLES_OF.bots, banker: seat });
    const { deal, declare, theirs, yours } = phases(TABLES_OF.bots);
    const wrong = [];
    const covered = [];
    for (const [phase, f] of Object.entries({ deal, declare, bury: bury(0), "their bury": bury(3), yours, theirs })) {
      await push(page, f);
      await sleep(1300);
      for (const { name, at, free } of await things(page)) {
        if (!free) { covered.push(`${phase} ${name}`); continue; }
        await settle(page);
        // past the longest cooldown
        await sleep(1300);
        let got = await answered(page, at);
        // a stroll of its own may have come just then: twice is the tap's doing
        if (got.moved) { await settle(page); await sleep(3500); got = await answered(page, at); }
        if (!got.played || got.moved) wrong.push([phase, name, got]);
      }
    }
    if (covered.length) console.log(`     ${device} ${board}: under cards or controls: ${covered.join(", ")}`);
    await rep.check(`${device} ${board}: everything that plays does in every phase, and your companion never moves for it`, wrong.length ? JSON.stringify(wrong) : null, page);
  });
  await page.context().close();
}

/** Switched off as soon as the middle is lit and a tap counts again: how bright each lit prop then gets, against how bright it was. */
async function early(browser, device, { board, slot, lit }) {
  const page = await open(browser, device, { ...OPTIONS, setup: signedIn(account(board)), fakeSocket: fakeSocketScript([THEIRS]) });
  await scenario(rep, `${device} ${board} early`, page, async () => {
    await until(page, () => document.querySelectorAll(".board-slot").length === 2);
    await sleep(900);
    const got = await page.evaluate(async ({ slot: s, lit: ms }) => {
      const b = document.querySelector(`.board-slot[data-slot="${s}"]`).getBoundingClientRect();
      const at = [b.left + b.width / 2, b.top + b.height / 2];
      const tap = () => document.elementFromPoint(...at).dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, clientX: at[0], clientY: at[1] }));
      // a window's lights lie over what else it has
      const props = [...document.querySelectorAll(".board-window")].flatMap((w) => [...w.querySelectorAll(":scope > .board-over > .board-part")].filter((e) => e.style.width === "48px" && e.style.height === "48px").slice(-1));
      const look = () => props.map((e) => Number(getComputedStyle(e).opacity));
      tap();
      await new Promise((r) => setTimeout(r, ms + 320));
      const was = look();
      const took = !tap();
      const most = look();
      for (const end = performance.now() + 2200; performance.now() < end; await new Promise(requestAnimationFrame)) {
        for (const [n, o] of look().entries()) most[n] = Math.max(most[n], o);
      }
      return { took, was, most, last: look(), moving: document.getAnimations().filter((a) => a.effect.target.closest(".board")).length };
    }, { slot, lit });
    const { took, was, most, last, moving } = got;
    const ok = took && was.length === 4 && was[0] > 0 && was[3] < 1 && most.every((o, n) => o <= was[n] + 0.03) && last.every((o) => o === 0) && moving === 0;
    await rep.check(`${device} ${board}: off again while its props are lighting, none of them brighter for it`, ok ? null : JSON.stringify(got), page);
  });
  await page.context().close();
}

/** Each small thing hops when tapped, its foot too and however often, with what lies over it and nothing else: no light, lily or toy changes, a second tap adds
 *  nothing, its shadow stays, and all is as it was after. `all`: none of them stands under anything. */
async function hops(browser, device, board, { still = false, all = false } = {}) {
  const page = await open(browser, device, { ...OPTIONS, still, setup: signedIn(account(board)), fakeSocket: fakeSocketScript([phases(TABLES_OF.bots).theirs]) });
  await scenario(rep, `${device} ${board} hops`, page, async () => {
    await until(page, () => document.querySelectorAll(".board-slot").length === 2);
    await sleep(900);
    const got = await page.evaluate(async () => {
      const pose = () => [...document.querySelectorAll(".board *")].map((e) => `${e.style.transform}|${e.style.opacity}`).join();
      const wait = (ms) => new Promise((r) => setTimeout(r, ms));
      /** How high its own moves lift its foot from `from`, in px, read all through each one: how far a slow page has got does not matter,
       *  nor does a stretch, which lifts only its head. */
      const climb = (e, from) => {
        let foot = from;
        for (const a of e.getAnimations()) {
          const at = a.currentTime;
          for (let ms = 0; ms <= a.effect.getComputedTiming().endTime; ms += 10) { a.currentTime = ms; foot = Math.min(foot, e.getBoundingClientRect().bottom); }
          a.currentTime = at;
        }
        return Math.round((from - foot) * 10) / 10;
      };
      const wrong = [];
      const things = [...document.querySelectorAll(".board-hop")];
      let covered = 0;
      for (const e of things) {
        const b = e.getBoundingClientRect();
        const [x, y] = [b.left + b.width / 2, b.top + b.height / 2];
        const under = document.elementFromPoint(x, y);
        if (!under?.closest(".felt") || under.closest(".tc-walk, .card, .opponent, button")) { covered++; continue; }
        const was = pose();
        // near its foot, inside its touch area, which a hop must not carry off
        const low = y + 22 * new DOMMatrix(getComputedStyle(document.querySelector(".board-centre")).transform).a;
        const foot = document.elementFromPoint(x, low);
        const tap = () => !foot.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, clientX: x, clientY: low }));
        const you = () => document.querySelector(".tc-walk.tc-mine").style.transform;
        const stood = you();
        const took = [tap()];
        await wait(60);
        took.push(tap());
        await wait(110);
        took.push(tap());
        const moving = document.getAnimations().filter((a) => a.effect.target.closest(".board"));
        const only = moving.every((a) => a.effect.target.matches(".board-hop, .board-over") || a.effect.target.closest(".board-slot, .board-centre > .board-part"));
        const rise = climb(e, b.bottom);
        await wait(400);
        const after = document.getAnimations().filter((a) => a.effect.target.closest(".board")).length;
        wrong.push([e.parentElement.dataset.hop, moving.length, only, rise, after, pose() === was && you() === stood && took.every(Boolean)]);
      }
      return { covered, things: wrong };
    });
    const ok = got.things.length + got.covered === (board === "parlour" ? 5 : 4) && got.things.length > 0 && !(all && got.covered)
      && got.things.every(([, moving, only, rise, after, same]) => (still ? moving === 0 : moving > 0 && moving <= 2 && only && rise > 2) && after === 0 && same);
    await rep.check(`${device} ${board}${still ? ", Reduce Motion" : ""}: each small thing ${still ? "stays still" : "hops once"} and leaves the board as it was`, ok ? null : JSON.stringify(got), page);
  });
  await page.context().close();
}

/** New Year Courtyard's lattice of light, lit, against every name, control and card of the hand on the page: the brightest it lies
 *  under each, in hundredths of its colour laid solid, where that is more than the smooth
 *  glow about the lanterns; its panes are 25 to 50. */
async function light(browser, device) {
  const page = await open(browser, device, { ...OPTIONS, setup: signedIn(account("newyear")), fakeSocket: fakeSocketScript([THEIRS]) });
  await scenario(rep, `${device} light`, page, async () => {
    await until(page, () => document.querySelectorAll(".board-slot").length === 2);
    const under = [];
    for (const who of ["people", "long"]) {
      for (const [phase, f] of Object.entries(phases(TABLES_OF[who])).filter(([phase]) => phase !== "end")) {
        await push(page, f);
        await sleep(500);
        const found = await page.evaluate(() => {
          const img = document.querySelector('[data-zone="shine"] img');
          const pen = new OffscreenCanvas(img.naturalWidth, img.naturalHeight).getContext("2d", { willReadFrequently: true });
          pen.drawImage(img, 0, 0);
          const lies = img.getBoundingClientRect();
          // a portrait phone draws the table a quarter turn round: its art is drawn across the page's height
          if ((lies.width > lies.height) !== (img.naturalWidth > img.naturalHeight)) return ["turned"];
          const [kx, ky] = [img.naturalWidth / lies.width, img.naturalHeight / lies.height];
          const most = (e) => {
            const b = e.getBoundingClientRect();
            const [x0, y0, x1, y1] = [Math.max(0, (b.left - lies.left) * kx), Math.max(0, (b.top - lies.top) * ky), Math.min(img.naturalWidth, (b.right - lies.left) * kx), Math.min(img.naturalHeight, (b.bottom - lies.top) * ky)].map(Math.round);
            if (b.width === 0 || x1 <= x0 || y1 <= y0) return 0;
            const { data } = pen.getImageData(x0, y0, x1 - x0, y1 - y0);
            let top = 0;
            for (let i = 3; i < data.length; i += 4) top = Math.max(top, data[i]);
            return top / 255;
          };
          return [...document.querySelectorAll(".opponent, .hud-group, .last-trick-btn, .you-tagline, .hand .card")].map((e) => [e.className.split(" ")[0], Math.round(100 * most(e))]).filter(([, v]) => v > 15);
        });
        if (found.length) under.push([who, phase, ...found]);
      }
    }
    await rep.check(`${device} newyear: the lattice of light lies under no name and no card of the hand`, under.length ? JSON.stringify(under) : null, page);
    // the lanterns round the tray, by the play each lies beside, with these many cards at every seat, then none
    const burns = async (n) => {
      await push(page, frame({ turn: 1, trick: { leader: 1, plays: n ? plays(1, 4, n) : [] } }));
      await sleep(600);
      return page.evaluate(() => ["yours", "yours wide", "top", "top wide"].map((by) => Math.min(...[...document.querySelectorAll(`[data-beside="${by}"] > img`)].map((e) => Number(getComputedStyle(e).opacity)))).join());
    };
    const got = [await burns(1), await burns(4), await burns(0)];
    const all = "1,1,1,1";
    const want = /^ipad.*land$|^desktop/.test(device) ? ["0.3,1,0.3,1", "0.3,0.3,0.3,0.3", all] : [all, all, all];
    await rep.check(`${device} newyear: a lantern beside a play burns low while that is down, and only on a larger table`, got.join(" ") === want.join(" ") ? null : JSON.stringify(got), page);
  });
  await page.context().close();
}

/** Each of the two plays in the middle, as readings.mjs judges it: how the card's face and the winning ring's gold stand against what
 *  lies just outside the play (WCAG's ratio) all the way round, by whether that is the glass or not, and none beside a `lit` lamp. */
async function outside(page, lit) {
  const png = (await page.screenshot()).toString("base64");
  return page.evaluate(async ({ png, seats, lit }) => {
    const bitmap = await createImageBitmap(await (await fetch(`data:image/png;base64,${png}`)).blob());
    const pen = new OffscreenCanvas(bitmap.width, bitmap.height).getContext("2d");
    pen.drawImage(bitmap, 0, 0);
    const k = bitmap.width / innerWidth;
    const lum = (rgb) => rgb.map((v) => v / 255).map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)).reduce((n, v, i) => n + v * [0.2126, 0.7152, 0.0722][i], 0);
    const near = ([x, y]) => {
      const { data } = pen.getImageData(Math.round((x - 1.6) * k), Math.round((y - 1.6) * k), Math.round(3.2 * k), Math.round(3.2 * k));
      const sum = [0, 0, 0];
      for (let i = 0; i < data.length; i++) if (i % 4 < 3) sum[i % 4] += data[i];
      return lum(sum.map((v) => v / (data.length / 4)));
    };
    const ratio = (a, b) => (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    const boxes = (play) => [...(play?.querySelectorAll(".card") ?? [])].map((e) => e.getBoundingClientRect());
    const cards = boxes(document.querySelector(".trick-area"));
    const middle = document.querySelector(".board-centre");
    const { left: cx, top: cy } = middle.getBoundingClientRect();
    const u = new DOMMatrix(getComputedStyle(middle).transform).a;
    // the wreath's twelve lamps, and the glass within it
    const lamps = Array.from({ length: lit ? 12 : 0 }, (_, n) => [84 * Math.sin((n * Math.PI) / 6), -84 * Math.cos((n * Math.PI) / 6)]);
    const placeOf = ([x, y]) => {
      const [X, Y] = [(x - cx) / u, (y - cy) / u];
      if (x < 2 || y < 2 || x > innerWidth - 2 || y > innerHeight - 2) return "off";
      if (cards.some((c) => x > c.left - 3 && x < c.right + 3 && y > c.top - 3 && y < c.bottom + 3)) return "covered";
      if (lamps.some(([a, b]) => Math.hypot(X - a, Y - b) < 13)) return "lamps";
      return Math.hypot(X, Y) <= 70 ? "glass" : "rest";
    };
    return Object.fromEntries(seats.map((seat) => {
      const all = boxes(document.querySelector(`.trick-play.${seat}`));
      const got = { cards: all.length, of: 0, off: 0, lamps: 0, covered: 0, face: { glass: [], rest: [] }, gold: { glass: [], rest: [] } };
      const [l, t, r, b] = [Math.min(...all.map((c) => c.left)), Math.min(...all.map((c) => c.top)), Math.max(...all.map((c) => c.right)), Math.max(...all.map((c) => c.bottom))];
      for (const [name, colour, off] of [["face", [250, 249, 242], 4.2], ["gold", [242, 193, 78], 5.4]]) {
        const spots = [];
        for (let x = l + 5; x < r - 4; x += 4) spots.push([x, t - off], [x, b + off]);
        for (let y = t + 5; y < b - 4; y += 4) spots.push([l - off, y], [r + off, y]);
        got.of += spots.length;
        for (const spot of spots) {
          const where = placeOf(spot);
          if (where in got) got[where]++;
          else got[name][where].push(ratio(lum(colour), near(spot)));
        }
      }
      return [seat, got];
    }));
  }, { png, seats: SEATS, lit });
}
/** Winter Pines, dark and lit: every card in the middle keeps its edge, and the winning ring shows round it, whatever is played. */
async function readable(browser, device) {
  const page = await open(browser, device, { ...OPTIONS, setup: signedIn(account("parlour")), fakeSocket: fakeSocketScript([THEIRS]) });
  await scenario(rep, `${device} parlour readable`, page, async () => {
    await until(page, () => document.querySelectorAll(".board-slot").length === 2);
    const wrong = [];
    for (const lit of [false, true]) {
      if (lit) {
        const { cx, cy } = (await seen(page)).slots.E;
        await (page.qa.d.touch ? page.touchscreen.tap(cx, cy) : page.mouse.click(cx, cy));
        await sleep(3300);
      }
      for (const cards of [1, 2, 4]) {
        await push(page, frame({ turn: 1, trick: { leader: 1, plays: plays(1, 4, cards) } }));
        await sleep(900);
        const got = await outside(page, lit);
        console.log(device, lit ? "lit" : "dark", cards, SEATS.map((seat) => `${seat} edge ${Math.min(...got[seat].face.glass, ...got[seat].face.rest).toFixed(2)} of ${got[seat].face.glass.length} over the glass and ${got[seat].face.rest.length} round it`).join("; "));
        wrong.push(...faults(got, cards).map((w) => `${lit ? "lit" : "dark"}, ${cards} cards, ${w}`));
      }
    }
    await rep.check(`${device} parlour: dark or lit, a play in the middle keeps its edge and its ring`, wrong.length ? wrong.join("; ") : null, page);
  });
  await page.context().close();
}

/** The willow lights what it opens, the lotus with it; what the koi open is not lit, and a lap or the next pull puts all of it out. */
async function willow(browser, device) {
  const page = await open(browser, device, { ...OPTIONS, setup: signedIn(account("koi")), fakeSocket: fakeSocketScript([phases(TABLES_OF.bots).deal]) });
  const { deal, yours } = phases(TABLES_OF.bots);
  await scenario(rep, `${device} willow`, page, async () => {
    await until(page, () => document.querySelectorAll(".board-slot").length === 2);
    await sleep(900);
    const pull = async (slot, ms) => {
      const at = await page.evaluate((s) => { const b = document.querySelector(`.board-slot[data-slot="${s}"]`).getBoundingClientRect(); return [b.left + b.width / 2, b.top + b.height / 2]; }, slot);
      await (page.qa.d.touch ? page.touchscreen.tap(...at) : page.mouse.click(...at));
      await sleep(ms);
      return page.evaluate(() => {
        const inside = (from) => [...document.querySelectorAll(`${from} > .board-part > .board-part`)];
        const lights = [...inside("[data-fixture] .board-hop > .board-part"), ...inside(".board-centre > .board-part > .board-part")].map((e) => getComputedStyle(e).opacity).join("");
        const open = [...document.querySelectorAll("[data-fixture] .board-hop > .board-part > .board-part")].filter((e) => e.style.transform.startsWith("scale(1)")).length;
        return [open, lights, document.getAnimations().filter((a) => a.effect.target.closest(".board")).length];
      });
    };
    for (const [phase, f] of Object.entries({ deal, yours })) {
      await push(page, f);
      await sleep(900);
      const got = [];
      for (const [slot, ms] of [["E", 3300], ["E", 3300], ["R", 8700], ["E", 3300], ["E", 3300], ["R", 8700]]) got.push(await pull(slot, ms));
      const [LIT, DARK] = ["111111", "000000"];
      const want = [[4, LIT, 0], [0, DARK, 0], [4, DARK, 0], [0, DARK, 0], [4, LIT, 0], [0, DARK, 0]];
      await rep.check(`${device} koi, ${phase}: the willow lights what it opens, and only that`, JSON.stringify(got) === JSON.stringify(want) ? null : JSON.stringify(got), page);
    }
  });
  await page.context().close();
}

/** How bright the net of light on the water is at its brightest, 0 to 1 of the picture's own, in each box given and on the whole table, last:
 *  the board alone, with the net against without. `full`: at full strength, to tell where it lies; else as the page shows it, by its own styles. */
async function netIn(page, boxes, { full = false } = {}) {
  const look = async (net) => {
    await page.evaluate((net) => {
      const s = document.getElementById("only-water") ?? document.head.appendChild(Object.assign(document.createElement("style"), { id: "only-water" }));
      s.textContent = `.table-screen *:not(.felt, .board-host, .board, .board-floor, .board-floor > div) { visibility: hidden !important } .board-floor { ${net} }`;
    }, net);
    await sleep(150);
    return (await page.screenshot()).toString("base64");
  };
  const pictures = [await look(full ? "opacity: 1 !important" : ""), await look("opacity: 0 !important")];
  await page.evaluate(() => document.getElementById("only-water").remove());
  return page.evaluate(async ([pictures, boxes]) => {
    const [on, off] = await Promise.all(pictures.map(async (png) => {
      const bitmap = await createImageBitmap(await (await fetch(`data:image/png;base64,${png}`)).blob());
      const pen = new OffscreenCanvas(bitmap.width, bitmap.height).getContext("2d");
      pen.drawImage(bitmap, 0, 0);
      return pen;
    }));
    const k = on.canvas.width / innerWidth;
    return [...boxes, [0, 0, innerWidth, innerHeight]].map(([x, y, w, h]) => {
      const box = [Math.max(0, x) * k, Math.max(0, y) * k, Math.min(w, innerWidth - x) * k, Math.min(h, innerHeight - y) * k].map(Math.round);
      if (box[2] < 1 || box[3] < 1) return 0;
      const [a, b] = [on, off].map((pen) => pen.getImageData(...box).data);
      let most = 0;
      // red: the water has next to none of it, the light a good deal
      for (let i = 0; i < a.length; i += 4) most = Math.max(most, a[i] - b[i]);
      return Math.round((most / 120) * 100) / 100;
    });
  }, [pictures, boxes]);
}
/** How far the net's own point is drawn from the middle of the trick cross, across and down in px: a picture of the net's size with a red
 *  square about that point stands in for it, and is looked for on the screen. */
async function netOffCentre(page, [w, h], [x, y]) {
  const marks = [-w, 0, w].map((dx) => `<rect x="${x + dx - 10}" y="${y - 10}" width="20" height="20" fill="red"/>`).join("");
  await page.evaluate((src) => {
    document.querySelector(".board-floor > div").style.backgroundImage = `url("${src}")`;
    document.head.appendChild(Object.assign(document.createElement("style"), { id: "only-marks", textContent: ".table-screen *:not(.felt, .board-host, .board, .board-floor, .board-floor > div) { visibility: hidden !important } .board-floor { opacity: 1 !important; -webkit-mask-image: none !important; mask-image: none !important }" }));
  }, `data:image/svg+xml,${encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}">${marks}</svg>`)}`);
  await sleep(200);
  const png = (await page.screenshot()).toString("base64");
  return page.evaluate(async (png) => {
    const bitmap = await createImageBitmap(await (await fetch(`data:image/png;base64,${png}`)).blob());
    const pen = new OffscreenCanvas(bitmap.width, bitmap.height).getContext("2d");
    pen.drawImage(bitmap, 0, 0);
    const k = bitmap.width / innerWidth;
    const middle = document.querySelector(".board-centre").getBoundingClientRect();
    const { data } = pen.getImageData(0, 0, bitmap.width, bitmap.height);
    const near = 40 * k;
    const sum = [0, 0, 0];
    for (let py = Math.max(0, Math.round(middle.top * k - near)); py < Math.min(bitmap.height, middle.top * k + near); py++) {
      for (let px = Math.max(0, Math.round(middle.left * k - near)); px < Math.min(bitmap.width, middle.left * k + near); px++) {
        const i = 4 * (py * bitmap.width + px);
        if (data[i] > 200 && data[i + 1] < 90 && data[i + 2] < 90) { sum[0]++; sum[1] += px + 0.5; sum[2] += py + 0.5; }
      }
    }
    const { a, b } = new DOMMatrix(getComputedStyle(document.querySelector(".board-centre")).transform);
    const [n, mx, my] = sum;
    // the whole square, not a corner of one that stands elsewhere
    return n < 0.8 * (20 * Math.hypot(a, b) * k) ** 2 ? null : [mx / n / k - middle.left, my / n / k - middle.top].map((v) => Math.round(v * 10) / 10);
  }, png);
}
/** Koi Garden's net of light lies in the open water: none under a hand, a name, the header or a card played, while the cards are dealt and in play. */
async function water(browser, device) {
  const page = await open(browser, device, { ...OPTIONS, setup: signedIn(account("koi")), fakeSocket: fakeSocketScript([THEIRS]) });
  const { deal, yours } = phases(TABLES_OF.people);
  await scenario(rep, `${device} water`, page, async () => {
    await until(page, () => document.querySelectorAll(".board-slot").length === 2);
    for (const [phase, f] of Object.entries({ deal, yours, "four cards each": frame({ turn: 1, trick: { leader: 1, plays: plays(1, 4, 4) } }) })) {
      await push(page, f);
      await sleep(900);
      const things = await page.evaluate(() => [...document.querySelectorAll(".hand .card, .opponent, .you-tagline, .hud-group, .trick-play .card")]
        .map((e) => { const b = e.getBoundingClientRect(); return { name: `${e.className}`.slice(0, 40), box: [b.left, b.top, b.width, b.height] }; }).filter(({ box }) => box[2] > 0));
      const got = await netIn(page, things.map((t) => t.box), { full: true });
      const lit = things.map(({ name }, n) => [name, got[n]]).filter(([, v]) => v > 0.12);
      await rep.check(`${device} koi, ${phase}: the net of light is on the open water, and under no hand, name or play`, lit.length || got.at(-1) < 0.5 ? JSON.stringify([lit, got.at(-1)]) : null, page);
      const [shown] = await netIn(page, []);
      await rep.check(`${device} koi, ${phase}: the net is seen, and is faint`, shown >= 0.12 && shown <= 0.3 ? null : JSON.stringify(shown), page);
    }
    // the reader itself: a net the page does not show reads as none, however it is hidden
    for (const hide of ["opacity: 0", "visibility: hidden", "display: none"]) {
      await page.evaluate((css) => { const f = document.querySelector(".board-floor"); f.dataset.was = f.style.cssText; f.style.cssText += `;${css}`; }, hide);
      const [shown] = await netIn(page, []);
      await page.evaluate(() => { const f = document.querySelector(".board-floor"); f.style.cssText = f.dataset.was; });
      await rep.check(`${device} koi: a net with ${hide} is told from one that shows`, shown < 0.05 ? null : JSON.stringify(shown), page);
    }
    // the net's own place, as art/koi.ts has it
    const off = await netOffCentre(page, [880, 440], [0, 150]);
    await rep.check(`${device} koi: the net hangs on the middle of the trick cross`, off && off.every((v) => Math.abs(v) <= 1) ? null : JSON.stringify(off), page);
  });
  await page.context().close();
}

/** How far each window prop's middle is from every play, tag, seat and header group on the page now, in the board's px. */
const distances = (page, board) => page.evaluate((board) => {
  const box = (e) => { const b = e.getBoundingClientRect(); return [b.left, b.top, b.right, b.bottom]; };
  const near = ([x0, y0, x1, y1, wide = 48], [a0, b0, a1, b1]) => {
    const [x, y, k] = [(x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / wide];
    return Math.hypot(Math.max(a0 - x, 0, x - a1), Math.max(b0 - y, 0, y - b1)) / k;
  };
  const things = [...document.querySelectorAll(".trick-cards, .trick-tag > *, .opponent, .you-tagline, .hud-group, .last-trick-btn")]
    .map((e) => ({ name: e.classList[0], at: box(e) })).filter(({ at }) => at[2] > at[0]);
  // the props are the 48 x 48 pictures round the cross, each drawn twice in one place (unlit and lit): top left, top right, bottom left, bottom right
  const fixed = [...document.querySelectorAll("[data-fixture] .board-hop > .board-prop")];
  // Koi Garden's are its lily pads, each of a size of its own and two of them in the corners of the centre art
  const props = board === "koi" ? fixed.map((i) => [...box(i), Number.parseFloat(i.style.width)]) : [...new Set([...document.querySelectorAll(board === "moon" ? ".board-centre [data-fixture] .board-prop" : ".board-centre img")].filter((i) => i.style.width === "48px").map((i) => box(i).join()))].map((b) => b.split(",").map(Number));
  return props.flatMap((p, prop) => things.map(({ name, at }) => ({ prop, name, d: near(p, at) })));
}, board);

/** The four window props against every play of 1, 2, 4 and 8 cards, led and won from each side. A prop is
 *  a circle of 22 inside its square. */
async function windows(browser, device, board = "newyear") {
  const page = await open(browser, device, { ...OPTIONS, still: true, setup: signedIn(account(board)), fakeSocket: fakeSocketScript([THEIRS]) });
  const run = ["H3", "H3", "H4", "H4", "H5", "H5", "H6", "H6"];
  const cases = [1, 2, 4, 8].flatMap((n) => [{ n, leader: 1 }, { n, leader: 3 }]);
  await scenario(rep, `${device} ${board} windows`, page, async () => {
    await until(page, () => document.querySelectorAll(".board-centre img").length >= 5);
    const { least, close } = await clearances(cases, async ({ n, leader }) => {
      const trick = { leader, plays: [0, 1, 2, 3].map((k) => ({ seat: (leader + k) % 4, cards: run.slice(0, n) })) };
      await push(page, frame({ turn: null, tricks_done: 5, trick }));
      await sleep(250);
      await push(page, frame({ turn: null, tricks_done: 6, trick: { leader, plays: [] }, last_trick: { ...trick, winner: leader, points: 0 } }));
      await sleep(400);
      return distances(page, board);
    });
    console.log(`     ${device} ${board} least clearance ${least.map(({ d, name, n }) => `${d.toFixed(1)} (${name} n=${n})`).join(", ")}`);
    await rep.check(`${device} ${board}: no play, tag or seat reaches a window prop`, close, page);
  });
  await page.context().close();
}

async function plain(browser, device, user, name) {
  const page = await open(browser, device, { ...OPTIONS, setup: signedIn(user), fakeSocket: fakeSocketScript([THEIRS]) });
  await scenario(rep, `${device} ${name}`, page, async () => {
    await until(page, () => document.querySelector(".hand .card"));
    await sleep(500);
    const got = await page.evaluate((what) => [document.querySelectorAll(what).length, document.querySelector(".table-screen").getAttribute("style")], user.features.boards ? "[data-board]" : "[data-board], [class^=board]");
    await rep.check(`${device} ${name}: nothing of a board on the table`, got[0] === 0 && !/--(felt|board|card)/.test(got[1] ?? "") ? null : JSON.stringify(got), page);
  });
  await page.context().close();
}

/** Classic Felt with its lamp and deck, for a player shown no board: its own colours, and nothing of it moving unless it is tapped. */
async function classic(browser, device) {
  const user = account("classic", false);
  const setup = async (page) => { await signedIn(user)(page); await page.route("**/api/auth/config", (r) => r.fulfill({ json: { google_client_id: "cid", collection: true, classic: true } })); };
  const { deal, theirs } = phases(TABLES_OF.bots);
  const page = await open(browser, device, { ...OPTIONS, setup, fakeSocket: fakeSocketScript([theirs]) });
  await scenario(rep, `${device} Classic dressed`, page, async () => {
    await until(page, () => document.querySelectorAll(".board-slot").length === 2);
    await sleep(900);
    const got = await page.evaluate(() => [document.querySelectorAll("[data-board]").length, document.querySelector(".table-screen").getAttribute("style")]);
    await rep.check(`${device} Classic dressed: the table's own colours`, got[0] === 0 && !/--(felt|board|card)/.test(got[1] ?? "") ? null : JSON.stringify(got), page);
    await page.evaluate(() => {
      window.__moved = 0;
      const real = Element.prototype.animate;
      Element.prototype.animate = function (...args) { if (this.closest(".board")) window.__moved++; return real.apply(this, args); };
    });
    const end = base({ phase: "round_end", turn: null, trick: null, hand: [], attacker_points: 50, last_trick: { leader: 0, plays: plays(0, 4, 1), winner: 0, points: 10 },
      round_result: { attacker_points: 50, kitty_points: 15, kitty_cards: ["S5"], winner_team: 0, level_change: 2, next_banker: 2, new_levels: ["4", "2"], games_won: [0, 0], point_scored: false, game_over: false } }, { ...TABLES_OF.bots, banker: 3 });
    const won = base({ turn: 0, tricks_done: 9, trick: { leader: 0, plays: [] }, last_trick: { leader: 1, plays: plays(1, 4, 1), winner: 0, points: 25 } }, { ...TABLES_OF.bots, banker: 3 });
    const theirBig = (turn) => base({ turn, tricks_done: 9, trick: { leader: 2, plays: [] }, last_trick: { leader: 1, plays: plays(1, 4, 1), winner: 2, points: 25 } }, { ...TABLES_OF.bots, banker: 3 });
    const last = { ...end, tricks_done: 10, last_trick: { ...end.last_trick, points: 25 } };
    for (const f of [won, theirs, theirBig(2), theirs, last, deal]) { await push(page, f); await sleep(900); }
    const moved = await page.evaluate(() => window.__moved);
    await rep.check(`${device} Classic dressed: big tricks, a round won and a new deal start nothing`, moved === 0 ? null : String(moved), page);
    // a big trick partway through a shuffle is not kept for later
    await push(page, theirs);
    await sleep(900);
    const at = await page.evaluate(() => { const b = document.querySelector('.board-slot[data-slot="R"]').getBoundingClientRect(); return [b.left + b.width / 2, b.top + b.height / 2]; });
    await (page.qa.d.touch ? page.touchscreen.tap(...at) : page.mouse.click(...at));
    await sleep(140);
    const shuffled = await page.evaluate(() => window.__moved);
    for (const turn of [2, 3, 0]) { await push(page, theirBig(turn)); await sleep(345); }
    await sleep(3000);
    await push(page, theirBig(1));
    await sleep(1500);
    const after = await page.evaluate(() => window.__moved);
    await rep.check(`${device} Classic dressed: a tap shuffles the deck, and a big trick meanwhile sets nothing off later`, shuffled > 0 && after === shuffled ? null : JSON.stringify([shuffled, after]), page);
  });
  await page.context().close();
}

/** What a tap lands on in the Collection's stage, in the frame's own px. */
const PLACES = { middle: [500, 175], "upper right prop": [550, 67], "lower right prop": [550, 240], felt: [602, 165] };
const STAGE = {
  "Winter Pines": { "snow globe": [741, 72], lights: [650, 22], ...PLACES },
  "New Year Courtyard": { lanterns: [741, 72], firecrackers: [602, 45], ...PLACES },
  "Night Market": { cup: [741, 72], lights: [650, 22], ...PLACES },
  Teahouse: { teapot: [743, 82], "bird cage": [650, 26], ...PLACES },
  "Koi Garden": { koi: [741, 72], willow: [650, 22], ...PLACES, "upper right prop": [560, 72], "lower right prop": [652, 232] },
  "Moon Rooftop": { rabbit: [741, 72], branch: [599, 45], ...PLACES },
  "Ink-wash Mountains": { brush: [741, 72], seal: [650, 22], ...PLACES },
};
/** Where the frame's point (x, y) is on the stage `r` in each view, and what every screen's view shows of it: from x, down to y. */
const VIEW = {
  "In game": { at: (r, x, y) => [r.x + (x * r.width) / 844, r.y + (y * r.width) / 844], shows: [0, 390] },
  "Close-up": { at: (r, x, y) => [r.x + r.width - ((812 - x) * r.height) / 167, r.y + (y * r.height) / 167], shows: [510, 160] },
};
const moving = (page) => page.evaluate(() => document.getAnimations().filter((a) => a.effect.target.closest(".board-stage .board")).length);
const marks = (page) => page.evaluate(() => [...document.querySelectorAll(".board-stage .board-spark")].filter((e) => e.getBoundingClientRect().width >= 7).length);
/** The stage's box, once the page has stopped scrolling back to it. */
async function stood(page) {
  const box = () => page.locator(".board-stage").boundingBox();
  let was = await box();
  for (let n = 0; n < 20; n++) {
    await sleep(250);
    const now = await box();
    if (now.y === was.y && now.y >= 0) return now;
    was = now;
  }
  return was;
}
/** Whether a tap at `at` on the stage starts something, once all is at rest; then leaves it to finish. */
async function played(page, press, at) {
  await until(page, () => document.getAnimations().every((a) => !a.effect.target.closest(".board-stage .board")), { timeout: 12_000 });
  await sleep(850);
  const [x, y] = at(await stood(page));
  if (press === "tap") await page.touchscreen.tap(x, y);
  else await page.mouse.click(x, y);
  await sleep(200);
  return (await moving(page)) > 0;
}
/** A finger put down at (x, y), drawn by `dy` and lifted, one move at a time: Chrome's own scroll gesture never moves on Linux. */
async function draw(finger, x, y, dy) {
  const touch = (type, at) => finger.send("Input.dispatchTouchEvent", { type, touchPoints: at === null ? [] : [{ x, y: at }] });
  await touch("touchStart", y);
  for (let n = 1; n <= 12; n++) { await touch("touchMove", y + (dy * n) / 12); await sleep(16); }
  await sleep(120);
  await touch("touchEnd", null);
}
/** A finger drawn up the stage's felt by 120 px: whether the page went with it, or had nowhere to go. */
async function dragged(page) {
  const ofPage = (what) => page.evaluate((w) => { const e = document.querySelector(".coll-page"); return w === "room" ? e.scrollHeight - e.clientHeight : e.scrollTop; }, what);
  if ((await ofPage("room")) < 60) return true;
  const r = await stood(page);
  const finger = await page.context().newCDPSession(page);
  const before = await ofPage("top");
  const x = r.x + r.width / 2;
  await draw(finger, x, r.y + r.height * 0.6, -120);
  await sleep(400);
  const after = await ofPage("top");
  await draw(finger, x, 300, 200);
  await sleep(400);
  return after > before + 40;
}

/** Each board on the stage, one owned and two not, in both views: what a tap plays, its named buttons and its marks. */
async function stage(page, device, press) {
  const shown = Object.entries(STAGE).filter(([name]) => !one || name === { teahouse: "Teahouse", moon: "Moon Rooftop", inkwash: "Ink-wash Mountains" }[one]).flatMap(([name, spots]) => Object.entries(VIEW).map(([view, { at, shows: [left, foot] }]) => ({
    name, view, at, spots: Object.entries(spots).filter(([, [x, y]]) => x >= left + 10 && y < foot) })));
  // The unowned tiles arrive when the shop settles. Report missing previews
  // independently so one absent board cannot hide the remaining interactions.
  await page.locator(".boards .coll-more .coll-tile").first().waitFor();
  const available = new Set(await page.locator(".boards .coll-tile-name").allTextContents());
  for (const name of new Set(shown.map((item) => item.name))) {
    await rep.check(`${device} Collection lists ${name}`, available.has(name) ? null : "missing table tile", page);
  }
  let picked = null;
  for (const { name, view, at, spots } of shown) {
    if (!available.has(name)) continue;
    // once a board: a tap on the tile already selected plays it where it is, and the page stays down there with it
    if (name !== picked) await page.locator(".coll-tile", { hasText: name })[press]();
    picked = name;
    // the page scrolls back up to the stage; a touch meanwhile would stop it
    await stood(page);
    await page.locator(".char-view .segmented-btn", { hasText: view })[press]();
    await sleep(900);
    const found = [];
    for (const [what, [x, y]] of spots) found.push([what, await played(page, press, (r) => at(r, x, y))]);
    await rep.check(`${device} ${name}, ${view}: a tap on each object, the middle and a prop plays, and bare felt does not`,
      found.every(([what, on]) => on === (what !== "felt")) ? null : JSON.stringify(found), page);
    if (process.env.SHOTS) await shot(page, `stage-${device}-${name.split(" ")[0]}-${view}`);
    const taps = await page.evaluate(() => [...document.querySelectorAll(".board-tap")].map((b) => {
      const r = b.getBoundingClientRect(); return [b.getAttribute("aria-label"), Math.round(r.width), Math.round(r.height)]; }));
    const named = taps.length === 2 && taps.every(([n, w, h]) => n && w >= 44 && h >= 44);
    await rep.check(`${device} ${name}, ${view}: each widget is a named button of 44px or more, and its mark shows`,
      named && (await marks(page)) === 2 ? null : JSON.stringify([taps, await marks(page)]), page);
    // a chip is tapped over 44 px, by its middle and near both ends, and stands clear of the switch and the picture
    const short = await page.evaluate(() => [...document.querySelectorAll(".board-pieces .char-move")].flatMap((b) => {
      const r = b.getBoundingClientRect(), y = r.top + r.height / 2;
      return [r.left + 10, r.left + r.width / 2, r.right - 10].flatMap((x) => [-21.5, 0, 21.5].filter((dy) => document.elementFromPoint(x, y + dy)?.closest("button") !== b)
        .map((dy) => `${b.textContent} at ${Math.round(x - r.left)}, ${dy}`));
    }));
    await rep.check(`${device} ${name}, ${view}: each chip is hit-testable over 44 px`, short.length ? short.join("; ") : null, page);
  }
  if (page.qa.d.touch) await rep.check(`${device} a drag that starts on the stage scrolls the page`, (await dragged(page)) ? null : "it stayed", page);
  const tile = page.locator(".coll-tile", { hasText: picked ?? "Classic Felt" });
  await tile.evaluate((e) => { e.scrollIntoView({ block: "center" }); });
  await sleep(300);
  const down = () => page.evaluate(() => document.querySelector(".coll-page").scrollTop);
  const before = await down();
  // by a place on the screen: the driver's own tap would scroll to what the tab bar covers
  const r = await tile.boundingBox();
  await (page.qa.d.touch ? page.touchscreen : page.mouse)[press](r.x + r.width / 2, r.y + 24);
  await sleep(1300);
  await rep.check(`${device} a tap on the selected board's tile leaves the page where it is`, (await down()) === before ? null : `${before} to ${await down()}`, page);
  await page.evaluate(() => { document.querySelector(".coll-page").scrollTop = 0; });
}

async function collection(browser, device) {
  const page = await open(browser, device, { ...OPTIONS, url: "#/collection", setup: signedIn(account("classic")), fakeSocket: fakeSocketScript([]) });
  const press = page.qa.d.touch ? "tap" : "click";
  await scenario(rep, `${device} Collection boards`, page, async () => {
    await page.locator(".coll-tabs .segmented-btn", { hasText: "Tables" })[press]();
    await scenario(rep, `${device} Collection stage`, page, () => stage(page, device, press));
    await page.locator(".coll-yours .coll-tile", { hasText: "New Year Courtyard" })[press]();
    const [saved] = await Promise.all([
      page.waitForResponse((r) => new URL(r.url()).pathname === "/api/me/look" && r.request().method() === "PUT", { timeout: 5000 }),
      page.locator(".coll-use")[press](),
    ]);
    await rep.check(`${device} Use saves the selected table`,
      saved.ok() && (await saved.json()).board === "newyear" ? null : "New Year Courtyard was not saved", page);
    await sleep(400);
    const used = await page.evaluate(() => [document.querySelector(".coll-use").textContent,
      document.querySelector(".coll-yours .coll-tile .coll-tick")?.closest(".coll-tile").querySelector(".coll-tile-name").textContent,
      document.documentElement.scrollWidth - innerWidth]);
    await rep.check(`${device} Use puts it in use`, JSON.stringify(used) === JSON.stringify(["In use", "New Year Courtyard", 0]) ? null : JSON.stringify(used), page);
  });
  await page.context().close();
}

/** Four at the table, from the deal to the round's end. */
const SEATED = ["phone-land-app", "phone-land-852", "phone-land-874", "phone-land-932", "phone-land-se", "phone-land-safari-short", "ipad11-land", "ipad-mini-port", "desktop"].filter(wanted);
const TABLES_OF = { bots: { names: ["Ann", "Bot 1", "Bot 2", "Bot 3"], humans: [0] }, people: { names: ["Ann", "Alice", "Bob", "Carol"], humans: [0, 1, 2, 3] }, long: { names: LONG_NAMES, humans: [0, 1, 2, 3] } };
const none = { trump: null, turn: null, trick: null, attacker_points: 0 };
const RESULT = { attacker_points: 50, kitty_points: 15, kitty_cards: ["S5", "H10", "D3", "D4", "C6", "C7", "S8", "H9"], winner_team: 0,
  level_change: 2, next_banker: 2, new_levels: ["4", "2"], games_won: [0, 0], point_scored: false, game_over: false };
const phases = (who) => ({
  deal: base({ ...none, phase: "deal", hand: hand(HAND25.slice(0, 14)), declare_options: [[12], [13]] }, { ...who, banker: null }),
  declare: base({ ...none, phase: "declare", declare_options: [[18]], current_declaration: { seat: 3, cards: ["H2", "H2"] } }, { ...who, banker: null }),
  theirs: base({ turn: 3, trick: { leader: 1, plays: plays(1, 2, 2) } }, { ...who, banker: 3 }),
  yours: base({ turn: 0, trick: { leader: 1, plays: plays(1, 3, 2) } }, { ...who, banker: 3 }),
  four: base({ turn: 0, tricks_done: 3, trick: { leader: 3, plays: [{ seat: 3, cards: ["HQ", "HQ", "HK", "HK"] }] },
    last_trick: { leader: 0, plays: plays(0, 4, 2), winner: 3, points: 10 } }, { ...who, banker: 3 }),
  end: base({ phase: "round_end", turn: null, trick: null, attacker_points: 50, hand: [], round_result: RESULT,
    last_trick: { leader: 0, plays: plays(0, 4, 1), winner: 0, points: 10 } }, { ...who, banker: 3 }),
});
/** What stands on what on the page now, among a board's widgets and props, the mat's corners and the companions, in the board's px. */
const standing = (page) => page.evaluate(() => {
  const u = new DOMMatrix(getComputedStyle(document.querySelector(".board-centre")).transform).a;
  const all = (sel, name, inset = 0) => [...document.querySelectorAll(sel)].map((e, n) => {
    const b = e.getBoundingClientRect();
    return { name: `${name}${e.dataset.slot ?? n}${name === "control " ? ` ${e.className.split(" ").slice(0, 2).join(".")}` : ""}`, x: b.left + inset * u, y: b.top + inset * u, w: b.width - 2 * inset * u, h: b.height - 2 * inset * u, seen: getComputedStyle(e).visibility !== "hidden" && b.width > 0 };
  });
  const widgets = all(".board-slot", "widget ");
  const props = all(".board-prop", "prop ", 3);
  const companions = all(".tc-walk", "companion ", 2);
  const controls = all(".opponent, .hud-more, .chat-launch, .last-trick-btn", "control ");
  const meets = (a, b) => a.x < b.x + b.w - 1 && b.x < a.x + a.w - 1 && a.y < b.y + b.h - 1 && b.y < a.y + a.h - 1;
  const over = (as, bs) => as.flatMap((a) => bs.filter((b) => a !== b && a.seen && b.seen && meets(a, b)).map((b) => `${a.name} on ${b.name}`));
  // a tap on the middle of a widget, and halfway to each of its sides, lands on bare felt
  const bare = ({ x, y, w, h }) => [[0, 0], [-1, 0], [1, 0], [0, -1], [0, 1]].every(([a, b]) => {
    const e = document.elementFromPoint(x + w * (0.5 + a / 4), y + h * (0.5 + b / 4));
    return e?.closest(".felt") && !e.closest("button, .card, .opponent");
  });
  const played = !document.querySelector(".phase-round_end");
  return [...widgets.filter((w) => played && w.seen && !bare(w)).map((w) => `${w.name} under something`), ...widgets.filter((w) => !w.seen).map((w) => `${w.name} not drawn`), ...over(widgets.slice(0, 1), widgets.slice(1)), ...over(widgets, props), ...over(props, controls),
    ...over(widgets, controls), ...over(companions, props), ...over(companions, widgets), ...over(companions, controls)];
});
/** Every main object of the board is drawn, and nothing stands on anything else, in every phase with four seated. */
async function seated(browser, device, board) {
  const page = await open(browser, device, { ...OPTIONS, setup: signedIn(account(board)), fakeSocket: fakeSocketScript([phases(TABLES_OF.bots).deal]) });
  await scenario(rep, `${device} ${board} seated`, page, async () => {
    await until(page, () => document.querySelectorAll(".board-slot").length === 2);
    await sleep(500);
    const wrong = [];
    const cases = Object.entries(TABLES_OF).flatMap(([who, names]) => Object.entries(phases(names)).map(([phase, f]) => [who, phase, f]));
    for (const [who, phase, f] of cases) {
      await push(page, f);
      // the companions step aside for a change of phase
      await sleep(1300);
      let found = await standing(page);
      // one passing a prop on its walk is let by: only where it stops counts
      for (let n = 0; n < 4 && found.some((f) => f.startsWith("companion")); n++) {
        await sleep(1000);
        found = await standing(page);
      }
      if (found.length) wrong.push([who, phase, ...found]);
      if (process.env.SHOTS && who !== "long") await shot(page, `seated-${board}-${device}-${who}-${phase}`);
    }
    await rep.check(`${device} ${board}: with four seated every main object is drawn and nothing stands on another`, wrong.map((w) => JSON.stringify(w)), page);
  });
  await page.context().close();
}

/** A touch window held upright that is too short for the upright tablet's table (phoneLayout.ts TABLET_UPRIGHT): the wide cross. */
DEVICES["touch-820x850"] = { w: 820, h: 850, touch: true, kb: 400 };
/** The boards' own styles as text: a dev server hands the file over, a build keeps it among its assets. */
async function boardStyles() {
  const direct = await fetch(`${BASE}src/boards/boards.css?direct`).catch(() => null);
  if (direct?.ok && (direct.headers.get("content-type") ?? "").includes("css")) return direct.text();
  const assets = path.join(path.dirname(fileURLToPath(import.meta.url)), "../dist/assets");
  return fs.readdirSync(assets).filter((f) => f.endsWith(".css")).map((f) => fs.readFileSync(path.join(assets, f), "utf8")).filter((css) => css.includes(".board-host")).join("\n");
}
/** Classic Felt's mark as the page draws it: the painted one's box and its middle from the board's centre, how bright
 *  each character's warm copy is and how far those two stand from the painted characters, whether the plain mark a table with no board draws shows, and the tags' ground. */
const markSeen = (page) => page.evaluate(() => {
  const box = (e) => { const b = e.getBoundingClientRect(); return [b.left, b.top, b.width, b.height].map((n) => Math.round(n * 10) / 10); };
  const [painted, ...warm] = [...document.querySelectorAll(".board-words")];
  /** The box of character `n` of the words in `e`. */
  const glyph = (e, n) => {
    const line = document.createTreeWalker(e, NodeFilter.SHOW_TEXT);
    let text = line.nextNode(), at = n;
    while (at >= text.length) { at -= text.length; text = line.nextNode(); }
    const r = document.createRange();
    r.setStart(text, at); r.setEnd(text, at + 1);
    return r.getBoundingClientRect();
  };
  const plain = document.querySelector(".table-emblem");
  const centre = document.querySelectorAll(".board-centre")[1]?.getBoundingClientRect();
  const ground = (sel) => { const e = document.querySelector(sel); return e ? getComputedStyle(e).backgroundColor.replace(/\s/g, "") : null; };
  const at = painted ? box(painted) : null;
  return { hosts: document.querySelectorAll(".board-host").length, at, off: at && centre ? [at[0] + at[2] / 2 - centre.left, at[1] + at[3] / 2 - centre.top].map(Math.round) : null,
    warm: warm.map((e) => Number(getComputedStyle(e.parentElement).opacity)), words: painted?.textContent ?? null,
    apart: Math.max(0, ...warm.map((e, n) => { const [a, b] = [glyph(e, n), glyph(painted, n)]; return Math.max(Math.abs(a.left - b.left), Math.abs(a.top - b.top)); })),
    plain: plain ? getComputedStyle(plain).display !== "none" && Number(getComputedStyle(plain).opacity) > 0 : false,
    lead: ground(".trick-play .lead-tag"), declared: ground(".trick-play .declare-tag") };
});
const [SOLID, CLEAR] = ["rgba(8,20,14,0.78)", "rgba(255,255,255,0.14)"];
/** Classic Felt's mark is its board's centre art: in one place and at one size from the deal to the play, on every
 *  table, the layouts' edges among them; and a table with no lamp has none of it, the boards' styles loaded or not. */
async function mark(browser) {
  const dressed = (yes) => async (page) => {
    await page.route("**/api/**", (r) => r.fulfill({ status: 404, json: { detail: "none" } }));
    await page.route("**/api/auth/config", (r) => r.fulfill({ json: { google_client_id: "cid", collection: true, classic: yes } }));
  };
  const { deal, declare, theirs } = phases(TABLES_OF.bots);
  const frames = [["deal", deal], ["declaring", { ...declare, current_declaration: { seat: 2, cards: ["H2", "H2"] } }], ["play", theirs]];
  const css = await boardStyles();
  for (const device of ["phone-land", "phone-land-se", "ipad11-land", "touch-820x850", "ipad-mini-port", "desktop", "desktop-1280x700"]) {
    for (const lamp of [true, false]) {
      const page = await open(browser, device, { ...OPTIONS, setup: dressed(lamp), fakeSocket: fakeSocketScript([deal]) });
      await scenario(rep, `${device} Classic's mark, ${lamp ? "with the lamp" : "with no lamp"}`, page, async () => {
        // with the lamp, the samples wait for the painted words: the board's art loads after the table
        await until(page, (lit) => document.querySelector(".hand .card") && (lit ? document.querySelectorAll(".board-words").length === 3 : !document.querySelector(".board-host")), { arg: lamp });
        if (lamp) await sleep(500);
        // a table with no lamp, in a page that drew a board before: its styles stay
        if (!lamp) await page.addStyleTag({ content: css });
        const seen = {};
        for (const [name, frame] of frames) { await push(page, frame); await sleep(700); seen[name] = await markSeen(page); }
        const all = Object.values(seen);
        const still = all.every((s) => JSON.stringify(s.at) === JSON.stringify(all[0].at));
        const ok = lamp
          ? all.every((s) => s.hosts === 1 && s.words === "升级" && s.warm.join() === "0,0" && s.apart < 0.5 && !s.plain && s.off[0] === 0 && s.off[1] === 0) && still
            && seen.play.lead === SOLID && seen.declaring.declared === SOLID
          : css.includes(".board-host") && all.every((s) => s.hosts === 0 && s.at === null) && seen.play.plain
            && (seen.play.lead === CLEAR) === !/^phone/.test(device);
        await rep.check(`${device} Classic's mark, ${lamp ? "with the lamp: painted at the board's centre, in one place and at one size from the deal to the play, faint, for the lamp is off until it is tapped, its tags solid" : "with no lamp: none is painted, the plain mark and the tags are the table's own, the boards' styles loaded or not"}`, ok ? null : JSON.stringify(seen), page);
      });
      await page.context().close();
    }
  }
}

const browser = await launch();
try {
  if (!one && wanted("mark")) await mark(browser);
  for (const d of ["phone-land-852", "phone-port"].filter(wanted)) for (const board of ALL) { await anytime(browser, d, board); await cardsWin(browser, d, board); }
  for (const d of SEATED) for (const board of ALL) await seated(browser, d, board);
  for (const d of TABLES) for (const board of DRAWN) await table(browser, d, board);
  for (const d of one ? [] : ["phone-land-app"].filter(wanted)) {
    await early(browser, d, { board: "newyear", slot: "R", lit: 1700 });
    await early(browser, d, { board: "parlour", slot: "E", lit: 1700 });
    await early(browser, d, { board: "market", slot: "E", lit: 2400 });
    await willow(browser, d);
  }
  if (!one || one === "newyear") {
    for (const d of ["phone-land-app", "phone-land", "phone-land-se", "phone-land-932", "ipad11-land", "ipad13-land", "ipad-mini-port", "ipad11-port", "ipad13-port", "ipad-mini-land", "desktop", "desktop-1920"].filter(wanted)) await light(browser, d);
  }
  for (const d of ["phone-land-app"].filter(wanted)) {
    for (const board of DRAWN) await hops(browser, d, board);
    await hops(browser, d, one ?? "newyear", { still: true });
  }
  if (!one || one === "parlour") {
    // upright, an iPad's left seat has its card where the snowman's foot would be
    for (const d of ["ipad-mini-port", "ipad11-port", "ipad13-port"].filter(wanted)) await hops(browser, d, "parlour", { all: true });
    for (const d of ["phone-land-app", "phone-land", "phone-land-max", "ipad11-land", "desktop"].filter(wanted)) await readable(browser, d);
  }
  for (const d of [...TABLES, ...["phone-land-max", "ipad-mini-land", "ipad13-land", "ipad11-port", "desktop-1920", "desktop-1280x700"].filter(wanted)]) {
    if (!one || one === "newyear") await windows(browser, d);
    for (const board of ["koi", ...PREVIEWS].filter((b) => !one || b === one)) await windows(browser, d, board);
    if (!one || one === "koi") await water(browser, d);
  }
  for (const d of one ? [] : ["phone-land-app"].filter(wanted)) {
    await plain(browser, d, account("classic", false), "Classic");
    await classic(browser, d);
    await plain(browser, d, account("newyear", false), "the switch off");
    await plain(browser, d, account("a-later-board"), "a board this build does not know");
  }
  for (const d of PAGES) await collection(browser, d);
} finally {
  await browser.close();
}
process.exit(rep.done());
