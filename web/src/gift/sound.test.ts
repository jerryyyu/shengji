// What is heard of the gift's opening, held to the moves it is drawn with.
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import * as player from "../boards/sounds/player";
import { MANIFEST, soundFor } from "../boards/sounds/manifest";
import { boxAt } from "./art/box/model";
import { ribbonAt } from "./art/ribbon/model";
import { HEARD, HEARD_STILL, OPENING_MS } from "./opening";
import { loadGiftSound, openingHeard } from "./sound";

vi.mock("../boards/sounds/player", () => ({ playSound: vi.fn(), loadSounds: vi.fn(() => Promise.resolve(null)), hushSounds: vi.fn() }));

/** Each part played: which, and when it was to be heard. */
let heard: [string, number][];
let from: number;
beforeEach(() => {
  vi.useFakeTimers();
  heard = [];
  from = performance.now();
  vi.mocked(player.playSound).mockImplementation((set, when, ahead = 0) => { heard.push([`${set}/${when}`, Math.round(performance.now() + ahead - from)]); return () => {}; });
});
afterEach(() => { vi.useRealTimers(); vi.clearAllMocks(); });

it("the ribbon is heard as its tail is taken up, the air and the snow as the lid goes", () => {
  // the ribbon and the lid are first drawn elsewhere just after their moments
  const tail = (ms: number) => JSON.stringify(ribbonAt(ms).quads);
  expect(tail(HEARD.ribbon + 20)).not.toBe(tail(HEARD.ribbon));
  expect([boxAt(HEARD.air - 1).lid, boxAt(HEARD.air).lid === null]).toEqual([null, false]);
  openingHeard(false);
  vi.advanceTimersByTime(OPENING_MS);
  expect(heard).toEqual([["gift/ribbon", HEARD.ribbon], ["gift/air", HEARD.air]]);
});

it("Reduce Motion has the air alone, as the open gift fades in", () => {
  openingHeard(true);
  vi.advanceTimersByTime(OPENING_MS);
  expect(heard).toEqual([["gift/air", HEARD_STILL.air]]);
});

it("a gift stood open or closed on the way is quiet from there", () => {
  const quiet = openingHeard(false);
  vi.advanceTimersByTime(HEARD.ribbon + 100);
  quiet();
  expect(player.hushSounds).toHaveBeenCalledTimes(1);
  vi.advanceTimersByTime(OPENING_MS);
  expect(heard.map(([part]) => part)).toEqual(["gift/ribbon"]);
});

it("every part has its sound, which starts within its lead of the moment", () => {
  loadGiftSound();
  expect(player.loadSounds).toHaveBeenCalledWith("gift");
  for (const part of new Set([...Object.keys(HEARD), ...Object.keys(HEARD_STILL)])) {
    const [, sound] = soundFor(MANIFEST.gift, part)!;
    expect(Math.abs(sound.at), part).toBeLessThanOrEqual(20);
  }
});
