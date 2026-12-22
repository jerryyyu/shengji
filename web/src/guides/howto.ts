// How to play, one step at a time. Each step is a ```cards block of kind
// `step`: a table that acts one rule out sentence by sentence, and for some a
// question the reader answers by tapping cards. The words are the guide's
// (web/content/guides/<lang>/how-to-play.md); this file draws the tables:
//
// - `scene`: which table, one of SCENES.
// - `say`: the sentences, one per beat. A piece of a table with data-from and
//   data-to shows only between those beats.
// - `ask` and `best`, `ok`, `no`: the question and what each kind of answer
//   is told. `lede` and `note`: plain sentences above and below.
// - `alt`: the table in words. `aka`: ids older links use for this section.
//
// Kind `fullhand` is the whole hand as a table.
//
// The static HTML is complete: every sentence, every answer and the whole
// score table are in it. The script lights one sentence at a time and gives
// the verdicts; nothing moves until the reader asks.
//
// Every card, verdict and score comes from __fixtures__/howto_cases.json,
// which server/scripts/seo_stats/howto_cases.py writes from the engine.
// server/tests/test_howto_rules.py holds it, and each rule the page states,
// to the engine. The reader sits West: Left is North, the banker.

import CASES from "./__fixtures__/howto_cases.json" with { type: "json" };
import { DiagramError, esc, spoken, type Lang } from "./cards.ts";
import { TOK, alpha } from "../tokens.ts";

type Inline = (text: string) => string;
type Fields = Readonly<Record<string, string>>;
type Seat = "Y" | "L" | "P" | "R";
interface Answer { legal: boolean; winner?: string; points?: number; attackers?: number }
interface Trick { plays: [string, string[]][]; winner: string; points: number; attackers: number; kitty?: number; final?: number }

const HAND = CASES.walkthrough as unknown as Trick[];
const MOVES = CASES.moves as unknown as Record<string, { shown: string[]; need: number; answers: Record<string, Answer> }>;
const OWED = CASES.owed as unknown as Pick<Trick, "plays" | "winner" | "points">;
const THROWS: { lead: string[]; played: string[] }[] = CASES.throws;
const BANDS = CASES.bands as unknown as Record<string, ["def" | "att", number]>;

const SEAT: Readonly<Record<string, Seat>> = { W: "Y", N: "L", E: "P", S: "R" };
const SEATS: readonly Seat[] = ["Y", "L", "P", "R"];
const CX = { P: 170, R: 278, Y: 170, L: 62 } as const;
const CY = { P: 48, R: 112, Y: 174, L: 112 } as const;
const LABEL_Y = { P: 38, R: 104, Y: 266, L: 104 } as const;
const STEP_X = 19;
const LEVELS = ["2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A"];
const SIGN: Readonly<Record<string, string>> = { S: "♠", H: "♥", D: "♦", C: "♣" };

const T = {
  en: {
    seat: { Y: "You", L: "Left", P: "Partner", R: "Right" }, yours: "your team", theirs: "other team", sep: " · ", colon: ": ", list: ", ",
    attacker: "attacker", banker: "banker", defender: "defender",
    goal: ["80 points", "win the round"], turn: ["your", "turn"], trumpPill: "♣ trump", ruffed: ["Right", "wins with a trump"],
    toYours: "to your team", toTheirs: "to the other team",
    order: ["big jokers", "little jokers", "the ♣2", "the other 2s, equal", "the rest of the clubs"],
    tractor: ["a tractor", "the 8 is missing", "at level 8"],
    kitty: "the kitty", buried: "15 points", facedown: "8 cards, face down",
    controls: "Step controls", back: "Back", next: "Next", play: "Play", pause: "Pause", replay: "Replay",
    move: "Your move.", hand: "Your hand", answers: "All the answers", others: "Any other two cards",
    bar: "your team's points", pts: "Your team's points", every: "Every score", head: ["Attackers' points", "Result"], range: "{a} to {b}",
    def: "The defenders win and go up {n} levels", def1: "The defenders win and go up 1 level",
    att: "The attackers win and become the defenders, and go up {n} levels", att1: "The attackers win and become the defenders, and go up 1 level",
    att0: "The attackers win and become the defenders",
    nextDef: ". Right, the banker’s partner, is the next banker.", nextAtt: ". Partner, the player after Left, is the next banker.",
    level: "The gold square is the winning team's new level, starting from level 2.",
    cols: ["Trick", "Led by", "Won by", "Points", "Your team's total"], kittyRow: "The kitty, won on the last trick", won: "{who} ({team})", go: "Play a hand",
  },
  zh: {
    seat: { Y: "你", L: "下家", P: "对家", R: "上家" }, yours: "你方", theirs: "对方", sep: " · ", colon: "：", list: "、",
    attacker: "闲家", banker: "庄家", defender: "庄家方",
    goal: ["80 分", "拿到就赢这一局"], turn: ["轮到", "你了"], trumpPill: "♣ 是主", ruffed: ["上家", "用主牌毙了"],
    toYours: "归你方", toTheirs: "归对方",
    order: ["大王", "小王", "♣2", "其他的 2，一样大", "其余的梅花"],
    tractor: ["是拖拉机", "中间缺 8", "打 8 的时候"],
    kitty: "底牌", buried: "15 分", facedown: "8 张，扣着",
    controls: "分步演示", back: "上一步", next: "下一步", play: "播放", pause: "暂停", replay: "重播",
    move: "轮到你。", hand: "你的手牌", answers: "看全部答案", others: "其他任意两张",
    bar: "分（你方）", pts: "你方得分", every: "各档得分对照", head: ["闲家得分", "结果"], range: "{a} 到 {b}",
    def: "庄家方赢，升 {n} 级", def1: "庄家方赢，升 1 级",
    att: "闲家上台，升 {n} 级", att1: "闲家上台，升 1 级", att0: "闲家上台，不升级",
    nextDef: "。下一局由庄家的对家坐庄，也就是上家。", nextAtt: "。下一局由庄家的下一位坐庄，也就是你的对家。",
    level: "金色那格是赢家的新级数，从 2 打起。",
    cols: ["轮", "首家出", "谁赢", "分", "你方累计"], kittyRow: "最后一轮抠底", won: "{who}（{team}）", go: "来打一局",
  },
  hant: {
    seat: { Y: "你", L: "下家", P: "對家", R: "上家" }, yours: "你方", theirs: "對方", sep: " · ", colon: "：", list: "、",
    attacker: "閒家", banker: "莊家", defender: "莊家方",
    goal: ["80 分", "拿到就贏這一局"], turn: ["輪到", "你了"], trumpPill: "♣ 是主", ruffed: ["上家", "用主牌斃了"],
    toYours: "歸你方", toTheirs: "歸對方",
    order: ["大王", "小王", "♣2", "其他的 2，一樣大", "其餘的梅花"],
    tractor: ["是拖拉機", "中間缺 8", "打 8 的時候"],
    kitty: "底牌", buried: "15 分", facedown: "8 張，蓋著",
    controls: "分步示範", back: "上一步", next: "下一步", play: "播放", pause: "暫停", replay: "重播",
    move: "輪到你。", hand: "你的手牌", answers: "看全部答案", others: "其他任意兩張",
    bar: "分（你方）", pts: "你方得分", every: "各檔得分對照", head: ["閒家得分", "結果"], range: "{a} 到 {b}",
    def: "莊家方贏，升 {n} 級", def1: "莊家方贏，升 1 級",
    att: "閒家上台，升 {n} 級", att1: "閒家上台，升 1 級", att0: "閒家上台，不升級",
    nextDef: "。下一局由莊家的對家坐莊，也就是上家。", nextAtt: "。下一局由莊家的下一位坐莊，也就是你的對家。",
    level: "金色那格是贏家的新級數，從 2 打起。",
    cols: ["輪", "首家出", "誰贏", "分", "你方累計"], kittyRow: "最後一輪摳底", won: "{who}（{team}）", go: "來打一局",
  },
} as const;
type Words = (typeof T)[Lang];

const fill = (s: string, v: Record<string, string | number>) => s.replace(/\{(\w+)\}/g, (_, k: string) => String(v[k]));
const parts = (s: string | undefined): string[] => (s ? s.split("|").map((x) => x.trim()) : []);

/** Cards in running text, the red suits red. */
function cardsText(cards: readonly string[], lang: Lang): string {
  const jokers = cards.some((c) => c === "BJ" || c === "LJ");
  return cards.map((c) => {
    if (c === "BJ" || c === "LJ") return spoken(c, lang);
    const text = (SIGN[c[0]] ?? "") + c.slice(1);
    return c[0] === "H" || c[0] === "D" ? `<span class="red">${text}</span>` : text;
  }).join(jokers ? T[lang].list : "");
}

// ------------------------------------------------------------------ drawing

/** Shown from beat `from` to beat `to`; what a later beat brings starts hidden. */
const when = (from?: number, to?: number, cls = "") => {
  const off = from !== undefined && from > 1 ? "hp-off" : "";
  const names = [cls, off].filter(Boolean).join(" ");
  return (names ? ` class="${names}"` : "") + (from ? ` data-from="${from}"` : "") + (to ? ` data-to="${to}"` : "");
};
const face = (c: string, x: number, y: number) => `<use href="#gic-${c}" x="${x}" y="${y}"/>`;
const text = (x: number, y: number, body: string, look: { size?: number; fill?: string; more?: string } = {}) =>
  `<text x="${x}" y="${y}" fill="${look.fill ?? TOK.text}" font-size="${look.size ?? 13}" text-anchor="middle"${look.more ?? ""}>${body}</text>`;
const BOLD = ' font-weight="800"';

function cardsAt(seat: Seat, cards: readonly string[], from?: number): string {
  const left = CX[seat] - (50 + STEP_X * (cards.length - 1)) / 2;
  return `<g${when(from, undefined, "hp-c")}>${cards.map((c, i) => face(c, left + i * STEP_X, CY[seat])).join("")}</g>`;
}

function ring(seat: Seat, n: number, from?: number, more = ""): string {
  const w = 62 + STEP_X * (n - 1);
  return `<rect${when(from, undefined, "hp-ring")}${more} x="${CX[seat] - w / 2}" y="${CY[seat] - 6}" width="${w}" height="82" rx="9" `
    + `fill="${TOK.gold}" fill-opacity=".16" stroke="${TOK.gold}" stroke-width="2.5"/>`;
}

/** The result, in the gap between the four seats so it never covers a card. */
function sum(big: string, small: string, from?: number, more = ""): string {
  return `<g${when(from, undefined, "hp-sum")}${more}><rect x="108" y="124" width="124" height="44" rx="9" fill="${TOK.ground}" fill-opacity=".94" stroke="${TOK.gold}"/>`
    + text(170, 143, big, { size: 16, fill: TOK.gold, more: `${BOLD} class="hp-s1"` }) + text(170, 160, small, { fill: TOK.text, more: ' class="hp-s2"' }) + "</g>";
}

/** The reader's empty place, the ring for whoever wins, and the result. */
function slot(n: number, w: Words, from?: number): string {
  const width = 58 + STEP_X * (n - 1);
  return `<g${when(from, undefined, "hp-slot")}><rect x="${170 - width / 2}" y="174" width="${width}" height="70" rx="7" fill="${TOK.ground}" fill-opacity=".6" stroke="${TOK.gold}" stroke-width="2" stroke-dasharray="5 4"/>`
    + text(170, 206, w.turn[0], { fill: TOK.gold }) + text(170, 222, w.turn[1], { fill: TOK.gold }) + "</g><g data-you></g>"
    + SEATS.map((s) => ring(s, n, undefined, ` data-ring="${s}"`)).join("") + sum("", "", undefined, " data-sum");
}

function back(seat: Seat, n: number, from: number, to?: number): string {
  const x = CX[seat], y = CY[seat] + 12;
  return `<g${when(from, to)}><rect x="${x - 15}" y="${y}" width="30" height="42" rx="4" fill="${TOK.edgeRaised}" stroke="${TOK.text}" stroke-opacity=".35"/>`
    + text(x, y + 27, String(n), { size: 15, fill: TOK.text, more: BOLD }) + "</g>";
}

const fan = (cards: string, [x, y]: readonly [number, number], from: number, gap = STEP_X) =>
  `<g${when(from)}>${cards.split(" ").map((c, i) => face(c, x + i * gap, y)).join("")}</g>`;

interface Table { inner: string; roles?: readonly string[]; height?: number; seats?: boolean; under?: string; ask?: Ask }

function board(t: Table, alt: string, w: Words): string {
  const names = t.seats === false ? "" : SEATS.map((s, i) => {
    const role = t.roles ? `<tspan font-weight="400">${w.sep}${t.roles[i]}</tspan>` : "";
    return text(CX[s], LABEL_Y[s], w.seat[s] + role, { fill: TOK.text, more: ' font-weight="600"' });
  }).join("");
  return `<svg class="hp-svg" viewBox="0 0 340 ${t.height ?? 284}" role="img" aria-label="${esc(alt)}" font-family="system-ui, -apple-system, 'Segoe UI', sans-serif">${names}${t.inner}</svg>`;
}

const trickOf = (n: number): Trick => {
  const t = HAND[n - 1];
  if (!t) throw new DiagramError(`the hand has no trick ${n}`);
  return t;
};
/** The first `froms.length` plays of a trick of the hand, each from its beat. */
const played = (n: number, froms: readonly number[]) =>
  froms.map((f, i) => { const p = trickOf(n).plays[i]; return p ? cardsAt(SEAT[p[0]] ?? "Y", p[1], f) : ""; }).join("");

/** The attackers' points against 80, one value per beat. */
function bar(values: readonly number[], w: Words): string {
  const now = values[0] ?? 0;
  return `<div class="hp-bar" data-att="${values.join(",")}"><span class="hp-bl"><b>${now}</b> ${w.bar}</span><span class="hp-track"><i class="f" style="width:${now / 2}%"></i><i class="m"></i></span>`
    + `<span class="hp-scale" aria-hidden="true"><span>0</span><span class="k">80</span><span>200</span></span></div>`;
}

// ---------------------------------------------------------------- questions

interface Ask {
  need: number;
  /** Cards to tap, or whole leads to choose between. */
  cards?: readonly string[];
  leads?: readonly (readonly string[])[];
  /** What each answer is told, in the order they are listed. */
  answers: readonly { keys: readonly string[]; tell: "best" | "ok" | "no"; name?: string; played?: string; ring?: Seat; sum?: string; toYours?: boolean; bar?: number }[];
}

/** A question from the fixture: `best` is the page's pick among the legal answers. */
function move(name: string, best: string, w: Words, withBar = false): Ask {
  const m = MOVES[name];
  if (!m || !m.answers[best]?.legal) throw new DiagramError(`no question ${name} with the answer ${best}`);
  const legal = Object.entries(m.answers).filter(([, a]) => a.legal);
  const refused = Object.entries(m.answers).filter(([, a]) => !a.legal).map(([k]) => k);
  const answers: Ask["answers"][number][] = legal.map(([key, a]) => {
    const winner = SEAT[a.winner ?? ""] ?? "Y", ours = winner === "Y" || winner === "P";
    return { keys: [key], tell: key === best ? "best" : "ok", played: key, ring: winner, sum: `${ours ? "+" : ""}${a.points}`, toYours: ours, ...(withBar ? { bar: a.attackers ?? 0 } : {}) };
  });
  answers.sort((a, b) => Number(b.tell === "best") - Number(a.tell === "best"));
  if (refused.length) answers.push({ keys: refused, tell: "no", ...(m.need > 1 ? { name: w.others } : {}) });
  return { need: m.need, cards: m.shown, answers };
}

function question(ask: Ask, f: Fields, lang: Lang, inline: Inline): string {
  const w = T[lang];
  const buttons = ask.leads
    ? `<div class="hp-opts">${ask.leads.map((cards) => `<button type="button" class="hp-opt" data-key="${cards.join(" ")}" aria-label="${esc(cards.map((c) => spoken(c, lang)).join(w.list))}">`
      + `${cards.map((c) => `<svg viewBox="0 0 50 70" width="36" height="50" aria-hidden="true">${face(c, 0, 0)}</svg>`).join("")}</button>`).join("")}</div>`
    : `<div class="hp-hand${(ask.cards ?? []).length <= 6 ? " hp-few" : ""}" role="group" aria-label="${w.hand}">${(ask.cards ?? []).map((c) =>
      `<button type="button" class="hp-card" data-key="${c}" aria-label="${esc(spoken(c, lang))}"><svg viewBox="0 0 50 70" width="50" height="70" aria-hidden="true">${face(c, 0, 0)}</svg></button>`).join("")}</div>`;
  const rows = ask.answers.map((a) => {
    const words = f[a.tell];
    if (!words) throw new DiagramError(`${f.scene} needs ${a.tell}`);
    const name = a.name ?? a.keys.map((k) => cardsText(k.split(" "), lang)).join(w.list);
    const data = { keys: a.keys.join("|"), tell: a.tell, played: a.played, ring: a.ring, sum: a.sum, to: a.sum === undefined ? undefined : a.toYours ? w.toYours : w.toTheirs, bar: a.bar };
    const attrs = Object.entries(data).filter(([, v]) => v !== undefined).map(([k, v]) => ` data-${k}="${esc(String(v))}"`).join("");
    return `<li${attrs}><b>${name}</b>${w.colon}<span>${inline(words)}</span></li>`;
  }).join("");
  return `<div class="hp-try" data-need="${ask.need}"><p class="hp-ask"><b>${w.move}</b> ${inline(f.ask ?? "")}</p>${buttons}<p class="hp-fb" aria-live="polite"></p>`
    + `<details class="hp-ans"><summary>${w.answers}</summary><ul>${rows}</ul></details></div>`;
}

// ------------------------------------------------------------------- scenes

const point = (x: number, code: string, value: number) => `<g${when(3, 3)}>${face(code, x - 25, 100)}`
  + `<circle cx="${x}" cy="171" r="11" fill="${TOK.ground}" stroke="${TOK.gold}" stroke-width="1.5"/>${text(x, 175.5, String(value), { fill: TOK.gold, more: BOLD })}</g>`;

const kittyBox = (w: Words) => `<g${when(3)}><rect x="108" y="124" width="124" height="44" rx="6" fill="${TOK.ground}" fill-opacity=".94" stroke="${TOK.gold}" stroke-dasharray="4 3"/>`
  + text(170, 143, w.kitty, { size: 14, fill: TOK.gold, more: `${BOLD}${when(3, 3)}` }) + text(170, 143, w.buried, { size: 14, fill: TOK.gold, more: `${BOLD}${when(4, 5)}` })
  + text(170, 143, "15 × 2 = +30", { size: 14, fill: TOK.gold, more: `${BOLD}${when(6)}` }) + text(170, 160, w.facedown) + "</g>";

const mark = (ok: boolean, y: number, words: string, from: number) =>
  `<g${when(from)}><circle cx="228" cy="${y + 22}" r="14" fill="${TOK.ground}"/><path d="${ok ? `M221 ${y + 22} l5 5 l9 -10` : `M222 ${y + 16} l12 12 m0 -12 l-12 12`}" fill="none" stroke="${ok ? TOK.guideGoodInk : TOK.guideBadInk}" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/><text x="216" y="${y + 52}" fill="${TOK.text}" font-size="13">${words}</text></g>`;

const SCENES: Readonly<Record<string, (w: Words) => Table>> = {
  table: (w) => ({
    inner: `<path${when(1, 2)} d="M170 176 L170 104" stroke="${TOK.gold}" stroke-width="2.5" stroke-dasharray="5 5"/>${SEATS.map((s) => back(s, 25, 2)).join("")}`
      + point(116, "S5", 5) + point(170, "H10", 10) + point(224, "DK", 10) + sum(w.goal[0], w.goal[1], 4),
    roles: [w.yours, w.theirs, w.yours, w.theirs],
  }),
  trick: (w) => ({
    inner: `${played(1, [1, 2, 3])}<g${when(2, 3)}><path d="M196 236 Q104 244 78 200 l-2 11 M78 200 l10 5" stroke="${TOK.text}" stroke-width="2" fill="none"/></g>${slot(1, w, 4)}`,
    ask: move("trick", "S6", w),
  }),
  trump: (w) => ({
    inner: `<g${when(1, 1)}><rect x="122" y="128" width="96" height="24" rx="12" fill="${TOK.ground}" fill-opacity=".9"/>${text(170, 145, w.trumpPill, { fill: TOK.gold, more: ' font-weight="700"' })}</g>`
      + played(9, [2, 2, 3, 3]) + ring("R", 1, 3) + sum(w.ruffed[0], w.ruffed[1], 3),
  }),
  order: (w) => ({
    height: 300, seats: false,
    inner: fan("BJ BJ", [60, 12], 1) + fan("LJ LJ", [211, 12], 1) + `<g${when(1)}>${text(94, 98, w.order[0])}${text(245, 98, w.order[1])}</g>`
      + fan("C2", [60, 108], 2) + fan("S2 H2 D2", [183, 108], 2) + fan("CA CK CQ CJ C10 C9 C8 C7 C6 C5 C4 C3", [13, 204], 3, 24)
      + `<g${when(3)}>${text(85, 194, w.order[2])}${text(227, 194, w.order[3])}${text(170, 290, w.order[4])}</g>`,
    ask: { need: 1, leads: [["H2"], ["CA"]], answers: [{ keys: ["H2"], tell: "best" }, { keys: ["CA"], tell: "no" }] },
  }),
  pair: (w) => ({ inner: played(3, [1, 2, 3]) + slot(2, w, 4), ask: move("pair", "H3 H3", w) }),
  feed: (w) => ({ inner: played(16, [2, 2, 3]) + slot(1, w, 3), under: bar([30, 30, 30], w), ask: move("feed", "C10", w, true) }),
  ruff: (w) => ({ inner: cardsAt("L", ["DA"]) + cardsAt("P", ["D5"]) + cardsAt("R", ["DK"]) + slot(1, w), ask: move("ruff", "C6", w) }),
  banker: (w) => ({
    inner: back("L", 33, 3, 3) + back("L", 25, 4, 4) + kittyBox(w) + played(21, [5, 5, 5, 5]) + ring("Y", 1, 5),
    roles: [w.attacker, w.banker, w.attacker, w.defender], under: bar([40, 40, 40, 40, 45, 75], w),
  }),
  tractor: (w) => ({
    height: 270, seats: false,
    inner: fan("S7 S7 S8 S8", [30, 14], 1) + mark(true, 14, w.tractor[0], 1) + fan("S7 S7 S9 S9", [30, 100], 2) + mark(false, 100, w.tractor[1], 2)
      + fan("S7 S7 S9 S9", [30, 186], 3) + mark(true, 186, w.tractor[2], 3),
  }),
  owed: (w) => ({
    inner: OWED.plays.map(([seat, cards]) => cardsAt(SEAT[seat] ?? "Y", cards)).join("") + ring(SEAT[OWED.winner] ?? "Y", 3, 1) + sum(`+${OWED.points}`, w.toYours, 1),
  }),
  throw: (w) => ({
    inner: played(4, [1, 3, 3, 4]) + ring("L", 2, 4) + sum("10", w.toTheirs, 4),
    ask: { need: 1, leads: THROWS.map((t) => t.lead), answers: [
      { keys: THROWS.filter((t) => t.played.length === t.lead.length).map((t) => t.lead.join(" ")), tell: "best" },
      { keys: THROWS.filter((t) => t.played.length < t.lead.length).map((t) => t.lead.join(" ")), tell: "no" }] },
  }),
};

const ICON = { back: "M14.5 6 8.5 12l6 6", next: "M9.5 6l6 6-6 6", play: "M8.5 6v12l9.5-6z", pause: "M9 6.5v11M15 6.5v11",
  replay: "M18.5 12a6.5 6.5 0 1 1-2.1-4.8M18.6 4.2v3.6H15" } as const;
const icon = (k: keyof typeof ICON) => `<svg class="hp-i-${k}" viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${ICON[k]}"/></svg>`;

function controls(n: number, w: Words): string {
  return `<div class="hp-ctl" role="group" aria-label="${w.controls}"><button type="button" data-hp="back" aria-label="${w.back}" disabled>${icon("back")}</button>`
    + `<button type="button" data-hp="play" data-state="play" aria-label="${w.play}">${icon("play")}${icon("pause")}${icon("replay")}</button>`
    + `<button type="button" data-hp="next" aria-label="${w.next}">${icon("next")}</button><span class="hp-n" aria-hidden="true">1 / ${n}</span></div>`;
}

const aliases = (f: Fields) => (f.aka ?? "").split(/\s+/).filter(Boolean).map((id) => `<a class="hp-alias" id="${esc(id)}"></a>`).join("");
const notes = (f: Fields, inline: Inline) => parts(f.note).map((n) => `<p class="hp-note">${inline(n)}</p>`).join("");

/** The sentence a score earns, without who deals next. */
export function outcome(points: number, lang: Lang): string {
  const band = BANDS[String(points)];
  if (!band) throw new DiagramError(`no result for ${points}`);
  const [side, n] = band, w = T[lang];
  if (side === "def") return n === 1 ? w.def1 : fill(w.def, { n });
  if (n === 0) return w.att0;
  return n === 1 ? w.att1 : fill(w.att, { n });
}

/** The score table's rows: runs of totals with one result. */
export function scoreRows(lang: Lang): [string, string][] {
  const rows: { from: number; to: number; text: string }[] = [];
  for (let p = 0; p <= 200; p += 5) {
    const last = rows.at(-1), now = outcome(p, lang);
    if (last?.text === now) last.to = p;
    else rows.push({ from: p, to: p, text: now });
  }
  return rows.map((r) => [r.from === r.to ? String(r.from) : fill(T[lang].range, { a: r.from, b: r.to }), r.text]);
}

function scoreStep(f: Fields, lang: Lang, inline: Inline): string {
  const w = T[lang], at = 75;
  const says = Array.from({ length: 41 }, (_, i) => outcome(i * 5, lang) + ((BANDS[String(i * 5)] ?? ["def"])[0] === "def" ? w.nextDef : w.nextAtt));
  const levels = Array.from({ length: 41 }, (_, i) => (BANDS[String(i * 5)] ?? ["def", 0])[1]);
  const distinct = [...new Set(says)];
  return `<div class="hp-scene hp-flat">${aliases(f)}<div class="hp-board"><div class="hp-score" data-say="${esc(JSON.stringify(distinct))}" data-at="${says.map((s) => distinct.indexOf(s)).join("")}" data-up="${levels.join("")}">`
    + `<label for="hp-pts">${w.pts} <output>${at}</output></label><input id="hp-pts" type="range" min="0" max="200" step="5" value="${at}">`
    + `<div class="hp-scale" aria-hidden="true"><span>0</span><span class="k">80</span><span>200</span></div><p class="hp-res" aria-live="polite">${esc(says[at / 5] ?? "")}</p>`
    + `<div class="hp-lv" aria-hidden="true">${LEVELS.map((r, i) => `<span${i === levels[at / 5] ? ' class="on"' : ""}>${r}</span>`).join("")}</div><p class="hp-lvcap">${w.level}</p></div></div>`
    + `<div class="hp-words"><ul class="hp-pts">${parts(f.say).map((s) => `<li>${inline(s)}</li>`).join("")}</ul>`
    + `<details class="hp-fold"><summary>${w.every}</summary><div class="table"><table><thead><tr><th>${w.head[0]}</th><th>${w.head[1]}</th></tr></thead><tbody>`
    + `${scoreRows(lang).map(([a, b]) => `<tr><td>${a}</td><td>${b}</td></tr>`).join("")}</tbody></table></div>${notes(f, inline)}</details></div></div>`;
}

export function renderStep(f: Fields, lang: Lang, inline: Inline): string {
  const w = T[lang], say = parts(f.say);
  if (f.scene === "score") return scoreStep(f, lang, inline);
  if (f.scene === "go") return `<div class="hp-cta"><p>${inline(f.lede ?? "")}</p><a class="btn gold hp-go" href="/">${w.go}</a></div>`;
  const make = SCENES[f.scene ?? ""];
  if (!make || !f.alt) throw new DiagramError(`a step needs an alt and a scene, one of ${Object.keys(SCENES).join(", ")}, score, go`);
  const t = make(w);
  const beats = [...t.inner.matchAll(/data-from="(\d+)"/g)].map((m) => Number(m[1]));
  if (Math.max(0, ...beats) > Math.max(1, say.length) || Boolean(t.ask) !== Boolean(f.ask)) throw new DiagramError(`the ${f.scene} step has too few sentences, or no question`);
  const list = say.length ? `<ol class="hp-beats">${say.map((s, i) => `<li class="${i ? "hp-later" : "hp-now"}">${inline(s)}</li>`).join("")}</ol>` : "";
  return `<div class="hp-scene" data-beats="${say.length}">${aliases(f)}<div class="hp-board">${board(t, f.alt, w)}${t.under ?? ""}${say.length ? controls(say.length, w) : ""}</div>`
    + `<div class="hp-words">${f.lede ? `<p class="hp-lede">${inline(f.lede)}</p>` : ""}${list}${t.ask ? question(t.ask, f, lang, inline) : ""}${notes(f, inline)}</div></div>`;
}

/** What a step says, as one paragraph for the page's HowTo data. */
export const stepText = (f: Fields, lang: Lang): string => [f.lede, ...parts(f.say)].filter(Boolean).join(lang === "en" ? " " : "");

/** The whole hand: who led what, who won it, and the running total. */
export function renderFullHand(lang: Lang): string {
  const w = T[lang], last = HAND.at(-1);
  const who = (s: string) => { const seat = SEAT[s] ?? "Y"; return fill(w.won, { who: w.seat[seat], team: seat === "Y" || seat === "P" ? w.yours : w.theirs }); };
  const rows = HAND.map((t, i) => {
    const [seat, cards] = t.plays[0] ?? ["W", []];
    return `<tr><td>${i + 1}</td><td>${w.seat[SEAT[seat] ?? "Y"]}${w.colon}${cardsText(cards, lang)}</td><td>${who(t.winner)}</td><td>${t.points}</td><td>${t.attackers}</td></tr>`;
  });
  return `<div class="table"><table class="hp-full"><thead><tr>${w.cols.map((c) => `<th>${c}</th>`).join("")}</tr></thead><tbody>${rows.join("")}`
    + `<tr><td></td><td>${w.kittyRow}</td><td>${who(last?.winner ?? "W")}</td><td>+${last?.kitty}</td><td>${last?.final}</td></tr></tbody></table></div>`;
}

// ------------------------------------------------------------- page support

/** The section that closes the steps: what comes after it is for later. */
const MORE = "more";
/** What players call each step's subject; the English page shows it beside the heading. */
const CHINESE: Readonly<Record<string, string>> = {
  "the-table-and-partners": "四人两队", "lead-follow-win-the-trick": "一轮牌", "learn-which-cards-are-trump": "主牌", "pairs-and-tractors": "对子",
  "points-are-5s-10s-and-kings": "分 · 送分", "when-to-trump": "什么时候毙", "the-banker-takes-the-kitty-and-buries-8": "庄家 · 底牌",
  "count-the-score-and-move-the-levels": "升级", tractors: "拖拉机", "throws-step-by-step": "甩牌", "what-to-bury": "埋底",
};

/** A line of the contents list: a section's id and escaped title. No id: a heading over the lines after it. */
export type ContentsItem = readonly [id: string, title: string];

/** The contents: the steps by number, then what is for later, under its heading. */
export function stepsContents(headings: readonly { level: number; id: string; text: string }[]): ContentsItem[] {
  const more = headings.findIndex((h) => h.id === MORE);
  if (more < 0) throw new DiagramError(`a page of steps needs a section {#${MORE}}`);
  return headings.map((h, i) => [i === more ? "" : h.id, i < more ? `<span class="hp-no">${String(i + 1).padStart(2, "0")}</span>${esc(h.text)}` : esc(h.text)]);
}

/** The body with its steps numbered and, in English, each subject's Chinese name. */
export function numberSteps(html: string, contents: readonly ContentsItem[], lang: Lang): string {
  return html.replace(/<(h[23]) id="([^"]+)">([\s\S]*?)<\/\1>/g, (all, tag: string, id: string, title: string) => {
    const number = /^<span class="hp-no">\d+<\/span>/.exec(contents.find(([at]) => at === id)?.[1] ?? "")?.[0] ?? "";
    const name = lang === "en" ? CHINESE[id] : undefined;
    return number || name ? `<${tag} id="${id}">${number}${title}${name ? ` <span class="hp-zh" lang="zh-Hans">${name}</span>` : ""}</${tag}>` : all;
  });
}

export const hasSteps = (html: string): boolean => html.includes('class="hp-scene"');

/** Before anything is drawn: with the script, a table opens on its first
 *  sentence; with Reduce Motion it opens finished, every sentence showing. */
export const STEPS_FIRST = `<script>document.documentElement.classList.add("hp-js");if(window.matchMedia&&matchMedia("(prefers-reduced-motion: reduce)").matches)document.documentElement.classList.add("hp-still");</script>`;

const GOLD_WASH = alpha(TOK.gold, 0.08);

export const STEPS_CSS = `
  .gi-defs { position: absolute; width: 0; height: 0; overflow: hidden; }
  .prose h2 { scroll-margin-top: 12px; }
  .prose h2 .hp-no { margin-right: 10px; font: 600 13px/1 ui-monospace, Menlo, monospace; color: ${TOK.gold}; letter-spacing: .04em; }
  .hp-zh { margin-left: 6px; font-size: 14px; font-weight: 400; color: ${TOK.text2}; white-space: nowrap; }
  .hp-scene { position: relative; display: grid; grid-template-columns: minmax(0, 1fr); gap: 14px; margin: 12px 0 16px; padding: 12px; border-radius: 14px; background: ${TOK.raised}; }
  .hp-alias { position: absolute; top: -56px; }
  .hp-board, .hp-words { min-width: 0; }
  .hp-svg { display: block; width: 100%; max-width: 420px; height: auto; margin: 0 auto; border-radius: 12px;
            background: radial-gradient(ellipse at 50% 45%, ${TOK.guideFeltHi} 0%, ${TOK.felt2} 60%, ${TOK.guideFeltLo} 100%); }
  .hp-words { display: flex; flex-direction: column; gap: 12px; }
  .hp-beats { display: flex; flex-direction: column; gap: 4px; margin: 0; padding: 0; list-style: none; }
  .prose .hp-beats li { margin: 0; padding: 7px 10px 7px 12px; border-left: 3px solid transparent; border-radius: 0 8px 8px 0; color: ${TOK.text}; }
  .prose .hp-lede, .prose .hp-note, .prose .hp-ask { margin: 0; }
  .prose .hp-note { font-size: 15px; color: ${TOK.text2}; }
  .hp-ctl { display: none; align-items: center; justify-content: center; gap: 8px; margin-top: 10px; }
  .hp-ctl button { display: inline-grid; place-items: center; min-width: 56px; min-height: 44px; padding: 0; border: 1px solid ${TOK.edgeRaised}; border-radius: 12px; background: ${TOK.page}; color: ${TOK.text}; cursor: pointer; }
  .hp-ctl button:disabled { opacity: .4; cursor: default; }
  .hp-ctl [data-hp="play"] { color: ${TOK.gold}; }
  .hp-ctl [data-hp="play"] svg { display: none; }
  .hp-ctl [data-state="play"] .hp-i-play, .hp-ctl [data-state="pause"] .hp-i-pause, .hp-ctl [data-state="replay"] .hp-i-replay { display: block; }
  .hp-n { min-width: 48px; font-size: 13px; color: ${TOK.text2}; text-align: right; font-variant-numeric: tabular-nums; }
  .hp-scene button:focus-visible, .hp-scene input:focus-visible, .hp-scene summary:focus-visible, .hp-go:focus-visible { outline: 2px solid ${TOK.gold}; outline-offset: 2px; }
  [data-ring], [data-sum] { opacity: 0; }
  .hp-on { opacity: 1; }
  .hp-try { display: flex; flex-direction: column; gap: 10px; padding: 12px; border-radius: 12px; background: ${TOK.page}; }
  .hp-ask b { color: ${TOK.gold}; }
  .hp-hand, .hp-opts { display: flex; flex-wrap: wrap; gap: 6px; }
  .hp-card { padding: 0; border: 0; border-radius: 7px; background: none; line-height: 0; cursor: pointer; }
  .hp-card svg { display: block; }
  .hp-few { flex-wrap: nowrap; gap: 5px; }
  .hp-few .hp-card { flex: 0 1 50px; min-width: 44px; }
  .hp-few .hp-card svg { width: 100%; height: auto; }
  .hp-opt { display: inline-flex; align-items: center; gap: 4px; min-width: 56px; min-height: 60px; padding: 5px 10px; justify-content: center; border: 1px solid ${TOK.edgeRaised}; border-radius: 12px; background: ${TOK.raised}; cursor: pointer; }
  .hp-card.hp-sel { transform: translateY(-8px); box-shadow: 0 0 0 2.5px ${TOK.gold}; }
  .hp-opt.hp-sel { border-color: ${TOK.gold}; }
  .hp-card.hp-bad svg { filter: saturate(.6) brightness(.8); }
  .hp-opt.hp-bad { border-color: ${TOK.guideBadInk}; }
  .prose .hp-fb { display: none; margin: 0; min-height: 3em; }
  .prose .hp-fb.no { color: ${TOK.guideBadInk}; } .prose .hp-fb.best { color: ${TOK.guideGoodInk}; }
  .hp-ans summary, .hp-fold summary { display: flex; align-items: center; min-height: 44px; font-size: 14px; color: ${TOK.text2}; cursor: pointer; }
  .hp-ans ul { margin: 0; padding-left: 20px; font-size: 15px; }
  .hp-bar { max-width: 420px; margin: 10px auto 0; }
  .hp-bl { font-size: 14px; color: ${TOK.guideLabel}; } .hp-bl b { margin-right: 4px; font-size: 18px; color: ${TOK.gold}; }
  .hp-track { position: relative; display: block; height: 12px; margin: 3px 0; border-radius: 6px; background: ${TOK.ground}; }
  .hp-track i { position: absolute; top: 0; bottom: 0; } .hp-track .f { left: 0; border-radius: 6px 0 0 6px; background: ${TOK.gold}; }
  .hp-track .m { left: 40%; top: -3px; bottom: -3px; width: 2px; background: var(--text-strong); }
  .hp-scale { position: relative; display: flex; justify-content: space-between; font-size: 12px; color: ${TOK.text2}; }
  .hp-scale .k { position: absolute; left: 40%; transform: translateX(-50%); color: var(--text-strong); }
  .hp-score { display: flex; flex-direction: column; gap: 8px; }
  .hp-score label { font-size: 15px; color: ${TOK.guideLabel}; }
  .hp-score output { margin-left: 6px; font-size: 22px; font-weight: 800; color: ${TOK.gold}; font-variant-numeric: tabular-nums; }
  .hp-score input { width: 100%; height: 44px; margin: 0; accent-color: ${TOK.gold}; }
  .prose .hp-res { margin: 0; min-height: 4.8em; font-weight: 600; color: var(--text-strong); }
  .hp-lv { display: flex; flex-wrap: wrap; gap: 3px; }
  .hp-lv span { min-width: 22px; padding: 4px 2px; border: 1px solid ${TOK.edgeRaised}; border-radius: 5px; font-size: 13px; font-weight: 700; text-align: center; color: ${TOK.guideLabel}; }
  .hp-lv .on { border-color: ${TOK.gold}; background: ${TOK.gold}; color: ${TOK.ground}; }
  .prose .hp-lvcap { margin: 0; font-size: 13px; color: ${TOK.text2}; }
  .hp-pts { margin: 0; padding-left: 20px; }
  .hp-cta { margin: 12px 0; padding: 20px 16px; border-radius: 14px; background: ${TOK.raised}; text-align: center; }
  .prose .hp-cta p { margin: 0 0 14px; }
  .prose .hp-go { display: inline-flex; align-items: center; justify-content: center; min-width: 200px; min-height: 48px; font-size: 17px; font-weight: 700; text-decoration: none; }
  .hp-full { font-variant-numeric: tabular-nums; }
  /* room for four Chinese characters a line in the three-column table's first column */
  @media (max-width: 599px) { .prose th:first-child:nth-last-child(3), .prose td:first-child:nth-last-child(3) { min-width: 4.1em; } }
  .toc ol, .site-side ol { list-style: none; } .toc ol { padding-left: 0; }
  .toc a, .site-side a { display: flex; align-items: center; min-height: 44px; padding-top: 0; padding-bottom: 0; }
  .toc .hp-no, .site-side .hp-no { flex: none; margin-right: 8px; font: 600 12px/1 ui-monospace, Menlo, monospace; color: ${TOK.text2}; }
  .hp-grp { padding: 12px 0 2px; font-size: 13px; color: ${TOK.text2}; } .site-side .hp-grp { padding-left: 14px; }
  .trust { margin: 32px 0 0; padding: 14px 16px; border: 1px solid ${TOK.edgeRaised}; border-radius: 12px; font-size: 15px; }
  .trust p { margin: 0 0 6px; } .trust p:last-child { margin: 0; color: ${TOK.text2}; font-size: 14px; }
  html:not(.hp-js) .hp-svg [data-to] { display: none; }
  .hp-js .hp-ctl { display: flex; }
  .hp-js .hp-fb { display: block; }
  .hp-js .hp-try:not(.hp-tried) .hp-ans { display: none; }
  .hp-js .hp-off { opacity: 0; }
  .hp-js .hp-done .hp-slot { opacity: 0; }
  .hp-js .hp-beats li { cursor: pointer; }
  .hp-js .hp-beats .hp-now { border-left-color: ${TOK.gold}; background: ${GOLD_WASH}; }
  .hp-js:not(.hp-still) .hp-later { visibility: hidden; opacity: 0; }
  @media (min-width: 700px) {
    .hp-scene { grid-template-columns: minmax(0, 340px) minmax(0, 1fr); gap: 20px; padding: 16px; align-items: start; }
    .hp-flat { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); }
  }
  /* A phone shows one sentence, in a place as tall as the longest, so the controls stay put. */
  @media (max-width: 699px) {
    .hp-js:not(.hp-still) .hp-beats { display: grid; }
    .hp-js:not(.hp-still) .hp-beats li { grid-area: 1 / 1; align-self: start; }
    .hp-js:not(.hp-still) .hp-beats li:not(.hp-now) { visibility: hidden; opacity: 0; }
  }
  @media (prefers-reduced-motion: no-preference) {
    .hp-svg [data-from], .hp-ring, .hp-sum { transition: opacity .35s ease, transform .35s ease; }
    .hp-js .hp-c.hp-off { transform: translateY(12px); }
    .hp-beats li { transition: opacity .3s ease; }
    .hp-card { transition: transform .15s ease; }
    .hp-bad { animation: hp-shake .32s; }
    .hp-track .f { transition: width .4s ease; }
  }
  @keyframes hp-shake { 25% { transform: translateX(-5px); } 75% { transform: translateX(5px); } }
`;

// Plain ES5, no imports. It moves words that are already in the page and
// writes text and card pointers, never markup.
const SCRIPT = `
(function () {
  "use strict";
  var W = __WORDS__, NS = "http://www.w3.org/2000/svg";
  var still = document.documentElement.classList.contains("hp-still");
  function each(root, sel, f) { Array.prototype.forEach.call(root.querySelectorAll(sel), f); }
  function clear(e) { while (e.firstChild) e.removeChild(e.firstChild); }
  each(document, ".hp-scene[data-beats]", function (sc) {
    var n = Number(sc.getAttribute("data-beats")), now = 1, timer = null;
    var ctl = sc.querySelector(".hp-ctl"), bar = sc.querySelector(".hp-bar"), lines = sc.querySelectorAll(".hp-beats li");
    function score(v) { bar.querySelector("b").textContent = v; bar.querySelector(".f").style.width = v / 2 + "%"; }
    function paint() {
      var p = ctl.querySelector("[data-hp=play]"), s = timer ? "pause" : now === n ? "replay" : "play";
      p.setAttribute("data-state", s);
      p.setAttribute("aria-label", W[s]);
      ctl.querySelector("[data-hp=back]").disabled = now <= 1;
      ctl.querySelector("[data-hp=next]").disabled = now >= n;
      ctl.querySelector(".hp-n").textContent = now + " / " + n;
    }
    function stop() { clearTimeout(timer); timer = null; if (ctl) paint(); }
    function show(k) {
      now = Math.max(1, Math.min(n, k));
      each(sc, ".hp-svg [data-from], .hp-svg [data-to]", function (e) {
        e.classList.toggle("hp-off", now < Number(e.getAttribute("data-from") || 1) || now > Number(e.getAttribute("data-to") || n));
      });
      Array.prototype.forEach.call(lines, function (li, i) {
        li.classList.toggle("hp-now", i === now - 1);
        li.classList.toggle("hp-later", i > now - 1);
      });
      if (bar) score(bar.getAttribute("data-att").split(",")[now - 1]);
      paint();
    }
    function run() {
      show(now + 1);
      timer = now < n ? setTimeout(run, 2600) : null;
      paint();
    }
    if (ctl) {
      ctl.addEventListener("click", function (ev) {
        var b = ev.target.closest("button"), a = b && b.getAttribute("data-hp");
        if (a === "back" || a === "next") { stop(); show(now + (a === "next" ? 1 : -1)); }
        else if (a && timer) stop();
        else if (a) { if (now === n) show(1); timer = setTimeout(run, still ? 0 : 1400); paint(); }
      });
      Array.prototype.forEach.call(lines, function (li, i) { li.addEventListener("click", function () { stop(); show(i + 1); }); });
      sc.addEventListener("keydown", function (ev) {
        var d = ev.key === "ArrowRight" ? 1 : ev.key === "ArrowLeft" ? -1 : 0;
        if (d) { stop(); show(now + d); ev.preventDefault(); }
      });
      if (still) show(n);
    }
    each(sc, ".hp-try", function (tr) {
      var need = Number(tr.getAttribute("data-need")), picked = [], svg = sc.querySelector(".hp-svg"), fb = tr.querySelector(".hp-fb");
      var buttons = "[data-key]";
      function reset() { each(tr, buttons, function (b) { b.classList.remove("hp-bad", "hp-sel"); if (need > 1) b.setAttribute("aria-pressed", "false"); }); }
      function judge() {
        var key = picked.map(function (b) { return b.getAttribute("data-key"); }).sort().join(" "), said = null;
        each(tr, "[data-keys]", function (li) { if (li.getAttribute("data-keys").split("|").indexOf(key) >= 0) said = li; });
        if (!said) return;
        function at(name) { return said.getAttribute("data-" + name); }
        var ok = at("tell") !== "no", cards = at("played") ? at("played").split(" ") : [], you = svg.querySelector("[data-you]"), sum = svg.querySelector("[data-sum]");
        tr.classList.add("hp-tried");
        fb.className = "hp-fb " + at("tell");
        clear(fb);
        fb.appendChild(said.lastChild.cloneNode(true));
        reset();
        picked.forEach(function (b) { void b.offsetWidth; b.classList.add(ok ? "hp-sel" : "hp-bad"); });
        if (you) {
          clear(you);
          sc.classList.toggle("hp-done", cards.length > 0);
          cards.forEach(function (c, i) {
            var u = document.createElementNS(NS, "use");
            u.setAttribute("href", "#gic-" + c);
            u.setAttribute("x", 170 - (50 + 19 * (cards.length - 1)) / 2 + 19 * i);
            u.setAttribute("y", 174);
            you.appendChild(u);
          });
          each(svg, "[data-ring]", function (r) { r.classList.toggle("hp-on", r.getAttribute("data-ring") === at("ring")); });
          sum.classList.toggle("hp-on", at("sum") !== null);
          sum.querySelector(".hp-s1").textContent = at("sum") || "";
          sum.querySelector(".hp-s2").textContent = at("to") || "";
        }
        if (bar) score(at("bar"));
        picked = [];
      }
      each(tr, buttons, function (b) {
        if (need > 1) b.setAttribute("aria-pressed", "false");
        b.addEventListener("click", function () {
          if (now < n) { stop(); show(n); }
          var i = picked.indexOf(b);
          if (i >= 0) { picked.splice(i, 1); b.classList.remove("hp-sel"); b.setAttribute("aria-pressed", "false"); return; }
          if (!picked.length) reset();
          picked.push(b);
          b.classList.add("hp-sel");
          if (need > 1) b.setAttribute("aria-pressed", "true");
          if (picked.length === need) judge();
        });
      });
    });
  });
  each(document, ".hp-score", function (w) {
    var say = JSON.parse(w.getAttribute("data-say")), at = w.getAttribute("data-at"), up = w.getAttribute("data-up"), input = w.querySelector("input");
    input.addEventListener("input", function () {
      var i = input.value / 5;
      w.querySelector("output").textContent = input.value;
      w.querySelector(".hp-res").textContent = say[Number(at.charAt(i))];
      Array.prototype.forEach.call(w.querySelectorAll(".hp-lv span"), function (s, k) { s.classList.toggle("on", k === Number(up.charAt(i))); });
    });
  });
})();
`;

export function stepsScript(lang: Lang): string {
  const { play, pause, replay } = T[lang];
  return SCRIPT.replace("__WORDS__", JSON.stringify({ play, pause, replay }));
}

/** Who wrote the page, how it is checked, when it changed, where to report a mistake. */
export function trustBlock(lang: Lang, updated: string): string {
  if (lang === "hant") {
    return `<aside class="trust" aria-label="關於本頁"><p>作者 Jerry Yu，《Sheng Ji – Play Tractor》開發者。本頁所有牌例都經過遊戲規則引擎校驗。</p>`
      + `<p>最後更新：<time datetime="${updated}">${updated}</time> · <a href="/support">發現錯誤？告訴我們</a></p></aside>`;
  }
  return lang === "zh"
    ? `<aside class="trust" aria-label="关于本页"><p>作者 Jerry Yu，《Sheng Ji – Play Tractor》开发者。本页所有牌例都经过游戏规则引擎校验。</p>`
      + `<p>最后更新：<time datetime="${updated}">${updated}</time> · <a href="/support">发现错误？告诉我们</a></p></aside>`
    : `<aside class="trust" aria-label="About this page"><p>Written by Jerry Yu, who makes the Sheng Ji – Play Tractor app. Every card example on this page is checked by the app's rules engine.</p>`
      + `<p>Last updated <time datetime="${updated}">${updated}</time> · <a href="/support">Found a mistake? Tell us</a></p></aside>`;
}
