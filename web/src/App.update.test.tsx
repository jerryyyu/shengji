// What Play asks of its own, through the whole app: an app too old to work gets
// its card, an older one its row. Both are for an idle Play, and wait out every way
// to a table, a join's first look and a seat asked back included.
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { NEEDED_DELAY_MS } from "./components/AppUpdate";
import type { NearbyUi } from "./nearbyGate";

type Msg = Record<string, unknown>;
class FakeWS {
  static OPEN = 1;
  static all: FakeWS[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((ev: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  onerror: (() => void) | null = null;
  readyState = 1;
  sent: Msg[] = [];
  constructor() { FakeWS.all.push(this); }
  send(data: string) { this.sent.push(JSON.parse(data)); }
  close() { this.readyState = 3; this.onclose?.(); }
}
const ws = () => FakeWS.all.at(-1)!;
const said = (type: string) => ws().sent.filter((m) => m.type === type);
const say = (msg: Msg) => act(async () => { ws().onmessage?.({ data: JSON.stringify(msg) }); });

const SEATS = { type: "room_seats", room: "WXYZ", in_game: true, seats: [0, 1, 2, 3].map((seat) => ({
  seat, name: seat ? `Bot ${seat}` : "Mei", is_bot: seat > 0, connected: true, team: seat % 2,
  claimable: seat > 0, controller: seat ? "bot" : "human", reserved_secs: null })) };
const STATE = {
  type: "state", room: "WXYZ", you: 1, phase: "deal", players: [0, 1, 2, 3].map((seat) => ({
    seat, name: `P${seat}`, is_bot: seat > 1, connected: true, team: seat % 2, cards_left: 25, is_banker: seat === 0,
    takeover_in: null, controller: seat > 1 ? "bot" : "human", reserved_for: null, reserved_secs: null })),
  hand: [], levels: ["2", "2"], games_won: [0, 0], banker: 0, trump: null, turn: null, declare_options: [],
  current_declaration: null, passed: [], trick: null, last_trick: null, attacker_points: 0, kitty_count: 8,
  message: null, notice: null, round_result: null,
};

let host: HTMLDivElement;
let root: Root;
/** The least version the server says still works; null: none, so the row. */
let least: string | null;
const card = () => document.querySelector("[role='alertdialog'] h2")?.textContent ?? null;
const CARD = "Update the app to keep playing";
const row = () => host.querySelector(".update-row") !== null;
const key = (k: string) => act(async () => { document.body.dispatchEvent(new KeyboardEvent("keydown", { key: k, bubbles: true })); });
const button = (text: string) => [...host.querySelectorAll("button")].find((b) => b.textContent === text)!;
const tap = (el: HTMLElement) => act(async () => { el.click(); });
/** Long enough for the card, were it to come. */
const wait = () => act(async () => { await vi.advanceTimersByTimeAsync(3 * NEEDED_DELAY_MS); });
const open = () => act(async () => { ws().onopen?.(); });

/** The app at `address`, its page loaded and its socket not open yet. */
async function start(address = "/"): Promise<void> {
  window.history.replaceState(null, "", address);
  const { default: App } = await import("./App");
  (await import("./ws")).saveName("Mei");
  root = createRoot(host);
  await act(async () => { root.render(<App />); });
  await act(async () => { await vi.advanceTimersByTimeAsync(50); });
  expect(FakeWS.all).toHaveLength(1);
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date", "setTimeout", "clearTimeout", "setInterval", "clearInterval"] });
  FakeWS.all = [];
  least = "1.0.4";
  localStorage.clear();
  vi.stubGlobal("WebSocket", FakeWS);
  vi.stubGlobal("AudioContext", class { state = "running"; resume() { return Promise.resolve(); } });
  vi.stubGlobal("Capacitor", { isNativePlatform: () => true });
  vi.spyOn(navigator, "userAgent", "get")
    .mockReturnValue("Mozilla/5.0 (iPhone; CPU iPhone OS 15_6 like Mac OS X) Mobile/15E148 ShengjiApp/1.0.2");
  vi.stubGlobal("fetch", vi.fn(async (url: string) => (String(url).endsWith("/api/auth/config")
    ? { status: 200, json: async () => ({ google_client_id: null, app_update: { to: "1.0.8", ios: "15.0", ...(least ? { least } : {}) } }) }
    : { status: 404, json: async () => ({}) }) as Response));
  vi.resetModules();
  host = document.body.appendChild(document.createElement("div"));
});
afterEach(async () => {
  await act(async () => { root.unmount(); });
  host.remove();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  window.history.replaceState(null, "", "/");
});

it("rises on an idle Play, and again after a dropped connection", async () => {
  await start();
  await wait();
  expect(card()).toBeNull();              // not before the server is reached
  await open();
  await wait();
  expect(card()).toBe(CARD);
  await act(async () => { ws().close(); });
  expect(card()).toBeNull();
});

it("a link: waits through its look, its panel and its Join, and comes once it is put away", async () => {
  await start("/?code=WXYZ");
  await open();
  await wait();
  expect(said("table_peek")).toHaveLength(1);
  expect(card()).toBeNull();
  await say(SEATS);
  await wait();
  expect(host.querySelector(".tp-join-code")).not.toBeNull();
  expect(card()).toBeNull();
  await tap(button("Join"));
  expect(said("table_join")).toHaveLength(1);
  await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
  expect(card()).toBeNull();
  await say({ type: "error", code: "seat_changed", message: "That seat was just taken." });
  await wait();
  expect(card()).toBeNull();
  await tap(button("Not now"));
  await wait();
  expect(card()).toBe(CARD);
});

it("a link's Join that seats you: no card over the table", async () => {
  await start("/?code=WXYZ");
  await open();
  await say(SEATS);
  await tap(button("Join"));
  await say(STATE);
  await wait();
  expect(host.querySelector(".table-screen")).not.toBeNull();
  expect(card()).toBeNull();
});

it("a code from the Play box: waits from its look on", async () => {
  await start();
  await open();
  const { codes } = await import("./codeJoin");
  await act(async () => { codes.open("WXYZ"); });
  await wait();
  expect(said("table_peek")).toHaveLength(1);
  expect(card()).toBeNull();
  await say({ type: "error", code: "table_not_found", peek: "WXYZ", message: "No table has that code." });
  await wait();
  expect(card()).toBe(CARD);
});

it("a seat this device asks back: waits for the answer, on a new page and after a drop", async () => {
  const { saveRoom } = await import("./ws");
  saveRoom("WXYZ");
  await start();
  await open();
  await wait();
  expect(said("table_join")).toHaveLength(1);
  expect(card()).toBeNull();
  await say(STATE);
  await act(async () => { ws().close(); await vi.advanceTimersByTimeAsync(5000); });
  await open();
  await wait();
  expect(card()).toBeNull();
  await say({ type: "error", code: "room_not_found", message: "That table is gone." });
  await wait();
  expect(card()).toBe(CARD);
});

it("Play: waits from the tap to the table, ready or dealt", async () => {
  await start();
  await open();
  await tap(button("Play"));
  expect(said("queue_join")).toHaveLength(1);
  await wait();
  expect(card()).toBeNull();
  await say(STATE);
  await wait();
  expect(card()).toBeNull();
});

it("a game of yours on another device: no card in its way", async () => {
  await start();
  await open();
  await tap(button("Play"));
  await say({ type: "error", code: "account_in_game", message: "You're in a game." });
  await wait();
  expect(card()).toBeNull();
});

it("watching a table: no card over it", async () => {
  await start();
  await open();
  const { watch } = await import("./watch/store");
  await act(async () => { watch.open("ranked"); });
  await wait();
  expect(card()).toBeNull();
});

it("a nearby code: waits while it is looked for, while its panel is up and while it joins", async () => {
  await start();
  await open();
  // the join's store alone: what it links to is nearbyJoin.test.ts's
  let view: { step: string } | null = null;
  const heard = new Set<() => void>();
  const nearbyJoin = { getSnapshot: () => view, subscribe: (l: () => void) => { heard.add(l); return () => heard.delete(l); } };
  const goes = (step: string | null) => act(async () => { view = step === null ? null : { step }; for (const l of heard) l(); });
  const none = () => null;
  const { setNearbyGateForTests } = await import("./nearbyGate");
  await act(async () => {
    await setNearbyGateForTests({ beta: true }, async () => ({ nearbyJoin, isNearbyCode: () => false, useNearbyHostLeft: () => false,
      NearbyJoinPanel: none, NearbyCodeLine: none, NEARBY_CODE_LEN: 5, NEARBY_COPY: {} }) as unknown as NearbyUi);
  });
  for (const step of ["looking", "panel", "joining"]) {
    await goes(step);
    await wait();
    expect(card()).toBeNull();
  }
  await goes(null);
  await wait();
  expect(card()).toBe(CARD);
});

it("the queue holds you: no card over your table", async () => {
  await start();
  await open();
  await say({ type: "queue_state", queued: true, elsewhere: true, count: 2, since: Date.now() / 1000 });
  await wait();
  expect(card()).toBeNull();
});

it("the row: there on an idle Play, away from a typed code's look to its end", async () => {
  least = null;
  await start();
  await open();
  expect(row()).toBe(true);
  const { codes } = await import("./codeJoin");
  await act(async () => { codes.open("WXYZ"); });
  expect(said("table_peek")).toHaveLength(1);
  expect(row()).toBe(false);
  await say({ type: "error", code: "table_not_found", peek: "WXYZ", message: "No table has that code." });
  expect(row()).toBe(true);
  await wait();
  expect(card()).toBeNull();
});

it("a seat asked back holds the row and the install-source question too, until its answer", async () => {
  least = null;
  localStorage.setItem("shengji.heard.round", "1");
  (await import("./ws")).saveRoom("WXYZ");
  await start();
  await open();
  await wait();
  const question = () => document.querySelector(".heard-sheet") !== null;
  expect([row(), question()]).toEqual([false, false]);
  await say({ type: "error", code: "room_not_found", message: "That table is gone." });
  expect(row()).toBe(true);
  await wait();
  expect(question()).toBe(true);
});

it("a seat asked back on a socket that dropped: the next one, with no seat to ask for, is idle", async () => {
  const { saveRoom, clearSavedRoom } = await import("./ws");
  saveRoom("WXYZ");
  await start();
  await open();
  await act(async () => { ws().close(); clearSavedRoom(); await vi.advanceTimersByTimeAsync(5000); });
  await open();
  await wait();
  expect(card()).toBe(CARD);
});

it.each([["a key", true], ["a touch", false]])("opened after %s, a focus ring on its button: %s", async (_, ring) => {
  await start();
  await open();
  if (ring) await key("Tab");
  else await act(async () => { document.body.dispatchEvent(new Event("pointerdown", { bubbles: true })); });
  await wait();
  const dialog = document.querySelector("[role='alertdialog']")!;
  expect(document.activeElement).toBe(dialog.querySelector("button"));
  expect(dialog.hasAttribute("data-pointer-open")).toBe(!ring);
});
