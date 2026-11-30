// @vitest-environment node
/// <reference types="node" />
import { describe, expect, it } from "vitest";
import { resetIds } from "./cards";
import { inline } from "./markdown";
import { HOWTO_CASES, HOWTO_JS, HOWTO_CSS, outcomeKey, renderFollow, renderSlider, renderTimeline, renderVerdicts, trustBlock } from "./howto";
import { score } from "./scoreCalc";

describe("the how-to-play reference figures", () => {
  it("print every legal play of each follow position without the script", () => {
    resetIds();
    const html = renderFollow({ cases: "single pair odd trump tractor void" }, "en", inline);
    expect(html).toContain('class="hw-live" hidden');
    expect(html.match(/<li data-case=/g)).toHaveLength(6);
    // the hand's heart pair is the one legal answer to a heart pair
    expect(html).toMatch(/<li data-case="pair"><strong>A pair<\/strong>: Lead <span class="red">♥3<\/span><span class="red">♥3<\/span>\. Legal plays: <span class="red">♥Q<\/span><span class="red">♥Q<\/span>\.<\/li>/);
    expect(html).toContain("Any 2 cards");
    for (const c of Object.values(HOWTO_CASES.follow)) {
      expect(Object.keys(c.plays).every((k) => k.split(",").length === c.lead.length)).toBe(true);
    }
  });

  it("read the slider's outcomes from the score calculator for every score", () => {
    for (let p = 0; p <= 200; p += 5) {
      const r = score({ trickPoints: p, attackersWonLast: false, kittyPoints: 0, leadCards: 1, leadLargest: 1, variant: "site", banker: 0, levels: ["2", "2"] });
      const o = outcomeKey(p);
      expect(o.team === "a", String(p)).toBe(r.winner === "attackers");
      expect(o.n, String(p)).toBe(r.levelsGained);
    }
    const html = renderSlider({ value: "75" }, "en", inline);
    expect(html).toContain('<tr class="hw-here"><td>40–75</td><td>Defenders up 1 level <span class="hw-tag">this hand</span></td></tr>');
    expect(html).toContain('class="hw-sl" hidden');
  });

  it("show the whole hand as a table without the script, with the kitty at the end", () => {
    const html = renderTimeline({ mark: "3 4 21" }, "en", inline);
    expect(html.match(/<button type="button" class="hw-cell/g)).toHaveLength(HOWTO_CASES.walkthrough.length);
    expect(html).toContain("45 in tricks + 30 from the kitty = 75");
    expect(html).toContain("<td>Kitty, won on the last trick</td><td></td><td>+30</td><td>75</td>");
  });

  it("print each verdict, hidden only once the script runs", () => {
    const html = renderVerdicts({ cases: "S8 S8 | S8 H8", verdicts: "pair | no", why: "Identical. | Two suits." }, "en", inline);
    expect(html).toContain("<strong>Yes, a pair.</strong> Identical.");
    expect(HOWTO_CSS).toContain(".gi-js .hw-case:not(.hw-open) .hw-a { display: none; }");
  });

  it("sign the page with the author, the real date and the feedback page, and no address", () => {
    for (const lang of ["en", "zh"] as const) {
      const html = trustBlock(lang, "2026-11-29");
      expect(html).toContain('<a href="/support">');
      expect(html).toContain('<time datetime="2026-11-29">2026-11-29</time>');
      expect(html).not.toMatch(/@|mailto/);
    }
    expect(HOWTO_JS).not.toMatch(/innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(/);
  });
});
