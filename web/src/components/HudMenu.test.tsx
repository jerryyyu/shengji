import { act } from "react";
import { createRoot } from "react-dom/client";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import HudMenu from "./HudMenu";
import { isMuted, setMuted } from "../audio";
import { auth } from "../auth";
import { rounds } from "../roundTelemetry";
import { hostToken } from "../codes";

const sent: unknown[] = [];
vi.mock("../ws", () => ({ conn: { send: (m: unknown) => { sent.push(m); }, reconnect: () => {} } }));
const goOnline = vi.fn();
vi.mock("./offlineGame", () => ({ offlineGame: { startFromPlay: () => {}, goOnline: () => goOnline() } }));

beforeAll(() => {
  class SilentAudioContext { state = "running"; currentTime = 0; async resume() {} }
  (window as unknown as { AudioContext: unknown }).AudioContext = SilentAudioContext;
});
beforeEach(() => { sent.length = 0; });

function render(props: { ranked?: boolean; offline?: boolean; allowJoiners?: boolean; opener?: boolean } = {}) {
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  act(() => root.render(<HudMenu room="ABCD" {...props} />));
  return { host, unmount: () => act(() => root.unmount()) };
}
const btn = (host: HTMLElement) => host.querySelector<HTMLButtonElement>(".hud-more-btn")!;
const rows = (host: HTMLElement) => Array.from(host.querySelectorAll<HTMLElement>(".hud-menu-row"));

describe("the table's ⋯ menu", () => {
  it("shares the plain ask mid-game, whatever the seats, since a bot's seat may not be open", async () => {
    const shared: unknown[] = [];
    Object.defineProperty(navigator, "share", { configurable: true,
      value: (d: unknown) => { shared.push(d); return Promise.resolve(); } });
    const v = render({ ranked: true });
    act(() => btn(v.host).click());
    await act(async () => { rows(v.host).find((r) => r.textContent === "Invite link")!.click(); });
    Object.defineProperty(navigator, "share", { configurable: true, value: undefined });
    expect(shared).toEqual([{ title: "Sheng Ji", text: "Play Tractor with me? Code ABCD",
                              url: `${window.location.origin}/?code=ABCD&h=${hostToken()}` }]);
    v.unmount();
  });

  it("is closed until tapped, then lists the table's rows, the settings, then Leave game", () => {
    const v = render({ ranked: true, allowJoiners: true });
    expect(v.host.querySelector(".hud-menu")).toBeNull();
    expect(btn(v.host).textContent).toBe("⋯");
    expect(btn(v.host).getAttribute("aria-expanded")).toBe("false");
    act(() => btn(v.host).click());
    expect(btn(v.host).getAttribute("aria-expanded")).toBe("true");
    const menu = v.host.querySelector(".hud-menu")!;
    // the code, then every row in order: labels only
    expect(menu.querySelector(".hud-menu-code-text")!.textContent).toBe("ABCD");
    const text = rows(v.host).map((r) => r.textContent);
    expect(text).toEqual(["Invite link", "Allow joiners", "Coach", "Sound", "How to play›", "Leave game"]);
    expect(menu.firstElementChild!.classList.contains("hud-menu-code")).toBe(true);
    expect(rows(v.host).at(-1)!.classList.contains("leave")).toBe(true);
    // the kitty's count is not a menu row, and a browser has no Haptics
    expect(text.some((t) => t.includes("Kitty"))).toBe(false);
    expect(text.some((t) => t.includes("Haptics"))).toBe(false);
    v.unmount();
  });

  it("Leave game closes the menu and opens the leave sheet; Leave sends table_leave", () => {
    const v = render();
    act(() => btn(v.host).click());
    act(() => rows(v.host).find((r) => r.classList.contains("leave"))!.click());
    expect(sent).toEqual([]);
    expect(v.host.querySelector(".hud-menu")).toBeNull();
    const alert = v.host.querySelector("[role='alertdialog']")!;
    expect(alert.textContent).toContain("Leave the game?");
    expect(alert.querySelector("p")).toBeNull();   // a casual round costs nothing
    const left = vi.spyOn(rounds, "left");
    act(() => alert.querySelector<HTMLButtonElement>(".leave-sheet-leave")!.click());
    expect(sent).toEqual([{ type: "table_leave" }]);
    expect(left).toHaveBeenCalledTimes(1);     // the round's telemetry says you left it
    left.mockRestore();
    expect(v.host.querySelector("[role='alertdialog']")).toBeNull();
    v.unmount();
  });

  it("the sound row toggles and reports its state", () => {
    const v = render();
    act(() => btn(v.host).click());
    const sound = () => rows(v.host)[2] as HTMLButtonElement;
    expect(sound().textContent).toBe("Sound");
    const before = sound().getAttribute("aria-checked");
    act(() => sound().click());
    expect(sound().getAttribute("aria-checked")).not.toBe(before);
    act(() => sound().click());
    expect(sound().getAttribute("aria-checked")).toBe(before);
    v.unmount();
  });

  it("Allow joiners shows only to the table's opener, and flips the table's switch", () => {
    const other = render({ ranked: true, allowJoiners: true, opener: false });
    act(() => btn(other.host).click());
    expect(rows(other.host).map((r) => r.textContent)).not.toContain("Allow joiners");
    other.unmount();
    const opener = render({ ranked: true, allowJoiners: true, opener: true });
    act(() => btn(opener.host).click());
    const joiners = rows(opener.host).find((r) => r.textContent === "Allow joiners")!;
    expect(joiners.getAttribute("aria-checked")).toBe("true");
    act(() => joiners.click());
    expect(sent).toEqual([{ type: "table_allow_joiners", on: false }]);
    opener.unmount();
  });

  it("a table without the switch has no Allow joiners row", () => {
    const v = render();
    act(() => btn(v.host).click());
    expect(rows(v.host).map((r) => r.textContent)).toEqual(["Invite link", "Coach", "Sound", "How to play›", "Leave game"]);
    v.unmount();
  });

  it("every row is at least 44px tall", async () => {
    const { readFileSync } = await import("node:fs");
    const css = readFileSync(`${import.meta.dirname}/../index.css`, "utf8");
    const rule = css.match(/\n\.hud-menu-row \{[^}]*\}/)![0];
    expect(rule).toMatch(/min-height: 44px;/);
  });

  it("Escape closes it", () => {
    const v = render();
    act(() => btn(v.host).click());
    act(() => { document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" })); });
    expect(v.host.querySelector(".hud-menu")).toBeNull();
    v.unmount();
  });
});

describe("a signed-in player's menu", () => {
  it("is the same rows: account rows live on the Me tab", () => {
    auth.signedIn({ name: "Jerry Yu", email: "j@x", picture: null, display_name: "Cap", name_shown: "Cap" });
    const v = render();
    act(() => btn(v.host).click());
    const text = rows(v.host).map((r) => r.textContent ?? "");
    expect(text).toEqual(["Invite link", "Coach", "Sound", "How to play›", "Leave game"]);
    for (const gone of ["Edit name", "My games", "Sign out", "Cap"]) {
      expect(text.some((t) => t.includes(gone))).toBe(false);
    }
    v.unmount();
    auth.reset();
  });
});

describe("the Sound row is the one mute", () => {
  it("reads the shared mute store and flips it in one tap", () => {
    setMuted(false);
    const v = render();
    act(() => btn(v.host).click());
    const sound = () => rows(v.host).find((r) => r.classList.contains("sound-row"))!;
    expect(sound().getAttribute("aria-checked")).toBe("true");
    act(() => sound().click());
    expect(isMuted()).toBe(true);
    expect(sound().getAttribute("aria-checked")).toBe("false");
    act(() => setMuted(false));
    expect(sound().getAttribute("aria-checked")).toBe("true");
    v.unmount();
  });
});

describe("keyboard focus in the menu", () => {
  const key = (el: Element, k: string) => act(() => {
    el.dispatchEvent(new KeyboardEvent("keydown", { key: k, bubbles: true, cancelable: true }));
  });
  const focused = () => (document.activeElement as HTMLElement | null)?.textContent ?? "";

  it("opening focuses the first actionable row; arrows wrap, Home and End go to the ends", () => {
    const v = render();
    const trigger = btn(v.host);
    trigger.focus();
    act(() => trigger.click());
    expect(focused()).toBe("Invite link");
    key(document.activeElement!, "ArrowDown");
    expect(focused()).toContain("Coach");
    key(document.activeElement!, "ArrowDown");
    expect(focused()).toContain("Sound");
    key(document.activeElement!, "ArrowDown");
    expect(focused()).toContain("How to play");
    key(document.activeElement!, "ArrowDown");
    expect(focused()).toContain("Leave game");
    key(document.activeElement!, "ArrowDown");
    expect(focused()).toBe("Invite link");            // wraps
    key(document.activeElement!, "ArrowUp");
    expect(focused()).toContain("Leave game");
    key(document.activeElement!, "Home");
    expect(focused()).toBe("Invite link");
    key(document.activeElement!, "End");
    expect(focused()).toContain("Leave game");
    v.unmount();
  });

  it("Enter or Space on ⋯ opens it at the first row; Escape closes it and focus returns to ⋯", () => {
    for (const k of ["Enter", " "]) {
      const v = render();
      const trigger = btn(v.host);
      trigger.focus();
      // a button's Enter or Space is its click
      act(() => { trigger.dispatchEvent(new KeyboardEvent("keydown", { key: k, bubbles: true })); trigger.click(); });
      expect(v.host.querySelector(".hud-menu")).not.toBeNull();
      expect(focused()).toBe("Invite link");
      key(document.activeElement!, "Escape");
      expect(v.host.querySelector(".hud-menu")).toBeNull();
      expect(document.activeElement).toBe(trigger);
      v.unmount();
    }
  });

  it("ArrowDown and ArrowUp on the closed button open it at the first and last row", () => {
    const v = render();
    btn(v.host).focus();
    key(btn(v.host), "ArrowDown");
    expect(v.host.querySelector(".hud-menu")).not.toBeNull();
    expect(focused()).toBe("Invite link");
    key(document.activeElement!, "Escape");
    key(btn(v.host), "ArrowUp");
    expect(focused()).toContain("Leave game");
    v.unmount();
  });

  it("Escape closes the menu and returns focus to the More button", () => {
    const v = render();
    act(() => btn(v.host).click());
    key(document.activeElement!, "ArrowDown");
    key(document.activeElement!, "Escape");
    expect(v.host.querySelector(".hud-menu")).toBeNull();
    expect(document.activeElement).toBe(btn(v.host));
    v.unmount();
  });

  it("after a tap, focus back on the More button is marked as a finger's, which draws no ring; a key marks it back", () => {
    const v = render();
    const press = (el: HTMLElement) => act(() => { el.dispatchEvent(new Event("pointerdown", { bubbles: true })); el.click(); });
    press(btn(v.host));
    press(rows(v.host).at(-1)!);
    press(v.host.querySelector<HTMLElement>(".leave-sheet-stay")!);
    expect(document.activeElement).toBe(btn(v.host));
    expect(document.documentElement.dataset.input).toBe("pointer");
    act(() => { document.dispatchEvent(new KeyboardEvent("keydown", { key: "Tab", bubbles: true })); });
    expect(document.documentElement.dataset.input).toBeUndefined();
    v.unmount();
  });

  it("the leave sheet focuses Stay; Stay returns focus to the More button", () => {
    const v = render();
    act(() => btn(v.host).click());
    key(document.activeElement!, "End");
    act(() => (document.activeElement as HTMLButtonElement).click());
    expect(focused()).toBe("Stay");
    act(() => (document.activeElement as HTMLButtonElement).click());
    expect(v.host.querySelector("[role='alertdialog']")).toBeNull();
    expect(document.activeElement).toBe(btn(v.host));
    expect(sent).toEqual([]);
    v.unmount();
  });

  it("an outside tap still closes it", () => {
    const v = render();
    act(() => btn(v.host).click());
    act(() => { document.body.dispatchEvent(new Event("pointerdown", { bubbles: true })); });
    expect(v.host.querySelector(".hud-menu")).toBeNull();
    v.unmount();
  });
});

describe("the menu's scale-and-fade", () => {
  const reduceMotion = (on: boolean) => {
    const mm = window.matchMedia;
    window.matchMedia = ((q: string) => ({ matches: on && q.includes("reduce"), media: q })) as unknown as typeof window.matchMedia;
    return () => { window.matchMedia = mm; };
  };
  const canAnimate = () => {
    const had = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "animate");
    Object.defineProperty(HTMLElement.prototype, "animate", { configurable: true, value: () => ({}) });
    return () => {
      if (had) Object.defineProperty(HTMLElement.prototype, "animate", had);
      else Reflect.deleteProperty(HTMLElement.prototype, "animate");
    };
  };

  it("pops in, stays through its fade out, then goes", () => {
    vi.useFakeTimers();
    const restore = [reduceMotion(false), canAnimate()];
    try {
      const v = render();
      act(() => btn(v.host).click());
      expect(v.host.querySelector(".hud-menu")!.classList.contains("pop-in")).toBe(true);
      act(() => btn(v.host).click());
      const menu = v.host.querySelector(".hud-menu")!;
      expect(menu.classList.contains("pop-out")).toBe(true);
      expect(menu.getAttribute("aria-hidden")).toBe("true");
      act(() => { vi.advanceTimersByTime(199); });
      expect(v.host.querySelector(".hud-menu")).not.toBeNull();
      act(() => { vi.advanceTimersByTime(1); });
      expect(v.host.querySelector(".hud-menu")).toBeNull();
      v.unmount();
    } finally { restore.forEach((r) => r()); vi.useRealTimers(); }
  });

  it("under Reduce Motion appears and goes at once, with no animation class", () => {
    const restore = [reduceMotion(true), canAnimate()];
    try {
      const v = render();
      act(() => btn(v.host).click());
      const menu = v.host.querySelector(".hud-menu")!;
      expect(menu.classList.contains("pop-in")).toBe(false);
      expect(menu.classList.contains("pop-out")).toBe(false);
      act(() => btn(v.host).click());
      expect(v.host.querySelector(".hud-menu")).toBeNull();
      v.unmount();
    } finally { restore.forEach((r) => r()); }
  });
});

describe("a ranked game's leave sheet", () => {
  it("names the ranked game and its result", () => {
    const v = render({ ranked: true });
    act(() => btn(v.host).click());
    act(() => rows(v.host).find((r) => r.classList.contains("leave"))!.click());
    const alert = v.host.querySelector("[role='alertdialog']")!;
    expect(alert.querySelector("h2")!.textContent).toBe("Leave the game?");
    expect(alert.querySelector("p")!.textContent).toBe("This round counts as at best a draw.");
    expect(Array.from(alert.querySelectorAll("button")).map((b) => b.textContent)).toEqual(["Stay", "Leave"]);
    v.unmount();
  });

  it("Escape keeps playing and sends nothing", () => {
    const v = render({ ranked: true });
    act(() => btn(v.host).click());
    act(() => rows(v.host).find((r) => r.classList.contains("leave"))!.click());
    const alert = v.host.querySelector("[role='alertdialog']")!;
    act(() => { alert.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })); });
    expect(v.host.querySelector("[role='alertdialog']")).toBeNull();
    expect(sent).toEqual([]);
    v.unmount();
  });

  it("waits with no timer", () => {
    vi.useFakeTimers();
    const v = render({ ranked: true });
    act(() => btn(v.host).click());
    act(() => rows(v.host).find((r) => r.classList.contains("leave"))!.click());
    act(() => { vi.advanceTimersByTime(30_000); });
    expect(v.host.querySelector("[role='alertdialog']")).not.toBeNull();
    expect(sent).toEqual([]);
    v.unmount();
    vi.useRealTimers();
  });
});

describe("the offline menu", () => {
  it("Leave ends practice: a short alert, then table_leave (App's start screen takes the player home)", () => {
    goOnline.mockClear();
    const v = render({ offline: true });
    act(() => btn(v.host).click());
    act(() => rows(v.host).find((r) => r.classList.contains("leave"))!.click());
    const alert = v.host.querySelector("[role='alertdialog']")!;
    expect(alert.querySelector("h2")!.textContent).toBe("Leave the game?");
    expect(alert.querySelector("p")!.textContent).toBe("This offline game ends.");
    expect(goOnline).not.toHaveBeenCalled();
    act(() => alert.querySelector<HTMLButtonElement>(".leave-sheet-leave")!.click());
    expect(sent).toEqual([{ type: "table_leave" }]);
    expect(v.host.querySelector("[role='alertdialog']")).toBeNull();
    v.unmount();
  });

  it("Stay keeps you in the offline game", () => {
    goOnline.mockClear();
    const v = render({ offline: true });
    act(() => btn(v.host).click());
    act(() => rows(v.host).find((r) => r.classList.contains("leave"))!.click());
    act(() => v.host.querySelector<HTMLButtonElement>(".leave-sheet-stay")!.click());
    expect(sent).toEqual([]);
    expect(goOnline).not.toHaveBeenCalled();
    v.unmount();
  });

  it("has no invite link and no Play online, with the network up or coming back", () => {
    goOnline.mockClear();
    const v = render({ offline: true });
    act(() => btn(v.host).click());
    const text = () => rows(v.host).map((r) => r.textContent ?? "");
    expect(text().some((t) => t.includes("Invite link"))).toBe(false);
    expect(v.host.querySelector(".hud-menu-code")).toBeNull();
    expect(text()).not.toContain("Play online");
    act(() => { window.dispatchEvent(new Event("online")); });
    expect(text()).not.toContain("Play online");
    expect(goOnline).not.toHaveBeenCalled();
    v.unmount();
  });
});
