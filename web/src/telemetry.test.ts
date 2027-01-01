import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("./ws", () => ({ conn: { send: () => true } }));

import { FLUSH_AT, FLUSH_MS, MAX_BYTES, Telemetry, TurnClock, leadKind, telemetry } from "./telemetry";
import { RETURN_KEY } from "./telemetryStamps";
import { noteLink } from "./link";
import { conn } from "./ws";

type Msg = { type: string; v: number; form: string; first_visit: boolean; events: Record<string, unknown>[] };

let sent: Msg[];
const sender = (ok = true) => (m: unknown) => { if (ok) sent.push(m as Msg); return ok; };

beforeEach(() => { sent = []; vi.useFakeTimers(); });
afterEach(() => { vi.useRealTimers(); });

describe("connection notices", () => {
  it("each lost socket and recovery the socket manager reports becomes a notice", () => {
    telemetry.reset();
    noteLink({ kind: "down", cause: "no_pong" });
    noteLink({ kind: "up", ms: 4400.4 });
    expect(telemetry.pending()).toEqual([
      expect.objectContaining({ e: "notice", code: "disconnected", cause: "no_pong" }),
      expect.objectContaining({ e: "notice", code: "reconnected", ms: 4400 }),
    ]);
    telemetry.reset();
  });
});

describe("telemetry transport", () => {
  it("sends a batch at 20 events", () => {
    const t = new Telemetry(sender(), true);
    for (let i = 0; i < FLUSH_AT - 1; i++) t.tap("play");
    expect(sent).toHaveLength(0);
    t.tap("play");
    expect(sent).toHaveLength(1);
    expect(sent[0]).toMatchObject({ type: "client_event", v: 1 });
    expect(sent[0].events).toHaveLength(FLUSH_AT);
  });

  it("flushes after 10 s", () => {
    const t = new Telemetry(sender(), true);
    t.tap("next_round");
    vi.advanceTimersByTime(FLUSH_MS - 1);
    expect(sent).toHaveLength(0);
    vi.advanceTimersByTime(1);
    expect(sent[0].events).toEqual([expect.objectContaining({ e: "tap", id: "next_round" })]);
  });

  it("keeps every message under the server's 2 kB", () => {
    const t = new Telemetry(sender(), true);
    for (let i = 0; i < 19; i++) {
      t.turnDone({ phase: "play", lead: "tractor", need: 4, ms_to_first_tap: 123456, ms_total: 234567,
                   sel_changes: 12, disabled_play_taps: 3, refused: 1, coach: true, nth_turn: 40, by: "timer" });
    }
    t.flush();
    expect(sent.length).toBeGreaterThan(1);
    for (const m of sent) expect(JSON.stringify(m).length).toBeLessThanOrEqual(MAX_BYTES);
    expect(sent.flatMap((m) => m.events)).toHaveLength(19);
    expect(sent[0].events[0].nth_turn).toBe(30);
  });

  it("does nothing in practice (no server)", () => {
    const send = vi.fn(() => true);
    const t = new Telemetry(send, false);
    t.tap("play");
    t.screenView("table");
    t.flush();
    expect(send).not.toHaveBeenCalled();
    expect(t.pending()).toHaveLength(0);
  });

  it("keeps events while the socket is down and never throws", () => {
    const t = new Telemetry(sender(false), true);
    t.tap("play");
    t.flush();
    expect(t.pending()).toHaveLength(1);
    const boom = new Telemetry(() => { throw new Error("socket gone"); }, true);
    expect(() => { boom.tap("play"); boom.flush(); }).not.toThrow();
  });

  it("reports a screen change with the previous screen and its time", () => {
    const t = new Telemetry(sender(), true);
    t.screenView("play");
    t.screenView("play");
    vi.advanceTimersByTime(1500);
    t.screenView("table");
    t.flush();
    const [first, second] = sent[0].events;
    expect(first).toMatchObject({ e: "screen", name: "play" });
    expect(first).not.toHaveProperty("prev");
    expect(second).toMatchObject({ e: "screen", name: "table", prev: "play" });
    expect(sent[0].events).toHaveLength(2);
  });
});

describe("the last screen", () => {
  const visible = (state: "hidden" | "visible") => {
    vi.spyOn(document, "visibilityState", "get").mockReturnValue(state);
    document.dispatchEvent(new Event("visibilitychange"));
  };
  const ends = () => vi.mocked(conn.send).mock.calls.flatMap(([m]) => (m as unknown as Msg).events).filter((e) => e.e === "screen_end");
  beforeEach(() => { telemetry.reset(); telemetry.screenBack(); vi.spyOn(conn, "send").mockClear(); });
  afterEach(() => { telemetry.reset(); vi.restoreAllMocks(); });

  it("is sent once when the page is hidden and then closed, at once, with the time on it", () => {
    telemetry.screenView("play");
    vi.advanceTimersByTime(4000);
    visible("hidden");
    window.dispatchEvent(new Event("pagehide"));
    expect(ends()).toEqual([{ e: "screen_end", t: expect.any(Number), name: "play", ms: 4000 }]);
    expect(telemetry.pending()).toHaveLength(0);
  });

  it("is sent once for a page closed with no hiding before it, and for one hidden after its close", () => {
    telemetry.screenView("collection");
    window.dispatchEvent(new Event("pagehide"));
    visible("hidden");
    expect(ends().map((e) => e.name)).toEqual(["collection"]);
  });

  it("is said again only after the page was seen again", () => {
    telemetry.screenView("play");
    visible("hidden");
    visible("visible");
    telemetry.screenView("table");
    visible("hidden");
    expect(ends().map((e) => e.name)).toEqual(["play", "table"]);
  });

  it("neither starts a session nor keeps one going, and says nothing with no screen or no server", () => {
    const touch = vi.spyOn(telemetry.stamps, "touch");
    visible("hidden");
    expect(ends()).toEqual([]);
    visible("visible");
    telemetry.screenView("play");
    touch.mockClear();
    visible("hidden");
    expect(ends()).toHaveLength(1);
    expect(touch).not.toHaveBeenCalled();
    const off = new Telemetry(sender(), false);
    off.screenView("table");
    off.screenEnd();
    expect(sent).toEqual([]);
  });
});

describe("turn telemetry", () => {
  it("names the lead's shape from its codes", () => {
    expect(leadKind(["S5"])).toBe("single");
    expect(leadKind(["S5", "S5"])).toBe("pair");
    expect(leadKind(["S5", "S5", "S6", "S6"])).toBe("tractor");
    expect(leadKind(["SA", "SK"])).toBe("throw");
  });

  it("folds a turn into counts with no cards in it", () => {
    const c = new TurnClock("play", 3, "throw", false, 2);
    c.select(); c.select(); c.disabledTaps += 1;
    const done = c.finish("you");
    expect(done).toMatchObject({ phase: "play", need: 3, lead: "throw", sel_changes: 2,
                                 disabled_play_taps: 1, refused: 0, coach: false, nth_turn: 2, by: "you" });
    expect(Object.values(done).every((v) => typeof v !== "string" || /^[a-z]+$/.test(v))).toBe(true);
  });
});

describe("funnel events and batch stamps", () => {
  it("every batch carries the day, session and language buckets and nothing finer", () => {
    localStorage.clear();
    const t = new Telemetry(sender(), true);
    t.appOpen(true, 812.6);
    t.flush();
    const m = sent[0] as unknown as Record<string, unknown>;
    expect(m).toMatchObject({ days_since_first: "0", session_n: "1", lang: "en" });
    expect(m.events).toEqual([{ e: "app_open", t: expect.any(Number), cold: true, ms_to_socket: 813, back: "first_day" }]);
    expect(JSON.stringify(m)).not.toMatch(/\d{4}-\d{2}-\d{2}/);    // never the first-seen date itself
  });

  it("a device says each return word once, on an app_open", () => {
    localStorage.clear();
    vi.setSystemTime(new Date(2026, 10, 25, 12));
    const opens = (day: number) => {
      vi.setSystemTime(new Date(2026, 10, 25 + day, 12));
      const t = new Telemetry(sender(), true);       // a page load of its own
      t.appOpen(true);
      t.appOpen(false);
      return t.pending().map((e) => (e as { back?: string }).back ?? null);
    };
    expect([0, 0, 2, 6, 9, 40].map(opens)).toEqual([
      ["first_day", null], [null, null], ["week", null], [null, null], ["later", null], [null, null]]);
    localStorage.clear();
    const off = new Telemetry(sender(), false);
    off.appOpen(true);
    expect(localStorage.getItem(RETURN_KEY)).toBeNull();        // an offline page uses up no word
  });

  it("caps app_open's time to the socket and each round count", () => {
    localStorage.setItem(RETURN_KEY, "later");
    const t = new Telemetry(sender(), true);
    t.appOpen(true, 10 * 60_000);
    t.appOpen(false);
    t.roundStart("casual", 7, 900);
    t.roundFinish("casual", "end", 40, true);
    t.roundFinish("casual", "left", -2, true);
    t.roundFinish("friend", "closed");
    t.howtoStep(99, false);
    expect(t.pending().map(({ t: _t, ...e }) => e)).toEqual([
      { e: "app_open", cold: true, ms_to_socket: 120_000 },
      { e: "app_open", cold: false },
      { e: "round_start", mode: "casual", bots: 3, nth_round_this_load: 50 },
      { e: "round_finish", mode: "casual", by: "end", tricks_played: 25, won: true },
      { e: "round_finish", mode: "casual", by: "left", tricks_played: 0 },
      { e: "round_finish", mode: "friend", by: "closed" },          // an unknown count is no count
      { e: "howto_step", step: 20, done: false },
    ]);
  });

  it("the offline digest goes in a batch of its own, only while collecting, and says whether it went", () => {
    const t = new Telemetry(sender(), true);
    expect(t.sendOfflineDigest({ rounds_started: 500, rounds_finished: 1, nearby_rounds: -1 })).toBe(true);
    expect(t.pending()).toEqual([]);                                  // never buffered
    expect(sent[0].events).toEqual([expect.objectContaining(
      { e: "offline_digest", rounds_started: 99, rounds_finished: 1, nearby_rounds: 0 })]);
    expect(new Telemetry(sender(false), true).sendOfflineDigest({ rounds_started: 1, rounds_finished: 0, nearby_rounds: 0 }))
      .toBe(false);                                                   // the socket refused it
    expect(new Telemetry(sender(), false).sendOfflineDigest({ rounds_started: 1, rounds_finished: 0, nearby_rounds: 0 }))
      .toBe(false);                                                   // offline: not collecting
    expect(sent).toHaveLength(1);
  });

  it("an invite step carries its enums and the sender's token, and a share reaches the page's buffer", async () => {
    const t = new Telemetry(sender(), true);
    t.invite("created", "copy", "0123456789ab");
    t.invite("opened", undefined, null);
    t.invite("seated", undefined, "0123456789ab");
    expect(t.pending().map(({ t: _t, ...e }) => e)).toEqual([
      { e: "invite", step: "created", via: "copy", h: "0123456789ab" },
      { e: "invite", step: "opened" },
      { e: "invite", step: "seated", h: "0123456789ab" },
    ]);
    const { reportInvite } = await import("./codes");
    const before = telemetry.pending().length;
    reportInvite("opened", undefined, "0123456789ab");
    expect(telemetry.pending().slice(before).map(({ t: _t, ...e }) => e)).toEqual([
      { e: "invite", step: "opened", h: "0123456789ab" }]);
  });

  it("device_account says whether a round came first", () => {
    localStorage.clear();
    const t = new Telemetry(sender(), true);
    t.deviceAccount("created");
    localStorage.setItem("shengji.telemetry.played", "1");
    t.deviceAccount("restored");
    expect(t.pending().map((e) => (e as { first_round_before?: boolean }).first_round_before)).toEqual([false, true]);
    localStorage.clear();
  });

  it("the language stamp follows the page", async () => {
    const { setLanguageChoice } = await import("./i18n/locale");
    const t = new Telemetry(sender(), true);
    setLanguageChoice("zh-Hans");
    try {
      t.tap("play");
      t.flush();
      expect(sent[0]).toMatchObject({ lang: "zh", script: "Hans" });
      setLanguageChoice("zh-Hant");
      t.tap("play");
      t.flush();
      expect(sent[1]).toMatchObject({ lang: "zh", script: "Hant" });
      setLanguageChoice("en");
      t.tap("play");
      t.flush();
      expect(sent[2]).toMatchObject({ lang: "en" });
      expect(sent[2]).not.toHaveProperty("script");
    } finally {
      setLanguageChoice("system");
    }
  });
});
