// @vitest-environment node
import { describe, expect, it } from "vitest";
import { DiagramError, type Lang } from "./cards";
import { inline, render } from "./markdown";
import { STEPS_CSS, numberSteps, outcome, renderFullHand, renderStep, scoreRows, stepsContents, stepsScript, trustBlock } from "./howto";
import { score } from "./scoreCalc";

const LANGS: readonly Lang[] = ["en", "zh", "hant"];
const TRICK = { scene: "trick", alt: "A trick", say: "a | b | c | d", ask: "Tap", best: "Best.", ok: "Fine.", no: "Refused." };

describe("a step of How to play", () => {
  it("prints every sentence and every answer without the script", () => {
    const html = renderStep(TRICK, "en", inline);
    expect(html.match(/<li class="hp-(?:now|later)">/g)).toHaveLength(4);
    const answers = [...html.matchAll(/<li data-keys="([^"]+)" data-tell="(\w+)"[^>]*><b>(.*?)<\/b>: <span>(.*?)<\/span><\/li>/g)];
    expect(answers.map((m) => [m[1], m[2], m[4]])).toEqual([
      ["S6", "best", "Best."], ["S7", "ok", "Fine."], ["S9", "ok", "Fine."], ["SJ", "ok", "Fine."], ["D9|H3", "no", "Refused."]]);
    expect(html).toContain('data-ring="L" data-sum="10" data-to="to the other team"');
  });

  it("answers every pair of cards the reader can pick", () => {
    const html = renderStep({ scene: "pair", alt: "A pair", say: "a | b | c | d", ask: "Tap", best: "b", ok: "o", no: "n" }, "en", inline);
    const cards = [...html.matchAll(/class="hp-card" data-key="([^"]+)"/g)].map((m) => m[1]);
    const keys = new Set([...html.matchAll(/data-keys="([^"]+)"/g)].flatMap((m) => m[1].split("|")));
    for (let i = 0; i < cards.length; i++) for (let j = i + 1; j < cards.length; j++) {
      expect(keys.has([cards[i], cards[j]].sort().join(" ")), `${cards[i]} ${cards[j]}`).toBe(true);
    }
    expect(html).toContain("<b>Any other two cards</b>");
  });

  it("names every button in the page's language", () => {
    for (const lang of LANGS) {
      const html = renderStep(TRICK, lang, inline);
      for (const [button] of html.matchAll(/<button[^>]*>/g)) expect(button).toMatch(/aria-label="[^"]+"/);
      if (lang !== "en") for (const [, label] of html.matchAll(/<button[^>]*aria-label="([^"]+)"/g)) expect(label).not.toMatch(/[a-z]{2}/i);
    }
  });

  it("refuses a scene it doesn't know, too few sentences, or a question with no words", () => {
    expect(() => renderStep({ ...TRICK, scene: "moon" }, "en", inline)).toThrow(DiagramError);
    expect(() => renderStep({ ...TRICK, say: "a | b" }, "en", inline)).toThrow(DiagramError);
    expect(() => renderStep({ ...TRICK, ask: "" }, "en", inline)).toThrow(DiagramError);
    expect(() => renderStep({ ...TRICK, no: "" }, "en", inline)).toThrow(DiagramError);
  });

  it("scores as the score calculator does, for every total", () => {
    for (let p = 0; p <= 200; p += 5) {
      const r = score({ trickPoints: p, attackersWonLast: false, kittyPoints: 0, leadCards: 1, leadLargest: 1, variant: "site", banker: 0, levels: ["2", "2"] });
      for (const [lang, attackers, defenders] of [["en", "The attackers win", "The defenders win"], ["zh", "闲家上台", "庄家方赢"], ["hant", "閒家上台", "莊家方贏"]] as const) {
        const said = outcome(p, lang);
        expect(said.startsWith(r.winner === "attackers" ? attackers : defenders), `${lang} ${p}`).toBe(true);
        expect(Number(/(?:up|升) (\d)/.exec(said)?.[1] ?? 0), `${lang} ${p}`).toBe(r.levelsGained);
      }
    }
    expect(scoreRows("en").map(([range]) => range)).toEqual(["0", "5 to 35", "40 to 75", "80 to 115", "120 to 155", "160 to 195", "200"]);
  });

  it("shows the whole hand as a table, with the kitty at the end", () => {
    const html = renderFullHand("en");
    expect(html.match(/<tr>/g)).toHaveLength(1 + 21 + 1);
    expect(html).toContain("<td>The kitty, won on the last trick</td><td>You (your team)</td><td>+30</td><td>75</td>");
  });

  it("numbers the steps, and lists what is for later under its own heading", () => {
    const { html, headings } = render("## A trick {#lead-follow-win-the-trick}\n\nx\n\n## For later {#more}\n\nx\n\n### Tractors {#tractors}\n\nx\n", "en");
    const contents = stepsContents(headings);
    expect(contents).toEqual([["lead-follow-win-the-trick", '<span class="hp-no">01</span>A trick'], ["", "For later"], ["tractors", "Tractors"]]);
    expect(numberSteps(html, contents, "en")).toContain('<h2 id="lead-follow-win-the-trick"><span class="hp-no">01</span>A trick <span class="hp-zh" lang="zh-Hans">一轮牌</span></h2>');
    expect(numberSteps(html, contents, "zh")).toContain('<span class="hp-no">01</span>A trick</h2>');
  });

  it("writes no markup from the script, and moves only without Reduce Motion", () => {
    for (const lang of LANGS) {
      const js = stepsScript(lang);
      expect(() => new Function(js)).not.toThrow();
      expect(js).not.toMatch(/innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(|fetch\(|https?:\/\/(?!www\.w3\.org)/);
    }
    const always = STEPS_CSS.replace(/@media \(prefers-reduced-motion: no-preference\) \{[\s\S]*?\n {2}\}/, "");
    expect(always).not.toMatch(/transition|animation:/);
  });

  it("signs the page with the author, the real date and the feedback page, and no address", () => {
    for (const lang of LANGS) {
      const html = trustBlock(lang, "2026-11-29");
      expect(html).toContain('<a href="/support">');
      expect(html).toContain('<time datetime="2026-11-29">2026-11-29</time>');
      expect(html).not.toMatch(/@|mailto/);
    }
  });
});
