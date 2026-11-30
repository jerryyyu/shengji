// @vitest-environment node
/// <reference types="node" />
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { card, DiagramError, resetIds } from "./cards";
import { inline } from "./markdown";
import {
  INTERACTIVE_CSS, LADDER_JS, cardDefs, interactiveScript, ladderOrder, ladderRungs, renderLadder, renderPlay, renderQuiz,
} from "./interactive";

const LADDERS: Record<string, string[][]> = JSON.parse(
  readFileSync(join(__dirname, "__fixtures__", "ladders.json"), "utf8"));
const CODES = ["BJ", "LJ", ...["S", "H", "D", "C"].flatMap((s) =>
  ["2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A"].map((r) => s + r))];

const fields = (src: string) => Object.fromEntries(src.trim().split("\n").map((l) => {
  const m = /^([a-z]+):\s*(.*)$/.exec(l.trim())!;
  return [m[1], m[2]];
}));

const PLAY = fields(`
names: East | South | West | North
seats: E S W N
attempt: SA SQ SQ
holds: SA SQ SQ S5 | SK SK S7 | S9 S8 S3 | SJ S10 S4
plays: SQ SQ | SK SK | S8 S3 | SJ S4
winner: 2
attack: 1 3
tally: 10 10
fail: It fails.
say: Tries. | Tops. | Any. | Any. | South wins.
`);

describe("the trump ladder", () => {
  it("draws the engine's order for every suit and level (__fixtures__/ladders.json), in the build and the page", () => {
    const pageLadder = new Function(`${LADDER_JS}\nreturn gicLadder;`)() as typeof ladderOrder;
    expect(Object.keys(LADDERS)).toHaveLength(65);
    for (const [key, groups] of Object.entries(LADDERS)) {
      const [trump, rank] = key.split(" ");
      expect(ladderOrder(trump, rank), key).toEqual(groups);
      expect(pageLadder(trump, rank), key).toEqual(groups);
    }
  });

  it("draws each card face once, as the card diagrams draw it, for every figure to point at", () => {
    const defs = cardDefs();
    for (const code of CODES) expect(defs.split(`<g id="gic-${code}">${card(code, 0, 0)}</g>`), code).toHaveLength(2);
    expect(renderLadder({ trump: "C", rank: "2" }, "en", inline).match(/<use href="#gic-/g)).toHaveLength(18);
  });

  it("puts the level-A trump K below the off-suit Aces", () => {
    const rungs = ladderRungs("H", "A", "en");
    expect(rungs.map((r) => r.label)).toEqual(["Big jokers", "Little jokers", "♥A", "Other As, equal", "Hearts, K down"]);
    expect(rungs[3].cards).toEqual(["SA", "DA", "CA"]);
    expect(rungs[4].cards[0]).toBe("HK");
    expect(ladderRungs("NT", "5", "zh").map((r) => r.label)).toEqual(["大王", "小王", "所有 5，一样大"]);
  });

  it("shows its default order without the script, and its switches only with it", () => {
    resetIds();
    const html = renderLadder({ trump: "C", rank: "2" }, "en", inline);
    expect(html).toContain('class="gi-lctl" hidden');
    expect(html).toContain('data-suit="C" aria-pressed="true"');
    expect(html).toContain("<option value=\"2\" selected>");
    expect(html.match(/<li>/g)).toHaveLength(5);
    resetIds();
    expect(() => renderLadder({ trump: "X", rank: "2" }, "en", inline)).toThrow(DiagramError);
  });
});

describe("the trick player", () => {
  it("reads as the whole trick without the script: every play, every step, the result", () => {
    resetIds();
    const html = renderPlay(PLAY, "en", inline);
    // the failed throw's attempt is only drawn while stepping; the forced play stays
    expect(html).toContain('class="gi-c gi-pre" data-from="1" data-to="1"');
    expect(html.match(/<li data-step=/g)).toHaveLength(6);
    expect(html).toContain('data-total="6"');
    expect(html).toContain("<p>It fails.</p>");
    expect(html).toContain("20 kept from the attackers.");
    expect(html).toContain("Attackers 10 → 10");
    expect(html).toContain('class="gi-ctl" role="group" aria-label="Trick controls" hidden');
    for (const label of ["Replay", "Back", "Play", "Next"]) expect(html).toContain(`aria-label="${label}"`);
    expect(html).toMatch(/<svg class="gi-table"[^>]*role="img" aria-labelledby="gi1t"[^>]*><title id="gi1t">East: [^<]{10,}<\/title>/);
  });

  it("refuses a malformed trick", () => {
    expect(() => renderPlay({ ...PLAY, seats: "N N S W" }, "en", inline)).toThrow(DiagramError);
    expect(() => renderPlay({ ...PLAY, say: "a | b" }, "en", inline)).toThrow(DiagramError);
    expect(() => renderPlay({ ...PLAY, fail: "" }, "en", inline)).toThrow(DiagramError);
    expect(() => renderPlay({ ...PLAY, winner: "5" }, "en", inline)).toThrow(DiagramError);
  });
});

describe("the quiz", () => {
  const QUIZ = { ask: "Which?", names: "West", plays: "SQ SQ", hand: "SK SJ S3 S3", options: "SJ SK | S3 S3",
    answer: "2", why: "You owe the pair." };

  it("shows the options and a closed answer anyone can open", () => {
    const html = renderQuiz(QUIZ, "en", inline);
    expect(html).toContain('<li data-opt="n"><strong>A.</strong>');
    expect(html).toContain('<li data-opt="y"><strong>B.</strong>');
    expect(html).toMatch(/<details class="gi-ans"><summary>Answer<\/summary><p><strong>B\.<\/strong> You owe the pair\.<\/p><\/details>/);
  });

  it("refuses an answer that is not an option", () => {
    expect(() => renderQuiz({ ...QUIZ, answer: "3" }, "en", inline)).toThrow(DiagramError);
    expect(() => renderQuiz({ ...QUIZ, why: "" }, "en", inline)).toThrow(DiagramError);
  });
});

describe("the page script", () => {
  it("parses, stays small, and stops moving under reduced motion", () => {
    for (const lang of ["en", "zh"] as const) {
      const js = interactiveScript(lang);
      expect(() => new Function(js)).not.toThrow();
      expect(js.length + INTERACTIVE_CSS.length).toBeLessThan(30_000);
      expect(js).toContain('matchMedia("(prefers-reduced-motion: reduce)")');
      // the script writes text and elements only, never markup
      expect(js).not.toMatch(/innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(/);
    }
    expect(INTERACTIVE_CSS).toMatch(/@media \(prefers-reduced-motion: reduce\) \{\s*\.gi \*, \.gi-c \{ transition: none !important; animation: none !important; \}/);
  });
});
