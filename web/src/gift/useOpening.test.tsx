// The gift's one opening: what a second tap, a hidden page, a turned phone and
// closing it do to it, and that its sound goes with it.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { Mock } from "vitest";
import * as canvases from "./art/live";
import type { Live } from "./art/live";
import * as opening from "./opening";
import * as sound from "./sound";
import { useOpening } from "./useOpening";

vi.mock("./art/live", () => ({ liveIn: vi.fn() }));
vi.mock("./opening", () => ({ open: vi.fn(), standOpen: vi.fn(), layoutOf: vi.fn(() => layout) }));
vi.mock("./sound", () => ({ loadGiftSound: vi.fn(), openingHeard: vi.fn(() => hush) }));
vi.mock("./pictures", () => ({ loadDrawn: () => new Promise(() => {}) }));

let layout: string;
let still: boolean;
let live: { [K in keyof Live]: Mock<Live[K]> };
const hush = vi.fn();
const stand = vi.fn();
let root: ReturnType<typeof createRoot>;
let host: HTMLElement;
let gift: ReturnType<typeof useOpening>;

const ref: { current: HTMLElement | null } = { current: null };
function Gift() {
  gift = useOpening(ref);
  return null;
}
const press = () => act(() => { gift.press(); });
const pageIs = (state: DocumentVisibilityState) => act(() => {
  vi.spyOn(document, "visibilityState", "get").mockReturnValue(state);
  document.dispatchEvent(new Event("visibilitychange"));
});
const turn = (to: string) => act(() => { layout = to; window.dispatchEvent(new Event("resize")); });

beforeEach(() => {
  [layout, still] = ["upright", false];
  live = { dress: vi.fn(), run: vi.fn(), stand: vi.fn(), again: vi.fn(), leave: vi.fn() };
  vi.stubGlobal("matchMedia", () => ({ matches: still, addEventListener: () => {}, removeEventListener: () => {} }));
  vi.mocked(canvases.liveIn).mockReturnValue(live);
  vi.mocked(opening.open).mockReturnValue(stand);
  host = document.body.appendChild(document.createElement("div"));
  ref.current = host;
  root = createRoot(document.createElement("div"));
  act(() => root.render(<Gift />));
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.clearAllMocks();
});

it("a tap opens it with its sound, a second stands it open, quiet, and a third does nothing", () => {
  press();
  expect([gift.phase, vi.mocked(sound.openingHeard).mock.calls]).toEqual(["opening", [[false]]]);
  press();
  expect([gift.phase, stand.mock.calls.length, hush.mock.calls.length]).toEqual(["open", 1, 1]);
  press();
  expect(opening.open).toHaveBeenCalledTimes(1);
});

it("played to its end, it is open and its sound is let ring out", () => {
  press();
  act(() => { vi.mocked(opening.open).mock.calls[0][2](); });
  expect([gift.phase, stand.mock.calls.length, hush.mock.calls.length]).toEqual(["open", 0, 0]);
});

it("a page hidden on the way finds it open on return; one hidden before finds it closed; both are drawn again", () => {
  pageIs("hidden");
  pageIs("visible");
  expect([gift.phase, live.again.mock.calls.length]).toEqual(["closed", 1]);
  press();
  pageIs("hidden");
  expect([gift.phase, stand.mock.calls.length, hush.mock.calls.length]).toEqual(["open", 1, 1]);
  pageIs("visible");
  expect(live.again).toHaveBeenCalledTimes(2);
});

it("a phone turned on the way, or after, has it open as it is laid out there; a page that only grew is let be", () => {
  turn("sideways");
  expect(opening.standOpen).not.toHaveBeenCalled();
  press();
  turn("sideways");
  expect(gift.phase).toBe("opening");
  turn("upright");
  expect([gift.phase, vi.mocked(opening.standOpen).mock.calls.length]).toEqual(["open", 1]);
  turn("sideways");
  expect(vi.mocked(opening.standOpen).mock.calls).toEqual([[host, true], [host, true]]);
});

it("one that faded open is turned without the closer view it never came to", () => {
  still = true;
  press();
  act(() => { vi.mocked(opening.open).mock.calls[0][2](); });
  turn("sideways");
  expect(vi.mocked(opening.standOpen).mock.calls).toEqual([[host, false]]);
});

it("closed on the way, it stops, is quiet and gives back its canvases", () => {
  press();
  act(() => root.unmount());
  expect([stand, hush, live.leave].map((f) => f.mock.calls.length)).toEqual([1, 1, 1]);
  pageIs("visible");
  expect(live.again).not.toHaveBeenCalled();
  root = createRoot(document.createElement("div"));
});

it("Reduce Motion, or a phone with no canvas to give, has it fade", () => {
  still = true;
  press();
  expect(vi.mocked(opening.open).mock.calls[0][1]).toEqual({ live, still: true });
  expect(sound.openingHeard).toHaveBeenLastCalledWith(true);
  act(() => root.unmount());
  still = false;
  vi.mocked(canvases.liveIn).mockReturnValue(null);
  root = createRoot(document.createElement("div"));
  act(() => root.render(<Gift />));
  press();
  expect(vi.mocked(opening.open).mock.calls[1][1]).toEqual({ live: null, still: true });
  expect(sound.openingHeard).toHaveBeenLastCalledWith(true);
});
