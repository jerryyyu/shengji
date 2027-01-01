// The ticks of moving about, through the real App with the tables' sounds and
// Sound both on: one for each page a tap opens and for Play and Start, none for
// a page that changes by itself, and never a sound.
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

/** Every sound started, whoever asked, and every file asked for but the voice's, which a deal fetches. */
let heard: number;
let files: string[];
/** The haptics asked of the shell. */
let haptics: string[];
let sounds: boolean;
let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  FakeWS.all = [];
  [haptics, sounds, heard, files] = [[], true, 0, []];
  localStorage.clear();
  window.history.replaceState(null, "", "/");
  window.matchMedia = ((q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia;
  vi.stubGlobal("WebSocket", FakeWS);
  vi.stubGlobal("AudioContext", class {
    state = "running"; currentTime = 0; destination = {};
    resume() { return Promise.resolve(); }
    decodeAudioData() { return Promise.resolve({ duration: 0.1, sampleRate: 1000, getChannelData: () => new Float32Array(10) }); }
    createGain() { return { gain: { value: 1 }, connect() {}, disconnect() {} }; }
    createBufferSource() { return this.source(); }
    createOscillator() { return { ...this.source(), frequency: { value: 0 } }; }
    private source() { return { onended: null, connect() {}, disconnect() {}, stop() {}, start() { heard++; } }; }
  });
  vi.stubGlobal("Capacitor", { isNativePlatform: () => true, getPlatform: () => "ios", isPluginAvailable: () => false, registerPlugin: (name: string) => new Proxy({}, {
    get: (_, method: string) => () => { if (name === "Haptics") haptics.push(method); return Promise.resolve(undefined); } }) });
  vi.stubGlobal("fetch", async (url: string) => {
    if (/^\/sounds\/(?!\w+\.mp3)/.test(url)) files.push(url);
    const answers: Record<string, object> = { "/api/auth/config": { google_client_id: "cid", collection: true },
      "/api/me": { name: "Ann", email: "a@x", picture: null, display_name: null, name_shown: "Ann", features: { collection: true, ...(sounds ? { sounds } : {}) } } };
    const body = answers[url];
    return { status: body ? 200 : 404, ok: body !== undefined, json: async () => body ?? {} };
  });
  vi.resetModules();
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
  vi.useRealTimers();
  window.history.replaceState(null, "", "/");
  // whatever a test did, with every sound the app has switched on
  expect([heard, files]).toEqual([0, []]);
});

const pass = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
/** The app opened at `at`, and left until it is idle. */
async function open(at = "/") {
  window.history.replaceState(null, "", at);
  const { default: App } = await import("./App");
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
  await act(async () => { root.render(<App />); });
  act(() => { FakeWS.all.at(-1)!.onopen?.(); });
  await pass(8000);
  await vi.dynamicImportSettled();
  haptics = [];
}
const button = (text: string) => [...host.querySelectorAll<HTMLElement>("button, a")].find((b) => b.textContent?.trim() === text && !b.hasAttribute("disabled"))!;
const tap = (el: HTMLElement) => act(() => { el.click(); });
const tab = (name: string) => tap([...host.querySelectorAll<HTMLElement>(".tabbar-item")].find((b) => b.textContent === name)!);
const back = () => act(async () => { window.history.back(); await vi.advanceTimersByTimeAsync(50); });

/** The ticks since the last call: a page's, or the light one. */
const TICKS: Record<string, string> = { selectionChanged: "page", impact: "light" };
async function ticks(): Promise<string[]> {
  await pass(10);
  const all = haptics.flatMap((h) => TICKS[h] ?? []);
  haptics = [];
  return all;
}

describe("a page opened by a tap", () => {
  it("each tab gives one selection tick, and the one already open none", async () => {
    await open();
    for (const name of ["Leaderboard", "Collection", "Play"]) {
      tab(name);
      expect([name, await ticks()]).toEqual([name, ["page"]]);
      tab(name);
      expect(await ticks()).toEqual([]);
    }
  });

  it("How to play gives one, and its steps and the way back none", async () => {
    await open();
    tap(button("How to play"));
    expect(await ticks()).toEqual(["page"]);
    const next = [...host.querySelectorAll<HTMLElement>(".howto-nav button")].at(-1)!;
    tap(next);
    tap(next);
    expect(window.location.hash).toBe("#/howto/3");
    await back();
    expect(window.location.hash).toBe("#/howto/2");
    const { closeHowto } = await import("./howto/route");
    await act(async () => { closeHowto(); await vi.advanceTimersByTimeAsync(50); });
    expect(await ticks()).toEqual([]);
  });

  it("none for the page the app opens at, back by the browser or the phone's swipe, or a change nobody tapped for", async () => {
    await open("/#/leaderboard");
    const { openTab } = await import("./home/route");
    act(() => { openTab("me"); });
    await act(async () => { await Promise.resolve(); openTab("play"); });
    await back();
    expect([window.location.hash, await ticks()]).toEqual(["#/me", []]);
  });

  it("one for a tap that opens two, and none after what it waited for", async () => {
    await open();
    const { openTab, openCollectionItem } = await import("./home/route");
    const both = document.body.appendChild(document.createElement("button"));
    both.onclick = () => { openTab("leaderboard"); openCollectionItem("koi"); void Promise.resolve().then(() => { openTab("me"); }); };
    await act(async () => { both.click(); await Promise.resolve(); });
    both.remove();
    expect([window.location.hash, await ticks()]).toEqual(["#/me", ["page"]]);
  });

  it("a saved game and its replay each give one, and the way back up none", async () => {
    await open();
    const { navigate } = await import("./replay/route");
    const go = document.body.appendChild(document.createElement("button"));
    const steps = [{ page: "list" }, { page: "game", id: "g" }, { page: "replay", id: "g", round: 1 }, { page: "game", id: "g" }, { page: "list" }] as const;
    const given: number[] = [];
    for (const to of steps) {
      go.onclick = () => navigate(to);
      tap(go);
      given.push((await ticks()).length);
    }
    go.remove();
    expect(given).toEqual([1, 1, 1, 0, 0]);
  });

  it("Support and a table watched give one each", async () => {
    await open();
    const { openInfoPage } = await import("./support/route");
    const { watch } = await import("./watch/store");
    const go = document.body.appendChild(document.createElement("button"));
    for (const to of [() => openInfoPage("support"), () => watch.open("ranked")]) {
      go.onclick = to;
      tap(go);
      expect(await ticks()).toEqual(["page"]);
    }
    go.remove();
    act(() => { watch.close(); });
  });

  it("a swipe to the next tab keeps its own light tick, and gets no other", async () => {
    await open();
    const page = host.querySelector<HTMLElement>(".home-body")!;
    vi.spyOn(page, "getBoundingClientRect").mockReturnValue(new DOMRect(0, 0, 390, 700));
    const touch = (type: string, x: number) => {
      const e = new Event(type, { bubbles: true, cancelable: true });
      Object.defineProperty(e, "touches", { value: type === "touchend" ? [] : [{ clientX: x, clientY: 300 }] });
      act(() => { page.dispatchEvent(e); });
    };
    touch("touchstart", 300);
    for (const x of [250, 180, 100, 60]) touch("touchmove", x);
    touch("touchend", 60);
    expect([window.location.hash, await ticks()]).toEqual(["#/leaderboard", ["light"]]);
  });
});

it("Start gives one light tick, and nothing more for where it leads", async () => {
  await open();
  tap(button("Play offline"));
  await pass(100);
  await vi.dynamicImportSettled();
  await pass(100);
  haptics = [];
  tap(button("Start"));
  expect(await ticks()).toEqual(["light"]);
});

it("the queue's Play gives one light tick", async () => {
  await open();
  tap(host.querySelector<HTMLElement>(".q-find")!);
  expect(await ticks()).toEqual(["light"]);
});

describe("the settings", () => {
  it("Haptics off: none", async () => {
    localStorage.setItem("shengji.haptics", "0");
    await open();
    tab("Leaderboard");
    tap(button("Play"));
    expect(haptics).toEqual([]);
  });

  it.each([["the tables' sounds switched off", () => { sounds = false; }], ["Sound off", () => { localStorage.setItem("shengji.muted", "1"); }]])("with %s the ticks stay", async (_, off) => {
    off();
    await open();
    tab("Leaderboard");
    expect(await ticks()).toEqual(["page"]);
    tab("Play");
    await ticks();
    tap(host.querySelector<HTMLElement>(".q-find")!);
    expect(await ticks()).toEqual(["light"]);
  });
});
