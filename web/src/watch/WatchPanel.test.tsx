// The panel over a real finished round: everyone's hand, the tricks, the
// timeline, and what opening, closing and sharing do.
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setLanguageChoice } from "../i18n";
import fixture from "../replay/server-round-finished.fixture.json";
import WatchScreen, { load } from "./WatchScreen";
import type { WatchDoc } from "./api";

vi.mock("../companion/feature", () => ({ useCompanions: () => false }));
vi.mock("../audio", () => ({ prewarmAudio: () => {}, isMuted: () => true, setMuted: () => {},
  subscribeMuted: () => () => {}, play: () => {}, resetAnnouncer: () => {}, announceState: () => {} }));

const banker = (fixture.events.find((e) => e.e === "trump") as { banker: number }).banker;
const doc = { table: "g_1", watcher: "", mode: "ranked", live_round: null, code: null, rerun: true, waiting: false,
  round: 3, seat: banker, players: [], finished: true, last: true, events: fixture.events } as unknown as WatchDoc;
const round = load(doc)!;
const leave = vi.fn();
const writeText = vi.fn(async () => undefined);
let root: Root;
let host: HTMLDivElement;
let phone: boolean;

const draw = async (trick = 0) => {
  await act(async () => { root.render(<WatchScreen mode="ranked" ladder={{ round, trick, leave, advance: () => {} }} />); });
};
/** A people's table on the same screen, which has one seat's view as well. */
const drawTable = async () => {
  vi.stubGlobal("fetch", vi.fn(async () => Response.json(doc)));
  await act(async () => { root.render(<WatchScreen key="table" mode="ranked" />); });
  await press(button("Pause"));
};
const button = (label: string) => host.querySelector<HTMLButtonElement>(`button[aria-label="${label}"]`)!;
const press = async (el: HTMLElement) => { await act(async () => { el.click(); }); };
const counts = () => [...host.querySelectorAll(".lt-hands p > span:last-child")].map((n) => Number(n.textContent));
const slider = () => host.querySelector<HTMLInputElement>("input[type=range]")!;

beforeEach(async () => {
  phone = false;
  localStorage.clear();
  leave.mockClear();
  writeText.mockClear();
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
  Object.defineProperty(HTMLDialogElement.prototype, "showModal", { configurable: true, value: function (this: HTMLDialogElement) { this.setAttribute("open", ""); } });
  Object.defineProperty(HTMLDialogElement.prototype, "close", { configurable: true, value: function (this: HTMLDialogElement) { this.removeAttribute("open"); } });
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: phone && query.includes("max-height: 500px"), addEventListener: () => {}, removeEventListener: () => {} }));
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  await draw();
  await press(button("Pause"));
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  setLanguageChoice("system");
  vi.unstubAllGlobals();
});

describe("a bots' game", () => {
  it("has every hand from the start and one way out", async () => {
    expect(host.querySelector(".watch-hand")).toBeNull();
    expect(host.querySelectorAll(".lt-hands li")).toHaveLength(4);
    expect(button("All hands")).toBeNull();
    expect(button("Close all hands")).toBeNull();
    await press(button("Leave"));
    expect(leave).toHaveBeenCalledTimes(1);
  });

  it("shows the kitty once it is buried, and Escape closes that before it leaves", async () => {
    expect(button("Kitty")).toBeNull();
    await press(button("Next trick"));
    await press(button("Kitty"));
    expect(host.querySelectorAll(".watch-kitty-cards .card")).toHaveLength(8);
    const escape = () => act(async () => { window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" })); });
    await escape();
    expect(host.querySelector(".watch-kitty-peek")).toBeNull();
    expect(leave).not.toHaveBeenCalled();
    await escape();
    expect(leave).toHaveBeenCalledTimes(1);
  });
});

describe("all hands", () => {
  it("shows every hand and the tricks in place of one seat's view, and closes back to it", async () => {
    await drawTable();
    expect(host.querySelector(".watch-hand")).not.toBeNull();
    await press(button("All hands"));
    expect(host.querySelector(".watch-hand")).toBeNull();
    expect(host.querySelectorAll(".lt-hands li")).toHaveLength(4);
    expect(host.querySelectorAll(".lt-tricks li")).toHaveLength(round.replay.frames.filter((f) => f.kind === "play" && f.winner !== null).length);
    expect(button("Leave")).toBeNull();
    await press(button("Close all hands"));
    expect(host.querySelector(".watch-hand")).not.toBeNull();
    expect(button("Leave")).not.toBeNull();
  });

  it("keeps every player on the side of the table they sit at", async () => {
    await drawTable();
    const before = ["right", "top", "left"].map((side) => host.querySelector(`.opponent.pos-${side} .opp-name`)!.textContent);
    await press(button("All hands"));
    ["s1", "s2", "s3"].forEach((place, i) => expect(before[i]).toContain(host.querySelector(`.lt-seat.${place} bdi`)!.textContent));
  });

  it("holds the banker's hand with the kitty until the bury", async () => {
    expect(counts()[banker]).toBe(33);
    await press(host.querySelector<HTMLElement>(".lt-tricks button")!);
    expect(counts().reduce((a, b) => a + b)).toBeLessThan(100);
  });

  it("goes to a trick by its row, the buttons and the timeline, on that trick's own lead", async () => {
    const rows = [...host.querySelectorAll<HTMLElement>(".lt-tricks button")];
    await press(rows[4]);
    const fifth = slider().value;
    expect(rows[4].getAttribute("aria-current")).toBe("step");
    expect([...host.querySelectorAll(".lt-seat .lt-cards")].filter((n) => n.children.length)).toHaveLength(1);
    await press(button("Next trick"));
    expect(rows[5].getAttribute("aria-current")).toBe("step");
    await press(button("Previous trick"));
    expect(slider().value).toBe(fifth);
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(slider(), "0");
      slider().dispatchEvent(new Event("input", { bubbles: true }));
    });
    expect(counts()[banker]).toBe(33);
  });

  it("shares the replay at the trick on the table", async () => {
    await press(host.querySelectorAll<HTMLElement>(".lt-tricks button")[6]);
    const share = [...host.querySelectorAll("button")].find((b) => b.textContent === "Share")!;
    await press(share);
    expect(writeText).toHaveBeenCalledWith(`${location.origin}/ladder/games/g_1/3#t7`);
    expect(share.textContent).toBe("Copied");
  });

  it("opens a shared link on its own trick, and shares that trick again", async () => {
    act(() => root.unmount());
    root = createRoot(host);
    await draw(7);
    const current = () => host.querySelector(".lt-tricks [aria-current] .no")!.textContent;
    expect(current()).toBe("7");
    expect(host.querySelectorAll(".lt-seat .lt-card")).toHaveLength(0);
    expect(host.querySelectorAll(".lt-hands .turn")).toHaveLength(1);
    await press([...host.querySelectorAll("button")].find((b) => b.textContent === "Share")!);
    expect(writeText).toHaveBeenCalledWith(`${location.origin}/ladder/games/g_1/3#t7`);
    await press(button("Next trick"));
    expect(current()).toBe("8");
    await press(button("Previous trick"));
    expect(current()).toBe("7");
  });

  it("keeps the trick on the table when it opens between two tricks", async () => {
    await drawTable();
    for (let i = 0; i < 3; i++) await press(button("Next trick"));
    await press(button("All hands"));
    expect(host.querySelector(".lt-tricks [aria-current] .no")!.textContent).toBe("3");
  });

  it("closes on Escape before the watch does, and stays as left for the next watch", async () => {
    await drawTable();
    await press(button("All hands"));
    act(() => root.unmount());
    root = createRoot(host);
    await drawTable();
    expect(host.querySelector(".wp")).not.toBeNull();
    await act(async () => { window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" })); });
    expect(host.querySelector(".wp")).toBeNull();
    expect(host.querySelector(".watch-hand")).not.toBeNull();
  });

  it("shows a phone the hands or the tricks, one at a time", async () => {
    phone = true;
    act(() => root.unmount());
    root = createRoot(host);
    await draw();
    const [hands, tricks] = host.querySelectorAll<HTMLElement>(".wp-seg button");
    expect(hands.getAttribute("aria-selected")).toBe("true");
    expect(host.querySelector(".lt-tricks")).toBeNull();
    await press(tricks);
    expect(host.querySelector(".lt-hands")).toBeNull();
    expect(host.querySelector(".lt-tricks")).not.toBeNull();
  });
});
