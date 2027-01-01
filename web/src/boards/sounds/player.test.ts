// A board's sounds beside the voice calls, through the real audio.ts and a
// fake context whose clock is the page's.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Manifest } from "./manifest";

/** Made for the test: a toy whose sound starts 98 ms in, one at the touch, one long after; a hop and a win. */
const SOUNDS = {
  lamp: { when: ["E/on"], at: 98, gain: 0.5, from: "", peak: -8, takes: [[50, 250], [360, 250]] },
  koi: { when: ["R/lap"], at: 0, gain: 1, from: "", peak: -8, takes: [[700, 400]] },
  neon: { when: ["E/light"], at: 518, gain: 1, from: "", peak: -8, takes: [[1200, 600]] },
  hop: { when: ["prop-stool/poke"], at: 290, gain: 1, from: "", peak: -8, takes: [[1900, 100]] },
  win: { when: ["won"], at: 0, gain: 1, from: "", peak: -8, takes: [[2100, 2000]] },
};
const FILE = "/sounds/boards/koi.m4a?v=abc";
const CLIP_S = 0.4;

class Param {
  value = 1;
  events: [string, number, number][] = [];
  setValueAtTime(v: number, t: number) { this.events.push(["set", v, t]); }
  linearRampToValueAtTime(v: number, t: number) { this.events.push(["ramp", v, t]); }
  exponentialRampToValueAtTime() {}
  setTargetAtTime(v: number, t: number) { this.events.push(["toward", v, t]); }
  cancelScheduledValues() {}
}
interface Started { at: number; from: number | undefined; long: number | undefined; stopped: number | null; into: unknown }
/** Every board sound and every call started, by what each was given to play. */
let boards: Started[];
let calls: Started[];
let gains: Param[];
let fetched: string[];
let fetchOf: (url: string) => Promise<unknown>;
/** Seconds of silence the decoder puts before a board's file, over the 50 ms it has. */
let shift = 0;
let broken = false;

class Ctx {
  static last: Ctx;
  state = "suspended";
  destination = {};
  outputLatency = 0;
  onstatechange: (() => void) | null = null;
  private readonly born = performance.now();
  constructor() { Ctx.last = this; }
  get currentTime() { return (performance.now() - this.born) / 1000; }
  resume() { if (this.state === "suspended") this.become("running"); return Promise.resolve(); }
  close() { return Promise.resolve(); }
  become(state: string) { this.state = state; this.onstatechange?.(); }
  decodeAudioData(what: { url: string }) {
    if (!what.url.startsWith("/sounds/boards/")) return Promise.resolve({ duration: CLIP_S });
    const data = new Float32Array(48000);
    data.fill(0.5, Math.round((0.05 + shift) * 48000));
    return Promise.resolve({ board: true, duration: 5, sampleRate: 48000, getChannelData: () => data });
  }
  createGain() {
    if (broken) throw new Error("no");
    const gain = new Param();
    gains.push(gain);
    return { gain, context: this, connect() {}, disconnect() {} };
  }
  /** A follower's click: `stop` is told its end as it starts. */
  createOscillator() {
    const one: Started = { at: -1, from: undefined, long: 0, stopped: null, into: null };
    let over: ReturnType<typeof setTimeout>;
    const node = { frequency: new Param(), onended: null as null | (() => void), connect() {}, disconnect() {},
      start: (at: number) => { one.at = at; calls.push(one); },
      stop: (at = this.currentTime) => { one.stopped = at; clearTimeout(over); over = setTimeout(() => node.onended?.(), (at - this.currentTime) * 1000); } };
    return node;
  }
  createBufferSource() {
    let over: ReturnType<typeof setTimeout>;
    const one: Started = { at: -1, from: undefined, long: undefined, stopped: null, into: null };
    const node = {
      buffer: null as null | { board?: boolean; duration: number }, onended: null as null | (() => void),
      connect: (to: unknown) => { one.into = to; }, disconnect() {},
      start: (at = 0, from?: number, long?: number) => {
        Object.assign(one, { at: Math.max(at, this.currentTime), from, long });
        (node.buffer?.board ? boards : calls).push(one);
        over = setTimeout(() => node.onended?.(), (one.at - this.currentTime + (long ?? node.buffer?.duration ?? 0)) * 1000);
      },
      stop: (at = this.currentTime) => {
        one.stopped = at;
        clearTimeout(over);
        setTimeout(() => node.onended?.(), Math.max(0, at - this.currentTime) * 1000);
      },
    };
    return node;
  }
}

const ok = (url: string) => Promise.resolve({ ok: true, status: 200, url, arrayBuffer: () => Promise.resolve({ url }) });
const pass = (ms = 0) => vi.advanceTimersByTimeAsync(ms);
let shown: DocumentVisibilityState;

/** The page with sound unlocked, and its modules made anew. */
async function page({ unlocked = true } = {}) {
  vi.resetModules();
  vi.doMock("./manifest", async (real) => ({ ...await real<typeof import("./manifest")>(),
    MANIFEST: { koi: { v: "abc", first: 50, sounds: SOUNDS }, round: { v: "abc", first: 50, sounds: { win: SOUNDS.win } } } satisfies Manifest }));
  const audio = await import("../../audio");
  const player = await import("./player");
  (await import("./host")).setSoundHost(audio);
  if (unlocked) { window.dispatchEvent(new Event("click")); await pass(); }
  return { audio, ...player };
}
/** And with the board's file there. */
async function table() {
  const p = await page();
  await p.loadSounds("koi");
  return p;
}
const now = () => Ctx.last.currentTime;

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "setInterval", "clearInterval", "performance", "Date"] });
  [boards, calls, gains, fetched, shift, broken, shown] = [[], [], [], [], 0, false, "visible"];
  fetchOf = ok;
  localStorage.clear();
  vi.stubGlobal("AudioContext", Ctx);
  vi.stubGlobal("fetch", (url: string) => { fetched.push(url); return fetchOf(url); });
  vi.spyOn(document, "visibilityState", "get").mockImplementation(() => shown);
  window.matchMedia = (() => ({ matches: false })) as unknown as typeof window.matchMedia;
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("a tap's sound", () => {
  it("starts at the moment its act names, from its own take, and takes its takes in turn", async () => {
    const { playSound } = await table();
    const got = [];
    for (let n = 0; n < 3; n++) {
      const t = now();
      playSound("koi", "E/on");
      await pass(1000);
      got.push([Math.round((boards[n].at - t) * 1000), boards[n].from, boards[n].long]);
    }
    expect(got).toEqual([[98, 0.05, 0.25], [98, 0.36, 0.25], [98, 0.05, 0.25]]);
    playSound("koi", "R/lap");
    expect(boards[3].at).toBe(now());
  });

  it("handed over ahead of its moment starts at it, and one handed over too late is dropped", async () => {
    const { playSound } = await table();
    playSound("koi", "R/lap", 60);
    expect(boards[0].at - now()).toBeCloseTo(0.06, 3);
    await pass(1000);
    playSound("koi", "R/lap", -60);
    expect(boards).toHaveLength(1);
  });

  it("makes up for the output's delay, up to 50 ms, and for silence the decoder put in front", async () => {
    shift = 0.048;
    const { playSound } = await table();
    for (const [delay, at] of [[0.03, 0.068], [0.4, 0.048]]) {
      Ctx.last.outputLatency = delay;
      const t = now();
      playSound("koi", "E/on");
      const { at: started, from = 0 } = boards.at(-1)!;
      expect(started - t).toBeCloseTo(at, 3);
      expect(from * 1000).toBeCloseTo(boards.length === 1 ? 98 : 408, 0);
      await pass(1000);
    }
  });

  it("starts at once under Reduce Motion, where the act is a still", async () => {
    window.matchMedia = ((q: string) => ({ matches: q.includes("reduce") })) as unknown as typeof window.matchMedia;
    const { playSound } = await table();
    playSound("koi", "E/light");
    expect(boards[0].at).toBe(now());
  });

  it("is none for an act without one; a hop or a round won is only an entry in the manifest", async () => {
    const { playSound } = await table();
    for (const when of ["E/off", "R/on", "prop-lantern/poke"]) playSound("koi", when);
    playSound("classic", "E/on");
    expect([boards.length, fetched]).toEqual([0, [FILE]]);
    for (const when of ["prop-stool/poke", "won"]) { playSound("koi", when); await pass(3000); }
    expect(boards.map((b) => b.from)).toEqual([1.9, 2.1]);
  });

  it("goes when the next one comes, started or not, so fast taps never pile up", async () => {
    const { playSound } = await table();
    for (let n = 0; n < 6; n++) { playSound("koi", n % 2 ? "E/on" : "E/light"); await pass(60); }
    expect(boards).toHaveLength(6);
    // each but the last was over before it was due
    expect(boards.map((b) => b.stopped !== null && b.stopped < b.at)).toEqual([true, true, true, true, true, false]);
    playSound("koi", "R/lap");
    expect(boards[5].stopped).toBeCloseTo(now() + 0.02, 3);
  });
});

describe("a voice call", () => {
  /** When each clip of a call starts, with or without a board's sounds round it. */
  const heard = async (tapping: boolean) => {
    const { audio, playSound } = await table();
    const from = now();
    const start = calls.length;
    for (const names of [["pair", "H9"], ["tractor"]]) {
      if (tapping) playSound("koi", "won");
      audio.play(names);
      if (tapping) playSound("koi", "R/lap");
      await pass(100);
    }
    await pass(3000);
    return calls.slice(start).map((c) => [Math.round((c.at - from) * 1000), c.stopped, c.into === Ctx.last.destination]);
  };

  it("is made at the same moment, at full volume and to its end, whatever is tapped", async () => {
    const alone = await heard(false);
    expect(alone).toHaveLength(3);
    expect(await heard(true)).toEqual(alone);
    expect(boards.length).toBeGreaterThan(0);
  });

  it("ducks a board's sound from when it is asked for until it is over, and one tapped meanwhile", async () => {
    const { audio, playSound } = await table();
    playSound("koi", "won");
    const [, bus] = gains;
    audio.play(["pair"]);
    expect(bus.events.at(-1)).toEqual(["toward", 0.25, now()]);
    await pass(CLIP_S * 1000 - 10);
    playSound("koi", "R/lap");
    expect([boards.length, bus.events.length]).toEqual([2, 1]);
    await pass(100);
    const [what, to, at] = bus.events.at(-1)!;
    expect([what, to, at > now()]).toEqual(["toward", 1, true]);
  });

  it("finds a board's first sound already quiet", async () => {
    const { audio, playSound } = await table();
    audio.play(["pair"]);
    playSound("koi", "R/lap");
    expect(gains[1].value).toBe(0.25);
  });

  /** `n` followers' clicks at once. */
  const click = (audio: typeof import("../../audio"), n: number) => {
    const plays = Array.from({ length: n + 1 }, (_, seat) => ({ seat, cards: ["H3"] }));
    for (const some of [plays.slice(0, 1), plays]) {
      audio.announceState({ phase: "play", trump: { suit: "S", rank: "2" }, trick: { plays: some } } as never, some.length === 1);
    }
  };

  it("always finds a voice free: a board never takes the last, and gives its own up", async () => {
    const { audio, playSound } = await table();
    click(audio, 2);
    await pass();
    playSound("koi", "R/lap");
    expect([calls.length, boards.length]).toEqual([2, 0]);
    await pass(1000);
    for (const [n, most] of [[1, null], [2, now()], [3, now()]] as const) {
      const before = calls.length;
      playSound("koi", "won");
      click(audio, n);
      await pass();
      // one click leaves a voice free beside the board; with two the board has to go for it
      expect([n, calls.length - before, boards.at(-1)!.stopped]).toEqual([n, n, most === null ? null : now()]);
      await pass(3000);
    }
  });

  /** A minute at a table by the dice of `seed`: calls, clicks and, if `tapping`, taps on toys. */
  const evening = async (seed: number, tapping: boolean) => {
    const { audio, playSound } = await table();
    let x = seed;
    const dice = (n: number) => { x = (x * 48271) % 2147483647; return x % n; };
    const [from, first, toy] = [now(), calls.length, boards.length];
    const most = { withBoard: 0, all: 0 };
    const heard = (all: Started[]) => all.filter((n) => (n.stopped ?? n.at + (n.long ?? CLIP_S)) > now() + 1e-6).length;
    const look = () => {
      const [toys, voices] = [heard(boards.slice(toy)), heard(calls.slice(first))];
      most.all = Math.max(most.all, toys + voices);
      if (toys > 0) most.withBoard = Math.max(most.withBoard, toys + voices);
    };
    while (now() - from < 60) {
      const [what, which, ms] = [dice(8), dice(5), dice(3) === 0 ? 0 : dice(160)];
      if (what === 0) audio.play([["pair", "H9"], ["tractor"], ["bi"], ["nt"], ["S5"]][which]);
      else if (what < 3) click(audio, 1 + (which % 3));
      else if (tapping) playSound("koi", ["E/on", "R/lap", "E/light", "prop-stool/poke", "won"][which]);
      look();
      await pass();
      look();
      await pass(ms);
    }
    await pass(10_000); // the calls still queued are made, or they would be the next evening's
    return { most, made: calls.slice(first).map((c) => [Math.round((c.at - from) * 1000), c.stopped === null ? null : Math.round((c.stopped - from) * 1000)]) };
  };

  it.each([1, 7, 1723, 90210])("whatever is tapped, in any order (%i): every call and click is made as without, and a board never leaves less than one voice free", async (seed) => {
    const alone = await evening(seed, false);
    const tapped = boards.length;
    const both = await evening(seed, true);
    expect(both.made).toEqual(alone.made);
    expect([alone.most.all, tapped, both.most.withBoard, both.most.all]).toEqual([3, 0, 2, 3]);
    expect(boards.length).toBeGreaterThan(50);
  });

  it("waiting for a held context's first unlock is not dropped by a tap on a board", async () => {
    const p = await page({ unlocked: false });
    Ctx.prototype.resume = () => new Promise(() => {});
    try {
      p.audio.play(["pair"]);
      await pass(100);
      p.playSound("koi", "R/lap");
      Ctx.last.become("running");
      await pass(60);
      expect([calls.length, boards.length]).toEqual([1, 1]);
    } finally { Reflect.deleteProperty(Ctx.prototype, "resume"); Ctx.prototype.resume = resume; }
  });
});
const { resume } = Ctx.prototype;

describe("fast taps in and before a call", () => {
  const live = () => [...boards, ...calls].filter((n) => (n.stopped ?? n.at + (n.long ?? CLIP_S)) > now()).length;

  it("leave a voice free: the one fading out goes at once where the next would take the last", async () => {
    const { audio, playSound } = await table();
    audio.play(["pair"]);
    await pass();
    playSound("koi", "won");
    playSound("koi", "R/lap");
    expect([boards[0].stopped, boards[1].stopped, live()]).toEqual([now(), null, 2]);
    await pass(10);
    playSound("koi", "won");
    expect([boards[1].stopped, live()]).toEqual([now(), 2]);
    await pass(3000);
    // three within one fade, and a call on top of them
    for (const when of ["won", "R/lap", "won"]) playSound("koi", when);
    expect(live()).toBe(2);
    const before = calls.length;
    audio.play(["tractor"]);
    await pass();
    expect([calls.length - before, live()]).toEqual([1, 2]);
    expect(boards.at(-1)!.stopped).toBeNull();
  });
});

it("no other file makes a sound: each source is counted by audio.ts, which keeps the voice free", () => {
  const files = Object.entries(import.meta.glob<string>(["../../**/*.ts", "../../**/*.tsx", "!../../**/*.test.*"], { query: "?raw", import: "default", eager: true }));
  const makes = files.filter(([, text]) => /createBufferSource\(|createOscillator\(|createConstantSource\(|createMediaElementSource\(|new Audio\(/.test(text)).map(([name]) => name);
  expect(makes.sort()).toEqual(["../../audio.ts", "./player.ts"]);
});

describe("a sound that waits for the calls", () => {
  it("starts at once where none is being made, under Reduce Motion too", async () => {
    window.matchMedia = ((q: string) => ({ matches: q.includes("reduce") })) as unknown as typeof window.matchMedia;
    const { playAfterCalls } = await table();
    playAfterCalls("koi", "won", performance.now());
    expect(boards.map((b) => [b.at, b.from])).toEqual([[now(), 2.1]]);
  });

  it("starts after the last call, once the board is back to its own loudness", async () => {
    const { audio, playAfterCalls } = await table();
    const t = now();
    audio.play(["pair"]);
    playAfterCalls("koi", "won", performance.now());
    await pass(CLIP_S * 1000);
    expect(boards).toHaveLength(0);
    await pass(1000);
    expect(boards).toHaveLength(1);
    expect(boards[0].at - t).toBeGreaterThan(CLIP_S + 0.25);
    expect(boards[0].at - t).toBeLessThan(CLIP_S + 0.5);
  });

  it.each([
    ["is called off", (_: Awaited<ReturnType<typeof table>>, callOff: () => void) => { callOff(); }],
    ["finds Sound turned off", ({ audio }: Awaited<ReturnType<typeof table>>) => { audio.setMuted(true); audio.setMuted(false); }],
    ["has waited too long", ({ audio }: Awaited<ReturnType<typeof table>>) => { for (let n = 0; n < 3; n++) audio.play(["pair", "H9"]); }],
  ])("never plays where it %s", async (_, then) => {
    const p = await table();
    p.audio.play(["pair"]);
    then(p, p.playAfterCalls("koi", "won", performance.now()));
    await pass(6000);
    expect(boards).toHaveLength(0);
  });
});

describe("a win called off", () => {
  /** Which sounds of a board were ever heard: a source stopped before its start is not. */
  const audible = () => boards.filter((b) => b.stopped === null || b.stopped > b.at);
  /** The file on its way until the returned `arrive`. */
  const slow = () => {
    let arrive = () => {};
    fetchOf = (url) => (url.startsWith("/sounds/boards/") ? new Promise((r) => { arrive = () => { r(ok(url)); }; }) : ok(url));
    return () => { arrive(); };
  };

  it("after the call has ended and before its start is never heard; left alone it is", async () => {
    for (const off of [false, true]) {
      const { audio, playAfterCalls } = await table();
      boards = [];
      audio.play(["pair"]);
      const callOff = playAfterCalls("koi", "won", performance.now());
      while (boards.length === 0) await pass(10);
      expect(boards[0].at).toBeGreaterThan(now() + 0.2);
      if (off) callOff();
      await pass(5000);
      expect([off, audible().length]).toEqual([off, off ? 0 : 1]);
    }
  });

  it.each([["with no call", false], ["after a call", true]])("while its file is still on its way, %s, is never heard; left alone it is", async (_, calling) => {
    for (const off of [false, true]) {
      const { audio, playAfterCalls, loadSounds } = await page();
      boards = [];
      const arrive = slow();
      void loadSounds("koi");
      if (calling) audio.play(["pair"]);
      const callOff = playAfterCalls("koi", "won", performance.now());
      await pass(calling ? CLIP_S * 1000 + 100 : 20);
      if (off) callOff();
      arrive();
      await pass(5000);
      expect([off, audible().length]).toEqual([off, off ? 0 : 1]);
    }
  });

  it("once heard rings out", async () => {
    const { playAfterCalls } = await table();
    const callOff = playAfterCalls("koi", "won", performance.now());
    await pass(100);
    callOff();
    expect(boards[0].stopped).toBeNull();
  });

  it("by the next deal: a result closed in the gap after the call is not heard over it", async () => {
    for (const closed of [false, true]) {
      const { audio, loadSounds } = await page();
      await loadSounds("round");
      boards = [];
      const { act, createElement } = await import("react");
      const root = (await import("react-dom/client")).createRoot(document.createElement("div"));
      const { useWinSound } = await import("./useWinSound");
      const { state } = await import("../../components/tablePhone.testutil");
      const Round = ({ over }: { over: boolean }) => {
        useWinSound(state({ round_result: over ? { winner_team: 0, point_scored: false } as never : null }), true);
        return null;
      };
      const show = (over: boolean) => act(async () => { root.render(createElement(Round, { over })); });
      await show(false);
      audio.play(["pair"]);
      await show(true);
      await vi.dynamicImportSettled();
      while (boards.length === 0) await pass(10);
      expect(boards[0].at).toBeGreaterThan(now() + 0.2);
      if (closed) await show(false);
      await pass(5000);
      expect([closed, audible().length]).toEqual([closed, closed ? 0 : 1]);
      await act(async () => { root.unmount(); });
    }
  });
});

describe("a late sound is dropped", () => {
  it("when its file comes after its moment, and only the last asked for plays when it comes in time", async () => {
    const { playSound } = await page();
    let arrive = () => {};
    fetchOf = (url) => new Promise((r) => { arrive = () => { r(ok(url)); }; });
    playSound("koi", "E/on");
    await pass(200);
    arrive();
    await pass(1000);
    expect(boards).toHaveLength(0);
    playSound("koi", "E/on");
    expect(boards).toHaveLength(1);

    const again = await page();
    const t = now();
    for (const when of ["R/lap", "E/on", "E/light"]) again.playSound("koi", when);
    await pass(30);
    arrive();
    await pass();
    expect(boards.slice(1).map((b) => [Math.round((b.at - t) * 1000), b.from])).toEqual([[518, 1.2]]);
  });

  it.each(["suspended", "interrupted"])("while the context is %s, and none plays when it is back", async (held) => {
    const { playSound } = await table();
    playSound("koi", "E/light");
    Ctx.prototype.resume = () => new Promise(() => {});
    try {
      Ctx.last.become(held);
      expect(boards[0].stopped).toBe(now());
      for (let n = 0; n < 4; n++) { playSound("koi", "R/lap"); await pass(50); }
      Ctx.last.state = "running";     // back, and not yet told so
      playSound("koi", "R/lap");
      Ctx.last.become("running");
      await pass(1000);
      expect(boards).toHaveLength(1);
      playSound("koi", "R/lap");
      expect(boards).toHaveLength(2);
    } finally { Ctx.prototype.resume = resume; }
  });

  it("when its file is decoded while the context is held, which is not asked to resume or replaced for it", async () => {
    const { playSound } = await page();
    let arrive = () => {};
    fetchOf = (url) => new Promise((r) => { arrive = () => { r(ok(url)); }; });
    playSound("koi", "E/light");
    await pass();
    const held = Ctx.last;
    const ask = vi.spyOn(Ctx.prototype, "resume").mockImplementation(() => new Promise(() => {}));
    held.become("interrupted");
    ask.mockClear();
    arrive();
    await pass(1000);
    expect([ask.mock.calls.length, Ctx.last === held, boards.length]).toEqual([0, true, 0]);
    held.become("running");
    playSound("koi", "R/lap");
    expect([boards.length, fetched.length]).toEqual([1, 1]);
  });

  it("as the page is hidden, and while it is", async () => {
    const { playSound } = await table();
    playSound("koi", "E/light");
    shown = "hidden";
    document.dispatchEvent(new Event("visibilitychange"));
    expect(boards[0].stopped).toBe(now());
    playSound("koi", "R/lap");
    shown = "visible";
    document.dispatchEvent(new Event("visibilitychange"));
    await pass(1000);
    expect(boards).toHaveLength(1);
  });
});

describe("the Sound switch", () => {
  it("off: nothing is fetched and nothing plays", async () => {
    const { audio, playSound, loadSounds } = await page();
    audio.setMuted(true);
    expect(await loadSounds("koi")).toBeNull();
    playSound("koi", "R/lap");
    await pass(1000);
    expect([fetched, boards]).toEqual([[], []]);
    audio.setMuted(false);
    await loadSounds("koi");
    playSound("koi", "won");
    audio.setMuted(true);
    expect(boards[0].stopped).toBeCloseTo(now() + 0.02, 3);
  });
});

describe("the file", () => {
  it("is fetched and decoded once", async () => {
    const { playSound, loadSounds } = await table();
    await loadSounds("koi");
    playSound("koi", "R/lap");
    await loadSounds("koi");
    expect(fetched).toEqual([FILE]);
  });

  it.each([
    ["missing", () => Promise.resolve({ ok: false, status: 404, url: FILE })],
    ["cut off", () => Promise.reject(new TypeError("offline"))],
  ])("%s: silence, no error, and it is let be after three tries", async (_, answer) => {
    const { audio, playSound } = await page();
    const failed = vi.fn();
    process.on("unhandledRejection", failed);
    fetchOf = (url) => (url === FILE ? answer() : ok(url));
    for (let n = 0; n < 6; n++) { expect(() => { playSound("koi", "R/lap"); }).not.toThrow(); await pass(10); }
    expect([boards.length, fetched.length]).toEqual([0, 3]);
    audio.play(["pair"]);
    await pass(100);
    expect(calls).toHaveLength(1);
    process.off("unhandledRejection", failed);
    expect(failed).not.toHaveBeenCalled();
  });

  it("is read from the app's own bundle, which answers with no status", async () => {
    const { loadSounds } = await page();
    fetchOf = (url) => ok(url).then((r) => ({ ...r, ok: false, status: 0, url: `capacitor://localhost${url}` }));
    expect(await loadSounds("koi")).not.toBeNull();
  });

  it("in a browser that cannot play it leaves the tap as it was", async () => {
    const { playSound } = await table();
    broken = true;
    expect(() => { playSound("koi", "R/lap"); }).not.toThrow();
  });
});
