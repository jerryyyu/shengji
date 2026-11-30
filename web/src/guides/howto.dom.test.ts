// @vitest-environment jsdom
// The follow checker's script in a DOM: the lead shown always has a text
// alternative, and a winning answer is called beating the lead, not the trick.
import { afterEach, describe, expect, it } from "vitest";
import { resetIds } from "./cards";
import { inline } from "./markdown";
import { renderFollow } from "./howto";
import { interactiveScript } from "./interactive";

function mount(lang: "en" | "zh"): HTMLElement {
  resetIds();
  window.matchMedia = ((q: string) => ({ matches: false, media: q })) as unknown as typeof window.matchMedia;
  // test-only fixture: the page's own static markup
  document.body.innerHTML = renderFollow({ cases: "single pair odd trump tractor void" }, lang, inline);
  new Function(interactiveScript(lang))();
  return document.querySelector("[data-gi-follow]") as HTMLElement;
}

afterEach(() => { document.body.innerHTML = ""; });

describe("the follow checker", () => {
  it("names the lead in text and keeps it current when the lead changes", () => {
    const fig = mount("en");
    const said = () => fig.querySelector(".hw-lead .hw-sr")!.textContent;
    const shown = () => fig.querySelector(".hw-lead .hw-leadtext")!.textContent;
    expect(said()).toBe("8 of spades");
    expect(shown()).toBe("♠8");
    (fig.querySelector('.hw-chips button[data-case="pair"]') as HTMLButtonElement).click();
    expect(said()).toBe("3 of hearts, 3 of hearts");
    expect(shown()).toBe("♥3♥3");
    expect(fig.querySelector('.hw-chips button[data-case="pair"]')!.getAttribute("aria-pressed")).toBe("true");
  });

  it("says a higher card beats the lead, not that it wins the trick", () => {
    for (const [lang, text] of [["en", "Legal, and it beats the lead."], ["zh", "可以，而且能管上首家。"]] as const) {
      const fig = mount(lang);
      (fig.querySelectorAll(".hw-card")[1] as HTMLButtonElement).click(); // ♠9 against ♠8
      expect(fig.querySelector(".hw-status")!.textContent).toBe(text);
    }
  });
});
