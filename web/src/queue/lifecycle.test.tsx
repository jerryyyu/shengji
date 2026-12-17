// Queue lifecycle against a mocked socket: account changes, and a join whose
// reply died with the socket.
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { WIDE } from "../home/HomeShell";
import { GUARD_MS } from "./useKindGuard";
import { framer } from "./testFrames";

class FakeWS {
  static OPEN = 1;
  static all: FakeWS[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((ev: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  onerror: (() => void) | null = null;
  readyState = 1;
  sent: Record<string, unknown>[] = [];
  constructor() { FakeWS.all.push(this); }
  send(data: string) { this.sent.push(JSON.parse(data)); }
  close() { this.readyState = 3; this.onclose?.(); }
  /** As the server sends it: a held queue_state, then its table frame. */
  private frames = framer();
  deliver(msg: unknown) { for (const m of this.frames(msg)) this.onmessage?.({ data: JSON.stringify(m) }); }
}

const ws = () => FakeWS.all[FakeWS.all.length - 1];
const say = (msg: unknown) => act(() => ws().deliver(msg));
const lastSent = () => { const all = FakeWS.all.flatMap((w) => w.sent); return all[all.length - 1]; };
const nowSecs = () => Date.now() / 1000;

let signedIn = true;
let host: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
const realMatchMedia = window.matchMedia;

function viewport(wide: boolean) {
  window.matchMedia = ((q: string) => ({
    matches: q === WIDE ? wide : false, media: q, addEventListener() {}, removeEventListener() {},
  })) as unknown as typeof window.matchMedia;
}

beforeEach(() => {
  FakeWS.all = [];
  signedIn = true;
  localStorage.clear();
  viewport(false);
  (globalThis as unknown as { WebSocket: unknown }).WebSocket = FakeWS;
  (window as unknown as { AudioContext: unknown }).AudioContext = class {
    state = "running";
    resume() { return Promise.resolve(); }
  };
  globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if ((url === "/api/me" || url.startsWith("/api/me/")) && !signedIn) {
      return { status: 401, json: async () => ({}) } as Response;
    }
    const body = url === "/api/auth/config" ? { google_client_id: "cid" }
      : url === "/api/me" ? { name: "Jerry Yu", email: "j@x", picture: null, display_name: null, name_shown: "Jerry" }
      : null;
    return { status: body ? 200 : 404, json: async () => body ?? {} } as Response;
  }) as typeof fetch;
  vi.resetModules();
});
afterEach(() => {
  vi.useRealTimers();
  act(() => root.unmount());
  host.remove();
  window.matchMedia = realMatchMedia;
  window.history.replaceState(null, "", "/");
});

const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 0)); });

async function renderApp() {
  const { default: App } = await import("../App");
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  await act(async () => { root.render(<App />); });
  act(() => ws().onopen?.());
  await settle();
  await settle();
}

const q = (sel: string) => document.querySelector<HTMLElement>(sel);
const click = (b: HTMLElement | null | undefined) => {
  if (!b) throw new Error("no such button");
  act(() => b.click());
};
const findBtn = () => q(".q-find")!;

/** Fake clock from here on; the app is already rendered and settled. */
function fakeClock() {
  vi.useFakeTimers({ toFake: ["Date", "setTimeout", "clearTimeout", "setInterval", "clearInterval"] });
}
const tick = (ms: number) => act(() => { vi.advanceTimersByTime(ms); });


it("a private party is cleared when the account signs out", async () => {
  await renderApp();
  say({type:"party",party_id:"old-user-party",code:"AB12",you_lead:true,members:[{name:"Jerry",leader:true,you:true},{name:"Private Friend",leader:false,you:false}],expires_at:nowSecs()+300});
  const { auth } = await import("../auth");
  signedIn = false;
  await act(async () => { auth.deleted(); });
  const { queue } = await import("./store");
  await act(async () => { auth.signedIn({name:"Other User",email:"other@example.invalid",picture:null,display_name:null,name_shown:"Other"}); });
  expect(document.body.textContent ?? "").not.toContain("Private Friend");
  expect(queue.view.party).toBeNull();
});

it("a lost join reply recovers after reconnect without server entry", async () => {
  await renderApp();
  fakeClock();
  click(findBtn());
  expect(lastSent()).toEqual({ type: "queue_join", mode: "ranked" });
  act(() => ws().close());
  tick(2000);
  act(() => ws().onopen?.());
  tick(3000);
  expect((findBtn() as HTMLButtonElement).disabled).toBe(false);
});

it("the next account's pair action carries no stale party id", async () => {
  await renderApp();
  say({type:"party",party_id:"old-user-party",code:"AB12",you_lead:true,members:[{name:"Jerry",leader:true,you:true},{name:"Private Friend",leader:false,you:false}],expires_at:nowSecs()+300});
  const { auth } = await import("../auth");
  await act(async () => { auth.signedIn({name:"Other User",email:"other@example.invalid",picture:null,display_name:null,name_shown:"Other"}); });
  act(() => ws().onopen?.());
  click(findBtn());
  expect(lastSent()).toEqual({ type: "queue_join", mode: "ranked" });
  expect(document.body.textContent ?? "").not.toContain("Private Friend");
});

it("a reply to a join is applied when it lands before sign-in is known", async () => {
  const { queue } = await import("./store");
  await renderApp();
  say({ type: "queue_state", queued: true, count: 2, since: nowSecs(), front: false, party_id: null, leader: true, bots_at: nowSecs() + 60 });
  expect(queue.view.queued).toBe(true);
});

const primary = () => document.querySelector<HTMLButtonElement>(".play-section .tp .tp-primary")!;
function seated(role: "solo" | "owner" | "guest", seq: number, ready = false, held = false) {
  const you = role === "guest" ? 1 : 0;
  say({
    type: "queue_state", queued: true, count: 2, since: nowSecs(), leader: true, panel_seq: seq,
    ...(held ? { start_held: true } : {}), opener: you === 0, bots_at: nowSecs() + 60,
    table: role === "solo" ? null : {
      id: "t1", you, opener: 0, timer: null, you_ready: ready, waiting_for: [],
      seats: [{ name: "Alice", you: you === 0 }, { name: "Bob", you: you === 1, ready }, null, null],
    },
  });
  tick(GUARD_MS + 10);
}

it("a refused bot start can be retried without leaving the queue", async () => {
  await renderApp();
  fakeClock();
  seated("solo", 7);
  click(primary());
  expect(lastSent()).toEqual({ type: "table_start_bots", panel_seq: 7 });
  say({ type: "error", code: "server_busy", message: "Busy", peek: "ABCD" });
  expect(primary().disabled).toBe(true);
  say({ type: "error", code: "server_busy", message: "Busy" });
  expect(lastSent()).toEqual({ type: "queue_status" });
  seated("solo", 8);
  expect(primary().disabled).toBe(false);
  click(primary());
  expect(lastSent()).toEqual({ type: "table_start_bots", panel_seq: 8 });
});

it.each([
  ["solo", "table_start_bots"], ["owner", "table_start_now"], ["guest", "table_start"],
] as const)("a lost %s tap unlocks after reconnect without resending", async (role, action) => {
  await renderApp();
  fakeClock();
  seated(role, 7);
  click(primary());
  expect(lastSent()).toEqual({ type: action, panel_seq: 7 });
  if (role === "owner") say({ type: "error", code: "server_busy", message: "Busy" });
  seated(role, 7);
  expect(primary().disabled).toBe(true);
  act(() => ws().close());
  tick(2000);
  act(() => ws().onopen?.());
  seated(role, 8);
  expect(ws().sent.some((m) => m.type === action)).toBe(false);
  expect(primary().disabled).toBe(false);
  click(primary());
  expect(lastSent()).toEqual({ type: action, panel_seq: 8 });
});

it("a Ready accepted before the drop is still checked on return", async () => {
  await renderApp();
  fakeClock();
  seated("guest", 7);
  click(primary());
  act(() => ws().close());
  tick(2000);
  act(() => ws().onopen?.());
  seated("guest", 8, true);
  expect(primary().getAttribute("aria-pressed")).toBe("true");
  expect(ws().sent.some((m) => m.type === "table_start")).toBe(false);
  click(primary());
  expect(lastSent()).toEqual({ type: "table_start", on: false });
});

it("a held owner Start survives reconnect and unlocks when cancelled on the same panel", async () => {
  await renderApp();
  fakeClock();
  seated("owner", 7);
  click(primary());
  expect(lastSent()).toEqual({ type: "table_start_now", panel_seq: 7 });
  say({ type: "error", code: "server_busy", message: "Busy" });
  seated("owner", 7, false, true);
  expect(primary().disabled).toBe(true);
  seated("owner", 7);
  expect(primary().disabled).toBe(false);
  click(primary());
  seated("owner", 7, false, true);
  act(() => ws().close());
  tick(2000);
  act(() => ws().onopen?.());
  seated("owner", 7, false, true);
  expect(primary().disabled).toBe(true);
  seated("owner", 7);
  expect(primary().disabled).toBe(false);
  expect(ws().sent.some((m) => m.type === "table_start_now")).toBe(false);
});
