// The guides' interactive figures, each a ```cards block with its own kind:
//
// - `play`: a trick player. The trick plays out card by card: the lead (or a
//   throw that fails and is cut back to its forced part), each follow with
//   that player's holding in the led suit, then the winner collecting and the
//   points tallied. Step and replay controls.
// - `ladder`: the trump order for a trump suit (or no trump) and a level,
//   with a suit and level switch.
// - `quiz`: a position, the options as buttons, and the answer with its
//   reason in a <details> that opens on a pick.
//
// Progressive enhancement: the static HTML is the finished figure. A trick
// player shows every play, the winner and the numbered steps as text; a quiz
// shows its options and a closed answer anyone can open; a ladder shows its
// default order. One inline script (INTERACTIVE_JS) adds the controls. With
// reduced motion nothing moves by itself and nothing slides.
//
// server/tests/test_guide_examples.py checks every play and quiz block in the
// engine (legal leads and follows, the winner, the points, the tally) and
// checks __fixtures__/ladders.json, which the ladder script is tested on, for
// every suit and level.

import { card, DiagramError, esc, onResetIds, spoken, zhText, type Lang } from "./cards.ts";
import { HOWTO_JS, howtoConfig } from "./howto.ts";
import { TOK } from "../tokens.ts";

const RANKS = ["2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A"];
const W = 50;
const H = 70;
const STEP = 19;
const GOLD = TOK.gold;
const LABEL = TOK.guideLabel;

type Inline = (text: string) => string;

// Every card face once, as <use> targets for every interactive figure on the
// page: site.ts puts cardDefs() on a page that has one, and the ladder's
// script redraws by pointing at them, so it never writes markup.
const ALL_CODES = ["BJ", "LJ", ...["S", "H", "D", "C"].flatMap((s) => RANKS.map((r) => s + r))];

export function cardDefs(): string {
  return `<svg class="gi-defs" width="0" height="0" aria-hidden="true" focusable="false"><defs>`
    + ALL_CODES.map((c) => `<g id="gic-${c}">${card(c, 0, 0)}</g>`).join("") + `</defs></svg>`;
}

function bars(value: string | undefined): string[] {
  return value === undefined ? [] : value.split("|").map((s) => s.trim());
}

function codes(group: string): string[] {
  const out = group.trim().split(/\s+/).filter(Boolean);
  for (const c of out) {
    if (!ALL_CODES.includes(c)) throw new DiagramError(`unknown card code ${JSON.stringify(c)}`);
  }
  return out;
}

function groupWidth(n: number): number {
  return n === 0 ? 0 : W + (n - 1) * STEP;
}

function colon(lang: Lang): string {
  return lang === "en" ? ": " : "：";
}

function spokenList(cards: string[], lang: Lang): string {
  return cards.map((c) => spoken(c, lang)).join(lang === "en" ? ", " : "、");
}

function points(cards: string[]): number {
  return cards.reduce((n, c) => {
    const r = c.slice(1);
    return n + (r === "5" ? 5 : r === "10" || r === "K" ? 10 : 0);
  }, 0);
}

/** A card drawn from the page's sprite (cardDefs), raised and ringed when `lift`. */
export function useCard(code: string, x: number, y: number, lift = false): string {
  if (!ALL_CODES.includes(code)) throw new DiagramError(`unknown card code ${JSON.stringify(code)}`);
  const ty = lift ? y - 10 : y;
  const ring = lift ? `<rect x="${x - 1.5}" y="${ty - 1.5}" width="${W + 3}" height="${H + 3}" rx="7" fill="none" stroke="${GOLD}" stroke-width="2.5"/>` : "";
  return `${ring}<use href="#gic-${code}" x="${x}" y="${ty}"/>`;
}

let counter = 0;
onResetIds(() => {
  counter = 0;
});

/** A small row of cards, the ones in `lift` raised and ringed. */
export function row(cards: string[], lift: string[], label: string): string {
  const raised = [...lift];
  const top = raised.length ? 12 : 2;
  const parts = cards.map((c, i) => {
    const k = raised.indexOf(c);
    if (k >= 0) raised.splice(k, 1);
    return useCard(c, 2 + i * STEP, top, k >= 0);
  });
  const w = groupWidth(cards.length) + 4;
  const a11y = label ? `role="img" aria-label="${esc(label)}"` : 'aria-hidden="true"';
  return `<svg class="gi-row" viewBox="0 0 ${w} ${top + H + 2}" style="--gi-w:${w}px" ${a11y}>${parts.join("")}</svg>`;
}

const T = {
  en: {
    replay: "Replay", back: "Back", next: "Next", play: "Play", pause: "Pause",
    step: "Step {n} of {t}", holds: "{who} holds", out: "{who} is out of the suit led, and holds",
    tally: "Attackers {a} → {b}", toAtt: "+{p} to the attackers", toDef: "{p} kept from the attackers",
    none: "No points in this trick", sumAtt: "to the attackers", sumDef: "to the defenders",
    answer: "Answer", pick: "Pick a play", right: "Right.", wrong: "Not this one.",
    suit: "Trump suit", level: "Level", nt: "No trump", trumpOf: "{n} of the 108 cards are trump.",
    you: "Your hand", trick: "The trick so far",
    sides: "Then the side suits, A high.", sidesLevel: "Then the side suits; their {r}s have moved up into trump.",
    g: { bj: "Big jokers", lj: "Little jokers", main: "{c}", other: "Other {r}s, equal", all: "All {r}s, equal",
      run: "{s}, {top} down" },
    suitName: { S: "Spades", H: "Hearts", D: "Diamonds", C: "Clubs" },
    status: "{s} trump, {r}s as the level: {n} of the 108 cards are trump.",
    statusNt: "No trump, {r}s as the level: {n} of the 108 cards are trump.",
    controls: "Trick controls",
  },
  zh: {
    replay: "重播", back: "上一步", next: "下一步", play: "播放", pause: "暂停",
    step: "第 {n}/{t} 步", holds: "{who}手里这门的牌", out: "{who}这门已经没了，手里有",
    tally: "闲家 {a} → {b} 分", toAtt: "闲家 +{p} 分", toDef: "{p} 分没让闲家拿到",
    none: "这一轮没有分", sumAtt: "归闲家", sumDef: "庄家方守住",
    answer: "答案", pick: "选一手", right: "答对了。", wrong: "不是这手。",
    suit: "主花色", level: "级牌", nt: "无主", trumpOf: "108 张里有 {n} 张主。",
    you: "你的手牌", trick: "这一轮已经出的牌",
    sides: "然后是各门副牌，A 最大。", sidesLevel: "然后是各门副牌，{r} 已经算主，不在里面。",
    g: { bj: "大王", lj: "小王", main: "{c}", other: "副 {r}，一样大", all: "所有 {r}，一样大", run: "其余{s}，从 {top} 往下" },
    suitName: { S: "黑桃", H: "红桃", D: "方块", C: "梅花" },
    status: "{s}做主，打 {r}：108 张里有 {n} 张主。",
    statusNt: "无主，打 {r}：108 张里有 {n} 张主。",
    controls: "播放控制",
  },
  hant: {
    replay: "重播", back: "上一步", next: "下一步", play: "播放", pause: "暫停",
    step: "第 {n}/{t} 步", holds: "{who}手裡這門的牌", out: "{who}這門已經沒了，手裡有",
    tally: "閒家 {a} → {b} 分", toAtt: "閒家 +{p} 分", toDef: "{p} 分沒讓閒家拿到",
    none: "這一輪沒有分", sumAtt: "歸閒家", sumDef: "莊家方守住",
    answer: "答案", pick: "選一手", right: "答對了。", wrong: "不是這手。",
    suit: "主花色", level: "級牌", nt: "無主", trumpOf: "108 張裡有 {n} 張主。",
    you: "你的手牌", trick: "這一輪已經出的牌",
    sides: "然後是各門副牌，A 最大。", sidesLevel: "然後是各門副牌，{r} 已經算主，不在裡面。",
    g: { bj: "大王", lj: "小王", main: "{c}", other: "副 {r}，一樣大", all: "所有 {r}，一樣大", run: "其餘{s}，從 {top} 往下" },
    suitName: { S: "黑桃", H: "紅心", D: "方塊", C: "梅花" },
    status: "{s}做主，打 {r}：108 張裡有 {n} 張主。",
    statusNt: "無主，打 {r}：108 張裡有 {n} 張主。",
    controls: "播放控制",
  },
} as const;

function fill(s: string, v: Record<string, string | number>): string {
  return s.replace(/\{(\w+)\}/g, (_, k: string) => String(v[k]));
}

// ------------------------------------------------------------- trick player

/** Where each compass seat's cards sit on the 340 × 290 table. */
export const SPOT: Record<string, { cx: number; top: number; ly: number }> = {
  N: { cx: 170, top: 48, ly: 38 },
  S: { cx: 170, top: 174, ly: 266 },
  W: { cx: 62, top: 112, ly: 104 },
  E: { cx: 278, top: 112, ly: 104 },
};
const TABLE_W = 340;
const TABLE_H = 284;

export interface PlayBlock {
  names: string[];
  seats: string[];
  plays: string[][];
  holds: string[][];
  attempt: string[] | null;
  winner: number;
  say: string[];
  fail: string;
  attack: number[];
  tally: [number, number] | null;
}

export function parsePlay(f: Record<string, string>): PlayBlock {
  const plays = bars(f.plays).map(codes);
  const names = bars(f.names);
  const seats = (f.seats ?? "").split(/\s+/).filter(Boolean);
  const holds = bars(f.holds).map(codes);
  if (plays.length !== 4) throw new DiagramError("play needs four plays");
  if (names.length !== 4 || seats.length !== 4) throw new DiagramError("play needs four names and four seats");
  if ([...seats].sort().join("") !== "ENSW") throw new DiagramError("play seats are N E S W in play order");
  if (holds.length !== 4) throw new DiagramError("play needs four holdings");
  const winner = Number(f.winner ?? "0") - 1;
  if (!(winner >= 0 && winner < 4)) throw new DiagramError("play winner must name a play (1-based)");
  const say = bars(f.say);
  if (say.length !== 5) throw new DiagramError("play needs five says: one per play and the result");
  const attempt = f.attempt ? codes(f.attempt) : null;
  if (attempt && !f.fail) throw new DiagramError("a play with an attempt needs a fail say");
  const attack = (f.attack ?? "").split(/\s+/).filter(Boolean).map(Number);
  if (attack.length !== 2 || attack.some((n) => !(n >= 1 && n <= 4))) throw new DiagramError("play attack names two plays");
  const tallyNums = (f.tally ?? "").split(/\s+/).filter(Boolean).map(Number);
  const tally = tallyNums.length === 2 ? [tallyNums[0], tallyNums[1]] as [number, number] : null;
  return { names, seats, plays, holds, attempt, winner, say, fail: f.fail ?? "", attack: attack.map((n) => n - 1), tally };
}

function seatGroup(cards: string[], seat: string, cls: string, attrs: string): string {
  const s = SPOT[seat];
  const gw = groupWidth(cards.length);
  const x = s.cx - gw / 2;
  return `<g class="${cls}"${attrs}>${cards.map((c, i) => useCard(c, x + i * STEP, s.top)).join("")}</g>`;
}

export function renderPlay(f: Record<string, string>, lang: Lang, inline: Inline): string {
  const b = parsePlay(f);
  const t = T[lang];
  counter += 1;
  const id = `gi${counter}`;
  const pre = b.attempt ? 2 : 1; // steps before the first follow
  const total = pre + 3 + 1;
  const win = b.seats[b.winner];
  const ws = SPOT[win];
  const toward = (seat: string) => {
    const s = SPOT[seat];
    return `--dx:${ws.cx - s.cx}px;--dy:${ws.top - s.top}px`;
  };
  const parts: string[] = [];
  b.seats.forEach((seat, i) => {
    const s = SPOT[seat];
    const tag = b.attack.includes(i) ? (lang === "en" ? "att" : zhText(lang, "闲", "閒")) : (lang === "en" ? "def" : zhText(lang, "庄", "莊"));
    parts.push(`<text x="${s.cx}" y="${s.ly}" fill="${LABEL}" font-size="12" font-weight="600" text-anchor="middle">${esc(b.names[i])}`
      + `<tspan fill="${TOK.textDim}" font-weight="400"> · ${tag}</tspan></text>`);
  });
  // the winner's ring, drawn under the cards
  const wgw = groupWidth(b.plays[b.winner].length);
  parts.push(`<rect class="gi-ring" data-from="${total}" x="${ws.cx - wgw / 2 - 6}" y="${ws.top - 6}" width="${wgw + 12}" height="${H + 12}" rx="9" fill="${GOLD}" fill-opacity=".16" stroke="${GOLD}" stroke-width="2.5"/>`);
  if (b.attempt) {
    parts.push(seatGroup(b.attempt, b.seats[0], "gi-c gi-pre", ` data-from="1" data-to="1"`));
  }
  b.plays.forEach((p, i) => {
    const from = i === 0 ? pre : pre + i;
    parts.push(seatGroup(p, b.seats[i], "gi-c", ` data-from="${from}" style="${toward(b.seats[i])}"`));
  });
  const pts = points(b.plays.flat());
  const attWins = b.attack.includes(b.winner);
  const result = pts === 0 ? t.none : fill(attWins ? t.toAtt : t.toDef, { p: pts });
  const cy = (SPOT.N.top + H + SPOT.S.top) / 2;
  parts.push(`<g class="gi-pre gi-sum" data-from="${total}"><rect x="${TABLE_W / 2 - 52}" y="${cy - 24}" width="104" height="48" rx="10" fill="${TOK.ground}" fill-opacity=".88" stroke="${GOLD}"/>`
    + `<text x="${TABLE_W / 2}" y="${cy - 2}" fill="${GOLD}" font-size="18" font-weight="800" text-anchor="middle">${pts ? `+${pts}` : "0"}</text>`
    + `<text x="${TABLE_W / 2}" y="${cy + 15}" fill="${LABEL}" font-size="10.5" text-anchor="middle">${esc(attWins ? t.sumAtt : t.sumDef)}</text></g>`);
  const alt = b.plays.map((p, i) => `${b.names[i]}${colon(lang)}${spokenList(p, lang)}`).join(lang === "en" ? "; " : "；");
  const svg = `<svg class="gi-table" viewBox="0 0 ${TABLE_W} ${TABLE_H}" role="img" aria-labelledby="${id}t" `
    + `font-family="system-ui, -apple-system, 'Segoe UI', sans-serif"><title id="${id}t">${esc(alt)}</title>${parts.join("")}</svg>`;

  // the steps, as text: each with that player's holding in the led suit
  const steps: string[] = [];
  const out = (f.out ?? "").split(/\s+/).filter(Boolean).map((n) => Number(n) - 1);
  const hold = (i: number, lift: string[]) => {
    const who = b.names[i];
    const label = (out.includes(i) ? fill(t.out, { who }) : fill(t.holds, { who }));
    return `<div class="gi-hold"><span>${esc(label)}</span>${row(b.holds[i], lift, `${label}${colon(lang)}${spokenList(b.holds[i], lang)}`)}</div>`;
  };
  if (b.attempt) {
    steps.push(`<li data-step="1"><p>${inline(b.say[0])}</p>${hold(0, b.attempt)}</li>`);
    steps.push(`<li data-step="2"><p>${inline(b.fail)}</p>${hold(0, b.plays[0])}</li>`);
  } else {
    steps.push(`<li data-step="1"><p>${inline(b.say[0])}</p>${hold(0, b.plays[0])}</li>`);
  }
  for (let i = 1; i < 4; i++) steps.push(`<li data-step="${pre + i}"><p>${inline(b.say[i])}</p>${hold(i, b.plays[i])}</li>`);
  const tallyLine = b.tally ? ` <strong>${esc(fill(t.tally, { a: b.tally[0], b: b.tally[1] }))}</strong>` : "";
  steps.push(`<li data-step="${total}"><p>${inline(b.say[4])}</p><p class="gi-res">${esc(result)}${lang === "en" ? "." : "。"}${tallyLine}</p></li>`);

  const controls = `<div class="gi-ctl" role="group" aria-label="${t.controls}" hidden>`
    + `<button type="button" data-gi="replay" aria-label="${t.replay}">⟲</button>`
    + `<button type="button" data-gi="back" aria-label="${t.back}">‹</button>`
    + `<button type="button" data-gi="play" aria-label="${t.play}">▶</button>`
    + `<button type="button" data-gi="next" aria-label="${t.next}">›</button>`
    + `<span class="gi-n" aria-hidden="true"></span></div>`;
  const caption = f.caption ? `<figcaption>${inline(f.caption)}</figcaption>` : "";
  return `<figure class="gi gi-play" data-gi-play data-total="${total}" tabindex="-1">${svg}${controls}`
    + `<ol class="gi-steps" aria-live="polite">${steps.join("")}</ol>${caption}</figure>`;
}

// ------------------------------------------------------------- trump ladder

// The page script's ladder, plain ES5. ladderOrder below is the build's;
// interactive.test.ts holds both to __fixtures__/ladders.json, which the
// server tests hold to the engine.
export const LADDER_JS = `
function gicLadder(trump, rank) {
  var R = ["2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A"], out = [["BJ"], ["LJ"]], i;
  var others = ["S", "H", "D", "C"].filter(function (s) { return s !== trump; });
  if (trump === "NT") { out.push(["S", "H", "D", "C"].map(function (s) { return s + rank; })); return out; }
  out.push([trump + rank]);
  out.push(others.map(function (s) { return s + rank; }));
  for (i = R.length - 1; i >= 0; i--) if (R[i] !== rank) out.push([trump + R[i]]);
  return out;
}
`;

/** Every trump card once, grouped by strength, highest first. */
export function ladderOrder(trump: string, rank: string): string[][] {
  const suits = ["S", "H", "D", "C"];
  if (trump === "NT") return [["BJ"], ["LJ"], suits.map((s) => s + rank)];
  const run = [...RANKS].reverse().filter((r) => r !== rank).map((r) => [trump + r]);
  return [["BJ"], ["LJ"], [trump + rank], suits.filter((s) => s !== trump).map((s) => s + rank), ...run];
}

const SUIT_SIGN: Record<string, string> = { S: "♠", H: "♥", D: "♦", C: "♣" };

/** The ladder's rungs: groups of equal cards, the trump suit's run as one rung. */
export function ladderRungs(trump: string, rank: string, lang: Lang): { cards: string[]; label: string }[] {
  const g = T[lang].g;
  const order = ladderOrder(trump, rank);
  const rungs: { cards: string[]; label: string }[] = [{ cards: order[0], label: g.bj }, { cards: order[1], label: g.lj }];
  if (trump === "NT") {
    rungs.push({ cards: order[2], label: fill(g.all, { r: rank }) });
    return rungs;
  }
  rungs.push({ cards: order[2], label: fill(g.main, { c: SUIT_SIGN[trump] + rank }) });
  rungs.push({ cards: order[3], label: fill(g.other, { r: rank }) });
  const run = order.slice(4).flat();
  rungs.push({ cards: run, label: fill(g.run, { s: T[lang].suitName[trump as "S"], top: run[0].slice(1) }) });
  return rungs;
}

export function trumpCount(trump: string): number {
  return trump === "NT" ? 12 : 36;
}

function rungHtml(r: { cards: string[]; label: string }): string {
  const w = groupWidth(r.cards.length) + 4;
  const svg = `<svg viewBox="0 0 ${w} ${H + 4}" style="--gi-w:${w}px" aria-hidden="true">${r.cards.map((c, i) => `<use href="#gic-${c}" x="${2 + i * STEP}" y="2"/>`).join("")}</svg>`;
  return `<li>${svg}<span>${esc(r.label)}</span></li>`;
}

export function ladderStatus(trump: string, rank: string, lang: Lang): string {
  const t = T[lang];
  return trump === "NT"
    ? fill(t.statusNt, { r: rank, n: trumpCount(trump) })
    : fill(t.status, { s: t.suitName[trump as "S"], r: rank, n: trumpCount(trump) });
}

export function renderLadder(f: Record<string, string>, lang: Lang, inline: Inline): string {
  const trump = f.trump ?? "";
  const rank = f.rank ?? "";
  if (!["S", "H", "D", "C", "NT"].includes(trump) || !RANKS.includes(rank)) throw new DiagramError("ladder needs trump and rank");
  const t = T[lang];
  const rungs = ladderRungs(trump, rank, lang);
  const spokenRungs = rungs.map((r) => `${r.label}${colon(lang)}${spokenList(r.cards, lang)}`).join(lang === "en" ? "; " : "；");
  const suitButtons = ["S", "H", "D", "C", "NT"].map((s) => `<button type="button" data-suit="${s}" aria-pressed="${s === trump}"`
    + `${s === "NT" ? "" : ` aria-label="${t.suitName[s as "S"]}"`}${s === "H" || s === "D" ? ' class="red"' : ""}>${s === "NT" ? t.nt : SUIT_SIGN[s]}</button>`).join("");
  const options = RANKS.map((r) => `<option value="${r}"${r === rank ? " selected" : ""}>${r}</option>`).join("");
  const controls = `<div class="gi-lctl" hidden><div role="group" aria-label="${t.suit}">${suitButtons}</div>`
    + `<label>${t.level} <select data-level>${options}</select></label></div>`;
  const sides = rank ? fill(t.sidesLevel, { r: rank }) : t.sides;
  const caption = f.caption ? inline(f.caption) : esc(ladderStatus(trump, rank, lang));
  return `<figure class="gi gi-ladder" data-gi-ladder data-trump="${trump}" data-rank="${rank}">${controls}`
    + `<ol class="gi-rungs" aria-label="${esc(spokenRungs)}">${rungs.map(rungHtml).join("")}</ol>`
    + `<p class="gi-sides">${esc(sides)}</p><figcaption aria-live="polite">${caption}</figcaption></figure>`;
}

// --------------------------------------------------------------------- quiz

export interface QuizBlock {
  names: string[];
  plays: string[][];
  hand: string[];
  options: string[][];
  answer: number;
}

export function parseQuiz(f: Record<string, string>): QuizBlock {
  const names = bars(f.names).filter(Boolean);
  const plays = f.plays ? bars(f.plays).map(codes) : [];
  if (names.length !== plays.length) throw new DiagramError("quiz needs one name per play");
  const hand = codes(f.hand ?? "");
  if (!hand.length) throw new DiagramError("quiz needs a hand");
  const options = bars(f.options).map(codes);
  if (options.length < 2 || options.length > 4) throw new DiagramError("quiz needs 2 to 4 options");
  const answer = Number(f.answer ?? "0") - 1;
  if (!(answer >= 0 && answer < options.length)) throw new DiagramError("quiz answer must name an option (1-based)");
  if (!f.ask || !f.why) throw new DiagramError("quiz needs ask and why");
  return { names, plays, hand, options, answer };
}

/** A card as text, ♥ and ♦ in red: "♠Q", "<span class="red">♥K</span>". */
function cardText(c: string, lang: Lang): string {
  if (c === "BJ" || c === "LJ") return esc(spoken(c, lang));
  const t = SUIT_SIGN[c[0]] + c.slice(1);
  return c[0] === "H" || c[0] === "D" ? `<span class="red">${t}</span>` : t;
}

export function renderQuiz(f: Record<string, string>, lang: Lang, inline: Inline): string {
  const q = parseQuiz(f);
  const t = T[lang];
  const letters = "ABCD";
  const trick = q.plays.length
    ? `<div class="gi-qtrick"><span>${t.trick}</span><ul>${q.plays.map((p, i) => `<li>${row(p, [], `${q.names[i]}${colon(lang)}${spokenList(p, lang)}`)}<span>${esc(q.names[i])}</span></li>`).join("")}</ul></div>`
    : "";
  const hand = `<div class="gi-qhand"><span>${t.you}</span>${row(q.hand, [], `${t.you}${colon(lang)}${spokenList(q.hand, lang)}`)}</div>`;
  const opts = q.options.map((o, i) => `<li data-opt="${i === q.answer ? "y" : "n"}"><strong>${letters[i]}.</strong> `
    + `${row(o, [], "")}<span class="gi-ol">${o.map((c) => cardText(c, lang)).join(" ")}</span></li>`).join("");
  return `<figure class="gi gi-quiz" data-gi-quiz><p class="gi-ask">${inline(f.ask)}</p>${trick}${hand}`
    + `<ol class="gi-opts" aria-label="${t.pick}">${opts}</ol>`
    + `<details class="gi-ans"><summary>${t.answer}</summary><p><strong>${letters[q.answer]}.</strong> ${inline(f.why)}</p></details></figure>`;
}

// ------------------------------------------------------------ page support

export const INTERACTIVE_CSS = `
  .gi { margin: 20px 0; padding: 12px; border: 1px solid ${TOK.edgeRaised}; border-radius: 14px; background: ${TOK.page}; }
  .gi figcaption { margin-top: 8px; font-size: 14px; color: ${TOK.textDim}; }
  .gi svg { display: block; height: auto; }
  .gi-defs { position: absolute; width: 0; height: 0; overflow: hidden; }
  .gi-table { width: 100%; max-width: 420px; margin: 0 auto; border-radius: 12px;
              background: radial-gradient(ellipse at 50% 45%, ${TOK.guideFeltHi} 0%, ${TOK.felt2} 60%, ${TOK.guideFeltLo} 100%); }
  .gi-play:not(.gi-js) .gi-pre { display: none; }
  .gi-c { transition: transform .45s ease-out, opacity .45s ease-out; }
  .gi-js .gi-c[data-off], .gi-js .gi-ring[data-off], .gi-js .gi-sum[data-off] { opacity: 0; }
  .gi-js .gi-c[data-off] { transform: translateY(14px); }
  .gi-js.gi-done .gi-c:not(.gi-pre) { transform: translate(var(--dx), var(--dy)) scale(.92); opacity: .35; }
  .gi-ring, .gi-sum { transition: opacity .3s; }
  .gi-steps { margin: 10px 0 0; padding-left: 22px; }
  .gi-steps li { margin: 0 0 10px; color: ${TOK.guideLabel}; }
  .gi-steps p { margin: 0 0 4px; }
  .gi-js .gi-steps { list-style: none; padding: 0; min-height: 132px; }
  .gi-js .gi-steps li:not([data-now]) { display: none; }
  .gi-hold { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 10px; font-size: 13px; color: ${TOK.textDim}; }
  .gi-row { width: calc(var(--gi-w) * .72); max-width: 100%; }
  .gi-res { font-size: 15px; color: ${TOK.gold}; }
  .gi-res strong { color: ${TOK.text}; margin-left: 6px; }
  .gi-ctl[hidden], .gi-lctl[hidden] { display: none; }
  .gi-ctl { display: flex; align-items: center; gap: 8px; margin-top: 10px; }
  .gi-ctl button, .gi-lctl button { min-width: 44px; min-height: 44px; border: 1px solid ${TOK.edgeRaised}; border-radius: 12px;
                    background: ${TOK.raised}; color: ${TOK.text}; font: 700 20px/1 system-ui, sans-serif; cursor: pointer; }
  .gi-ctl button:focus-visible, .gi-lctl button:focus-visible, .gi-lctl select:focus-visible, .gi-opts button:focus-visible,
  .gi-ans summary:focus-visible { outline: 2px solid ${TOK.gold}; outline-offset: 2px; }
  .gi-ctl button:disabled { opacity: .4; cursor: default; }
  .gi-n { margin-left: auto; font-size: 14px; color: ${TOK.textDim}; }
  .gi-lctl { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin-bottom: 10px; }
  .gi-lctl [role="group"] { display: flex; gap: 6px; }
  .gi-lctl button { font-size: 18px; padding: 0 10px; }
  .gi-lctl button.red { color: ${TOK.guideRedInk}; }
  .gi-lctl button[aria-pressed="true"] { border-color: ${TOK.gold}; background: ${TOK.guidePick}; }
  .gi-lctl label { font-size: 15px; color: ${TOK.guideLabel}; }
  .gi-lctl select { min-height: 44px; margin-left: 4px; padding: 0 8px; border: 1px solid ${TOK.edgeRaised}; border-radius: 10px;
                    background: ${TOK.raised}; color: ${TOK.text}; font-size: 16px; }
  .gi-rungs { display: flex; flex-wrap: wrap; align-items: flex-start; gap: 10px 6px; margin: 0; padding: 0; list-style: none; }
  .gi-rungs li { display: flex; flex-direction: column; align-items: center; gap: 4px; font-size: 12px; color: ${TOK.guideLabel}; text-align: center; }
  .gi-rungs li { position: relative; }
  .gi-rungs li + li { padding-left: 14px; }
  .gi-rungs li + li::before { content: "›"; position: absolute; left: 1px; top: 18px; color: ${TOK.gold}; font-size: 18px; font-weight: 700; }
  .gi-rungs svg { width: calc(var(--gi-w) * .8); }
  .gi-sides { margin: 8px 0 0; font-size: 14px; color: ${TOK.textDim}; }
  .gi-anim-in .gi-rungs li { animation: gi-in .35s ease-out both; }
  .gi-anim-in .gi-rungs li:nth-child(2) { animation-delay: .05s; } .gi-anim-in .gi-rungs li:nth-child(3) { animation-delay: .1s; }
  .gi-anim-in .gi-rungs li:nth-child(4) { animation-delay: .15s; } .gi-anim-in .gi-rungs li:nth-child(5) { animation-delay: .2s; }
  @keyframes gi-in { from { opacity: 0; transform: translateY(8px); } to { opacity: 1; transform: none; } }
  .gi-ask { margin: 0 0 8px; color: ${TOK.text}; }
  .gi-qtrick, .gi-qhand { margin: 6px 0; font-size: 13px; color: ${TOK.textDim}; }
  .gi-qtrick ul { display: flex; flex-wrap: wrap; gap: 4px 14px; margin: 4px 0 0; padding: 0; list-style: none; }
  .gi-qtrick li { display: flex; flex-direction: column; align-items: center; font-size: 12px; }
  .gi-opts { margin: 8px 0; padding-left: 0; list-style: none; }
  .gi-opts li { display: flex; align-items: center; gap: 10px; margin: 6px 0; }
  .gi-opts button { display: flex; align-items: center; gap: 10px; width: 100%; min-height: 52px; padding: 4px 10px; text-align: left;
                    border: 1px solid ${TOK.edgeRaised}; border-radius: 12px; background: ${TOK.raised}; color: ${TOK.text}; font: inherit; cursor: pointer; }
  .gi-opts button[aria-pressed="true"] { border-color: ${TOK.guideBad}; }
  .gi-opts .gi-good button, .gi-opts button.gi-good { border-color: ${TOK.guideGood}; background: ${TOK.guideGoodWash}; }
  .gi-ol { font-size: 15px; color: ${TOK.guideLabel}; }
  .gi-ans summary { cursor: pointer; color: ${TOK.gold}; font-weight: 700; min-height: 32px; }
  .gi-ans p { margin: 6px 0 0; }
  @media (prefers-reduced-motion: reduce) {
    .gi *, .gi-c { transition: none !important; animation: none !important; }
  }
`;

// Plain ES5, no imports. Each figure finds its parts by data attributes;
// nothing runs on a page without one.
const SCRIPT = `
(function () {
  var C = __CONFIG__;
  var reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var each = function (list, f) { Array.prototype.forEach.call(list, f); };
  function fill(s, v) { return s.replace(/\\{(\\w+)\\}/g, function (_, k) { return String(v[k]); }); }
  __LIB__
  each(document.querySelectorAll("[data-gi-play]"), function (fig) {
    var total = Number(fig.getAttribute("data-total")), now = total, timer = null;
    var ctl = fig.querySelector(".gi-ctl"), n = fig.querySelector(".gi-n");
    var btn = {};
    each(ctl.querySelectorAll("button"), function (b) { btn[b.getAttribute("data-gi")] = b; });
    function show(k) {
      now = Math.max(1, Math.min(total, k));
      each(fig.querySelectorAll("[data-from]"), function (el) {
        var from = Number(el.getAttribute("data-from")), to = el.hasAttribute("data-to") ? Number(el.getAttribute("data-to")) : total;
        if (now >= from && now <= to) el.removeAttribute("data-off"); else el.setAttribute("data-off", "");
      });
      each(fig.querySelectorAll(".gi-steps li"), function (li) {
        if (Number(li.getAttribute("data-step")) === now) li.setAttribute("data-now", ""); else li.removeAttribute("data-now");
      });
      fig.classList.toggle("gi-done", now === total && !reduce);
      n.textContent = fill(C.step, { n: now, t: total });
      btn.back.disabled = now === 1;
      btn.next.disabled = now === total;
    }
    var seen = null;
    function stop() {
      if (timer) { clearInterval(timer); timer = null; }
      btn.play.textContent = "\\u25b6"; btn.play.setAttribute("aria-label", C.play);
    }
    function start() {
      // one interval at most: a second start replaces the first
      if (timer) clearInterval(timer);
      if (now === total) show(1);
      btn.play.textContent = "\\u275a\\u275a"; btn.play.setAttribute("aria-label", C.pause);
      timer = setInterval(function () { if (now >= total) stop(); else show(now + 1); }, 1500);
    }
    // the reader's first control takes playback over: the autoplay never starts after it
    function manual() {
      if (seen) { seen.disconnect(); seen = null; }
    }
    btn.replay.addEventListener("click", function () { manual(); stop(); show(1); start(); });
    btn.back.addEventListener("click", function () { manual(); stop(); show(now - 1); });
    btn.next.addEventListener("click", function () { manual(); stop(); show(now + 1); });
    btn.play.addEventListener("click", function () { manual(); if (timer) stop(); else start(); });
    fig.addEventListener("keydown", function (e) {
      if (e.key === "ArrowRight") { manual(); stop(); show(now + 1); e.preventDefault(); }
      if (e.key === "ArrowLeft") { manual(); stop(); show(now - 1); e.preventDefault(); }
    });
    ctl.hidden = false;
    fig.classList.add("gi-js");
    show(total);
    if (!reduce && "IntersectionObserver" in window) {
      seen = new IntersectionObserver(function (es) {
        if (!seen || !es.some(function (e) { return e.isIntersecting && e.intersectionRatio >= 0.6; })) return;
        manual(); show(1); start();
      }, { threshold: 0.6 });
      seen.observe(fig);
    }
  });
  each(document.querySelectorAll("[data-gi-ladder]"), function (fig) {
    var trump = fig.getAttribute("data-trump"), rank = fig.getAttribute("data-rank");
    var list = fig.querySelector(".gi-rungs"), cap = fig.querySelector("figcaption"), sides = fig.querySelector(".gi-sides");
    var sel = fig.querySelector("[data-level]");
    function draw() {
      var o = gicLadder(trump, rank), g = C.g, rungs = [[o[0], g.bj], [o[1], g.lj]];
      if (trump === "NT") rungs.push([o[2], fill(g.all, { r: rank })]);
      else {
        var run = [].concat.apply([], o.slice(4));
        rungs.push([o[2], C.sign[trump] + rank], [o[3], fill(g.other, { r: rank })],
          [run, fill(g.run, { s: C.suitName[trump], top: run[0].slice(1) })]);
      }
      var ns = "http://www.w3.org/2000/svg";
      while (list.firstChild) list.removeChild(list.firstChild);
      rungs.forEach(function (r) {
        var li = document.createElement("li"), svg = document.createElementNS(ns, "svg"), w = 50 + (r[0].length - 1) * 19 + 4;
        svg.setAttribute("viewBox", "0 0 " + w + " 74");
        svg.setAttribute("style", "--gi-w:" + w + "px");
        svg.setAttribute("aria-hidden", "true");
        r[0].forEach(function (c, i) {
          var u = document.createElementNS(ns, "use");
          u.setAttribute("href", "#gic-" + c);
          u.setAttribute("x", String(2 + i * 19));
          u.setAttribute("y", "2");
          svg.appendChild(u);
        });
        var label = document.createElement("span");
        label.textContent = r[1];
        li.appendChild(svg);
        li.appendChild(label);
        list.appendChild(li);
      });
      list.setAttribute("aria-label", rungs.map(function (r) { return r[1]; }).join(C.sep));
      sides.textContent = fill(C.sidesLevel, { r: rank });
      cap.textContent = fill(trump === "NT" ? C.statusNt : C.status, { s: C.suitName[trump], r: rank, n: trump === "NT" ? 12 : 36 });
      each(fig.querySelectorAll("[data-suit]"), function (b) { b.setAttribute("aria-pressed", String(b.getAttribute("data-suit") === trump)); });
      fig.classList.remove("gi-anim-in"); void fig.offsetWidth; fig.classList.add("gi-anim-in");
    }
    each(fig.querySelectorAll("[data-suit]"), function (b) {
      b.addEventListener("click", function () { trump = b.getAttribute("data-suit"); draw(); });
    });
    sel.addEventListener("change", function () { rank = sel.value; draw(); });
    fig.querySelector(".gi-lctl").hidden = false;
  });
  each(document.querySelectorAll("[data-gi-quiz]"), function (fig) {
    var ans = fig.querySelector(".gi-ans");
    each(fig.querySelectorAll(".gi-opts li"), function (li) {
      var b = document.createElement("button");
      b.type = "button";
      b.setAttribute("aria-pressed", "false");
      while (li.firstChild) b.appendChild(li.firstChild);
      li.appendChild(b);
      b.addEventListener("click", function () {
        each(fig.querySelectorAll(".gi-opts button"), function (o) {
          o.setAttribute("aria-pressed", String(o === b));
          o.classList.toggle("gi-good", o.parentNode.getAttribute("data-opt") === "y");
        });
        ans.open = true;
      });
    });
  });
__HOWTO__
})();
`;

/** JSON for inside a <script>: no "</" or "<!--" can end or confuse it. */
function jsonText(data: unknown): string {
  return JSON.stringify(data).replace(/</g, "\\u003c").replace(/>/g, "\\u003e").replace(/&/g, "\\u0026");
}

export function interactiveScript(lang: Lang): string {
  const t = T[lang];
  const config = { sep: lang === "en" ? "; " : "；", step: t.step, play: t.play, pause: t.pause, g: t.g, suitName: t.suitName, sign: SUIT_SIGN,
    sidesLevel: t.sidesLevel, status: t.status, statusNt: t.statusNt };
  return SCRIPT.replace("__CONFIG__", jsonText({ ...config, ...howtoConfig(lang) })).replace("__LIB__", LADDER_JS.trim())
    .replace("__HOWTO__", HOWTO_JS.trim());
}

/** Does this rendered body hold an interactive figure? */
export function hasInteractive(html: string): boolean {
  return /data-gi-(play|ladder|quiz|verdicts|slider|follow|timeline)/.test(html);
}

// A long list of examples should hold the final play between viewings.
// Static readers see the result even when the playback script never runs.
export const EXAMPLE_CSS = `
  .gv-trick .gv-p, .gv-trick .gv-win { animation: none; }
  .gv-replay { min-height: 44px; padding: 0 12px; margin-top: 6px; font: inherit;
    color: ${TOK.gold}; border: 1px solid currentColor; border-radius: 12px; background: transparent; cursor: pointer; }
  @media (prefers-reduced-motion: reduce) { .gv-replay { display: none; } }
`;

export const EXAMPLE_JS = `
(function () {
  if (!Element.prototype.animate) return;
  var reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
  var pending = new Map();
  var observer = window.IntersectionObserver ? new IntersectionObserver(function (entries) {
    entries.forEach(function (entry) {
      if (entry.intersectionRatio >= 0.6) {
        var start = pending.get(entry.target);
        if (start) start();
      }
    });
  }, { threshold: 0.6 }) : null;
  document.querySelectorAll(".gv-trick").forEach(function (svg) {
    var button = document.createElement("button");
    button.type = "button";
    button.className = "gv-replay";
    button.textContent = "Replay";
    button.setAttribute("aria-describedby", svg.getAttribute("aria-labelledby"));
    svg.parentNode.appendChild(button);
    var running = [];
    function stop() {
      running.forEach(function (a) { a.cancel(); });
      running = [];
    }
    reduced.addEventListener("change", stop);
    function start() {
      if (observer) observer.unobserve(svg);
      pending.delete(svg);
      stop();
      if (reduced.matches) return;
      var plays = svg.querySelectorAll(".gv-p");
      plays.forEach(function (play, i) {
        running.push(play.animate([{ opacity: 0, transform: "translateY(12px)" }, { opacity: 1, transform: "none" }],
          { delay: i * 600, duration: 300, easing: "ease-out", fill: "backwards" }));
      });
      running.push(svg.querySelector(".gv-win").animate([{ opacity: 0 }, { opacity: 1 }],
        { delay: plays.length * 600, duration: 300, fill: "backwards" }));
    }
    button.addEventListener("click", start);
    if (observer && !reduced.matches) {
      pending.set(svg, start);
      observer.observe(svg);
    }
  });
})();
`;
