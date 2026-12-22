// The guides' multiple-choice figure, a ```cards block of kind `quiz`: a
// position, the options as buttons, and the answer with its reason in a
// <details> that opens on a pick.
//
// The static HTML is the finished figure: its options, and a closed answer
// anyone can open. One inline script makes the options buttons.
//
// Also here: the card faces every figure that draws whole cards points at,
// and the replay of a long list of examples (EXAMPLE_JS).
//
// server/tests/test_guide_examples.py checks every quiz block in the engine.

import { card, DiagramError, esc, spoken, type Lang } from "./cards.ts";
import { TOK } from "../tokens.ts";

const RANKS = ["2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A"];
const W = 50;
const H = 70;
const STEP = 19;
const SUIT_SIGN: Record<string, string> = { S: "♠", H: "♥", D: "♦", C: "♣" };

type Inline = (text: string) => string;

// Card faces as <use> targets for every figure on the page that needs one:
// site.ts puts cardDefs() there, and a script redraws by pointing at them, so
// it never writes markup.
const ALL_CODES = ["BJ", "LJ", ...["S", "H", "D", "C"].flatMap((s) => RANKS.map((r) => s + r))];

/** Each face a page points at with #gic-<code>, once. */
export function cardDefs(html: string): string {
  return `<svg class="gi-defs" width="0" height="0" aria-hidden="true" focusable="false"><defs>`
    + ALL_CODES.filter((c) => html.includes(`"#gic-${c}"`)).map((c) => `<g id="gic-${c}">${card(c, 0, 0)}</g>`).join("") + `</defs></svg>`;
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

/** A small row of cards. */
function row(cards: string[], label: string): string {
  const w = groupWidth(cards.length) + 4;
  const a11y = label ? `role="img" aria-label="${esc(label)}"` : 'aria-hidden="true"';
  const faces = cards.map((c, i) => `<use href="#gic-${c}" x="${2 + i * STEP}" y="2"/>`).join("");
  return `<svg class="gi-row" viewBox="0 0 ${w} ${H + 4}" style="--gi-w:${w}px" ${a11y}>${faces}</svg>`;
}

const T = {
  en: { answer: "Answer", pick: "Pick a play", you: "Your hand", trick: "The trick so far" },
  zh: { answer: "答案", pick: "选一手", you: "你的手牌", trick: "这一轮已经出的牌" },
  hant: { answer: "答案", pick: "選一手", you: "你的手牌", trick: "這一輪已經出的牌" },
} as const;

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
    ? `<div class="gi-qtrick"><span>${t.trick}</span><ul>${q.plays.map((p, i) => `<li>${row(p, `${q.names[i]}${colon(lang)}${spokenList(p, lang)}`)}<span>${esc(q.names[i])}</span></li>`).join("")}</ul></div>`
    : "";
  const hand = `<div class="gi-qhand"><span>${t.you}</span>${row(q.hand, `${t.you}${colon(lang)}${spokenList(q.hand, lang)}`)}</div>`;
  const opts = q.options.map((o, i) => `<li data-opt="${i === q.answer ? "y" : "n"}"><strong>${letters[i]}.</strong> `
    + `${row(o, "")}<span class="gi-ol">${o.map((c) => cardText(c, lang)).join(" ")}</span></li>`).join("");
  return `<figure class="gi gi-quiz" data-gi-quiz><p class="gi-ask">${inline(f.ask)}</p>${trick}${hand}`
    + `<ol class="gi-opts" aria-label="${t.pick}">${opts}</ol>`
    + `<details class="gi-ans"><summary>${t.answer}</summary><p><strong>${letters[q.answer]}.</strong> ${inline(f.why)}</p></details></figure>`;
}

// ------------------------------------------------------------ page support

export const INTERACTIVE_CSS = `
  .gi { margin: 20px 0; padding: 12px; border-radius: 14px; background: ${TOK.raised}; }
  .gi figcaption { margin-top: 8px; font-size: 14px; color: ${TOK.textDim}; }
  .gi svg { display: block; height: auto; }
  .gi-defs { position: absolute; width: 0; height: 0; overflow: hidden; }
  .gi-row { width: calc(var(--gi-w) * .72); max-width: 100%; }
  .gi-opts button:focus-visible, .gi-ans summary:focus-visible { outline: 2px solid ${TOK.gold}; outline-offset: 2px; }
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
`;

// Plain ES5, no imports.
export const QUIZ_JS = `
(function () {
  var each = function (list, f) { Array.prototype.forEach.call(list, f); };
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
})();
`;

/** Does this rendered body hold an interactive figure? */
export function hasInteractive(html: string): boolean {
  return html.includes("data-gi-quiz");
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
