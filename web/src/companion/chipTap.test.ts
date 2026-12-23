// @vitest-environment node
/// <reference types="node" />
// The Collection's chips and the switch above them are drawn small and tapped
// over 44px, by invisible extenders that reach into each other nowhere.
import { readFileSync } from "node:fs";
import { expect, it } from "vitest";

const css = readFileSync(new URL("./collection.css", import.meta.url), "utf8").replace(/\/\*[\s\S]*?\*\//g, "").replace(/@media[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}/g, "");
/** The first number `prop` is given in the rule whose selector is `sel`. */
const num = (sel: string, prop: string): number => {
  const rule = new RegExp(`(?:^|\\})\\s*${sel.replace(/[.]/g, "\\.")} \\{([^}]*)\\}`).exec(css)?.[1] ?? "";
  return Number(new RegExp(`(?:^|[;\\s])${prop}: (-?\\d+)`).exec(rule)?.[1] ?? NaN);
};
const BORDER = 1;
const chip = num(".char-move", "min-height");
/** How far past what is drawn a tap still counts, above and below. */
const chipPast = -num(".char-move::before", "inset") - BORDER;
const track = num(".char-view .segmented", "height");
const segment = track - 2 * num(".char-view .segmented", "padding") - 2 * BORDER;
const segmentPast = -num(".char-view .segmented-btn::before", "inset");

it("each is tapped over 44px", () => {
  expect(chip + 2 * chipPast).toBeGreaterThanOrEqual(44);
  expect(segment + 2 * segmentPast).toBeGreaterThanOrEqual(44);
});

it("and neither takes the other's taps, nor a colour's", () => {
  // the chips' margin holds the switch, which stands under the stage by its own
  const switchTop = num(".char-view .segmented", "margin");
  const switchFoot = switchTop + track - (track - segment) / 2 + segmentPast;
  const chipsTop = 54;
  expect(css).toContain(`margin: ${chipsTop}px 0 0; }`);
  expect(switchFoot).toBeLessThanOrEqual(chipsTop - chipPast);
  expect(chipPast).toBeLessThanOrEqual(num(".char-swatches", "margin"));
});
