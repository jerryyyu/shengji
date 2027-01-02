// A play the server is sure to take shows on the felt before its answer.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeAll, beforeEach, describe, expect, it, onTestFinished, vi } from "vitest";
import type { GameState } from "../protocol";
import { state } from "./tablePhone.testutil";

vi.mock("../native", () => ({ haptic: () => {}, isNative: () => false }));
const sent: unknown[] = [];
const link = vi.hoisted(() => ({
  status: "open",
  statusListeners: new Set<(s: string) => void>(),
  listeners: new Set<(m: unknown) => void>(),
}));
vi.mock("../ws", () => ({
  conn: {
    get status() { return link.status; },
    generation: 1,
    send: (m: unknown) => { sent.push(m); return true; },
    subscribe: (fn: (m: unknown) => void) => { link.listeners.add(fn); return () => link.listeners.delete(fn); },
    subscribeStatus: (fn: (s: string) => void) => { link.statusListeners.add(fn); fn(link.status); return () => link.statusListeners.delete(fn); },
    chatHistory: () => [],
  },
}));
const serverSays = (m: unknown) => act(() => { for (const fn of link.listeners) fn(m); });

const { default: Table } = await import("./Table");
const { SENDING_AFTER_MS } = await import("./pendingPlay");
const { telemetry } = await import("../telemetry");

// audio.ts unlocks an AudioContext on the first click; jsdom has none
beforeAll(() => {
  class SilentAudioContext { state = "running"; currentTime = 0; async resume() {} }
  (window as unknown as { AudioContext: unknown }).AudioContext = SilentAudioContext;
});

let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
beforeEach(() => {
  link.status = "open";
  telemetry.flush();
  sent.length = 0;
  localStorage.setItem("shengji.coach", "off");
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  localStorage.removeItem("shengji.coach");
});
const render = (s: GameState) => act(() => root.render(<Table state={s} />));

describe("a play the server is sure to take is drawn at once", () => {
  const pairLed = (over: Partial<GameState> = {}) => state({
    turn: 0, trump: { suit: "S", rank: "7" } as GameState["trump"],
    trick: { leader: 1, plays: [{ seat: 1, cards: ["DQ", "DQ"] }] },
    hand: [{ id: 1, code: "D9" }, { id: 2, code: "D9" }, { id: 3, code: "DJ" }, { id: 4, code: "S3" }], ...over,
  });
  const slot = (id: number) => host.querySelector<HTMLButtonElement>(`.hand-slot[data-id="${id}"] .card`)!;
  const primary = () => host.querySelector<HTMLButtonElement>(".action-bar .btn.primary")!;
  const handIds = () => [...host.querySelectorAll<HTMLElement>(".hand-slot")].map((s) => Number(s.dataset.id));
  const mine = () => host.querySelector<HTMLElement>('.trick-play[data-seat="0"]');
  const setStatus = (s: string) => act(() => { link.status = s; for (const fn of link.statusListeners) fn(s); });
  const follow = () => {
    render(pairLed());
    act(() => slot(1).click());
    act(() => slot(2).click());
    act(() => primary().click());
  };

  it("moves the cards before any answer, sends once, and keeps the same cards when the answer comes", () => {
    follow();
    expect(handIds()).toEqual([3, 4]);
    const drawn = mine()!;
    expect(drawn.dataset.play).toBe("0-D9,D9");
    expect(primary().querySelector(".play-text")?.textContent).not.toBe("Sending…");
    expect(primary().disabled).toBe(true);
    act(() => primary().click());
    expect(sent).toHaveLength(1);
    render(pairLed({ turn: 2, hand: pairLed().hand.slice(2), trick: { leader: 1, plays: [
      { seat: 1, cards: ["DQ", "DQ"] }, { seat: 0, cards: ["D9", "D9"] }] } }));
    expect(mine()).toBe(drawn);
    expect(handIds()).toEqual([3, 4]);
  });

  it("puts the cards back, still chosen, when the server refuses", () => {
    follow();
    serverSays({ type: "error", code: "illegal", message: "Not your turn." });
    expect(mine()).toBeNull();
    expect(handIds()).toEqual([1, 2, 3, 4]);
    expect(slot(1).classList.contains("selected")).toBe(true);
    expect(primary().disabled).toBe(false);
  });

  it("puts the cards back while the connection is down", () => {
    follow();
    setStatus("closed");
    expect(mine()).toBeNull();
    expect(handIds()).toEqual([1, 2, 3, 4]);
    expect(primary().querySelector(".play-text")?.textContent).toBe("Reconnecting…");
  });

  it("says Sending… once the answer is late", () => {
    vi.useFakeTimers();
    onTestFinished(() => { vi.useRealTimers(); });
    follow();
    act(() => { vi.advanceTimersByTime(SENDING_AFTER_MS + 1); });
    expect(primary().querySelector(".play-text")?.textContent).toBe("Sending…");
    expect(mine()).not.toBeNull();
  });
});
