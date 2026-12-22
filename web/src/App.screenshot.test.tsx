// The iOS shell's `screenshotTaken` becomes one `screenshot` event naming the
// screen the app is on, for every screen in the enum; a browser sends nothing.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ScreenshotScreen } from "./telemetry";

type Sent = { type: string; events?: { e: string; screen?: string }[] };

class FakeWS {
  static OPEN = 1;
  static all: FakeWS[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((ev: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  onerror: (() => void) | null = null;
  readyState = 1;
  sent: Sent[] = [];
  constructor() { FakeWS.all.push(this); }
  send(data: string) { this.sent.push(JSON.parse(data)); }
  close() { this.readyState = 3; this.onclose?.(); }
  deliver(msg: unknown) { this.onmessage?.({ data: JSON.stringify(msg) }); }
}

const player = (seat: number) => ({
  seat, name: seat ? `Bot ${seat}` : "Me", is_bot: seat !== 0, connected: true, team: seat % 2,
  cards_left: 3, is_banker: seat === 1, takeover_in: null, controller: seat ? "bot" : "human",
  reserved_for: null, reserved_secs: null,
});
const state = (phase: string, over: Record<string, unknown> = {}) => ({
  type: "state", room: "ABCD", you: 0, phase, players: [0, 1, 2, 3].map(player),
  hand: [{ id: 1, code: "S5" }, { id: 2, code: "H7" }, { id: 3, code: "BJ" }],
  levels: ["2", "2"], games_won: [0, 0], banker: 1, trump: { suit: "S", rank: "2", declarer: 1 },
  turn: 1, declare_options: [], current_declaration: null, passed: [], trick: { leader: 0, plays: [] },
  last_trick: null, attacker_points: 0, kitty_count: 8, message: null, notice: null, round_result: null, ...over,
});
const result = (won: boolean) => ({
  attacker_points: 90, kitty_points: 0, kitty_cards: [], winner_team: 0, level_change: 1, next_banker: 0,
  new_levels: ["3", "2"], games_won: [won ? 1 : 0, 0], point_scored: won, game_over: false,
});

let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
beforeEach(() => {
  FakeWS.all = [];
  localStorage.clear();
  window.history.replaceState(null, "", "/");
  // jsdom has no dialog methods; the round end is one
  HTMLDialogElement.prototype.showModal = function (this: HTMLDialogElement) { this.setAttribute("open", ""); };
  HTMLDialogElement.prototype.close = function (this: HTMLDialogElement) { this.removeAttribute("open"); };
  (globalThis as unknown as { WebSocket: unknown }).WebSocket = FakeWS;
  (window as unknown as { AudioContext: unknown }).AudioContext = class {
    state = "running";
    resume() { return Promise.resolve(); }
  };
  globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    const body = url === "/api/auth/config" ? { google_client_id: "cid", collection: true }
      : url === "/api/me" ? { name: "Jerry Yu", email: "j@x", picture: null, display_name: null, name_shown: "Jerry",
                              features: { collection: true } }
      : null;
    return { status: body ? 200 : 404, json: async () => body ?? {} } as Response;
  }) as typeof fetch;
  vi.resetModules();
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
  delete (window as unknown as { Capacitor?: unknown }).Capacitor;
  window.history.replaceState(null, "", "/");
});

const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 0)); });

async function renderApp(at = "/", app = true): Promise<FakeWS> {
  window.history.replaceState(null, "", at);
  if (app) {
    const plugin = () => new Proxy({}, { get: () => () => Promise.resolve(undefined) });
    (window as unknown as { Capacitor: unknown }).Capacitor = {
      isNativePlatform: () => true, getPlatform: () => "ios", registerPlugin: plugin,
    };
  }
  const { default: App } = await import("./App");
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  await act(async () => { root.render(<App />); });
  await settle();
  const ws = FakeWS.all[0];
  act(() => ws?.onopen?.());   // an offline page opens no socket
  await settle();
  return ws;
}

/** What the shell does after a screenshot (ShellViewController.swift). */
const shoot = () => window.dispatchEvent(new Event("screenshotTaken"));

async function counted(ws: FakeWS): Promise<(string | undefined)[]> {
  const { telemetry } = await import("./telemetry");
  telemetry.flush();
  return ws.sent.filter((m) => m.type === "client_event").flatMap((m) => m.events ?? [])
    .filter((e) => e.e === "screenshot").map((e) => e.screen);
}

const deliver = (msg: unknown) => async (ws: FakeWS) => { act(() => ws.deliver(msg)); await settle(); };
const sitter = (name: string, you: boolean) => ({ name, you, ready: false, reconnecting: false,
  since: Math.floor(Date.now() / 1000) - 5, sit: `sit-${name}`, pair: false, leader: true });
const waiting = { type: "queue_state", queued: true, count: 2, since: Math.floor(Date.now() / 1000), front: false,
  party_id: null, leader: true, mode: "casual", code: "WXYZ", opener: false,
  table: { id: "t1", code: "WXYZ", opener: 0, you: 1, seats: [sitter("Mei", false), sitter("Jerry", true), null, null],
           timer: null, ready: 0, of: 2, you_ready: false, waiting_for: [] } };

/** Every screen of the enum: the address it opens at, and what brings it up from there. */
const REACH: Record<ScreenshotScreen, { at?: string; then?: (ws: FakeWS) => Promise<void> }> = {
  home: {},
  waiting_table: { then: async (ws) => {
    const { tableFrameFor } = await import("./queue/testFrames");
    await deliver(waiting)(ws);
    await deliver(tableFrameFor(waiting))(ws);
  } },
  dealing: { then: deliver(state("deal", { trump: null })) },
  in_play: { then: deliver(state("play")) },
  round_result: { then: deliver(state("round_end", { round_result: result(false) })) },
  match_result: { then: deliver(state("round_end", { round_result: result(true) })) },
  spectating: { then: async () => {
    const { watch } = await import("./watch/store");
    await act(async () => { watch.open("ranked"); });
    await settle();
  } },
  replay: { at: "/#/games/g1/rounds/1" },
  games: { at: "/#/me/games" },
  leaderboard: { at: "/#/leaderboard" },
  collection: { at: "/#/collection" },
  me: { at: "/#/me" },
  howto: { at: "/#/howto" },
  other: { at: "/privacy" },
};

describe("a screenshot in the iOS app", () => {
  for (const [screen, { at, then }] of Object.entries(REACH)) {
    it(`on ${screen} is counted there`, async () => {
      const ws = await renderApp(at);
      await then?.(ws);
      shoot();
      expect(await counted(ws)).toEqual([screen]);
    });
  }

  it("the other phases before play and in it are dealing and in_play, and a saved game is games", async () => {
    const { screenshotScreen } = await import("./screenshots");
    const view = { info: false, howto: false, games: null, home: null, watching: false, game: null, waiting: false };
    expect(screenshotScreen({ ...view, game: { phase: "declare", round_result: null } })).toBe("dealing");
    expect(screenshotScreen({ ...view, game: { phase: "bury", round_result: null } })).toBe("in_play");
    expect(screenshotScreen({ ...view, games: { page: "game", id: "g1" } })).toBe("games");
    await renderApp();
  });

  it("counts one per screen in five seconds, and another screen at once", async () => {
    const clock = vi.spyOn(performance, "now");
    try {
      clock.mockReturnValue(10_000);
      const ws = await renderApp();
      shoot();
      clock.mockReturnValue(14_999);
      shoot();
      await deliver(state("play"))(ws);
      shoot();
      expect(await counted(ws)).toEqual(["home", "in_play"]);
      clock.mockReturnValue(19_999);
      shoot();
      expect(await counted(ws)).toEqual(["home", "in_play", "in_play"]);
    } finally {
      clock.mockRestore();
    }
  });

  it("on a page that plays on this device is not kept", async () => {
    await renderApp("/?offline=1&table=1");
    const { OFFLINE } = await import("./offlineMode");
    const { telemetry } = await import("./telemetry");
    expect(OFFLINE).toBe(true);
    shoot();
    expect(telemetry.pending()).toEqual([]);
    // the on-device server's timers would outlive this page
    const { conn } = await import("./ws");
    conn.stop();
    await vi.dynamicImportSettled();
  });
});

it("a browser sends nothing, even for the shell's own event", async () => {
  const ws = await renderApp("/", false);
  shoot();
  await deliver(state("play"))(ws);
  shoot();
  expect(await counted(ws)).toEqual([]);
});
