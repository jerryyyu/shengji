// What the game does while a widget is playing: a flourish that is over when
// it ends is let go, and a change that lasts is made once it can be.
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import koi from "./art/koi";
import market from "./art/market";
import newyear from "./art/newyear";
import winter from "./art/winter";
import { WidgetRunner } from "./runner";
import type { BoardArt, Cue, Part, SlotId } from "./types";

const idsOf = (parts: readonly Part[]): string[] => parts.flatMap((p) => [p.id, ...idsOf(p.parts ?? [])]);

/** The widget in `slot`, tapped: when each move it makes starts, in ms from the tap, and how its parts stand. */
function tapped(art: BoardArt, slot: SlotId, taps = 1) {
  const found = art.widgets.find((w) => w.slot === slot);
  if (!found) throw new Error(`no widget in ${slot}`);
  const { live: _, ...widget } = found;
  const starts: number[] = [];
  let from = Date.now();
  const els = new Map(idsOf(widget.parts).map((id) => {
    const el = document.createElement("span");
    el.animate = vi.fn(() => { starts.push(Date.now() - from); return { cancel: () => {}, playState: "finished" }; }) as unknown as typeof el.animate;
    return [id, el];
  }));
  const runner = new WidgetRunner(widget, [...els.keys()], {
    part: (id) => els.get(id) ?? null, place: () => ({ felt: [-715, -46, 844, 390], centre: [-293, 104] }), spark: () => {}, middleOf: () => [0, 0],
  });
  for (let n = 0; n < taps; n++) { vi.advanceTimersByTime(n && 20_000); from = Date.now(); starts.length = 0; runner.tap(); }
  return { runner, late: () => [...new Set(starts)].filter((ms) => ms > 0), look: () => [...els.values()].map((el) => `${el.style.transform}|${el.style.opacity}`).join() };
}

beforeEach(() => {
  vi.useFakeTimers();
  window.matchMedia = (() => ({ matches: false })) as unknown as typeof window.matchMedia;
});
afterEach(() => vi.useRealTimers());

it.each<[string, BoardArt, SlotId, Cue]>([
  ["Koi Garden's ripple", koi, "R", "trick20"], ["Koi Garden's victory lap", koi, "R", "won"],
  ["Winter Pines' shooting star", winter, "R", "trick20"], ["Night Market's jiggle", market, "R", "trick20"],
  ["New Year's firecrackers", newyear, "E", "won"],
])("%s is let go while the widget plays, and plays once it is at rest", (_, art, slot, cue) => {
  const { runner, late } = tapped(art, slot);
  vi.advanceTimersByTime(140);
  runner.cue(cue);
  vi.advanceTimersByTime(20_000);
  expect(late()).toEqual([]);
  runner.cue(cue);
  expect(late()).toEqual([20_140]);
});

it.each<[string, BoardArt, SlotId]>([["Winter Pines", winter, "E"], ["Night Market", market, "E"], ["New Year Courtyard", newyear, "R"]])(
  "%s's lights still go off for a new deal that comes as they light, and on for a win that comes as they go off", (_, art, slot) => {
    const on = tapped(art, slot);
    const off = tapped(art, slot, 2);
    vi.advanceTimersByTime(20_000);
    const [LIT, DARK] = [on.look(), off.look()];
    expect(LIT).not.toBe(DARK);

    const lighting = tapped(art, slot);
    vi.advanceTimersByTime(140);
    lighting.runner.cue("deal");
    // a flourish it has none of does not take the change's place
    lighting.runner.cue("trick20");
    const dousing = tapped(art, slot, 2);
    vi.advanceTimersByTime(140);
    dousing.runner.cue("won");
    vi.advanceTimersByTime(20_000);
    expect([lighting.look(), dousing.look()]).toEqual([DARK, LIT]);
  });
