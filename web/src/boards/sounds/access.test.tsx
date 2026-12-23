// Whose taps are heard: the server's last sure answer, which the app's bundled
// page, a second origin with no server, reads from the native store.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { forEveryone, featuresOf } from "../../features";

const KEY = "shengji.boardSounds";
/** The native store, and how its next read answers. */
let native: Map<string, string>;
let answer: () => Promise<unknown>;
const stored = () => Promise.resolve({ value: native.get(KEY) ?? null });

beforeEach(() => {
  localStorage.clear();
  native = new Map();
  answer = stored;
  const store = { get: () => answer(), set: ({ key, value }: { key: string; value: string }) => { native.set(key, value); return Promise.resolve(); } };
  vi.stubGlobal("Capacitor", { isNativePlatform: () => true, isPluginAvailable: (n: string) => n === "Preferences", registerPlugin: () => store });
});
afterEach(() => { vi.unstubAllGlobals(); vi.doUnmock("../../auth"); });

/** A page as main.tsx opens it on `protocol`'s origin, which kept `local`; `on` says whether its boards are heard. */
async function page(state: object, { protocol = "https:", local = null as string | null, settle = false } = {}) {
  localStorage.clear();
  if (local) localStorage.setItem(KEY, local);
  vi.resetModules();
  vi.stubGlobal("location", { protocol });
  vi.doMock("../../auth", () => ({ useAuth: () => state }));
  const { useBoardSounds, loadBoardSounds } = await import("./access");
  const { soundHost } = await import("./host");
  const read = loadBoardSounds();
  if (settle) await read;
  const Probe = () => { useBoardSounds(); return null; };
  const root = createRoot(document.createElement("div"));
  await act(async () => { root.render(<Probe />); });
  return { on: () => soundHost() !== null, close: () => act(() => root.unmount()) };
}
async function heard(...of: Parameters<typeof page>): Promise<boolean> {
  const p = await page(...of);
  p.close();
  return p.on();
}
const signedIn = (sounds: boolean) => ({ status: "in", user: { features: { boards: true, ...(sounds ? { sounds } : {}) } } });
const OUT = { status: "out", user: null };
const UNREAD = { ...OUT, accountUnread: true };
const BUNDLED = { protocol: "capacitor:" };
const offline = { status: "off", user: null };

it("is on for an account it names or for everyone, and off without a word", async () => {
  expect(await heard(signedIn(true))).toBe(true);
  expect(await heard({ ...OUT, sounds: true })).toBe(true);
  expect(await heard(signedIn(false))).toBe(false);
  expect(await heard(OUT)).toBe(false);
  expect(await heard({ ...UNREAD, sounds: true })).toBe(true);
});

describe("the bundled page", () => {
  it.each([[true, null], [true, "on"], [false, null], [false, "on"]])("follows a sure answer of %s, whatever the hosted page had kept (%s)", async (sounds, local) => {
    native.set(KEY, sounds ? "off" : "on");
    await heard(signedIn(sounds), { local });
    for (const stale of [null, "on"]) expect(await heard(offline, { ...BUNDLED, local: stale })).toBe(sounds);
  });

  it.each([["on", null, true], ["off", "on", false], ["on", "on", true], [null, null, true]])("is silent until the native read lands, however late, then as it says (%j over a kept %j)", async (value, local, on) => {
    if (value) native.set(KEY, value);
    let land = () => {};
    answer = () => new Promise((r) => { land = () => { r({ value }); }; });
    const p = await page(offline, { ...BUNDLED, local });
    expect(p.on()).toBe(false);
    await act(async () => { land(); });
    expect(p.on()).toBe(on);
    p.close();
  });

  it("follows a sure off even where the hosted page could not read what was kept, and has nothing of its own", async () => {
    native.set(KEY, "on");
    answer = () => Promise.reject(new Error("no answer"));
    const p = await page(signedIn(false), { settle: true });
    p.close();
    answer = stored;
    expect(await heard(offline, BUNDLED)).toBe(false);
  });

  it.each([["is rejected", () => Promise.reject(new Error("bridge unavailable"))], ["answers nothing that can be read", () => Promise.resolve(undefined)]])("is silent when the native read %s, over an off, over an on it kept itself, and with nothing kept", async (_, bad) => {
    for (const [sounds, local] of [[false, null], [false, "on"], [true, null]] as const) {
      answer = stored;
      await heard(signedIn(sounds));
      answer = bad;
      expect(await heard(offline, { ...BUNDLED, local, settle: true })).toBe(false);
      // the next read that lands is followed
      answer = stored;
      expect(await heard(offline, { ...BUNDLED, local, settle: true })).toBe(sounds);
    }
    native.clear();
    answer = bad;
    expect(await heard(offline, { ...BUNDLED, settle: true })).toBe(false);
    answer = stored;
    expect(await heard(offline, { ...BUNDLED, settle: true })).toBe(true);
  });

  it("is silent where there is no native store to ask", async () => {
    vi.stubGlobal("Capacitor", { isNativePlatform: () => true, isPluginAvailable: () => false });
    expect(await heard(offline, { ...BUNDLED, settle: true })).toBe(false);
  });

  it("is on where no answer was ever given: the app, new or updated, that was never online", async () => {
    expect(await heard(offline, BUNDLED)).toBe(true);
    // and it is not taken for an answer the hosted page may go by
    expect([await heard(UNREAD), native.size]).toEqual([false, 0]);
  });
});

describe("an answer that is not sure", () => {
  it.each([["the account's read failed", UNREAD], ["nothing could be asked", { status: "error", user: null }], ["not asked yet", { status: "loading", user: null }]])("%s: the last sure one stands, on either page", async (_, state) => {
    for (const sounds of [true, false]) {
      await heard(signedIn(sounds));
      expect(await heard(state, { local: sounds ? "on" : "off" })).toBe(sounds);
      expect(await heard(offline, BUNDLED)).toBe(sounds);
    }
  });

  it("a sign-out is one that is", async () => {
    await heard(signedIn(true));
    expect(await heard(OUT, { local: "on" })).toBe(false);
    expect(await heard(offline, BUNDLED)).toBe(false);
  });
});

it.each([["was on", "on"], ["was never given", null]])("with no connection, where the last answer %s, a page and a toy play from the bundle's own files", async (_, given) => {
  if (given) native.set(KEY, given);
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const asked: string[] = [];
  const started: string[] = [];
  vi.stubGlobal("fetch", async (url: string) => {
    asked.push(url);
    if (!url.startsWith("/sounds/")) throw new TypeError("offline");
    // the app serves a bundled sound with no status
    return { ok: false, status: 0, url: `capacitor://localhost${url}`, arrayBuffer: async () => url };
  });
  const param = { value: 1, setValueAtTime() {}, linearRampToValueAtTime() {}, setTargetAtTime() {}, cancelScheduledValues() {} };
  vi.stubGlobal("AudioContext", class {
    state = "running"; currentTime = 0; destination = {};
    resume() { return Promise.resolve(); }
    decodeAudioData(from: string) { return Promise.resolve({ from, sampleRate: 1000, getChannelData: () => new Float32Array(10) }); }
    createGain() { return { gain: param, context: this, connect() {}, disconnect() {} }; }
    createBufferSource() {
      const node = { buffer: { from: "" }, onended: null, connect() {}, disconnect() {}, stop() {}, start() { started.push(node.buffer.from.replace(/\?.*/, "")); } };
      return node;
    }
  });
  try {
    const p = await page(offline, BUNDLED);
    window.dispatchEvent(new Event("click"));
    await act(async () => { await vi.advanceTimersByTimeAsync(8000); });
    await vi.dynamicImportSettled();
    const { pageOpened } = await import("../../pageSound");
    const { loadSounds, playSound } = await import("./player");
    await loadSounds("koi");
    const button = document.body.appendChild(document.createElement("button"));
    button.onclick = () => { pageOpened(); playSound("koi", "R/lap"); };
    button.click();
    button.remove();
    p.close();
    expect(started).toEqual(["/sounds/boards/app.m4a", "/sounds/boards/koi.m4a"]);
    expect(asked.every((url) => url.startsWith("/sounds/boards/"))).toBe(true);
  } finally { vi.useRealTimers(); }
});

it("is read from what the server sends, and only from a plain yes", () => {
  expect(forEveryone({ sounds: true, boards: true, classic: "yes", other: true })).toEqual({ sounds: true, boards: true });
  expect(featuresOf({ sounds: true })).toEqual({ features: { sounds: true } });
});
