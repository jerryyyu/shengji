import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { StrictMode, act, createElement } from "react";
import { createRoot } from "react-dom/client";
import {
  CASUAL_WINS, FRESH, PROMPT_DELAY_MS, RANKED_WINS, REVIEW_KEY, SESSION_GAP_MS, TROUBLE_GRACE_MS, ReviewPrompt,
  appVersion, leave, nativeKv, versionBefore, nativeRequest, parseState, recordWin, touch, watchTrouble, type Kv, type ReviewDeps,
  type Trigger,
} from "./reviewPrompt";
import { noteLink, setStalled } from "./link";
import { useReviewPrompt } from "./useReviewPrompt";
import type { GameState } from "./protocol";

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function memoryKv(): Kv & { data: Map<string, string> } {
  const data = new Map<string, string>();
  return {
    data,
    get: async (k) => data.get(k) ?? null,
    set: async (k, v) => { data.set(k, v); },
  };
}

interface Harness {
  prompt: ReviewPrompt;
  kv: ReturnType<typeof memoryKv>;
  asked: number;
  reports: [Trigger, string][];
  clock: { now: number };
  online: { on: boolean };
}

function harness(opts: { kv?: ReturnType<typeof memoryKv>; version?: string | null; plugin?: boolean;
                         clock?: { now: number }; result?: () => Promise<unknown> } = {}): Harness {
  const kv = opts.kv ?? memoryKv();
  const clock = opts.clock ?? { now: 1_000_000 };
  const online = { on: true };
  const h: Harness = { prompt: null as unknown as ReviewPrompt, kv, asked: 0, reports: [], clock, online };
  const deps: ReviewDeps = {
    kv: () => kv,
    request: () => (opts.plugin === false ? null : async () => {
      h.asked += 1;
      return opts.result ? opts.result() : { requested: true, environment: "production" };
    }),
    version: () => (opts.version === undefined ? "1.0.3" : opts.version),
    report: (trigger, version) => {
      if (!online.on) return false;
      h.reports.push([trigger, version]);
      return true;
    },
    now: () => clock.now,
  };
  h.prompt = new ReviewPrompt(deps);
  return h;
}

/** A whole round, seen from its deal with nothing going wrong, won. */
function win(prompt: ReviewPrompt, kind: "ranked" | "casual"): Promise<Trigger | null> {
  prompt.dealt("R");
  return prompt.roundWon(kind, "R");
}

/** First open, then a return after the gap: the second session. */
async function secondSession(h: Harness): Promise<void> {
  await h.prompt.touch();
  await h.prompt.away();
  h.clock.now += SESSION_GAP_MS;
  await h.prompt.touch();
}

async function state(h: Harness) {
  return parseState(h.kv.data.get(REVIEW_KEY) ?? null);
}

describe("review prompt rules", () => {
  it("a session starts at first open and again after 30 minutes away, not before", () => {
    let s = touch(FRESH, 100);
    expect(s).toMatchObject({ first: 100, away: 0, session: 1 });
    s = touch(leave(s, 200), 200 + SESSION_GAP_MS - 1);
    expect(s.session).toBe(1);
    s = touch(leave(s, 300), 300 + SESSION_GAP_MS);
    expect(s.session).toBe(2);
    expect(s.first).toBe(100);
  });

  it("time in the foreground starts no session, however long", () => {
    let s = touch(FRESH, 100);
    s = touch(s, 100 + 5 * SESSION_GAP_MS);
    expect(s.session).toBe(1);
    s = recordWin(s, "ranked", "1.0.3", 100 + 10 * SESSION_GAP_MS).state;
    expect(s.session).toBe(1);
  });

  it("asks at the 2nd ranked win or the 3rd casual win, whichever comes first", () => {
    let s = touch(leave(touch(FRESH, 1), 1), 1 + SESSION_GAP_MS);
    let r = recordWin(s, "ranked", "1.0.3", 2 + SESSION_GAP_MS);
    expect(r.trigger).toBeNull();
    r = recordWin(r.state, "ranked", "1.0.3", 3 + SESSION_GAP_MS);
    expect(r.trigger).toBe("ranked2");
    expect(r.state.ranked).toBe(RANKED_WINS);

    s = touch(leave(touch(FRESH, 1), 1), 1 + SESSION_GAP_MS);
    for (let i = 1; i < CASUAL_WINS; i++) {
      r = recordWin(s, "casual", "1.0.3", 2 + SESSION_GAP_MS);
      expect(r.trigger).toBeNull();
      s = r.state;
    }
    r = recordWin(s, "casual", "1.0.3", 2 + SESSION_GAP_MS);
    expect(r.trigger).toBe("casual3");
  });

  it("never asks in the first session; the next win in a later session does", async () => {
    const h = harness();
    await h.prompt.touch();
    for (let i = 0; i < 6; i++) expect(await win(h.prompt, "casual")).toBeNull();
    expect(await win(h.prompt, "ranked")).toBeNull();
    expect(await win(h.prompt, "ranked")).toBeNull();
    // a return under 30 minutes is still the first session
    await h.prompt.away();
    h.clock.now += SESSION_GAP_MS - 1000;
    await h.prompt.touch();
    expect(await win(h.prompt, "casual")).toBeNull();
    await h.prompt.away();
    h.clock.now += SESSION_GAP_MS;
    await h.prompt.touch();
    expect((await state(h)).session).toBe(2);
    expect(await win(h.prompt, "casual")).toBe("ranked2");
  });

  it("asks once per app version, and again for a new one", async () => {
    let version = "1.0.3";
    const h = harness();
    const prompt = new ReviewPrompt({
      kv: () => h.kv, request: () => async () => { h.asked += 1; return { requested: true, environment: "production" }; }, version: () => version,
      report: (t, v) => { h.reports.push([t, v]); return true; }, now: () => h.clock.now,
    });
    h.prompt = prompt;
    await secondSession(h);
    await win(prompt, "ranked");
    const trigger = await win(prompt, "ranked");
    expect(trigger).toBe("ranked2");
    expect(await prompt.ask(trigger!)).toBe(true);
    expect(h.asked).toBe(1);
    expect(await win(prompt, "ranked")).toBeNull();
    expect(await prompt.ask("ranked2")).toBe(false);
    expect(h.asked).toBe(1);
    expect((await state(h)).prompted).toBe("1.0.3");
    version = "1.0.4";
    expect(await win(prompt, "casual")).toBe("ranked2");
    expect(await prompt.ask("ranked2")).toBe(true);
    expect(h.asked).toBe(2);
    expect(h.reports).toEqual([["ranked2", "1.0.3"], ["ranked2", "1.0.4"]]);
  });

  it("a first session kept in the foreground for 30 minutes between ranked wins never asks", async () => {
    const h = harness();
    await h.prompt.touch();
    expect(await win(h.prompt, "ranked")).toBeNull();
    h.clock.now += SESSION_GAP_MS + 60_000;
    await h.prompt.touch();
    expect(await win(h.prompt, "ranked")).toBeNull();
    h.clock.now += SESSION_GAP_MS;
    expect(await win(h.prompt, "ranked")).toBeNull();
    expect((await state(h)).session).toBe(1);
    expect(h.asked).toBe(0);
  });

  it("tells the install-source ask that this page visit called the shell for the sheet", async () => {
    const h = harness();
    await secondSession(h);
    await win(h.prompt, "ranked");
    expect(h.prompt.requestedThisPage()).toBe(false);
    expect(await win(h.prompt, "ranked")).toBe("ranked2");
    expect(await h.prompt.ask("ranked2")).toBe(true);
    expect(h.prompt.requestedThisPage()).toBe(true);
    const none = harness({ plugin: false });
    expect(await none.prompt.ask("ranked2")).toBe(false);
    expect(none.prompt.requestedThisPage()).toBe(false);
  });

  it("a request the shell did not make (no foreground scene) marks nothing and reports nothing", async () => {
    let result: unknown = { requested: false };
    const h = harness({ result: async () => result });
    await secondSession(h);
    await win(h.prompt, "ranked");
    expect(await win(h.prompt, "ranked")).toBe("ranked2");
    expect(await h.prompt.ask("ranked2")).toBe(false);
    expect(h.asked).toBe(1);
    expect(await state(h)).toMatchObject({ prompted: null, trigger: null });
    expect(h.reports).toEqual([]);
    // a failed call, or an older answer without the field, is no request either
    result = undefined;
    expect(await h.prompt.ask("ranked2")).toBe(false);
    const failing = harness({ kv: h.kv, clock: h.clock, result: async () => { throw new Error("no bridge"); } });
    expect(await failing.prompt.ask("ranked2")).toBe(false);
    expect((await state(h)).prompted).toBeNull();
    // the next won round asks again, and this time the shell makes it
    result = { requested: true, environment: "production" };
    expect(await win(h.prompt, "casual")).toBe("ranked2");
    expect(await h.prompt.ask("ranked2")).toBe(true);
    expect(await state(h)).toMatchObject({ prompted: "1.0.3", trigger: "ranked2", reported: true });
    expect(h.reports).toEqual([["ranked2", "1.0.3"]]);
  });

  it("two asks at once make one request", async () => {
    let release: (v: unknown) => void = () => undefined;
    const h = harness({ result: () => new Promise((r) => { release = r; }) });
    await secondSession(h);
    const first = h.prompt.ask("casual3");
    const second = h.prompt.ask("casual3");
    expect(await second).toBe(false);
    await vi.waitFor(() => expect(h.asked).toBe(1));
    release({ requested: true, environment: "production" });
    expect(await first).toBe(true);
    expect(await h.prompt.ask("casual3")).toBe(false);
    expect(h.asked).toBe(1);
    expect(h.reports).toEqual([["casual3", "1.0.3"]]);
  });

  it("only a production build's request marks the version asked; sandbox and unknown mark nothing", async () => {
    let result: unknown = { requested: true, environment: "sandbox" };
    const h = harness({ result: async () => result });
    await secondSession(h);
    for (let i = 0; i < CASUAL_WINS - 1; i++) await win(h.prompt, "casual");
    for (const environment of ["sandbox", "unknown", "", 1, null]) {
      result = { requested: true, environment };
      expect(await win(h.prompt, "casual")).toBe("casual3");
      expect(await h.prompt.ask("casual3")).toBe(true);
      expect(await state(h)).toMatchObject({ prompted: null, trigger: null });
      expect(h.reports).toEqual([]);
    }
    expect(h.asked).toBe(5);
    // the App Store build's request marks the version and is reported, once
    result = { requested: true, environment: "production" };
    expect(await win(h.prompt, "casual")).toBe("casual3");
    expect(await h.prompt.ask("casual3")).toBe(true);
    expect(await state(h)).toMatchObject({ prompted: "1.0.3", trigger: "casual3" });
    expect(h.reports).toEqual([["casual3", "1.0.3"]]);
    expect(await win(h.prompt, "casual")).toBeNull();
    expect(h.asked).toBe(6);
  });

  it("a 1.0.3 shell, which sends no environment, keeps one ask per version and reports nothing", async () => {
    const h = harness({ result: async () => ({ requested: true }) });
    await secondSession(h);
    for (let i = 0; i < CASUAL_WINS - 1; i++) await win(h.prompt, "casual");
    expect(await win(h.prompt, "casual")).toBe("casual3");
    expect(await h.prompt.ask("casual3")).toBe(true);
    expect(await state(h)).toMatchObject({ prompted: "1.0.3", trigger: "casual3", reported: true });
    expect(h.reports).toEqual([]);
    // the version is spent: no more asks, and nothing reported on later pages
    expect(await win(h.prompt, "casual")).toBeNull();
    expect(await h.prompt.ask("casual3")).toBe(false);
    await h.prompt.touch();
    expect(h.asked).toBe(1);
    expect(h.reports).toEqual([]);
  });

  it("a current shell's request with no environment spends nothing; a later production one asks and reports once", async () => {
    const kv = memoryKv();
    const clock = { now: 7_000_000 };
    const first = harness({ kv, clock, version: "1.0.4", result: async () => ({ requested: true }) });
    await secondSession(first);
    for (let i = 0; i < CASUAL_WINS - 1; i++) await win(first.prompt, "casual");
    expect(await win(first.prompt, "casual")).toBe("casual3");
    expect(await first.prompt.ask("casual3")).toBe(true);
    expect(await state(first)).toMatchObject({ prompted: null, trigger: null });
    expect(first.reports).toEqual([]);
    // a fresh page on the same store, whose shell identifies production
    const next = harness({ kv, clock, version: "1.0.4" });
    await next.prompt.touch();
    expect(await win(next.prompt, "casual")).toBe("casual3");
    expect(await next.prompt.ask("casual3")).toBe(true);
    expect(await state(next)).toMatchObject({ prompted: "1.0.4", trigger: "casual3", reported: true });
    expect(next.reports).toEqual([["casual3", "1.0.4"]]);
    expect(await win(next.prompt, "casual")).toBeNull();
    expect(first.asked + next.asked).toBe(2);
    expect(next.reports).toHaveLength(1);
  });

  it("compares dotted versions", () => {
    expect(versionBefore("1.0.3", "1.0.4")).toBe(true);
    expect(versionBefore("1.0", "1.0.4")).toBe(true);
    expect(versionBefore("1.0.4", "1.0.4")).toBe(false);
    expect(versionBefore("1.0.10", "1.0.4")).toBe(false);
    expect(versionBefore("1.1", "1.0.4")).toBe(false);
    expect(versionBefore("2.0.0", "1.0.4")).toBe(false);
  });

  it("an ask made offline is reported from the next online page, once", async () => {
    const h = harness();
    await secondSession(h);
    h.online.on = false;
    for (let i = 0; i < CASUAL_WINS; i++) await win(h.prompt, "casual");
    expect(await h.prompt.ask("casual3")).toBe(true);
    expect(h.reports).toEqual([]);
    expect((await state(h)).reported).toBe(false);
    h.online.on = true;
    await h.prompt.touch();
    await h.prompt.touch();
    expect(h.reports).toEqual([["casual3", "1.0.3"]]);
    expect((await state(h)).reported).toBe(true);
  });

  it("offline and online pages add to the same counts through the native store", async () => {
    const kv = memoryKv();
    const clock = { now: 5_000_000 };
    const hosted = harness({ kv, clock });
    const bundled = harness({ kv, clock });
    await secondSession(hosted);
    await bundled.prompt.touch();
    expect(await win(bundled.prompt, "casual")).toBeNull();
    expect(await win(hosted.prompt, "casual")).toBeNull();
    expect(await win(bundled.prompt, "casual")).toBe("casual3");
    expect((await state(hosted)).casual).toBe(3);
    expect((await state(hosted)).session).toBe(2);
  });

  it("does nothing without the plugin or a version", async () => {
    const noPlugin = harness({ plugin: false });
    await secondSession(noPlugin);
    for (let i = 0; i < 6; i++) expect(await win(noPlugin.prompt, "casual")).toBeNull();
    expect(await noPlugin.prompt.ask("casual3")).toBe(false);
    expect((await state(noPlugin)).casual).toBe(0);

    const noVersion = harness({ version: null });
    await secondSession(noVersion);
    for (let i = 0; i < 6; i++) expect(await win(noVersion.prompt, "casual")).toBeNull();
    expect(await noVersion.prompt.ask("casual3")).toBe(false);
    expect(noVersion.asked).toBe(0);
  });

  it("reads the version only from a bare ShengjiApp token", () => {
    expect(appVersion("Mozilla/5.0 (iPhone) AppleWebKit/605 ShengjiApp/1.0.3")).toBe("1.0.3");
    expect(appVersion("Mozilla/5.0 ShengjiApp/1.0.3 Other")).toBe("1.0.3");
    expect(appVersion("Mozilla/5.0 ShengjiApp/1.0.3beta")).toBeNull();
    expect(appVersion("Mozilla/5.0 (Macintosh) Safari/605")).toBeNull();
  });

  it("a damaged stored value reads as fresh", () => {
    expect(parseState("not json")).toEqual(FRESH);
    expect(parseState('{"casual": 1e9, "ranked": -3, "trigger": "x"}')).toMatchObject({ casual: 99, ranked: 0, trigger: null });
    // an earlier page's stored state: its trigger still reads, its session trouble is gone
    expect(parseState('{"casual": 5, "trigger": "casual5", "troubled": 3}')).toEqual({ ...FRESH, casual: 5, trigger: "casual5" });
  });
});

describe("a round that went wrong", () => {
  it("trouble in the round won stops its ask; the win still counts, and the next clean win asks", async () => {
    const h = harness();
    await secondSession(h);
    await win(h.prompt, "ranked");
    h.prompt.dealt("R");
    h.prompt.trouble();
    expect(await h.prompt.roundWon("ranked", "R")).toBeNull();
    expect(await state(h)).toMatchObject({ ranked: 2, prompted: null });
    // the same session, a later round: no gap needed
    expect(await win(h.prompt, "casual")).toBe("ranked2");
  });

  it("trouble before the deal (the lobby, between rounds) does not stop the round's ask", async () => {
    const h = harness();
    await secondSession(h);
    await win(h.prompt, "ranked");
    h.prompt.trouble();
    h.prompt.dealt("R");
    expect(await h.prompt.roundWon("ranked", "R")).toBe("ranked2");
  });

  it("trouble after the result does not stop the ask it earned", async () => {
    const h = harness();
    await secondSession(h);
    for (let i = 0; i < CASUAL_WINS - 1; i++) await win(h.prompt, "casual");
    const trigger = await win(h.prompt, "casual");
    expect(trigger).toBe("casual3");
    h.prompt.trouble();
    expect(await h.prompt.ask(trigger!)).toBe(true);
    expect(h.asked).toBe(1);
  });

  it("a round whose deal this page never saw, or another table's, asks nothing; its win counts", async () => {
    const h = harness();
    await secondSession(h);
    await win(h.prompt, "ranked");
    expect(await h.prompt.roundWon("ranked", "R")).toBeNull();
    h.prompt.dealt("OTHER");
    expect(await h.prompt.roundWon("ranked", "R")).toBeNull();
    h.prompt.dealt("R");
    h.prompt.roundOver();
    expect(await h.prompt.roundWon("ranked", "R")).toBeNull();
    expect((await state(h)).ranked).toBe(4);
    expect(await win(h.prompt, "ranked")).toBe("ranked2");
  });

  describe("what counts as trouble", () => {
    let hidden = false;
    let clock = 0;
    let marks = 0;
    let stop: () => void = () => {};

    beforeEach(() => {
      hidden = false;
      clock = 1_000_000;
      marks = 0;
      Object.defineProperty(document, "visibilityState", { configurable: true, get: () => (hidden ? "hidden" : "visible") });
      stop = watchTrouble(() => { marks += 1; }, () => clock);
    });

    afterEach(() => {
      stop();
      setStalled(false);
      delete (document as unknown as { visibilityState?: unknown }).visibilityState;
    });

    function setHidden(on: boolean) {
      hidden = on;
      document.dispatchEvent(new Event("visibilitychange"));
    }

    it("a socket lost or an action left unanswered while the app is in use", () => {
      clock += TROUBLE_GRACE_MS;
      noteLink({ kind: "down", cause: "no_pong" });
      expect(marks).toBe(1);
      setStalled(true);
      expect(marks).toBe(2);
      noteLink({ kind: "up", ms: 300 });
      expect(marks).toBe(2);
    });

    it("not the socket iOS let die in the background, found on the return", () => {
      clock += TROUBLE_GRACE_MS;
      setHidden(true);
      noteLink({ kind: "down", cause: "closed" });
      clock += SESSION_GAP_MS;
      setHidden(false);
      noteLink({ kind: "down", cause: "no_pong" });
      setStalled(true);
      clock += TROUBLE_GRACE_MS - 1;
      noteLink({ kind: "down", cause: "replaced" });
      expect(marks).toBe(0);
      clock += 1;
      noteLink({ kind: "down", cause: "no_pong" });
      expect(marks).toBe(1);
    });

    it("not a working socket given up to carry a sign-in or sign-out", () => {
      clock += TROUBLE_GRACE_MS;
      noteLink({ kind: "down", cause: "replaced", identity: true });
      expect(marks).toBe(0);
    });

    it("not in the first seconds after a launch", () => {
      noteLink({ kind: "down", cause: "closed" });
      expect(marks).toBe(0);
    });
  });
});

describe("the web and the native bridge", () => {
  afterEach(() => {
    delete (window as unknown as { Capacitor?: unknown }).Capacitor;
  });

  it("is a no-op in a browser: no store, no plugin", () => {
    expect(nativeKv()).toBeNull();
    expect(nativeRequest()).toBeNull();
  });

  it("is a no-op in a shell without the review plugin (1.0.2 and earlier)", () => {
    (window as unknown as { Capacitor?: unknown }).Capacitor = {
      isNativePlatform: () => true,
      isPluginAvailable: (name: string) => name === "Preferences",
      registerPlugin: () => ({ get: async () => ({ value: null }), set: async () => undefined }),
    };
    expect(nativeKv()).not.toBeNull();
    expect(nativeRequest()).toBeNull();
  });

  it("reaches Preferences and ShengjiReview.request in the app", async () => {
    const calls: string[] = [];
    const store = new Map<string, string>();
    (window as unknown as { Capacitor?: unknown }).Capacitor = {
      isNativePlatform: () => true,
      isPluginAvailable: (name: string) => name === "Preferences" || name === "ShengjiReview",
      registerPlugin: (name: string) => ({
        get: async (o: { key: string }) => ({ value: store.get(o.key) ?? null }),
        set: async (o: { key: string; value: string }) => { store.set(o.key, o.value); },
        request: async () => { calls.push(name); return { requested: true }; },
      }),
    };
    const kv = nativeKv()!;
    await kv.set("k", "v");
    expect(await kv.get("k")).toBe("v");
    await nativeRequest()!();
    expect(calls).toEqual(["ShengjiReview"]);
  });
});

function gameState(over: Partial<GameState> & { winner?: 0 | 1 | null } = {}): GameState {
  const { winner = null, ...rest } = over;
  const players = [0, 1, 2, 3].map((seat) => ({
    seat, name: seat === 0 ? "You" : `Bot ${seat}`, is_bot: seat !== 0, connected: true,
    team: (seat % 2) as 0 | 1, cards_left: 0, is_banker: seat === 0, takeover_in: null,
    controller: seat === 0 ? "human" : "bot", reserved_for: null, reserved_secs: null,
  }));
  return {
    type: "state", room: "R", you: 0, phase: winner === null ? "play" : "round_end", players,
    round_result: winner === null ? null : { winner_team: winner } as GameState["round_result"],
    ...rest,
  } as unknown as GameState;
}

describe("useReviewPrompt at the table", () => {
  let container: HTMLDivElement;
  let root: ReturnType<typeof createRoot>;
  let h: Harness;

  beforeEach(async () => {
    vi.useFakeTimers();
    container = document.createElement("div");
    root = createRoot(container);
    h = harness();
    await secondSession(h);
    for (let i = 0; i < CASUAL_WINS - 1; i++) await win(h.prompt, "casual");
  });

  afterEach(() => {
    act(() => root.unmount());
    vi.useRealTimers();
  });

  function Probe({ state, live }: { state: GameState; live: boolean }) {
    useReviewPrompt(state, live, h.prompt);
    return null;
  }

  function show(state: GameState, live = true) {
    act(() => root.render(createElement(Probe, { state, live })));
  }

  /** A round dealt and under way. */
  function deal(over: Partial<GameState> = {}, live = true) {
    show(gameState({ ...over, phase: "deal" }), live);
    show(gameState(over), live);
  }

  async function settle(ms: number) {
    await act(async () => { await vi.advanceTimersByTimeAsync(ms); });
  }

  it("asks 1.5 s after a won round's card appears", async () => {
    deal();
    show(gameState({ winner: 0 }));
    await settle(PROMPT_DELAY_MS - 100);
    expect(h.asked).toBe(0);
    await settle(200);
    expect(h.asked).toBe(1);
    expect(h.reports).toEqual([["casual3", "1.0.3"]]);
  });

  it("asks at the 3rd casual win from none", async () => {
    h = harness();
    await secondSession(h);
    for (let i = 0; i < 3; i++) {
      deal();
      show(gameState({ winner: 0 }));
      await settle(PROMPT_DELAY_MS);
    }
    expect(h.asked).toBe(1);
    expect(await state(h)).toMatchObject({ casual: 3, prompted: "1.0.3", trigger: "casual3" });
  });

  it("a socket lost in the lobby or between rounds still asks after a clean round", async () => {
    h.prompt.trouble();
    deal();
    show(gameState({ winner: 1 }));
    h.prompt.trouble();
    deal();
    show(gameState({ winner: 0 }));
    await settle(PROMPT_DELAY_MS);
    expect(h.asked).toBe(1);
  });

  it("a reconnect mid-round stops that round's ask; the win counts, and the next clean round asks", async () => {
    deal();
    h.prompt.trouble();
    // the new socket's frames: the same round, still in play
    show(gameState());
    show(gameState({ winner: 0 }));
    await settle(PROMPT_DELAY_MS * 2);
    expect(h.asked).toBe(0);
    expect((await state(h)).casual).toBe(CASUAL_WINS);
    deal();
    show(gameState({ winner: 0 }));
    await settle(PROMPT_DELAY_MS);
    expect(h.asked).toBe(1);
  });

  it("a table opened mid-round asks nothing for that round", async () => {
    show(gameState());
    show(gameState({ winner: 0 }));
    await settle(PROMPT_DELAY_MS * 2);
    expect(h.asked).toBe(0);
    expect((await state(h)).casual).toBe(CASUAL_WINS);
  });

  it("a deal seen before leaving the table does not vouch for the round found on the return", async () => {
    deal();
    // another tab: round A ends and round B is dealt while no table is shown
    act(() => root.render(null));
    // back at the same room during B's play
    show(gameState());
    show(gameState({ winner: 0 }));
    await settle(PROMPT_DELAY_MS * 2);
    expect(h.asked).toBe(0);
    expect((await state(h)).casual).toBe(CASUAL_WINS);
    // the next round watched from its deal asks
    deal();
    show(gameState({ winner: 0 }));
    await settle(PROMPT_DELAY_MS);
    expect(h.asked).toBe(1);
  });

  it("a strict-mode remount during the deal keeps the round witnessed", async () => {
    const strict = (state: GameState) =>
      act(() => root.render(createElement(StrictMode, null, createElement(Probe, { state, live: true }))));
    strict(gameState({ phase: "deal" }));
    strict(gameState());
    strict(gameState({ winner: 0 }));
    await settle(PROMPT_DELAY_MS);
    expect(h.asked).toBe(1);
  });

  it("never after a loss", async () => {
    deal();
    show(gameState({ winner: 1 }));
    await settle(PROMPT_DELAY_MS * 2);
    expect(h.asked).toBe(0);
    expect((await state(h)).casual).toBe(CASUAL_WINS - 1);
  });

  it("never mid-round: Next dealt before the delay cancels it", async () => {
    deal();
    show(gameState({ winner: 0 }));
    await settle(500);
    show(gameState({ phase: "deal" }));
    await settle(PROMPT_DELAY_MS * 2);
    expect(h.asked).toBe(0);
    // the win still counts, and the next won round asks
    show(gameState({ winner: 0 }));
    await settle(PROMPT_DELAY_MS);
    expect(h.asked).toBe(1);
  });

  it("not for a table opened onto a finished round, or a seat the bot plays", async () => {
    deal();
    show(gameState({ winner: 0 }), false);
    await settle(PROMPT_DELAY_MS * 2);
    deal();
    const away = gameState({ winner: 0 });
    away.players[0] = { ...away.players[0], away: true };
    show(away);
    await settle(PROMPT_DELAY_MS * 2);
    expect(h.asked).toBe(0);
    expect((await state(h)).casual).toBe(CASUAL_WINS - 1);
  });

  it("a round joined mid-way counts nothing; the next whole round does", async () => {
    show(gameState({ took_seat: { name: "Bot 0", is_bot: true } }));
    show(gameState({ winner: 0 }));
    await settle(PROMPT_DELAY_MS * 2);
    show(gameState({ phase: "deal", joining_you: true }));
    show(gameState({ joined_round: true }));
    show(gameState({ winner: 0 }));
    await settle(PROMPT_DELAY_MS * 2);
    const joined = gameState({ winner: 0 });
    joined.round_result = { ...joined.round_result!, unranked: "joined" };
    deal();
    show(joined);
    await settle(PROMPT_DELAY_MS * 2);
    expect(h.asked).toBe(0);
    expect((await state(h)).casual).toBe(CASUAL_WINS - 1);
    deal();
    show(gameState({ winner: 0 }));
    await settle(PROMPT_DELAY_MS);
    expect(h.asked).toBe(1);
  });

  it("a round joined mid-way whose card never arrived leaves the next whole round counting", async () => {
    show(gameState({ took_seat: { name: "Bot 0", is_bot: true } }));
    // the socket dropped before that round's card; the next frame is the next deal
    show(gameState({ phase: "deal" }), false);
    deal();
    show(gameState({ winner: 0 }));
    await settle(PROMPT_DELAY_MS);
    expect(h.asked).toBe(1);
  });

  it("a matched table counts a ranked win; an unranked seat there counts casual", async () => {
    const fresh = harness();
    h = fresh;
    await secondSession(h);
    deal({ matched: true });
    show(gameState({ matched: true, winner: 0 }));
    await settle(PROMPT_DELAY_MS);
    deal({ matched: true });
    const guest = gameState({ matched: true, winner: 0 });
    guest.round_result = { ...guest.round_result!, unranked: "guest" };
    show(guest);
    await settle(PROMPT_DELAY_MS);
    expect(await state(h)).toMatchObject({ ranked: 1, casual: 1 });
    deal({ matched: true });
    show(gameState({ matched: true, winner: 0 }));
    await settle(PROMPT_DELAY_MS);
    expect(h.asked).toBe(1);
    expect(h.reports).toEqual([["ranked2", "1.0.3"]]);
  });
});
