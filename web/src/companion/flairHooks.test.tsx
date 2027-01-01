// The felt's layer of pieces follows the screen it is on.
import { act, useRef } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useFlairLayer } from "./flairHooks";

const realMatch = window.matchMedia;
const realRatio = window.devicePixelRatio;
const ratio = (value: number) => Object.defineProperty(window, "devicePixelRatio", { value, configurable: true });
/** Every query asked about the pixel ratio, and who still listens to it. */
let asked: { query: string; listeners: Set<() => void> }[] = [];

beforeEach(() => {
  asked = [];
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(null);
  window.matchMedia = ((query: string) => {
    const listeners = new Set<() => void>();
    if (query.includes("resolution")) asked.push({ query, listeners });
    return { matches: false, media: query, addEventListener: (_: string, fn: () => void) => listeners.add(fn),
      removeEventListener: (_: string, fn: () => void) => listeners.delete(fn) };
  }) as unknown as typeof window.matchMedia;
});
afterEach(() => { vi.restoreAllMocks(); window.matchMedia = realMatch; ratio(realRatio); });

const FELT = { w: 600, h: 300 };
function Felt() {
  const back = useRef<HTMLCanvasElement>(null), front = useRef<HTMLCanvasElement>(null);
  useFlairLayer(true, back, front, FELT, false, false);
  return <><canvas ref={back} /><canvas ref={front} /></>;
}

it("redraws at each new pixel ratio while the felt keeps its size, and listens no more once it is gone", () => {
  const host = document.createElement("div");
  const root = createRoot(host);
  ratio(1);
  act(() => root.render(<Felt />));
  const widths = () => [...host.querySelectorAll("canvas")].map((c) => c.width);
  expect(widths()).toEqual([600, 600]);
  for (const [next, width] of [[2, 1200], [1.5, 900]] as const) {
    ratio(next);
    act(() => { for (const fn of asked[asked.length - 1]!.listeners) fn(); });
    expect(widths()).toEqual([width, width]);
    expect(asked[asked.length - 1]!.query).toBe(`(resolution: ${next}dppx)`);
  }
  expect(asked.filter((a) => a.listeners.size)).toHaveLength(1);
  act(() => root.unmount());
  expect(asked.filter((a) => a.listeners.size)).toHaveLength(0);
});
