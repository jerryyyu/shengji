// The sound of moving about, through the real App: one for each page a tap
// opens and for Play and Start, and none for a page that changes by itself.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// the whole app is imported afresh by each of these
vi.setConfig({ testTimeout: 30_000 });

class FakeWS {
  static OPEN = 1;
  static all: FakeWS[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((ev: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  onerror: (() => void) | null = null;
  readyState = 1;
  constructor() { FakeWS.all.push(this); }
  send() {}
  close() { this.readyState = 3; this.onclose?.(); }
}

const player = { playSound: vi.fn(), loadSounds: vi.fn(() => Promise.resolve(null)), hushSounds: vi.fn() };
const played = () => player.playSound.mock.calls.map(([set, when]) => `${set}/${when}`);
/** The haptics asked of the shell. */
let haptics: string[];
let sounds: boolean;
let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  FakeWS.all = [];
  [haptics, sounds] = [[], true];
  localStorage.clear();
  window.history.replaceState(null, "", "/");
  window.matchMedia = ((q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia;
  vi.stubGlobal("WebSocket", FakeWS);
  vi.stubGlobal("AudioContext", class { state = "running"; resume() { return Promise.resolve(); } });
  vi.stubGlobal("Capacitor", { isNativePlatform: () => true, getPlatform: () => "ios", isPluginAvailable: () => false, registerPlugin: (name: string) => new Proxy({}, {
    get: (_, method: string) => () => { if (name === "Haptics") haptics.push(method); return Promise.resolve(undefined); } }) });
  vi.stubGlobal("fetch", async (url: string) => {
    const answers: Record<string, object> = { "/api/auth/config": { google_client_id: "cid", collection: true },
      "/api/me": { name: "Ann", email: "a@x", picture: null, display_name: null, name_shown: "Ann", features: { collection: true, ...(sounds ? { sounds } : {}) } } };
    const body = answers[url];
    return { status: body ? 200 : 404, ok: body !== undefined, json: async () => body ?? {} };
  });
  vi.resetModules();
  vi.doMock("./boards/sounds/player", () => player);
  vi.clearAllMocks();
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.doUnmock("./boards/sounds/player");
  vi.unstubAllGlobals();
  vi.useRealTimers();
  window.history.replaceState(null, "", "/");
});

const pass = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
/** The app opened at `at`, its sounds loaded unless `early`. */
async function open(at = "/", early = false) {
  window.history.replaceState(null, "", at);
  const { default: App } = await import("./App");
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
  await act(async () => { root.render(<App />); });
  act(() => { FakeWS.all.at(-1)!.onopen?.(); });
  await pass(50);
  if (!early) { await pass(8000); await vi.dynamicImportSettled(); }
}
const button = (text: string) => [...host.querySelectorAll<HTMLElement>("button, a")].find((b) => b.textContent?.trim() === text && !b.hasAttribute("disabled"))!;
const tap = (el: HTMLElement) => act(() => { el.click(); });
const tab = (name: string) => tap([...host.querySelectorAll<HTMLElement>(".tabbar-item")].find((b) => b.textContent === name)!);
const back = () => act(async () => { window.history.back(); await vi.advanceTimersByTimeAsync(50); });

describe("a page opened by a tap", () => {
  it("each tab has one sound and a selection tick, and the one already open has none", async () => {
    await open();
    expect(played()).toEqual([]);
    for (const [n, name] of ["Leaderboard", "Collection", "Play"].entries()) {
      tab(name);
      expect(played()).toHaveLength(n + 1);
      tab(name);
      expect(played()).toHaveLength(n + 1);
    }
    await pass(10);
    expect(new Set(played())).toEqual(new Set(["app/page"]));
    expect(haptics.filter((h) => h === "selectionChanged")).toHaveLength(3);
    expect(haptics).not.toContain("impact");
  });

  it("How to play has one, and its steps and the way back none", async () => {
    await open();
    tap(button("How to play"));
    expect(played()).toEqual(["app/page"]);
    const next = [...host.querySelectorAll<HTMLElement>(".howto-nav button")].at(-1)!;
    tap(next);
    tap(next);
    expect(window.location.hash).toBe("#/howto/3");
    await back();
    expect(window.location.hash).toBe("#/howto/2");
    const { closeHowto } = await import("./howto/route");
    await act(async () => { closeHowto(); await vi.advanceTimersByTimeAsync(50); });
    expect(played()).toEqual(["app/page"]);
  });

  it("none for the page the app opens at, back by the browser or the phone's swipe, or a change nobody tapped for", async () => {
    await open("/#/leaderboard");
    const { openTab } = await import("./home/route");
    act(() => { openTab("me"); });
    await act(async () => { await Promise.resolve(); openTab("play"); });
    await back();
    await pass(10);
    expect(window.location.hash).toBe("#/me");
    expect([played(), haptics.filter((h) => h === "selectionChanged")]).toEqual([[], []]);
  });

  it("one for a tap that opens two, and none after what it waited for", async () => {
    await open();
    const { openTab, openCollectionItem } = await import("./home/route");
    const both = document.body.appendChild(document.createElement("button"));
    both.onclick = () => { openTab("leaderboard"); openCollectionItem("koi"); void Promise.resolve().then(() => { openTab("me"); }); };
    await act(async () => { both.click(); await Promise.resolve(); });
    both.remove();
    expect([window.location.hash, played()]).toEqual(["#/me", ["app/page"]]);
  });

  it("a saved game and its replay each have one, and the way back up none", async () => {
    await open();
    const { navigate } = await import("./replay/route");
    const go = document.body.appendChild(document.createElement("button"));
    const steps = [{ page: "list" }, { page: "game", id: "g" }, { page: "replay", id: "g", round: 1 }, { page: "game", id: "g" }, { page: "list" }] as const;
    const heard = steps.map((to) => {
      go.onclick = () => navigate(to);
      tap(go);
      return played().length;
    });
    go.remove();
    expect(heard).toEqual([1, 2, 3, 3, 3]);
  });

  it("a swipe to the next tab sounds, on the haptic it already had", async () => {
    await open();
    const { hapticGiven } = await import("./pageSound");
    const { openTab } = await import("./home/route");
    const page = document.body.appendChild(document.createElement("div"));
    page.addEventListener("touchend", () => { hapticGiven(); openTab("leaderboard"); });
    act(() => { page.dispatchEvent(new Event("touchend", { bubbles: true })); });
    page.remove();
    await pass(10);
    expect([played(), haptics.filter((h) => h === "selectionChanged")]).toEqual([["app/page"], []]);
  });
});

it("Play has its own, louder one, and nothing more for where it leads", async () => {
  await open();
  tap(button("Play offline"));
  await pass(100);
  await vi.dynamicImportSettled();
  await pass(100);
  vi.mocked(player.playSound).mockClear();
  haptics = [];
  tap(button("Start"));
  expect(played()).toEqual(["app/start"]);
  await pass(10);
  expect(haptics).toEqual(["impact"]);
  await pass(3000);
  expect([played(), haptics.filter((h) => h === "selectionChanged")]).toEqual([["app/start"], []]);
});

it("the queue's Play has it too", async () => {
  await open();
  haptics = [];
  tap(host.querySelector<HTMLElement>(".q-find")!);
  expect(played()).toEqual(["app/start"]);
  await pass(10);
  expect(haptics).toEqual(["impact"]);
});

describe("the switch and the settings", () => {
  it("off: no file, no sound and no haptic", async () => {
    sounds = false;
    await open();
    tab("Leaderboard");
    tap(button("Leaderboard"));
    await pass(10);
    expect([player.loadSounds.mock.calls, played(), haptics.filter((h) => h === "selectionChanged")]).toEqual([[], [], []]);
  });

  it("the file is fetched once the page is idle, and not with Sound off, where the haptic still ticks", async () => {
    await open("/", true);
    expect(player.loadSounds).not.toHaveBeenCalled();
    await pass(8000);
    expect(player.loadSounds.mock.calls).toEqual([["app"]]);

    act(() => root.unmount());
    host.remove();
    vi.clearAllMocks();
    vi.resetModules();
    localStorage.setItem("shengji.muted", "1");
    window.history.replaceState(null, "", "/");
    await open();
    tab("Leaderboard");
    await pass(10);
    expect([player.loadSounds.mock.calls, played(), haptics.filter((h) => h === "selectionChanged")]).toEqual([[], [], ["selectionChanged"]]);
  });

  it("with Haptics off there is only the sound", async () => {
    localStorage.setItem("shengji.haptics", "0");
    await open();
    tab("Leaderboard");
    await pass(10);
    expect([played(), haptics]).toEqual([["app/page"], []]);
  });
});
