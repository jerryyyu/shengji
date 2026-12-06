// How-to-play's reference figures, each a ```cards block kind:
//
// - `seats`: the table from above: partners opposite, the kitty, the order of
//   play. Static.
// - `verdicts`: "is this a pair, a tractor?" cases; tap a case for its answer.
// - `slider`: the attackers' points (0 to 200) to the outcome and the levels.
// - `follow`: a lead and a hand; pick cards and read whether the play is legal.
// - `timeline`: the whole walkthrough hand, trick by trick, with the
//   attackers' running total; tap a trick to see it.
//
// As in interactive.ts, the static HTML is complete: answers print, the
// outcome table and every legal play are listed, the hand is a table. The
// script (HOWTO_JS) only shows, hides and looks up.
//
// Engine data: the verdicts are checked by test_guide_examples.py; the
// slider's outcomes come from scoreCalc.ts (held to the engine by
// score_cases.json); the follow positions and the hand come from
// __fixtures__/howto_cases.json, which server/scripts/seo_stats/howto_cases.py
// writes from the engine and the server tests hold to it.

import CASES from "./__fixtures__/howto_cases.json" with { type: "json" };
import { card, DiagramError, esc, spoken, type Lang } from "./cards.ts";
import { SPOT, useCard } from "./interactive.ts";
import { RANKS, score, type Rank } from "./scoreCalc.ts";
import { TOK } from "../tokens.ts";

type Inline = (text: string) => string;
const W = 50;
const H = 70;
const STEP = 19;
const GOLD = TOK.gold;
const BLUE = TOK.guideTeam;
const LABEL = TOK.guideLabel;
const DIM = TOK.textDim;
const SUIT_SIGN: Record<string, string> = { S: "♠", H: "♥", D: "♦", C: "♣" };

export interface HowtoCases {
  hand: string[];
  follow: Record<string, { lead: string[]; plays: Record<string, string> }>;
  walkthrough: { plays: [string, string[]][]; winner: string; points: number; attackers: number; kitty?: number; final?: number }[];
}
export const HOWTO_CASES = CASES as unknown as HowtoCases;

const T = {
  en: {
    seat: { N: "North", E: "East", S: "South", W: "West" } as Record<string, string>,
    defend: "defend", attack: "attack", cards: "25 cards", kitty: "kitty, 8 cards",
    seatsAlt: "The table from above: North and South are partners and defend, East and West are partners and attack. Each has 25 cards; 8 face-down cards in the middle are the kitty. Play runs clockwise: North, East, South, West.",
    yesPair: "Yes, a pair", yesTractor: "Yes, a tractor", no: "No", level: "level {r}", tap: "Tap a case to check it",
    pts: "Attackers' points", outcome: {
      d3: "Defenders up 3 levels", d2: "Defenders up 2 levels", d1: "Defenders up 1 level",
      a0: "Attackers take the deal", a: "Attackers take the deal and go up {n}",
    } as Record<string, string>,
    band: "Attackers' points", result: "Result", thisHand: "this hand",
    lead: "Lead", hand: "Your hand", legalPlays: "Legal plays", anyN: "Any {n} cards", positions: "Lead",
    status: { ok: "Legal.", win: "Legal, and it beats the lead.", suit: "You still hold the suit led.",
      pair: "You hold a pair in the suit led, so it goes in.", tractor: "You hold a tractor in the suit led, so it goes in.",
      all: "Every card you hold in the suit led goes in first.", count: "Pick {n} cards." } as Record<string, string>,
    leads: { single: "A single", pair: "A pair", odd: "A pair, no pair to answer", trump: "A trump pair",
      tractor: "A tractor", void: "A suit you're out of" } as Record<string, string>,
    trick: "Trick", leader: "Led by", won: "Won by", points: "Points", pointsIn: "points", running: "Attackers' total",
    kittyRow: "Kitty, won on the last trick", att: "attackers", def: "defenders", shown: "played out above",
    total: "{t} in tricks + {k} from the kitty = {f}", goal: "80 to take the deal",
  },
  zh: {
    seat: { N: "北家", E: "东家", S: "南家", W: "西家" } as Record<string, string>,
    defend: "庄家方", attack: "闲家", cards: "25 张", kitty: "底牌 8 张",
    seatsAlt: "从上往下看牌桌：南北是对家，是庄家方；东西是对家，是闲家。每人 25 张，中间扣着 8 张底牌。本站顺时针出牌：北、东、南、西。",
    yesPair: "是对子", yesTractor: "是拖拉机", no: "不是", level: "打 {r}", tap: "点一下看答案",
    pts: "闲家得分", outcome: {
      d3: "庄家方升 3 级", d2: "庄家方升 2 级", d1: "庄家方升 1 级", a0: "闲家上台", a: "闲家上台，升 {n} 级",
    } as Record<string, string>,
    band: "闲家得分", result: "结果", thisHand: "这一局",
    lead: "首家出", hand: "你的手牌", legalPlays: "可以出的", anyN: "任意 {n} 张", positions: "首家出",
    status: { ok: "可以。", win: "可以，而且能管上首家。", suit: "你手里还有这门，得跟这门。",
      pair: "你有这门的对子，得出对子。", tractor: "你有这门的拖拉机，得出拖拉机。",
      all: "这门的牌得先全部跟出。", count: "选 {n} 张。" } as Record<string, string>,
    leads: { single: "单张", pair: "对子", odd: "对子，你没有对子", trump: "主对子", tractor: "拖拉机", void: "你没有的花色" } as Record<string, string>,
    trick: "轮", leader: "首家", won: "赢家", points: "分", pointsIn: "分", running: "闲家累计",
    kittyRow: "底牌，闲家赢了最后一轮", att: "闲家", def: "庄家方", shown: "上文演示过",
    total: "轮次 {t} 分 + 抠底 {k} 分 = {f} 分", goal: "80 分上台",
  },
  hant: {
    seat: { N: "北家", E: "東家", S: "南家", W: "西家" } as Record<string, string>,
    defend: "莊家方", attack: "閒家", cards: "25 張", kitty: "底牌 8 張",
    seatsAlt: "從上往下看牌桌：南北是對家，是莊家方；東西是對家，是閒家。每人 25 張，中間扣著 8 張底牌。本站順時針出牌：北、東、南、西。",
    yesPair: "是對子", yesTractor: "是拖拉機", no: "不是", level: "打 {r}", tap: "點一下看答案",
    pts: "閒家得分", outcome: {
      d3: "莊家方升 3 級", d2: "莊家方升 2 級", d1: "莊家方升 1 級", a0: "閒家上台", a: "閒家上台，升 {n} 級",
    } as Record<string, string>,
    band: "閒家得分", result: "結果", thisHand: "這一局",
    lead: "首家出", hand: "你的手牌", legalPlays: "可以出的", anyN: "任意 {n} 張", positions: "首家出",
    status: { ok: "可以。", win: "可以，而且能管上首家。", suit: "你手裡還有這門，得跟這門。",
      pair: "你有這門的對子，得出對子。", tractor: "你有這門的拖拉機，得出拖拉機。",
      all: "這門的牌得先全部跟出。", count: "選 {n} 張。" } as Record<string, string>,
    leads: { single: "單張", pair: "對子", odd: "對子，你沒有對子", trump: "主對子", tractor: "拖拉機", void: "你沒有的花色" } as Record<string, string>,
    trick: "輪", leader: "首家", won: "贏家", points: "分", pointsIn: "分", running: "閒家累計",
    kittyRow: "底牌，閒家贏了最後一輪", att: "閒家", def: "莊家方", shown: "上文示範過",
    total: "輪次 {t} 分 + 摳底 {k} 分 = {f} 分", goal: "80 分上台",
  },
} as const;

function fill(s: string, v: Record<string, string | number>): string {
  return s.replace(/\{(\w+)\}/g, (_, k: string) => String(v[k]));
}

function bars(value: string | undefined): string[] {
  return value === undefined ? [] : value.split("|").map((s) => s.trim());
}

function codes(group: string): string[] {
  const out = group.trim().split(/\s+/).filter(Boolean);
  for (const c of out) card(c, 0, 0);
  return out;
}

/** "♠K", "♥Q♥Q", red suits wrapped; jokers in words. */
function cardsText(cards: string[], lang: Lang): string {
  return cards.map((c) => {
    if (c === "BJ" || c === "LJ") return esc(spoken(c, lang));
    const t = SUIT_SIGN[c[0]] + c.slice(1);
    return c[0] === "H" || c[0] === "D" ? `<span class="red">${t}</span>` : t;
  }).join(cards.some((c) => c === "BJ" || c === "LJ") ? (lang === "en" ? ", " : "、") : "");
}

function fan(cards: string[], scale = 0.72): string {
  const w = W + (cards.length - 1) * STEP + 4;
  return `<svg class="hw-fan" viewBox="0 0 ${w} ${H + 4}" style="width:${Math.round(w * scale)}px" aria-hidden="true">`
    + cards.map((c, i) => useCard(c, 2 + i * STEP, 2)).join("") + `</svg>`;
}

// ---------------------------------------------------------------- seats

export function renderSeats(f: Record<string, string>, lang: Lang, inline: Inline): string {
  const t = T[lang];
  const Wd = 340;
  const Ht = 300;
  const seat = (k: string, x: number, y: number, team: "d" | "a") => {
    const color = team === "d" ? GOLD : BLUE;
    return `<g><rect x="${x - 50}" y="${y - 22}" width="100" height="44" rx="10" fill="${TOK.ground}" fill-opacity=".8" stroke="${color}" stroke-width="2"/>`
      + `<text x="${x}" y="${y - 4}" fill="${color}" font-size="13" font-weight="800" text-anchor="middle">${esc(t.seat[k])}</text>`
      + `<text x="${x}" y="${y + 13}" fill="${LABEL}" font-size="11" text-anchor="middle">${esc(team === "d" ? t.defend : t.attack)} · ${esc(t.cards)}</text></g>`;
  };
  const cx = Wd / 2;
  const cy = Ht / 2 + 4;
  const kitty = [0, 1, 2].map((i) => card("XX", cx - 32 + i * 7, cy - 42 + i * 2)).join("");
  // a clockwise ring of arrows round the kitty: N → E → S → W
  const r = 92;
  const arc = (a0: number, a1: number) => {
    const p = (a: number) => `${(cx + r * Math.cos(a)).toFixed(1)} ${(cy + r * Math.sin(a)).toFixed(1)}`;
    return `<path d="M${p(a0)} A${r} ${r} 0 0 1 ${p(a1)}" fill="none" stroke="${DIM}" stroke-width="2" marker-end="url(#hw-ar)"/>`;
  };
  const q = Math.PI / 2;
  const arrows = [-q, 0, q, Math.PI].map((a) => arc(a + 0.32, a + q - 0.32)).join("");
  const svg = `<svg class="hw-seats" viewBox="0 0 ${Wd} ${Ht}" role="img" aria-label="${esc(t.seatsAlt)}" font-family="system-ui, -apple-system, 'Segoe UI', sans-serif">`
    + `<defs><marker id="hw-ar" viewBox="0 0 10 10" refX="7" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M0 0 L10 5 L0 10 Z" fill="${DIM}"/></marker></defs>`
    + `<rect width="${Wd}" height="${Ht}" rx="14" fill="${TOK.felt2}"/>`
    + arrows + kitty
    + `<text x="${cx}" y="${cy + 48}" fill="${LABEL}" font-size="11" text-anchor="middle">${esc(t.kitty)}</text>`
    + seat("N", cx, 32, "d") + seat("S", cx, Ht - 30, "d") + seat("W", 58, cy, "a") + seat("E", Wd - 58, cy, "a")
    + `</svg>`;
  const caption = f.caption ? `<figcaption>${inline(f.caption)}</figcaption>` : "";
  return `<figure class="gi hw-seatfig">${svg}${caption}</figure>`;
}

// ------------------------------------------------------------- verdicts

export interface VerdictCase { cards: string[]; rank: string; verdict: string; why: string }

export function parseVerdicts(f: Record<string, string>): VerdictCase[] {
  const cases = bars(f.cases).map(codes);
  const ranks = bars(f.ranks);
  const verdicts = bars(f.verdicts);
  const why = bars(f.why);
  if (!cases.length || verdicts.length !== cases.length || why.length !== cases.length) {
    throw new DiagramError("verdicts needs a verdict and a why per case");
  }
  if (verdicts.some((v) => !["pair", "tractor", "no"].includes(v))) throw new DiagramError("a verdict is pair, tractor or no");
  return cases.map((cards, i) => ({ cards, rank: ranks[i] || f.rank || "2", verdict: verdicts[i], why: why[i] }));
}

export function renderVerdicts(f: Record<string, string>, lang: Lang, inline: Inline): string {
  const t = T[lang];
  const items = parseVerdicts(f).map((c) => {
    const answer = c.verdict === "pair" ? t.yesPair : c.verdict === "tractor" ? t.yesTractor : t.no;
    const level = c.rank !== (f.rank || "2") ? `<span class="hw-lv">${esc(fill(t.level, { r: c.rank }))}</span>` : "";
    return `<li class="hw-case hw-${c.verdict === "no" ? "no" : "yes"}"><div class="hw-q">${fan(c.cards, 0.62)}`
      + `<span class="hw-ct">${cardsText(c.cards, lang)}</span>${level}</div>`
      + `<p class="hw-a"><strong>${esc(answer)}.</strong> ${inline(c.why)}</p></li>`;
  }).join("");
  const caption = f.caption ? `<figcaption>${inline(f.caption)}</figcaption>` : "";
  return `<figure class="gi hw-verdicts" data-gi-verdicts><p class="hw-tap" hidden>${esc(t.tap)}</p><ul>${items}</ul>${caption}</figure>`;
}

// --------------------------------------------------------------- slider

/** The outcome of a final score for this page's hand (both teams on 2). */
export function outcomeKey(points: number): { key: string; n: number; team: "d" | "a" } {
  const r = score({ trickPoints: points, attackersWonLast: false, kittyPoints: 0, leadCards: 1, leadLargest: 1,
    variant: "site", banker: 0, levels: ["2", "2"] as [Rank, Rank] });
  if (r.winner === "defenders") return { key: `d${r.levelsGained}`, n: r.levelsGained, team: "d" };
  return { key: r.levelsGained ? "a" : "a0", n: r.levelsGained, team: "a" };
}

export function renderSlider(f: Record<string, string>, lang: Lang, inline: Inline): string {
  const t = T[lang];
  const value = Number(f.value ?? "75");
  if (!(value >= 0 && value <= 200 && value % 5 === 0)) throw new DiagramError("slider value is 0 to 200 in fives");
  const steps: [string, number][] = [];
  for (let p = 0; p <= 200; p += 5) {
    const o = outcomeKey(p);
    steps.push([o.key, o.n]);
  }
  const say = (p: number) => {
    const o = outcomeKey(p);
    return fill(t.outcome[o.key], { n: o.n });
  };
  // the bands as a table, from the same outcomes
  const bands: { from: number; to: number; key: string; n: number }[] = [];
  for (let p = 0; p <= 200; p += 5) {
    const o = outcomeKey(p);
    const last = bands[bands.length - 1];
    if (last && last.key === o.key && last.n === o.n) last.to = p;
    else bands.push({ from: p, to: p, key: o.key, n: o.n });
  }
  const rows = bands.map((b) => {
    const here = value >= b.from && value <= b.to;
    const range = b.from === b.to ? `${b.from}` : `${b.from}–${b.to}`;
    return `<tr${here ? ' class="hw-here"' : ""}><td>${range}</td><td>${esc(fill(t.outcome[b.key], { n: b.n }))}${here ? ` <span class="hw-tag">${esc(t.thisHand)}</span>` : ""}</td></tr>`;
  }).join("");
  const cells = RANKS.map((r, i) => `<span class="hw-rk" data-i="${i}">${r}</span>`).join("");
  const o = outcomeKey(value);
  const control = `<div class="hw-sl" hidden><label><span>${esc(t.pts)}</span> <output>${value}</output>`
    + `<input type="range" min="0" max="200" step="5" value="${value}" aria-label="${esc(t.pts)}"></label>`
    + `<div class="hw-track" aria-hidden="true">${cells}<span class="hw-mk hw-${o.team}" style="--i:${o.n}"></span></div>`
    + `<p class="hw-out" aria-live="polite">${esc(say(value))}</p></div>`;
  const caption = f.caption ? `<figcaption>${inline(f.caption)}</figcaption>` : "";
  return `<figure class="gi hw-slider" data-gi-slider data-steps='${JSON.stringify(steps)}' data-value="${value}">${control}`
    + `<div class="table"><table><thead><tr><th>${esc(t.band)}</th><th>${esc(t.result)}</th></tr></thead><tbody>${rows}</tbody></table></div>${caption}</figure>`;
}

// --------------------------------------------------------------- follow

export function renderFollow(f: Record<string, string>, lang: Lang, inline: Inline): string {
  const t = T[lang];
  const ids = (f.cases ?? "").split(/\s+/).filter(Boolean);
  if (!ids.length || ids.some((id) => !HOWTO_CASES.follow[id])) throw new DiagramError("follow cases must name fixture positions");
  const hand = HOWTO_CASES.hand;
  const chips = ids.map((id, i) => `<button type="button" data-case="${id}" aria-pressed="${i === 0}">${esc(t.leads[id])}</button>`).join("");
  const handButtons = hand.map((c, i) => `<button type="button" class="hw-card" data-i="${i}" aria-pressed="false" aria-label="${esc(spoken(c, lang))}">`
    + `<svg viewBox="0 0 ${W + 4} ${H + 14}" aria-hidden="true">${useCard(c, 2, 12)}</svg></button>`).join("");
  const statics = ids.map((id) => {
    const c = HOWTO_CASES.follow[id];
    const legal = Object.entries(c.plays).filter(([, v]) => v === "ok" || v === "win").map(([k]) => k.split(",").map((i) => hand[Number(i)]));
    const list = legal.length > 6
      ? esc(fill(t.anyN, { n: c.lead.length }))
      : legal.map((cards) => cardsText(cards, lang)).join(lang === "en" ? ", " : "、");
    return `<li data-case="${id}"><strong>${esc(t.leads[id])}</strong>: ${esc(t.lead)} ${cardsText(c.lead, lang)}. ${esc(t.legalPlays)}: ${list}.</li>`;
  }).join("");
  // each lead also as text, so the shown lead has a text alternative beside its picture
  const data = Object.fromEntries(ids.map((id) => {
    const c = HOWTO_CASES.follow[id];
    return [id, { ...c, text: c.lead.map((x) => (x === "BJ" || x === "LJ" ? spoken(x, lang) : SUIT_SIGN[x[0]] + x.slice(1))).join(""),
      said: c.lead.map((x) => spoken(x, lang)).join(lang === "en" ? ", " : "、") }];
  }));
  const caption = f.caption ? `<figcaption>${inline(f.caption)}</figcaption>` : "";
  return `<figure class="gi hw-follow" data-gi-follow data-cases='${JSON.stringify(data).replace(/'/g, "&#39;")}'>`
    + `<div class="hw-live" hidden><div class="hw-chips" role="group" aria-label="${esc(t.positions)}">${chips}</div>`
    + `<p class="hw-lead"><span>${esc(t.lead)}</span><svg class="hw-leadfan" aria-hidden="true"></svg>`
    + `<span class="hw-leadtext" aria-hidden="true"></span><span class="hw-sr"></span></p>`
    + `<div class="hw-hand" role="group" aria-label="${esc(t.hand)}">${handButtons}</div>`
    + `<p class="hw-status" aria-live="polite"></p></div>`
    + `<div class="hw-statichand"><span>${esc(t.hand)}</span> ${fan(hand)}</div>`
    + `<ul class="hw-legal">${statics}</ul>${caption}</figure>`;
}

// ------------------------------------------------------------- timeline

function miniTable(trick: HowtoCases["walkthrough"][number], lang: Lang): string {
  const t = T[lang];
  const parts: string[] = [];
  for (const [seat, cards] of trick.plays) {
    const s = SPOT[seat];
    const gw = W + (cards.length - 1) * STEP;
    const x = s.cx - gw / 2;
    if (seat === trick.winner) {
      parts.push(`<rect x="${x - 6}" y="${s.top - 6}" width="${gw + 12}" height="${H + 12}" rx="9" fill="${GOLD}" fill-opacity=".16" stroke="${GOLD}" stroke-width="2.5"/>`);
    }
    parts.push(cards.map((c, i) => useCard(c, x + i * STEP, s.top)).join(""));
    parts.push(`<text x="${s.cx}" y="${s.ly}" fill="${LABEL}" font-size="12" font-weight="600" text-anchor="middle">${esc(t.seat[seat])}</text>`);
  }
  return `<svg class="gi-table" viewBox="0 0 340 284" aria-hidden="true" font-family="system-ui, -apple-system, 'Segoe UI', sans-serif">${parts.join("")}</svg>`;
}

export function renderTimeline(f: Record<string, string>, lang: Lang, inline: Inline): string {
  const t = T[lang];
  const hand = HOWTO_CASES.walkthrough;
  const marked = new Set((f.mark ?? "").split(/\s+/).filter(Boolean).map(Number));
  const att = new Set(["E", "W"]);
  const last = hand[hand.length - 1];
  const final = last.final ?? 0;
  const kittyPts = last.kitty ?? 0;
  const max = 120;
  const pct = (n: number) => `${((n / max) * 100).toFixed(1)}%`;
  const meter = `<div class="hw-meter" aria-hidden="true"><span class="hw-tr" style="width:${pct(last.attackers)}"></span>`
    + `<span class="hw-kt" style="left:${pct(last.attackers)};width:${pct(kittyPts)}"></span>`
    + `<span class="hw-80" style="left:${pct(80)}"></span></div>`
    + `<p class="hw-sum">${esc(fill(t.total, { t: last.attackers, k: kittyPts, f: final }))} · ${esc(t.goal)}</p>`;
  const cells = hand.map((tr, i) => {
    const side = att.has(tr.winner) ? "att" : "def";
    return `<li><button type="button" class="hw-cell hw-${side}${marked.has(i + 1) ? " hw-mark" : ""}" data-i="${i}" aria-pressed="false" `
      + `aria-label="${esc(`${t.trick} ${i + 1}: ${t.seat[tr.winner]}, ${tr.points} ${t.pointsIn}`)}">`
      + `<span class="hw-n">${i + 1}</span><span class="hw-p">${tr.points || ""}</span></button></li>`;
  }).join("");
  const views = hand.map((tr, i) => `<div class="hw-view" data-i="${i}" hidden>${miniTable(tr, lang)}`
    + `<p>${esc(t.trick)} ${i + 1} · ${esc(t.won)}: ${esc(t.seat[tr.winner])} (${esc(att.has(tr.winner) ? t.att : t.def)}) · ${tr.points} ${esc(t.pointsIn)} · ${esc(t.running)} ${tr.attackers}</p></div>`).join("");
  const rows = hand.map((tr, i) => `<tr${marked.has(i + 1) ? ' class="hw-here"' : ""}><td>${i + 1}</td><td>${esc(t.seat[tr.plays[0][0]])}: ${cardsText(tr.plays[0][1], lang)}</td>`
    + `<td>${esc(t.seat[tr.winner])}</td><td>${tr.points}</td><td>${tr.attackers}</td></tr>`).join("")
    + `<tr><td></td><td>${esc(t.kittyRow)}</td><td></td><td>+${kittyPts}</td><td>${final}</td></tr>`;
  const caption = f.caption ? `<figcaption>${inline(f.caption)}</figcaption>` : "";
  return `<figure class="gi hw-timeline" data-gi-timeline>${meter}<ol class="hw-cells">${cells}</ol>`
    + `<div class="hw-views" aria-live="polite">${views}</div>`
    + `<details class="hw-rows"><summary>${esc(t.trick)} 1–${hand.length}</summary><div class="table"><table><thead><tr><th>${esc(t.trick)}</th><th>${esc(t.leader)}</th><th>${esc(t.won)}</th><th>${esc(t.points)}</th><th>${esc(t.running)}</th></tr></thead>`
    + `<tbody>${rows}</tbody></table></div></details>${caption}</figure>`;
}

// ------------------------------------------------------------ page parts

export const HOWTO_CSS = `
  .hw-seats { display: block; width: 100%; max-width: 420px; height: auto; margin: 0 auto; }
  .hw-verdicts ul { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 10px; margin: 0; padding: 0; list-style: none; }
  .hw-case { padding: 8px; border: 1px solid ${TOK.edgeRaised}; border-radius: 12px; background: ${TOK.raised}; }
  .hw-q { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px; font-size: 14px; color: ${TOK.text}; }
  .hw-q button { all: unset; display: flex; flex-wrap: wrap; align-items: center; gap: 4px 8px; width: 100%; cursor: pointer; }
  .hw-q button:focus-visible { outline: 2px solid ${TOK.gold}; outline-offset: 3px; border-radius: 8px; }
  .hw-fan { display: block; height: auto; }
  .hw-lv { font-size: 12px; color: ${TOK.gold}; }
  .hw-a { margin: 6px 0 0; font-size: 14px; }
  .hw-yes .hw-a strong { color: ${TOK.guideGoodInk}; } .hw-no .hw-a strong { color: ${TOK.guideBadInk}; }
  .gi-js .hw-case:not(.hw-open) .hw-a { display: none; }
  .hw-tap { margin: 0 0 8px; font-size: 14px; color: ${TOK.textDim}; }
  .hw-sl label { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; font-size: 15px; color: ${TOK.guideLabel}; }
  .hw-sl output { min-width: 3ch; font-weight: 800; color: ${TOK.gold}; }
  .hw-sl input { flex: 1 1 200px; min-height: 44px; accent-color: ${TOK.gold}; }
  .hw-track { position: relative; display: grid; grid-template-columns: repeat(13, 1fr); gap: 2px; margin: 18px 0 4px; }
  .hw-rk { padding: 4px 0; border-radius: 5px; background: ${TOK.raised}; color: ${TOK.guideLabel}; font-size: 12px; font-weight: 700; text-align: center; }
  .hw-mk { position: absolute; top: -12px; left: calc((var(--i) + .5) * 100% / 13); width: 0; height: 0; transform: translateX(-6px);
           border: 6px solid transparent; border-top-color: ${TOK.gold}; transition: left .3s ease-out; }
  .hw-mk.hw-a { border-top-color: ${TOK.guideTeam}; }
  .hw-out { margin: 8px 0 0; font-weight: 700; color: ${TOK.text}; }
  .hw-here td { background: ${TOK.guideHere}; }
  .hw-tag { font-size: 12px; color: ${TOK.gold}; }
  .hw-chips { display: flex; flex-wrap: wrap; gap: 6px; }
  .hw-chips button, .hw-card { min-height: 44px; border: 1px solid ${TOK.edgeRaised}; border-radius: 12px; background: ${TOK.raised}; color: ${TOK.text}; font: 600 14px system-ui, sans-serif; cursor: pointer; }
  .hw-chips button { padding: 0 12px; }
  .hw-chips button[aria-pressed="true"] { border-color: ${TOK.gold}; background: ${TOK.guidePick}; }
  .hw-lead { display: flex; align-items: center; gap: 10px; margin: 10px 0; font-size: 14px; color: ${TOK.textDim}; }
  .hw-leadfan { height: 60px; }
  .hw-leadtext { font-size: 15px; font-weight: 700; color: ${TOK.text}; }
  .hw-sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
  .hw-hand { display: grid; grid-template-columns: repeat(9, 1fr); gap: 3px; }
  .hw-card { padding: 0; background: none; border-color: transparent; }
  .hw-card svg { display: block; width: 100%; height: auto; transition: transform .15s; }
  .hw-card[aria-pressed="true"] svg { transform: translateY(-10px); }
  .hw-card[aria-pressed="true"] { border-color: ${TOK.gold}; }
  .hw-card:focus-visible, .hw-chips button:focus-visible, .hw-cell:focus-visible { outline: 2px solid ${TOK.gold}; outline-offset: 2px; }
  .hw-status { min-height: 1.6em; margin: 10px 0 0; font-weight: 700; color: ${TOK.text}; }
  .hw-status.hw-bad { color: ${TOK.guideBadInk}; } .hw-status.hw-good { color: ${TOK.guideGoodInk}; }
  .hw-legal { margin: 8px 0 0; padding-left: 20px; font-size: 14px; }
  .hw-statichand { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; font-size: 14px; color: ${TOK.textDim}; }
  .gi-js .hw-legal, .gi-js .hw-statichand { display: none; }
  .hw-meter { position: relative; height: 14px; margin: 4px 0; border-radius: 7px; background: ${TOK.raised}; overflow: hidden; }
  .hw-tr, .hw-kt { position: absolute; top: 0; bottom: 0; }
  .hw-tr { left: 0; background: ${TOK.guideTeam}; } .hw-kt { background: repeating-linear-gradient(45deg, ${TOK.guideTeam}, ${TOK.guideTeam} 4px, ${TOK.guideTeamLo} 4px, ${TOK.guideTeamLo} 8px); }
  .hw-80 { position: absolute; top: 0; bottom: 0; width: 2px; background: ${TOK.gold}; }
  .hw-sum { margin: 2px 0 10px; font-size: 13px; color: ${TOK.textDim}; }
  .hw-cells { display: grid; grid-template-columns: repeat(7, 1fr); gap: 4px; margin: 0; padding: 0; list-style: none; }
  .hw-cell { width: 100%; min-height: 44px; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 1px; padding: 2px;
             border: 2px solid ${TOK.edgeRaised}; border-radius: 10px; background: ${TOK.raised}; color: ${TOK.text}; font: 700 13px system-ui, sans-serif; cursor: pointer; }
  .hw-cell.hw-att { border-color: ${TOK.guideTeam}; } .hw-cell.hw-def { border-color: ${TOK.goldFaceHi}; }
  .hw-cell.hw-mark { box-shadow: inset 0 -3px 0 ${TOK.gold}; }
  .hw-cell[aria-pressed="true"] { background: ${TOK.guidePick}; }
  .hw-n { font-size: 11px; font-weight: 600; color: ${TOK.textDim}; } .hw-p { min-height: 1em; color: ${TOK.gold}; }
  .hw-view p { margin: 6px 0 0; font-size: 14px; }
  .hw-rows summary { cursor: pointer; color: ${TOK.gold}; font-weight: 700; min-height: 32px; margin-top: 10px; }
  .trust { margin: 32px 0 0; padding: 14px 16px; border: 1px solid ${TOK.edgeRaised}; border-radius: 12px; font-size: 15px; }
  .trust p { margin: 0 0 6px; } .trust p:last-child { margin: 0; color: ${TOK.textDim}; font-size: 14px; }
  @media (prefers-reduced-motion: reduce) { .hw-mk, .hw-card svg { transition: none !important; } }
`;

export const HOWTO_JS = `
  each(document.querySelectorAll("[data-gi-verdicts]"), function (fig) {
    fig.classList.add("gi-js");
    fig.querySelector(".hw-tap").hidden = false;
    each(fig.querySelectorAll(".hw-case"), function (li) {
      var q = li.querySelector(".hw-q"), b = document.createElement("button"), a = li.querySelector(".hw-a");
      b.type = "button";
      b.setAttribute("aria-expanded", "false");
      while (q.firstChild) b.appendChild(q.firstChild);
      q.appendChild(b);
      a.id = a.id || ("hwa" + Math.random().toString(36).slice(2));
      b.setAttribute("aria-controls", a.id);
      b.addEventListener("click", function () {
        var open = li.classList.toggle("hw-open");
        b.setAttribute("aria-expanded", String(open));
      });
    });
  });
  each(document.querySelectorAll("[data-gi-slider]"), function (fig) {
    var steps = JSON.parse(fig.getAttribute("data-steps"));
    var box = fig.querySelector(".hw-sl"), input = box.querySelector("input"), out = box.querySelector("output");
    var say = box.querySelector(".hw-out"), mk = box.querySelector(".hw-mk");
    function draw() {
      var p = Number(input.value), s = steps[p / 5];
      out.textContent = String(p);
      say.textContent = fill(C.outcome[s[0]], { n: s[1] });
      mk.style.setProperty("--i", String(s[1]));
      mk.className = "hw-mk hw-" + (s[0].charAt(0) === "d" ? "d" : "a");
      each(fig.querySelectorAll("tbody tr"), function (tr) {
        var r = tr.cells[0].textContent.split("\\u2013"), lo = Number(r[0]), hi = Number(r[1] || r[0]);
        tr.classList.toggle("hw-here", p >= lo && p <= hi);
      });
    }
    input.addEventListener("input", draw);
    box.hidden = false;
  });
  each(document.querySelectorAll("[data-gi-follow]"), function (fig) {
    var data = JSON.parse(fig.getAttribute("data-cases")), id = Object.keys(data)[0], picked = [];
    var live = fig.querySelector(".hw-live"), status = fig.querySelector(".hw-status"), leadSvg = fig.querySelector(".hw-leadfan");
    var cards = fig.querySelectorAll(".hw-card"), ns = "http://www.w3.org/2000/svg";
    var leadText = fig.querySelector(".hw-leadtext"), leadSaid = fig.querySelector(".hw-sr");
    function drawLead() {
      leadText.textContent = data[id].text;
      leadSaid.textContent = data[id].said;
      var lead = data[id].lead, w = 50 + (lead.length - 1) * 19 + 4;
      while (leadSvg.firstChild) leadSvg.removeChild(leadSvg.firstChild);
      leadSvg.setAttribute("viewBox", "0 0 " + w + " 74");
      leadSvg.style.width = Math.round(w * 0.8) + "px";
      lead.forEach(function (c, i) {
        var u = document.createElementNS(ns, "use");
        u.setAttribute("href", "#gic-" + c); u.setAttribute("x", String(2 + i * 19)); u.setAttribute("y", "2");
        leadSvg.appendChild(u);
      });
    }
    function check() {
      var need = data[id].lead.length;
      status.className = "hw-status";
      if (picked.length !== need) { status.textContent = fill(C.status.count, { n: need }); return; }
      var v = data[id].plays[picked.slice().sort(function (a, b) { return a - b; }).join(",")];
      status.textContent = C.status[v];
      status.classList.add(v === "ok" || v === "win" ? "hw-good" : "hw-bad");
    }
    function pick(k) {
      id = k; picked = [];
      each(fig.querySelectorAll("[data-case]"), function (b) { if (b.tagName === "BUTTON") b.setAttribute("aria-pressed", String(b.getAttribute("data-case") === k)); });
      each(cards, function (b) { b.setAttribute("aria-pressed", "false"); });
      drawLead(); check();
    }
    each(fig.querySelectorAll(".hw-chips button"), function (b) { b.addEventListener("click", function () { pick(b.getAttribute("data-case")); }); });
    each(cards, function (b) {
      b.addEventListener("click", function () {
        var i = Number(b.getAttribute("data-i")), at = picked.indexOf(i);
        if (at >= 0) picked.splice(at, 1);
        else { if (picked.length >= data[id].lead.length) return; picked.push(i); }
        b.setAttribute("aria-pressed", String(at < 0));
        check();
      });
    });
    fig.classList.add("gi-js");
    live.hidden = false;
    pick(id);
  });
  each(document.querySelectorAll("[data-gi-timeline]"), function (fig) {
    var cells = fig.querySelectorAll(".hw-cell"), views = fig.querySelectorAll(".hw-view");
    function show(i) {
      each(cells, function (c) { c.setAttribute("aria-pressed", String(Number(c.getAttribute("data-i")) === i)); });
      each(views, function (v) { v.hidden = Number(v.getAttribute("data-i")) !== i; });
    }
    each(cells, function (c) { c.addEventListener("click", function () { show(Number(c.getAttribute("data-i"))); }); });
    show(cells.length - 1);
  });
`;

export function howtoConfig(lang: Lang): Record<string, unknown> {
  const t = T[lang];
  return { outcome: t.outcome, status: t.status };
}

export function hasHowto(html: string): boolean {
  return /data-gi-(verdicts|slider|follow|timeline)/.test(html);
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
